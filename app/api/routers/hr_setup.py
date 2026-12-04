import uuid
from datetime import date, datetime, time, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from typing import Any
from app.core.config import settings
from app.core.database import get_db
from app.core.enums import EmploymentStatus, LeaveCategory, PayrollPeriodStatus, UserRole
from app.core.security import get_current_employee, get_ordered_role_values, has_any_role, hash_password, require_roles
from app.services import policy_service
from app.services.audit_service import write_audit_log
from app.services.leave_service import ensure_monthly_balance, get_balance_period
from app.models import (
    Announcement,
    ApprovalChain,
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


class DepartmentUpdate(BaseModel):
    code: str | None = None
    name: str | None = None
    parent_id: uuid.UUID | None = None
    manager_id: uuid.UUID | None = None


class DepartmentMemberAdd(BaseModel):
    employee_ids: list[uuid.UUID]


class EmployeeCreate(BaseModel):
    employee_code: str
    full_name: str
    email: str | None = None
    department_id: uuid.UUID
    manager_id: uuid.UUID | None = None
    role: UserRole = UserRole.EMPLOYEE
    role_title: str | None = None
    password: str


class DisciplineExemptRequest(BaseModel):
    discipline_exempt: bool
    exempt_reason: str | None = None


class ShiftCreate(BaseModel):
    code: str
    name: str
    start_time: time
    end_time: time
    crosses_midnight: bool = False
    grace_late_minutes: int | None = None
    grace_early_minutes: int | None = None
    checkin_window_before_m: int | None = None
    checkout_window_after_m: int | None = None
    is_night_shift: bool = False


class ShiftUpdate(BaseModel):
    code: str | None = None
    name: str | None = None
    start_time: time | None = None
    end_time: time | None = None
    crosses_midnight: bool | None = None
    grace_late_minutes: int | None = None
    grace_early_minutes: int | None = None
    checkin_window_before_m: int | None = None
    checkout_window_after_m: int | None = None
    is_night_shift: bool | None = None
    is_active: bool | None = None


class HolidayCreate(BaseModel):
    holiday_date: date
    name: str
    is_paid: bool = True


class HolidayUpdate(BaseModel):
    holiday_date: date | None = None
    name: str | None = None
    is_paid: bool | None = None


class DeviceCreate(BaseModel):
    device_code: str
    name: str
    location: str | None = None


class DeviceUpdate(BaseModel):
    name: str | None = None
    location: str | None = None
    is_active: bool | None = None


class EmployeeProfileUpdate(BaseModel):
    full_name: str | None = None
    email: str | None = None
    department_id: uuid.UUID | None = None
    manager_id: uuid.UUID | None = None
    role_title: str | None = None
    exempt_attendance: bool | None = None
    status: EmploymentStatus | None = None
    password: str | None = None


class PolicyBulkUpdateRequest(BaseModel):
    updates: dict[str, Any]
    reason: str | None = None


class ApprovalChainCreate(BaseModel):
    department_id: uuid.UUID | None = None
    employee_id: uuid.UUID | None = None
    step_order: int = Field(ge=1)
    approver_id: uuid.UUID


class ScheduleCreate(BaseModel):
    employee_id: uuid.UUID
    work_date: date
    shift_id: uuid.UUID | None = None
    is_day_off: bool = False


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


@router.put("/departments/{dept_id}")
def update_department(
    dept_id: uuid.UUID,
    body: DepartmentUpdate,
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    dept = db.get(Department, dept_id)
    if not dept:
        raise DomainError("Không tìm thấy phòng ban.")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(dept, k, v)
    db.commit()
    return {"id": dept.id, "code": dept.code, "name": dept.name}


@router.delete("/departments/{dept_id}")
def delete_department(
    dept_id: uuid.UUID,
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    dept = db.get(Department, dept_id)
    if not dept:
        raise DomainError("Không tìm thấy phòng ban.")
    emp_count = db.scalar(select(func.count(Employee.id)).where(Employee.department_id == dept_id))
    if emp_count and emp_count > 0:
        raise DomainError(f"Phòng ban đang có {emp_count} nhân viên. Vui lòng chuyển hoặc gỡ nhân viên trước khi xóa phòng.")
    db.delete(dept)
    db.commit()
    return {"id": dept_id, "message": "Đã xóa phòng ban thành công."}


@router.get("/departments/{dept_id}/members")
def list_department_members(
    dept_id: uuid.UUID,
    _user: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    dept = db.get(Department, dept_id)
    if not dept:
        raise DomainError("Không tìm thấy phòng ban.")
    emps = db.scalars(select(Employee).where(Employee.department_id == dept_id).order_by(Employee.employee_code)).all()
    all_map = {e.id: f"{e.employee_code} — {e.full_name}" for e in db.scalars(select(Employee)).all()}
    return [
        {
            "id": e.id,
            "employee_code": e.employee_code,
            "full_name": e.full_name,
            "role": e.role.value,
            "role_title": e.role_title,
            "manager_id": e.manager_id,
            "manager_name": all_map.get(e.manager_id),
            "status": e.status.value,
        }
        for e in emps
    ]


@router.post("/departments/{dept_id}/members")
def add_department_members(
    dept_id: uuid.UUID,
    body: DepartmentMemberAdd,
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    dept = db.get(Department, dept_id)
    if not dept:
        raise DomainError("Không tìm thấy phòng ban.")
    added = []
    for emp_id in body.employee_ids:
        emp = db.get(Employee, emp_id)
        if emp:
            emp.department_id = dept_id
            added.append(emp.employee_code)
    db.commit()
    return {"department_id": dept_id, "added": added, "message": f"Đã thêm {len(added)} thành viên vào nhóm {dept.name}."}


@router.delete("/departments/{dept_id}/members/{employee_id}")
def remove_department_member(
    dept_id: uuid.UUID,
    employee_id: uuid.UUID,
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    emp = db.get(Employee, employee_id)
    if not emp:
        raise DomainError("Không tìm thấy nhân viên.")
    if emp.department_id != dept_id:
        raise DomainError("Nhân viên không thuộc nhóm này.")
    emp.department_id = None
    db.commit()
    return {"employee_id": employee_id, "message": f"Đã gỡ nhân viên {emp.employee_code} khỏi nhóm."}


@router.get("/departments")
def list_departments(_user: Employee = Depends(get_current_employee), db: Session = Depends(get_db)):
    rows = db.scalars(select(Department).order_by(Department.code)).all()
    emp_counts = dict(
        db.execute(
            select(Employee.department_id, func.count(Employee.id))
            .where(Employee.department_id.is_not(None))
            .group_by(Employee.department_id)
        ).all()
    )
    return [
        {
            "id": r.id,
            "code": r.code,
            "name": r.name,
            "parent_id": r.parent_id,
            "manager_id": r.manager_id,
            "member_count": emp_counts.get(r.id, 0),
        }
        for r in rows
    ]


@router.post("/employees")
def create_employee(
    body: EmployeeCreate,
    hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    if body.role in (UserRole.ADMIN, UserRole.DIRECTOR) and not has_any_role(hr, UserRole.ADMIN):
        raise DomainError("Chỉ Admin mới có quyền khởi tạo tài khoản Admin hoặc Giám đốc.")
    data = body.model_dump(exclude={"password"})
    emp = Employee(
        **data,
        exempt_attendance=(body.role == UserRole.DIRECTOR),
        password_hash=hash_password(body.password),
    )
    db.add(emp)
    db.commit()
    return {"id": emp.id, "employee_code": emp.employee_code, "full_name": emp.full_name, "role": emp.role.value}


@router.put("/employees/{employee_id}")
def update_employee_profile(
    employee_id: uuid.UUID,
    body: EmployeeProfileUpdate,
    actor: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    emp = db.get(Employee, employee_id)
    if not emp:
        raise DomainError("Không tìm thấy nhân viên.")
    data = body.model_dump(exclude_unset=True)
    if "password" in data and data["password"]:
        emp.password_hash = hash_password(data.pop("password"))
    for k, v in data.items():
        setattr(emp, k, v)
    write_audit_log(
        db,
        actor_id=actor.id,
        actor_type=actor.role.value,
        action="employee_profile_updated",
        entity_type="employee",
        entity_id=emp.id,
        after_value={"employee_code": emp.employee_code, "full_name": emp.full_name, "role_title": emp.role_title},
    )
    db.commit()
    return {"id": emp.id, "employee_code": emp.employee_code, "full_name": emp.full_name, "status": emp.status.value}


@router.delete("/employees/{employee_id}")
def delete_employee(
    employee_id: uuid.UUID,
    admin: Employee = Depends(require_roles(UserRole.ADMIN, UserRole.HR)),
    db: Session = Depends(get_db),
):
    emp = db.get(Employee, employee_id)
    if not emp:
        raise DomainError("Không tìm thấy nhân viên.")
    if emp.is_system_account:
        raise DomainError("Không thể xóa tài khoản hệ thống.")
    if emp.id == admin.id:
        raise DomainError("Không thể tự xóa chính tài khoản đang đăng nhập.")

    emp_code = emp.employee_code
    emp_name = emp.full_name
    # Soft delete / Resign to preserve immutable audit trail
    emp.status = EmploymentStatus.RESIGNED
    emp.department_id = None
    emp.manager_id = None
    write_audit_log(
        db,
        actor_id=admin.id,
        actor_type=admin.role.value,
        action="employee_deactivated",
        entity_type="employee",
        entity_id=emp.id,
        after_value={"status": "resigned", "employee_code": emp_code},
    )
    db.commit()
    return {"id": employee_id, "message": f"Đã chuyển nhân sự {emp_code} — {emp_name} sang trạng thái Đã nghỉ việc / Vô hiệu hóa."}


class EmployeeApproveRequest(BaseModel):
    manager_id: uuid.UUID | None = None
    monthly_leave_days: Decimal | None = None
    annual_leave_days: Decimal | None = None


@router.post("/employees/{employee_id}/approve")
def approve_new_employee(
    employee_id: uuid.UUID,
    body: EmployeeApproveRequest,
    actor: Employee = Depends(require_roles(UserRole.HR, UserRole.DIRECTOR, UserRole.MANAGER)),
    db: Session = Depends(get_db),
):
    """HR, Giám đốc hoặc Quản lý đúng phòng ban duyệt nhân viên mới tự đăng ký từ Kiosk -> active & cấp quỹ phép."""
    emp = db.get(Employee, employee_id)
    if not emp:
        raise DomainError("Không tìm thấy nhân viên.")
    if emp.status != EmploymentStatus.PENDING_HR:
        raise DomainError("Nhân viên không ở trạng thái chờ duyệt.")

    dept = db.get(Department, emp.department_id) if emp.department_id else None
    actor_roles = set(actor.roles_json or []) | {actor.role.value}
    is_hr_or_dir = bool(actor_roles & {UserRole.HR.value, UserRole.DIRECTOR.value})
    if not is_hr_or_dir:
        same_dept = emp.department_id is not None and emp.department_id == actor.department_id
        is_dept_mgr = dept is not None and dept.manager_id == actor.id
        is_direct_mgr = emp.manager_id == actor.id
        if not (same_dept or is_dept_mgr or is_direct_mgr):
            raise HTTPException(status_code=403, detail="Quản lý chỉ được duyệt nhân viên mới thuộc phòng ban mình phụ trách.")

    emp.status = EmploymentStatus.ACTIVE
    if body.manager_id:
        emp.manager_id = body.manager_id
    elif not emp.manager_id:
        if dept and dept.manager_id and dept.manager_id != emp.id:
            emp.manager_id = dept.manager_id
        else:
            dept_mgr = (
                db.scalar(
                    select(Employee)
                    .where(
                        Employee.department_id == emp.department_id,
                        Employee.status == EmploymentStatus.ACTIVE,
                        Employee.role == UserRole.MANAGER,
                        Employee.id != emp.id,
                    )
                    .order_by(Employee.employee_code)
                )
                if emp.department_id
                else None
            )
            if dept_mgr:
                emp.manager_id = dept_mgr.id
            elif not is_hr_or_dir:
                emp.manager_id = actor.id
            else:
                mgr = db.scalar(
                    select(Employee)
                    .where(Employee.status == EmploymentStatus.ACTIVE, Employee.role == UserRole.MANAGER, Employee.id != emp.id)
                    .order_by(Employee.employee_code)
                )
                if mgr:
                    emp.manager_id = mgr.id

    default_quota = policy_service.get_decimal(db, "monthly_leave_days")
    quota = (
        body.monthly_leave_days
        if body.monthly_leave_days is not None
        else (body.annual_leave_days if body.annual_leave_days is not None else default_quota)
    )
    if quota and quota > 0:
        al = db.scalar(select(LeaveType).where(LeaveType.code == "AL"))
        if al:
            yr, mo = get_balance_period(datetime.now(timezone.utc))
            ensure_monthly_balance(db, employee_id=emp.id, leave_type=al, year=yr, month=mo, total_days=quota)

    actor_type = "hr" if UserRole.HR.value in actor_roles else ("director" if UserRole.DIRECTOR.value in actor_roles else "manager")
    db.flush()
    write_audit_log(
        db,
        actor_id=actor.id,
        actor_type=actor_type,
        action="new_employee_approved",
        entity_type="employee",
        entity_id=emp.id,
        after_value={"status": emp.status.value, "manager_id": str(emp.manager_id) if emp.manager_id else None},
    )
    db.commit()
    return {"id": emp.id, "employee_code": emp.employee_code, "status": emp.status.value}


@router.get("/employees")
def list_employees(
    period: str = Query(default="day", pattern="^(day|month|year)$"),
    ref_date: date | None = Query(default=None),
    _user: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    from calendar import monthrange
    from datetime import time as dt_time, timedelta
    from zoneinfo import ZoneInfo
    from app.core.enums import LeaveRequestStatus, ShiftReconciliationStatus
    from app.models import FaceVector, LeaveRequest, OvertimeRequest, RawScanLog, ShiftReconciliation, ZaloLink

    def _parse_hhmm(val: str, fallback: dt_time) -> dt_time:
        try:
            hh, mm = str(val).strip().split(":")[:2]
            return dt_time(int(hh), int(mm))
        except Exception:
            return fallback

    def_shift = (
        db.scalar(select(Shift).where(Shift.code == "HC", Shift.is_active.is_(True)))
        or db.scalar(select(Shift).where(Shift.is_active.is_(True), Shift.is_night_shift.is_(False)).order_by(Shift.start_time.asc()))
    )
    shift_start_t = def_shift.start_time if def_shift else _parse_hhmm(policy_service.get_str(db, "default_shift_start"), dt_time(8, 30))
    shift_end_t = def_shift.end_time if def_shift else _parse_hhmm(policy_service.get_str(db, "default_shift_end"), dt_time(17, 30))
    grace_late_m = def_shift.grace_late_minutes if def_shift else policy_service.get_int(db, "default_grace_late_minutes")
    grace_early_m = def_shift.grace_early_minutes if def_shift else policy_service.get_int(db, "default_grace_early_minutes")

    vn_tz = ZoneInfo("Asia/Ho_Chi_Minh")
    now_vn = datetime.now(vn_tz)
    today_d = now_vn.date()
    anchor = ref_date or today_d

    if period == "day":
        p_start = anchor
        p_end = anchor
        period_label = anchor.strftime("%d/%m/%Y")
    elif period == "month":
        p_start = anchor.replace(day=1)
        p_end = anchor.replace(day=monthrange(anchor.year, anchor.month)[1])
        period_label = f"Tháng {anchor.month:02d}/{anchor.year}"
    else:
        p_start = date(anchor.year, 1, 1)
        p_end = date(anchor.year, 12, 31)
        period_label = f"Năm {anchor.year}"

    start_365 = today_d - timedelta(days=365)
    start_30 = today_d - timedelta(days=30)
    rec_fetch_start = min(start_365, p_start)

    rows = db.scalars(select(Employee).order_by(Employee.employee_code)).all()
    code_by_id = {r.id: r.employee_code for r in rows}
    dept_map = {d.id: d.name for d in db.scalars(select(Department)).all()}
    face_emp_ids = set(db.scalars(select(FaceVector.employee_id).where(FaceVector.is_active.is_(True))).all())
    zalo_rows = db.scalars(select(ZaloLink).order_by(ZaloLink.created_at.desc())).all()
    zalo_map: dict = {}
    for zl in zalo_rows:
        zalo_map.setdefault(zl.employee_id, zl.status.value)

    al_type = db.scalar(select(LeaveType).where(LeaveType.code == "AL"))
    yr, mo = get_balance_period(datetime.now(timezone.utc))
    al_bals = (
        {
            b.employee_id: b
            for b in db.scalars(
                select(LeaveBalance).where(
                    LeaveBalance.leave_type_id == al_type.id,
                    LeaveBalance.year == yr,
                    LeaveBalance.month == mo,
                )
            ).all()
        }
        if al_type
        else {}
    )

    recs = db.scalars(
        select(ShiftReconciliation)
        .where(ShiftReconciliation.work_date >= rec_fetch_start)
        .order_by(ShiftReconciliation.work_date.desc())
    ).all()
    recs_by_emp: dict[uuid.UUID, list[ShiftReconciliation]] = {}
    for rec in recs:
        recs_by_emp.setdefault(rec.employee_id, []).append(rec)

    # Quét thô trong ngày anchor (phục vụ hiển thị realtime khi chưa chạy đối chiếu cuối ngày)
    day_scans_by_emp: dict[uuid.UUID, list[datetime]] = {}
    if period == "day":
        raw_scans = db.scalars(select(RawScanLog).where(RawScanLog.is_suppressed_dup.is_(False))).all()
        for s in raw_scans:
            dt_vn = (s.device_time if s.device_time.tzinfo else s.device_time.replace(tzinfo=timezone.utc)).astimezone(vn_tz)
            if dt_vn.date() == anchor:
                day_scans_by_emp.setdefault(s.employee_id, []).append(dt_vn)
        for lst in day_scans_by_emp.values():
            lst.sort()

    # Ngày lễ trong khoảng [p_start, p_end]
    holiday_dates = set(
        db.scalars(
            select(HolidayCalendar.holiday_date).where(
                HolidayCalendar.holiday_date >= p_start, HolidayCalendar.holiday_date <= p_end
            )
        ).all()
    )

    # Đơn nghỉ / công tác đã duyệt trong kỳ
    lt_cat_map = {lt.id: lt.category for lt in db.scalars(select(LeaveType)).all()}
    unpaid_types = {
        lt_id for lt_id, cat in lt_cat_map.items() if cat in (LeaveCategory.UNPAID_LEAVE, LeaveCategory.PERSONAL_UNPAID)
    }
    approved_leaves = db.scalars(
        select(LeaveRequest).where(LeaveRequest.status == LeaveRequestStatus.APPROVED)
    ).all()
    unpaid_map: dict[uuid.UUID, float] = {}
    period_leave_days: dict[uuid.UUID, float] = {}
    period_bt_days: dict[uuid.UUID, float] = {}
    anchor_leave_cat: dict[uuid.UUID, LeaveCategory] = {}
    for lr in approved_leaves:
        ls = (lr.start_at if lr.start_at.tzinfo else lr.start_at.replace(tzinfo=timezone.utc)).astimezone(vn_tz).date()
        le = (lr.end_at if lr.end_at.tzinfo else lr.end_at.replace(tzinfo=timezone.utc)).astimezone(vn_tz).date()
        cat = lt_cat_map.get(lr.leave_type_id)
        if lr.leave_type_id in unpaid_types and ls.year == yr and ls.month == mo:
            unpaid_map[lr.employee_id] = unpaid_map.get(lr.employee_id, 0.0) + float(lr.total_days)
        if ls <= p_end and le >= p_start:
            if cat == LeaveCategory.BUSINESS_TRIP:
                period_bt_days[lr.employee_id] = period_bt_days.get(lr.employee_id, 0.0) + float(lr.total_days)
            else:
                period_leave_days[lr.employee_id] = period_leave_days.get(lr.employee_id, 0.0) + float(lr.total_days)
        if ls <= anchor <= le and cat:
            anchor_leave_cat[lr.employee_id] = cat

    ot_rows = db.scalars(
        select(OvertimeRequest).where(OvertimeRequest.status.in_(["pending", "approved"]))
    ).all()
    ot_month_map: dict[uuid.UUID, float] = {}
    ot_year_map: dict[uuid.UUID, float] = {}
    ot_period_map: dict[uuid.UUID, float] = {}
    for ot in ot_rows:
        if ot.work_date.year == yr:
            ot_year_map[ot.employee_id] = ot_year_map.get(ot.employee_id, 0.0) + float(ot.hours)
            if ot.work_date.month == mo:
                ot_month_map[ot.employee_id] = ot_month_map.get(ot.employee_id, 0.0) + float(ot.hours)
        if ot.status == "approved" and p_start <= ot.work_date <= p_end:
            ot_period_map[ot.employee_id] = ot_period_map.get(ot.employee_id, 0.0) + float(ot.hours)

    def _calc_rec_hours(rec: ShiftReconciliation) -> float:
        if rec.first_in_time and rec.last_out_time and rec.last_out_time > rec.first_in_time:
            hrs = (rec.last_out_time - rec.first_in_time).total_seconds() / 3600.0
            if hrs > 5.0:
                hrs -= 1.0  # Trừ 1 giờ nghỉ trưa tiêu chuẩn
            return max(0.0, round(hrs, 2))
        return round(float(rec.worked_units or 0) * 8.0, 2)

    out = []
    for r in rows:
        emp_recs = recs_by_emp.get(r.id, [])
        p_recs = [x for x in emp_recs if p_start <= x.work_date <= p_end]
        today_rec = next((x for x in emp_recs if x.work_date == anchor), None)
        abs_dates = sorted({x.work_date for x in emp_recs if x.work_date >= start_365 and x.status == ShiftReconciliationStatus.UNEXCUSED_ABSENCE})
        max_cons = 1 if abs_dates else 0
        cur_cons = 1 if abs_dates else 0
        for i in range(1, len(abs_dates)):
            if (abs_dates[i] - abs_dates[i - 1]).days == 1:
                cur_cons += 1
                max_cons = max(max_cons, cur_cons)
            else:
                cur_cons = 1
        cnt_30 = sum(1 for d in abs_dates if d >= start_30)
        bal = al_bals.get(r.id)

        # Tổng hợp số giờ làm, số công, muộn, thiếu, nghỉ/công tác trong kỳ [p_start, p_end]
        worked_hours = round(sum(_calc_rec_hours(x) for x in p_recs), 1)
        worked_units = round(sum(float(x.worked_units or 0) for x in p_recs), 2)
        p_late_cnt = sum(1 for x in p_recs if x.status in (ShiftReconciliationStatus.LATE_OR_EARLY, ShiftReconciliationStatus.EXCEEDED_LEAVE_WINDOW))
        p_missing_cnt = sum(1 for x in p_recs if x.status in (ShiftReconciliationStatus.MISSING_PUNCH, ShiftReconciliationStatus.PENDING_EXPLANATION, ShiftReconciliationStatus.UNEXCUSED_ABSENCE))
        p_leave_cnt = round(period_leave_days.get(r.id, 0.0), 1)
        p_bt_cnt = round(period_bt_days.get(r.id, 0.0), 1)
        if p_leave_cnt == 0:
            p_leave_cnt = float(sum(1 for x in p_recs if x.status == ShiftReconciliationStatus.APPROVED_LEAVE))
        if p_bt_cnt == 0:
            p_bt_cnt = float(sum(1 for x in p_recs if x.status == ShiftReconciliationStatus.BUSINESS_TRIP))

        scans_anchor = day_scans_by_emp.get(r.id, [])
        if period == "day" and not today_rec and scans_anchor:
            if len(scans_anchor) >= 2:
                hrs = (scans_anchor[-1] - scans_anchor[0]).total_seconds() / 3600.0
                if hrs > 5.0:
                    hrs -= 1.0
                worked_hours = max(0.0, round(hrs, 1))
                worked_units = 1.0 if worked_hours >= 7.0 else 0.5
            else:
                worked_hours = 0.0

        # Tình trạng hiển thị rõ ràng
        if r.status == EmploymentStatus.RESIGNED:
            t_status, t_time = "rejected", "Đã nghỉ việc"
        elif r.exempt_attendance or r.is_system_account:
            t_status, t_time = "leave", "Miễn chấm công"
        elif period == "day":
            if today_rec:
                if today_rec.status == ShiftReconciliationStatus.SUFFICIENT:
                    t_status, t_time = "on_time", f"Đủ công ({today_rec.first_in_time.astimezone(vn_tz).strftime('%H:%M')})" if today_rec.first_in_time else "Đủ công"
                elif today_rec.status in (ShiftReconciliationStatus.LATE_OR_EARLY, ShiftReconciliationStatus.EXCEEDED_LEAVE_WINDOW):
                    in_hm = today_rec.first_in_time.astimezone(vn_tz).strftime("%H:%M") if today_rec.first_in_time else None
                    out_hm = today_rec.last_out_time.astimezone(vn_tz).strftime("%H:%M") if today_rec.last_out_time else None
                    time_span = f"{in_hm}–{out_hm}" if (in_hm and out_hm) else (in_hm or "")
                    if (today_rec.late_minutes or 0) > 0 and (today_rec.early_leave_minutes or 0) > 0:
                        t_status, t_time = "late", (f"Không đúng giờ ({time_span})" if time_span else "Không đúng giờ")
                    elif (today_rec.early_leave_minutes or 0) > 0 and (today_rec.late_minutes or 0) == 0:
                        t_status, t_time = "late", (f"Về sớm ({time_span})" if time_span else "Về sớm")
                    else:
                        t_status, t_time = "late", (f"Đi muộn ({time_span})" if time_span else "Đi muộn")
                elif today_rec.status == ShiftReconciliationStatus.BUSINESS_TRIP:
                    t_status, t_time = "leave", "Công tác"
                elif today_rec.status == ShiftReconciliationStatus.APPROVED_LEAVE:
                    t_status, t_time = "leave", "Nghỉ phép"
                elif today_rec.status == ShiftReconciliationStatus.HOLIDAY_OFF:
                    t_status, t_time = "leave", "Nghỉ lễ"
                else:
                    t_status, t_time = "missing", "Thiếu lượt"
            elif r.id in anchor_leave_cat:
                cat = anchor_leave_cat[r.id]
                t_status, t_time = "leave", ("Công tác" if cat == LeaveCategory.BUSINESS_TRIP else "Nghỉ phép")
            elif scans_anchor:
                first_dt = scans_anchor[0]
                last_dt = scans_anchor[-1] if len(scans_anchor) >= 2 else None
                in_str = first_dt.strftime("%H:%M")
                out_str = last_dt.strftime("%H:%M") if last_dt else None
                shift_start_dt = datetime.combine(anchor, shift_start_t, tzinfo=vn_tz)
                shift_end_dt = datetime.combine(anchor, shift_end_t, tzinfo=vn_tz)
                is_late = first_dt > shift_start_dt + timedelta(minutes=grace_late_m)
                is_early = bool(last_dt and last_dt < shift_end_dt - timedelta(minutes=grace_early_m))
                if is_late and is_early:
                    t_status = "late"
                    t_time = f"Không đúng giờ ({in_str}–{out_str})"
                    p_late_cnt += 1
                elif is_late:
                    t_status = "late"
                    t_time = f"Đi muộn ({in_str}–{out_str})" if out_str else f"Đi muộn ({in_str})"
                    p_late_cnt += 1
                elif is_early:
                    t_status = "late"
                    t_time = f"Về sớm ({in_str}–{out_str})"
                    p_late_cnt += 1
                else:
                    t_status = "on_time"
                    t_time = f"Đi làm ({in_str}–{out_str})" if out_str else f"Đang làm ({in_str})"
            elif anchor in holiday_dates:
                t_status, t_time = "leave", "Nghỉ lễ"
            elif anchor.weekday() >= 5:
                t_status, t_time = "neutral", "Cuối tuần"
            else:
                t_status, t_time = "neutral", "Chưa chấm công"
        else:
            # Xem theo Tháng / Năm
            if p_missing_cnt > 0:
                t_status, t_time = "missing", f"Thiếu {p_missing_cnt} buổi"
            elif p_late_cnt > 0:
                t_status, t_time = "late", f"Muộn {p_late_cnt} lần"
            elif worked_units > 0:
                t_status, t_time = "on_time", "Đi làm đều"
            elif p_bt_cnt > 0:
                t_status, t_time = "leave", "Công tác"
            elif p_leave_cnt > 0:
                t_status, t_time = "leave", "Nghỉ phép"
            else:
                t_status, t_time = "neutral", "Chưa có công"

        out.append(
            {
                "id": r.id,
                "employee_code": r.employee_code,
                "full_name": r.full_name,
                "role": r.role.value,
                "roles": get_ordered_role_values(r),
                "role_title": r.role_title or r.role.value.upper(),
                "status": r.status.value,
                "attendance_mode": r.attendance_mode,
                "exempt_attendance": r.exempt_attendance,
                "is_system_account": r.is_system_account,
                "department_id": r.department_id,
                "dept_name": dept_map.get(r.department_id, "Chưa phân phòng"),
                "manager_id": r.manager_id,
                "manager_code": code_by_id.get(r.manager_id),
                "has_face_registered": r.id in face_emp_ids,
                "zalo_status": zalo_map.get(r.id, "unlinked"),
                "annual_left": float(bal.available_days) if bal else 0.0,
                "annual_total": float(bal.total_days) if bal else 0.0,
                "annual_pending": float(bal.held_days) if bal else 0.0,
                "unpaid_month": unpaid_map.get(r.id, 0.0),
                "absent_consecutive": max_cons,
                "absent_30d": cnt_30,
                "absent_365d": len(abs_dates),
                "discipline_exempt": r.discipline_exempt,
                "exempt_reason": r.exempt_reason,
                "ot_month": ot_month_map.get(r.id, 0.0),
                "ot_year": ot_year_map.get(r.id, 0.0),
                "period": period,
                "period_label": period_label,
                "period_date": anchor.isoformat(),
                "worked_hours": worked_hours,
                "worked_units": worked_units,
                "period_ot_hours": round(ot_period_map.get(r.id, 0.0), 1),
                "leave_days": p_leave_cnt,
                "business_trip_days": p_bt_cnt,
                "late_count": p_late_cnt,
                "missing_count": p_missing_cnt,
                "today_status": t_status,
                "today_time": t_time,
                "week_log": [
                    {
                        "day": x.work_date.strftime("%d/%m"),
                        "in_time": x.first_in_time.astimezone(vn_tz).strftime("%H:%M") if x.first_in_time else "—",
                        "out_time": x.last_out_time.astimezone(vn_tz).strftime("%H:%M") if x.last_out_time else ("Thiếu ra" if x.first_in_time else "—"),
                        "status": x.status.value,
                    }
                    for x in emp_recs[:30]
                ],
            }
        )
    return out


@router.put("/employees/{employee_id}/discipline-exempt")
def set_discipline_exempt(
    employee_id: uuid.UUID,
    body: DisciplineExemptRequest,
    hr: Employee = Depends(require_roles(UserRole.HR)),
    db: Session = Depends(get_db),
):
    """HR cấu hình miễn trừ kỷ luật vắng (VD: thai sản / nuôi con nhỏ dưới 12 tháng)."""
    emp = db.get(Employee, employee_id)
    if not emp:
        raise DomainError("Không tìm thấy nhân viên.")
    emp.discipline_exempt = body.discipline_exempt
    emp.exempt_reason = body.exempt_reason.strip() if (body.discipline_exempt and body.exempt_reason) else None
    write_audit_log(
        db,
        actor_id=hr.id,
        actor_type=hr.role.value,
        action="update_discipline_exempt",
        entity_type="employee",
        entity_id=emp.id,
        after_value={"discipline_exempt": emp.discipline_exempt, "exempt_reason": emp.exempt_reason},
    )
    db.commit()
    return {"id": emp.id, "discipline_exempt": emp.discipline_exempt, "exempt_reason": emp.exempt_reason}


class ManagerAssignRequest(BaseModel):
    manager_id: uuid.UUID | None = None


@router.put("/employees/{employee_id}/manager")
def assign_employee_manager(
    employee_id: uuid.UUID,
    body: ManagerAssignRequest,
    hr: Employee = Depends(require_roles(UserRole.HR)),
    db: Session = Depends(get_db),
):
    """HR phân công lại Quản lý trực tiếp cho nhân viên và điều hướng các task cấp 1 đang chờ duyệt."""
    from app.core.enums import ApprovalTaskStatus
    from app.models import ApprovalTask, LeaveRequest

    emp = db.get(Employee, employee_id)
    if not emp:
        raise DomainError("Không tìm thấy nhân viên.")
    if body.manager_id == emp.id:
        raise DomainError("Nhân viên không thể làm quản lý của chính mình.")
    old_mgr_id = emp.manager_id
    emp.manager_id = body.manager_id
    db.flush()

    reassigned = 0
    if body.manager_id:
        pending_step1 = db.scalars(
            select(ApprovalTask)
            .join(LeaveRequest, ApprovalTask.leave_request_id == LeaveRequest.id)
            .where(
                LeaveRequest.employee_id == emp.id,
                ApprovalTask.status == ApprovalTaskStatus.PENDING,
                ApprovalTask.step_order == 1,
            )
        ).all()
        for t in pending_step1:
            t.assigned_to = body.manager_id
            reassigned += 1

    write_audit_log(
        db,
        actor_id=hr.id,
        actor_type="hr",
        action="employee_manager_updated",
        entity_type="employee",
        entity_id=emp.id,
        before_value={"manager_id": str(old_mgr_id) if old_mgr_id else None},
        after_value={"manager_id": str(body.manager_id) if body.manager_id else None, "reassigned_tasks": reassigned},
    )
    db.commit()
    return {"id": emp.id, "employee_code": emp.employee_code, "manager_id": emp.manager_id, "reassigned_tasks": reassigned}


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
            "crosses_midnight": r.crosses_midnight,
            "grace_late_minutes": r.grace_late_minutes,
            "grace_early_minutes": r.grace_early_minutes,
            "is_night_shift": r.is_night_shift,
            "is_active": r.is_active,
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
    _admin: Employee = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    dev = Device(**body.model_dump())
    db.add(dev)
    db.commit()
    return {"id": dev.id, "device_code": dev.device_code}


@router.put("/devices/{device_id}")
def update_device(
    device_id: uuid.UUID,
    body: DeviceUpdate,
    _admin: Employee = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    dev = db.get(Device, device_id)
    if not dev:
        raise DomainError("Không tìm thấy thiết bị.")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(dev, k, v)
    db.commit()
    return {"id": dev.id, "device_code": dev.device_code, "name": dev.name, "location": dev.location, "is_active": dev.is_active}


@router.delete("/devices/{device_id}")
def delete_device(
    device_id: uuid.UUID,
    _admin: Employee = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    dev = db.get(Device, device_id)
    if not dev:
        raise DomainError("Không tìm thấy thiết bị.")
    from app.models.attendance import RawScanLog
    has_scans = db.scalar(select(RawScanLog.id).where(RawScanLog.device_id == device_id).limit(1))
    if has_scans:
        dev.is_active = False
        msg = f"Đã vô hiệu hóa thiết bị {dev.name} (do có dữ liệu chấm công)."
    else:
        db.delete(dev)
        msg = f"Đã xóa thiết bị {dev.name} thành công."
    db.commit()
    return {"id": device_id, "message": msg}


@router.post("/shifts")
def create_shift(
    body: ShiftCreate,
    admin: Employee = Depends(require_roles(UserRole.ADMIN, UserRole.HR, UserRole.DIRECTOR)),
    db: Session = Depends(get_db),
):
    data = body.model_dump()
    if data["grace_late_minutes"] is None:
        data["grace_late_minutes"] = policy_service.get_int(db, "default_grace_late_minutes")
    if data["grace_early_minutes"] is None:
        data["grace_early_minutes"] = policy_service.get_int(db, "default_grace_early_minutes")
    if data["checkin_window_before_m"] is None:
        data["checkin_window_before_m"] = policy_service.get_int(db, "default_checkin_window_before_m")
    if data["checkout_window_after_m"] is None:
        data["checkout_window_after_m"] = policy_service.get_int(db, "default_checkout_window_after_m")
    shift = Shift(**data)
    db.add(shift)
    db.flush()
    write_audit_log(
        db,
        actor_id=admin.id,
        actor_type=admin.role.value,
        action="shift_created",
        entity_type="shift",
        entity_id=shift.id,
        after_value={"code": shift.code, "name": shift.name},
    )
    db.commit()
    return {"id": shift.id, "code": shift.code, "name": shift.name}


@router.put("/shifts/{shift_id}")
def update_shift(
    shift_id: uuid.UUID,
    body: ShiftUpdate,
    admin: Employee = Depends(require_roles(UserRole.ADMIN, UserRole.HR, UserRole.DIRECTOR)),
    db: Session = Depends(get_db),
):
    shift = db.get(Shift, shift_id)
    if not shift:
        raise DomainError("Không tìm thấy ca làm việc.")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(shift, k, v)
    write_audit_log(
        db,
        actor_id=admin.id,
        actor_type=admin.role.value,
        action="shift_updated",
        entity_type="shift",
        entity_id=shift.id,
        after_value={"code": shift.code, "name": shift.name, "start_time": str(shift.start_time), "end_time": str(shift.end_time)},
    )
    db.commit()
    return {"id": shift.id, "code": shift.code, "name": shift.name, "is_active": shift.is_active}


@router.delete("/shifts/{shift_id}")
def delete_shift(
    shift_id: uuid.UUID,
    admin: Employee = Depends(require_roles(UserRole.ADMIN, UserRole.HR, UserRole.DIRECTOR)),
    db: Session = Depends(get_db),
):
    shift = db.get(Shift, shift_id)
    if not shift:
        raise DomainError("Không tìm thấy ca làm việc.")
    has_sched = db.scalar(select(EmployeeSchedule.id).where(EmployeeSchedule.shift_id == shift_id).limit(1))
    if has_sched:
        shift.is_active = False
        action = "shift_deactivated"
        msg = f"Đã vô hiệu hóa ca {shift.name} do đã có lịch làm việc liên quan."
    else:
        db.delete(shift)
        action = "shift_deleted"
        msg = f"Đã xóa ca {shift.name} thành công."
    write_audit_log(
        db,
        actor_id=admin.id,
        actor_type="admin",
        action=action,
        entity_type="shift",
        entity_id=shift.id,
        after_value={"code": shift.code, "name": shift.name},
    )
    db.commit()
    return {"id": shift_id, "message": msg}


class EmployeeRoleUpdateRequest(BaseModel):
    role: UserRole | None = None
    roles: list[UserRole] | None = None
    exempt_attendance: bool | None = None


@router.put("/employees/{employee_id}/role")
def update_employee_role(
    employee_id: uuid.UUID,
    body: EmployeeRoleUpdateRequest,
    admin: Employee = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    """Chỉ Admin phân quyền tài khoản (hỗ trợ đa vai trò & cờ miễn chấm công Giám đốc)."""
    emp = db.get(Employee, employee_id)
    if not emp:
        raise DomainError("Không tìm thấy nhân viên.")
    before_val = {"role": emp.role.value, "roles": get_ordered_role_values(emp), "exempt_attendance": emp.exempt_attendance}

    if body.roles is not None and len(body.roles) > 0:
        priority = [UserRole.ADMIN, UserRole.DIRECTOR, UserRole.HR, UserRole.MANAGER, UserRole.EMPLOYEE]
        chosen_primary = next((r for r in priority if r in body.roles), body.roles[0])
        emp.role = chosen_primary
        emp.roles_json = [r.value for r in body.roles]
    elif body.role is not None:
        emp.role = body.role
        emp.roles_json = [body.role.value]

    if body.exempt_attendance is not None:
        emp.exempt_attendance = body.exempt_attendance
    elif UserRole.DIRECTOR in (body.roles or [emp.role]):
        emp.exempt_attendance = True

    db.flush()
    new_roles = get_ordered_role_values(emp)
    write_audit_log(
        db,
        actor_id=admin.id,
        actor_type="admin",
        action="employee_role_updated",
        entity_type="employee",
        entity_id=emp.id,
        before_value=before_val,
        after_value={"role": emp.role.value, "roles": new_roles, "exempt_attendance": emp.exempt_attendance},
    )
    db.commit()
    return {
        "id": emp.id,
        "employee_code": emp.employee_code,
        "role": emp.role.value,
        "roles": new_roles,
        "exempt_attendance": emp.exempt_attendance,
    }


@router.get("/policies")
def get_policies(
    _viewer: Employee = Depends(require_roles(UserRole.ADMIN, UserRole.HR, UserRole.DIRECTOR)),
    db: Session = Depends(get_db),
):
    """Ma trận mục 6: Admin chỉnh sửa, HR & Giám đốc được Xem 20+ tham số Quy chế động."""
    rows = policy_service.list_policies(db)
    db.commit()
    return rows


@router.put("/policies")
def update_policies(
    body: PolicyBulkUpdateRequest,
    actor: Employee = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    """Chỉ Admin cập nhật trực tiếp tham số Quy chế, lưu audit log gửi Giám đốc và đồng bộ scheduler."""
    updated = []
    for k, v in body.updates.items():
        updated.append(
            policy_service.set_policy(
                db, key=k, value=v, actor_id=actor.id, actor_role=actor.role.value, reason=body.reason
            )
        )
    db.commit()
    from app.services import scheduler_service

    scheduler_service.reload_scheduler_policies()
    return {"updated": updated}


@router.get("/ai-model-status")
def get_ai_model_status(
    _admin: Employee = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    from app.services.llm_service import get_gemini_status

    return {
        "model_version": policy_service.get_str(db, "cv_model_version"),
        "reencrypt_status": policy_service.get_str(db, "ai_reencrypt_status"),
        "gemini": get_gemini_status(db),
    }


class GeminiConfigUpdateRequest(BaseModel):
    api_key: str | None = None
    clear_api_key: bool = False
    model: str | None = None
    daily_limit: int | None = None


@router.put("/gemini-config")
def update_gemini_config(
    body: GeminiConfigUpdateRequest,
    admin: Employee = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    from app.services.llm_service import save_gemini_config

    status_data = save_gemini_config(
        db,
        api_key=body.api_key,
        clear_api_key=body.clear_api_key,
        model=body.model,
        daily_limit=body.daily_limit,
        actor_id=admin.id,
    )
    write_audit_log(
        db,
        actor_id=admin.id,
        actor_type="admin",
        action="gemini_config_updated",
        entity_type="system_policy",
        entity_id=None,
        after_value={
            "model": status_data["model"],
            "source": status_data["source"],
            "daily_limit": status_data["daily_limit"],
            "api_key_changed": bool((body.api_key or "").strip() or body.clear_api_key),
        },
        reason="Cập nhật cấu hình Gemini API",
    )
    db.commit()
    return status_data


@router.post("/gemini-config/test")
def test_gemini_config(
    _admin: Employee = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    from app.services.llm_service import get_gemini_status, test_gemini_connection

    result = test_gemini_connection(db)
    db.commit()
    return {**result, "gemini": get_gemini_status(db)}


class AiModelActionRequest(BaseModel):
    action: str  # upgrade | pause | rollback
    target_version: str | None = None


@router.post("/ai-model-action")
def act_ai_model(
    body: AiModelActionRequest,
    admin: Employee = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    """Ma trận mục 6: Chỉ Admin nâng cấp mô hình AI, tạm dừng hoặc quay lại phiên bản cũ."""
    cur_ver = policy_service.get_str(db, "cv_model_version")
    if body.action == "upgrade":
        new_ver = (body.target_version or "sface-2026-v2").strip()
        policy_service.set_policy(db, key="cv_model_version", value=new_ver, actor_id=admin.id, actor_role="admin", reason="Nâng cấp mô hình AI")
        policy_service.set_policy(db, key="ai_reencrypt_status", value="running", actor_id=admin.id, actor_role="admin", reason="Mã hóa lại vector khuôn mặt")
    elif body.action == "pause":
        policy_service.set_policy(db, key="ai_reencrypt_status", value="paused", actor_id=admin.id, actor_role="admin", reason="Tạm dừng mã hóa lại vector")
    elif body.action == "rollback":
        new_ver = (body.target_version or "sface-2023").strip()
        policy_service.set_policy(db, key="cv_model_version", value=new_ver, actor_id=admin.id, actor_role="admin", reason="Quay lại phiên bản mô hình AI cũ")
        policy_service.set_policy(db, key="ai_reencrypt_status", value="rolled_back", actor_id=admin.id, actor_role="admin", reason="Rollback mô hình AI")
    else:
        raise DomainError("Hành động không hợp lệ (upgrade | pause | rollback).")
    db.commit()
    return {
        "model_version": policy_service.get_str(db, "cv_model_version"),
        "reencrypt_status": policy_service.get_str(db, "ai_reencrypt_status"),
        "previous_version": cur_ver,
    }


@router.post("/approval-chains")
def create_approval_chain(
    body: ApprovalChainCreate,
    admin: Employee = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    ch = ApprovalChain(**body.model_dump())
    db.add(ch)
    db.flush()
    write_audit_log(
        db,
        actor_id=admin.id,
        actor_type="admin",
        action="approval_chain_created",
        entity_type="approval_chain",
        entity_id=ch.id,
        after_value={"step_order": ch.step_order, "approver_id": str(ch.approver_id)},
    )
    db.commit()
    return {"id": ch.id, "step_order": ch.step_order}


@router.get("/approval-chains")
def list_approval_chains(
    _staff: Employee = Depends(require_roles(UserRole.HR, UserRole.DIRECTOR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    rows = db.scalars(select(ApprovalChain).order_by(ApprovalChain.step_order)).all()
    depts = {d.id: d.code for d in db.scalars(select(Department)).all()}
    emps = {e.id: f"{e.employee_code} ({e.full_name})" for e in db.scalars(select(Employee)).all()}
    return [
        {
            "id": r.id,
            "department_code": depts.get(r.department_id),
            "employee_label": emps.get(r.employee_id),
            "step_order": r.step_order,
            "approver_label": emps.get(r.approver_id),
        }
        for r in rows
    ]


@router.get("/holidays")
def list_holidays(_user: Employee = Depends(get_current_employee), db: Session = Depends(get_db)):
    rows = db.scalars(select(HolidayCalendar).order_by(HolidayCalendar.holiday_date)).all()
    return [{"id": r.id, "holiday_date": r.holiday_date, "name": r.name, "is_paid": r.is_paid} for r in rows]


@router.get("/delegations")
def list_delegations(
    current: Employee = Depends(require_roles(UserRole.MANAGER, UserRole.HR, UserRole.DIRECTOR)),
    db: Session = Depends(get_db),
):
    stmt = select(Delegation).order_by(Delegation.valid_from.desc())
    if not has_any_role(current, UserRole.HR, UserRole.DIRECTOR):
        stmt = stmt.where((Delegation.delegator_id == current.id) | (Delegation.delegatee_id == current.id))
    rows = db.scalars(stmt).all()
    emps = {e.id: f"{e.employee_code} — {e.full_name}" for e in db.scalars(select(Employee)).all()}
    return [
        {
            "id": r.id,
            "delegator_id": r.delegator_id,
            "delegator_label": emps.get(r.delegator_id, str(r.delegator_id)),
            "delegatee_id": r.delegatee_id,
            "delegatee_label": emps.get(r.delegatee_id, str(r.delegatee_id)),
            "valid_from": r.valid_from,
            "valid_to": r.valid_to,
            "is_active": r.is_active,
        }
        for r in rows
    ]


@router.post("/schedules")
def assign_schedule(
    body: ScheduleCreate,
    _hr: Employee = Depends(require_roles(UserRole.HR)),
    db: Session = Depends(get_db),
):
    sched = EmployeeSchedule(**body.model_dump())
    db.add(sched)
    db.commit()
    return {"id": sched.id, "work_date": sched.work_date}


@router.post("/holidays")
def create_holiday(
    body: HolidayCreate,
    admin: Employee = Depends(require_roles(UserRole.ADMIN, UserRole.HR, UserRole.DIRECTOR)),
    db: Session = Depends(get_db),
):
    existed = db.scalar(select(HolidayCalendar).where(HolidayCalendar.holiday_date == body.holiday_date))
    if existed:
        raise DomainError(f"Ngày {body.holiday_date.strftime('%d/%m/%Y')} đã có lịch lễ ({existed.name}).")
    hol = HolidayCalendar(**body.model_dump())
    db.add(hol)
    db.flush()
    write_audit_log(
        db,
        actor_id=admin.id,
        actor_type=admin.role.value,
        action="holiday_created",
        entity_type="holiday",
        entity_id=hol.id,
        after_value={"holiday_date": hol.holiday_date.isoformat(), "name": hol.name},
    )
    db.commit()
    return {"id": hol.id, "holiday_date": hol.holiday_date, "name": hol.name, "is_paid": hol.is_paid}


@router.put("/holidays/{holiday_id}")
def update_holiday(
    holiday_id: uuid.UUID,
    body: HolidayUpdate,
    admin: Employee = Depends(require_roles(UserRole.ADMIN, UserRole.HR, UserRole.DIRECTOR)),
    db: Session = Depends(get_db),
):
    hol = db.get(HolidayCalendar, holiday_id)
    if not hol:
        raise DomainError("Không tìm thấy ngày lễ.")
    if body.holiday_date is not None and body.holiday_date != hol.holiday_date:
        dup = db.scalar(
            select(HolidayCalendar).where(
                HolidayCalendar.holiday_date == body.holiday_date,
                HolidayCalendar.id != holiday_id,
            )
        )
        if dup:
            raise DomainError(f"Ngày {body.holiday_date.strftime('%d/%m/%Y')} đã có lịch lễ ({dup.name}).")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(hol, k, v)
    write_audit_log(
        db,
        actor_id=admin.id,
        actor_type=admin.role.value,
        action="holiday_updated",
        entity_type="holiday",
        entity_id=hol.id,
        after_value={"holiday_date": hol.holiday_date.isoformat(), "name": hol.name, "is_paid": hol.is_paid},
    )
    db.commit()
    return {"id": hol.id, "holiday_date": hol.holiday_date, "name": hol.name, "is_paid": hol.is_paid}


@router.delete("/holidays/{holiday_id}")
def delete_holiday(
    holiday_id: uuid.UUID,
    admin: Employee = Depends(require_roles(UserRole.ADMIN, UserRole.HR, UserRole.DIRECTOR)),
    db: Session = Depends(get_db),
):
    hol = db.get(HolidayCalendar, holiday_id)
    if not hol:
        raise DomainError("Không tìm thấy ngày lễ.")
    h_date = hol.holiday_date.isoformat()
    h_name = hol.name
    db.delete(hol)
    write_audit_log(
        db,
        actor_id=admin.id,
        actor_type=admin.role.value,
        action="holiday_deleted",
        entity_type="holiday",
        entity_id=holiday_id,
        after_value={"holiday_date": h_date, "name": h_name},
    )
    db.commit()
    return {"id": holiday_id, "message": "Đã xóa ngày lễ."}


@router.post("/leave-balances")
def upsert_leave_balance(
    body: LeaveBalanceCreate,
    _hr: Employee = Depends(require_roles(UserRole.HR)),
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
    current: Employee = Depends(require_roles(UserRole.MANAGER, UserRole.HR, UserRole.DIRECTOR)),
    db: Session = Depends(get_db),
):
    if body.valid_to <= body.valid_from:
        raise DomainError("valid_to phải sau valid_from.")
    delegator_id = body.delegator_id if (has_any_role(current, UserRole.HR, UserRole.DIRECTOR) and body.delegator_id) else current.id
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
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.DIRECTOR)),
    db: Session = Depends(get_db),
):
    existed = db.scalar(select(PayrollPeriod).where(PayrollPeriod.period_code == body.period_code))
    if existed:
        raise DomainError(f"Kỳ công {body.period_code} đã tồn tại.")
    p = PayrollPeriod(**body.model_dump(), status=PayrollPeriodStatus.OPEN)
    db.add(p)
    db.flush()
    write_audit_log(
        db,
        actor_id=_hr.id,
        actor_type=_hr.role.value,
        action="payroll_period_created",
        entity_type="payroll_period",
        entity_id=p.id,
        after_value={"period_code": p.period_code, "start_date": p.start_date.isoformat(), "end_date": p.end_date.isoformat()},
    )
    db.commit()
    return {"id": p.id, "period_code": p.period_code, "status": p.status.value}


class AnnouncementCreate(BaseModel):
    title: str
    content: str
    event_date: date | None = None
    target_department_id: uuid.UUID | None = None


class AnnouncementUpdate(BaseModel):
    title: str | None = None
    content: str | None = None
    event_date: date | None = None
    target_department_id: uuid.UUID | None = None


@router.get("/announcements")
def list_announcements(
    current: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    """Danh sách thông báo từ HR / Ban Giám đốc / Quản lý gửi tới nhân viên."""
    stmt = select(Announcement).order_by(Announcement.created_at.desc()).limit(50)
    if not has_any_role(current, UserRole.HR, UserRole.DIRECTOR, UserRole.ADMIN):
        if current.department_id:
            stmt = stmt.where(
                (Announcement.target_department_id.is_(None))
                | (Announcement.target_department_id == current.department_id)
                | (Announcement.created_by_id == current.id)
            )
        else:
            stmt = stmt.where(
                (Announcement.target_department_id.is_(None))
                | (Announcement.created_by_id == current.id)
            )
    rows = db.scalars(stmt).all()
    dept_ids = {a.target_department_id for a in rows if a.target_department_id}
    creator_ids = {a.created_by_id for a in rows if a.created_by_id}
    depts = (
        {d.id: d for d in db.scalars(select(Department).where(Department.id.in_(dept_ids))).all()}
        if dept_ids
        else {}
    )
    creators = (
        {e.id: e for e in db.scalars(select(Employee).where(Employee.id.in_(creator_ids))).all()}
        if creator_ids
        else {}
    )
    return [
        {
            "id": a.id,
            "title": a.title,
            "content": a.content,
            "event_date": a.event_date,
            "target_department_id": a.target_department_id,
            "target_department_name": depts[a.target_department_id].name if a.target_department_id in depts else "Toàn công ty",
            "created_by_id": a.created_by_id,
            "created_by_name": creators[a.created_by_id].full_name if a.created_by_id in creators else "Hệ thống",
            "created_by_role": creators[a.created_by_id].role.value if a.created_by_id in creators else None,
            "created_at": a.created_at,
        }
        for a in rows
    ]


@router.post("/announcements")
def create_announcement(
    body: AnnouncementCreate,
    current: Employee = Depends(require_roles(UserRole.HR, UserRole.DIRECTOR, UserRole.MANAGER, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    title = body.title.strip()
    content = body.content.strip()
    if not title or not content:
        raise DomainError("Vui lòng nhập đầy đủ tiêu đề và nội dung thông báo.")
    target_dept_id = body.target_department_id
    if not has_any_role(current, UserRole.HR, UserRole.DIRECTOR, UserRole.ADMIN) and target_dept_id is None:
        target_dept_id = current.department_id
    ann = Announcement(
        title=title,
        content=content,
        event_date=body.event_date,
        target_department_id=target_dept_id,
        created_by_id=current.id,
    )
    db.add(ann)
    db.flush()
    write_audit_log(
        db,
        actor_id=current.id,
        actor_type=current.role.value,
        action="announcement_created",
        entity_type="announcement",
        entity_id=ann.id,
        after_value={"title": ann.title, "event_date": ann.event_date.isoformat() if ann.event_date else None},
    )
    db.commit()
    return {"id": ann.id, "title": ann.title, "event_date": ann.event_date}


@router.put("/announcements/{announcement_id}")
def update_announcement(
    announcement_id: uuid.UUID,
    body: AnnouncementUpdate,
    current: Employee = Depends(require_roles(UserRole.HR, UserRole.DIRECTOR, UserRole.MANAGER, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    ann = db.get(Announcement, announcement_id)
    if not ann:
        raise DomainError("Không tìm thấy thông báo.")
    if not has_any_role(current, UserRole.HR, UserRole.DIRECTOR, UserRole.ADMIN) and ann.created_by_id != current.id:
        raise DomainError("Bạn chỉ có thể sửa thông báo do mình tạo.")
    data = body.model_dump(exclude_unset=True)
    if "title" in data and data["title"] is not None:
        data["title"] = data["title"].strip()
        if not data["title"]:
            raise DomainError("Tiêu đề thông báo không được để trống.")
    if "content" in data and data["content"] is not None:
        data["content"] = data["content"].strip()
        if not data["content"]:
            raise DomainError("Nội dung thông báo không được để trống.")
    for k, v in data.items():
        setattr(ann, k, v)
    write_audit_log(
        db,
        actor_id=current.id,
        actor_type=current.role.value,
        action="announcement_updated",
        entity_type="announcement",
        entity_id=ann.id,
        after_value={"title": ann.title, "event_date": ann.event_date.isoformat() if ann.event_date else None},
    )
    db.commit()
    return {"id": ann.id, "title": ann.title, "event_date": ann.event_date}


@router.delete("/announcements/{announcement_id}")
def delete_announcement(
    announcement_id: uuid.UUID,
    current: Employee = Depends(require_roles(UserRole.HR, UserRole.DIRECTOR, UserRole.MANAGER, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    ann = db.get(Announcement, announcement_id)
    if not ann:
        raise DomainError("Không tìm thấy thông báo.")
    if not has_any_role(current, UserRole.HR, UserRole.DIRECTOR, UserRole.ADMIN) and ann.created_by_id != current.id:
        raise DomainError("Bạn chỉ có thể xóa thông báo do mình tạo.")
    title = ann.title
    db.delete(ann)
    write_audit_log(
        db,
        actor_id=current.id,
        actor_type=current.role.value,
        action="announcement_deleted",
        entity_type="announcement",
        entity_id=announcement_id,
        after_value={"title": title},
    )
    db.commit()
    return {"id": announcement_id, "message": "Đã xóa thông báo."}
