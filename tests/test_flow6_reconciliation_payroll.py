from datetime import date, datetime, time, timezone
from decimal import Decimal

import pytest

from app.core.enums import (
    DayPart,
    LeaveCategory,
    LeaveRequestStatus,
    PayrollPeriodStatus,
    RequestSource,
    ShiftReconciliationStatus,
    UserRole,
)
from app.models import (
    Department,
    Device,
    Employee,
    EmployeeSchedule,
    HolidayCalendar,
    LeaveRequest,
    LeaveType,
    PayrollPeriod,
    Shift,
)
from app.services import attendance_service, reconciliation_service
from app.services.onboarding_service import DomainError


def test_flow6_reconciliation_10_statuses_and_locked_period_adjustment(db_session):
    dept = Department(code="SAL", name="Sales")
    db_session.add(dept)
    db_session.flush()

    hr = Employee(employee_code="HR01", full_name="HR", department_id=dept.id, role=UserRole.HR)
    emp = Employee(employee_code="NV03", full_name="Pham Van C", department_id=dept.id)
    dev = Device(device_code="CAM01", name="Cổng 1")
    shift = Shift(
        code="HC",
        name="Hành chính",
        start_time=time(8, 0),
        end_time=time(17, 0),
        grace_late_minutes=5,
        grace_early_minutes=5,
    )
    al = LeaveType(code="AL", name="Phép năm", category=LeaveCategory.ANNUAL_LEAVE, deducts_balance=True, is_paid=True)
    bt = LeaveType(code="BT", name="Công tác", category=LeaveCategory.BUSINESS_TRIP, deducts_balance=False, is_paid=True)
    p1 = PayrollPeriod(period_code="2026-11", start_date=date(2026, 11, 1), end_date=date(2026, 11, 30))
    p2 = PayrollPeriod(period_code="2026-12", start_date=date(2026, 12, 1), end_date=date(2026, 12, 31))
    db_session.add_all([hr, emp, dev, shift, al, bt, p1, p2])
    db_session.flush()

    # 1. Ngày lễ -> holiday_off
    d_hol = date(2026, 11, 20)
    db_session.add(HolidayCalendar(holiday_date=d_hol, name="Lễ thử nghiệm", is_paid=True))
    db_session.flush()
    r_hol = reconciliation_service.reconcile_shift(db_session, employee_id=emp.id, work_date=d_hol)
    assert r_hol.status == ShiftReconciliationStatus.HOLIDAY_OFF

    # 2. Đủ công -> sufficient
    d_ok = date(2026, 11, 23)
    db_session.add(EmployeeSchedule(employee_id=emp.id, work_date=d_ok, shift_id=shift.id))
    db_session.flush()
    attendance_service.ingest_camera_scan(
        db_session,
        device_code="CAM01",
        client_event_id="ok-in",
        device_time=datetime(2026, 11, 23, 7, 58, tzinfo=timezone.utc),
        liveness_score=Decimal("0.99"),
        match_confidence=Decimal("0.99"),
        employee_id=emp.id,
    )
    attendance_service.ingest_camera_scan(
        db_session,
        device_code="CAM01",
        client_event_id="ok-out",
        device_time=datetime(2026, 11, 23, 17, 2, tzinfo=timezone.utc),
        liveness_score=Decimal("0.99"),
        match_confidence=Decimal("0.99"),
        employee_id=emp.id,
    )
    r_ok = reconciliation_service.reconcile_shift(db_session, employee_id=emp.id, work_date=d_ok)
    assert r_ok.status == ShiftReconciliationStatus.SUFFICIENT

    # 3. Mâu thuẫn: Có đơn nghỉ cả ngày đã duyệt nhưng vẫn có log quét -> conflict
    d_conf = date(2026, 11, 24)
    db_session.add(EmployeeSchedule(employee_id=emp.id, work_date=d_conf, shift_id=shift.id))
    db_session.add(
        LeaveRequest(
            request_code="LR-CONF",
            source=RequestSource.WEB_FORM,
            requester_id=emp.id,
            employee_id=emp.id,
            leave_type_id=al.id,
            start_at=datetime(2026, 11, 24, 8, 0, tzinfo=timezone.utc),
            end_at=datetime(2026, 11, 24, 17, 0, tzinfo=timezone.utc),
            day_part=DayPart.FULL,
            total_days=Decimal("1.00"),
            status=LeaveRequestStatus.APPROVED,
        )
    )
    db_session.flush()
    attendance_service.ingest_camera_scan(
        db_session,
        device_code="CAM01",
        client_event_id="conf-in",
        device_time=datetime(2026, 11, 24, 8, 5, tzinfo=timezone.utc),
        liveness_score=Decimal("0.99"),
        match_confidence=Decimal("0.99"),
        employee_id=emp.id,
    )
    r_conf = reconciliation_service.reconcile_shift(db_session, employee_id=emp.id, work_date=d_conf)
    assert r_conf.status == ShiftReconciliationStatus.CONFLICT

    # 4. Công tác -> business_trip (không cần log)
    d_bt = date(2026, 11, 25)
    db_session.add(EmployeeSchedule(employee_id=emp.id, work_date=d_bt, shift_id=shift.id))
    db_session.add(
        LeaveRequest(
            request_code="LR-BT",
            source=RequestSource.WEB_FORM,
            requester_id=emp.id,
            employee_id=emp.id,
            leave_type_id=bt.id,
            start_at=datetime(2026, 11, 25, 8, 0, tzinfo=timezone.utc),
            end_at=datetime(2026, 11, 25, 17, 0, tzinfo=timezone.utc),
            day_part=DayPart.FULL,
            total_days=Decimal("1.00"),
            status=LeaveRequestStatus.APPROVED,
        )
    )
    db_session.flush()
    r_bt = reconciliation_service.reconcile_shift(db_session, employee_id=emp.id, work_date=d_bt)
    assert r_bt.status == ShiftReconciliationStatus.BUSINESS_TRIP

    # 5. Khóa kỳ 2026-11 -> đối chiếu ngược bị chặn, thay vào đó tạo bút toán điều chỉnh sang 2026-12
    reconciliation_service.lock_payroll_period(db_session, period_id=p1.id, hr_id=hr.id)
    assert p1.status == PayrollPeriodStatus.LOCKED

    with pytest.raises(DomainError):
        reconciliation_service.reconcile_shift(db_session, employee_id=emp.id, work_date=d_ok)

    adj_res = reconciliation_service.handle_leave_change_for_period(
        db_session,
        employee_id=emp.id,
        work_date=d_ok,
        leave_request_id=r_bt.leave_request_id,
        delta_work_units=Decimal("-0.50"),
        actor_id=hr.id,
        reason="Điều chỉnh sau khóa sổ",
    )
    assert adj_res["mode"] == "adjustment_entry"
    assert adj_res["target_period"] == "2026-12"
