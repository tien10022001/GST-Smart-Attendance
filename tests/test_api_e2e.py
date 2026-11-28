import secrets
from decimal import Decimal

from app.core.config import settings
from app.core.enums import LeaveCategory, UserRole, ZaloLinkStatus
from app.core.security import hash_password
from app.models import Department, Employee, LeaveBalance, LeaveType, ZaloLink


def test_e2e_auth_rbac_zalo_webhook_to_leave_and_reports(client, db_session, monkeypatch):
    from app.api.routers import zalo_bot as zalo_router

    def _fake_gemini(raw_text: str, current_payload: dict) -> dict:
        if "nghỉ" in raw_text.lower():
            return {
                "leave_type_code": "AL",
                "start_at": "2026-11-28T08:00:00+07:00",
                "end_at": "2026-11-28T12:00:00+07:00",
                "day_part": "morning",
                "total_days": 0.5,
                "reason": "đi khám bệnh",
            }
        return current_payload

    monkeypatch.setattr(zalo_router, "extract_leave_intent_with_gemini", _fake_gemini)

    # Bootstrap tài khoản HR đầu tiên
    pw = secrets.token_urlsafe(8)
    hr_seed = Employee(
        employee_code="HR_BOOT",
        full_name="HR Admin",
        role=UserRole.HR,
        password_hash=hash_password(pw),
    )
    db_session.add(hr_seed)
    db_session.commit()

    hr_login = client.post("/api/v1/auth/login", json={"employee_code": "HR_BOOT", "password": pw})
    assert hr_login.status_code == 200
    hr_headers = {"Authorization": f"Bearer {hr_login.json()['access_token']}"}

    # 1. HR tạo phòng ban & nhân sự qua HR Setup API
    r_dept = client.post("/api/v1/hr-setup/departments", headers=hr_headers, json={"code": "TECH", "name": "Tech"})
    assert r_dept.status_code == 200
    dept_id = r_dept.json()["id"]

    r_mgr = client.post(
        "/api/v1/hr-setup/employees",
        headers=hr_headers,
        json={
            "employee_code": "MGR1",
            "full_name": "Sếp A",
            "department_id": dept_id,
            "role": UserRole.MANAGER.value,
            "password": pw,
        },
    )
    mgr_id = r_mgr.json()["id"]

    r_emp = client.post(
        "/api/v1/hr-setup/employees",
        headers=hr_headers,
        json={
            "employee_code": "NV1",
            "full_name": "Nhân viên B",
            "department_id": dept_id,
            "manager_id": mgr_id,
            "role": UserRole.EMPLOYEE.value,
            "password": pw,
        },
    )
    emp_id = r_emp.json()["id"]

    # 2. Đăng nhập NV1 & Manager1; kiểm tra RBAC chặn NV1 vào API của HR
    emp_login = client.post("/api/v1/auth/login", json={"employee_code": "NV1", "password": pw})
    emp_headers = {"Authorization": f"Bearer {emp_login.json()['access_token']}"}
    mgr_login = client.post("/api/v1/auth/login", json={"employee_code": "MGR1", "password": pw})
    mgr_headers = {"Authorization": f"Bearer {mgr_login.json()['access_token']}"}

    assert client.get("/api/v1/onboarding/zalo-links/pending", headers=emp_headers).status_code == 403
    assert client.get("/api/v1/reconciliation/audit-logs", headers=emp_headers).status_code == 403
    assert client.get("/api/v1/auth/me", headers=emp_headers).json()["employee_code"] == "NV1"
    assert client.get("/api/v1/attendance/my-logs", headers=emp_headers).status_code == 200

    # Seed loại nghỉ, quỹ phép & liên kết Zalo active
    al = LeaveType(code="AL", name="Phép năm", category=LeaveCategory.ANNUAL_LEAVE, deducts_balance=True, is_paid=True)
    db_session.add(al)
    db_session.flush()
    import uuid

    emp_uuid = uuid.UUID(emp_id)
    db_session.add(
        LeaveBalance(employee_id=emp_uuid, leave_type_id=al.id, year=2026, month=11, total_days=Decimal("3.00"))
    )
    db_session.add(ZaloLink(employee_id=emp_uuid, zalo_user_id="zid_nv1", status=ZaloLinkStatus.ACTIVE))
    db_session.commit()

    # 3. Zalo Webhook tiếng Việt -> xác nhận -> tự tạo đơn
    zalo_headers = {"X-Bot-Api-Secret-Token": settings.zalo_bot_secret_token} if settings.zalo_bot_secret_token else {}
    w1 = client.post(
        "/api/v1/zalo/webhook",
        headers=zalo_headers,
        json={
            "zalo_msg_id": "msg_vn_1",
            "zalo_user_id": "zid_nv1",
            "group_id": "grp_tech",
            "raw_text": "@bot xin nghỉ phép buổi sáng 28/11/2026 đi khám bệnh",
            "is_bot_tagged": True,
        },
    )
    assert w1.status_code == 200
    assert w1.json()["action"] == "ask_confirmation"
    assert "khám bệnh" not in w1.json()["reply_text"]

    w2 = client.post(
        "/api/v1/zalo/webhook",
        headers=zalo_headers,
        json={
            "zalo_msg_id": "msg_vn_2",
            "zalo_user_id": "zid_nv1",
            "group_id": "grp_tech",
            "raw_text": "@bot OK đúng rồi",
            "is_bot_tagged": True,
        },
    )
    assert w2.status_code == 200
    assert w2.json()["action"] == "ready_for_leave_creation"
    assert w2.json()["leave_request"]["status"] == "pending_approval"

    # 4. Kiểm tra hàng chờ duyệt của Manager & HR (HR thấy mọi đơn đang chờ duyệt)
    tasks = client.get("/api/v1/leaves/pending-tasks", headers=mgr_headers)
    assert tasks.status_code == 200
    assert len(tasks.json()) == 1
    hr_tasks = client.get("/api/v1/leaves/pending-tasks", headers=hr_headers)
    assert hr_tasks.status_code == 200
    assert len(hr_tasks.json()) == 1

    hr_leaves = client.get("/api/v1/leaves/all", headers=hr_headers)
    assert hr_leaves.status_code == 200
    assert len(hr_leaves.json()) == 1
    assert hr_leaves.json()[0]["source"] == "zalo_bot"

    # 5. HR tạo kỳ công, xem Dashboard & xuất CSV
    client.post(
        "/api/v1/hr-setup/payroll-periods",
        headers=hr_headers,
        json={"period_code": "2026-11", "start_date": "2026-11-01", "end_date": "2026-11-30"},
    )
    assert client.get("/api/v1/reconciliation/dashboard", headers=hr_headers).status_code == 200
    csv_res = client.get("/api/v1/reconciliation/reports/period/2026-11/csv", headers=hr_headers)
    assert csv_res.status_code == 200
    assert "Mã NV,Họ tên,Ngày,Trạng thái" in csv_res.text

    # 6. Kiosk & Portal static pages + kiểm tra luồng tự đăng ký & HR duyệt
    kiosk_page = client.get("/kiosk")
    assert kiosk_page.status_code == 200
    assert "Cổng Quản lý" not in kiosk_page.text
    assert client.get("/").status_code == 200

    reg_res = client.post(
        "/api/v1/auth/register",
        json={"employee_code": "NV_NEW", "full_name": "NV Mới", "department_id": dept_id, "password": pw},
    )
    assert reg_res.status_code == 200
    new_token = reg_res.json()["access_token"]
    new_headers = {"Authorization": f"Bearer {new_token}"}
    assert (
        client.post(
            "/api/v1/onboarding/consent",
            headers=new_headers,
            json={"consent_version": "v1.0", "document_hash": "h"},
        ).status_code
        == 200
    )
    new_emp_id = reg_res.json()["employee"]["id"]
    app_res = client.post(
        f"/api/v1/hr-setup/employees/{new_emp_id}/approve",
        headers=hr_headers,
        json={"manager_id": mgr_id, "monthly_leave_days": "3.00"},
    )
    assert app_res.status_code == 200
    assert app_res.json()["status"] == "active"
