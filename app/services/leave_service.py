import secrets
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.enums import ApprovalTaskStatus, DayPart, EmploymentStatus, LeaveCategory, LeaveRequestStatus, RequestSource
from app.models.leave import ApprovalTask, LeaveRequest
from app.models.org import Delegation, Employee
from app.models.shift import HolidayCalendar, LeaveBalance, LeaveType
from app.services.audit_service import write_audit_log
from app.services.onboarding_service import DomainError

VN_TZ = timezone(timedelta(hours=7))


def get_balance_period(dt: datetime) -> tuple[int, int]:
    """Lấy (năm, tháng) theo giờ Việt Nam (+07:00) cho kỳ quỹ phép."""
    aware = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    local = aware.astimezone(VN_TZ)
    return local.year, local.month


def calculate_working_due_at(
    db: Session,
    start_time: datetime,
    work_hours: int | None = None,
) -> datetime:
    """Tính hạn duyệt theo giờ làm việc, bỏ qua cuối tuần (T7, CN) và ngày lễ."""
    hours_left = work_hours if work_hours is not None else settings.approval_sla_work_hours
    holidays = set(db.scalars(select(HolidayCalendar.holiday_date)).all())
    cursor = start_time if start_time.tzinfo else start_time.replace(tzinfo=timezone.utc)

    while hours_left > 0:
        cursor += timedelta(hours=1)
        if cursor.weekday() >= 5 or cursor.date() in holidays:
            continue
        if 8 <= cursor.hour < 17:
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
    """Đảm bảo nhân viên active có dòng quỹ phép của tháng (mặc định 3 ngày/tháng, không cộng dồn)."""
    bal_type = _resolve_balance_leave_type(db, leave_type)
    bal = _get_balance_row(
        db, employee_id=employee_id, leave_type_id=bal_type.id, year=year, month=month, lock=lock
    )
    if bal or not leave_type.deducts_balance:
        return bal

    emp = db.get(Employee, employee_id)
    if not emp or emp.status != EmploymentStatus.ACTIVE:
        return None

    quota = total_days if total_days is not None else settings.monthly_leave_days
    bal = LeaveBalance(
        employee_id=employee_id,
        leave_type_id=bal_type.id,
        year=year,
        month=month,
        total_days=quota,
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


def _create_approval_task(db: Session, req: LeaveRequest, now: datetime) -> ApprovalTask:
    emp = db.get(Employee, req.employee_id)
    if not emp:
        raise DomainError("Không tìm thấy nhân viên.")

    approver_id = emp.manager_id
    if not approver_id:
        from app.core.enums import UserRole

        preferred_roles = (
            [UserRole.HR, UserRole.ADMIN]
            if emp.role in (UserRole.MANAGER, UserRole.HR, UserRole.ADMIN)
            else [UserRole.MANAGER, UserRole.HR, UserRole.ADMIN]
        )
        fallback = db.scalar(
            select(Employee)
            .where(
                Employee.status == EmploymentStatus.ACTIVE,
                Employee.role.in_(preferred_roles),
                Employee.id != emp.id,
            )
            .order_by(Employee.employee_code)
        )
        if not fallback:
            fallback = db.scalar(
                select(Employee).where(
                    Employee.status == EmploymentStatus.ACTIVE,
                    Employee.role.in_([UserRole.HR, UserRole.ADMIN]),
                )
            )
        if not fallback:
            raise DomainError("Nhân viên chưa có cấp trên trực tiếp để duyệt đơn.")
        approver_id = fallback.id

    assigned_to, delegated_from = resolve_effective_approver(db, approver_id, now)
    task = ApprovalTask(
        leave_request_id=req.id,
        step_order=1,
        assigned_to=assigned_to,
        delegated_from_id=delegated_from,
        status=ApprovalTaskStatus.PENDING,
        due_at=calculate_working_due_at(db, now),
    )
    db.add(task)
    db.flush()
    return task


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
) -> LeaveRequest:
    """Luồng 4 & 5: Kiểm tra người gửi hộ -> trùng đơn -> giữ chỗ quỹ phép -> tạo đơn chờ duyệt."""
    if end_at <= start_at:
        raise DomainError("Thời gian kết thúc phải sau thời gian bắt đầu.")

    from app.core.enums import EmploymentStatus

    target_emp = db.get(Employee, employee_id)
    if not target_emp or target_emp.status != EmploymentStatus.ACTIVE:
        raise DomainError("Nhân viên chưa được kích hoạt hoặc đã nghỉ việc.")

    leave_type = db.scalar(
        select(LeaveType).where(LeaveType.code == leave_type_code, LeaveType.is_active.is_(True))
    )
    if not leave_type:
        raise DomainError(f"Loại nghỉ '{leave_type_code}' không tồn tại.")

    now = datetime.now(timezone.utc)
    start_cmp = start_at if start_at.tzinfo else start_at.replace(tzinfo=timezone.utc)
    is_late = start_cmp < now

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
            status=LeaveRequestStatus.PENDING_EMPLOYEE_CONFIRM,
        )
        db.add(req)
        db.flush()
        return req

    # 2. Kiểm tra trùng đơn & giữ chỗ quỹ phép tháng
    _check_overlapping_leave(db, employee_id=employee_id, start_at=start_at, end_at=end_at)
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
            status=LeaveRequestStatus.PENDING_UNPAID_CONFIRM,
        )
        db.add(req)
        db.flush()
        return req

    held_days = total_days if leave_type.deducts_balance else Decimal("0.00")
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
        status=LeaveRequestStatus.PENDING_APPROVAL,
        held_balance_year=year if held_days > 0 else None,
        held_balance_month=month if held_days > 0 else None,
        held_days=held_days,
    )
    db.add(req)
    db.flush()
    _create_approval_task(db, req, now)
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
    """Cấp trên (hoặc người được ủy quyền) duyệt / từ chối đơn (Hình 5)."""
    req = db.get(LeaveRequest, request_id)
    if not req or req.status != LeaveRequestStatus.PENDING_APPROVAL:
        raise DomainError("Đơn không ở trạng thái chờ duyệt.")

    task = db.scalar(
        select(ApprovalTask).where(
            ApprovalTask.leave_request_id == req.id,
            ApprovalTask.status == ApprovalTaskStatus.PENDING,
        )
    )
    actor = db.get(Employee, actor_id)
    from app.core.enums import UserRole

    is_hr_or_admin = bool(actor and actor.role in (UserRole.HR, UserRole.ADMIN))
    if not task or (task.assigned_to != actor_id and not is_hr_or_admin):
        raise DomainError("Bạn không có quyền duyệt đơn này tại bước hiện tại.")

    if not approve and not (reason and reason.strip()):
        raise DomainError("Từ chối đơn bắt buộc phải kèm lý do.")

    now = datetime.now(timezone.utc)
    before = {"status": req.status.value, "held_days": str(req.held_days)}

    if approve:
        if req.held_days > Decimal("0.00") and req.held_balance_year and req.held_balance_month:
            bal = _get_request_balance_row(db, req, lock=True)
            if bal:
                bal.held_days = max(Decimal("0.00"), bal.held_days - req.held_days)
                bal.used_days += req.held_days
                bal.version += 1
        req.status = LeaveRequestStatus.APPROVED
        task.status = ApprovalTaskStatus.APPROVED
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
    """Quá hạn -> nhắc tối đa 2 lần, quá 2 lần thì leo thang lên cấp trên của người duyệt."""
    current = now or datetime.now(timezone.utc)
    overdue_tasks = db.scalars(
        select(ApprovalTask).where(
            ApprovalTask.status == ApprovalTaskStatus.PENDING,
            ApprovalTask.due_at < current,
        )
    ).all()

    reminded = 0
    escalated = 0
    for task in overdue_tasks:
        if task.reminded_count < settings.max_approval_reminders:
            task.reminded_count += 1
            task.last_reminded_at = current
            reminded += 1
        else:
            current_approver = db.get(Employee, task.assigned_to)
            if current_approver and current_approver.manager_id:
                task.status = ApprovalTaskStatus.ESCALATED
                new_task = ApprovalTask(
                    leave_request_id=task.leave_request_id,
                    step_order=task.step_order + 1,
                    assigned_to=current_approver.manager_id,
                    status=ApprovalTaskStatus.PENDING,
                    due_at=calculate_working_due_at(db, current),
                    escalation_level=task.escalation_level + 1,
                )
                db.add(new_task)
                escalated += 1
    db.flush()
    return {"reminded": reminded, "escalated": escalated}
