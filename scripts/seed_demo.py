"""Script nạp dữ liệu mẫu idempotent để test 6 luồng trên PostgreSQL (không hardcode mật khẩu)."""

import os
import secrets
import sys
from datetime import date, time, timedelta
from decimal import Decimal

from sqlalchemy import select

from app.core.database import SessionLocal
from app.core.enums import LeaveCategory, PayrollPeriodStatus, UserRole
from app.core.security import hash_password
from app.models import (
    Department,
    Device,
    Employee,
    EmployeeSchedule,
    LeaveBalance,
    LeaveType,
    PayrollPeriod,
    Shift,
)


def seed() -> None:
    initial_pw = sys.argv[1] if len(sys.argv) > 1 else os.getenv("SEED_INITIAL_PASSWORD")
    generated = False
    if not initial_pw:
        initial_pw = secrets.token_urlsafe(8)
        generated = True

    db = SessionLocal()
    try:
        dept = db.scalar(select(Department).where(Department.code == "ENG"))
        if not dept:
            dept = Department(code="ENG", name="Phòng Kỹ thuật")
            db.add(dept)
            db.flush()

        def _ensure_emp(code: str, name: str, email: str, role: UserRole, manager_id=None) -> Employee:
            emp = db.scalar(select(Employee).where(Employee.employee_code == code))
            if not emp:
                emp = Employee(
                    employee_code=code,
                    full_name=name,
                    email=email,
                    department_id=dept.id,
                    manager_id=manager_id,
                    role=role,
                    password_hash=hash_password(initial_pw),
                )
                db.add(emp)
                db.flush()
            elif not emp.password_hash or len(sys.argv) > 1 or os.getenv("SEED_INITIAL_PASSWORD"):
                emp.password_hash = hash_password(initial_pw)
            return emp

        hr = _ensure_emp("HR01", "Nguyễn Thị HR", "hr01@company.local", UserRole.HR)
        mgr = _ensure_emp("MGR01", "Trần Quản Lý", "mgr01@company.local", UserRole.MANAGER)
        emp = _ensure_emp("NV01", "Nguyễn Minh Anh", "nv01@company.local", UserRole.EMPLOYEE, manager_id=mgr.id)

        dev = db.scalar(select(Device).where(Device.device_code == "CAM01"))
        if not dev:
            dev = Device(device_code="CAM01", name="Camera Cổng Chính", location="Tầng 1")
            db.add(dev)
            db.flush()

        shift = db.scalar(select(Shift).where(Shift.code == "HC"))
        if not shift:
            shift = Shift(
                code="HC",
                name="Ca Hành Chính",
                start_time=time(8, 0),
                end_time=time(17, 0),
                grace_late_minutes=5,
                grace_early_minutes=5,
            )
            db.add(shift)
            db.flush()

        today = date.today()
        sched = db.scalar(
            select(EmployeeSchedule).where(EmployeeSchedule.employee_id == emp.id, EmployeeSchedule.work_date == today)
        )
        if not sched:
            db.add(EmployeeSchedule(employee_id=emp.id, work_date=today, shift_id=shift.id))

        for code, name, cat, deducts, paid in [
            ("AL", "Nghỉ phép năm", LeaveCategory.ANNUAL_LEAVE, True, True),
            ("UL", "Nghỉ không lương", LeaveCategory.UNPAID_LEAVE, False, False),
            ("SL", "Nghỉ ốm", LeaveCategory.SICK_LEAVE, True, True),
            ("BT", "Công tác", LeaveCategory.BUSINESS_TRIP, False, True),
        ]:
            if not db.scalar(select(LeaveType).where(LeaveType.code == code)):
                db.add(LeaveType(code=code, name=name, category=cat, deducts_balance=deducts, is_paid=paid))
        db.flush()

        al = db.scalar(select(LeaveType).where(LeaveType.code == "AL"))
        bal = db.scalar(
            select(LeaveBalance).where(
                LeaveBalance.employee_id == emp.id,
                LeaveBalance.leave_type_id == al.id,
                LeaveBalance.year == today.year,
                LeaveBalance.month == today.month,
            )
        )
        if not bal:
            db.add(
                LeaveBalance(
                    employee_id=emp.id,
                    leave_type_id=al.id,
                    year=today.year,
                    month=today.month,
                    total_days=Decimal("3.00"),
                )
            )

        period_code = today.strftime("%Y-%m")
        if not db.scalar(select(PayrollPeriod).where(PayrollPeriod.period_code == period_code)):
            start_d = today.replace(day=1)
            next_m = date(today.year + (1 if today.month == 12 else 0), 1 if today.month == 12 else today.month + 1, 1)
            db.add(PayrollPeriod(period_code=period_code, start_date=start_d, end_date=next_m - timedelta(days=1), status=PayrollPeriodStatus.OPEN))

        db.commit()
        print("=== SEED THÀNH CÔNG ===")
        print(f"HR01  id = {hr.id}")
        print(f"MGR01 id = {mgr.id}")
        print(f"NV01  id = {emp.id}")
        if generated:
            print(f"Mật khẩu khởi tạo ngẫu nhiên cho HR01/MGR01/NV01: {initial_pw}")
        else:
            print("Đã cập nhật mật khẩu khởi tạo từ tham số/env.")
    finally:
        db.close()


if __name__ == "__main__":
    seed()
