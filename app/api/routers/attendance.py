import base64
import uuid
from calendar import monthrange
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.enums import LeaveRequestStatus, ShiftReconciliationStatus, UserRole
from app.core.security import get_current_employee, has_any_role, require_roles
from app.models import (
    Announcement,
    AttendanceExplanation,
    Device,
    Employee,
    HolidayCalendar,
    LeaveRequest,
    OvertimeRequest,
    RawScanLog,
    Shift,
    ShiftReconciliation,
)
from app.services import attendance_service, cv_service, policy_service, reconciliation_service
from app.services.audit_service import write_audit_log
from app.services.onboarding_service import DomainError

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")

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
    employee_code: str | None = None  # Dùng cho xác thực 1:1 khi ambiguous_match (sinh đôi)


class HeartbeatRequest(BaseModel):
    device_code: str


class ManualAttendanceRequest(BaseModel):
    employee_id: uuid.UUID
    work_date: date
    shift_id: uuid.UUID
    punch_type: str
    adjusted_time: datetime
    reason: str


class AlternativeCheckinRequest(BaseModel):
    note: str | None = None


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
                "explanation_text": r.explanation_text,
            }
            for r in recs
        ],
    }


@router.get("/devices")
def list_active_devices(db: Session = Depends(get_db)):
    """Danh sách thiết bị camera cổng đang hoạt động cho Kiosk."""
    now = datetime.now(timezone.utc)
    rows = db.scalars(select(Device).where(Device.is_active.is_(True)).order_by(Device.device_code)).all()
    result = []
    for d in rows:
        seen = d.last_seen_at
        if seen and not seen.tzinfo:
            seen = seen.replace(tzinfo=timezone.utc)
        offline_mins = int((now - seen).total_seconds() // 60) if seen else None
        is_online = seen is not None and offline_mins is not None and offline_mins <= 5
        result.append(
            {
                "id": d.id,
                "device_code": d.device_code,
                "name": d.name,
                "location": d.location,
                "last_seen_at": seen,
                "status": "online" if is_online else "offline",
                "offline_minutes": offline_mins if not is_online else 0,
            }
        )
    return result


@router.post("/devices/{device_id}/sync")
def sync_device_status(
    device_id: uuid.UUID,
    actor: Employee = Depends(require_roles(UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    dev = db.get(Device, device_id)
    if not dev:
        raise DomainError("Không tìm thấy thiết bị Kiosk.")
    dev.last_seen_at = datetime.now(timezone.utc)
    write_audit_log(
        db,
        actor_id=actor.id,
        actor_type=actor.role.value,
        action="kiosk_synced",
        entity_type="device",
        entity_id=dev.id,
        after_value={"device_code": dev.device_code, "status": "online"},
    )
    db.commit()
    return {"id": dev.id, "device_code": dev.device_code, "status": "online", "last_seen_at": dev.last_seen_at}


@router.post("/heartbeat")
def camera_heartbeat(body: HeartbeatRequest, db: Session = Depends(get_db)):
    """Kiosk gửi heartbeat định kỳ để server ghi nhận mốc mất mạng thực tế."""
    dev = db.scalar(select(Device).where(Device.device_code == body.device_code, Device.is_active.is_(True)))
    if not dev:
        return {"ok": False}
    now = datetime.now(timezone.utc)
    dev.last_seen_at = now
    db.commit()
    return {"ok": True, "server_time": now}


@router.post("/camera-frame")
def scan_live_camera_frame(body: LiveCameraFrameRequest, db: Session = Depends(get_db)):
    """CV thật: nhận frame webcam -> liveness check + SFace match DB -> ghi raw_scan_logs / stranger_alerts."""
    img_bytes = _decode_b64(body.image_b64)
    prev_bytes = _decode_b64(body.prev_image_b64) if body.prev_image_b64 else None

    cv_res = cv_service.identify_face_in_db(
        db,
        image_bytes=img_bytes,
        prev_image_bytes=prev_bytes,
        target_employee_code=body.employee_code,
    )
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
        alert_reason="ambiguous_match" if cv_res.get("is_ambiguous") else None,
        is_offline_sync=body.is_offline_sync,
    )
    db.commit()
    return {
        **scan_res,
        "liveness_score": float(cv_res["liveness_score"]),
        "match_confidence": float(cv_res["match_confidence"]),
        "top2_confidence": float(cv_res["top2_confidence"]) if cv_res.get("top2_confidence") is not None else None,
        "score_margin": float(cv_res["score_margin"]) if cv_res.get("score_margin") is not None else None,
        "is_ambiguous": bool(cv_res.get("is_ambiguous")),
        "liveness_gray_zone": bool(cv_res.get("liveness_gray_zone")),
        "processing_ms": cv_res.get("processing_ms"),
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
    hr: Employee = Depends(require_roles(UserRole.HR, UserRole.DIRECTOR)),
    db: Session = Depends(get_db),
):
    target = db.get(Employee, body.employee_id)
    if not target:
        raise DomainError("Không tìm thấy nhân viên.")
    if has_any_role(hr, UserRole.DIRECTOR) and not has_any_role(hr, UserRole.HR):
        if not has_any_role(target, UserRole.HR):
            raise DomainError("Giám đốc chỉ chấm tay bổ sung cho tài khoản HR (cấm chấm hộ nhân viên khác hoặc tự chấm).")
    entry = attendance_service.add_manual_attendance_log(db, hr_id=hr.id, **body.model_dump())
    db.commit()
    return {"id": entry.id, "created_at": entry.created_at}


@router.post("/alternative-checkin")
def alternative_checkin(
    body: AlternativeCheckinRequest,
    current: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    """Điều 14.2: Chấm công qua cổng nội bộ cho nhân viên không dùng khuôn mặt."""
    if current.is_system_account:
        raise DomainError("Tài khoản hệ thống dự phòng không tham gia chấm công.")
    res = attendance_service.record_alternative_checkin(
        db, employee_id=current.id, note=body.note
    )
    db.commit()
    return res


@router.get("/my-calendar")
def my_attendance_calendar(
    year: int | None = Query(default=None),
    month: int | None = Query(default=None, ge=1, le=12),
    current: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    """Lịch công tháng & 5 ngày gần nhất của nhân viên cho Dashboard Cá nhân."""
    now_vn = datetime.now(VN_TZ)
    y = year or now_vn.year
    m = month or now_vn.month
    days_cnt = monthrange(y, m)[1]
    start_d = date(y, m, 1)
    end_d = date(y, m, days_cnt)

    recs = db.scalars(
        select(ShiftReconciliation).where(
            ShiftReconciliation.employee_id == current.id,
            ShiftReconciliation.work_date >= start_d,
            ShiftReconciliation.work_date <= end_d,
        )
    ).all()
    rec_by_day = {r.work_date: r for r in recs}

    holiday_rows = db.scalars(
        select(HolidayCalendar)
        .where(HolidayCalendar.holiday_date >= start_d, HolidayCalendar.holiday_date <= end_d)
        .order_by(HolidayCalendar.holiday_date)
    ).all()
    holiday_map = {h.holiday_date: h for h in holiday_rows}

    upcoming_end = now_vn.date() + timedelta(days=90)
    upcoming_holiday_rows = db.scalars(
        select(HolidayCalendar)
        .where(HolidayCalendar.holiday_date >= now_vn.date(), HolidayCalendar.holiday_date <= upcoming_end)
        .order_by(HolidayCalendar.holiday_date)
        .limit(5)
    ).all()

    ann_stmt = (
        select(Announcement)
        .where(Announcement.event_date.is_not(None), Announcement.event_date >= start_d, Announcement.event_date <= end_d)
        .order_by(Announcement.event_date, Announcement.created_at.desc())
    )
    if not has_any_role(current, UserRole.HR, UserRole.DIRECTOR, UserRole.ADMIN):
        if current.department_id:
            ann_stmt = ann_stmt.where(
                (Announcement.target_department_id.is_(None))
                | (Announcement.target_department_id == current.department_id)
                | (Announcement.created_by_id == current.id)
            )
        else:
            ann_stmt = ann_stmt.where(
                (Announcement.target_department_id.is_(None))
                | (Announcement.created_by_id == current.id)
            )
    month_anns = db.scalars(ann_stmt).all()
    ann_by_day: dict[date, list[Announcement]] = {}
    for a in month_anns:
        if a.event_date:
            ann_by_day.setdefault(a.event_date, []).append(a)

    approved_leaves = db.scalars(
        select(LeaveRequest).where(
            LeaveRequest.employee_id == current.id,
            LeaveRequest.status == LeaveRequestStatus.APPROVED,
            LeaveRequest.start_at <= datetime.combine(end_d, time(23, 59), tzinfo=VN_TZ),
            LeaveRequest.end_at >= datetime.combine(start_d, time(0, 0), tzinfo=VN_TZ),
        )
    ).all()

    def _has_leave_on(d: date) -> bool:
        ds = datetime.combine(d, time(0, 0), tzinfo=VN_TZ)
        de = datetime.combine(d, time(23, 59, 59), tzinfo=VN_TZ)
        for lr in approved_leaves:
            ls = (lr.start_at if lr.start_at.tzinfo else lr.start_at.replace(tzinfo=timezone.utc)).astimezone(VN_TZ)
            le = (lr.end_at if lr.end_at.tzinfo else lr.end_at.replace(tzinfo=timezone.utc)).astimezone(VN_TZ)
            if ls <= de and le >= ds:
                return True
        return False

    is_exempt = bool(current.exempt_attendance or current.is_system_account)
    cells = []
    counts = {"on_time": 0, "late": 0, "leave": 0, "missing": 0, "holiday": 0}
    for day_num in range(1, days_cnt + 1):
        d = date(y, m, day_num)
        rec = rec_by_day.get(d)
        hol = holiday_map.get(d)
        if d == now_vn.date():
            status = "today"
            if hol:
                counts["holiday"] += 1
        elif hol:
            status = "holiday"
            counts["holiday"] += 1
        elif d.weekday() >= 5 or is_exempt:
            status = "leave" if _has_leave_on(d) else "weekend"
        elif rec:
            if rec.status == ShiftReconciliationStatus.SUFFICIENT:
                status = "on_time"
                counts["on_time"] += 1
            elif rec.status in (ShiftReconciliationStatus.LATE_OR_EARLY, ShiftReconciliationStatus.EXCEEDED_LEAVE_WINDOW):
                status = "late"
                counts["late"] += 1
            elif rec.status in (ShiftReconciliationStatus.APPROVED_LEAVE, ShiftReconciliationStatus.BUSINESS_TRIP, ShiftReconciliationStatus.HOLIDAY_OFF):
                status = "leave"
                counts["leave"] += 1
            else:
                status = "missing"
                counts["missing"] += 1
        elif _has_leave_on(d):
            status = "leave"
            counts["leave"] += 1
        elif d < now_vn.date():
            status = "missing"
        else:
            status = "future"
        day_anns = ann_by_day.get(d, [])
        cells.append(
            {
                "day": day_num,
                "date": d.isoformat(),
                "status": status,
                "is_holiday": bool(hol),
                "holiday_name": hol.name if hol else None,
                "holiday_is_paid": hol.is_paid if hol else None,
                "has_announcement": bool(day_anns),
                "announcement_titles": [a.title for a in day_anns],
            }
        )

    recent_recs = db.scalars(
        select(ShiftReconciliation)
        .where(ShiftReconciliation.employee_id == current.id)
        .order_by(ShiftReconciliation.work_date.desc())
        .limit(5)
    ).all()
    missing_alert = (
        None
        if is_exempt
        else next(
            (
                {
                    "work_date": r.work_date.isoformat(),
                    "first_in": r.first_in_time.astimezone(VN_TZ).strftime("%H:%M") if r.first_in_time else None,
                    "status": r.status.value,
                    "explanation_due_at": r.explanation_due_at,
                }
                for r in recent_recs
                if r.status in (ShiftReconciliationStatus.MISSING_PUNCH, ShiftReconciliationStatus.PENDING_EXPLANATION, ShiftReconciliationStatus.UNEXCUSED_ABSENCE)
            ),
            None,
        )
    )
    return {
        "year": y,
        "month": m,
        "first_weekday": start_d.weekday(),  # 0=T2..6=CN
        "exempt_attendance": is_exempt,
        "cells": cells,
        "summary": counts,
        "holidays": [
            {
                "id": str(h.id),
                "date": h.holiday_date.isoformat(),
                "name": h.name,
                "is_paid": h.is_paid,
            }
            for h in holiday_rows
        ],
        "upcoming_holidays": [
            {
                "id": str(h.id),
                "date": h.holiday_date.isoformat(),
                "year": h.holiday_date.year,
                "month": h.holiday_date.month,
                "name": h.name,
                "is_paid": h.is_paid,
            }
            for h in upcoming_holiday_rows
        ],
        "announcements": [
            {
                "id": str(a.id),
                "date": a.event_date.isoformat(),
                "title": a.title,
                "content": a.content,
            }
            for a in month_anns
            if a.event_date
        ],
        "missing_alert": missing_alert,
        "week_log": [
            {
                "work_date": r.work_date.isoformat(),
                "in_time": r.first_in_time.astimezone(VN_TZ).strftime("%H:%M") if r.first_in_time else "—",
                "out_time": r.last_out_time.astimezone(VN_TZ).strftime("%H:%M") if r.last_out_time else ("Thiếu ra" if r.first_in_time else "—"),
                "status": r.status.value,
                "worked_units": str(r.worked_units),
            }
            for r in reversed(recent_recs)
        ],
    }


class ExplainRequest(BaseModel):
    work_date: date
    reason_type: str
    proposed_out_time: str | None = None
    note: str | None = None


class ExplainActRequest(BaseModel):
    approve: bool
    note: str | None = None


@router.post("/explain")
def submit_explanation(
    body: ExplainRequest,
    current: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    exp = AttendanceExplanation(
        employee_id=current.id,
        work_date=body.work_date,
        reason_type=body.reason_type,
        proposed_out_time=body.proposed_out_time,
        note=body.note,
        status="pending",
    )
    db.add(exp)
    rec = db.scalar(
        select(ShiftReconciliation).where(
            ShiftReconciliation.employee_id == current.id,
            ShiftReconciliation.work_date == body.work_date,
        )
    )
    if rec:
        rec.explanation_text = f"Giải trình ({body.reason_type}): {body.note or ''} [Đề xuất ra: {body.proposed_out_time or '---'}]".strip()
    write_audit_log(
        db,
        actor_id=current.id,
        actor_type="employee",
        action="attendance_explanation_submitted",
        entity_type="attendance_explanation",
        entity_id=exp.id,
        after_value={"work_date": body.work_date.isoformat(), "reason_type": body.reason_type},
    )
    db.commit()
    return {"id": exp.id, "status": exp.status, "work_date": exp.work_date}


@router.get("/explanations")
def list_explanations(
    current: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    stmt = select(AttendanceExplanation, Employee).join(Employee, AttendanceExplanation.employee_id == Employee.id)
    if has_any_role(current, UserRole.HR, UserRole.DIRECTOR):
        pass
    elif has_any_role(current, UserRole.MANAGER):
        stmt = stmt.where((Employee.manager_id == current.id) | (AttendanceExplanation.employee_id == current.id))
    else:
        stmt = stmt.where(AttendanceExplanation.employee_id == current.id)
    rows = db.execute(stmt.order_by(AttendanceExplanation.created_at.desc()).limit(50)).all()
    return [
        {
            "id": ex.id,
            "employee_id": ex.employee_id,
            "employee_code": emp.employee_code,
            "employee_name": emp.full_name,
            "work_date": ex.work_date,
            "reason_type": ex.reason_type,
            "proposed_out_time": ex.proposed_out_time,
            "note": ex.note,
            "status": ex.status,
            "created_at": ex.created_at,
        }
        for ex, emp in rows
    ]


@router.post("/explanations/{explanation_id}/act")
def act_explanation(
    explanation_id: uuid.UUID,
    body: ExplainActRequest,
    actor: Employee = Depends(require_roles(UserRole.MANAGER, UserRole.HR, UserRole.DIRECTOR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    exp = db.get(AttendanceExplanation, explanation_id)
    if not exp or exp.status != "pending":
        raise DomainError("Giải trình không tồn tại hoặc đã được xử lý.")
    if exp.employee_id == actor.id:
        raise DomainError("Không thể tự duyệt giải trình của chính mình.")
    exp.status = "approved" if body.approve else "rejected"
    exp.reviewed_by = actor.id
    exp.reviewed_at = datetime.now(timezone.utc)
    if body.approve and exp.proposed_out_time:
        shift = db.scalar(select(Shift).where(Shift.is_active.is_(True)).order_by(Shift.code))
        if shift:
            parts = exp.proposed_out_time.strip().split(":")
            adj_dt = datetime.combine(exp.work_date, time(int(parts[0]), int(parts[1])), tzinfo=VN_TZ)
            attendance_service.add_manual_attendance_log(
                db,
                hr_id=actor.id,
                employee_id=exp.employee_id,
                work_date=exp.work_date,
                shift_id=shift.id,
                punch_type="check_out",
                adjusted_time=adj_dt,
                reason=f"Duyệt giải trình ({exp.reason_type})",
            )
            reconciliation_service.reconcile_shift(db, employee_id=exp.employee_id, work_date=exp.work_date)
    db.commit()
    return {"id": exp.id, "status": exp.status}


class OvertimeCreateRequest(BaseModel):
    work_date: date
    hours: Decimal
    reason: str | None = None
    agreed: bool = True


class OvertimeActRequest(BaseModel):
    approve: bool


def _ot_totals(db: Session, employee_id: uuid.UUID, ref_date: date) -> tuple[Decimal, Decimal]:
    rows = db.scalars(
        select(OvertimeRequest).where(
            OvertimeRequest.employee_id == employee_id,
            OvertimeRequest.status.in_(["pending", "approved"]),
        )
    ).all()
    m_sum = sum((r.hours for r in rows if r.work_date.year == ref_date.year and r.work_date.month == ref_date.month), Decimal("0.00"))
    y_sum = sum((r.hours for r in rows if r.work_date.year == ref_date.year), Decimal("0.00"))
    return m_sum, y_sum


@router.get("/overtime/my")
def my_overtime(current: Employee = Depends(get_current_employee), db: Session = Depends(get_db)):
    now_vn = datetime.now(VN_TZ).date()
    m_sum, y_sum = _ot_totals(db, current.id, now_vn)
    m_limit = policy_service.get_int(db, "ot_monthly_limit_hours")
    y_limit = policy_service.get_int(db, "ot_yearly_limit_hours")
    rows = db.scalars(
        select(OvertimeRequest).where(OvertimeRequest.employee_id == current.id).order_by(OvertimeRequest.work_date.desc()).limit(20)
    ).all()
    return {
        "month_hours": float(m_sum),
        "month_limit": m_limit,
        "year_hours": float(y_sum),
        "year_limit": y_limit,
        "requests": [
            {"id": r.id, "work_date": r.work_date, "hours": float(r.hours), "reason": r.reason, "status": r.status}
            for r in rows
        ],
    }


@router.post("/overtime")
def create_overtime(
    body: OvertimeCreateRequest,
    current: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    if not body.agreed:
        raise DomainError("Nhân viên cần xác nhận đồng ý làm thêm giờ theo BLLĐ.")
    m_limit = Decimal(str(policy_service.get_int(db, "ot_monthly_limit_hours")))
    y_limit = Decimal(str(policy_service.get_int(db, "ot_yearly_limit_hours")))
    m_sum, y_sum = _ot_totals(db, current.id, body.work_date)
    if m_sum + body.hours > m_limit:
        raise DomainError(f"Vượt trần {m_limit} giờ làm thêm/tháng ({m_sum + body.hours}/{m_limit}h).")
    if y_sum + body.hours > y_limit:
        raise DomainError(f"Vượt trần {y_limit} giờ làm thêm/năm ({y_sum + body.hours}/{y_limit}h).")
    ot = OvertimeRequest(
        employee_id=current.id,
        work_date=body.work_date,
        hours=body.hours,
        reason=body.reason,
        agreed=body.agreed,
        status="pending",
    )
    db.add(ot)
    db.flush()
    write_audit_log(
        db,
        actor_id=current.id,
        actor_type="employee",
        action="overtime_requested",
        entity_type="overtime_request",
        entity_id=ot.id,
        after_value={"work_date": body.work_date.isoformat(), "hours": str(body.hours)},
    )
    db.commit()
    return {"id": ot.id, "status": ot.status, "hours": float(ot.hours)}


@router.get("/overtime/pending")
def list_pending_overtime(
    current: Employee = Depends(require_roles(UserRole.MANAGER, UserRole.HR, UserRole.DIRECTOR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    stmt = (
        select(OvertimeRequest, Employee)
        .join(Employee, OvertimeRequest.employee_id == Employee.id)
        .where(OvertimeRequest.status == "pending")
    )
    if not has_any_role(current, UserRole.HR, UserRole.DIRECTOR, UserRole.ADMIN):
        stmt = stmt.where(Employee.manager_id == current.id)
    rows = db.execute(stmt.order_by(OvertimeRequest.created_at.desc())).all()
    return [
        {
            "id": r.id,
            "employee_id": r.employee_id,
            "employee_code": e.employee_code,
            "employee_name": e.full_name,
            "work_date": r.work_date,
            "hours": float(r.hours),
            "reason": r.reason,
            "status": r.status,
        }
        for r, e in rows
    ]


@router.post("/overtime/{ot_id}/act")
def act_overtime(
    ot_id: uuid.UUID,
    body: OvertimeActRequest,
    actor: Employee = Depends(require_roles(UserRole.MANAGER, UserRole.HR, UserRole.DIRECTOR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    ot = db.get(OvertimeRequest, ot_id)
    if not ot or ot.status != "pending":
        raise DomainError("Đề nghị OT không tồn tại hoặc đã xử lý.")
    if ot.employee_id == actor.id:
        raise DomainError("Không thể tự duyệt đề nghị OT của chính mình.")
    ot.status = "approved" if body.approve else "rejected"
    ot.acted_by = actor.id
    ot.acted_at = datetime.now(timezone.utc)
    db.commit()
    return {"id": ot.id, "status": ot.status}
