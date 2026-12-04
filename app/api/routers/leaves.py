import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.enums import ApprovalTaskStatus, DayPart, EmploymentStatus, LeaveRequestStatus, RequestSource, UserRole
from app.core.security import get_current_employee, has_any_role, require_roles
from app.models import ApprovalTask, Employee, LeaveBalance, LeaveRequest, LeaveType
from app.services import leave_service

VN_TZ = timezone(timedelta(hours=7))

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
    doc_reference: str | None = None


class ConfirmAction(BaseModel):
    accept: bool


class ApproveAction(BaseModel):
    approve: bool
    reason: str | None = None


class CancelAction(BaseModel):
    reason: str


class AskMoreAction(BaseModel):
    note: str


class ReplyClarificationAction(BaseModel):
    reply: str


class DocumentSubmitRequest(BaseModel):
    doc_reference: str


class DocumentVerifyRequest(BaseModel):
    approve: bool = True
    note: str | None = None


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

    req_ids = [r.id for r, _ in reqs]
    tasks_by_req: dict[uuid.UUID, list[ApprovalTask]] = {}
    emp_name_map: dict[uuid.UUID, str] = {}
    if req_ids:
        all_tasks = db.scalars(
            select(ApprovalTask)
            .where(ApprovalTask.leave_request_id.in_(req_ids))
            .order_by(ApprovalTask.step_order.asc(), ApprovalTask.created_at.asc())
        ).all()
        actor_ids = set()
        for t in all_tasks:
            tasks_by_req.setdefault(t.leave_request_id, []).append(t)
            if t.acted_by:
                actor_ids.add(t.acted_by)
            if t.assigned_to:
                actor_ids.add(t.assigned_to)
        if actor_ids:
            for e in db.scalars(select(Employee).where(Employee.id.in_(actor_ids))).all():
                emp_name_map[e.id] = e.full_name

    def _serialize_my_req(r: LeaveRequest, lt: LeaveType) -> dict:
        steps = []
        latest_reason = None
        for t in tasks_by_req.get(r.id, []):
            who = emp_name_map.get(t.acted_by) if t.acted_by else emp_name_map.get(t.assigned_to)
            steps.append(
                {
                    "step_order": t.step_order,
                    "status": t.status.value,
                    "approver_name": who or "Quản lý",
                    "decision_reason": t.decision_reason,
                    "acted_at": t.acted_at,
                }
            )
            if t.decision_reason:
                latest_reason = t.decision_reason
        return {
            "id": r.id,
            "request_code": r.request_code,
            "employee_id": r.employee_id,
            "employee_name": current.full_name,
            "employee_code": current.employee_code,
            "leave_type_name": lt.name,
            "source": r.source.value,
            "start_at": r.start_at,
            "end_at": r.end_at,
            "total_days": str(r.total_days),
            "reason": r.reason,
            "handover_to": r.handover_to,
            "clarification_note": r.clarification_note,
            "sla_paused": r.sla_paused,
            "requires_two_level": r.requires_two_level,
            "status": r.status.value,
            "is_on_behalf": r.is_on_behalf,
            "doc_status": r.doc_status.value if hasattr(r.doc_status, "value") else r.doc_status,
            "doc_reference": r.doc_reference,
            "decision_reason": latest_reason,
            "approval_steps": steps,
            "created_at": r.created_at,
        }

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
        "requests": [_serialize_my_req(r, lt) for r, lt in reqs],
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
        if (target_emp_id != current.id and has_any_role(current, UserRole.MANAGER, UserRole.HR, UserRole.DIRECTOR, UserRole.ADMIN))
        else RequestSource.WEB_FORM
    )
    computed_days = leave_service.count_working_days(db, body.start_at, body.end_at)
    eff_days = computed_days if (computed_days > Decimal("1.00") and computed_days > body.total_days) else body.total_days
    req = leave_service.create_leave_request(
        db,
        source=source,
        requester_id=current.id,
        employee_id=target_emp_id,
        leave_type_code=body.leave_type_code,
        start_at=body.start_at,
        end_at=body.end_at,
        day_part=body.day_part,
        total_days=eff_days,
        reason=body.reason,
        is_urgent=body.is_urgent,
        doc_reference=body.doc_reference,
    )
    db.commit()
    return {
        "id": req.id,
        "request_code": req.request_code,
        "status": req.status.value,
        "held_days": str(req.held_days),
        "requires_two_level": req.requires_two_level,
        "advance_notice_violated": req.advance_notice_violated,
        "doc_status": req.doc_status,
        "doc_due_at": req.doc_due_at,
    }


@router.post("/{request_id}/document")
def submit_document(
    request_id: uuid.UUID,
    body: DocumentSubmitRequest,
    current: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    req = leave_service.submit_leave_document(
        db, request_id=request_id, actor_id=current.id, doc_reference=body.doc_reference
    )
    db.commit()
    return {"id": req.id, "request_code": req.request_code, "doc_status": req.doc_status, "doc_reference": req.doc_reference}


@router.post("/{request_id}/verify-document")
def verify_document(
    request_id: uuid.UUID,
    body: DocumentVerifyRequest,
    hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    req = leave_service.verify_leave_document(
        db, request_id=request_id, actor_id=hr.id, approve=body.approve, note=body.note
    )
    db.commit()
    return {"id": req.id, "request_code": req.request_code, "doc_status": req.doc_status}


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
    current: Employee = Depends(require_roles(UserRole.MANAGER, UserRole.HR, UserRole.DIRECTOR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    req = leave_service.act_on_leave_request(
        db, request_id=request_id, actor_id=current.id, approve=body.approve, reason=body.reason
    )
    db.commit()
    return {"id": req.id, "status": req.status.value}


@router.post("/{request_id}/ask-more")
def ask_more_leave(
    request_id: uuid.UUID,
    body: AskMoreAction,
    current: Employee = Depends(require_roles(UserRole.MANAGER, UserRole.HR, UserRole.DIRECTOR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    req = leave_service.ask_more_on_leave(db, request_id=request_id, actor_id=current.id, note=body.note)
    db.commit()
    return {"id": req.id, "sla_paused": req.sla_paused, "clarification_note": req.clarification_note}


@router.post("/{request_id}/reply-clarification")
def reply_clarification_leave(
    request_id: uuid.UUID,
    body: ReplyClarificationAction,
    current: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    req = leave_service.reply_leave_clarification(
        db, request_id=request_id, employee_id=current.id, reply=body.reply
    )
    db.commit()
    return {"id": req.id, "sla_paused": req.sla_paused, "reason": req.reason}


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
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.DIRECTOR, UserRole.ADMIN)),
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
            "requires_two_level": r.requires_two_level,
            "doc_status": r.doc_status,
            "doc_reference": r.doc_reference,
            "created_at": r.created_at,
        }
        for r, emp, lt in rows
    ]


@router.get("/pending-tasks")
def list_my_pending_tasks(
    current: Employee = Depends(require_roles(UserRole.MANAGER, UserRole.HR, UserRole.DIRECTOR)),
    db: Session = Depends(get_db),
):
    stmt = (
        select(ApprovalTask, LeaveRequest, Employee, LeaveType)
        .join(LeaveRequest, ApprovalTask.leave_request_id == LeaveRequest.id)
        .join(Employee, LeaveRequest.employee_id == Employee.id)
        .join(LeaveType, LeaveRequest.leave_type_id == LeaveType.id)
        .where(ApprovalTask.status == ApprovalTaskStatus.PENDING)
    )
    if not has_any_role(current, UserRole.HR, UserRole.DIRECTOR):
        stmt = stmt.where(ApprovalTask.assigned_to == current.id)

    rows = db.execute(stmt.order_by(ApprovalTask.due_at.asc())).all()
    assignee_ids = {t.assigned_to for t, _, _, _ in rows}
    assignees = (
        {e.id: e for e in db.scalars(select(Employee).where(Employee.id.in_(assignee_ids))).all()}
        if assignee_ids
        else {}
    )
    now_utc = datetime.now(timezone.utc)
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
            "step_order": t.step_order,
            "assigned_to_code": assignees[t.assigned_to].employee_code if t.assigned_to in assignees else None,
            "assigned_to_name": assignees[t.assigned_to].full_name if t.assigned_to in assignees else None,
            "is_late_submission": r.is_late_submission,
            "due_at": t.due_at,
            "reminded_count": t.reminded_count,
            "escalation_level": t.escalation_level,
            "escalated_to_hr": t.escalated_to_hr,
            "sla_paused": r.sla_paused,
            "clarification_note": r.clarification_note,
            "handover_to": r.handover_to,
            "doc_reference": r.doc_reference,
            "created_at": r.created_at,
            "sla_hours_left": max(
                0,
                round(((t.due_at.replace(tzinfo=timezone.utc) if t.due_at.tzinfo is None else t.due_at) - now_utc).total_seconds() / 3600),
            )
            if not r.sla_paused
            else 0,
        }
        for t, r, emp, lt in rows
    ]


@router.get("/approval-history")
def list_approval_history(
    current: Employee = Depends(require_roles(UserRole.MANAGER, UserRole.HR, UserRole.DIRECTOR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    stmt = (
        select(LeaveRequest, Employee, LeaveType)
        .join(Employee, LeaveRequest.employee_id == Employee.id)
        .join(LeaveType, LeaveRequest.leave_type_id == LeaveType.id)
        .where(LeaveRequest.status.in_([LeaveRequestStatus.APPROVED, LeaveRequestStatus.REJECTED]))
        .order_by(LeaveRequest.updated_at.desc())
        .limit(50)
    )
    if not has_any_role(current, UserRole.HR, UserRole.DIRECTOR, UserRole.ADMIN):
        sub_ids = select(Employee.id).where(Employee.manager_id == current.id)
        stmt = stmt.where(LeaveRequest.employee_id.in_(sub_ids))
    rows = db.execute(stmt).all()
    return [
        {
            "id": r.id,
            "request_code": r.request_code,
            "employee_code": e.employee_code,
            "employee_name": e.full_name,
            "leave_type_code": lt.code,
            "leave_type_name": lt.name,
            "start_at": r.start_at,
            "end_at": r.end_at,
            "total_days": str(r.total_days),
            "reason": r.reason,
            "handover_to": r.handover_to,
            "status": r.status.value,
            "requires_two_level": r.requires_two_level,
            "created_at": r.created_at,
        }
        for r, e, lt in rows
    ]


@router.get("/team-calendar")
def team_weekly_calendar(
    start_date: date | None = Query(default=None),
    current: Employee = Depends(require_roles(UserRole.MANAGER, UserRole.HR, UserRole.DIRECTOR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    """Ma trận quân số T2-T6 của nhóm / phòng ban cho tab Lịch nhóm."""
    now_vn = datetime.now(VN_TZ).date()
    base_d = start_date or (now_vn - timedelta(days=now_vn.weekday()))
    days = [base_d + timedelta(days=i) for i in range(5)]

    emp_stmt = (
        select(Employee)
        .where(Employee.status == EmploymentStatus.ACTIVE, Employee.is_system_account.is_(False))
        .order_by(Employee.employee_code)
    )
    if not has_any_role(current, UserRole.HR, UserRole.DIRECTOR, UserRole.ADMIN):
        emp_stmt = emp_stmt.where((Employee.manager_id == current.id) | (Employee.id == current.id))
    emps = db.scalars(emp_stmt.limit(100)).all()
    emp_ids = [e.id for e in emps]
    if not emp_ids:
        return {"days": [d.isoformat() for d in days], "rows": [], "present_counts": []}

    w_start = datetime.combine(days[0], time(0, 0), tzinfo=VN_TZ)
    w_end = datetime.combine(days[-1], time(23, 59, 59), tzinfo=VN_TZ)
    lreqs = db.scalars(
        select(LeaveRequest).where(
            LeaveRequest.employee_id.in_(emp_ids),
            LeaveRequest.status.in_([LeaveRequestStatus.APPROVED, LeaveRequestStatus.PENDING_APPROVAL]),
            LeaveRequest.start_at <= w_end,
            LeaveRequest.end_at >= w_start,
        )
    ).all()

    rows_out = []
    present_counts = [0] * len(days)
    for emp in emps:
        emp_reqs = [lr for lr in lreqs if lr.employee_id == emp.id]
        cells = []
        for idx, d in enumerate(days):
            ds = datetime.combine(d, time(0, 0), tzinfo=VN_TZ)
            de = datetime.combine(d, time(23, 59, 59), tzinfo=VN_TZ)
            cell = "work"
            for lr in emp_reqs:
                ls = (lr.start_at if lr.start_at.tzinfo else lr.start_at.replace(tzinfo=timezone.utc)).astimezone(VN_TZ)
                le = (lr.end_at if lr.end_at.tzinfo else lr.end_at.replace(tzinfo=timezone.utc)).astimezone(VN_TZ)
                if ls <= de and le >= ds:
                    if lr.status == LeaveRequestStatus.APPROVED:
                        cell = "leave"
                        break
                    if cell != "leave":
                        cell = "pending"
            if cell != "leave":
                present_counts[idx] += 1
            cells.append(cell)
        rows_out.append({"employee_id": emp.id, "employee_code": emp.employee_code, "full_name": emp.full_name, "days": cells})

    return {
        "days": [d.isoformat() for d in days],
        "total_members": len(emps),
        "rows": rows_out,
        "present_counts": [f"{c}/{len(emps)}" for c in present_counts],
    }


@router.post("/process-overdue")
def trigger_overdue_reminders(
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    result = leave_service.process_overdue_approval_tasks(db)
    db.commit()
    return result
