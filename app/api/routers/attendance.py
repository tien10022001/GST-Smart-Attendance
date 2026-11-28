import base64
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.enums import UserRole
from app.core.security import get_current_employee, require_roles
from app.models import Device, Employee, RawScanLog, ShiftReconciliation
from app.services import attendance_service, cv_service

router = APIRouter()


class CameraScanRequest(BaseModel):
    device_code: str
    client_event_id: str
    device_time: datetime
    liveness_score: Decimal
    match_confidence: Decimal
    employee_id: uuid.UUID | None = None
    is_live_human: bool = True
    snapshot_path: str | None = None
    is_offline_sync: bool = False


class LiveCameraFrameRequest(BaseModel):
    device_code: str
    image_b64: str
    prev_image_b64: str | None = None
    client_event_id: str | None = None
    device_time: datetime | None = None
    is_offline_sync: bool = False


class ManualAttendanceRequest(BaseModel):
    employee_id: uuid.UUID
    work_date: date
    shift_id: uuid.UUID
    punch_type: str
    adjusted_time: datetime
    reason: str


def _decode_b64(val: str) -> bytes:
    raw = val.split(",", 1)[1] if "," in val else val
    return base64.b64decode(raw.encode("utf-8"))


@router.get("/my-logs")
def my_attendance_logs(
    current: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    """Lịch sử chấm công tối giản: mỗi ngày chỉ hiển thị 1 dòng (lần chấm đầu trong ngày)."""
    from zoneinfo import ZoneInfo

    vn_tz = ZoneInfo("Asia/Ho_Chi_Minh")
    scans = db.execute(
        select(RawScanLog, Device)
        .join(Device, RawScanLog.device_id == Device.id)
        .where(RawScanLog.employee_id == current.id, RawScanLog.is_suppressed_dup.is_(False))
        .order_by(RawScanLog.device_time.asc())
    ).all()

    daily_map: dict[date, dict] = {}
    for s, d in scans:
        dt = s.device_time if s.device_time.tzinfo else s.device_time.replace(tzinfo=timezone.utc)
        local_dt = dt.astimezone(vn_tz)
        day_key = local_dt.date()
        if day_key not in daily_map:
            daily_map[day_key] = {
                "work_date": day_key,
                "first_scan_time": local_dt,
                "device_code": d.device_code,
                "device_name": d.name,
            }

    daily_logs = sorted(daily_map.values(), key=lambda x: x["work_date"], reverse=True)[:31]
    recs = db.scalars(
        select(ShiftReconciliation)
        .where(ShiftReconciliation.employee_id == current.id)
        .order_by(ShiftReconciliation.work_date.desc())
        .limit(31)
    ).all()
    return {
        "daily_logs": daily_logs,
        "reconciliations": [
            {
                "id": r.id,
                "work_date": r.work_date,
                "status": r.status.value,
                "worked_units": str(r.worked_units),
                "first_in_time": r.first_in_time,
                "last_out_time": r.last_out_time,
                "late_minutes": r.late_minutes,
                "early_leave_minutes": r.early_leave_minutes,
            }
            for r in recs
        ],
    }


@router.get("/devices")
def list_active_devices(db: Session = Depends(get_db)):
    """Danh sách thiết bị camera cổng đang hoạt động cho Kiosk."""
    rows = db.scalars(select(Device).where(Device.is_active.is_(True)).order_by(Device.device_code)).all()
    return [{"id": d.id, "device_code": d.device_code, "name": d.name, "location": d.location} for d in rows]


@router.post("/camera-frame")
def scan_live_camera_frame(body: LiveCameraFrameRequest, db: Session = Depends(get_db)):
    """CV thật: nhận frame webcam -> liveness check + SFace match DB -> ghi raw_scan_logs / stranger_alerts."""
    img_bytes = _decode_b64(body.image_b64)
    prev_bytes = _decode_b64(body.prev_image_b64) if body.prev_image_b64 else None

    cv_res = cv_service.identify_face_in_db(db, image_bytes=img_bytes, prev_image_bytes=prev_bytes)
    scan_res = attendance_service.ingest_camera_scan(
        db,
        device_code=body.device_code,
        client_event_id=body.client_event_id or f"cam-{uuid.uuid4().hex}",
        device_time=body.device_time or datetime.now(timezone.utc),
        liveness_score=cv_res["liveness_score"],
        match_confidence=cv_res["match_confidence"],
        employee_id=cv_res["employee_id"],
        is_live_human=cv_res["is_live_human"],
        snapshot_path=cv_res["snapshot_path"],
        is_offline_sync=body.is_offline_sync,
    )
    db.commit()
    return {
        **scan_res,
        "liveness_score": float(cv_res["liveness_score"]),
        "match_confidence": float(cv_res["match_confidence"]),
        "is_live_human": cv_res["is_live_human"],
        "face_box": cv_res["face_box"],
    }


@router.post("/scan")
def ingest_scan(body: CameraScanRequest, db: Session = Depends(get_db)):
    result = attendance_service.ingest_camera_scan(db, **body.model_dump())
    db.commit()
    return result


@router.post("/manual")
def add_manual(
    body: ManualAttendanceRequest,
    hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    entry = attendance_service.add_manual_attendance_log(db, hr_id=hr.id, **body.model_dump())
    db.commit()
    return {"id": entry.id, "created_at": entry.created_at}
