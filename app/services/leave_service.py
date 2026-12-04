import secrets
import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.enums import (
    ApprovalTaskStatus,
    DayPart,
    EmploymentStatus,
    LeaveCategory,
    LeaveRequestStatus,
    RequestSource,
    UserRole,
)
from app.core.security import has_any_role
from app.models.leave import ApprovalTask, LeaveRequest
from app.models.org import ApprovalChain, Delegation, Employee
from app.models.shift import HolidayCalendar, LeaveBalance, LeaveType
from app.services import policy_service
from app.services.audit_service import write_audit_log
from app.services.onboarding_service import DomainError

VN_TZ = timezone(timedelta(hours=7))


def get_balance_period(dt: datetime) -> tuple[int, int]:
    """Lấy (năm, tháng) theo giờ Việt Nam (+07:00) cho kỳ quỹ phép."""
    aware = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    local = aware.astimezone(VN_TZ)
    return local.year, local.month


def _parse_hhmm(val: str) -> time:
    hh, mm = [int(x) for x in val.split(":")]
    return time(hh, mm)


def _shift_clock_times(db: Session) -> tuple[time, time]:
    return (
        _parse_hhmm(policy_service.get_str(db, "default_shift_start")),
        _parse_hhmm(policy_service.get_str(db, "default_shift_end")),
    )


def count_working_days(db: Session, start_at: datetime, end_at: datetime) -> Decimal:
    """Đếm số ngày làm việc thực tế trong [start_at, end_at], bỏ qua T7, CN và ngày lễ (đọc giờ ca từ Quy chế)."""
    holidays = set(db.scalars(select(HolidayCalendar.holiday_date)).all())
    shift_s, shift_e = _shift_clock_times(db)
    s_local = (start_at if start_at.tzinfo else start_at.replace(tzinfo=timezone.utc)).astimezone(VN_TZ)
    e_local = (end_at if end_at.tzinfo else end_at.replace(tzinfo=timezone.utc)).astimezone(VN_TZ)
    cur_date = s_local.date()
    end_date = e_local.date()
    work_days = Decimal("0.00")
    while cur_date <= end_date:
        if cur_date.weekday() < 5 and cur_date not in holidays:
            day_start = max(s_local, datetime.combine(cur_date, shift_s, tzinfo=VN_TZ))
            day_end = min(e_local, datetime.combine(cur_date, shift_e, tzinfo=VN_TZ))
            hours = (day_end - day_start).total_seconds() / 3600.0
            if hours > 0:
                work_days += Decimal("0.50") if hours <= 4.5 else Decimal("1.00")
        cur_date += timedelta(days=1)
    return work_days


def _add_working_days(db: Session, start_time: datetime, work_days: int) -> datetime:
    holidays = set(db.scalars(select(HolidayCalendar.holiday_date)).all())
    cursor = start_time if start_time.tzinfo else start_time.replace(tzinfo=timezone.utc)
    left = max(0, work_days)
    while left > 0:
        cursor += timedelta(days=1)
        loc_d = cursor.astimezone(VN_TZ).date()
        if loc_d.weekday() < 5 and loc_d not in holidays:
            left -= 1
    return cursor


def calculate_working_due_at(
    db: Session,
    start_time: datetime,
    work_hours: int | None = None,
) -> datetime:
    """Tính hạn duyệt theo giờ làm việc, bỏ qua cuối tuần (T7, CN) và ngày lễ."""
    hours_left = work_hours if work_hours is not None else policy_service.get_int(db, "approval_sla_work_hours")
    shift_s, shift_e = _shift_clock_times(db)
    holidays = set(db.scalars(select(HolidayCalendar.holiday_date)).all())
    cursor = start_time if start_time.tzinfo else start_time.replace(tzinfo=timezone.utc)

    while hours_left > 0:
        cursor += timedelta(hours=1)
        loc = cursor.astimezone(VN_TZ)
        if loc.weekday() >= 5 or loc.date() in holidays:
            continue
        if shift_s.hour <= loc.hour < shift_e.hour:
            hours_left -= 1
    return cursor


def resolve_effective_approver(db: Session, approver_id: uuid.UUID, at_time: datetime) -> tuple[uuid.UUID, uuid.UUID | None]:
    """Nếu cấp trên có ủy quyền hiệu lực -> chuyển cho người được ủy quyền."""
    delegation = db.scalar(
        select(Delegation).where(
            Delegation.delegator_id == approver_id,
            Delegation.is_active.is_(True),
            Delegation.valid_from <= at_time,
            Delegation.valid_to >= at_time,
        )
    )
    if delegation:
        return delegation.delegatee_id, approver_id
    return approver_id, None


def _check_overlapping_leave(
    db: Session, *, employee_id: uuid.UUID, start_at: datetime, end_at: datetime, exclude_id: uuid.UUID | None = None
) -> None:
    active_statuses = [
        LeaveRequestStatus.PENDING_EMPLOYEE_CONFIRM,
        LeaveRequestStatus.PENDING_UNPAID_CONFIRM,
        LeaveRequestStatus.PENDING_APPROVAL,
        LeaveRequestStatus.APPROVED,
    ]
    stmt = select(LeaveRequest).where(
        LeaveRequest.employee_id == employee_id,
        LeaveRequest.status.in_(active_statuses),
        LeaveRequest.start_at < end_at,
        LeaveRequest.end_at > start_at,
    )
    if exclude_id:
        stmt = stmt.where(LeaveRequest.id != exclude_id)
    if db.scalar(stmt):
        raise DomainError("Trùng thời gian với một đơn nghỉ khác đang chờ hoặc đã duyệt.")


def _resolve_balance_leave_type(db: Session, leave_type: LeaveType) -> LeaveType:
    """Các loại nghỉ trừ quỹ dùng chung quỹ phép tháng (AL)."""
    if leave_type.deducts_balance and leave_type.code != "AL":
        shared = db.scalar(select(LeaveType).where(LeaveType.code == "AL", LeaveType.is_active.is_(True)))
        if shared:
            return shared
    return leave_type


def _get_balance_row(
    db: Session,
    *,
    employee_id: uuid.UUID,
    leave_type_id: uuid.UUID,
    year: int,
    month: int,
    lock: bool = True,
) -> LeaveBalance | None:
    stmt = select(LeaveBalance).where(
        LeaveBalance.employee_id == employee_id,
        LeaveBalance.leave_type_id == leave_type_id,
        LeaveBalance.year == year,
        LeaveBalance.month == month,
    )
    if lock:
        stmt = stmt.with_for_update()
    return db.scalar(stmt)


def _prev_period(year: int, month: int) -> tuple[int, int]:
    return (year - 1, 12) if month == 1 else (year, month - 1)


def _seniority_anniversary_bonus(db: Session, emp: Employee, year: int, month: int) -> Decimal:
    """Điều 6.2: Cứ đủ 05 năm làm việc cộng thêm 01 ngày phép/năm (cấp vào tháng kỷ niệm)."""
    if not emp.joined_at:
        return Decimal("0.00")
    step_years = max(1, policy_service.get_int(db, "seniority_step_years"))
    bonus_days = policy_service.get_decimal(db, "seniority_bonus_days")
    if bonus_days <= Decimal("0.00"):
        return Decimal("0.00")
    ref = date(year, month, 1)
    years_worked = ref.year - emp.joined_at.year - (1 if month < emp.joined_at.month else 0)
    if years_worked < step_years or month != emp.joined_at.month:
        return Decimal("0.00")
    return bonus_days * Decimal(years_worked // step_years)


def ensure_monthly_balance(
    db: Session,
    *,
    employee_id: uuid.UUID,
    leave_type: LeaveType,
    year: int,
    month: int,
    total_days: Decimal | None = None,
    lock: bool = False,
) -> LeaveBalance | None:
    """Điều 6: Tích lũy theo tháng + thâm niên + cộng dồn (bảo lưu phép năm cũ đến hết 31/03)."""
    bal_type = _resolve_balance_leave_type(db, leave_type)
    bal = _get_balance_row(
        db, employee_id=employee_id, leave_type_id=bal_type.id, year=year, month=month, lock=lock
    )
    if bal or not leave_type.deducts_balance:
        return bal

    emp = db.get(Employee, employee_id)
    if not emp or emp.status != EmploymentStatus.ACTIVE:
        return None

    base_quota = total_days if total_days is not None else (
        policy_service.get_decimal(db, "monthly_leave_days") + _seniority_anniversary_bonus(db, emp, year, month)
    )
    allow_carryover = policy_service.get_bool(db, "allow_leave_carryover")
    exp_month = policy_service.get_int(db, "carryover_expiry_month")
    exp_day = policy_service.get_int(db, "carryover_expiry_day")

    extra_carry = Decimal("0.00")
    expiring_prior_year = Decimal("0.00")
    exp_date: date | None = None

    if allow_carryover and total_days is None:
        py, pm = _prev_period(year, month)
        prev_bal = _get_balance_row(
            db, employee_id=employee_id, leave_type_id=bal_type.id, year=py, month=pm, lock=False
        )
        if prev_bal:
            prev_avail = max(Decimal("0.00"), prev_bal.total_days - prev_bal.held_days - prev_bal.used_days)
            if py == year - 1:
                # Chuyển năm cũ -> năm mới: bảo lưu toàn bộ phần dư đến hết 31/03 năm mới
                extra_carry = prev_avail
                expiring_prior_year = prev_avail
                exp_date = date(year, exp_month, exp_day)
            else:
                # Cùng năm: kiểm tra xem phần tồn năm cũ (carried_over_days) đã quá hạn 31/03 chưa
                prev_exp = prev_bal.carryover_expires_at
                unspent_prior = max(
                    Decimal("0.00"),
                    prev_bal.carried_over_days - prev_bal.used_days - prev_bal.held_days,
                )
                if prev_exp and date(year, month, 1) > prev_exp:
                    extra_carry = max(Decimal("0.00"), prev_avail - unspent_prior)
                else:
                    extra_carry = prev_avail
                    expiring_prior_year = min(prev_avail, unspent_prior)
                    exp_date = prev_exp

    bal = LeaveBalance(
        employee_id=employee_id,
        leave_type_id=bal_type.id,
        year=year,
        month=month,
        total_days=(base_quota + extra_carry).quantize(Decimal("0.01")),
        carried_over_days=expiring_prior_year.quantize(Decimal("0.01")),
        carryover_expires_at=exp_date if expiring_prior_year > Decimal("0.00") else None,
    )
    db.add(bal)
    db.flush()
    if lock:
        return _get_balance_row(
            db, employee_id=employee_id, leave_type_id=bal_type.id, year=year, month=month, lock=True
        )
    return bal


def _lock_and_hold_balance(
    db: Session, *, employee_id: uuid.UUID, leave_type: LeaveType, year: int, month: int, requested_days: Decimal
) -> tuple[bool, Decimal]:
    """
    Khóa dòng quỹ phép tháng bằng SELECT FOR UPDATE.
    Tự động cấp quỹ tháng mới (không cộng dồn từ tháng cũ) nếu chưa có.
    Trả về (đủ_quỹ, số_ngày_có_thể_giữ_chỗ).
    """
    if not leave_type.deducts_balance:
        return True, Decimal("0.00")

    bal = ensure_monthly_balance(
        db, employee_id=employee_id, leave_type=leave_type, year=year, month=month, lock=True
    )
    if not bal or bal.available_days <= Decimal("0.00"):
        return False, Decimal("0.00")
    if bal.available_days < requested_days:
        return False, bal.available_days

    bal.held_days += requested_days
    bal.version += 1
    db.flush()
    return True, requested_days


def _get_request_balance_row(db: Session, req: LeaveRequest, *, lock: bool = True) -> LeaveBalance | None:
    if not req.held_balance_year or not req.held_balance_month:
        return None
    ltype = db.get(LeaveType, req.leave_type_id)
    bal_type_id = _resolve_balance_leave_type(db, ltype).id if ltype else req.leave_type_id
    return _get_balance_row(
        db,
        employee_id=req.employee_id,
        leave_type_id=bal_type_id,
        year=req.held_balance_year,
        month=req.held_balance_month,
        lock=lock,
    )


def _release_held_balance(db: Session, req: LeaveRequest) -> None:
    """Hoàn giữ chỗ quỹ phép khi từ chối hoặc hủy/sửa đơn."""
    if req.held_days <= Decimal("0.00") or not req.held_balance_year or not req.held_balance_month:
        return
    bal = _get_request_balance_row(db, req, lock=True)
    if bal:
        bal.held_days = max(Decimal("0.00"), bal.held_days - req.held_days)
        bal.version += 1
    req.held_days = Decimal("0.00")
    db.flush()


def _find_approver_for_step(
    db: Session, emp: Employee, *, step_order: int, exclude_ids: set[uuid.UUID] | None = None
) -> uuid.UUID | None:
    excluded = set(exclude_ids or set()) | {emp.id}

    # 1. Kiểm tra chuỗi duyệt cấu hình riêng cho nhân viên -> phòng ban
    chain = db.scalars(
        select(ApprovalChain)
        .where(ApprovalChain.employee_id == emp.id)
        .order_by(ApprovalChain.step_order.asc())
    ).all()
    if not chain and emp.department_id:
        chain = db.scalars(
            select(ApprovalChain)
            .where(ApprovalChain.department_id == emp.department_id, ApprovalChain.employee_id.is_(None))
            .order_by(ApprovalChain.step_order.asc())
        ).all()
    if chain:
        for ch in chain:
            if ch.step_order == step_order and ch.approver_id not in excluded:
                return ch.approver_id
        if step_order > 1:
            return None

    # 2. Chuỗi mặc định theo sơ đồ tổ chức (chặn tự duyệt tuyệt đối & không đẩy lên Admin kỹ thuật)
    if step_order == 1:
        if emp.manager_id and emp.manager_id not in excluded:
            return emp.manager_id
        if has_any_role(emp, UserRole.MANAGER, UserRole.HR, UserRole.DIRECTOR):
            # QL / HR -> ưu tiên Giám đốc rồi đến HR khác
            for target_role in (UserRole.DIRECTOR, UserRole.HR):
                fallback = db.scalar(
                    select(Employee)
                    .where(
                        Employee.status == EmploymentStatus.ACTIVE,
                        Employee.role == target_role,
                        Employee.id.notin_(excluded),
                    )
                    .order_by(Employee.employee_code)
                )
                if fallback:
                    return fallback.id
            return None

        for target_role in (UserRole.MANAGER, UserRole.DIRECTOR, UserRole.HR):
            fallback = db.scalar(
                select(Employee)
                .where(
                    Employee.status == EmploymentStatus.ACTIVE,
                    Employee.role == target_role,
                    Employee.id.notin_(excluded),
                )
                .order_by(Employee.employee_code)
            )
            if fallback:
                return fallback.id
        return None

    # Cấp 2 (>= 3 ngày): cấp trên của quản lý trực tiếp -> Giám đốc -> HR khác
    if emp.manager_id:
        mgr = db.get(Employee, emp.manager_id)
        if mgr and mgr.manager_id and mgr.manager_id not in excluded:
            return mgr.manager_id
    for target_role in (UserRole.DIRECTOR, UserRole.HR):
        fallback_l2 = db.scalar(
            select(Employee)
            .where(
                Employee.status == EmploymentStatus.ACTIVE,
                Employee.role == target_role,
                Employee.id.notin_(excluded),
            )
            .order_by(Employee.employee_code)
        )
        if fallback_l2:
            return fallback_l2.id
    return None


def _create_approval_task(
    db: Session, req: LeaveRequest, now: datetime, *, step_order: int = 1, exclude_ids: set[uuid.UUID] | None = None
) -> ApprovalTask:
    emp = db.get(Employee, req.employee_id)
    if not emp:
        raise DomainError("Không tìm thấy nhân viên.")

    approver_id = _find_approver_for_step(db, emp, step_order=step_order, exclude_ids=exclude_ids)
    if not approver_id:
        raise DomainError("Nhân viên chưa có cấp trên hợp lệ để duyệt đơn (chặn tự duyệt).")

    assigned_to, delegated_from = resolve_effective_approver(db, approver_id, now)
    if assigned_to == req.employee_id:
        raise DomainError("Người được ủy quyền không thể tự duyệt đơn của chính mình.")

    task = ApprovalTask(
        leave_request_id=req.id,
        step_order=step_order,
        assigned_to=assigned_to,
        delegated_from_id=delegated_from,
        status=ApprovalTaskStatus.PENDING,
        due_at=calculate_working_due_at(db, now),
    )
    db.add(task)
    db.flush()
    return task


def _check_requires_two_level(
    db: Session, *, employee_id: uuid.UUID, leave_type: LeaveType, start_at: datetime, total_days: Decimal
) -> bool:
    threshold = policy_service.get_decimal(db, "two_level_approval_threshold_days")
    if total_days >= threshold:
        return True
    if leave_type.deducts_balance:
        y, m = get_balance_period(start_at)
        bal = ensure_monthly_balance(db, employee_id=employee_id, leave_type=leave_type, year=y, month=m, lock=False)
        existing = (bal.used_days + bal.held_days) if bal else Decimal("0.00")
        if existing + total_days > threshold:
            return True
    return False


def _evaluate_advance_notice(
    db: Session, *, leave_type: LeaveType, start_at: datetime, total_days: Decimal, now: datetime, is_urgent: bool
) -> bool:
    if is_urgent or leave_type.category in (
        LeaveCategory.SICK_LEAVE,
        LeaveCategory.PERSONAL_PAID,
        LeaveCategory.PERSONAL_UNPAID,
    ):
        return False
    need_days = (
        policy_service.get_int(db, "advance_notice_days_long")
        if total_days >= policy_service.get_decimal(db, "two_level_approval_threshold_days")
        else policy_service.get_int(db, "advance_notice_days_short")
    )
    if need_days <= 0:
        return False
    min_start = _add_working_days(db, now, need_days)
    start_cmp = start_at if start_at.tzinfo else start_at.replace(tzinfo=timezone.utc)
    violated = start_cmp.astimezone(VN_TZ).date() < min_start.astimezone(VN_TZ).date()
    if violated and policy_service.get_bool(db, "enforce_advance_notice"):
        raise DomainError(f"Đơn từ {total_days} ngày cần gửi trước ít nhất {need_days} ngày làm việc (hoặc đánh dấu khẩn cấp).")
    return violated


def create_leave_request(
    db: Session,
    *,
    source: RequestSource,
    requester_id: uuid.UUID,
    employee_id: uuid.UUID,
    leave_type_code: str,
    start_at: datetime,
    end_at: datetime,
    day_part: DayPart,
    total_days: Decimal,
    reason: str | None = None,
    raw_message_id: uuid.UUID | None = None,
    raw_message_text: str | None = None,
    llm_extracted_json: dict | None = None,
    is_urgent: bool = False,
    doc_reference: str | None = None,
    handover_to: str | None = None,
) -> LeaveRequest:
    """Luồng 4 & 5: Kiểm tra người gửi hộ -> trùng đơn -> báo trước -> giữ chỗ quỹ phép -> phân cấp duyệt 1/2 cấp."""
    if end_at <= start_at:
        raise DomainError("Thời gian kết thúc phải sau thời gian bắt đầu.")

    target_emp = db.get(Employee, employee_id)
    if not target_emp or target_emp.status != EmploymentStatus.ACTIVE:
        raise DomainError("Nhân viên chưa được kích hoạt hoặc đã nghỉ việc.")
    if target_emp.is_system_account:
        raise DomainError("Tài khoản hệ thống dự phòng không gắn hồ sơ nhân sự để tạo đơn.")

    leave_type = db.scalar(
        select(LeaveType).where(LeaveType.code == leave_type_code, LeaveType.is_active.is_(True))
    )
    if not leave_type:
        raise DomainError(f"Loại nghỉ '{leave_type_code}' không tồn tại.")

    now = datetime.now(timezone.utc)
    start_cmp = start_at if start_at.tzinfo else start_at.replace(tzinfo=timezone.utc)
    is_late = start_cmp < now
    adv_violated = _evaluate_advance_notice(
        db, leave_type=leave_type, start_at=start_at, total_days=total_days, now=now, is_urgent=is_urgent
    )
    two_level = _check_requires_two_level(
        db, employee_id=employee_id, leave_type=leave_type, start_at=start_at, total_days=total_days
    )
    doc_status = "not_required"
    doc_due_at = None
    if leave_type.requires_doc:
        if doc_reference and doc_reference.strip():
            doc_status = "submitted"
        else:
            doc_status = "pending_doc"
            doc_due_at = _add_working_days(db, end_at, policy_service.get_int(db, "doc_supplement_work_days"))

    # 1. Nếu người gửi != người nghỉ -> chờ người nghỉ xác nhận trước (Hình 4)
    if requester_id != employee_id:
        _check_overlapping_leave(db, employee_id=employee_id, start_at=start_at, end_at=end_at)
        req = LeaveRequest(
            request_code=f"LR-{secrets.token_hex(4).upper()}",
            source=source,
            requester_id=requester_id,
            employee_id=employee_id,
            leave_type_id=leave_type.id,
            start_at=start_at,
            end_at=end_at,
            day_part=day_part,
            total_days=total_days,
            reason=reason,
            raw_message_id=raw_message_id,
            raw_message_text=raw_message_text,
            llm_extracted_json=llm_extracted_json,
            is_late_submission=is_late,
            is_urgent=is_urgent,
            requires_verification=(is_late or is_urgent),
            requires_two_level=two_level,
            advance_notice_violated=adv_violated,
            doc_status=doc_status,
            doc_due_at=doc_due_at,
            doc_reference=doc_reference.strip() if doc_reference else None,
            handover_to=handover_to.strip() if handover_to else None,
            status=LeaveRequestStatus.PENDING_EMPLOYEE_CONFIRM,
        )
        db.add(req)
        db.flush()
        return req

    # 2. Kiểm tra trùng đơn & tách tự động nếu đơn thực sự vắt qua 2 tháng khác nhau
    _check_overlapping_leave(db, employee_id=employee_id, start_at=start_at, end_at=end_at)
    y1, m1 = get_balance_period(start_at)
    y2, m2 = get_balance_period(end_at - timedelta(seconds=1))

    if (y1, m1) != (y2, m2):
        # Tách phần cuối tháng 1 và phần đầu tháng 2 theo giờ ca Quy chế
        shift_s, shift_e = _shift_clock_times(db)
        s_local = (start_at if start_at.tzinfo else start_at.replace(tzinfo=timezone.utc)).astimezone(VN_TZ)
        e_local = (end_at if end_at.tzinfo else end_at.replace(tzinfo=timezone.utc)).astimezone(VN_TZ)
        next_m_first = datetime(y1 + (1 if m1 == 12 else 0), 1 if m1 == 12 else m1 + 1, 1, 0, 0, tzinfo=VN_TZ)
        m1_last_day = (next_m_first - timedelta(days=1)).date()
        end_m1 = datetime.combine(m1_last_day, shift_e, tzinfo=VN_TZ)
        if end_m1 <= s_local:
            end_m1 = next_m_first - timedelta(seconds=1)
        start_m2 = datetime.combine(next_m_first.date(), shift_s, tzinfo=VN_TZ)
        if start_m2 >= e_local:
            start_m2 = next_m_first

        w1 = count_working_days(db, s_local, end_m1)
        w2 = count_working_days(db, start_m2, e_local)
        if w1 + w2 > Decimal("0.00"):
            d1 = (total_days * w1 / (w1 + w2)).quantize(Decimal("0.01"))
            d2 = max(Decimal("0.50"), (total_days - d1).quantize(Decimal("0.01")))
        else:
            d1 = (total_days / Decimal("2")).quantize(Decimal("0.01"))
            d2 = (total_days - d1).quantize(Decimal("0.01"))

        group_id = uuid.uuid4()
        p1 = _create_single_period_request(
            db,
            source=source,
            requester_id=requester_id,
            employee_id=employee_id,
            leave_type=leave_type,
            start_at=s_local,
            end_at=end_m1,
            day_part=day_part,
            total_days=d1,
            reason=reason,
            raw_message_id=raw_message_id,
            raw_message_text=raw_message_text,
            llm_extracted_json=llm_extracted_json,
            is_late=is_late,
            is_urgent=is_urgent,
            requires_two_level=two_level,
            advance_notice_violated=adv_violated,
            doc_status=doc_status,
            doc_due_at=doc_due_at,
            doc_reference=doc_reference,
            handover_to=handover_to,
            parent_group_id=group_id,
        )
        _create_single_period_request(
            db,
            source=source,
            requester_id=requester_id,
            employee_id=employee_id,
            leave_type=leave_type,
            start_at=start_m2,
            end_at=e_local,
            day_part=day_part,
            total_days=d2,
            reason=reason,
            raw_message_id=raw_message_id,
            raw_message_text=raw_message_text,
            llm_extracted_json=llm_extracted_json,
            is_late=is_late,
            is_urgent=is_urgent,
            requires_two_level=two_level,
            advance_notice_violated=adv_violated,
            doc_status=doc_status,
            doc_due_at=doc_due_at,
            doc_reference=doc_reference,
            handover_to=handover_to,
            parent_group_id=group_id,
        )
        return p1

    return _create_single_period_request(
        db,
        source=source,
        requester_id=requester_id,
        employee_id=employee_id,
        leave_type=leave_type,
        start_at=start_at,
        end_at=end_at,
        day_part=day_part,
        total_days=total_days,
        reason=reason,
        raw_message_id=raw_message_id,
        raw_message_text=raw_message_text,
        llm_extracted_json=llm_extracted_json,
        is_late=is_late,
        is_urgent=is_urgent,
        requires_two_level=two_level,
        advance_notice_violated=adv_violated,
        doc_status=doc_status,
        doc_due_at=doc_due_at,
        doc_reference=doc_reference,
        handover_to=handover_to,
    )


def _create_single_period_request(
    db: Session,
    *,
    source: RequestSource,
    requester_id: uuid.UUID,
    employee_id: uuid.UUID,
    leave_type: LeaveType,
    start_at: datetime,
    end_at: datetime,
    day_part: DayPart,
    total_days: Decimal,
    reason: str | None,
    raw_message_id: uuid.UUID | None,
    raw_message_text: str | None,
    llm_extracted_json: dict | None,
    is_late: bool,
    is_urgent: bool,
    requires_two_level: bool = False,
    advance_notice_violated: bool = False,
    doc_status: str = "not_required",
    doc_due_at: datetime | None = None,
    doc_reference: str | None = None,
    handover_to: str | None = None,
    parent_group_id: uuid.UUID | None = None,
) -> LeaveRequest:
    year, month = get_balance_period(start_at)
    enough, _available = _lock_and_hold_balance(
        db, employee_id=employee_id, leave_type=leave_type, year=year, month=month, requested_days=total_days
    )
    if not enough:
        req = LeaveRequest(
            request_code=f"LR-{secrets.token_hex(4).upper()}",
            source=source,
            requester_id=requester_id,
            employee_id=employee_id,
            leave_type_id=leave_type.id,
            parent_group_id=parent_group_id,
            start_at=start_at,
            end_at=end_at,
            day_part=day_part,
            total_days=total_days,
            reason=reason,
            raw_message_id=raw_message_id,
            raw_message_text=raw_message_text,
            llm_extracted_json=llm_extracted_json,
            is_late_submission=is_late,
            is_urgent=is_urgent,
            requires_two_level=requires_two_level,
            advance_notice_violated=advance_notice_violated,
            doc_status=doc_status,
            doc_due_at=doc_due_at,
            doc_reference=doc_reference.strip() if doc_reference else None,
            handover_to=handover_to.strip() if handover_to else None,
            status=LeaveRequestStatus.PENDING_UNPAID_CONFIRM,
        )
        db.add(req)
        db.flush()
        return req

    held_days = total_days if leave_type.deducts_balance else Decimal("0.00")
    emp_obj = db.get(Employee, employee_id)
    is_director_schedule = bool(
        emp_obj and requester_id == employee_id and has_any_role(emp_obj, UserRole.DIRECTOR)
    )
    if is_director_schedule:
        # Ma trận RBAC mục 1: Giám đốc chỉ tạo lịch vắng, tự xác nhận không cần duyệt
        if held_days > Decimal("0.00"):
            bal = ensure_monthly_balance(db, employee_id=employee_id, leave_type=leave_type, year=year, month=month, lock=True)
            if bal:
                bal.held_days = max(Decimal("0.00"), bal.held_days - held_days)
                bal.used_days += held_days
                bal.version += 1
        req = LeaveRequest(
            request_code=f"LR-{secrets.token_hex(4).upper()}",
            source=source,
            requester_id=requester_id,
            employee_id=employee_id,
            leave_type_id=leave_type.id,
            parent_group_id=parent_group_id,
            start_at=start_at,
            end_at=end_at,
            day_part=day_part,
            total_days=total_days,
            reason=reason or "Lịch vắng Giám đốc",
            raw_message_id=raw_message_id,
            raw_message_text=raw_message_text,
            llm_extracted_json=llm_extracted_json,
            is_late_submission=is_late,
            is_urgent=is_urgent,
            requires_two_level=False,
            advance_notice_violated=False,
            doc_status="not_required",
            handover_to=handover_to.strip() if handover_to else None,
            status=LeaveRequestStatus.APPROVED,
            held_balance_year=year if held_days > 0 else None,
            held_balance_month=month if held_days > 0 else None,
            held_days=held_days,
        )
        db.add(req)
        db.flush()
        return req

    req = LeaveRequest(
        request_code=f"LR-{secrets.token_hex(4).upper()}",
        source=source,
        requester_id=requester_id,
        employee_id=employee_id,
        leave_type_id=leave_type.id,
        parent_group_id=parent_group_id,
        start_at=start_at,
        end_at=end_at,
        day_part=day_part,
        total_days=total_days,
        reason=reason,
        raw_message_id=raw_message_id,
        raw_message_text=raw_message_text,
        llm_extracted_json=llm_extracted_json,
        is_late_submission=is_late,
        is_urgent=is_urgent,
        requires_two_level=requires_two_level,
        advance_notice_violated=advance_notice_violated,
        doc_status=doc_status,
        doc_due_at=doc_due_at,
        doc_reference=doc_reference.strip() if doc_reference else None,
        handover_to=handover_to.strip() if handover_to else None,
        status=LeaveRequestStatus.PENDING_APPROVAL,
        held_balance_year=year if held_days > 0 else None,
        held_balance_month=month if held_days > 0 else None,
        held_days=held_days,
    )
    db.add(req)
    db.flush()
    _create_approval_task(db, req, datetime.now(timezone.utc))
    return req


def confirm_on_behalf_request(
    db: Session, *, request_id: uuid.UUID, employee_id: uuid.UUID, accept: bool
) -> LeaveRequest:
    """Người nghỉ xác nhận đơn do người khác gửi hộ (Hình 4)."""
    req = db.get(LeaveRequest, request_id)
    if not req or req.employee_id != employee_id or req.status != LeaveRequestStatus.PENDING_EMPLOYEE_CONFIRM:
        raise DomainError("Đơn không ở trạng thái chờ người nghỉ xác nhận.")

    if not accept:
        req.status = LeaveRequestStatus.CANCELLED
        db.flush()
        return req

    leave_type = db.get(LeaveType, req.leave_type_id)
    year, month = get_balance_period(req.start_at)
    enough, _ = _lock_and_hold_balance(
        db, employee_id=req.employee_id, leave_type=leave_type, year=year, month=month, requested_days=req.total_days
    )
    if not enough:
        req.status = LeaveRequestStatus.PENDING_UNPAID_CONFIRM
        db.flush()
        return req

    req.held_days = req.total_days if leave_type.deducts_balance else Decimal("0.00")
    req.held_balance_year = year if req.held_days > 0 else None
    req.held_balance_month = month if req.held_days > 0 else None
    req.status = LeaveRequestStatus.PENDING_APPROVAL
    db.flush()
    _create_approval_task(db, req, datetime.now(timezone.utc))
    return req


def confirm_unpaid_split(
    db: Session, *, request_id: uuid.UUID, employee_id: uuid.UUID, accept: bool
) -> list[LeaveRequest]:
    """Khi vượt quỹ phép: đồng ý thì giữ chỗ phần còn lại + tách phần dư sang nghỉ không lương."""
    req = db.get(LeaveRequest, request_id)
    if not req or req.employee_id != employee_id or req.status != LeaveRequestStatus.PENDING_UNPAID_CONFIRM:
        raise DomainError("Đơn không ở trạng thái chờ xác nhận nghỉ không lương.")

    if not accept:
        req.status = LeaveRequestStatus.CANCELLED
        db.flush()
        return [req]

    unpaid_type = db.scalar(
        select(LeaveType).where(LeaveType.category == LeaveCategory.UNPAID_LEAVE, LeaveType.is_active.is_(True))
    )
    if not unpaid_type:
        raise DomainError("Chưa cấu hình loại nghỉ không lương.")

    leave_type = db.get(LeaveType, req.leave_type_id)
    year, month = get_balance_period(req.start_at)
    bal = ensure_monthly_balance(
        db, employee_id=req.employee_id, leave_type=leave_type, year=year, month=month, lock=True
    )
    avail = bal.available_days if bal else Decimal("0.00")
    now = datetime.now(timezone.utc)
    group_id = uuid.uuid4()

    # Trường hợp hết sạch quỹ -> chuyển toàn bộ đơn sang không lương
    if avail <= Decimal("0.00"):
        req.leave_type_id = unpaid_type.id
        req.parent_group_id = group_id
        req.status = LeaveRequestStatus.PENDING_APPROVAL
        db.flush()
        _create_approval_task(db, req, now)
        return [req]

    # Tách thành 2 phần: phần có phép (avail) + phần không lương (total_days - avail)
    unpaid_days = req.total_days - avail
    ratio = float(avail / req.total_days)
    split_at = req.start_at + timedelta(seconds=int((req.end_at - req.start_at).total_seconds() * ratio))

    bal.held_days += avail
    bal.version += 1

    orig_end = req.end_at
    req.end_at = split_at
    req.total_days = avail
    req.held_days = avail
    req.held_balance_year = year
    req.held_balance_month = month
    req.parent_group_id = group_id
    req.status = LeaveRequestStatus.PENDING_APPROVAL
    db.flush()
    _create_approval_task(db, req, now)

    unpaid_req = LeaveRequest(
        request_code=f"LR-{secrets.token_hex(4).upper()}",
        source=req.source,
        requester_id=req.requester_id,
        employee_id=req.employee_id,
        leave_type_id=unpaid_type.id,
        parent_group_id=group_id,
        start_at=split_at,
        end_at=orig_end,
        day_part=DayPart.CUSTOM_HOURS,
        total_days=unpaid_days,
        reason=req.reason,
        raw_message_id=req.raw_message_id,
        raw_message_text=req.raw_message_text,
        is_late_submission=req.is_late_submission,
        is_urgent=req.is_urgent,
        status=LeaveRequestStatus.PENDING_APPROVAL,
    )
    db.add(unpaid_req)
    db.flush()
    _create_approval_task(db, unpaid_req, now)
    return [req, unpaid_req]


def act_on_leave_request(
    db: Session,
    *,
    request_id: uuid.UUID,
    actor_id: uuid.UUID,
    approve: bool,
    reason: str | None = None,
) -> LeaveRequest:
    """Cấp trên / HR duyệt hoặc từ chối đơn (Điều 12: Chặn tự duyệt & hỗ trợ duyệt 2 cấp)."""
    req = db.get(LeaveRequest, request_id)
    if not req or req.status != LeaveRequestStatus.PENDING_APPROVAL:
        raise DomainError("Đơn không ở trạng thái chờ duyệt.")

    if actor_id == req.employee_id:
        raise DomainError("Theo Quy chế Điều 12.1, không được tự phê duyệt đơn nghỉ của chính mình.")

    task = db.scalar(
        select(ApprovalTask).where(
            ApprovalTask.leave_request_id == req.id,
            ApprovalTask.status == ApprovalTaskStatus.PENDING,
        )
    )
    actor = db.get(Employee, actor_id)
    is_hr_or_dir = bool(actor and has_any_role(actor, UserRole.HR, UserRole.DIRECTOR))
    if not task or (task.assigned_to != actor_id and not is_hr_or_dir):
        raise DomainError("Bạn không có quyền duyệt đơn này tại bước hiện tại.")

    if not approve and not (reason and reason.strip()):
        raise DomainError("Từ chối đơn bắt buộc phải kèm lý do.")

    now = datetime.now(timezone.utc)
    before = {"status": req.status.value, "held_days": str(req.held_days), "step": task.step_order}
    req.sla_paused = False

    if approve:
        # Kiểm tra xem có cần bước duyệt tiếp theo (duyệt 2 cấp khi >= 3 ngày hoặc vượt 3 ngày/tháng)
        next_step = task.step_order + 1
        emp = db.get(Employee, req.employee_id)
        next_approver_id = None
        if emp and (req.requires_two_level or task.step_order >= 1):
            candidate = _find_approver_for_step(
                db, emp, step_order=next_step, exclude_ids={req.employee_id, actor_id, task.assigned_to}
            )
            if req.requires_two_level and candidate and task.step_order == 1:
                next_approver_id = candidate

        if next_approver_id:
            task.status = ApprovalTaskStatus.APPROVED
            task.acted_by = actor_id
            task.acted_at = now
            task.decision_reason = reason or "Đã duyệt Cấp 1"
            _create_approval_task(
                db, req, now, step_order=next_step, exclude_ids={req.employee_id, actor_id, task.assigned_to}
            )
            db.flush()
            write_audit_log(
                db,
                actor_id=actor_id,
                actor_type="manager",
                action="leave_request_step1_approved",
                entity_type="leave_request",
                entity_id=req.id,
                before_value=before,
                after_value={"status": req.status.value, "next_step": next_step},
                reason=reason,
            )
            return req

        if req.held_days > Decimal("0.00") and req.held_balance_year and req.held_balance_month:
            bal = _get_request_balance_row(db, req, lock=True)
            if bal:
                bal.held_days = max(Decimal("0.00"), bal.held_days - req.held_days)
                bal.used_days += req.held_days
                bal.version += 1
        req.status = LeaveRequestStatus.APPROVED
        task.status = ApprovalTaskStatus.APPROVED
        db.flush()

        # Nếu duyệt muộn cho ngày đã chạy đối chiếu -> tự đối chiếu lại hoặc ghi bút toán bù nếu kỳ đã khóa
        from app.core.enums import PayrollPeriodStatus
        from app.models.payroll import PayrollPeriod, ShiftReconciliation
        from app.services import reconciliation_service

        s_d = (req.start_at if req.start_at.tzinfo else req.start_at.replace(tzinfo=timezone.utc)).astimezone(VN_TZ).date()
        e_d = (req.end_at if req.end_at.tzinfo else req.end_at.replace(tzinfo=timezone.utc)).astimezone(VN_TZ).date()
        ltype = db.get(LeaveType, req.leave_type_id)
        cur_d = s_d
        while cur_d <= e_d:
            period = db.scalar(select(PayrollPeriod).where(PayrollPeriod.start_date <= cur_d, PayrollPeriod.end_date >= cur_d))
            if period and period.status == PayrollPeriodStatus.OPEN:
                if db.scalar(select(ShiftReconciliation).where(ShiftReconciliation.employee_id == req.employee_id, ShiftReconciliation.work_date == cur_d)):
                    reconciliation_service.reconcile_shift(db, employee_id=req.employee_id, work_date=cur_d)
            elif period and period.status == PayrollPeriodStatus.LOCKED:
                try:
                    delta = Decimal("1.00") if (ltype and ltype.is_paid) else Decimal("0.00")
                    reconciliation_service.handle_leave_change_for_period(
                        db,
                        employee_id=req.employee_id,
                        work_date=cur_d,
                        leave_request_id=req.id,
                        delta_work_units=delta,
                        actor_id=actor_id,
                        reason=f"Duyệt đơn muộn {req.request_code} sau khi chốt kỳ {period.period_code}",
                    )
                except DomainError:
                    pass
            cur_d += timedelta(days=1)
    else:
        _release_held_balance(db, req)
        req.status = LeaveRequestStatus.REJECTED
        task.status = ApprovalTaskStatus.REJECTED

    task.acted_by = actor_id
    task.acted_at = now
    task.decision_reason = reason
    db.flush()

    write_audit_log(
        db,
        actor_id=actor_id,
        actor_type="manager",
        action="leave_request_approved" if approve else "leave_request_rejected",
        entity_type="leave_request",
        entity_id=req.id,
        before_value=before,
        after_value={"status": req.status.value},
        reason=reason,
    )
    return req


def submit_leave_document(
    db: Session, *, request_id: uuid.UUID, actor_id: uuid.UUID, doc_reference: str
) -> LeaveRequest:
    """Điều 8.1: Bổ sung chứng từ y tế/việc riêng (SL/PR) tối đa 3 ngày làm việc."""
    req = db.get(LeaveRequest, request_id)
    if not req:
        raise DomainError("Không tìm thấy đơn nghỉ.")
    if not doc_reference or not doc_reference.strip():
        raise DomainError("Vui lòng nhập mã hồ sơ / liên kết chứng từ.")
    actor = db.get(Employee, actor_id)
    if actor_id != req.employee_id and not (actor and has_any_role(actor, UserRole.HR)):
        raise DomainError("Bạn không có quyền bổ sung chứng từ cho đơn này.")
    before = {"doc_status": req.doc_status, "doc_reference": req.doc_reference}
    req.doc_reference = doc_reference.strip()
    req.doc_status = "submitted"
    db.flush()
    write_audit_log(
        db,
        actor_id=actor_id,
        actor_type="employee" if actor_id == req.employee_id else "hr",
        action="leave_document_submitted",
        entity_type="leave_request",
        entity_id=req.id,
        before_value=before,
        after_value={"doc_status": req.doc_status, "doc_reference": req.doc_reference},
    )
    return req


def verify_leave_document(
    db: Session, *, request_id: uuid.UUID, actor_id: uuid.UUID, approve: bool, note: str | None = None
) -> LeaveRequest:
    """Ma trận mục 3 & Nguyên tắc 1: HR kiểm duyệt chứng từ hợp lệ, cấm tự kiểm duyệt."""
    req = db.get(LeaveRequest, request_id)
    if not req:
        raise DomainError("Không tìm thấy đơn nghỉ.")
    if actor_id == req.employee_id:
        raise DomainError("Theo nguyên tắc RBAC, không được tự kiểm duyệt chứng từ của chính mình.")
    before = {"doc_status": req.doc_status}
    req.doc_status = "verified" if approve else "pending_doc"
    db.flush()
    write_audit_log(
        db,
        actor_id=actor_id,
        actor_type="hr",
        action="leave_document_verified" if approve else "leave_document_rejected",
        entity_type="leave_request",
        entity_id=req.id,
        before_value=before,
        after_value={"doc_status": req.doc_status},
        reason=note,
    )
    return req


def cancel_leave_request(db: Session, *, request_id: uuid.UUID, actor_id: uuid.UUID, reason: str) -> LeaveRequest:
    """Hủy đơn: hoàn giữ chỗ quỹ phép (nếu đang pending) hoặc hoàn used_days (nếu đã approved)."""
    req = db.get(LeaveRequest, request_id)
    if not req or req.status in (LeaveRequestStatus.CANCELLED, LeaveRequestStatus.REJECTED, LeaveRequestStatus.EXPIRED):
        raise DomainError("Đơn không thể hủy ở trạng thái hiện tại.")

    before = {"status": req.status.value}
    if req.status == LeaveRequestStatus.PENDING_APPROVAL:
        _release_held_balance(db, req)
        pending_tasks = db.scalars(
            select(ApprovalTask).where(
                ApprovalTask.leave_request_id == req.id,
                ApprovalTask.status == ApprovalTaskStatus.PENDING,
            )
        ).all()
        for t in pending_tasks:
            t.status = ApprovalTaskStatus.CANCELLED
    elif req.status == LeaveRequestStatus.APPROVED and req.held_days > Decimal("0.00") and req.held_balance_year and req.held_balance_month:
        bal = _get_request_balance_row(db, req, lock=True)
        if bal:
            bal.used_days = max(Decimal("0.00"), bal.used_days - req.held_days)
            bal.version += 1
        req.held_days = Decimal("0.00")

    req.status = LeaveRequestStatus.CANCELLED
    db.flush()
    write_audit_log(
        db,
        actor_id=actor_id,
        actor_type="employee",
        action="leave_request_cancelled",
        entity_type="leave_request",
        entity_id=req.id,
        before_value=before,
        after_value={"status": req.status.value},
        reason=reason,
    )
    return req


def process_overdue_approval_tasks(db: Session, *, now: datetime | None = None) -> dict[str, int]:
    """Quá hạn -> nhắc theo Quy chế, quá giới hạn thì leo thang; đồng thời gắn cờ chứng từ quá hạn."""
    current = now or datetime.now(timezone.utc)
    max_reminders = policy_service.get_int(db, "max_approval_reminders")
    overdue_tasks = db.scalars(
        select(ApprovalTask).where(
            ApprovalTask.status == ApprovalTaskStatus.PENDING,
            ApprovalTask.due_at < current,
        )
    ).all()

    reminded = 0
    escalated = 0
    for task in overdue_tasks:
        req_check = db.get(LeaveRequest, task.leave_request_id)
        if req_check and req_check.sla_paused:
            continue
        if task.reminded_count < max_reminders:
            task.reminded_count += 1
            task.last_reminded_at = current
            reminded += 1
        else:
            current_approver = db.get(Employee, task.assigned_to)
            req = db.get(LeaveRequest, task.leave_request_id)
            next_mgr = (
                current_approver.manager_id
                if (current_approver and current_approver.manager_id and (not req or current_approver.manager_id != req.employee_id))
                else None
            )
            if next_mgr:
                task.status = ApprovalTaskStatus.ESCALATED
                new_task = ApprovalTask(
                    leave_request_id=task.leave_request_id,
                    step_order=task.step_order + 1,
                    assigned_to=next_mgr,
                    status=ApprovalTaskStatus.PENDING,
                    due_at=calculate_working_due_at(db, current),
                    escalation_level=task.escalation_level + 1,
                )
                db.add(new_task)
                escalated += 1
            elif not task.escalated_to_hr:
                task.escalated_to_hr = True
                task.escalation_level += 1
                escalated += 1

    overdue_docs = db.scalars(
        select(LeaveRequest).where(
            LeaveRequest.doc_status == "pending_doc",
            LeaveRequest.doc_due_at.is_not(None),
            LeaveRequest.doc_due_at < current,
        )
    ).all()
    for r in overdue_docs:
        r.doc_status = "overdue"
    db.flush()
    return {"reminded": reminded, "escalated": escalated, "overdue_docs": len(overdue_docs)}


def ask_more_on_leave(
    db: Session, *, request_id: uuid.UUID, actor_id: uuid.UUID, note: str
) -> LeaveRequest:
    """Quản lý/HR yêu cầu làm rõ thêm thông tin đơn -> tạm dừng đồng hồ SLA."""
    req = db.get(LeaveRequest, request_id)
    if not req or req.status != LeaveRequestStatus.PENDING_APPROVAL:
        raise DomainError("Chỉ yêu cầu làm rõ với đơn đang chờ duyệt.")
    req.sla_paused = True
    req.clarification_note = note.strip() or "Quản lý yêu cầu bổ sung thông tin làm rõ."
    db.flush()
    write_audit_log(
        db,
        actor_id=actor_id,
        actor_type="manager",
        action="leave_request_ask_more",
        entity_type="leave_request",
        entity_id=req.id,
        after_value={"sla_paused": True, "clarification_note": req.clarification_note},
        reason=req.clarification_note,
    )
    return req


def reply_leave_clarification(
    db: Session, *, request_id: uuid.UUID, employee_id: uuid.UUID, reply: str
) -> LeaveRequest:
    """Nhân viên phản hồi làm rõ -> khôi phục đồng hồ SLA để duyệt tiếp."""
    req = db.get(LeaveRequest, request_id)
    if not req or req.employee_id != employee_id or req.status != LeaveRequestStatus.PENDING_APPROVAL:
        raise DomainError("Đơn không hợp lệ để phản hồi làm rõ.")
    req.sla_paused = False
    req.reason = f"{req.reason or ''} | Làm rõ: {reply.strip()}".strip(" |")
    task = db.scalar(
        select(ApprovalTask).where(
            ApprovalTask.leave_request_id == req.id,
            ApprovalTask.status == ApprovalTaskStatus.PENDING,
        )
    )
    if task:
        task.due_at = calculate_working_due_at(db, datetime.now(timezone.utc))
    db.flush()
    return req
