import base64
import io
import json
import uuid
from datetime import date

import qrcode
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.enums import UserRole, ZaloLinkStatus
from app.core.security import get_current_employee, require_roles
from app.models import BiometricConsent, Employee, FaceVector, LeaveRequest, RawScanLog, ZaloLink
from app.services import cv_service, onboarding_service
from app.services.audit_service import write_audit_log

router = APIRouter()


class ConsentRequest(BaseModel):
    employee_id: uuid.UUID | None = None
    consent_version: str = "v1.0"
    document_hash: str
    ip_address: str | None = None


class FaceVectorRequest(BaseModel):
    employee_id: uuid.UUID | None = None
    vector_b64: str
    model_version: str


class FaceImageRegisterRequest(BaseModel):
    employee_id: uuid.UUID | None = None
    image_b64: str | None = None
    images_b64: list[str] | None = None
    model_version: str = "sface_2021dec"


class ZaloSubmitTokenRequest(BaseModel):
    raw_token: str
    zalo_user_id: str
    zalo_display_name: str | None = None


class ZaloReviewRequest(BaseModel):
    approve: bool
    reason: str | None = None


class ResetIdentityRequest(BaseModel):
    reason: str


class ResignRequest(BaseModel):
    resigned_at: date | None = None
    reason: str | None = None


def _decode_b64_image(data_uri_or_b64: str) -> bytes:
    raw = data_uri_or_b64.split(",", 1)[1] if "," in data_uri_or_b64 else data_uri_or_b64
    return base64.b64decode(raw.encode("utf-8"))


def _resolve_target_self_or_hr(current: Employee, requested_id: uuid.UUID | None) -> uuid.UUID:
    if requested_id is None or requested_id == current.id:
        return current.id
    if current.role not in (UserRole.HR, UserRole.ADMIN):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Bạn chỉ được thao tác cho hồ sơ của chính mình.")
    return requested_id


@router.get("/me/status")
def my_onboarding_status(current: Employee = Depends(get_current_employee), db: Session = Depends(get_db)):
    """Trả trạng thái đăng ký sinh trắc học & liên kết Zalo của chính user đang đăng nhập."""
    has_face = db.scalar(
        select(FaceVector).where(FaceVector.employee_id == current.id, FaceVector.is_active.is_(True))
    ) is not None
    zalo_link = db.scalar(
        select(ZaloLink)
        .where(
            ZaloLink.employee_id == current.id,
            ZaloLink.status.in_([ZaloLinkStatus.ACTIVE, ZaloLinkStatus.PENDING_HR]),
        )
        .order_by(ZaloLink.created_at.desc())
    )
    return {
        "employee_id": current.id,
        "employee_code": current.employee_code,
        "full_name": current.full_name,
        "attendance_mode": current.attendance_mode,
        "has_face_registered": has_face,
        "zalo_status": zalo_link.status.value if zalo_link else "unlinked",
        "zalo_display_name": zalo_link.zalo_display_name if zalo_link else None,
        "zalo_user_id": zalo_link.zalo_user_id if zalo_link else None,
    }


@router.post("/me/unlink-zalo")
def unlink_my_zalo(current: Employee = Depends(get_current_employee), db: Session = Depends(get_db)):
    """Nhân viên tự hủy / xóa liên kết tài khoản Zalo của chính mình."""
    from datetime import datetime, timezone
    from app.services.audit_service import write_audit_log

    links = db.scalars(
        select(ZaloLink).where(
            ZaloLink.employee_id == current.id,
            ZaloLink.status.in_([ZaloLinkStatus.ACTIVE, ZaloLinkStatus.PENDING_HR]),
        )
    ).all()
    if not links:
        return {"unlinked": False, "count": 0}
    now = datetime.now(timezone.utc)
    for lk in links:
        lk.status = ZaloLinkStatus.REVOKED
        lk.revoked_at = now
    write_audit_log(
        db,
        actor_id=current.id,
        actor_type="employee",
        action="zalo_self_unlinked",
        entity_type="zalo_link",
        entity_id=links[0].id,
        reason="Nhân viên tự xóa liên kết Zalo",
    )
    db.commit()
    return {"unlinked": True, "count": len(links)}


@router.post("/consent")
def grant_consent(
    body: ConsentRequest,
    request: Request,
    current: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    target_id = _resolve_target_self_or_hr(current, body.employee_id)
    ip = body.ip_address or (request.client.host if request.client else None)
    consent = onboarding_service.record_biometric_consent(
        db,
        employee_id=target_id,
        consent_version=body.consent_version,
        document_hash=body.document_hash,
        ip_address=ip,
    )
    db.commit()
    return {"id": consent.id, "consented_at": consent.consented_at}


@router.post("/consent/revoke")
def revoke_consent(
    body: ResetIdentityRequest,
    employee_id: uuid.UUID | None = None,
    current: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    """Điều 14.2: Nhân viên rút lại đồng ý sinh trắc học & chuyển chấm công thay thế."""
    target_id = _resolve_target_self_or_hr(current, employee_id)
    res = onboarding_service.revoke_biometric_consent(
        db, employee_id=target_id, actor_id=current.id, reason=body.reason
    )
    db.commit()
    return res


@router.post("/face-vector")
def register_face(
    body: FaceVectorRequest,
    current: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    target_id = _resolve_target_self_or_hr(current, body.employee_id)
    fv = onboarding_service.register_face_vector(
        db,
        employee_id=target_id,
        encrypted_vector=base64.b64decode(body.vector_b64.encode("utf-8")),
        model_version=body.model_version,
    )
    db.commit()
    return {"id": fv.id, "model_version": fv.model_version, "is_active": fv.is_active}


@router.post("/register-face-image")
def register_face_from_image(
    body: FaceImageRegisterRequest,
    current: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    """CV thật: hỗ trợ 1 ảnh hoặc 3 ảnh liên tiếp (Centroid) -> trích vector SFace -> mã hóa Fernet -> lưu DB."""
    target_id = _resolve_target_self_or_hr(current, body.employee_id)
    b64_list = [b for b in (body.images_b64 or []) if b]
    if not b64_list and body.image_b64:
        b64_list = [body.image_b64]
    images_bytes = [_decode_b64_image(b) for b in b64_list]
    _img, face_box, vec = cv_service.extract_centroid_embedding(images_bytes, require_single_face=True)
    encrypted = cv_service.encrypt_vector(vec)
    fv = onboarding_service.register_face_vector(
        db,
        employee_id=target_id,
        encrypted_vector=encrypted,
        model_version=body.model_version,
    )
    db.commit()
    return {
        "id": fv.id,
        "model_version": fv.model_version,
        "face_box": [int(v) for v in face_box[:4]],
        "vector_dim": int(vec.shape[1]),
    }


def _build_zalo_token_response(token: str, expires_at) -> dict:
    command_text = f"LINK {token}"
    qr = qrcode.QRCode(box_size=8, border=2)
    qr.add_data(command_text)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#1e293b", back_color="#ffffff")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    qr_b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
    return {
        "token": token,
        "command": command_text,
        "bot_name": settings.zalo_bot_name,
        "qr_data_uri": f"data:image/png;base64,{qr_b64}",
        "expires_at": expires_at,
    }


@router.post("/zalo-token")
def create_my_zalo_token(current: Employee = Depends(get_current_employee), db: Session = Depends(get_db)):
    token, expires_at = onboarding_service.issue_zalo_link_token(db, employee_id=current.id)
    db.commit()
    return _build_zalo_token_response(token, expires_at)


@router.post("/zalo-token/{employee_id}")
def create_zalo_token_for_emp(
    employee_id: uuid.UUID,
    current: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    target_id = _resolve_target_self_or_hr(current, employee_id)
    token, expires_at = onboarding_service.issue_zalo_link_token(db, employee_id=target_id)
    db.commit()
    return _build_zalo_token_response(token, expires_at)


@router.post("/zalo-link/submit")
def submit_zalo_token(body: ZaloSubmitTokenRequest, db: Session = Depends(get_db)):
    link = onboarding_service.submit_zalo_link_token(db, **body.model_dump())
    db.commit()
    return {"link_id": link.id, "status": link.status.value}


@router.get("/zalo-links/pending")
def list_pending_zalo_links(
    _hr: Employee = Depends(require_roles(UserRole.HR)),
    db: Session = Depends(get_db),
):
    rows = db.execute(
        select(ZaloLink, Employee)
        .join(Employee, ZaloLink.employee_id == Employee.id)
        .where(ZaloLink.status == ZaloLinkStatus.PENDING_HR)
        .order_by(ZaloLink.created_at.desc())
    ).all()
    active_links = {
        zl.employee_id: zl
        for zl in db.scalars(select(ZaloLink).where(ZaloLink.status == ZaloLinkStatus.ACTIVE)).all()
    }
    from app.models.org import ZaloLinkToken

    tokens_by_emp: dict = {}
    for tok in db.scalars(select(ZaloLinkToken).order_by(ZaloLinkToken.created_at.desc())).all():
        tokens_by_emp.setdefault(tok.employee_id, tok)

    return [
        {
            "id": link.id,
            "employee_id": link.employee_id,
            "employee_code": emp.employee_code,
            "employee_name": emp.full_name,
            "zalo_user_id": link.zalo_user_id,
            "zalo_display_name": link.zalo_display_name,
            "is_change_request": link.employee_id in active_links,
            "current_zalo_display_name": (
                active_links[link.employee_id].zalo_display_name if link.employee_id in active_links else None
            ),
            "current_zalo_user_id": (
                active_links[link.employee_id].zalo_user_id if link.employee_id in active_links else None
            ),
            "otp_issued_at": tokens_by_emp[link.employee_id].created_at if link.employee_id in tokens_by_emp else None,
            "created_at": link.created_at,
        }
        for link, emp in rows
    ]


@router.post("/zalo-link/{link_id}/review")
def review_zalo_link(
    link_id: uuid.UUID,
    body: ZaloReviewRequest,
    hr: Employee = Depends(require_roles(UserRole.HR)),
    db: Session = Depends(get_db),
):
    link = onboarding_service.hr_review_zalo_link(
        db, link_id=link_id, hr_id=hr.id, approve=body.approve, reason=body.reason
    )
    db.commit()
    return {"link_id": link.id, "status": link.status.value}


@router.post("/employees/{employee_id}/revoke-zalo")
def hr_revoke_zalo(
    employee_id: uuid.UUID,
    body: ResetIdentityRequest,
    hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    revoked = onboarding_service.hr_revoke_zalo_link(
        db, employee_id=employee_id, hr_id=hr.id, reason=body.reason
    )
    db.commit()
    return {"employee_id": employee_id, "revoked_count": revoked}


@router.post("/employees/{employee_id}/reset-face")
def hr_reset_face(
    employee_id: uuid.UUID,
    body: ResetIdentityRequest,
    hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    deleted = onboarding_service.hr_reset_face_vectors(
        db, employee_id=employee_id, hr_id=hr.id, reason=body.reason
    )
    db.commit()
    return {"employee_id": employee_id, "deleted_face_vectors": deleted}


@router.post("/employees/{employee_id}/resign")
def resign(
    employee_id: uuid.UUID,
    body: ResignRequest,
    hr: Employee = Depends(require_roles(UserRole.HR)),
    db: Session = Depends(get_db),
):
    emp = onboarding_service.resign_employee(
        db, employee_id=employee_id, hr_id=hr.id, resigned_at=body.resigned_at, reason=body.reason
    )
    db.commit()
    return {"employee_id": emp.id, "status": emp.status.value, "resigned_at": emp.resigned_at}


@router.post("/employees/{employee_id}/enable-pin")
def hr_enable_pin_mode(
    employee_id: uuid.UUID,
    hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    """HR cấp quyền chấm công PIN / Cổng nội bộ cho nhân viên."""
    emp = db.get(Employee, employee_id)
    if not emp:
        raise HTTPException(status_code=404, detail="Không tìm thấy nhân viên.")
    emp.attendance_mode = "alternative_pin"
    write_audit_log(
        db,
        actor_id=hr.id,
        actor_type=hr.role.value,
        action="enable_alternative_pin",
        entity_type="employee",
        entity_id=emp.id,
        after_value={"attendance_mode": "alternative_pin"},
    )
    db.commit()
    return {"employee_id": emp.id, "attendance_mode": emp.attendance_mode}


@router.get("/me/export")
def export_my_personal_data(current: Employee = Depends(get_current_employee), db: Session = Depends(get_db)):
    """Điều 14 NĐ13: Tải hồ sơ dữ liệu cá nhân (thông tin, consent, log quét mặt, đơn nghỉ)."""
    consents = db.scalars(select(BiometricConsent).where(BiometricConsent.employee_id == current.id)).all()
    scans = db.scalars(select(RawScanLog).where(RawScanLog.employee_id == current.id).order_by(RawScanLog.device_time.desc()).limit(100)).all()
    leaves = db.scalars(select(LeaveRequest).where(LeaveRequest.employee_id == current.id).order_by(LeaveRequest.created_at.desc()).limit(100)).all()
    payload = {
        "employee": {
            "employee_code": current.employee_code,
            "full_name": current.full_name,
            "role": current.role.value,
            "status": current.status.value,
            "attendance_mode": current.attendance_mode,
            "joined_at": str(current.joined_at),
        },
        "biometric_consents": [
            {
                "consent_version": c.consent_version,
                "consented_at": str(c.consented_at),
                "revoked_at": str(c.revoked_at) if c.revoked_at else None,
            }
            for c in consents
        ],
        "recent_scans": [
            {"device_time": str(s.device_time), "is_offline_sync": s.is_offline_sync}
            for s in scans
        ],
        "leave_requests": [
            {"request_code": lr.request_code, "start_at": str(lr.start_at), "end_at": str(lr.end_at), "total_days": str(lr.total_days), "status": lr.status.value}
            for lr in leaves
        ],
    }
    raw_bytes = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    return StreamingResponse(
        io.BytesIO(raw_bytes),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{current.employee_code}_personal_data.json"'},
    )
