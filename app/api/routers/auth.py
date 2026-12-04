import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.enums import EmploymentStatus, UserRole
from app.core.security import (
    create_access_token,
    get_current_employee,
    get_ordered_role_values,
    has_any_role,
    hash_password,
    verify_password,
)
from app.models import Department, Employee
from app.services.audit_service import write_audit_log

router = APIRouter()


class LoginRequest(BaseModel):
    employee_code: str
    password: str


class RegisterRequest(BaseModel):
    employee_code: str
    full_name: str
    department_id: uuid.UUID
    password: str


@router.get("/client-config")
def client_config(db: Session = Depends(get_db)):
    """Cấu hình động từ bảng Quy chế cho Kiosk và Web Portal (không hard-code)."""
    from app.services import policy_service

    return {
        "kiosk_idle_timeout_seconds": policy_service.get_int(db, "kiosk_idle_timeout_seconds"),
        "portal_idle_timeout_seconds": policy_service.get_int(db, "portal_idle_timeout_seconds"),
        "default_shift_start": policy_service.get_str(db, "default_shift_start"),
        "default_morning_end": policy_service.get_str(db, "default_morning_end"),
        "default_afternoon_start": policy_service.get_str(db, "default_afternoon_start"),
        "default_shift_end": policy_service.get_str(db, "default_shift_end"),
        "monthly_leave_days": float(policy_service.get_float(db, "monthly_leave_days")),
        "liveness_threshold": float(policy_service.get_float(db, "liveness_threshold")),
        "face_match_threshold": float(policy_service.get_float(db, "face_match_threshold")),
        "face_margin_threshold": float(policy_service.get_float(db, "face_margin_threshold")),
        "scan_dedup_minutes": policy_service.get_int(db, "scan_dedup_minutes"),
    }


class KioskUnlockRequest(BaseModel):
    pin: str | None = None
    employee_code: str | None = None
    password: str | None = None


@router.post("/kiosk-unlock")
def unlock_kiosk(body: KioskUnlockRequest, db: Session = Depends(get_db)):
    """Ma trận mục 6: HR mở Kiosk chỉ ĐK mặt (face_only); Admin mở cả Tech View (full)."""
    from app.services import policy_service

    if body.employee_code and body.password:
        emp = db.scalar(select(Employee).where(Employee.employee_code == body.employee_code.strip()))
        if not emp or emp.status == EmploymentStatus.RESIGNED or not emp.password_hash or not verify_password(body.password, emp.password_hash):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Sai mã nhân viên hoặc mật khẩu.")
        if has_any_role(emp, UserRole.ADMIN):
            return {"scope": "full", "role": "admin", "actor_code": emp.employee_code}
        if has_any_role(emp, UserRole.HR):
            return {"scope": "face_only", "role": "hr", "actor_code": emp.employee_code}
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Chỉ HR (ĐK mặt) hoặc Admin mới có quyền mở khóa Kiosk.")

    pin = (body.pin or "").strip()
    if not pin:
        raise HTTPException(status_code=400, detail="Vui lòng nhập PIN hoặc tài khoản HR/Admin.")
    if pin == policy_service.get_str(db, "kiosk_admin_pin"):
        return {"scope": "full", "role": "admin", "actor_code": "PIN_ADMIN"}
    if pin == policy_service.get_str(db, "kiosk_hr_pin"):
        return {"scope": "face_only", "role": "hr", "actor_code": "PIN_HR"}
    raise HTTPException(status_code=403, detail="Mã PIN Kiosk không chính xác.")


@router.get("/departments")
def public_departments(db: Session = Depends(get_db)):
    """Danh sách phòng ban cho màn hình đăng ký nhân viên mới."""
    rows = db.scalars(select(Department).order_by(Department.code)).all()
    return [{"id": r.id, "code": r.code, "name": r.name} for r in rows]


@router.post("/register")
def register_employee(body: RegisterRequest, db: Session = Depends(get_db)):
    """Nhân viên mới tự đăng ký tài khoản tại Kiosk (bắt buộc Mã NV chuẩn + Họ tên để đồng bộ)."""
    code = body.employee_code.strip().upper()
    full_name = " ".join(body.full_name.split())
    if not re.match(r"^[A-Z0-9_-]{2,32}$", code):
        raise HTTPException(
            status_code=400,
            detail="Mã nhân viên bắt buộc viết liền không dấu, 2–32 ký tự (VD: NV03).",
        )
    if len(full_name) < 2:
        raise HTTPException(status_code=400, detail="Vui lòng nhập đầy đủ Họ và tên nhân viên.")
    if len(body.password) < 4:
        raise HTTPException(status_code=400, detail="Mật khẩu phải có ít nhất 4 ký tự.")

    if db.scalar(select(Employee).where(Employee.employee_code == code)):
        raise HTTPException(status_code=409, detail=f"Mã nhân viên '{code}' đã tồn tại. Vui lòng đăng nhập.")

    dept = db.get(Department, body.department_id)
    if not dept:
        raise HTTPException(status_code=400, detail="Phòng ban không hợp lệ.")

    auto_mgr_id = dept.manager_id
    if not auto_mgr_id:
        dept_mgr = db.scalar(
            select(Employee)
            .where(
                Employee.department_id == dept.id,
                Employee.status == EmploymentStatus.ACTIVE,
                Employee.role == UserRole.MANAGER,
            )
            .order_by(Employee.employee_code)
        )
        if dept_mgr:
            auto_mgr_id = dept_mgr.id

    emp = Employee(
        employee_code=code,
        full_name=full_name,
        department_id=dept.id,
        manager_id=auto_mgr_id,
        role=UserRole.EMPLOYEE,
        status=EmploymentStatus.PENDING_HR,
        password_hash=hash_password(body.password),
    )
    db.add(emp)
    db.flush()
    write_audit_log(
        db,
        actor_id=emp.id,
        actor_type="employee",
        action="employee_self_registered",
        entity_type="employee",
        entity_id=emp.id,
        after_value={"employee_code": emp.employee_code, "full_name": emp.full_name, "department": dept.code},
    )
    db.commit()

    token = create_access_token(emp.id, emp.role)
    return {
        "access_token": token,
        "token_type": "bearer",
        "employee": {"id": emp.id, "employee_code": emp.employee_code, "full_name": emp.full_name, "role": emp.role.value},
    }


@router.post("/login")
def login(body: LoginRequest, db: Session = Depends(get_db)):
    emp = db.scalar(select(Employee).where(Employee.employee_code == body.employee_code.strip()))
    if not emp or emp.status == EmploymentStatus.RESIGNED:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Sai mã nhân viên hoặc mật khẩu.")
    if not emp.password_hash or not verify_password(body.password, emp.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Sai mã nhân viên hoặc mật khẩu.")
    token = create_access_token(emp.id, emp.role)
    roles = get_ordered_role_values(emp)
    return {
        "access_token": token,
        "token_type": "bearer",
        "employee": {
            "id": emp.id,
            "employee_code": emp.employee_code,
            "full_name": emp.full_name,
            "role": emp.role.value,
            "roles": roles,
            "exempt_attendance": emp.exempt_attendance,
            "is_system_account": emp.is_system_account,
        },
    }


@router.get("/me")
def me(current: Employee = Depends(get_current_employee)):
    return {
        "id": current.id,
        "employee_code": current.employee_code,
        "full_name": current.full_name,
        "role": current.role.value,
        "roles": get_ordered_role_values(current),
        "department_id": current.department_id,
        "exempt_attendance": current.exempt_attendance,
        "is_system_account": current.is_system_account,
    }
