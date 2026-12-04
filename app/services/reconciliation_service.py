import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.enums import (
    EmploymentStatus,
    LeaveCategory,
    LeaveRequestStatus,
    PayrollPeriodStatus,
    ShiftReconciliationStatus,
    ZaloLinkStatus,
)
from app.models.attendance import ManualAttendanceLog, RawScanLog
from app.models.leave import LeaveRequest
from app.models.org import Employee, FaceVector, ZaloLink
from app.models.payroll import PayrollPeriod, PeriodAdjustmentEntry, ShiftReconciliation
from app.models.shift import EmployeeSchedule, HolidayCalendar, LeaveType, Shift
from app.services import policy_service
from app.services.audit_service import write_audit_log
from app.services.onboarding_service import DomainError


def _fmt_vn_time(dt: datetime | None) -> str:
    if not dt:
        return "--:--"
    aware = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return aware.astimezone(ZoneInfo("Asia/Ho_Chi_Minh")).strftime("%H:%M")


def _build_explanation(
    *,
    status: ShiftReconciliationStatus,
    worked_units: Decimal,
    shift: Shift | None,
    first_in: datetime | None,
    last_out: datetime | None,
    late_minutes: int,
    early_minutes: int,
    leave_code: str | None = None,
    holiday_name: str | None = None,
) -> str:
    shift_str = (
        f"ca {shift.start_time.strftime('%H:%M')}-{shift.end_time.strftime('%H:%M')} (trễ tối đa {shift.grace_late_minutes}p)"
        if shift
        else "ngày nghỉ"
    )
    if status == ShiftReconciliationStatus.HOLIDAY_OFF:
        return f"Ngày nghỉ theo lịch{f' ({holiday_name})' if holiday_name else ''}, công {worked_units}."
    if status == ShiftReconciliationStatus.BUSINESS_TRIP:
        return f"Đi công tác theo đơn {leave_code or ''}, tính đủ {worked_units} công."
    if status == ShiftReconciliationStatus.CONFLICT:
        return f"Mâu thuẫn: có đơn nghỉ cả ca {leave_code or ''} nhưng vẫn phát sinh quét mặt lúc {_fmt_vn_time(first_in)}."
    if status == ShiftReconciliationStatus.EXCEEDED_LEAVE_WINDOW:
        return f"Vượt khung đơn {leave_code or ''}: quét vào lúc {_fmt_vn_time(first_in)}, muộn {late_minutes}p sau giờ kết thúc đơn."
    if status == ShiftReconciliationStatus.APPROVED_LEAVE:
        return f"Nghỉ theo đơn đã duyệt {leave_code or ''}, công {worked_units}."
    if status == ShiftReconciliationStatus.PENDING_EXPLANATION:
        if first_in:
            return f"Chỉ có 1 lượt quét lúc {_fmt_vn_time(first_in)} ({shift_str}), đang chờ giải trình hoặc bổ sung đơn."
        return f"Chưa có lượt quét mặt trong {shift_str}, đang chờ giải trình hoặc bổ sung đơn."
    if status == ShiftReconciliationStatus.UNEXCUSED_ABSENCE:
        return f"Vắng không phép: không có log chấm công trong {shift_str} và đã quá hạn giải trình."
    if status == ShiftReconciliationStatus.MISSING_PUNCH:
        return f"Thiếu 1 đầu quét (chỉ ghi nhận lúc {_fmt_vn_time(first_in)}) trong {shift_str} và quá hạn giải trình."
    if status == ShiftReconciliationStatus.LATE_OR_EARLY:
        return (
            f"Đi muộn {late_minutes}p / Về sớm {early_minutes}p: "
            f"vào {_fmt_vn_time(first_in)}, ra {_fmt_vn_time(last_out)} ({shift_str})."
        )
    return f"Đủ công ({worked_units}): vào {_fmt_vn_time(first_in)}, ra {_fmt_vn_time(last_out)} ({shift_str})."


def _shift_window(work_date: date, shift: Shift) -> tuple[datetime, datetime, datetime, datetime]:
    start_dt = datetime.combine(work_date, shift.start_time, tzinfo=timezone.utc)
    end_date = work_date + timedelta(days=1) if shift.crosses_midnight else work_date
    end_dt = datetime.combine(end_date, shift.end_time, tzinfo=timezone.utc)
    win_start = start_dt - timedelta(minutes=shift.checkin_window_before_m)
    win_end = end_dt + timedelta(minutes=shift.checkout_window_after_m)
    return start_dt, end_dt, win_start, win_end


def reconcile_shift(
    db: Session,
    *,
    employee_id: uuid.UUID,
    work_date: date,
    now: datetime | None = None,
    only_completed: bool = False,
) -> ShiftReconciliation | None:
    """
    Luồng 6: Đối chiếu khung ca idempotent -> phân loại đúng 10 trạng thái.
    Nếu only_completed=True, bỏ qua ca chưa kết thúc khung đóng ca (vd ca đêm đang làm lúc 23:30).
    """
    current = now or datetime.now(timezone.utc)
    period = db.scalar(
        select(PayrollPeriod).where(PayrollPeriod.start_date <= work_date, PayrollPeriod.end_date >= work_date)
    )
    if not period:
        raise DomainError(f"Chưa khởi tạo kỳ công chứa ngày {work_date}.")
    if period.status == PayrollPeriodStatus.LOCKED:
        raise DomainError("Kỳ công đã khóa; không được sửa ngược, hãy tạo bút toán điều chỉnh sang kỳ sau.")

    schedule = db.scalar(
        select(EmployeeSchedule).where(
            EmployeeSchedule.employee_id == employee_id,
            EmployeeSchedule.work_date == work_date,
        )
    )
    holiday = db.scalar(select(HolidayCalendar).where(HolidayCalendar.holiday_date == work_date))

    shift = db.get(Shift, schedule.shift_id) if schedule and schedule.shift_id else None
    is_day_off = bool(holiday) or (schedule.is_day_off if schedule else work_date.weekday() >= 5)

    existing = db.scalar(
        select(ShiftReconciliation).where(
            ShiftReconciliation.employee_id == employee_id,
            ShiftReconciliation.work_date == work_date,
            ShiftReconciliation.shift_id == (shift.id if shift else None),
        )
    )

    def _upsert(
        *,
        status: ShiftReconciliationStatus,
        worked_units: Decimal,
        first_in: datetime | None = None,
        last_out: datetime | None = None,
        leave_request_id: uuid.UUID | None = None,
        late_minutes: int = 0,
        early_minutes: int = 0,
        explanation_due: datetime | None = None,
        leave_code: str | None = None,
    ) -> ShiftReconciliation:
        explanation_text = _build_explanation(
            status=status,
            worked_units=worked_units,
            shift=shift,
            first_in=first_in,
            last_out=last_out,
            late_minutes=late_minutes,
            early_minutes=early_minutes,
            leave_code=leave_code,
            holiday_name=holiday.name if holiday else None,
        )
        if existing:
            existing.status = status
            existing.worked_units = worked_units
            existing.first_in_time = first_in
            existing.last_out_time = last_out
            existing.leave_request_id = leave_request_id
            existing.late_minutes = late_minutes
            existing.early_leave_minutes = early_minutes
            existing.explanation_due_at = explanation_due
            existing.explanation_text = explanation_text
            existing.reconciled_at = current
            db.flush()
            return existing
        rec = ShiftReconciliation(
            payroll_period_id=period.id,
            employee_id=employee_id,
            work_date=work_date,
            shift_id=shift.id if shift else None,
            first_in_time=first_in,
            last_out_time=last_out,
            leave_request_id=leave_request_id,
            status=status,
            worked_units=worked_units,
            late_minutes=late_minutes,
            early_leave_minutes=early_minutes,
            explanation_due_at=explanation_due,
            explanation_text=explanation_text,
            reconciled_at=current,
        )
        db.add(rec)
        db.flush()
        return rec

    # 0. Giám đốc / Tài khoản hệ thống miễn chấm công theo Ma trận RBAC
    emp_obj = db.get(Employee, employee_id)
    if emp_obj and (emp_obj.exempt_attendance or emp_obj.is_system_account):
        rec_exempt = _upsert(
            status=ShiftReconciliationStatus.HOLIDAY_OFF,
            worked_units=Decimal("1.00") if emp_obj.exempt_attendance else Decimal("0.00"),
        )
        rec_exempt.explanation_text = "Miễn chấm công theo Quy chế."
        db.flush()
        return rec_exempt

    # 1. Ngày nghỉ / lễ
    if is_day_off or shift is None:
        return _upsert(
            status=ShiftReconciliationStatus.HOLIDAY_OFF,
            worked_units=Decimal("1.00") if (holiday and holiday.is_paid) else Decimal("0.00"),
        )

    start_dt, end_dt, win_start, win_end = _shift_window(work_date, shift)
    cmp_now = current if current.tzinfo else current.replace(tzinfo=timezone.utc)
    if only_completed and cmp_now < win_end:
        return None

    # Thu thập log quét hợp lệ + log sửa tay
    scans = db.scalars(
        select(RawScanLog)
        .where(
            RawScanLog.employee_id == employee_id,
            RawScanLog.is_suppressed_dup.is_(False),
            RawScanLog.device_time >= win_start,
            RawScanLog.device_time <= win_end,
        )
        .order_by(RawScanLog.device_time.asc())
    ).all()
    manual_logs = db.scalars(
        select(ManualAttendanceLog).where(
            ManualAttendanceLog.employee_id == employee_id,
            ManualAttendanceLog.work_date == work_date,
            ManualAttendanceLog.shift_id == shift.id,
        )
    ).all()

    punch_times: list[datetime] = []
    for s in scans:
        dt = s.device_time if s.device_time.tzinfo else s.device_time.replace(tzinfo=timezone.utc)
        punch_times.append(dt)
    for m in manual_logs:
        dt = m.adjusted_time if m.adjusted_time.tzinfo else m.adjusted_time.replace(tzinfo=timezone.utc)
        punch_times.append(dt)
    punch_times.sort()

    first_in = punch_times[0] if len(punch_times) >= 1 else None
    last_out = punch_times[-1] if len(punch_times) >= 2 else None

    # Đơn có hiệu lực trong khung ca
    approved_leave = db.scalar(
        select(LeaveRequest).where(
            LeaveRequest.employee_id == employee_id,
            LeaveRequest.status == LeaveRequestStatus.APPROVED,
            LeaveRequest.start_at < end_dt,
            LeaveRequest.end_at > start_dt,
        )
    )

    if approved_leave:
        ltype = db.get(LeaveType, approved_leave.leave_type_id)
        # 2. Công tác: không cần log camera
        if ltype and ltype.category == LeaveCategory.BUSINESS_TRIP:
            return _upsert(
                status=ShiftReconciliationStatus.BUSINESS_TRIP,
                worked_units=shift.work_units,
                first_in=first_in,
                last_out=last_out,
                leave_request_id=approved_leave.id,
                leave_code=approved_leave.request_code,
            )

        leave_start = (
            approved_leave.start_at
            if approved_leave.start_at.tzinfo
            else approved_leave.start_at.replace(tzinfo=timezone.utc)
        )
        leave_end = (
            approved_leave.end_at
            if approved_leave.end_at.tzinfo
            else approved_leave.end_at.replace(tzinfo=timezone.utc)
        )
        covers_full_shift = leave_start <= start_dt and leave_end >= end_dt

        # 3. Mâu thuẫn: Đơn nghỉ cả ca nhưng vẫn có log camera
        if covers_full_shift and punch_times:
            return _upsert(
                status=ShiftReconciliationStatus.CONFLICT,
                worked_units=Decimal("0.00"),
                first_in=first_in,
                last_out=last_out,
                leave_request_id=approved_leave.id,
                leave_code=approved_leave.request_code,
            )

        # 4 & 5. Đơn nửa ngày / theo giờ vs vượt khung đơn
        if not covers_full_shift and first_in:
            if leave_start <= start_dt and first_in > leave_end + timedelta(minutes=shift.grace_late_minutes):
                late_m = int((first_in - leave_end).total_seconds() // 60)
                return _upsert(
                    status=ShiftReconciliationStatus.EXCEEDED_LEAVE_WINDOW,
                    worked_units=shift.work_units * Decimal("0.5"),
                    first_in=first_in,
                    last_out=last_out,
                    leave_request_id=approved_leave.id,
                    late_minutes=late_m,
                    leave_code=approved_leave.request_code,
                )

        paid_units = shift.work_units if (ltype and ltype.is_paid) else Decimal("0.00")
        return _upsert(
            status=ShiftReconciliationStatus.APPROVED_LEAVE,
            worked_units=paid_units,
            first_in=first_in,
            last_out=last_out,
            leave_request_id=approved_leave.id,
            leave_code=approved_leave.request_code,
        )

    # Không có đơn -> kiểm tra log chấm công
    deadline_hours = policy_service.get_int(db, "explanation_deadline_hours")
    min_gap_m = policy_service.get_int(db, "min_punch_gap_minutes")
    explanation_deadline = end_dt + timedelta(hours=deadline_hours)

    # 6 & 7. Không có log nào
    if not punch_times:
        if current <= explanation_deadline:
            return _upsert(
                status=ShiftReconciliationStatus.PENDING_EXPLANATION,
                worked_units=Decimal("0.00"),
                explanation_due=explanation_deadline,
            )
        return _upsert(status=ShiftReconciliationStatus.UNEXCUSED_ABSENCE, worked_units=Decimal("0.00"))

    # 8. Chỉ có 1 lần quét (hoặc nhiều quét sát nhau < min_gap_m -> thiếu 1 đầu)
    single_punch_gap = len(punch_times) >= 2 and (last_out - first_in).total_seconds() < min_gap_m * 60
    if len(punch_times) == 1 or single_punch_gap:
        if current <= explanation_deadline:
            return _upsert(
                status=ShiftReconciliationStatus.PENDING_EXPLANATION,
                worked_units=Decimal("0.00"),
                first_in=first_in,
                explanation_due=explanation_deadline,
            )
        return _upsert(
            status=ShiftReconciliationStatus.MISSING_PUNCH,
            worked_units=Decimal("0.00"),
            first_in=first_in,
        )

    # 9 & 10. Đủ 2 đầu quét -> kiểm tra đi muộn / về sớm
    late_minutes = max(0, int((first_in - start_dt).total_seconds() // 60))
    early_minutes = max(0, int((end_dt - last_out).total_seconds() // 60))

    if late_minutes > shift.grace_late_minutes or early_minutes > shift.grace_early_minutes:
        return _upsert(
            status=ShiftReconciliationStatus.LATE_OR_EARLY,
            worked_units=shift.work_units,
            first_in=first_in,
            last_out=last_out,
            late_minutes=late_minutes,
            early_minutes=early_minutes,
        )

    return _upsert(
        status=ShiftReconciliationStatus.SUFFICIENT,
        worked_units=shift.work_units,
        first_in=first_in,
        last_out=last_out,
    )


def lock_payroll_period(db: Session, *, period_id: uuid.UUID, hr_id: uuid.UUID) -> PayrollPeriod:
    """Chốt công tháng: khóa kỳ, mọi thay đổi sau đó phải đi qua bút toán điều chỉnh."""
    period = db.get(PayrollPeriod, period_id)
    if not period or period.status == PayrollPeriodStatus.LOCKED:
        raise DomainError("Kỳ công không tồn tại hoặc đã khóa.")

    period.status = PayrollPeriodStatus.LOCKED
    period.locked_by = hr_id
    period.locked_at = datetime.now(timezone.utc)
    db.flush()
    write_audit_log(
        db,
        actor_id=hr_id,
        actor_type="hr",
        action="payroll_period_locked",
        entity_type="payroll_period",
        entity_id=period.id,
        after_value={"period_code": period.period_code, "status": "locked"},
    )
    return period


def handle_leave_change_for_period(
    db: Session,
    *,
    employee_id: uuid.UUID,
    work_date: date,
    leave_request_id: uuid.UUID,
    delta_work_units: Decimal,
    actor_id: uuid.UUID,
    reason: str,
) -> dict:
    """Luồng 5: Kỳ chưa khóa -> đối chiếu lại khung ca; Kỳ đã khóa -> tạo bút toán điều chỉnh sang kỳ sau."""
    period = db.scalar(
        select(PayrollPeriod).where(PayrollPeriod.start_date <= work_date, PayrollPeriod.end_date >= work_date)
    )
    if not period:
        raise DomainError("Không tìm thấy kỳ công cho ngày làm việc này.")

    if period.status == PayrollPeriodStatus.OPEN:
        rec = reconcile_shift(db, employee_id=employee_id, work_date=work_date)
        return {"mode": "reconciled", "reconciliation_id": rec.id, "status": rec.status.value}

    next_open_period = db.scalar(
        select(PayrollPeriod)
        .where(PayrollPeriod.start_date > period.end_date, PayrollPeriod.status == PayrollPeriodStatus.OPEN)
        .order_by(PayrollPeriod.start_date.asc())
    )
    if not next_open_period:
        raise DomainError("Kỳ công đã khóa và chưa có kỳ mở tiếp theo để ghi bút toán điều chỉnh.")

    from app.core.enums import EmploymentStatus

    emp = db.get(Employee, employee_id)
    needs_settlement = bool(emp and emp.status == EmploymentStatus.RESIGNED)

    adj = PeriodAdjustmentEntry(
        source_period_id=period.id,
        target_period_id=next_open_period.id,
        employee_id=employee_id,
        leave_request_id=leave_request_id,
        delta_work_units=delta_work_units,
        reason=reason,
        settlement_required=needs_settlement,
        created_by=actor_id,
    )
    db.add(adj)
    db.flush()
    write_audit_log(
        db,
        actor_id=actor_id,
        actor_type="system",
        action="period_adjustment_created",
        entity_type="period_adjustment_entry",
        entity_id=adj.id,
        after_value={
            "source_period": period.period_code,
            "target_period": next_open_period.period_code,
            "delta_work_units": str(delta_work_units),
            "settlement_required": needs_settlement,
        },
        reason=reason,
    )
    return {
        "mode": "adjustment_entry",
        "adjustment_id": adj.id,
        "target_period": next_open_period.period_code,
        "settlement_required": needs_settlement,
    }


def get_compliance_alerts(db: Session, *, year: int, month: int, ref_date: date | None = None) -> dict:
    """
    Điều 8.3, Điều 11.1 & Điều 14.4: Cảnh báo tuân thủ động (không hard-code):
    - Nghỉ UL + SL >= bhxh_reduction_threshold_days (14 ngày/tháng) -> cảnh báo báo giảm BHXH
    - Vắng không phép liên tục >= 5 / cộng dồn 30 ngày >= 5 / 365 ngày >= 20 -> cảnh báo kỷ luật
    - Đơn SL/PR còn thiếu hoặc quá hạn bổ sung chứng từ
    - Nhân viên nghỉ việc quá 72h chưa xóa vector/thu hồi Zalo
    """
    from calendar import monthrange
    from app.services.leave_service import count_working_days

    today = ref_date or datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date()
    bhxh_threshold = Decimal(str(policy_service.get_int(db, "bhxh_reduction_threshold_days")))
    cons_limit = policy_service.get_int(db, "discipline_consecutive_absence_days")
    roll30_limit = policy_service.get_int(db, "discipline_rolling_30d_days")
    roll365_limit = policy_service.get_int(db, "discipline_rolling_365d_days")
    resign_hours = policy_service.get_int(db, "biometric_resign_delete_hours")

    vn_tz = ZoneInfo("Asia/Ho_Chi_Minh")
    m_start = datetime(year, month, 1, 0, 0, tzinfo=vn_tz)
    m_end = datetime(year, month, monthrange(year, month)[1], 23, 59, 59, tzinfo=vn_tz)

    active_emps = db.scalars(
        select(Employee).where(
            Employee.status == EmploymentStatus.ACTIVE,
            Employee.is_system_account.is_(False),
            Employee.exempt_attendance.is_(False),
        )
    ).all()

    # 1. Cảnh báo báo giảm BHXH (UL + SL >= ngưỡng)
    bhxh_types = {
        lt.id
        for lt in db.scalars(
            select(LeaveType).where(LeaveType.category.in_([LeaveCategory.UNPAID_LEAVE, LeaveCategory.SICK_LEAVE]))
        ).all()
    }
    bhxh_alerts: list[dict] = []
    if bhxh_types:
        reqs = db.scalars(
            select(LeaveRequest).where(
                LeaveRequest.status == LeaveRequestStatus.APPROVED,
                LeaveRequest.leave_type_id.in_(bhxh_types),
                LeaveRequest.start_at <= m_end,
                LeaveRequest.end_at >= m_start,
            )
        ).all()
        days_by_emp: dict[uuid.UUID, Decimal] = {}
        for r in reqs:
            rs = (r.start_at if r.start_at.tzinfo else r.start_at.replace(tzinfo=timezone.utc)).astimezone(vn_tz)
            re_ = (r.end_at if r.end_at.tzinfo else r.end_at.replace(tzinfo=timezone.utc)).astimezone(vn_tz)
            overlap_s = max(rs, m_start)
            overlap_e = min(re_, m_end)
            if overlap_e > overlap_s:
                w = count_working_days(db, overlap_s, overlap_e)
                days_by_emp[r.employee_id] = days_by_emp.get(r.employee_id, Decimal("0.00")) + w

        emp_map = {e.id: e for e in active_emps}
        for eid, total_w in days_by_emp.items():
            if total_w >= bhxh_threshold and eid in emp_map:
                e = emp_map[eid]
                bhxh_alerts.append(
                    {
                        "employee_id": str(e.id),
                        "employee_code": e.employee_code,
                        "full_name": e.full_name,
                        "days_in_month": float(total_w),
                        "threshold": float(bhxh_threshold),
                        "message": f"Nghỉ không lương/ốm {total_w} ngày trong {month:02d}/{year} (>= {bhxh_threshold}) — Cần báo giảm BHXH",
                    }
                )

    # 2. Cảnh báo vắng không phép (Điều 11.1)
    start_365 = today - timedelta(days=365)
    start_30 = today - timedelta(days=30)
    abs_rows = db.scalars(
        select(ShiftReconciliation)
        .where(
            ShiftReconciliation.status == ShiftReconciliationStatus.UNEXCUSED_ABSENCE,
            ShiftReconciliation.work_date >= start_365,
            ShiftReconciliation.work_date <= today,
        )
        .order_by(ShiftReconciliation.employee_id, ShiftReconciliation.work_date.asc())
    ).all()
    abs_dates_by_emp: dict[uuid.UUID, list[date]] = {}
    for rec in abs_rows:
        abs_dates_by_emp.setdefault(rec.employee_id, []).append(rec.work_date)

    emp_map = {e.id: e for e in active_emps}
    discipline_alerts: list[dict] = []
    for eid, dates in abs_dates_by_emp.items():
        if eid not in emp_map:
            continue
        e = emp_map[eid]
        if e.discipline_exempt:
            continue
        uniq = sorted(set(dates))
        max_cons = 1 if uniq else 0
        cur_cons = 1 if uniq else 0
        for idx in range(1, len(uniq)):
            if (uniq[idx] - uniq[idx - 1]).days == 1:
                cur_cons += 1
                max_cons = max(max_cons, cur_cons)
            else:
                cur_cons = 1
        cnt_30 = sum(1 for d in uniq if d >= start_30)
        cnt_365 = len(uniq)
        reasons: list[str] = []
        if max_cons >= cons_limit:
            reasons.append(f"Liên tục {max_cons} ngày (>= {cons_limit}, Điều 36 BLLĐ)")
        if cnt_30 >= roll30_limit:
            reasons.append(f"Cộng dồn 30 ngày: {cnt_30} (>= {roll30_limit})")
        if cnt_365 >= roll365_limit:
            reasons.append(f"Cộng dồn 365 ngày: {cnt_365} (>= {roll365_limit}, Điều 125 BLLĐ)")
        if reasons:
            discipline_alerts.append(
                {
                    "employee_id": str(e.id),
                    "employee_code": e.employee_code,
                    "full_name": e.full_name,
                    "consecutive_days": max_cons,
                    "days_30d": cnt_30,
                    "days_365d": cnt_365,
                    "reasons": reasons,
                }
            )

    # 3. Chứng từ SL/PR chờ bổ sung hoặc quá hạn
    pending_docs = db.execute(
        select(LeaveRequest, Employee)
        .join(Employee, LeaveRequest.employee_id == Employee.id)
        .where(
            LeaveRequest.doc_status.in_(["pending_doc", "overdue"]),
            LeaveRequest.status.in_([LeaveRequestStatus.PENDING_APPROVAL, LeaveRequestStatus.APPROVED]),
        )
        .order_by(LeaveRequest.doc_due_at.asc())
    ).all()
    doc_alerts = [
        {
            "leave_request_id": str(r.id),
            "request_code": r.request_code,
            "employee_code": e.employee_code,
            "full_name": e.full_name,
            "doc_status": r.doc_status,
            "doc_due_at": r.doc_due_at,
        }
        for r, e in pending_docs
    ]

    # 4. Kiểm tra rò rỉ sinh trắc học sau nghỉ việc (> 72h)
    resigned_cutoff = today - timedelta(days=max(1, resign_hours // 24))
    stale_biometrics: list[dict] = []
    resigned_emps = db.scalars(
        select(Employee).where(Employee.status == EmploymentStatus.RESIGNED, Employee.resigned_at <= resigned_cutoff)
    ).all()
    for re_emp in resigned_emps:
        has_fv = db.scalar(select(FaceVector.id).where(FaceVector.employee_id == re_emp.id))
        has_zl = db.scalar(
            select(ZaloLink.id).where(ZaloLink.employee_id == re_emp.id, ZaloLink.status == ZaloLinkStatus.ACTIVE)
        )
        if has_fv or has_zl:
            stale_biometrics.append(
                {
                    "employee_code": re_emp.employee_code,
                    "full_name": re_emp.full_name,
                    "resigned_at": str(re_emp.resigned_at),
                }
            )

    return {
        "period": f"{year:04d}-{month:02d}",
        "thresholds": {
            "bhxh_reduction_days": int(bhxh_threshold),
            "consecutive_absence_days": cons_limit,
            "rolling_30d_days": roll30_limit,
            "rolling_365d_days": roll365_limit,
        },
        "bhxh_alerts": bhxh_alerts,
        "discipline_alerts": discipline_alerts,
        "doc_alerts": doc_alerts,
        "stale_biometric_alerts": stale_biometrics,
    }
