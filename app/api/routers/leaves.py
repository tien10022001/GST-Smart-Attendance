import uuid
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.enums import ApprovalTaskStatus, DayPart, EmploymentStatus, RequestSource, UserRole
from app.core.security import get_current_employee, require_roles
from app.models import ApprovalTask, Employee, LeaveBalance, LeaveRequest, LeaveType
from app.services import leave_service

router = APIRouter()


class CreateLeaveRequest(BaseModel):
    employee_id: uuid.UUID | None = None
    leave_type_code: str
    start_at: datetime
    end_at: datetime
    day_part: DayPart = DayPart.FULL
    total_days: Decimal
    reason: str | None = None
    is_urgent: bool = False


class ConfirmAction(BaseModel):
    accept: bool


class ApproveAction(BaseModel):
    approve: bool
    reason: str | None = None


class CancelAction(BaseModel):
    reason: str


@router.get("/my")
def my_leaves_and_balances(current: Employee = Depends(get_current_employee), db: Session = Depends(get_db)):
    """Đơn nghỉ và số dư quỹ phép tháng hiện tại của nhân viên đang đăng nhập."""
    year, month = leave_service.get_balance_period(datetime.now(timezone.utc))
    if current.status == EmploymentStatus.ACTIVE:
        al = db.scalar(select(LeaveType).where(LeaveType.code == "AL", LeaveType.is_active.is_(True)))
        if al:
            existed = db.scalar(
                select(LeaveBalance).where(
                    LeaveBalance.employee_id == current.id,
                    LeaveBalance.leave_type_id == al.id,
                    LeaveBalance.year == year,
                    LeaveBalance.month == month,
                )
            )
            if not existed:
                leave_service.ensure_monthly_balance(
                    db, employee_id=current.id, leave_type=al, year=year, month=month
                )
                db.commit()

    bals = db.execute(
        select(LeaveBalance, LeaveType)
        .join(LeaveType, LeaveBalance.leave_type_id == LeaveType.id)
        .where(
            LeaveBalance.employee_id == current.id,
            LeaveBalance.year == year,
            LeaveBalance.month == month,
        )
    ).all()
    reqs = db.execute(
        select(LeaveRequest, LeaveType)
        .join(LeaveType, LeaveRequest.leave_type_id == LeaveType.id)
        .where(LeaveRequest.employee_id == current.id)
        .order_by(LeaveRequest.created_at.desc())
        .limit(30)
    ).all()
    return {
        "balances": [
            {
                "leave_type_code": lt.code,
                "leave_type_name": lt.name,
                "year": b.year,
                "month": b.month,
                "total_days": str(b.total_days),
                "held_days": str(b.held_days),
                "used_days": str(b.used_days),
                "available_days": str(b.available_days),
            }
            for b, lt in bals
        ],
        "requests": [
            {
                "id": r.id,
                "request_code": r.request_code,
                "leave_type_name": lt.name,
                "source": r.source.value,
                "start_at": r.start_at,
                "end_at": r.end_at,
                "total_days": str(r.total_days),
                "status": r.status.value,
                "is_on_behalf": r.is_on_behalf,
            }
            for r, lt in reqs
        ],
    }


@router.post("")
def create_leave(
    body: CreateLeaveRequest,
    current: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    target_emp_id = body.employee_id or current.id
    source = (
        RequestSource.MANAGER_ON_BEHALF
        if (target_emp_id != current.id and current.role in (UserRole.MANAGER, UserRole.HR, UserRole.ADMIN))
        else RequestSource.WEB_FORM
    )
    req = leave_service.create_leave_request(
        db,
        source=source,
        requester_id=current.id,
        employee_id=target_emp_id,
        leave_type_code=body.leave_type_code,
        start_at=body.start_at,
        end_at=body.end_at,
        day_part=body.day_part,
        total_days=body.total_days,
        reason=body.reason,
        is_urgent=body.is_urgent,
    )
    db.commit()
    return {"id": req.id, "request_code": req.request_code, "status": req.status.value, "held_days": str(req.held_days)}


@router.post("/{request_id}/confirm-on-behalf")
def confirm_on_behalf(
    request_id: uuid.UUID,
    body: ConfirmAction,
    current: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    req = leave_service.confirm_on_behalf_request(
        db, request_id=request_id, employee_id=current.id, accept=body.accept
    )
    db.commit()
    return {"id": req.id, "status": req.status.value}


@router.post("/{request_id}/confirm-unpaid-split")
def confirm_unpaid_split(
    request_id: uuid.UUID,
    body: ConfirmAction,
    current: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    reqs = leave_service.confirm_unpaid_split(
        db, request_id=request_id, employee_id=current.id, accept=body.accept
    )
    db.commit()
    return [{"id": r.id, "status": r.status.value, "total_days": str(r.total_days)} for r in reqs]


@router.post("/{request_id}/act")
def act_on_leave(
    request_id: uuid.UUID,
    body: ApproveAction,
    current: Employee = Depends(require_roles(UserRole.MANAGER, UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    req = leave_service.act_on_leave_request(
        db, request_id=request_id, actor_id=current.id, approve=body.approve, reason=body.reason
    )
    db.commit()
    return {"id": req.id, "status": req.status.value}


@router.post("/{request_id}/cancel")
def cancel_leave(
    request_id: uuid.UUID,
    body: CancelAction,
    current: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    req = leave_service.cancel_leave_request(db, request_id=request_id, actor_id=current.id, reason=body.reason)
    db.commit()
    return {"id": req.id, "status": req.status.value}


@router.get("/all")
def list_all_leave_requests(
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    """Danh sách toàn bộ đơn xin nghỉ (từ Zalo Bot / Web Form / Tạo hộ) bắn qua trang Quản lý HR."""
    rows = db.execute(
        select(LeaveRequest, Employee, LeaveType)
        .join(Employee, LeaveRequest.employee_id == Employee.id)
        .join(LeaveType, LeaveRequest.leave_type_id == LeaveType.id)
        .order_by(LeaveRequest.created_at.desc())
        .limit(50)
    ).all()
    return [
        {
            "id": r.id,
            "request_code": r.request_code,
            "employee_code": emp.employee_code,
            "employee_name": emp.full_name,
            "leave_type_code": lt.code,
            "leave_type_name": lt.name,
            "source": r.source.value,
            "start_at": r.start_at,
            "end_at": r.end_at,
            "day_part": r.day_part.value,
            "total_days": str(r.total_days),
            "reason": r.reason,
            "raw_message_text": r.raw_message_text,
            "status": r.status.value,
            "is_late_submission": r.is_late_submission,
            "created_at": r.created_at,
        }
        for r, emp, lt in rows
    ]


@router.get("/pending-tasks")
def list_my_pending_tasks(
    current: Employee = Depends(require_roles(UserRole.MANAGER, UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    stmt = (
        select(ApprovalTask, LeaveRequest, Employee, LeaveType)
        .join(LeaveRequest, ApprovalTask.leave_request_id == LeaveRequest.id)
        .join(Employee, LeaveRequest.employee_id == Employee.id)
        .join(LeaveType, LeaveRequest.leave_type_id == LeaveType.id)
        .where(ApprovalTask.status == ApprovalTaskStatus.PENDING)
    )
    if current.role not in (UserRole.HR, UserRole.ADMIN):
        stmt = stmt.where(ApprovalTask.assigned_to == current.id)

    rows = db.execute(stmt.order_by(ApprovalTask.due_at.asc())).all()
    assignee_ids = {t.assigned_to for t, _, _, _ in rows}
    assignees = (
        {e.id: e for e in db.scalars(select(Employee).where(Employee.id.in_(assignee_ids))).all()}
        if assignee_ids
        else {}
    )
    return [
        {
            "task_id": t.id,
            "leave_request_id": r.id,
            "request_code": r.request_code,
            "employee_id": r.employee_id,
            "employee_code": emp.employee_code,
            "employee_name": emp.full_name,
            "leave_type_name": lt.name,
            "source": r.source.value,
            "raw_message_text": r.raw_message_text,
            "reason": r.reason,
            "start_at": r.start_at,
            "end_at": r.end_at,
            "total_days": str(r.total_days),
            "status": r.status.value,
            "assigned_to_code": assignees[t.assigned_to].employee_code if t.assigned_to in assignees else None,
            "assigned_to_name": assignees[t.assigned_to].full_name if t.assigned_to in assignees else None,
            "is_late_submission": r.is_late_submission,
            "due_at": t.due_at,
            "reminded_count": t.reminded_count,
            "escalation_level": t.escalation_level,
        }
        for t, r, emp, lt in rows
    ]


@router.post("/process-overdue")
def trigger_overdue_reminders(
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    result = leave_service.process_overdue_approval_tasks(db)
    db.commit()
    return result
