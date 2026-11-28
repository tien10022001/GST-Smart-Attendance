import csv
import io
import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.enums import ShiftReconciliationStatus, UserRole
from app.core.security import require_roles
from app.models import AuditLog, Device, Employee, PayrollPeriod, RawScanLog, ShiftReconciliation, StrangerAlert
from app.services import reconciliation_service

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
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN, UserRole.MANAGER)),
    db: Session = Depends(get_db),
):
    rec = reconciliation_service.reconcile_shift(db, employee_id=body.employee_id, work_date=body.work_date)
    db.commit()
    return {"id": rec.id, "status": rec.status.value, "worked_units": str(rec.worked_units)}


@router.post("/periods/{period_id}/lock")
def lock_period(
    period_id: uuid.UUID,
    hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    period = reconciliation_service.lock_payroll_period(db, period_id=period_id, hr_id=hr.id)
    db.commit()
    return {"id": period.id, "status": period.status.value, "locked_at": period.locked_at}


@router.get("/dashboard")
def hr_dashboard(
    work_date: date | None = Query(default=None),
    department_id: uuid.UUID | None = Query(default=None),
    only_anomalies: bool = Query(default=False),
    _staff: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN, UserRole.MANAGER)),
    db: Session = Depends(get_db),
):
    stmt = select(ShiftReconciliation, Employee).join(Employee, ShiftReconciliation.employee_id == Employee.id)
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
        }
        for rec, emp in rows
    ]


@router.get("/reports/period/{period_code}/csv")
def export_period_csv(
    period_code: str,
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    period = db.scalar(select(PayrollPeriod).where(PayrollPeriod.period_code == period_code))
    rows = []
    if period:
        rows = db.execute(
            select(ShiftReconciliation, Employee)
            .join(Employee, ShiftReconciliation.employee_id == Employee.id)
            .where(ShiftReconciliation.payroll_period_id == period.id)
            .order_by(Employee.employee_code, ShiftReconciliation.work_date)
        ).all()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Mã NV", "Họ tên", "Ngày", "Trạng thái", "Công", "Đi muộn (phút)", "Về sớm (phút)"])
    for rec, emp in rows:
        writer.writerow(
            [
                emp.employee_code,
                emp.full_name,
                rec.work_date.isoformat(),
                rec.status.value,
                str(rec.worked_units),
                rec.late_minutes,
                rec.early_leave_minutes,
            ]
        )

    csv_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")
    return StreamingResponse(
        io.BytesIO(csv_bytes),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="bang_cong_{period_code}.csv"'},
    )


@router.get("/audit-logs")
def list_audit_logs(
    limit: int = Query(default=50, le=200),
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    rows = db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)).all()
    return [
        {
            "id": r.id,
            "actor_type": r.actor_type,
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


@router.get("/live-scans")
def list_live_scans(
    limit: int = Query(default=50, le=100),
    _staff: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN, UserRole.MANAGER)),
    db: Session = Depends(get_db),
):
    """Nhật ký chấm công tối giản từ các cổng camera: mỗi nhân viên mỗi ngày chỉ hiện 1 lần đầu."""
    from datetime import timezone
    from zoneinfo import ZoneInfo

    vn_tz = ZoneInfo("Asia/Ho_Chi_Minh")
    rows = db.execute(
        select(RawScanLog, Employee, Device)
        .join(Employee, RawScanLog.employee_id == Employee.id)
        .join(Device, RawScanLog.device_id == Device.id)
        .where(RawScanLog.is_suppressed_dup.is_(False))
        .order_by(RawScanLog.device_time.asc())
    ).all()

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


@router.get("/stranger-alerts")
def list_stranger_alerts(
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    rows = db.scalars(select(StrangerAlert).order_by(StrangerAlert.captured_at.desc()).limit(50)).all()
    return [
        {
            "id": r.id,
            "device_id": r.device_id,
            "captured_at": r.captured_at,
            "reason": r.reason,
            "purge_at": r.purge_at,
        }
        for r in rows
    ]
