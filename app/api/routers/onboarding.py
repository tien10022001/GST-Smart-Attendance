import base64
import io
import uuid
from datetime import date

import qrcode
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.enums import UserRole, ZaloLinkStatus
from app.core.security import get_current_employee, require_roles
from app.models import Employee, FaceVector, ZaloLink
from app.services import cv_service, onboarding_service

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
    image_b64: str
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
        .where(ZaloLink.employee_id == current.id)
        .order_by(ZaloLink.created_at.desc())
    )
    return {
        "employee_id": current.id,
        "employee_code": current.employee_code,
        "full_name": current.full_name,
        "has_face_registered": has_face,
        "zalo_status": zalo_link.status.value if zalo_link else "unlinked",
        "zalo_display_name": zalo_link.zalo_display_name if zalo_link else None,
    }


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
    """CV thật: nhận ảnh webcam -> YuNet detect + SFace trích vector -> mã hóa Fernet -> lưu DB."""
    target_id = _resolve_target_self_or_hr(current, body.employee_id)
    image_bytes = _decode_b64_image(body.image_b64)
    _img, face_box, vec = cv_service.extract_face_embedding(image_bytes, require_single_face=True)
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
    _hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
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
            "created_at": link.created_at,
        }
        for link, emp in rows
    ]


@router.post("/zalo-link/{link_id}/review")
def review_zalo_link(
    link_id: uuid.UUID,
    body: ZaloReviewRequest,
    hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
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
    hr: Employee = Depends(require_roles(UserRole.HR, UserRole.ADMIN)),
    db: Session = Depends(get_db),
):
    emp = onboarding_service.resign_employee(
        db, employee_id=employee_id, hr_id=hr.id, resigned_at=body.resigned_at, reason=body.reason
    )
    db.commit()
    return {"employee_id": emp.id, "status": emp.status.value, "resigned_at": emp.resigned_at}
