import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.attendance import Device, ManualAttendanceLog, RawScanLog, StrangerAlert
from app.models.org import Employee
from app.services.audit_service import write_audit_log
from app.services.onboarding_service import DomainError


def ingest_camera_scan(
    db: Session,
    *,
    device_code: str,
    client_event_id: str,
    device_time: datetime,
    liveness_score: Decimal,
    match_confidence: Decimal,
    employee_id: uuid.UUID | None = None,
    is_live_human: bool = True,
    snapshot_path: str | None = None,
    is_offline_sync: bool = False,
) -> dict:
    """Luồng 2: Nhận diện & chống ảnh giả -> người lạ/nghi giả cách ly; khớp -> gộp trùng & ghi log thô."""
    device = db.scalar(select(Device).where(Device.device_code == device_code, Device.is_active.is_(True)))
    if not device:
        raise DomainError("Thiết bị camera không hợp lệ hoặc đang bị vô hiệu.")

    now = datetime.now(timezone.utc)
    device.last_seen_at = now

    # 1. Không khớp hoặc nghi giả mạo -> cách ly khỏi dữ liệu công, tự xóa sau N ngày
    if not is_live_human or employee_id is None:
        alert = StrangerAlert(
            device_id=device.id,
            captured_at=device_time,
            reason="spoof_suspected" if not is_live_human else "unknown_face",
            snapshot_path=snapshot_path,
            purge_at=now + timedelta(days=settings.stranger_retention_days),
        )
        db.add(alert)
        db.flush()
        return {"accepted": False, "alert_id": alert.id, "reason": alert.reason}

    emp = db.get(Employee, employee_id)
    if not emp:
        raise DomainError("Nhân viên không tồn tại.")

    # 2. Chống trùng khi camera gửi bù offline (idempotency theo device_id + client_event_id)
    vn_tz = ZoneInfo("Asia/Ho_Chi_Minh")

    def _first_scan_of_day(ref_dt: datetime) -> datetime:
        ref_aware = ref_dt if ref_dt.tzinfo else ref_dt.replace(tzinfo=timezone.utc)
        local_dt = ref_aware.astimezone(vn_tz)
        day_start = datetime.combine(local_dt.date(), time.min, tzinfo=vn_tz)
        day_end = datetime.combine(local_dt.date(), time.max, tzinfo=vn_tz)
        earliest = db.scalar(
            select(func.min(RawScanLog.device_time)).where(
                RawScanLog.employee_id == employee_id,
                RawScanLog.is_suppressed_dup.is_(False),
                RawScanLog.device_time >= day_start,
                RawScanLog.device_time <= day_end,
            )
        )
        return earliest or ref_aware

    existing_event = db.scalar(
        select(RawScanLog).where(
            RawScanLog.device_id == device.id,
            RawScanLog.client_event_id == client_event_id,
        )
    )
    if existing_event:
        return {
            "accepted": True,
            "scan_id": existing_event.id,
            "employee_name": emp.full_name,
            "is_suppressed_dup": existing_event.is_suppressed_dup,
            "first_scan_today": _first_scan_of_day(existing_event.device_time),
            "idempotent_replay": True,
        }

    # 3. Gộp lần quét trùng cùng người trong vài phút
    dedup_window_start = device_time - timedelta(minutes=settings.scan_dedup_minutes)
    recent_scan = db.scalar(
        select(RawScanLog)
        .where(
            RawScanLog.employee_id == employee_id,
            RawScanLog.is_suppressed_dup.is_(False),
            RawScanLog.device_time >= dedup_window_start,
            RawScanLog.device_time <= device_time,
        )
        .order_by(RawScanLog.device_time.asc())
    )

    is_dup = recent_scan is not None
    dedup_group_id = recent_scan.dedup_group_id or recent_scan.id if recent_scan else uuid.uuid4()

    scan = RawScanLog(
        device_id=device.id,
        employee_id=employee_id,
        device_time=device_time,
        server_time=now,
        is_offline_sync=is_offline_sync,
        liveness_score=liveness_score,
        match_confidence=match_confidence,
        dedup_group_id=dedup_group_id,
        is_suppressed_dup=is_dup,
        client_event_id=client_event_id,
    )
    db.add(scan)
    db.flush()
    return {
        "accepted": True,
        "scan_id": scan.id,
        "employee_name": emp.full_name,
        "is_suppressed_dup": is_dup,
        "first_scan_today": _first_scan_of_day(device_time),
        "idempotent_replay": False,
    }


def add_manual_attendance_log(
    db: Session,
    *,
    hr_id: uuid.UUID,
    employee_id: uuid.UUID,
    work_date: date,
    shift_id: uuid.UUID,
    punch_type: str,
    adjusted_time: datetime,
    reason: str,
) -> ManualAttendanceLog:
    """HR sửa công tay khi camera lỗi (bắt buộc có lý do & ghi nhật ký kiểm toán)."""
    if not reason.strip():
        raise DomainError("Bắt buộc nhập lý do khi sửa công tay.")

    entry = ManualAttendanceLog(
        employee_id=employee_id,
        work_date=work_date,
        shift_id=shift_id,
        punch_type=punch_type,
        adjusted_time=adjusted_time,
        reason=reason.strip(),
        created_by=hr_id,
    )
    db.add(entry)
    db.flush()
    write_audit_log(
        db,
        actor_id=hr_id,
        actor_type="hr",
        action="manual_attendance_added",
        entity_type="manual_attendance_log",
        entity_id=entry.id,
        after_value={
            "employee_id": str(employee_id),
            "work_date": str(work_date),
            "punch_type": punch_type,
            "adjusted_time": adjusted_time.isoformat(),
        },
        reason=reason.strip(),
    )
    return entry
