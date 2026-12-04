import csv
import io
import uuid
from datetime import date
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.enums import EmploymentStatus, ShiftReconciliationStatus, UserRole
from app.core.security import has_any_role, require_roles
from app.models import AuditLog, Device, Employee, PayrollPeriod, PeriodAdjustmentEntry, RawScanLog, ShiftReconciliation, StrangerAlert
from app.services import attendance_service, reconciliation_service
from app.services.onboarding_service import DomainError

router = APIRouter()

ANOMALY_STATUSES = [
    ShiftReconciliationStatus.MISSING_PUNCH,
    ShiftReconciliationStatus.PENDING_EXPLANATION,
    ShiftReconciliationStatus.UNEXCUSED_ABSENCE,
    ShiftReconciliationStatus.LATE_OR_EARLY,
    ShiftReconciliationStatus.EXCEEDED_LEAVE_WINDOW,
    ShiftReconciliationStatus.CONFLICT,
]


class ReconcileRequest(BaseModel):
    employee_id: uuid.UUID
    work_date: date


@router.post("/shift")
def reconcile_one_shift(
    body: ReconcileRequest,
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.DIRECTOR, UserRole.MANAGER)),
    db: Session = Depends(get_db),
):
    rec = reconciliation_service.reconcile_shift(db, employee_id=body.employee_id, work_date=body.work_date)
    db.commit()
    return {"id": rec.id, "status": rec.status.value, "worked_units": str(rec.worked_units)}


class ReconcileDateRequest(BaseModel):
    work_date: date


@router.post("/reconcile-date")
def reconcile_all_active_for_date(
    body: ReconcileDateRequest,
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.DIRECTOR)),
    db: Session = Depends(get_db),
):
    """Đối chiếu hàng loạt toàn bộ nhân viên active cho 1 ngày làm việc."""
    from app.services.audit_service import write_audit_log

    emps = db.scalars(
        select(Employee).where(Employee.status == EmploymentStatus.ACTIVE, Employee.is_system_account.is_(False))
    ).all()
    count = 0
    for e in emps:
        reconciliation_service.reconcile_shift(db, employee_id=e.id, work_date=body.work_date)
        count += 1
    write_audit_log(
        db,
        actor_id=_hr.id,
        actor_type=_hr.role.value,
        action="reconcile_date",
        entity_type="shift_reconciliation",
        entity_id=None,
        after_value={"work_date": body.work_date.isoformat(), "reconciled_count": count},
    )
    db.commit()
    return {"work_date": body.work_date, "reconciled_count": count}


@router.get("/adjustments")
def list_period_adjustments(
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.DIRECTOR)),
    db: Session = Depends(get_db),
):
    """Danh sách bút toán điều chỉnh công sang kỳ sau (khi kỳ nguồn đã khóa)."""
    rows = db.scalars(select(PeriodAdjustmentEntry).order_by(PeriodAdjustmentEntry.created_at.desc()).limit(50)).all()
    periods = {p.id: p.period_code for p in db.scalars(select(PayrollPeriod)).all()}
    emps = {e.id: f"{e.employee_code} — {e.full_name}" for e in db.scalars(select(Employee)).all()}
    return [
        {
            "id": r.id,
            "employee_label": emps.get(r.employee_id, str(r.employee_id)),
            "source_period": periods.get(r.source_period_id),
            "target_period": periods.get(r.target_period_id),
            "delta_work_units": str(r.delta_work_units),
            "reason": r.reason,
            "settlement_required": r.settlement_required,
            "created_at": r.created_at,
        }
        for r in rows
    ]


@router.post("/periods/{period_id}/lock")
def lock_period(
    period_id: uuid.UUID,
    hr: Employee = Depends(require_roles(UserRole.HR, UserRole.DIRECTOR)),
    db: Session = Depends(get_db),
):
    period = reconciliation_service.lock_payroll_period(db, period_id=period_id, hr_id=hr.id)
    db.commit()
    return {"id": period.id, "status": period.status.value, "locked_at": period.locked_at}


def _build_period_summary_data(db: Session, period_code: str) -> dict:
    from collections import defaultdict
    from datetime import timedelta
    from zoneinfo import ZoneInfo
    from app.models import Department, OvertimeRequest

    vn_tz = ZoneInfo("Asia/Ho_Chi_Minh")
    period = db.scalar(select(PayrollPeriod).where(PayrollPeriod.period_code == period_code))
    all_periods = db.scalars(select(PayrollPeriod).order_by(PayrollPeriod.start_date.desc())).all()
    emp_rows = db.scalars(
        select(Employee).where(Employee.is_system_account.is_(False)).order_by(Employee.employee_code)
    ).all()
    emp_by_id = {e.id: e for e in emp_rows}
    all_emps_map = {e.id: e for e in db.scalars(select(Employee)).all()}
    dept_map = {d.id: d.name for d in db.scalars(select(Department)).all()}

    if not period:
        return {
            "period": None,
            "totals": {},
            "employees": [],
            "detail_rows": [],
            "periods_history": [],
            "audit_history": [],
        }

    # Số ngày công chuẩn (T2-T6) trong kỳ
    std_days = 0
    cur_d = period.start_date
    while cur_d <= period.end_date:
        if cur_d.weekday() < 5:
            std_days += 1
        cur_d += timedelta(days=1)

    recs = db.scalars(
        select(ShiftReconciliation)
        .where(
            ShiftReconciliation.work_date >= period.start_date,
            ShiftReconciliation.work_date <= period.end_date,
        )
        .order_by(ShiftReconciliation.work_date.desc())
    ).all()
    recs_by_emp: dict[uuid.UUID, list[ShiftReconciliation]] = defaultdict(list)
    for r in recs:
        recs_by_emp[r.employee_id].append(r)

    ot_rows = db.scalars(
        select(OvertimeRequest).where(
            OvertimeRequest.status == "approved",
            OvertimeRequest.work_date >= period.start_date,
            OvertimeRequest.work_date <= period.end_date,
        )
    ).all()
    ot_by_emp: dict[uuid.UUID, float] = defaultdict(float)
    for o in ot_rows:
        ot_by_emp[o.employee_id] += float(o.hours)

    adj_rows = db.scalars(
        select(PeriodAdjustmentEntry).where(PeriodAdjustmentEntry.target_period_id == period.id)
    ).all()
    adj_by_emp: dict[uuid.UUID, float] = defaultdict(float)
    for a in adj_rows:
        adj_by_emp[a.employee_id] += float(a.delta_work_units)

    def _rec_hours(rec: ShiftReconciliation) -> float:
        if rec.first_in_time and rec.last_out_time and rec.last_out_time > rec.first_in_time:
            hrs = (rec.last_out_time - rec.first_in_time).total_seconds() / 3600.0
            if hrs > 5.0:
                hrs -= 1.0
            return max(0.0, round(hrs, 2))
        return round(float(rec.worked_units or 0) * 8.0, 2)

    summary_emps = []
    tot_payable = 0.0
    tot_hours = 0.0
    tot_ot = 0.0
    tot_late = 0
    tot_absent = 0
    clean_cnt = 0

    for e in emp_rows:
        e_recs = recs_by_emp.get(e.id, [])
        if e.status == EmploymentStatus.RESIGNED and not e_recs:
            continue
        worked_days = 0.0
        paid_leave = 0.0
        holiday_days = 0.0
        absent_days = 0
        late_cnt = 0
        late_mins = 0
        raw_units = 0.0
        hrs = 0.0

        for r in e_recs:
            u = float(r.worked_units or 0)
            raw_units += u
            hrs += _rec_hours(r)
            if r.status in (ShiftReconciliationStatus.SUFFICIENT, ShiftReconciliationStatus.BUSINESS_TRIP):
                worked_days += u
            elif r.status in (ShiftReconciliationStatus.LATE_OR_EARLY, ShiftReconciliationStatus.EXCEEDED_LEAVE_WINDOW):
                worked_days += u
                late_cnt += 1
                late_mins += int(r.late_minutes or 0) + int(r.early_leave_minutes or 0)
            elif r.status == ShiftReconciliationStatus.APPROVED_LEAVE:
                paid_leave += u
            elif r.status == ShiftReconciliationStatus.HOLIDAY_OFF:
                holiday_days += u
            elif r.status in (
                ShiftReconciliationStatus.MISSING_PUNCH,
                ShiftReconciliationStatus.PENDING_EXPLANATION,
                ShiftReconciliationStatus.UNEXCUSED_ABSENCE,
                ShiftReconciliationStatus.CONFLICT,
            ):
                absent_days += 1

        adj_u = round(adj_by_emp.get(e.id, 0.0), 2)
        payable = round(raw_units + adj_u, 2)
        ot_h = round(ot_by_emp.get(e.id, 0.0), 1)
        hrs_r = round(hrs, 1)
        is_clean = absent_days == 0

        tot_payable += payable
        tot_hours += hrs_r
        tot_ot += ot_h
        tot_late += late_cnt
        tot_absent += absent_days
        if is_clean:
            clean_cnt += 1

        summary_emps.append(
            {
                "employee_id": str(e.id),
                "employee_code": e.employee_code,
                "full_name": e.full_name,
                "dept_name": dept_map.get(e.department_id, "—"),
                "role_title": e.role_title or e.role.value.upper(),
                "exempt_attendance": e.exempt_attendance,
                "standard_days": std_days,
                "worked_days": round(worked_days, 2),
                "paid_leave_days": round(paid_leave, 2),
                "holiday_days": round(holiday_days, 2),
                "absent_days": absent_days,
                "adjustment_units": adj_u,
                "payable_units": payable,
                "worked_hours": hrs_r,
                "ot_hours": ot_h,
                "late_count": late_cnt,
                "late_minutes": late_mins,
                "is_clean": is_clean,
            }
        )

    # Lịch sử các kỳ công (tổng hợp nhanh từng kỳ)
    all_recs = db.scalars(select(ShiftReconciliation)).all()
    all_ots = db.scalars(select(OvertimeRequest).where(OvertimeRequest.status == "approved")).all()
    periods_history = []
    for p in all_periods:
        p_recs = [r for r in all_recs if p.start_date <= r.work_date <= p.end_date]
        p_units = round(sum(float(r.worked_units or 0) for r in p_recs), 2)
        p_ot = round(sum(float(o.hours) for o in all_ots if p.start_date <= o.work_date <= p.end_date), 1)
        p_emp_cnt = len({r.employee_id for r in p_recs})
        locker = all_emps_map.get(p.locked_by) if p.locked_by else None
        periods_history.append(
            {
                "id": str(p.id),
                "period_code": p.period_code,
                "start_date": p.start_date.isoformat(),
                "end_date": p.end_date.isoformat(),
                "status": p.status.value,
                "locked_by_name": f"{locker.employee_code} — {locker.full_name}" if locker else None,
                "locked_at": p.locked_at.isoformat() if p.locked_at else None,
                "employee_count": p_emp_cnt,
                "total_units": p_units,
                "total_ot_hours": p_ot,
            }
        )

    # Nhật ký thao tác chốt & đối soát kỳ công
    payroll_actions = {
        "payroll_period_locked",
        "payroll_period_created",
        "period_csv_exported",
        "reconcile_date",
        "manual_attendance_created",
        "period_adjustment_created",
    }
    audit_rows = db.scalars(
        select(AuditLog).where(AuditLog.action.in_(payroll_actions)).order_by(AuditLog.id.desc()).limit(30)
    ).all()
    audit_history = [
        {
            "id": a.id,
            "action": a.action,
            "actor_name": (
                f"{all_emps_map[a.actor_id].employee_code} — {all_emps_map[a.actor_id].full_name}"
                if a.actor_id in all_emps_map
                else a.actor_type.upper()
            ),
            "after_value": a.after_value,
            "reason": a.reason,
            "created_at": a.created_at.isoformat() if a.created_at else None,
        }
        for a in audit_rows
    ]

    detail_rows = [
        {
            "id": str(r.id),
            "employee_code": emp_by_id[r.employee_id].employee_code if r.employee_id in emp_by_id else "—",
            "full_name": emp_by_id[r.employee_id].full_name if r.employee_id in emp_by_id else "—",
            "dept_name": dept_map.get(emp_by_id[r.employee_id].department_id, "—") if r.employee_id in emp_by_id else "—",
            "work_date": r.work_date.isoformat(),
            "first_in": r.first_in_time.astimezone(vn_tz).strftime("%H:%M") if r.first_in_time else "—",
            "last_out": r.last_out_time.astimezone(vn_tz).strftime("%H:%M") if r.last_out_time else "—",
            "status": r.status.value,
            "worked_units": str(r.worked_units),
            "worked_hours": _rec_hours(r),
            "late_minutes": r.late_minutes,
            "early_leave_minutes": r.early_leave_minutes,
            "explanation_text": r.explanation_text or "",
        }
        for r in recs
    ]

    locker_cur = all_emps_map.get(period.locked_by) if period.locked_by else None
    return {
        "period": {
            "id": str(period.id),
            "period_code": period.period_code,
            "start_date": period.start_date.isoformat(),
            "end_date": period.end_date.isoformat(),
            "status": period.status.value,
            "standard_days": std_days,
            "locked_by_name": f"{locker_cur.employee_code} — {locker_cur.full_name}" if locker_cur else None,
            "locked_at": period.locked_at.isoformat() if period.locked_at else None,
        },
        "totals": {
            "total_employees": len(summary_emps),
            "clean_employees": clean_cnt,
            "total_payable_units": round(tot_payable, 2),
            "total_worked_hours": round(tot_hours, 1),
            "total_ot_hours": round(tot_ot, 1),
            "total_late_count": tot_late,
            "total_absent_days": tot_absent,
            "total_adjustments": len(adj_rows),
        },
        "employees": summary_emps,
        "detail_rows": detail_rows,
        "periods_history": periods_history,
        "audit_history": audit_history,
    }


@router.get("/periods/{period_code}/summary")
def get_period_summary(
    period_code: str,
    _staff: Employee = Depends(require_roles(UserRole.HR, UserRole.DIRECTOR, UserRole.MANAGER)),
    db: Session = Depends(get_db),
):
    """Bảng tổng hợp công chốt lương, lịch sử kỳ công và nhật ký đối soát cho công ty."""
    return _build_period_summary_data(db, period_code)


@router.get("/dashboard")
def hr_dashboard(
    work_date: date | None = Query(default=None),
    department_id: uuid.UUID | None = Query(default=None),
    only_anomalies: bool = Query(default=False),
    staff: Employee = Depends(require_roles(UserRole.HR, UserRole.DIRECTOR, UserRole.MANAGER)),
    db: Session = Depends(get_db),
):
    stmt = select(ShiftReconciliation, Employee).join(Employee, ShiftReconciliation.employee_id == Employee.id)
    if not has_any_role(staff, UserRole.HR, UserRole.DIRECTOR):
        stmt = stmt.where((Employee.manager_id == staff.id) | (Employee.id == staff.id))
    if work_date:
        stmt = stmt.where(ShiftReconciliation.work_date == work_date)
    if department_id:
        stmt = stmt.where(Employee.department_id == department_id)
    if only_anomalies:
        stmt = stmt.where(ShiftReconciliation.status.in_(ANOMALY_STATUSES))
    rows = db.execute(stmt.order_by(ShiftReconciliation.work_date.desc())).all()
    return [
        {
            "id": rec.id,
            "employee_code": emp.employee_code,
            "full_name": emp.full_name,
            "work_date": rec.work_date,
            "status": rec.status.value,
            "worked_units": str(rec.worked_units),
            "late_minutes": rec.late_minutes,
            "early_leave_minutes": rec.early_leave_minutes,
            "first_in_time": rec.first_in_time,
            "last_out_time": rec.last_out_time,
            "explanation_text": rec.explanation_text,
        }
        for rec, emp in rows
    ]


@router.get("/reports/period/{period_code}/csv")
def export_period_csv(
    period_code: str,
    mode: str = Query(default="summary", pattern="^(summary|detail)$"),
    actor: Employee = Depends(require_roles(UserRole.HR, UserRole.DIRECTOR)),
    db: Session = Depends(get_db),
):
    from app.services.audit_service import write_audit_log

    data = _build_period_summary_data(db, period_code)
    p_info = data["period"]
    buf = io.StringIO()
    writer = csv.writer(buf)

    if mode == "summary":
        writer.writerow([
            "Mã NV",
            "Họ và tên",
            "Phòng ban",
            "Chức danh",
            "Kỳ công",
            "Trạng thái kỳ",
            "Công chuẩn",
            "Công đi làm",
            "Nghỉ phép hưởng lương",
            "Nghỉ lễ",
            "Thiếu / Vắng",
            "Điều chỉnh",
            "Tổng công tính lương",
            "Tổng giờ làm (h)",
            "Giờ OT duyệt (h)",
            "Số lần muộn",
            "Tổng phút muộn/sớm",
            "Đối soát",
        ])
        st_vi = "Đã khóa sổ" if (p_info and p_info["status"] == "locked") else "Đang mở"
        for row in data["employees"]:
            writer.writerow([
                row["employee_code"],
                row["full_name"],
                row["dept_name"],
                row["role_title"],
                period_code,
                st_vi,
                row["standard_days"],
                row["worked_days"],
                row["paid_leave_days"],
                row["holiday_days"],
                row["absent_days"],
                row["adjustment_units"],
                row["payable_units"],
                row["worked_hours"],
                row["ot_hours"],
                row["late_count"],
                row["late_minutes"],
                "Đạt" if row["is_clean"] else "Cần đối soát",
            ])
        tots = data["totals"]
        if tots:
            writer.writerow([])
            writer.writerow([
                "TỔNG CỘNG",
                f"{tots.get('total_employees', 0)} nhân sự",
                "",
                "",
                period_code,
                st_vi,
                "",
                "",
                "",
                "",
                tots.get("total_absent_days", 0),
                "",
                tots.get("total_payable_units", 0),
                tots.get("total_worked_hours", 0),
                tots.get("total_ot_hours", 0),
                tots.get("total_late_count", 0),
                "",
                f"{tots.get('clean_employees', 0)}/{tots.get('total_employees', 0)} đạt",
            ])
        filename = f"bang_tong_hop_cong_{period_code}.csv"
    else:
        writer.writerow([
            "Mã NV",
            "Họ tên",
            "Phòng ban",
            "Ngày",
            "Giờ vào",
            "Giờ ra",
            "Trạng thái",
            "Công",
            "Giờ làm (h)",
            "Đi muộn (phút)",
            "Về sớm (phút)",
            "Giải thích",
        ])
        for row in data["detail_rows"]:
            writer.writerow([
                row["employee_code"],
                row["full_name"],
                row["dept_name"],
                row["work_date"],
                row["first_in"],
                row["last_out"],
                row["status"],
                row["worked_units"],
                row["worked_hours"],
                row["late_minutes"],
                row["early_leave_minutes"],
                row["explanation_text"],
            ])
        filename = f"bang_cong_chi_tiet_{period_code}.csv"

    write_audit_log(
        db,
        actor_id=actor.id,
        actor_type=actor.role.value,
        action="period_csv_exported",
        entity_type="payroll_period",
        entity_id=uuid.UUID(p_info["id"]) if p_info else None,
        after_value={"period_code": period_code, "mode": mode, "rows": len(data["employees"] if mode == "summary" else data["detail_rows"])},
    )
    db.commit()

    csv_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")
    return StreamingResponse(
        io.BytesIO(csv_bytes),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


SYSTEM_AUDIT_ACTIONS = {
    "employee_role_updated",
    "policy_updated",
    "policy_created",
    "shift_created",
    "holiday_created",
    "approval_chain_created",
    "kiosk_synced",
}


def _scoped_audit_rows(db: Session, actor: Employee, limit: int) -> list[AuditLog]:
    stmt = select(AuditLog).order_by(AuditLog.id.desc())
    if not has_any_role(actor, UserRole.DIRECTOR, UserRole.ADMIN):
        stmt = stmt.where(AuditLog.action.notin_(SYSTEM_AUDIT_ACTIONS))
    return db.scalars(stmt.limit(limit)).all()


@router.get("/audit-logs")
def list_audit_logs(
    limit: int = Query(default=50, le=200),
    actor: Employee = Depends(require_roles(UserRole.HR, UserRole.DIRECTOR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    rows = _scoped_audit_rows(db, actor, limit)
    emp_codes = {e.id: e.employee_code for e in db.scalars(select(Employee)).all()}
    return [
        {
            "id": r.id,
            "actor_type": r.actor_type,
            "actor_code": emp_codes.get(r.actor_id, r.actor_type.upper()),
            "action": r.action,
            "entity_type": r.entity_type,
            "entity_id": r.entity_id,
            "before_value": r.before_value,
            "after_value": r.after_value,
            "reason": r.reason,
            "created_at": r.created_at,
        }
        for r in rows
    ]


@router.get("/audit-logs/csv")
def export_audit_logs_csv(
    actor: Employee = Depends(require_roles(UserRole.HR, UserRole.DIRECTOR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    rows = _scoped_audit_rows(db, actor, 200)
    emp_codes = {e.id: e.employee_code for e in db.scalars(select(Employee)).all()}
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Thời gian", "Tài khoản", "Hành động", "Đối tượng", "Lý do / Chi tiết"])
    for r in rows:
        writer.writerow([
            str(r.created_at),
            emp_codes.get(r.actor_id, r.actor_type.upper()),
            r.action,
            f"{r.entity_type}:{r.entity_id}",
            r.reason or str(r.after_value or ""),
        ])
    return StreamingResponse(
        io.BytesIO(("\ufeff" + buf.getvalue()).encode("utf-8")),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="audit_logs.csv"'},
    )


class BackupModeRequest(BaseModel):
    enabled: bool


@router.post("/backup-mode")
def toggle_backup_mode(
    body: BackupModeRequest,
    actor: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    from app.services import policy_service

    policy_service.set_policy(
        db,
        key="backup_attendance_mode",
        value=body.enabled,
        actor_id=actor.id,
        actor_role=actor.role.value,
        reason="Chuyển đổi chế độ chấm công dự phòng trên Dashboard HR",
    )
    db.commit()
    return {"backup_mode": body.enabled}


@router.get("/hr-summary")
def hr_dashboard_summary(
    period: str = Query(default="day", pattern="^(day|week|month|year)$"),
    ref_date: date | None = Query(default=None),
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.DIRECTOR)),
    db: Session = Depends(get_db),
):
    """KPI tổng hợp realtime & phân tích theo Ngày / Tuần / Tháng / Năm cho Bảng điều khiển Nhân sự."""
    from calendar import monthrange
    from collections import defaultdict
    from datetime import datetime, timedelta, timezone
    from zoneinfo import ZoneInfo
    from app.core.enums import LeaveRequestStatus, ZaloLinkStatus
    from app.models import (
        AttendanceExplanation,
        Department,
        FaceVector,
        LeaveRequest,
        OvertimeRequest,
        ZaloLink,
    )
    from app.services import policy_service

    vn_tz = ZoneInfo("Asia/Ho_Chi_Minh")
    now_utc = datetime.now(timezone.utc)
    today_vn = now_utc.astimezone(vn_tz).date()
    anchor = ref_date or today_vn

    if period == "day":
        start_d = anchor
        end_d = anchor
        period_label = anchor.strftime("%d/%m/%Y")
    elif period == "week":
        start_d = anchor - timedelta(days=anchor.weekday())
        end_d = start_d + timedelta(days=6)
        period_label = f"{start_d.strftime('%d/%m')} – {end_d.strftime('%d/%m/%Y')}"
    elif period == "month":
        start_d = anchor.replace(day=1)
        end_d = anchor.replace(day=monthrange(anchor.year, anchor.month)[1])
        period_label = f"Tháng {anchor.month:02d}/{anchor.year}"
    else:  # year
        start_d = date(anchor.year, 1, 1)
        end_d = date(anchor.year, 12, 31)
        period_label = f"Năm {anchor.year}"

    active_emps = db.scalars(
        select(Employee).where(Employee.status == EmploymentStatus.ACTIVE, Employee.is_system_account.is_(False))
    ).all()
    total_active = len(active_emps)
    emp_by_id = {e.id: e for e in active_emps}
    resigned_count = len(db.scalars(select(Employee.id).where(Employee.status == EmploymentStatus.RESIGNED)).all())
    exempt_count = sum(1 for e in active_emps if e.exempt_attendance)

    active_emp_ids = list(emp_by_id.keys())
    face_emp_ids = (
        set(db.scalars(select(FaceVector.employee_id).where(FaceVector.employee_id.in_(active_emp_ids))).all())
        if active_emp_ids
        else set()
    )
    zalo_emp_ids = (
        set(
            db.scalars(
                select(ZaloLink.employee_id).where(
                    ZaloLink.employee_id.in_(active_emp_ids),
                    ZaloLink.status == ZaloLinkStatus.ACTIVE,
                )
            ).all()
        )
        if active_emp_ids
        else set()
    )

    recs_period = db.scalars(
        select(ShiftReconciliation).where(
            ShiftReconciliation.work_date >= start_d,
            ShiftReconciliation.work_date <= end_d,
        )
    ).all()

    on_time_cnt = sum(1 for r in recs_period if r.status == ShiftReconciliationStatus.SUFFICIENT)
    late_cnt = sum(1 for r in recs_period if r.status in (ShiftReconciliationStatus.LATE_OR_EARLY, ShiftReconciliationStatus.EXCEEDED_LEAVE_WINDOW))
    leave_cnt = sum(
        1
        for r in recs_period
        if r.status in (ShiftReconciliationStatus.APPROVED_LEAVE, ShiftReconciliationStatus.BUSINESS_TRIP, ShiftReconciliationStatus.HOLIDAY_OFF)
    )
    missing_cnt = sum(
        1
        for r in recs_period
        if r.status in (ShiftReconciliationStatus.MISSING_PUNCH, ShiftReconciliationStatus.PENDING_EXPLANATION, ShiftReconciliationStatus.UNEXCUSED_ABSENCE)
    )
    scanned_emp_ids: set[uuid.UUID] = set()
    if period == "day" and not recs_period:
        scans_today = db.scalars(select(RawScanLog).where(RawScanLog.is_suppressed_dup.is_(False))).all()
        scanned_emp_ids = {
            s.employee_id
            for s in scans_today
            if (s.device_time if s.device_time.tzinfo else s.device_time.replace(tzinfo=timezone.utc)).astimezone(vn_tz).date() == anchor
        }
        on_time_cnt = len(scanned_emp_ids)

    total_records = on_time_cnt + late_cnt + leave_cnt + missing_cnt

    # Thống kê theo phòng ban trong kỳ [start_d, end_d]
    depts = db.scalars(select(Department).order_by(Department.code)).all()
    dept_name_map = {d.id: d.name for d in depts}
    recs_by_emp: dict[uuid.UUID, list[ShiftReconciliation]] = defaultdict(list)
    for r in recs_period:
        recs_by_emp[r.employee_id].append(r)

    dept_stats = []
    for d in depts:
        d_emps = [e for e in active_emps if e.department_id == d.id]
        if not d_emps:
            continue
        d_on_time = 0
        d_late = 0
        d_leave = 0
        d_missing = 0
        for e in d_emps:
            e_recs = recs_by_emp.get(e.id, [])
            if e_recs:
                for rec in e_recs:
                    if rec.status == ShiftReconciliationStatus.SUFFICIENT:
                        d_on_time += 1
                    elif rec.status in (ShiftReconciliationStatus.LATE_OR_EARLY, ShiftReconciliationStatus.EXCEEDED_LEAVE_WINDOW):
                        d_late += 1
                    elif rec.status in (ShiftReconciliationStatus.APPROVED_LEAVE, ShiftReconciliationStatus.BUSINESS_TRIP, ShiftReconciliationStatus.HOLIDAY_OFF):
                        d_leave += 1
                    else:
                        d_missing += 1
            elif period == "day" and e.id in scanned_emp_ids:
                d_on_time += 1
        d_total_shifts = d_on_time + d_late + d_leave + d_missing
        denom = len(d_emps) if period == "day" else max(1, d_total_shifts)
        rate = round(((d_on_time + d_late) / max(1, denom)) * 100) if (d_total_shifts > 0 or period == "day") else 0
        dept_stats.append(
            {
                "id": str(d.id),
                "code": d.code,
                "name": d.name,
                "total": len(d_emps),
                "total_shifts": d_total_shifts,
                "present": d_on_time + d_late,
                "on_time": d_on_time,
                "late": d_late,
                "leave": d_leave,
                "missing": d_missing,
                "rate": rate,
            }
        )

    # Biểu đồ xu hướng thích ứng theo kỳ (Ngày -> 7 ngày gần nhất; Tuần -> T2..CN; Tháng -> Tuần 1..5; Năm -> T1..T12)
    trend: list[dict] = []
    if period == "day":
        t_start = anchor - timedelta(days=14)
        t_recs = db.scalars(
            select(ShiftReconciliation).where(
                ShiftReconciliation.work_date >= t_start,
                ShiftReconciliation.work_date <= anchor,
            )
        ).all()
        by_day: dict[date, dict[str, int]] = defaultdict(lambda: {"on_time": 0, "late": 0, "leave": 0, "missing": 0})
        for r in t_recs:
            if r.status == ShiftReconciliationStatus.SUFFICIENT:
                by_day[r.work_date]["on_time"] += 1
            elif r.status in (ShiftReconciliationStatus.LATE_OR_EARLY, ShiftReconciliationStatus.EXCEEDED_LEAVE_WINDOW):
                by_day[r.work_date]["late"] += 1
            elif r.status in (ShiftReconciliationStatus.APPROVED_LEAVE, ShiftReconciliationStatus.BUSINESS_TRIP, ShiftReconciliationStatus.HOLIDAY_OFF):
                by_day[r.work_date]["leave"] += 1
            else:
                by_day[r.work_date]["missing"] += 1
        for d_key in sorted(by_day.keys())[-7:]:
            trend.append({"label": d_key.strftime("%d/%m"), "tooltip": d_key.strftime("%d/%m/%Y"), **by_day[d_key]})
    elif period == "week":
        by_day = defaultdict(lambda: {"on_time": 0, "late": 0, "leave": 0, "missing": 0})
        for r in recs_period:
            if r.status == ShiftReconciliationStatus.SUFFICIENT:
                by_day[r.work_date]["on_time"] += 1
            elif r.status in (ShiftReconciliationStatus.LATE_OR_EARLY, ShiftReconciliationStatus.EXCEEDED_LEAVE_WINDOW):
                by_day[r.work_date]["late"] += 1
            elif r.status in (ShiftReconciliationStatus.APPROVED_LEAVE, ShiftReconciliationStatus.BUSINESS_TRIP, ShiftReconciliationStatus.HOLIDAY_OFF):
                by_day[r.work_date]["leave"] += 1
            else:
                by_day[r.work_date]["missing"] += 1
        day_names = ["T2", "T3", "T4", "T5", "T6", "T7", "CN"]
        for i in range(7):
            d_key = start_d + timedelta(days=i)
            vals = by_day[d_key]
            trend.append({"label": f"{day_names[i]}", "tooltip": f"{day_names[i]} ({d_key.strftime('%d/%m')})", **vals})
    elif period == "month":
        by_week: dict[int, dict[str, int]] = defaultdict(lambda: {"on_time": 0, "late": 0, "leave": 0, "missing": 0})
        for r in recs_period:
            wk = (r.work_date.day - 1) // 7 + 1
            if r.status == ShiftReconciliationStatus.SUFFICIENT:
                by_week[wk]["on_time"] += 1
            elif r.status in (ShiftReconciliationStatus.LATE_OR_EARLY, ShiftReconciliationStatus.EXCEEDED_LEAVE_WINDOW):
                by_week[wk]["late"] += 1
            elif r.status in (ShiftReconciliationStatus.APPROVED_LEAVE, ShiftReconciliationStatus.BUSINESS_TRIP, ShiftReconciliationStatus.HOLIDAY_OFF):
                by_week[wk]["leave"] += 1
            else:
                by_week[wk]["missing"] += 1
        num_weeks = (end_d.day - 1) // 7 + 1
        for wk in range(1, num_weeks + 1):
            trend.append({"label": f"Tuần {wk}", "tooltip": f"Tuần {wk} · Tháng {anchor.month:02d}/{anchor.year}", **by_week[wk]})
    else:  # year
        by_month: dict[int, dict[str, int]] = defaultdict(lambda: {"on_time": 0, "late": 0, "leave": 0, "missing": 0})
        for r in recs_period:
            mo = r.work_date.month
            if r.status == ShiftReconciliationStatus.SUFFICIENT:
                by_month[mo]["on_time"] += 1
            elif r.status in (ShiftReconciliationStatus.LATE_OR_EARLY, ShiftReconciliationStatus.EXCEEDED_LEAVE_WINDOW):
                by_month[mo]["late"] += 1
            elif r.status in (ShiftReconciliationStatus.APPROVED_LEAVE, ShiftReconciliationStatus.BUSINESS_TRIP, ShiftReconciliationStatus.HOLIDAY_OFF):
                by_month[mo]["leave"] += 1
            else:
                by_month[mo]["missing"] += 1
        for mo in range(1, 13):
            trend.append({"label": f"T{mo}", "tooltip": f"Tháng {mo:02d}/{anchor.year}", **by_month[mo]})

    # Top nhân sự cần lưu ý chuyên cần (nếu xem theo ngày thì xét 30 ngày gần nhất; xem tuần/tháng/năm thì xét đúng kỳ đó)
    risk_recs = (
        db.scalars(
            select(ShiftReconciliation).where(
                ShiftReconciliation.work_date >= anchor - timedelta(days=30),
                ShiftReconciliation.work_date <= anchor,
            )
        ).all()
        if period == "day"
        else recs_period
    )
    emp_risk: dict[uuid.UUID, dict[str, int]] = defaultdict(lambda: {"late_days": 0, "missing_days": 0, "late_minutes": 0})
    for r in risk_recs:
        if r.status in (ShiftReconciliationStatus.LATE_OR_EARLY, ShiftReconciliationStatus.EXCEEDED_LEAVE_WINDOW):
            emp_risk[r.employee_id]["late_days"] += 1
            emp_risk[r.employee_id]["late_minutes"] += int(r.late_minutes or 0) + int(r.early_leave_minutes or 0)
        elif r.status in (ShiftReconciliationStatus.MISSING_PUNCH, ShiftReconciliationStatus.PENDING_EXPLANATION, ShiftReconciliationStatus.UNEXCUSED_ABSENCE):
            emp_risk[r.employee_id]["missing_days"] += 1

    risk_list = []
    for eid, st in emp_risk.items():
        emp = emp_by_id.get(eid)
        if not emp or (st["late_days"] == 0 and st["missing_days"] == 0):
            continue
        risk_list.append(
            {
                "employee_id": str(eid),
                "employee_code": emp.employee_code,
                "full_name": emp.full_name,
                "department_name": dept_name_map.get(emp.department_id, "—"),
                "late_days": st["late_days"],
                "missing_days": st["missing_days"],
                "total_late_minutes": st["late_minutes"],
                "score": st["missing_days"] * 3 + st["late_days"],
            }
        )
    risk_list.sort(key=lambda x: (-x["score"], -x["total_late_minutes"]))
    attendance_risk_top = risk_list[:5]

    # Thống kê OT trong kỳ [start_d, end_d]
    ot_start = anchor.replace(day=1) if period == "day" else start_d
    ot_end = anchor.replace(day=monthrange(anchor.year, anchor.month)[1]) if period == "day" else end_d
    ot_rows = db.scalars(
        select(OvertimeRequest).where(OvertimeRequest.work_date >= ot_start, OvertimeRequest.work_date <= ot_end)
    ).all()
    period_ot_hours = round(sum(float(o.hours) for o in ot_rows if o.status == "approved"), 1)
    pending_ot = len(db.scalars(select(OvertimeRequest.id).where(OvertimeRequest.status == "pending")).all())

    devices = db.scalars(select(Device).where(Device.is_active.is_(True))).all()
    online_kiosks = sum(
        1
        for d in devices
        if d.last_seen_at
        and (now_utc - (d.last_seen_at if d.last_seen_at.tzinfo else d.last_seen_at.replace(tzinfo=timezone.utc))).total_seconds() <= 300
    )

    compliance = reconciliation_service.get_compliance_alerts(db, year=anchor.year, month=anchor.month, ref_date=anchor)
    pending_zalo = len(db.scalars(select(ZaloLink).where(ZaloLink.status == ZaloLinkStatus.PENDING_HR)).all())
    pending_leaves = len(db.scalars(select(LeaveRequest).where(LeaveRequest.status == LeaveRequestStatus.PENDING_APPROVAL)).all())
    pending_expl = len(db.scalars(select(AttendanceExplanation).where(AttendanceExplanation.status == "pending")).all())
    pending_new_emps = len(db.scalars(select(Employee).where(Employee.status == EmploymentStatus.PENDING_HR)).all())
    pending_adjustments = len(db.scalars(select(PeriodAdjustmentEntry.id)).all())

    return {
        "period": period,
        "period_label": period_label,
        "start_date": start_d.isoformat(),
        "end_date": end_d.isoformat(),
        "date": anchor.isoformat(),
        "total_active": total_active,
        "total_records": total_records,
        "resigned_count": resigned_count,
        "exempt_count": exempt_count,
        "face_registered_count": len(face_emp_ids),
        "zalo_linked_count": len(zalo_emp_ids),
        "present_count": on_time_cnt + late_cnt,
        "on_time_count": on_time_cnt,
        "late_count": late_cnt,
        "leave_count": leave_cnt,
        "missing_count": missing_cnt,
        "month_ot_hours": period_ot_hours,
        "pending_ot": pending_ot,
        "pending_adjustments": pending_adjustments,
        "online_kiosks": online_kiosks,
        "total_kiosks": len(devices),
        "backup_mode": policy_service.get_bool(db, "backup_attendance_mode"),
        "pending_zalo": pending_zalo,
        "pending_leaves": pending_leaves,
        "pending_explanations": pending_expl,
        "pending_new_employees": pending_new_emps,
        "department_stats": dept_stats,
        "trend": trend,
        "attendance_risk_top": attendance_risk_top,
        "compliance": compliance,
    }


@router.get("/live-scans")
def list_live_scans(
    limit: int = Query(default=50, le=100),
    staff: Employee = Depends(require_roles(UserRole.HR, UserRole.DIRECTOR, UserRole.MANAGER)),
    db: Session = Depends(get_db),
):
    """Nhật ký chấm công tối giản từ các cổng camera: mỗi nhân viên mỗi ngày chỉ hiện 1 lần đầu."""
    from datetime import timezone
    from zoneinfo import ZoneInfo

    vn_tz = ZoneInfo("Asia/Ho_Chi_Minh")
    stmt = (
        select(RawScanLog, Employee, Device)
        .join(Employee, RawScanLog.employee_id == Employee.id)
        .join(Device, RawScanLog.device_id == Device.id)
        .where(RawScanLog.is_suppressed_dup.is_(False))
    )
    if not has_any_role(staff, UserRole.HR, UserRole.DIRECTOR):
        stmt = stmt.where((Employee.manager_id == staff.id) | (Employee.id == staff.id))
    rows = db.execute(stmt.order_by(RawScanLog.device_time.asc())).all()

    seen: dict[tuple, dict] = {}
    for scan, emp, dev in rows:
        dt = scan.device_time if scan.device_time.tzinfo else scan.device_time.replace(tzinfo=timezone.utc)
        local_dt = dt.astimezone(vn_tz)
        key = (emp.id, local_dt.date())
        if key not in seen:
            seen[key] = {
                "id": scan.id,
                "employee_code": emp.employee_code,
                "full_name": emp.full_name,
                "device_code": dev.device_code,
                "device_name": dev.name,
                "device_time": local_dt,
                "match_confidence": float(scan.match_confidence),
                "liveness_score": float(scan.liveness_score),
                "is_suppressed_dup": False,
                "is_offline_sync": scan.is_offline_sync,
            }

    result = sorted(seen.values(), key=lambda x: x["device_time"], reverse=True)
    return result[:limit]


class AlertResolveRequest(BaseModel):
    action: str  # 'accept' | 'dismiss'
    employee_id: uuid.UUID | None = None
    punch_type: str = "check_in"
    note: str | None = None


@router.get("/stranger-alerts")
def list_stranger_alerts(
    only_pending: bool = False,
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.DIRECTOR)),
    db: Session = Depends(get_db),
):
    stmt = select(StrangerAlert).order_by(StrangerAlert.captured_at.desc()).limit(50)
    if only_pending:
        stmt = select(StrangerAlert).where(StrangerAlert.resolved_status.is_(None)).order_by(StrangerAlert.captured_at.desc()).limit(50)
    rows = db.scalars(stmt).all()
    return [
        {
            "id": r.id,
            "device_id": r.device_id,
            "captured_at": r.captured_at,
            "reason": r.reason,
            "has_snapshot": bool(r.snapshot_path and Path(r.snapshot_path).exists()),
            "resolved_status": r.resolved_status,
            "resolved_employee_id": r.resolved_employee_id,
            "resolution_note": r.resolution_note,
            "purge_at": r.purge_at,
        }
        for r in rows
    ]


@router.get("/stranger-alerts/{alert_id}/snapshot")
def get_stranger_alert_snapshot(
    alert_id: uuid.UUID,
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.DIRECTOR)),
    db: Session = Depends(get_db),
):
    alert = db.get(StrangerAlert, alert_id)
    if not alert or not alert.snapshot_path:
        raise HTTPException(status_code=404, detail="Không có ảnh bằng chứng.")
    p = Path(alert.snapshot_path)
    if not p.exists():
        raise HTTPException(status_code=404, detail="Ảnh bằng chứng đã bị xóa hoặc hết hạn.")
    return FileResponse(p, media_type="image/jpeg")


@router.post("/stranger-alerts/{alert_id}/resolve")
def resolve_stranger_alert(
    alert_id: uuid.UUID,
    body: AlertResolveRequest,
    hr: Employee = Depends(require_roles(UserRole.HR, UserRole.DIRECTOR)),
    db: Session = Depends(get_db),
):
    if body.employee_id and body.employee_id == hr.id:
        raise DomainError("Theo nguyên tắc RBAC, không được tự xử lý xác nhận ảnh chấm công cho chính mình.")
    res = attendance_service.resolve_stranger_alert(
        db,
        alert_id=alert_id,
        hr_id=hr.id,
        action=body.action,
        employee_id=body.employee_id,
        punch_type=body.punch_type,
        note=body.note,
    )
    db.commit()
    return res


@router.get("/compliance-alerts")
def list_compliance_alerts(
    year: int | None = Query(default=None),
    month: int | None = Query(default=None, ge=1, le=12),
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.DIRECTOR)),
    db: Session = Depends(get_db),
):
    """Cảnh báo BHXH (14 ngày), Vắng không phép (Điều 36/125 BLLĐ), Thiếu chứng từ & Xóa sinh trắc học 72h."""
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo

    now_vn = datetime.now(timezone.utc).astimezone(ZoneInfo("Asia/Ho_Chi_Minh"))
    return reconciliation_service.get_compliance_alerts(
        db, year=year or now_vn.year, month=month or now_vn.month
    )
