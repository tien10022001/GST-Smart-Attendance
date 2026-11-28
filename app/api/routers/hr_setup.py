import uuid
from datetime import date, datetime, time, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.enums import EmploymentStatus, LeaveCategory, PayrollPeriodStatus, UserRole
from app.core.security import get_current_employee, hash_password, require_roles
from app.services.audit_service import write_audit_log
from app.services.leave_service import ensure_monthly_balance, get_balance_period
from app.models import (
    Delegation,
    Department,
    Device,
    Employee,
    EmployeeSchedule,
    HolidayCalendar,
    LeaveBalance,
    LeaveType,
    PayrollPeriod,
    Shift,
)
from app.services.onboarding_service import DomainError

router = APIRouter()


class DepartmentCreate(BaseModel):
    code: str
    name: str
    parent_id: uuid.UUID | None = None


class EmployeeCreate(BaseModel):
    employee_code: str
    full_name: str
    email: str | None = None
    department_id: uuid.UUID
    manager_id: uuid.UUID | None = None
    role: UserRole = UserRole.EMPLOYEE
    password: str


class ShiftCreate(BaseModel):
    code: str
    name: str
    start_time: time
    end_time: time
    crosses_midnight: bool = False
    grace_late_minutes: int = 5
    grace_early_minutes: int = 5
    is_night_shift: bool = False


class ScheduleCreate(BaseModel):
    employee_id: uuid.UUID
    work_date: date
    shift_id: uuid.UUID | None = None
    is_day_off: bool = False


class HolidayCreate(BaseModel):
    holiday_date: date
    name: str
    is_paid: bool = True


class LeaveBalanceCreate(BaseModel):
    employee_id: uuid.UUID
    leave_type_code: str
    year: int = Field(default_factory=lambda: get_balance_period(datetime.now(timezone.utc))[0])
    month: int = Field(default_factory=lambda: get_balance_period(datetime.now(timezone.utc))[1], ge=1, le=12)
    total_days: Decimal


class DelegationCreate(BaseModel):
    delegator_id: uuid.UUID | None = None
    delegatee_id: uuid.UUID
    valid_from: datetime
    valid_to: datetime


class PeriodCreate(BaseModel):
    period_code: str
    start_date: date
    end_date: date


class DeviceCreate(BaseModel):
    device_code: str
    name: str
    location: str | None = None


@router.post("/departments")
def create_department(
    body: DepartmentCreate,
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    dept = Department(**body.model_dump())
    db.add(dept)
    db.commit()
    return {"id": dept.id, "code": dept.code, "name": dept.name}


@router.get("/departments")
def list_departments(_user: Employee = Depends(get_current_employee), db: Session = Depends(get_db)):
    rows = db.scalars(select(Department).order_by(Department.code)).all()
    return [{"id": r.id, "code": r.code, "name": r.name} for r in rows]


@router.post("/employees")
def create_employee(
    body: EmployeeCreate,
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    data = body.model_dump(exclude={"password"})
    emp = Employee(**data, password_hash=hash_password(body.password))
    db.add(emp)
    db.commit()
    return {"id": emp.id, "employee_code": emp.employee_code, "full_name": emp.full_name, "role": emp.role.value}


class EmployeeApproveRequest(BaseModel):
    manager_id: uuid.UUID | None = None
    monthly_leave_days: Decimal | None = None
    annual_leave_days: Decimal | None = None


@router.post("/employees/{employee_id}/approve")
def approve_new_employee(
    employee_id: uuid.UUID,
    body: EmployeeApproveRequest,
    hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    """HR duyệt nhân viên mới tự đăng ký từ Kiosk -> active, gán quản lý & cấp quỹ phép tháng."""
    emp = db.get(Employee, employee_id)
    if not emp:
        raise DomainError("Không tìm thấy nhân viên.")
    if emp.status != EmploymentStatus.PENDING_HR:
        raise DomainError("Nhân viên không ở trạng thái chờ HR duyệt.")

    emp.status = EmploymentStatus.ACTIVE
    if body.manager_id:
        emp.manager_id = body.manager_id

    quota = (
        body.monthly_leave_days
        if body.monthly_leave_days is not None
        else (body.annual_leave_days if body.annual_leave_days is not None else settings.monthly_leave_days)
    )
    if quota and quota > 0:
        al = db.scalar(select(LeaveType).where(LeaveType.code == "AL"))
        if al:
            yr, mo = get_balance_period(datetime.now(timezone.utc))
            ensure_monthly_balance(db, employee_id=emp.id, leave_type=al, year=yr, month=mo, total_days=quota)

    db.flush()
    write_audit_log(
        db,
        actor_id=hr.id,
        actor_type="hr",
        action="new_employee_approved",
        entity_type="employee",
        entity_id=emp.id,
        after_value={"status": emp.status.value, "manager_id": str(emp.manager_id) if emp.manager_id else None},
    )
    db.commit()
    return {"id": emp.id, "employee_code": emp.employee_code, "status": emp.status.value}


@router.get("/employees")
def list_employees(_user: Employee = Depends(get_current_employee), db: Session = Depends(get_db)):
    from app.models import FaceVector, ZaloLink

    rows = db.scalars(select(Employee).order_by(Employee.employee_code)).all()
    face_emp_ids = set(db.scalars(select(FaceVector.employee_id).where(FaceVector.is_active.is_(True))).all())
    zalo_rows = db.scalars(select(ZaloLink).order_by(ZaloLink.created_at.desc())).all()
    zalo_map: dict = {}
    for zl in zalo_rows:
        zalo_map.setdefault(zl.employee_id, zl.status.value)

    return [
        {
            "id": r.id,
            "employee_code": r.employee_code,
            "full_name": r.full_name,
            "role": r.role.value,
            "status": r.status.value,
            "department_id": r.department_id,
            "has_face_registered": r.id in face_emp_ids,
            "zalo_status": zalo_map.get(r.id, "unlinked"),
        }
        for r in rows
    ]


@router.get("/leave-types")
def list_leave_types(_user: Employee = Depends(get_current_employee), db: Session = Depends(get_db)):
    rows = db.scalars(select(LeaveType).where(LeaveType.is_active.is_(True)).order_by(LeaveType.code)).all()
    return [
        {
            "id": r.id,
            "code": r.code,
            "name": r.name,
            "category": r.category.value,
            "deducts_balance": r.deducts_balance,
            "is_paid": r.is_paid,
        }
        for r in rows
    ]


@router.get("/shifts")
def list_shifts(_user: Employee = Depends(get_current_employee), db: Session = Depends(get_db)):
    rows = db.scalars(select(Shift).where(Shift.is_active.is_(True)).order_by(Shift.code)).all()
    return [
        {
            "id": r.id,
            "code": r.code,
            "name": r.name,
            "start_time": r.start_time.strftime("%H:%M"),
            "end_time": r.end_time.strftime("%H:%M"),
        }
        for r in rows
    ]


@router.get("/payroll-periods")
def list_payroll_periods(_user: Employee = Depends(get_current_employee), db: Session = Depends(get_db)):
    rows = db.scalars(select(PayrollPeriod).order_by(PayrollPeriod.start_date.desc())).all()
    return [
        {
            "id": r.id,
            "period_code": r.period_code,
            "start_date": r.start_date,
            "end_date": r.end_date,
            "status": r.status.value,
        }
        for r in rows
    ]


@router.post("/devices")
def create_device(
    body: DeviceCreate,
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    dev = Device(**body.model_dump())
    db.add(dev)
    db.commit()
    return {"id": dev.id, "device_code": dev.device_code}


@router.post("/shifts")
def create_shift(
    body: ShiftCreate,
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    shift = Shift(**body.model_dump())
    db.add(shift)
    db.commit()
    return {"id": shift.id, "code": shift.code, "name": shift.name}


@router.post("/schedules")
def assign_schedule(
    body: ScheduleCreate,
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    sched = EmployeeSchedule(**body.model_dump())
    db.add(sched)
    db.commit()
    return {"id": sched.id, "work_date": sched.work_date}


@router.post("/holidays")
def create_holiday(
    body: HolidayCreate,
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    hol = HolidayCalendar(**body.model_dump())
    db.add(hol)
    db.commit()
    return {"id": hol.id, "holiday_date": hol.holiday_date}


@router.post("/leave-balances")
def upsert_leave_balance(
    body: LeaveBalanceCreate,
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    ltype = db.scalar(select(LeaveType).where(LeaveType.code == body.leave_type_code))
    if not ltype:
        raise DomainError("Loại nghỉ không tồn tại.")
    bal = db.scalar(
        select(LeaveBalance).where(
            LeaveBalance.employee_id == body.employee_id,
            LeaveBalance.leave_type_id == ltype.id,
            LeaveBalance.year == body.year,
            LeaveBalance.month == body.month,
        )
    )
    if bal:
        if body.total_days < bal.held_days + bal.used_days:
            raise DomainError("Tổng ngày phép không thể nhỏ hơn số ngày đang giữ và đã dùng.")
        bal.total_days = body.total_days
        bal.version += 1
    else:
        bal = LeaveBalance(
            employee_id=body.employee_id,
            leave_type_id=ltype.id,
            year=body.year,
            month=body.month,
            total_days=body.total_days,
        )
        db.add(bal)
    db.commit()
    return {"id": bal.id, "year": bal.year, "month": bal.month, "available_days": str(bal.available_days)}


@router.post("/delegations")
def create_delegation(
    body: DelegationCreate,
    current: Employee = Depends(require_roles(UserRole.MANAGER, UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    if body.valid_to <= body.valid_from:
        raise DomainError("valid_to phải sau valid_from.")
    delegator_id = body.delegator_id if (current.role in (UserRole.HR, UserRole.ADMIN) and body.delegator_id) else current.id
    d = Delegation(
        delegator_id=delegator_id,
        delegatee_id=body.delegatee_id,
        valid_from=body.valid_from,
        valid_to=body.valid_to,
        created_by=current.id,
    )
    db.add(d)
    db.commit()
    return {"id": d.id, "is_active": d.is_active}


@router.post("/payroll-periods")
def create_payroll_period(
    body: PeriodCreate,
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    p = PayrollPeriod(**body.model_dump(), status=PayrollPeriodStatus.OPEN)
    db.add(p)
    db.commit()
    return {"id": p.id, "period_code": p.period_code, "status": p.status.value}
