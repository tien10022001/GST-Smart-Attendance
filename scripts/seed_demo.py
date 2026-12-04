"""Script nạp dữ liệu công ty giả định 30 nhân sự Việt Nam đi làm trọn tháng 11/2026 cho 5 vai trò RBAC (không hardcode mật khẩu)."""

import os
import random
import secrets
import sys
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select, text, update

from app.core.database import SessionLocal, ensure_schema_updates
from app.core.enums import (
    DayPart,
    EmploymentStatus,
    LeaveRequestStatus,
    PayrollPeriodStatus,
    RequestSource,
    UserRole,
)
from app.core.security import hash_password
from app.models import (
    ApprovalChain,
    ApprovalTask,
    AttendanceExplanation,
    AuditLog,
    BiometricConsent,
    BotSession,
    Delegation,
    Department,
    Device,
    Employee,
    EmployeeSchedule,
    FaceVector,
    HolidayCalendar,
    LeaveBalance,
    LeaveRequest,
    LeaveType,
    ManualAttendanceLog,
    OvertimeRequest,
    PayrollPeriod,
    PeriodAdjustmentEntry,
    RawScanLog,
    Shift,
    ShiftReconciliation,
    StrangerAlert,
    SystemPolicy,
    ZaloInboundMessage,
    ZaloLink,
    ZaloLinkToken,
)
from app.services import leave_service, policy_service, reconciliation_service

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


def _wipe_operational_data(db) -> None:
    """Xóa sạch nhân sự & dữ liệu nghiệp vụ cũ (giữ AuditLog bất biến) để nạp mới công ty 30 người."""
    db.execute(update(Employee).values(manager_id=None))
    db.execute(update(Department).values(manager_id=None))
    db.execute(update(SystemPolicy).values(updated_by=None))
    db.execute(update(PayrollPeriod).values(locked_by=None, status=PayrollPeriodStatus.OPEN, locked_at=None))
    if db.bind and db.bind.dialect.name == "postgresql":
        db.execute(text("TRUNCATE TABLE audit_logs RESTART IDENTITY"))
    else:
        db.execute(delete(AuditLog))
    for model in (
        PeriodAdjustmentEntry,
        ShiftReconciliation,
        ManualAttendanceLog,
        RawScanLog,
        StrangerAlert,
        AttendanceExplanation,
        OvertimeRequest,
        ApprovalTask,
        LeaveRequest,
        BotSession,
        ZaloInboundMessage,
        LeaveBalance,
        EmployeeSchedule,
        ApprovalChain,
        Delegation,
        BiometricConsent,
        FaceVector,
        ZaloLinkToken,
        ZaloLink,
        Employee,
        Department,
        Device,
    ):
        db.execute(delete(model))
    db.flush()


def seed() -> None:
    args = sys.argv[1:]
    reset_mode = "--reset" in args
    pw_args = [a for a in args if a != "--reset"]
    initial_pw = pw_args[0] if pw_args else os.getenv("SEED_INITIAL_PASSWORD")
    generated = False
    if not initial_pw:
        initial_pw = secrets.token_urlsafe(8)
        generated = True

    ensure_schema_updates()
    db = SessionLocal()
    try:
        if reset_mode:
            _wipe_operational_data(db)

        policy_service.seed_default_policies(db)
        policy_service.ensure_standard_leave_types(db)
        policy_service.ensure_standard_shifts(db)
        db.flush()

        # Đọc thông số động từ Quy chế (không hardcode giờ ca / hạn mức)
        shift_start_s = policy_service.get_str(db, "default_shift_start")
        shift_end_s = policy_service.get_str(db, "default_shift_end")
        sh_h, sh_m = (int(x) for x in shift_start_s.split(":"))
        eh_h, eh_m = (int(x) for x in shift_end_s.split(":"))
        shift_start_t = time(sh_h, sh_m)
        shift_end_t = time(eh_h, eh_m)
        monthly_quota = policy_service.get_decimal(db, "monthly_leave_days")

        hc_shift = db.scalar(select(Shift).where(Shift.code == "HC"))

        # 1. Tạo 5 phòng ban Việt Nam
        depts_spec = [
            ("BGD", "Ban Giám đốc"),
            ("HCNS", "Phòng Hành chính - Nhân sự"),
            ("KT", "Phòng Kỹ thuật Phần mềm"),
            ("KD", "Phòng Kinh doanh"),
            ("TCKT", "Phòng Tài chính - Kế toán"),
        ]
        dept_map: dict[str, Department] = {}
        for d_code, d_name in depts_spec:
            d = db.scalar(select(Department).where(Department.code == d_code))
            if not d:
                d = Department(code=d_code, name=d_name)
                db.add(d)
                db.flush()
            dept_map[d_code] = d

        # 2. Tạo 2 thiết bị Kiosk tại cổng văn phòng
        devices_spec = [
            ("KS01", "Camera Cổng Chính Tầng 1", "Sảnh Lễ tân Tầng 1"),
            ("KS02", "Camera Khu Kỹ thuật Tầng 3", "Cửa thang máy Tầng 3"),
        ]
        kiosks: list[Device] = []
        now_utc = datetime.now(timezone.utc)
        for k_code, k_name, k_loc in devices_spec:
            dev = db.scalar(select(Device).where(Device.device_code == k_code))
            if not dev:
                dev = Device(device_code=k_code, name=k_name, location=k_loc, last_seen_at=now_utc)
                db.add(dev)
                db.flush()
            else:
                dev.last_seen_at = now_utc
            kiosks.append(dev)

        def _upsert_emp(
            *,
            code: str,
            full_name: str,
            dept_code: str,
            role: UserRole,
            role_title: str,
            roles: list[str] | None = None,
            manager_id=None,
            joined_at: date = date(2023, 6, 1),
            exempt_attendance: bool = False,
            is_system_account: bool = False,
            discipline_exempt: bool = False,
            exempt_reason: str | None = None,
            attendance_mode: str = "face",
        ) -> Employee:
            emp = db.scalar(select(Employee).where(Employee.employee_code == code))
            if not emp:
                emp = Employee(
                    employee_code=code,
                    full_name=full_name,
                    email=f"{code.lower()}@congty.vn",
                    department_id=dept_map[dept_code].id,
                    manager_id=manager_id,
                    role=role,
                    roles_json=roles or [role.value],
                    role_title=role_title,
                    joined_at=joined_at,
                    exempt_attendance=exempt_attendance,
                    is_system_account=is_system_account,
                    discipline_exempt=discipline_exempt,
                    exempt_reason=exempt_reason,
                    attendance_mode=attendance_mode,
                    password_hash=hash_password(initial_pw),
                )
                db.add(emp)
                db.flush()
            else:
                emp.password_hash = hash_password(initial_pw)
                emp.roles_json = roles or [role.value]
                emp.exempt_attendance = exempt_attendance
                emp.is_system_account = is_system_account
            return emp

        # 3. 30 nhân sự chính thức (1 Giám đốc + 3 Quản lý + 2 HR + 1 Admin IT nội bộ + 23 Nhân viên) + 1 ROOT00 dự phòng
        gd = _upsert_emp(
            code="GD001",
            full_name="Phạm Quang Minh",
            dept_code="BGD",
            role=UserRole.DIRECTOR,
            role_title="Giám đốc Điều hành",
            roles=["director"],
            joined_at=date(2019, 1, 15),
            exempt_attendance=True,
        )
        root_acc = _upsert_emp(
            code="ROOT00",
            full_name="Tài khoản Hệ thống Dự phòng",
            dept_code="BGD",
            role=UserRole.ADMIN,
            role_title="Quản trị Hệ thống Dự phòng",
            roles=["admin"],
            exempt_attendance=True,
            is_system_account=True,
        )

        ql1 = _upsert_emp(
            code="QL001",
            full_name="Trần Hoàng Nam",
            dept_code="KT",
            role=UserRole.MANAGER,
            role_title="Trưởng phòng Kỹ thuật",
            manager_id=gd.id,
            joined_at=date(2020, 3, 10),
        )
        ql2 = _upsert_emp(
            code="QL002",
            full_name="Lê Thị Thu Hà",
            dept_code="KD",
            role=UserRole.MANAGER,
            role_title="Trưởng phòng Kinh doanh",
            manager_id=gd.id,
            joined_at=date(2020, 7, 1),
        )
        ql3 = _upsert_emp(
            code="QL003",
            full_name="Đỗ Mạnh Cường",
            dept_code="TCKT",
            role=UserRole.MANAGER,
            role_title="Trưởng phòng Tài chính - Kế toán",
            manager_id=gd.id,
            joined_at=date(2021, 2, 1),
        )

        dept_map["KT"].manager_id = ql1.id
        dept_map["KD"].manager_id = ql2.id
        dept_map["TCKT"].manager_id = ql3.id

        ns1 = _upsert_emp(
            code="NS001",
            full_name="Nguyễn Thị Lan Anh",
            dept_code="HCNS",
            role=UserRole.HR,
            roles=["hr", "manager"],
            role_title="Trưởng phòng Hành chính - Nhân sự",
            manager_id=gd.id,
            joined_at=date(2020, 5, 18),
        )
        dept_map["HCNS"].manager_id = ns1.id
        ns2 = _upsert_emp(
            code="NS002",
            full_name="Vũ Thị Mai Phương",
            dept_code="HCNS",
            role=UserRole.HR,
            roles=["hr"],
            role_title="Chuyên viên Nhân sự - Tiền lương",
            manager_id=ns1.id,
            joined_at=date(2022, 4, 1),
        )
        qt1 = _upsert_emp(
            code="QT001",
            full_name="Bùi Đức Thịnh",
            dept_code="KT",
            role=UserRole.ADMIN,
            roles=["admin", "employee"],
            role_title="Kỹ sư Quản trị Hệ thống IT",
            manager_id=ql1.id,
            joined_at=date(2021, 9, 6),
        )

        staff_specs = [
            # Phòng Kỹ thuật (9 NV: NV001..NV009)
            ("NV001", "Nguyễn Văn Hùng", "KT", ql1.id, "Kỹ sư Phần mềm", False, None, "face"),
            ("NV002", "Trần Thị Ngọc Bích", "KT", ql1.id, "Kỹ sư Kiểm thử QA", False, None, "face"),
            ("NV003", "Lê Minh Tuấn", "KT", ql1.id, "Kỹ sư Hệ thống Cloud", False, None, "face"),
            ("NV004", "Phạm Thị Thanh Thảo", "KT", ql1.id, "Chuyên viên Phân tích Nghiệp vụ", False, None, "face"),
            ("NV005", "Hoàng Quốc Bảo", "KT", ql1.id, "Kỹ sư AI / Thị giác máy tính", False, None, "face"),
            ("NV006", "Vũ Thị Hồng Nhung", "KT", ql1.id, "Thiết kế Giao diện UI/UX", False, None, "face"),
            ("NV007", "Đặng Thành Long", "KT", ql1.id, "Kỹ sư Dữ liệu", False, None, "face"),
            ("NV008", "Bùi Thị Kim Chi", "KT", ql1.id, "Lập trình viên Frontend", False, None, "face"),
            ("NV009", "Ngô Quang Khải", "KT", ql1.id, "Lập trình viên Mobile", False, None, "alternative_pin"),
            # Phòng Kinh doanh (7 NV: NV010..NV016)
            ("NV010", "Dương Thị Mỹ Linh", "KD", ql2.id, "Chuyên viên Kinh doanh B2B", False, None, "face"),
            ("NV011", "Lý Gia Huy", "KD", ql2.id, "Chuyên viên Tư vấn Giải pháp", False, None, "face"),
            ("NV012", "Trương Thị Ngọc Hà", "KD", ql2.id, "Chuyên viên Chăm sóc Khách hàng", False, None, "face"),
            ("NV013", "Phan Nhật Minh", "KD", ql2.id, "Chuyên viên Phát triển Thị trường", False, None, "face"),
            ("NV014", "Võ Thị Phương Anh", "KD", ql2.id, "Chuyên viên Marketing", False, None, "face"),
            ("NV015", "Đinh Xuân Trường", "KD", ql2.id, "Chuyên viên Đấu thầu", False, None, "face"),
            ("NV016", "Mai Thị Thùy Dung", "KD", ql2.id, "Điều phối Kinh doanh", False, None, "face"),
            # Phòng Tài chính - Kế toán (7 NV: NV017..NV023)
            ("NV017", "Tạ Văn Quyết", "TCKT", ql3.id, "Kế toán Tổng hợp", False, None, "face"),
            ("NV018", "Huỳnh Thị Bảo Trân", "TCKT", ql3.id, "Kế toán Thuế", False, None, "face"),
            ("NV019", "Trịnh Công Danh", "TCKT", ql3.id, "Kế toán Công nợ", False, None, "face"),
            ("NV020", "Cao Thị Minh Châu", "TCKT", ql3.id, "Thủ quỹ", False, None, "face"),
            ("NV021", "Lương Thế Vinh", "TCKT", ql3.id, "Chuyên viên Kiểm soát Nội bộ", False, None, "face"),
            ("NV022", "Đoàn Thị Thanh Hiền", "TCKT", ql3.id, "Kế toán Tiền lương", True, "Nuôi con nhỏ dưới 12 tháng", "face"),
            ("NV023", "Hà Anh Khoa", "TCKT", ql3.id, "Nhân viên Lưu trữ Chứng từ", False, None, "alternative_pin"),
        ]

        workforce: list[Employee] = [gd, ql1, ql2, ql3, ns1, ns2, qt1]
        emp_by_code: dict[str, Employee] = {e.employee_code: e for e in workforce}
        for c, fn, dc, mid, rtitle, d_ex, d_rs, mode in staff_specs:
            e = _upsert_emp(
                code=c,
                full_name=fn,
                dept_code=dc,
                role=UserRole.EMPLOYEE,
                role_title=rtitle,
                manager_id=mid,
                discipline_exempt=d_ex,
                exempt_reason=d_rs,
                attendance_mode=mode,
            )
            workforce.append(e)
            emp_by_code[c] = e
        assert len(workforce) == 30

        # 4. Kỳ công tháng 11 & tháng 12/2026 + Lịch lễ
        for p_code, p_start, p_end in [
            ("2026-11", date(2026, 11, 1), date(2026, 11, 30)),
            ("2026-12", date(2026, 12, 1), date(2026, 12, 31)),
        ]:
            if not db.scalar(select(PayrollPeriod).where(PayrollPeriod.period_code == p_code)):
                db.add(PayrollPeriod(period_code=p_code, start_date=p_start, end_date=p_end, status=PayrollPeriodStatus.OPEN))

        for h_date, h_name in [
            (date(2026, 9, 2), "Quốc khánh 2/9"),
            (date(2027, 1, 1), "Tết Dương lịch"),
        ]:
            if not db.scalar(select(HolidayCalendar).where(HolidayCalendar.holiday_date == h_date)):
                db.add(HolidayCalendar(holiday_date=h_date, name=h_name, is_paid=True))
        db.flush()

        # 5. Quỹ phép tháng 11 & 12/2026 cho toàn bộ 30 nhân sự (kể cả thâm niên)
        al_type = db.scalar(select(LeaveType).where(LeaveType.code == "AL"))
        for emp in workforce:
            for yr, mo in [(2026, 11), (2026, 12)]:
                leave_service.ensure_monthly_balance(
                    db,
                    employee_id=emp.id,
                    leave_type=al_type,
                    year=yr,
                    month=mo,
                    total_days=Decimal("3.00") if yr == 2026 and mo == 11 else monthly_quota,
                )

        # 6. Đơn nghỉ trong tháng 11/2026 + Đơn chờ duyệt + OT + Giải trình
        if reset_mode:
            # 6a. Đơn đã duyệt trong tháng 11
            r_al = leave_service.create_leave_request(
                db,
                source=RequestSource.WEB_FORM,
                requester_id=emp_by_code["NV004"].id,
                employee_id=emp_by_code["NV004"].id,
                leave_type_code="AL",
                start_at=datetime.combine(date(2026, 11, 12), shift_start_t, tzinfo=VN_TZ),
                end_at=datetime.combine(date(2026, 11, 12), shift_end_t, tzinfo=VN_TZ),
                day_part=DayPart.FULL,
                total_days=Decimal("1.00"),
                reason="Giải quyết việc gia đình",
            )
            leave_service.act_on_leave_request(db, request_id=r_al.id, actor_id=ql1.id, approve=True, reason="Đồng ý")

            r_bt = leave_service.create_leave_request(
                db,
                source=RequestSource.WEB_FORM,
                requester_id=emp_by_code["NV011"].id,
                employee_id=emp_by_code["NV011"].id,
                leave_type_code="BT",
                start_at=datetime.combine(date(2026, 11, 18), shift_start_t, tzinfo=VN_TZ),
                end_at=datetime.combine(date(2026, 11, 19), shift_end_t, tzinfo=VN_TZ),
                day_part=DayPart.FULL,
                total_days=Decimal("2.00"),
                reason="Công tác gặp đối tác tại Đà Nẵng",
            )
            leave_service.act_on_leave_request(db, request_id=r_bt.id, actor_id=ql2.id, approve=True, reason="Duyệt công tác")

            # 6b. Đơn đang chờ duyệt (Cấp 1 cho QL001 & Cấp 2 lên Giám đốc GD001)
            leave_service.create_leave_request(
                db,
                source=RequestSource.ZALO_BOT,
                requester_id=emp_by_code["NV001"].id,
                employee_id=emp_by_code["NV001"].id,
                leave_type_code="AL",
                start_at=datetime.combine(date(2026, 12, 3), shift_start_t, tzinfo=VN_TZ),
                end_at=datetime.combine(date(2026, 12, 3), shift_end_t, tzinfo=VN_TZ),
                day_part=DayPart.FULL,
                total_days=Decimal("1.00"),
                reason="Nghỉ phép năm giải quyết việc riêng",
                raw_message_text="Em xin nghỉ phép năm cả ngày 03/12 việc riêng",
            )
            r_l2 = leave_service.create_leave_request(
                db,
                source=RequestSource.WEB_FORM,
                requester_id=emp_by_code["NV005"].id,
                employee_id=emp_by_code["NV005"].id,
                leave_type_code="UL",
                start_at=datetime.combine(date(2026, 12, 7), shift_start_t, tzinfo=VN_TZ),
                end_at=datetime.combine(date(2026, 12, 9), shift_end_t, tzinfo=VN_TZ),
                day_part=DayPart.FULL,
                total_days=Decimal("3.00"),
                handover_to="Nguyễn Văn Hùng (NV001)",
                reason="Nghỉ 3 ngày tham gia hội thảo gia đình (duyệt 2 cấp)",
            )
            leave_service.act_on_leave_request(db, request_id=r_l2.id, actor_id=ql1.id, approve=True, reason="QL đã duyệt cấp 1")

            # 6c. Lịch vắng Giám đốc tự xác nhận không cần duyệt
            leave_service.create_leave_request(
                db,
                source=RequestSource.WEB_FORM,
                requester_id=gd.id,
                employee_id=gd.id,
                leave_type_code="BT",
                start_at=datetime.combine(date(2026, 11, 20), shift_start_t, tzinfo=VN_TZ),
                end_at=datetime.combine(date(2026, 11, 20), shift_end_t, tzinfo=VN_TZ),
                day_part=DayPart.FULL,
                total_days=Decimal("1.00"),
                reason="Họp Hội đồng Quản trị tại TP.HCM",
            )

            # 6d. Giải trình thiếu lượt & Đăng ký OT tháng 11
            db.add(
                AttendanceExplanation(
                    employee_id=emp_by_code["NV002"].id,
                    work_date=date(2026, 11, 27),
                    reason_type="Quên quét",
                    proposed_out_time="17:40",
                    note="Tan ca vội họp dự án nên quên quét cổng Tầng 3",
                    status="pending",
                )
            )
            db.add(
                OvertimeRequest(
                    employee_id=emp_by_code["NV008"].id,
                    work_date=date(2026, 11, 26),
                    hours=Decimal("3.50"),
                    reason="Triển khai bản cập nhật hệ thống cuối tháng 11",
                    agreed=True,
                    status="pending",
                )
            )

            # 7. Chấm công & Đối chiếu toàn bộ tháng 11/2026 (21 ngày T2-T6 từ 02/11 đến 30/11)
            rng = random.Random(202611)
            nov_days = [date(2026, 11, d) for d in range(1, 31) if date(2026, 11, d).weekday() < 5]
            late_emps = {"NV003", "NV007", "NV012", "NV019"}
            abs_days_nv023 = {date(2026, 11, 18), date(2026, 11, 19), date(2026, 11, 20), date(2026, 11, 24), date(2026, 11, 25)}

            for emp in workforce:
                for wd in nov_days:
                    if not db.scalar(
                        select(EmployeeSchedule).where(EmployeeSchedule.employee_id == emp.id, EmployeeSchedule.work_date == wd)
                    ):
                        db.add(EmployeeSchedule(employee_id=emp.id, work_date=wd, shift_id=hc_shift.id))

            db.flush()

            for idx_e, emp in enumerate(workforce):
                if emp.exempt_attendance or emp.is_system_account:
                    for wd in nov_days:
                        reconciliation_service.reconcile_shift(db, employee_id=emp.id, work_date=wd)
                    continue

                dev = kiosks[idx_e % len(kiosks)]
                for wd in nov_days:
                    # Bỏ qua ngày nghỉ đã duyệt của NV004 / NV011
                    if (emp.employee_code == "NV004" and wd == date(2026, 11, 12)) or (
                        emp.employee_code == "NV011" and wd in (date(2026, 11, 18), date(2026, 11, 19))
                    ):
                        reconciliation_service.reconcile_shift(db, employee_id=emp.id, work_date=wd)
                        continue

                    # Vắng KP mô phỏng cho NV023 để kích hoạt cảnh báo kỷ luật >=5/30d
                    if emp.employee_code == "NV023" and wd in abs_days_nv023:
                        reconciliation_service.reconcile_shift(
                            db, employee_id=emp.id, work_date=wd, now=datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
                        )
                        continue

                    # NV002 quên quét ra ngày 27/11
                    in_dt_local = datetime.combine(wd, shift_start_t, tzinfo=VN_TZ) - timedelta(minutes=rng.randint(2, 16))
                    if emp.employee_code in late_emps and wd.day in (6, 17, 25):
                        in_dt_local = datetime.combine(wd, shift_start_t, tzinfo=VN_TZ) + timedelta(minutes=rng.randint(15, 34))

                    out_dt_local = datetime.combine(wd, shift_end_t, tzinfo=VN_TZ) + timedelta(minutes=rng.randint(1, 22))
                    # Lưu device_time theo chuẩn đối chiếu khung ca (UTC/local)
                    in_utc = datetime.combine(wd, in_dt_local.time(), tzinfo=timezone.utc)
                    out_utc = datetime.combine(wd, out_dt_local.time(), tzinfo=timezone.utc)

                    db.add(
                        RawScanLog(
                            device_id=dev.id,
                            employee_id=emp.id,
                            device_time=in_utc,
                            server_time=in_utc,
                            liveness_score=Decimal("0.92"),
                            match_confidence=Decimal("0.84"),
                            client_event_id=f"seed-nov-{emp.employee_code}-{wd.isoformat()}-in",
                        )
                    )
                    if not (emp.employee_code == "NV002" and wd == date(2026, 11, 27)):
                        db.add(
                            RawScanLog(
                                device_id=dev.id,
                                employee_id=emp.id,
                                device_time=out_utc,
                                server_time=out_utc,
                                liveness_score=Decimal("0.91"),
                                match_confidence=Decimal("0.83"),
                                client_event_id=f"seed-nov-{emp.employee_code}-{wd.isoformat()}-out",
                            )
                        )
                    db.flush()
                    reconciliation_service.reconcile_shift(
                        db,
                        employee_id=emp.id,
                        work_date=wd,
                        now=datetime(2026, 11, 30, 18, 0, tzinfo=timezone.utc),
                    )

        db.commit()
        print("=== NẠP DỮ LIỆU CÔNG TY 30 NHÂN SỰ THÁNG 11/2026 THÀNH CÔNG ===")
        print(f"Giám đốc (director):      {gd.employee_code} — {gd.full_name}")
        print(f"Quản lý (manager):        {ql1.employee_code} — {ql1.full_name} (+ QL002, QL003)")
        print(f"HR + Đa vai trò:          {ns1.employee_code} — {ns1.full_name} {ns1.roles_json} | {ns2.employee_code} — {ns2.full_name}")
        print(f"Admin IT nội bộ:          {qt1.employee_code} — {qt1.full_name} {qt1.roles_json}")
        print(f"Admin Hệ thống dự phòng:  {root_acc.employee_code} — {root_acc.full_name}")
        print(f"Nhân viên (employee):     NV001 -> NV023 ({len(staff_specs)} người)")
        if generated:
            print(f"Mật khẩu khởi tạo ngẫu nhiên: {initial_pw}")
        else:
            print("Mật khẩu khởi tạo đã được thiết lập từ tham số/biến môi trường.")
    finally:
        db.close()


if __name__ == "__main__":
    seed()
