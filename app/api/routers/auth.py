import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.enums import EmploymentStatus, UserRole
from app.core.security import create_access_token, get_current_employee, hash_password, verify_password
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
def client_config():
    """Cấu hình động cho Kiosk và Web Portal (timeout tự đăng xuất khi không thao tác)."""
    return {
        "kiosk_idle_timeout_seconds": settings.kiosk_idle_timeout_seconds,
        "portal_idle_timeout_seconds": settings.portal_idle_timeout_seconds,
    }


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

    emp = Employee(
        employee_code=code,
        full_name=full_name,
        department_id=dept.id,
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
    return {
        "access_token": token,
        "token_type": "bearer",
        "employee": {"id": emp.id, "employee_code": emp.employee_code, "full_name": emp.full_name, "role": emp.role.value},
    }


@router.get("/me")
def me(current: Employee = Depends(get_current_employee)):
    return {
        "id": current.id,
        "employee_code": current.employee_code,
        "full_name": current.full_name,
        "role": current.role.value,
        "department_id": current.department_id,
    }
