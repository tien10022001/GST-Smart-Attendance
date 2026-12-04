from datetime import datetime, timezone
from decimal import Decimal
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.enums import LeaveCategory
from app.models.org import SystemPolicy
from app.models.shift import LeaveType, Shift
from app.services.audit_service import write_audit_log
from app.services.onboarding_service import DomainError

POLICY_SPECS: dict[str, dict[str, Any]] = {
    # Nhận diện khuôn mặt & Chống giả mạo (Phụ lục Trang 9)
    "face_match_threshold": {
        "default": 0.40,
        "type": "float",
        "min": 0.10,
        "max": 0.99,
        "group": "Nhận diện & Chống giả mạo",
        "label": "Ngưỡng tương đồng khuôn mặt (Cosine)",
        "unit": "Điểm",
        "settings_attr": "face_match_threshold",
    },
    "face_margin_threshold": {
        "default": 0.08,
        "type": "float",
        "min": 0.0,
        "max": 0.50,
        "group": "Nhận diện & Chống giả mạo",
        "label": "Biên chênh lệch Top-1 và Top-2",
        "unit": "Điểm",
        "settings_attr": "face_margin_threshold",
    },
    "liveness_threshold": {
        "default": 0.55,
        "type": "float",
        "min": 0.10,
        "max": 0.99,
        "group": "Nhận diện & Chống giả mạo",
        "label": "Ngưỡng kiểm tra thực thể sống (Liveness)",
        "unit": "Điểm",
        "settings_attr": "liveness_threshold",
    },
    "liveness_gray_zone_min": {
        "default": 0.45,
        "type": "float",
        "min": 0.0,
        "max": 0.95,
        "group": "Nhận diện & Chống giả mạo",
        "label": "Ngưỡng dưới vùng xám Liveness (gợi ý nhích đầu)",
        "unit": "Điểm",
    },
    # Chấm công & Ca chuẩn (Điều 3, Điều 4, Phụ lục Trang 9-10)
    "default_shift_start": {
        "default": "08:30",
        "type": "time",
        "group": "Chấm công & Ca chuẩn",
        "label": "Giờ bắt đầu ca hành chính mặc định",
        "unit": "HH:MM",
    },
    "default_shift_end": {
        "default": "17:30",
        "type": "time",
        "group": "Chấm công & Ca chuẩn",
        "label": "Giờ kết thúc ca hành chính mặc định",
        "unit": "HH:MM",
    },
    "default_morning_end": {
        "default": "12:00",
        "type": "time",
        "group": "Chấm công & Ca chuẩn",
        "label": "Giờ kết thúc ca sáng / nghỉ giữa giờ",
        "unit": "HH:MM",
    },
    "default_afternoon_start": {
        "default": "13:30",
        "type": "time",
        "group": "Chấm công & Ca chuẩn",
        "label": "Giờ bắt đầu ca chiều",
        "unit": "HH:MM",
    },
    "scan_dedup_minutes": {
        "default": 3,
        "type": "int",
        "min": 1,
        "max": 60,
        "group": "Chấm công & Ca chuẩn",
        "label": "Gộp lượt quét trùng liên tiếp",
        "unit": "Phút",
        "settings_attr": "scan_dedup_minutes",
    },
    "default_checkin_window_before_m": {
        "default": 60,
        "type": "int",
        "min": 10,
        "max": 360,
        "group": "Chấm công & Ca chuẩn",
        "label": "Cửa sổ quét vào ca trước giờ làm",
        "unit": "Phút",
    },
    "default_checkout_window_after_m": {
        "default": 120,
        "type": "int",
        "min": 10,
        "max": 480,
        "group": "Chấm công & Ca chuẩn",
        "label": "Cửa sổ quét ra ca sau giờ tan làm",
        "unit": "Phút",
    },
    "default_grace_late_minutes": {
        "default": 10,
        "type": "int",
        "min": 0,
        "max": 120,
        "group": "Chấm công & Ca chuẩn",
        "label": "Ngưỡng dung sai đi muộn mặc định",
        "unit": "Phút",
    },
    "default_grace_early_minutes": {
        "default": 10,
        "type": "int",
        "min": 0,
        "max": 120,
        "group": "Chấm công & Ca chuẩn",
        "label": "Ngưỡng dung sai về sớm mặc định",
        "unit": "Phút",
    },
    "min_punch_gap_minutes": {
        "default": 30,
        "type": "int",
        "min": 5,
        "max": 240,
        "group": "Chấm công & Ca chuẩn",
        "label": "Khoảng cách tối thiểu giữa 2 đầu chấm công",
        "unit": "Phút",
    },
    "explanation_deadline_hours": {
        "default": 24,
        "type": "int",
        "min": 1,
        "max": 168,
        "group": "Chấm công & Ca chuẩn",
        "label": "Thời hạn gửi giải trình sau ca",
        "unit": "Giờ",
        "settings_attr": "explanation_deadline_hours",
    },
    "daily_reconciliation_time": {
        "default": "23:30",
        "type": "time",
        "group": "Chấm công & Ca chuẩn",
        "label": "Giờ đối chiếu công tự động hằng ngày",
        "unit": "HH:MM",
    },
    # Phê duyệt đơn (Điều 9, Điều 12, Phụ lục Trang 9)
    "approval_sla_work_hours": {
        "default": 8,
        "type": "int",
        "min": 1,
        "max": 168,
        "group": "Phê duyệt & Đơn từ",
        "label": "Thời hạn xử lý duyệt đơn (SLA)",
        "unit": "Giờ làm việc",
        "settings_attr": "approval_sla_work_hours",
    },
    "max_approval_reminders": {
        "default": 2,
        "type": "int",
        "min": 0,
        "max": 10,
        "group": "Phê duyệt & Đơn từ",
        "label": "Số lần nhắc việc tối đa trước khi leo thang",
        "unit": "Lần",
        "settings_attr": "max_approval_reminders",
    },
    "overdue_scan_interval_minutes": {
        "default": 15,
        "type": "int",
        "min": 1,
        "max": 120,
        "group": "Phê duyệt & Đơn từ",
        "label": "Chu kỳ quét đơn quá hạn",
        "unit": "Phút",
    },
    "two_level_approval_threshold_days": {
        "default": 3.0,
        "type": "float",
        "min": 0.5,
        "max": 30.0,
        "group": "Phê duyệt & Đơn từ",
        "label": "Ngưỡng số ngày nghỉ phải duyệt 02 cấp",
        "unit": "Ngày",
    },
    "advance_notice_days_short": {
        "default": 1,
        "type": "int",
        "min": 0,
        "max": 14,
        "group": "Phê duyệt & Đơn từ",
        "label": "Số ngày báo trước với đơn 0,5 - 2 ngày",
        "unit": "Ngày làm việc",
    },
    "advance_notice_days_long": {
        "default": 3,
        "type": "int",
        "min": 0,
        "max": 30,
        "group": "Phê duyệt & Đơn từ",
        "label": "Số ngày báo trước với đơn >= 3 ngày",
        "unit": "Ngày làm việc",
    },
    "enforce_advance_notice": {
        "default": False,
        "type": "bool",
        "group": "Phê duyệt & Đơn từ",
        "label": "Chặn cứng nếu nộp đơn muộn hơn hạn báo trước (tắt = cảnh báo cờ)",
        "unit": "Bật/Tắt",
    },
    "doc_supplement_work_days": {
        "default": 3,
        "type": "int",
        "min": 1,
        "max": 30,
        "group": "Phê duyệt & Đơn từ",
        "label": "Thời hạn bổ sung chứng từ (SL/PR)",
        "unit": "Ngày làm việc",
    },
    # Quỹ phép, BHXH & Kỷ luật (Điều 6, Điều 8, Điều 11, Phụ lục)
    "monthly_leave_days": {
        "default": 1.0,
        "type": "float",
        "min": 0.0,
        "max": 10.0,
        "group": "Quỹ phép, BHXH & Kỷ luật",
        "label": "Tích lũy quỹ phép năm mỗi tháng (chuẩn 12 ngày/năm)",
        "unit": "Ngày/tháng",
        "settings_attr": "monthly_leave_days",
    },
    "seniority_step_years": {
        "default": 5,
        "type": "int",
        "min": 1,
        "max": 30,
        "group": "Quỹ phép, BHXH & Kỷ luật",
        "label": "Chu kỳ năm tăng phép thâm niên",
        "unit": "Năm",
    },
    "seniority_bonus_days": {
        "default": 1,
        "type": "float",
        "min": 0.0,
        "max": 10.0,
        "group": "Quỹ phép, BHXH & Kỷ luật",
        "label": "Số ngày phép cộng thêm mỗi chu kỳ thâm niên",
        "unit": "Ngày/năm",
    },
    "allow_leave_carryover": {
        "default": True,
        "type": "bool",
        "group": "Quỹ phép, BHXH & Kỷ luật",
        "label": "Cho phép cộng dồn phép dư sang tháng sau / bảo lưu qua năm",
        "unit": "Bật/Tắt",
        "settings_attr": "allow_leave_carryover",
    },
    "carryover_expiry_month": {
        "default": 3,
        "type": "int",
        "min": 1,
        "max": 12,
        "group": "Quỹ phép, BHXH & Kỷ luật",
        "label": "Tháng hết hạn bảo lưu phép tồn năm trước",
        "unit": "Tháng",
    },
    "carryover_expiry_day": {
        "default": 31,
        "type": "int",
        "min": 1,
        "max": 31,
        "group": "Quỹ phép, BHXH & Kỷ luật",
        "label": "Ngày hết hạn bảo lưu phép tồn năm trước",
        "unit": "Ngày",
    },
    "bhxh_reduction_threshold_days": {
        "default": 14,
        "type": "int",
        "min": 1,
        "max": 31,
        "group": "Quỹ phép, BHXH & Kỷ luật",
        "label": "Ngưỡng cảnh báo báo giảm BHXH (UL + SL trong tháng)",
        "unit": "Ngày làm việc/tháng",
    },
    "discipline_consecutive_absence_days": {
        "default": 5,
        "type": "int",
        "min": 1,
        "max": 30,
        "group": "Quỹ phép, BHXH & Kỷ luật",
        "label": "Ngưỡng cảnh báo vắng không phép liên tục (Điều 36 BLLĐ)",
        "unit": "Ngày",
    },
    "discipline_rolling_30d_days": {
        "default": 5,
        "type": "int",
        "min": 1,
        "max": 30,
        "group": "Quỹ phép, BHXH & Kỷ luật",
        "label": "Ngưỡng cảnh báo vắng không phép cộng dồn 30 ngày",
        "unit": "Ngày",
    },
    "discipline_rolling_365d_days": {
        "default": 20,
        "type": "int",
        "min": 1,
        "max": 100,
        "group": "Quỹ phép, BHXH & Kỷ luật",
        "label": "Ngưỡng cảnh báo vắng không phép cộng dồn 365 ngày",
        "unit": "Ngày",
    },
    "ot_monthly_limit_hours": {
        "default": 40,
        "type": "int",
        "min": 1,
        "max": 200,
        "group": "Quỹ phép, BHXH & Kỷ luật",
        "label": "Trần làm thêm giờ tối đa theo tháng (BLLĐ)",
        "unit": "Giờ/tháng",
    },
    "ot_yearly_limit_hours": {
        "default": 200,
        "type": "int",
        "min": 1,
        "max": 400,
        "group": "Quỹ phép, BHXH & Kỷ luật",
        "label": "Trần làm thêm giờ tối đa theo năm (BLLĐ)",
        "unit": "Giờ/năm",
    },
    # Hệ thống & Bảo mật (Điều 14, Phụ lục Trang 10)
    "zalo_token_ttl_minutes": {
        "default": 5,
        "type": "int",
        "min": 1,
        "max": 60,
        "group": "Hệ thống & Bảo mật",
        "label": "Thời hạn hiệu lực mã liên kết Zalo OTP",
        "unit": "Phút",
        "settings_attr": "zalo_token_ttl_minutes",
    },
    "bot_session_ttl_minutes": {
        "default": 15,
        "type": "int",
        "min": 1,
        "max": 120,
        "group": "Hệ thống & Bảo mật",
        "label": "Thời hạn phiên tương tác Zalo Bot",
        "unit": "Phút",
        "settings_attr": "bot_session_ttl_minutes",
    },
    "bot_max_retries": {
        "default": 3,
        "type": "int",
        "min": 1,
        "max": 10,
        "group": "Hệ thống & Bảo mật",
        "label": "Số lượt hỏi lại tối đa của Zalo Bot",
        "unit": "Lượt",
        "settings_attr": "bot_max_retries",
    },
    "kiosk_idle_timeout_seconds": {
        "default": 60,
        "type": "int",
        "min": 15,
        "max": 3600,
        "group": "Hệ thống & Bảo mật",
        "label": "Tự đăng xuất Kiosk khi không thao tác",
        "unit": "Giây",
        "settings_attr": "kiosk_idle_timeout_seconds",
    },
    "portal_idle_timeout_seconds": {
        "default": 900,
        "type": "int",
        "min": 60,
        "max": 86400,
        "group": "Hệ thống & Bảo mật",
        "label": "Tự đăng xuất Web Portal khi không thao tác",
        "unit": "Giây",
        "settings_attr": "portal_idle_timeout_seconds",
    },
    "stranger_retention_days": {
        "default": 30,
        "type": "int",
        "min": 1,
        "max": 365,
        "group": "Hệ thống & Bảo mật",
        "label": "Thời hạn lưu ảnh người lạ / nghi giả mạo",
        "unit": "Ngày",
        "settings_attr": "stranger_retention_days",
    },
    "biometric_resign_delete_hours": {
        "default": 72,
        "type": "int",
        "min": 1,
        "max": 720,
        "group": "Hệ thống & Bảo mật",
        "label": "Thời hạn tối đa xóa sinh trắc học sau nghỉ việc",
        "unit": "Giờ",
    },
    "backup_attendance_mode": {
        "default": False,
        "type": "bool",
        "group": "Hệ thống & Bảo mật",
        "label": "Chế độ chấm công dự phòng (khi Kiosk / mạng sự cố)",
        "unit": "Bật/Tắt",
    },
    "kiosk_hr_pin": {
        "default": "2244",
        "type": "str",
        "group": "Hệ thống & Bảo mật",
        "label": "Mã PIN Kiosk cho HR (chỉ mở Đăng ký khuôn mặt)",
        "unit": "PIN",
    },
    "kiosk_admin_pin": {
        "default": "8899",
        "type": "str",
        "group": "Hệ thống & Bảo mật",
        "label": "Mã PIN Kiosk cho Admin (mở toàn bộ + Tech View)",
        "unit": "PIN",
    },
    "cv_model_version": {
        "default": "sface-2023",
        "type": "str",
        "group": "Nhận diện & Chống giả mạo",
        "label": "Phiên bản mô hình AI nhận diện khuôn mặt",
        "unit": "Model",
    },
    "ai_reencrypt_status": {
        "default": "idle",
        "type": "str",
        "group": "Nhận diện & Chống giả mạo",
        "label": "Trạng thái nâng cấp & mã hóa lại vector",
        "unit": "Trạng thái",
    },
}


def _cast_value(raw: Any, value_type: str) -> Any:
    if value_type == "int":
        return int(raw)
    if value_type == "float":
        return float(raw)
    if value_type == "bool":
        if isinstance(raw, bool):
            return raw
        return str(raw).strip().lower() in ("1", "true", "yes", "on")
    if value_type == "time":
        txt = str(raw).strip()
        parts = txt.split(":")
        if len(parts) != 2 or not (0 <= int(parts[0]) <= 23 and 0 <= int(parts[1]) <= 59):
            raise DomainError(f"Định dạng giờ không hợp lệ '{txt}', cần HH:MM.")
        return f"{int(parts[0]):02d}:{int(parts[1]):02d}"
    return str(raw)


def get_policy(db: Session | None, key: str) -> Any:
    """Đọc tham số từ bảng system_policies; fallback về settings/DEFAULT nếu chưa có trong DB."""
    spec = POLICY_SPECS.get(key)
    if not spec:
        raise DomainError(f"Tham số quy chế '{key}' không tồn tại.")

    if db is not None:
        try:
            row = db.get(SystemPolicy, key)
            if row is not None and isinstance(row.value_json, dict) and "val" in row.value_json:
                return _cast_value(row.value_json["val"], spec["type"])
        except Exception:
            pass

    attr = spec.get("settings_attr")
    if attr and hasattr(settings, attr):
        return _cast_value(getattr(settings, attr), spec["type"])
    return _cast_value(spec["default"], spec["type"])


def get_int(db: Session | None, key: str) -> int:
    return int(get_policy(db, key))


def get_float(db: Session | None, key: str) -> float:
    return float(get_policy(db, key))


def get_bool(db: Session | None, key: str) -> bool:
    return bool(get_policy(db, key))


def get_decimal(db: Session | None, key: str) -> Decimal:
    return Decimal(str(get_policy(db, key))).quantize(Decimal("0.01"))


def get_str(db: Session | None, key: str) -> str:
    return str(get_policy(db, key))


def seed_default_policies(db: Session) -> int:
    """Nạp các tham số mặc định còn thiếu vào bảng system_policies mà không ghi đè giá trị đã cấu hình."""
    existing_keys = set(db.scalars(select(SystemPolicy.key)).all())
    added = 0
    for key, spec in POLICY_SPECS.items():
        if key in existing_keys:
            continue
        db.add(
            SystemPolicy(
                key=key,
                value_json={"val": spec["default"]},
                value_type=spec["type"],
                group_name=spec["group"],
                label=spec["label"],
                unit=spec.get("unit"),
            )
        )
        added += 1
    if added:
        db.flush()
    return added


def ensure_standard_leave_types(db: Session) -> int:
    """Đảm bảo đủ 6 loại nghỉ theo Điều 7 Quy chế (AL, SL, UL, BT, PR, UR)."""
    standard = [
        ("AL", "Nghỉ phép năm", LeaveCategory.ANNUAL_LEAVE, True, False, True),
        ("SL", "Nghỉ ốm đau (BHXH)", LeaveCategory.SICK_LEAVE, False, True, True),
        ("UL", "Nghỉ không hưởng lương", LeaveCategory.UNPAID_LEAVE, False, False, False),
        ("BT", "Công tác", LeaveCategory.BUSINESS_TRIP, False, False, True),
        ("PR", "Nghỉ việc riêng có lương", LeaveCategory.PERSONAL_PAID, False, True, True),
        ("UR", "Nghỉ việc riêng không lương", LeaveCategory.PERSONAL_UNPAID, False, False, False),
    ]
    existing = set(db.scalars(select(LeaveType.code)).all())
    added = 0
    for code, name, cat, deducts, req_doc, is_paid in standard:
        if code not in existing:
            db.add(
                LeaveType(
                    code=code,
                    name=name,
                    category=cat,
                    deducts_balance=deducts,
                    requires_doc=req_doc,
                    is_paid=is_paid,
                )
            )
            added += 1
    if added:
        db.flush()
    return added


def ensure_standard_shifts(db: Session) -> int:
    """Đảm bảo ca hành chính 08:30-17:30 và ca đêm 22:00-07:00 theo Điều 3 Quy chế."""
    from datetime import time

    existing = set(db.scalars(select(Shift.code)).all())
    added = 0
    if "HC" not in existing:
        s_h, s_m = [int(x) for x in get_str(db, "default_shift_start").split(":")]
        e_h, e_m = [int(x) for x in get_str(db, "default_shift_end").split(":")]
        db.add(
            Shift(
                code="HC",
                name="Hành chính",
                start_time=time(s_h, s_m),
                end_time=time(e_h, e_m),
                grace_late_minutes=get_int(db, "default_grace_late_minutes"),
                grace_early_minutes=get_int(db, "default_grace_early_minutes"),
                checkin_window_before_m=get_int(db, "default_checkin_window_before_m"),
                checkout_window_after_m=get_int(db, "default_checkout_window_after_m"),
                work_units=Decimal("1.00"),
            )
        )
        added += 1
    if "CA_DEM" not in existing:
        db.add(
            Shift(
                code="CA_DEM",
                name="Ca đêm",
                start_time=time(22, 0),
                end_time=time(7, 0),
                crosses_midnight=True,
                grace_late_minutes=get_int(db, "default_grace_late_minutes"),
                grace_early_minutes=get_int(db, "default_grace_early_minutes"),
                checkin_window_before_m=get_int(db, "default_checkin_window_before_m"),
                checkout_window_after_m=get_int(db, "default_checkout_window_after_m"),
                work_units=Decimal("1.00"),
                is_night_shift=True,
            )
        )
        added += 1
    if added:
        db.flush()
    return added


def list_policies(db: Session) -> list[dict[str, Any]]:
    seed_default_policies(db)
    rows = {r.key: r for r in db.scalars(select(SystemPolicy)).all()}
    out: list[dict[str, Any]] = []
    for key, spec in POLICY_SPECS.items():
        row = rows.get(key)
        val = row.value_json.get("val", spec["default"]) if (row and isinstance(row.value_json, dict)) else spec["default"]
        out.append(
            {
                "key": key,
                "value": _cast_value(val, spec["type"]),
                "default": spec["default"],
                "value_type": spec["type"],
                "group_name": spec["group"],
                "label": spec["label"],
                "unit": spec.get("unit"),
                "min": spec.get("min"),
                "max": spec.get("max"),
                "updated_at": row.updated_at if row else None,
            }
        )
    return out


def set_policy(
    db: Session,
    *,
    key: str,
    value: Any,
    actor_id: uuid.UUID | None = None,
    actor_role: str = "admin",
    reason: str | None = None,
) -> dict[str, Any]:
    spec = POLICY_SPECS.get(key)
    if not spec:
        raise DomainError(f"Tham số '{key}' không hợp lệ.")
    casted = _cast_value(value, spec["type"])
    if spec["type"] in ("int", "float"):
        if "min" in spec and casted < spec["min"]:
            raise DomainError(f"{spec['label']} phải >= {spec['min']}.")
        if "max" in spec and casted > spec["max"]:
            raise DomainError(f"{spec['label']} phải <= {spec['max']}.")

    seed_default_policies(db)
    row = db.get(SystemPolicy, key)
    before_val = row.value_json.get("val") if (row and isinstance(row.value_json, dict)) else spec["default"]
    now = datetime.now(timezone.utc)
    if row is None:
        row = SystemPolicy(
            key=key,
            value_json={"val": casted},
            value_type=spec["type"],
            group_name=spec["group"],
            label=spec["label"],
            unit=spec.get("unit"),
            updated_by=actor_id,
            updated_at=now,
        )
        db.add(row)
    else:
        row.value_json = {"val": casted}
        row.updated_by = actor_id
        row.updated_at = now
    db.flush()

    write_audit_log(
        db,
        actor_id=actor_id,
        actor_type=actor_role,
        action="policy_updated",
        entity_type="system_policy",
        entity_id=key,
        before_value={"value": before_val},
        after_value={"value": casted},
        reason=reason or f"Cập nhật tham số quy chế {key}",
    )
    return {"key": key, "value": casted, "label": spec["label"]}
