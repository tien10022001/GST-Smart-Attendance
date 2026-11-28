import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.enums import (
    LeaveCategory,
    LeaveRequestStatus,
    PayrollPeriodStatus,
    ShiftReconciliationStatus,
)
from app.models.attendance import ManualAttendanceLog, RawScanLog
from app.models.leave import LeaveRequest
from app.models.org import Employee
from app.models.payroll import PayrollPeriod, PeriodAdjustmentEntry, ShiftReconciliation
from app.models.shift import EmployeeSchedule, HolidayCalendar, LeaveType, Shift
from app.services.audit_service import write_audit_log
from app.services.onboarding_service import DomainError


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
) -> ShiftReconciliation:
    """
    Luồng 6: Đối chiếu khung ca idempotent -> phân loại đúng 10 trạng thái.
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
    ) -> ShiftReconciliation:
        if existing:
            existing.status = status
            existing.worked_units = worked_units
            existing.first_in_time = first_in
            existing.last_out_time = last_out
            existing.leave_request_id = leave_request_id
            existing.late_minutes = late_minutes
            existing.early_leave_minutes = early_minutes
            existing.explanation_due_at = explanation_due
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
            reconciled_at=current,
        )
        db.add(rec)
        db.flush()
        return rec

    # 1. Ngày nghỉ / lễ
    if is_day_off or shift is None:
        return _upsert(
            status=ShiftReconciliationStatus.HOLIDAY_OFF,
            worked_units=Decimal("1.00") if (holiday and holiday.is_paid) else Decimal("0.00"),
        )

    start_dt, end_dt, win_start, win_end = _shift_window(work_date, shift)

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
                )

        paid_units = shift.work_units if (ltype and ltype.is_paid) else Decimal("0.00")
        return _upsert(
            status=ShiftReconciliationStatus.APPROVED_LEAVE,
            worked_units=paid_units,
            first_in=first_in,
            last_out=last_out,
            leave_request_id=approved_leave.id,
        )

    # Không có đơn -> kiểm tra log chấm công
    explanation_deadline = end_dt + timedelta(hours=settings.explanation_deadline_hours)

    # 6 & 7. Không có log nào
    if not punch_times:
        if current <= explanation_deadline:
            return _upsert(
                status=ShiftReconciliationStatus.PENDING_EXPLANATION,
                worked_units=Decimal("0.00"),
                explanation_due=explanation_deadline,
            )
        return _upsert(status=ShiftReconciliationStatus.UNEXCUSED_ABSENCE, worked_units=Decimal("0.00"))

    # 8. Chỉ có 1 lần quét
    if len(punch_times) == 1:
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

    adj = PeriodAdjustmentEntry(
        source_period_id=period.id,
        target_period_id=next_open_period.id,
        employee_id=employee_id,
        leave_request_id=leave_request_id,
        delta_work_units=delta_work_units,
        reason=reason,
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
        },
        reason=reason,
    )
    return {"mode": "adjustment_entry", "adjustment_id": adj.id, "target_period": next_open_period.period_code}
