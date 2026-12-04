import hashlib
import secrets
import uuid
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.enums import EmploymentStatus, UserRole, ZaloLinkStatus
from app.models.org import BiometricConsent, Employee, FaceVector, ZaloLink, ZaloLinkToken
from app.services.audit_service import write_audit_log


class DomainError(ValueError):
    """Lỗi nghiệp vụ chuẩn để API map sang HTTP 400/409."""


def record_biometric_consent(
    db: Session,
    *,
    employee_id: uuid.UUID,
    consent_version: str,
    document_hash: str,
    ip_address: str | None = None,
) -> BiometricConsent:
    """Nhân viên đồng ý thu thập dữ liệu khuôn mặt bằng văn bản điện tử."""
    emp = db.get(Employee, employee_id)
    if not emp or emp.status == EmploymentStatus.RESIGNED:
        raise DomainError("Nhân viên không tồn tại hoặc đã nghỉ việc.")

    consent = BiometricConsent(
        employee_id=employee_id,
        consent_version=consent_version,
        document_hash=document_hash,
        ip_address=ip_address,
    )
    db.add(consent)
    db.flush()
    write_audit_log(
        db,
        actor_id=employee_id,
        actor_type="employee",
        action="biometric_consent_granted",
        entity_type="biometric_consent",
        entity_id=consent.id,
        after_value={"version": consent_version, "document_hash": document_hash},
    )
    return consent


def register_face_vector(
    db: Session,
    *,
    employee_id: uuid.UUID,
    encrypted_vector: bytes,
    model_version: str,
) -> FaceVector:
    """Lưu vector khuôn mặt đã mã hóa; yêu cầu phải có văn bản đồng ý trước."""
    has_consent = db.scalar(
        select(BiometricConsent).where(
            BiometricConsent.employee_id == employee_id,
            BiometricConsent.revoked_at.is_(None),
        )
    )
    if not has_consent:
        raise DomainError("Chưa có văn bản đồng ý thu thập sinh trắc học.")

    existing = db.scalar(
        select(FaceVector).where(
            FaceVector.employee_id == employee_id,
            FaceVector.model_version == model_version,
        )
    )
    if existing:
        existing.encrypted_vector = encrypted_vector
        existing.is_active = True
        db.flush()
    else:
        fv = FaceVector(
            employee_id=employee_id,
            encrypted_vector=encrypted_vector,
            model_version=model_version,
            is_active=True,
        )
        db.add(fv)
        db.flush()
        existing = fv
    from app.services.cv_service import invalidate_vector_cache

    invalidate_vector_cache()
    return existing


def issue_zalo_link_token(db: Session, *, employee_id: uuid.UUID) -> tuple[str, datetime]:
    """Tạo mã OTP 6 số dùng 1 lần (hết hạn nhanh) để nhân viên gửi cho Zalo Bot."""
    emp = db.get(Employee, employee_id)
    if not emp or emp.status == EmploymentStatus.RESIGNED:
        raise DomainError("Nhân viên không hợp lệ.")

    while True:
        raw_token = f"{secrets.randbelow(900000) + 100000}"
        token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
        if not db.scalar(select(ZaloLinkToken).where(ZaloLinkToken.token_hash == token_hash)):
            break

    from app.services import policy_service

    ttl_m = policy_service.get_int(db, "zalo_token_ttl_minutes")
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=ttl_m)
    db.add(ZaloLinkToken(employee_id=employee_id, token_hash=token_hash, expires_at=expires_at))
    db.flush()
    return raw_token, expires_at


def revoke_biometric_consent(
    db: Session,
    *,
    employee_id: uuid.UUID,
    actor_id: uuid.UUID,
    reason: str | None = None,
) -> dict:
    """Điều 14.2 & 14.4: Nhân viên rút lại đồng ý sinh trắc học -> xóa ngay vector, chuyển chấm công thay thế."""
    emp = db.get(Employee, employee_id)
    if not emp or emp.status == EmploymentStatus.RESIGNED:
        raise DomainError("Nhân viên không tồn tại hoặc đã nghỉ việc.")

    now = datetime.now(timezone.utc)
    active_consents = db.scalars(
        select(BiometricConsent).where(BiometricConsent.employee_id == employee_id, BiometricConsent.revoked_at.is_(None))
    ).all()
    for c in active_consents:
        c.revoked_at = now

    deleted_vectors = db.execute(delete(FaceVector).where(FaceVector.employee_id == employee_id)).rowcount or 0
    emp.attendance_mode = "alternative_pin"
    db.flush()

    from app.services.cv_service import invalidate_vector_cache

    invalidate_vector_cache()
    write_audit_log(
        db,
        actor_id=actor_id,
        actor_type="hr" if actor_id != employee_id else "employee",
        action="biometric_consent_revoked",
        entity_type="employee",
        entity_id=employee_id,
        after_value={"attendance_mode": "alternative_pin", "deleted_vectors": deleted_vectors},
        reason=reason or "Rút lại đồng ý dữ liệu khuôn mặt, chuyển chấm công thay thế",
    )
    return {"employee_id": employee_id, "attendance_mode": emp.attendance_mode, "deleted_vectors": deleted_vectors}


def submit_zalo_link_token(
    db: Session,
    *,
    raw_token: str,
    zalo_user_id: str,
    zalo_display_name: str | None = None,
) -> ZaloLink:
    """Bot nhận mã từ Zalo, ghi Zalo ID ở trạng thái pending_hr (không lộ mã NV)."""
    now = datetime.now(timezone.utc)
    token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
    token_row = db.scalar(select(ZaloLinkToken).where(ZaloLinkToken.token_hash == token_hash))
    if not token_row or token_row.used_at is not None:
        raise DomainError("Mã liên kết không hợp lệ hoặc đã được sử dụng.")
    expires_at = token_row.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at < now:
        raise DomainError("Mã liên kết đã hết hạn.")

    existing_active_zid = db.scalar(
        select(ZaloLink).where(ZaloLink.zalo_user_id == zalo_user_id, ZaloLink.status == ZaloLinkStatus.ACTIVE)
    )
    if existing_active_zid:
        raise DomainError("Tài khoản Zalo này đã liên kết với một nhân viên khác.")

    token_row.used_at = now
    link = ZaloLink(
        employee_id=token_row.employee_id,
        zalo_user_id=zalo_user_id,
        zalo_display_name=zalo_display_name,
        status=ZaloLinkStatus.PENDING_HR,
    )
    db.add(link)
    db.flush()
    return link


def hr_review_zalo_link(
    db: Session,
    *,
    link_id: uuid.UUID,
    hr_id: uuid.UUID,
    approve: bool,
    reason: str | None = None,
) -> ZaloLink:
    """HR duyệt liên kết mới hoặc duyệt thay đổi Zalo (tự ngắt Zalo cũ nếu có)."""
    link = db.get(ZaloLink, link_id)
    if not link or link.status != ZaloLinkStatus.PENDING_HR:
        raise DomainError("Yêu cầu liên kết không ở trạng thái chờ duyệt.")

    now = datetime.now(timezone.utc)
    before = {"status": link.status.value}
    replaced_zalo_ids: list[str] = []

    if approve:
        # Nếu nhân viên đang đổi sang Zalo mới: thu hồi liên kết active cũ trước (tránh vi phạm unique index)
        old_active_links = db.scalars(
            select(ZaloLink).where(ZaloLink.employee_id == link.employee_id, ZaloLink.status == ZaloLinkStatus.ACTIVE)
        ).all()
        for old in old_active_links:
            old.status = ZaloLinkStatus.REVOKED
            old.revoked_at = now
            replaced_zalo_ids.append(old.zalo_user_id)
        db.flush()

        # Kiểm tra xem zalo_user_id mới có đang gắn active cho nhân viên khác không
        taken_by_other = db.scalar(
            select(ZaloLink).where(
                ZaloLink.zalo_user_id == link.zalo_user_id,
                ZaloLink.status == ZaloLinkStatus.ACTIVE,
                ZaloLink.employee_id != link.employee_id,
            )
        )
        if taken_by_other:
            raise DomainError("Tài khoản Zalo này đang liên kết với một nhân viên khác.")

        link.status = ZaloLinkStatus.ACTIVE
        link.approved_by = hr_id
        link.approved_at = now

        # Nếu là nhân viên mới đang pending_hr -> kích hoạt luôn active để dùng Face & chấm công ngay
        emp = db.get(Employee, link.employee_id)
        if emp and emp.status == EmploymentStatus.PENDING_HR:
            from app.models.shift import LeaveType
            from app.services.leave_service import ensure_monthly_balance, get_balance_period

            emp.status = EmploymentStatus.ACTIVE
            if emp.attendance_mode != "alternative_pin":
                emp.attendance_mode = "face"
            if not emp.manager_id:
                mgr = db.scalar(
                    select(Employee).where(Employee.role == UserRole.MANAGER, Employee.status == EmploymentStatus.ACTIVE)
                )
                if mgr:
                    emp.manager_id = mgr.id
            al = db.scalar(select(LeaveType).where(LeaveType.code == "AL"))
            if al:
                yr, mo = get_balance_period(now)
                ensure_monthly_balance(db, employee_id=emp.id, leave_type=al, year=yr, month=mo)
    else:
        link.status = ZaloLinkStatus.REJECTED
        link.approved_by = hr_id
        link.approved_at = now

    db.flush()
    write_audit_log(
        db,
        actor_id=hr_id,
        actor_type="hr",
        action="zalo_link_reviewed",
        entity_type="zalo_link",
        entity_id=link.id,
        before_value={**before, "replaced_zalo_ids": replaced_zalo_ids},
        after_value={"status": link.status.value, "employee_id": str(link.employee_id), "zalo_user_id": link.zalo_user_id},
        reason=reason,
    )
    return link


def hr_revoke_zalo_link(
    db: Session,
    *,
    employee_id: uuid.UUID,
    hr_id: uuid.UUID,
    reason: str,
) -> int:
    """HR chủ động ngắt/thu hồi liên kết Zalo của nhân viên để đổi tài khoản khác."""
    if not reason.strip():
        raise DomainError("Cần nhập lý do khi ngắt liên kết Zalo.")
    now = datetime.now(timezone.utc)
    active_links = db.scalars(
        select(ZaloLink).where(ZaloLink.employee_id == employee_id, ZaloLink.status == ZaloLinkStatus.ACTIVE)
    ).all()
    for link in active_links:
        link.status = ZaloLinkStatus.REVOKED
        link.revoked_at = now
    db.flush()
    write_audit_log(
        db,
        actor_id=hr_id,
        actor_type="hr",
        action="hr_revoked_zalo_link",
        entity_type="employee",
        entity_id=employee_id,
        after_value={"revoked_count": len(active_links)},
        reason=reason.strip(),
    )
    return len(active_links)


def hr_reset_face_vectors(
    db: Session,
    *,
    employee_id: uuid.UUID,
    hr_id: uuid.UUID,
    reason: str,
) -> int:
    """HR xóa vector khuôn mặt cũ của nhân viên để nhân viên đăng ký lại mặt mới tại Kiosk."""
    if not reason.strip():
        raise DomainError("Cần nhập lý do khi đặt lại khuôn mặt.")
    deleted = db.execute(delete(FaceVector).where(FaceVector.employee_id == employee_id)).rowcount or 0
    db.flush()
    from app.services.cv_service import invalidate_vector_cache

    invalidate_vector_cache()
    write_audit_log(
        db,
        actor_id=hr_id,
        actor_type="hr",
        action="hr_reset_face_vectors",
        entity_type="employee",
        entity_id=employee_id,
        after_value={"deleted_face_vectors": deleted},
        reason=reason.strip(),
    )
    return deleted


def resign_employee(
    db: Session,
    *,
    employee_id: uuid.UUID,
    hr_id: uuid.UUID,
    resigned_at: date | None = None,
    reason: str | None = None,
) -> Employee:
    """Nhân viên nghỉ việc: xóa vector khuôn mặt, ngắt Zalo, GIỮ NGUYÊN lịch sử công."""
    emp = db.get(Employee, employee_id)
    if not emp:
        raise DomainError("Không tìm thấy nhân viên.")

    now = datetime.now(timezone.utc)
    before = {"status": emp.status.value, "resigned_at": str(emp.resigned_at)}

    emp.status = EmploymentStatus.RESIGNED
    emp.resigned_at = resigned_at or date.today()

    deleted_vectors = db.execute(delete(FaceVector).where(FaceVector.employee_id == employee_id)).rowcount or 0
    from app.services.cv_service import invalidate_vector_cache

    invalidate_vector_cache()

    active_links = db.scalars(
        select(ZaloLink).where(ZaloLink.employee_id == employee_id, ZaloLink.status == ZaloLinkStatus.ACTIVE)
    ).all()
    for link in active_links:
        link.status = ZaloLinkStatus.REVOKED
        link.revoked_at = now

    db.flush()
    write_audit_log(
        db,
        actor_id=hr_id,
        actor_type="hr",
        action="employee_resigned_data_revoked",
        entity_type="employee",
        entity_id=emp.id,
        before_value=before,
        after_value={
            "status": emp.status.value,
            "deleted_face_vectors": deleted_vectors,
            "revoked_zalo_links": len(active_links),
        },
        reason=reason,
    )
    return emp
