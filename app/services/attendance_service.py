import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.enums import EmploymentStatus
from app.models.attendance import Device, ManualAttendanceLog, RawScanLog, StrangerAlert
from app.models.org import Employee
from app.services import policy_service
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
    alert_reason: str | None = None,
    is_offline_sync: bool = False,
) -> dict:
    """Luồng 2: Nhận diện & chống ảnh giả -> người lạ/nghi giả cách ly; khớp -> gộp trùng & ghi log thô."""
    device = db.scalar(select(Device).where(Device.device_code == device_code, Device.is_active.is_(True)))
    if not device:
        raise DomainError("Thiết bị camera không hợp lệ hoặc đang bị vô hiệu.")

    now = datetime.now(timezone.utc)
    prev_last_seen = device.last_seen_at
    device.last_seen_at = now

    # Kiểm tra gian lận giờ đồng hồ Kiosk khi đồng bộ offline (tương lai > 60s hoặc tua lùi > 30 ngày)
    if is_offline_sync and not alert_reason:
        dev_cmp = device_time if device_time.tzinfo else device_time.replace(tzinfo=timezone.utc)
        if dev_cmp > now + timedelta(seconds=60) or dev_cmp < now - timedelta(days=30):
            alert_reason = "suspicious_offline_time"
            employee_id = None

    # 1. Không khớp, nghi giả mạo, trùng sát điểm hoặc nghi sửa giờ offline -> cách ly khỏi dữ liệu công
    retention_days = policy_service.get_int(db, "stranger_retention_days")
    if not is_live_human or employee_id is None:
        alert = StrangerAlert(
            device_id=device.id,
            captured_at=device_time,
            reason=alert_reason or ("spoof_suspected" if not is_live_human else "unknown_face"),
            snapshot_path=snapshot_path,
            purge_at=now + timedelta(days=retention_days),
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

    def _evaluate_punctuality(ref_dt: datetime) -> tuple[str, str]:
        from app.models.shift import Shift

        ref_aware = ref_dt if ref_dt.tzinfo else ref_dt.replace(tzinfo=timezone.utc)
        local_dt = ref_aware.astimezone(vn_tz)
        work_d = local_dt.date()
        day_start = datetime.combine(work_d, time.min, tzinfo=vn_tz)
        day_end = datetime.combine(work_d, time.max, tzinfo=vn_tz)

        scans = db.scalars(
            select(RawScanLog.device_time)
            .where(
                RawScanLog.employee_id == employee_id,
                RawScanLog.is_suppressed_dup.is_(False),
                RawScanLog.device_time >= day_start,
                RawScanLog.device_time <= day_end,
            )
            .order_by(RawScanLog.device_time.asc())
        ).all()
        scan_dts = [
            (s if s.tzinfo else s.replace(tzinfo=timezone.utc)).astimezone(vn_tz)
            for s in scans
        ]
        if not scan_dts:
            scan_dts = [local_dt]

        def _parse_t(val: str, fb: time) -> time:
            try:
                hh, mm = str(val).strip().split(":")[:2]
                return time(int(hh), int(mm))
            except Exception:
                return fb

        def_shift = (
            db.scalar(select(Shift).where(Shift.code == "HC", Shift.is_active.is_(True)))
            or db.scalar(select(Shift).where(Shift.is_active.is_(True), Shift.is_night_shift.is_(False)).order_by(Shift.start_time.asc()))
        )
        s_start = def_shift.start_time if def_shift else _parse_t(policy_service.get_str(db, "default_shift_start"), time(8, 30))
        s_end = def_shift.end_time if def_shift else _parse_t(policy_service.get_str(db, "default_shift_end"), time(17, 30))
        g_late = def_shift.grace_late_minutes if def_shift else policy_service.get_int(db, "default_grace_late_minutes")
        g_early = def_shift.grace_early_minutes if def_shift else policy_service.get_int(db, "default_grace_early_minutes")

        shift_start_dt = datetime.combine(work_d, s_start, tzinfo=vn_tz)
        shift_end_dt = datetime.combine(work_d, s_end, tzinfo=vn_tz)
        first_in = scan_dts[0]
        last_out = scan_dts[-1] if len(scan_dts) >= 2 else None

        is_late = first_in > shift_start_dt + timedelta(minutes=g_late)
        is_early = bool(last_out and last_out < shift_end_dt - timedelta(minutes=g_early))

        if is_late and is_early:
            return "out_of_hours", "Không đúng giờ"
        if is_late:
            return "late", "Đi muộn"
        if is_early:
            return "early", "Về sớm"
        return "on_time", "Đúng giờ"

    existing_event = db.scalar(
        select(RawScanLog).where(
            RawScanLog.device_id == device.id,
            RawScanLog.client_event_id == client_event_id,
        )
    )
    if existing_event:
        p_status, p_label = _evaluate_punctuality(existing_event.device_time)
        return {
            "accepted": True,
            "scan_id": existing_event.id,
            "employee_name": emp.full_name,
            "is_suppressed_dup": existing_event.is_suppressed_dup,
            "first_scan_today": _first_scan_of_day(existing_event.device_time),
            "punctuality_status": p_status,
            "punctuality_label": p_label,
            "idempotent_replay": True,
        }

    # 3. Gộp lần quét trùng cùng người trong vài phút
    dedup_minutes = policy_service.get_int(db, "scan_dedup_minutes")
    dedup_window_start = device_time - timedelta(minutes=dedup_minutes)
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
    p_status, p_label = _evaluate_punctuality(device_time)
    return {
        "accepted": True,
        "scan_id": scan.id,
        "employee_name": emp.full_name,
        "is_suppressed_dup": is_dup,
        "first_scan_today": _first_scan_of_day(device_time),
        "punctuality_status": p_status,
        "punctuality_label": p_label,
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
    """HR sửa công tay khi camera lỗi (chặn tự chấm tay & bắt buộc có lý do & ghi Audit Log)."""
    if hr_id == employee_id:
        raise DomainError("Theo nguyên tắc RBAC, không được tự chấm công tay cho chính mình.")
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


def record_alternative_checkin(
    db: Session,
    *,
    employee_id: uuid.UUID,
    device_code: str = "WEB_PORTAL",
    punch_time: datetime | None = None,
    note: str | None = None,
) -> dict:
    """Điều 14.2 & Điều 4.6: Chấm công thay thế (PIN/nội bộ) khi không dùng sinh trắc học hoặc Kiosk bảo trì."""
    emp = db.get(Employee, employee_id)
    if not emp or emp.status != EmploymentStatus.ACTIVE:
        raise DomainError("Tài khoản nhân viên chưa kích hoạt hoặc đã nghỉ việc.")
    device = db.scalar(select(Device).where(Device.device_code == device_code))
    if not device:
        device = Device(device_code=device_code, name="Cổng nội bộ / PIN thay thế", location="Web Portal", is_active=True)
        db.add(device)
        db.flush()
    now = punch_time or datetime.now(timezone.utc)
    res = ingest_camera_scan(
        db,
        device_code=device.device_code,
        client_event_id=f"alt-{employee_id.hex[:8]}-{uuid.uuid4().hex[:10]}",
        device_time=now,
        liveness_score=Decimal("1.0000"),
        match_confidence=Decimal("1.0000"),
        employee_id=employee_id,
        is_live_human=True,
    )
    write_audit_log(
        db,
        actor_id=employee_id,
        actor_type="employee",
        action="alternative_attendance_checkin",
        entity_type="employee",
        entity_id=employee_id,
        after_value={"attendance_mode": emp.attendance_mode, "device_code": device.device_code, "scan_id": str(res["scan_id"])},
        reason=(note or "").strip() or f"Chấm công phương thức thay thế ({emp.attendance_mode})",
    )
    return res


def resolve_stranger_alert(
    db: Session,
    *,
    alert_id: uuid.UUID,
    hr_id: uuid.UUID,
    action: str,
    employee_id: uuid.UUID | None = None,
    punch_type: str = "check_in",
    note: str | None = None,
) -> dict:
    """
    Hàng chờ bằng chứng (Evidence Queue):
    - action='accept': HR xác nhận ảnh quét lỗi/ngược sáng thuộc về nhân viên -> ghi công tay & đối chiếu lại.
    - action='dismiss': Xác nhận người lạ/giả mạo, đóng cảnh báo.
    """
    from app.models.shift import EmployeeSchedule, Shift
    from app.services import reconciliation_service

    alert = db.get(StrangerAlert, alert_id)
    if not alert:
        raise DomainError("Không tìm thấy cảnh báo bằng chứng.")
    if alert.resolved_status is not None:
        raise DomainError("Cảnh báo này đã được xử lý trước đó.")
    if action not in ("accept", "dismiss"):
        raise DomainError("Hành động phải là 'accept' hoặc 'dismiss'.")

    now = datetime.now(timezone.utc)
    manual_id = None

    if action == "accept":
        if not employee_id:
            raise DomainError("Cần chọn nhân viên khi chấp nhận bằng chứng chấm công.")
        emp = db.get(Employee, employee_id)
        if not emp:
            raise DomainError("Nhân viên được chọn không tồn tại.")

        vn_tz = ZoneInfo("Asia/Ho_Chi_Minh")
        cap = alert.captured_at if alert.captured_at.tzinfo else alert.captured_at.replace(tzinfo=timezone.utc)
        work_date = cap.astimezone(vn_tz).date()

        sched = db.scalar(
            select(EmployeeSchedule).where(
                EmployeeSchedule.employee_id == employee_id,
                EmployeeSchedule.work_date == work_date,
            )
        )
        shift_id = sched.shift_id if (sched and sched.shift_id) else db.scalar(
            select(Shift.id).where(Shift.is_active.is_(True)).order_by(Shift.code)
        )
        if not shift_id:
            raise DomainError("Chưa cấu hình ca làm việc để ghi nhận công.")

        final_reason = (note or "").strip() or f"HR duyệt 1 chạm từ hàng chờ bằng chứng ({alert.reason})"
        entry = add_manual_attendance_log(
            db,
            hr_id=hr_id,
            employee_id=employee_id,
            work_date=work_date,
            shift_id=shift_id,
            punch_type=punch_type,
            adjusted_time=cap,
            reason=final_reason,
        )
        manual_id = entry.id
        reconciliation_service.reconcile_shift(db, employee_id=employee_id, work_date=work_date)
        alert.resolved_status = "accepted"
        alert.resolved_employee_id = employee_id
        alert.resolution_note = final_reason
    else:
        alert.resolved_status = "dismissed"
        alert.resolution_note = (note or "").strip() or "Xác nhận người lạ / nghi giả mạo"

    alert.resolved_by = hr_id
    alert.resolved_at = now
    if alert.snapshot_path:
        from pathlib import Path

        Path(alert.snapshot_path).unlink(missing_ok=True)
        alert.purged_at = now
    db.flush()
    write_audit_log(
        db,
        actor_id=hr_id,
        actor_type="hr",
        action="stranger_alert_resolved",
        entity_type="stranger_alert",
        entity_id=alert.id,
        after_value={
            "resolved_status": alert.resolved_status,
            "employee_id": str(employee_id) if employee_id else None,
            "manual_log_id": str(manual_id) if manual_id else None,
        },
        reason=alert.resolution_note,
    )
    return {
        "alert_id": alert.id,
        "resolved_status": alert.resolved_status,
        "manual_log_id": manual_id,
    }
