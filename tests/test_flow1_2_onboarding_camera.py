from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.enums import EmploymentStatus, UserRole, ZaloLinkStatus
from app.models import Department, Device, Employee, FaceVector, RawScanLog, StrangerAlert, ZaloLink
from app.services import attendance_service, onboarding_service
from app.services.onboarding_service import DomainError


def test_flow1_consent_face_zalo_and_resign(db_session):
    dept = Department(code="ENG", name="Engineering")
    db_session.add(dept)
    db_session.flush()

    hr = Employee(employee_code="HR01", full_name="Tran HR", department_id=dept.id, role=UserRole.HR)
    emp = Employee(employee_code="NV01", full_name="Nguyen Van A", department_id=dept.id, role=UserRole.EMPLOYEE)
    db_session.add_all([hr, emp])
    db_session.flush()

    # Không có consent thì không cho đăng ký khuôn mặt
    with pytest.raises(DomainError):
        onboarding_service.register_face_vector(
            db_session, employee_id=emp.id, encrypted_vector=b"enc_vec", model_version="v1"
        )

    onboarding_service.record_biometric_consent(
        db_session, employee_id=emp.id, consent_version="1.0", document_hash="sha256_abc"
    )
    fv = onboarding_service.register_face_vector(
        db_session, employee_id=emp.id, encrypted_vector=b"enc_vec", model_version="v1"
    )
    assert fv.is_active is True

    # Liên kết Zalo 2 lớp: token 1 lần -> pending_hr -> HR duyệt
    token, _ = onboarding_service.issue_zalo_link_token(db_session, employee_id=emp.id)
    link = onboarding_service.submit_zalo_link_token(db_session, raw_token=token, zalo_user_id="zalo_123")
    assert link.status == ZaloLinkStatus.PENDING_HR

    # Dùng lại token cũ phải lỗi
    with pytest.raises(DomainError):
        onboarding_service.submit_zalo_link_token(db_session, raw_token=token, zalo_user_id="zalo_999")

    link = onboarding_service.hr_review_zalo_link(db_session, link_id=link.id, hr_id=hr.id, approve=True)
    assert link.status == ZaloLinkStatus.ACTIVE

    # Nhân viên xin đổi sang tài khoản Zalo mới -> HR duyệt -> link cũ tự revoked, link mới active
    token2, _ = onboarding_service.issue_zalo_link_token(db_session, employee_id=emp.id)
    link2 = onboarding_service.submit_zalo_link_token(db_session, raw_token=token2, zalo_user_id="zalo_456")
    assert link2.status == ZaloLinkStatus.PENDING_HR
    link2 = onboarding_service.hr_review_zalo_link(
        db_session, link_id=link2.id, hr_id=hr.id, approve=True, reason="Đổi điện thoại"
    )
    assert link2.status == ZaloLinkStatus.ACTIVE
    assert db_session.scalar(select(ZaloLink).where(ZaloLink.id == link.id)).status == ZaloLinkStatus.REVOKED

    # HR đặt lại khuôn mặt để NV quét lại tại Kiosk
    deleted_fv = onboarding_service.hr_reset_face_vectors(
        db_session, employee_id=emp.id, hr_id=hr.id, reason="Đăng ký lại mặt mới"
    )
    assert deleted_fv == 1
    assert db_session.scalar(select(FaceVector).where(FaceVector.employee_id == emp.id)) is None
    onboarding_service.register_face_vector(
        db_session, employee_id=emp.id, encrypted_vector=b"enc_vec_2", model_version="v1"
    )

    # Ghi nhận 1 log chấm công trước khi nghỉ việc
    dev = Device(device_code="CAM01", name="Cổng chính")
    db_session.add(dev)
    db_session.flush()
    attendance_service.ingest_camera_scan(
        db_session,
        device_code="CAM01",
        client_event_id="evt-1",
        device_time=datetime.now(timezone.utc),
        liveness_score=Decimal("0.9900"),
        match_confidence=Decimal("0.9500"),
        employee_id=emp.id,
    )

    # Nghỉ việc: xóa vector, ngắt Zalo, GIỮ lịch sử công
    onboarding_service.resign_employee(db_session, employee_id=emp.id, hr_id=hr.id, reason="Nghỉ việc")
    assert emp.status == EmploymentStatus.RESIGNED
    assert db_session.scalar(select(FaceVector).where(FaceVector.employee_id == emp.id)) is None
    assert db_session.scalar(select(ZaloLink).where(ZaloLink.id == link.id)).status == ZaloLinkStatus.REVOKED
    assert db_session.scalar(select(RawScanLog).where(RawScanLog.employee_id == emp.id)) is not None


def test_flow2_camera_stranger_dedup_and_offline_sync(db_session):
    dept = Department(code="OPS", name="Operations")
    db_session.add(dept)
    db_session.flush()
    emp = Employee(employee_code="NV02", full_name="Le Thi B", department_id=dept.id)
    dev = Device(device_code="CAM02", name="Cổng sau")
    db_session.add_all([emp, dev])
    db_session.flush()

    t0 = datetime(2026, 11, 25, 8, 0, tzinfo=timezone.utc)

    # Nghi giả mạo -> cách ly vào stranger_alerts
    spoof = attendance_service.ingest_camera_scan(
        db_session,
        device_code="CAM02",
        client_event_id="evt-spoof",
        device_time=t0,
        liveness_score=Decimal("0.1200"),
        match_confidence=Decimal("0.9100"),
        employee_id=emp.id,
        is_live_human=False,
        snapshot_path="/tmp/spoof.jpg",
    )
    assert spoof["accepted"] is False
    assert db_session.scalar(select(StrangerAlert)) is not None

    # Quét hợp lệ lần 1
    r1 = attendance_service.ingest_camera_scan(
        db_session,
        device_code="CAM02",
        client_event_id="evt-ok-1",
        device_time=t0,
        liveness_score=Decimal("0.9800"),
        match_confidence=Decimal("0.9400"),
        employee_id=emp.id,
    )
    assert r1["is_suppressed_dup"] is False

    # Quét trùng sau 1 phút -> bị gộp trùng
    r2 = attendance_service.ingest_camera_scan(
        db_session,
        device_code="CAM02",
        client_event_id="evt-ok-2",
        device_time=t0 + timedelta(minutes=1),
        liveness_score=Decimal("0.9800"),
        match_confidence=Decimal("0.9400"),
        employee_id=emp.id,
        is_offline_sync=True,
    )
    assert r2["is_suppressed_dup"] is True
    assert r2["first_scan_today"] == r1["first_scan_today"]

    # Gửi bù lại đúng client_event_id -> idempotent replay
    r2_replay = attendance_service.ingest_camera_scan(
        db_session,
        device_code="CAM02",
        client_event_id="evt-ok-2",
        device_time=t0 + timedelta(minutes=1),
        liveness_score=Decimal("0.9800"),
        match_confidence=Decimal("0.9400"),
        employee_id=emp.id,
        is_offline_sync=True,
    )
    assert r2_replay["idempotent_replay"] is True
