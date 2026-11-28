from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.core.enums import (
    ApprovalTaskStatus,
    DayPart,
    LeaveCategory,
    LeaveRequestStatus,
    RequestSource,
    UserRole,
    ZaloLinkStatus,
)
from app.models import ApprovalTask, Delegation, Department, Employee, LeaveBalance, LeaveType, ZaloLink
from app.services import leave_service, zalo_bot_service
from app.services.onboarding_service import DomainError


def _seed_org_and_leave(db_session):
    dept = Department(code="DEV", name="Dev")
    db_session.add(dept)
    db_session.flush()

    director = Employee(employee_code="DIR01", full_name="Giam Doc", department_id=dept.id, role=UserRole.MANAGER)
    db_session.add(director)
    db_session.flush()

    manager = Employee(
        employee_code="MGR01", full_name="Truong Phong", department_id=dept.id, manager_id=director.id, role=UserRole.MANAGER
    )
    delegatee = Employee(employee_code="MGR02", full_name="Pho Phong", department_id=dept.id, role=UserRole.MANAGER)
    db_session.add_all([manager, delegatee])
    db_session.flush()

    emp = Employee(employee_code="NV01", full_name="Minh Anh", department_id=dept.id, manager_id=manager.id)
    coworker = Employee(employee_code="NV02", full_name="Dong Nghiep", department_id=dept.id, manager_id=manager.id)
    db_session.add_all([emp, coworker])
    db_session.flush()

    db_session.add(ZaloLink(employee_id=emp.id, zalo_user_id="zid_ma", status=ZaloLinkStatus.ACTIVE))

    annual = LeaveType(code="AL", name="Nghỉ phép năm", category=LeaveCategory.ANNUAL_LEAVE, deducts_balance=True, is_paid=True)
    unpaid = LeaveType(code="UL", name="Nghỉ không lương", category=LeaveCategory.UNPAID_LEAVE, deducts_balance=False, is_paid=False)
    sick = LeaveType(code="SL", name="Nghỉ ốm", category=LeaveCategory.SICK_LEAVE, deducts_balance=True, is_paid=True)
    db_session.add_all([annual, unpaid, sick])
    db_session.flush()

    bal = LeaveBalance(employee_id=emp.id, leave_type_id=annual.id, year=2026, month=11, total_days=Decimal("2.00"))
    db_session.add(bal)
    db_session.flush()
    return director, manager, delegatee, emp, coworker, annual, unpaid, bal


def test_flow3_zalo_bot_retry_limit_and_no_reason_leak(db_session):
    _, _, _, emp, _, _, _, _ = _seed_org_and_leave(db_session)

    # Tin không tag bot -> bỏ qua
    res0 = zalo_bot_service.process_zalo_group_message(
        db_session,
        zalo_msg_id="m0",
        zalo_user_id="zid_ma",
        group_id="g1",
        raw_text="nói chuyện phiếm",
        is_bot_tagged=False,
        llm_extractor=lambda t, p: p,
    )
    assert res0["action"] == "ignored"

    # Lần 1: thiếu thông tin -> hỏi lại, ẩn lý do nhạy cảm khi đủ trường
    res1 = zalo_bot_service.process_zalo_group_message(
        db_session,
        zalo_msg_id="m1",
        zalo_user_id="zid_ma",
        group_id="g1",
        raw_text="@bot mai em xin nghỉ, đi khám phụ khoa",
        is_bot_tagged=True,
        llm_extractor=lambda t, p: {"leave_type_code": "AL", "reason": "đi khám phụ khoa"},
    )
    assert res1["action"] == "ask_clarification"
    assert res1["retry_count"] == 1

    # Lần 2: bổ sung đủ -> nhắc xác nhận và KHÔNG lộ lý do nhạy cảm
    res2 = zalo_bot_service.process_zalo_group_message(
        db_session,
        zalo_msg_id="m2",
        zalo_user_id="zid_ma",
        group_id="g1",
        raw_text="@bot sáng mai 25/11",
        is_bot_tagged=True,
        llm_extractor=lambda t, p: {**p, "start_at": "2026-11-25T08:00:00Z", "end_at": "2026-11-25T12:00:00Z", "day_part": "morning"},
    )
    assert res2["action"] == "ask_confirmation"
    assert "khám phụ khoa" not in res2["reply_text"]

    # Lần 3: báo sai -> tính vào retry_count (=2)
    res3 = zalo_bot_service.process_zalo_group_message(
        db_session,
        zalo_msg_id="m3",
        zalo_user_id="zid_ma",
        group_id="g1",
        raw_text="@bot sai rồi",
        is_bot_tagged=True,
        llm_extractor=lambda t, p: {"leave_type_code": "AL"},  # vẫn thiếu
    )
    assert res3["action"] == "fallback_web"


def test_flow4_5_hold_balance_overlap_split_unpaid_and_delegation(db_session):
    director, manager, delegatee, emp, coworker, annual, unpaid, bal = _seed_org_and_leave(db_session)

    # Ủy quyền duyệt từ manager -> delegatee
    now = datetime.now(timezone.utc)
    db_session.add(
        Delegation(
            delegator_id=manager.id,
            delegatee_id=delegatee.id,
            valid_from=now - timedelta(days=1),
            valid_to=now + timedelta(days=5),
            created_by=manager.id,
        )
    )
    db_session.flush()

    start_at = datetime(2026, 11, 30, 8, 0, tzinfo=timezone.utc)
    end_at = datetime(2026, 11, 30, 17, 0, tzinfo=timezone.utc)

    # Xin nghỉ 1 ngày (quỹ 2.0) -> held_days = 1.0, giao cho delegatee
    req1 = leave_service.create_leave_request(
        db_session,
        source=RequestSource.WEB_FORM,
        requester_id=emp.id,
        employee_id=emp.id,
        leave_type_code="AL",
        start_at=start_at,
        end_at=end_at,
        day_part=DayPart.FULL,
        total_days=Decimal("1.00"),
    )
    assert req1.status == LeaveRequestStatus.PENDING_APPROVAL
    assert bal.held_days == Decimal("1.00")

    # Trùng thời gian -> bị chặn
    with pytest.raises(DomainError):
        leave_service.create_leave_request(
            db_session,
            source=RequestSource.ZALO_BOT,
            requester_id=emp.id,
            employee_id=emp.id,
            leave_type_code="AL",
            start_at=start_at,
            end_at=end_at,
            day_part=DayPart.FULL,
            total_days=Decimal("1.00"),
        )

    # Manager gốc không được duyệt vì đã ủy quyền; delegatee duyệt thành công
    with pytest.raises(DomainError):
        leave_service.act_on_leave_request(db_session, request_id=req1.id, actor_id=manager.id, approve=True)
    leave_service.act_on_leave_request(db_session, request_id=req1.id, actor_id=delegatee.id, approve=True)
    assert req1.status == LeaveRequestStatus.APPROVED
    assert bal.held_days == Decimal("0.00")
    assert bal.used_days == Decimal("1.00")

    # Xin tiếp 2 ngày trong cùng tháng 11 khi chỉ còn 1.0 ngày -> đề xuất tách không lương
    req2 = leave_service.create_leave_request(
        db_session,
        source=RequestSource.WEB_FORM,
        requester_id=emp.id,
        employee_id=emp.id,
        leave_type_code="AL",
        start_at=datetime(2026, 11, 28, 8, 0, tzinfo=timezone.utc),
        end_at=datetime(2026, 11, 29, 17, 0, tzinfo=timezone.utc),
        day_part=DayPart.FULL,
        total_days=Decimal("2.00"),
    )
    assert req2.status == LeaveRequestStatus.PENDING_UNPAID_CONFIRM

    split_reqs = leave_service.confirm_unpaid_split(db_session, request_id=req2.id, employee_id=emp.id, accept=True)
    assert len(split_reqs) == 2
    assert bal.held_days == Decimal("1.00")
    assert bal.available_days == Decimal("0.00")

    # Sang tháng mới (12/2026): tự động cấp lại quỹ tháng 3.00 ngày mới (không cộng dồn tháng 11)
    req_dec = leave_service.create_leave_request(
        db_session,
        source=RequestSource.WEB_FORM,
        requester_id=emp.id,
        employee_id=emp.id,
        leave_type_code="AL",
        start_at=datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc),
        end_at=datetime(2026, 12, 2, 17, 0, tzinfo=timezone.utc),
        day_part=DayPart.FULL,
        total_days=Decimal("2.00"),
    )
    assert req_dec.status == LeaveRequestStatus.PENDING_APPROVAL
    assert req_dec.held_balance_year == 2026
    assert req_dec.held_balance_month == 12
    assert req_dec.held_days == Decimal("2.00")
    dec_bal = leave_service._get_balance_row(
        db_session, employee_id=emp.id, leave_type_id=annual.id, year=2026, month=12, lock=False
    )
    assert dec_bal is not None
    assert dec_bal.total_days == Decimal("3.00")
    assert dec_bal.available_days == Decimal("1.00")

    # Nghỉ ốm (SL) trừ chung vào quỹ phép tháng (0.50d -> còn 0.50d)
    req_sick = leave_service.create_leave_request(
        db_session,
        source=RequestSource.ZALO_BOT,
        requester_id=emp.id,
        employee_id=emp.id,
        leave_type_code="SL",
        start_at=datetime(2026, 12, 3, 8, 0, tzinfo=timezone.utc),
        end_at=datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc),
        day_part=DayPart.MORNING,
        total_days=Decimal("0.50"),
    )
    assert req_sick.held_days == Decimal("0.50")
    assert dec_bal.available_days == Decimal("0.50")
    leave_service.act_on_leave_request(db_session, request_id=req_sick.id, actor_id=delegatee.id, approve=True)
    assert dec_bal.used_days == Decimal("0.50")

    # Gửi hộ bởi đồng nghiệp -> chờ người nghỉ xác nhận
    req3 = leave_service.create_leave_request(
        db_session,
        source=RequestSource.ZALO_BOT,
        requester_id=coworker.id,
        employee_id=emp.id,
        leave_type_code="UL",
        start_at=datetime(2026, 12, 5, 8, 0, tzinfo=timezone.utc),
        end_at=datetime(2026, 12, 5, 17, 0, tzinfo=timezone.utc),
        day_part=DayPart.FULL,
        total_days=Decimal("1.00"),
        is_urgent=True,
    )
    assert req3.status == LeaveRequestStatus.PENDING_EMPLOYEE_CONFIRM
    assert req3.requires_verification is True
    leave_service.confirm_on_behalf_request(db_session, request_id=req3.id, employee_id=emp.id, accept=True)
    assert req3.status == LeaveRequestStatus.PENDING_APPROVAL
