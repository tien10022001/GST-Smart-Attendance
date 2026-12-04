import re
import unicodedata
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.enums import BotSessionStatus, LeaveRequestStatus, ZaloLinkStatus
from app.models.leave import BotSession, LeaveRequest, ZaloInboundMessage
from app.models.org import Employee, ZaloLink
from app.models.payroll import ShiftReconciliation
from app.models.shift import LeaveBalance, LeaveType
from app.services import policy_service

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
REQUIRED_LEAVE_FIELDS = ("leave_type_code", "start_at", "end_at", "day_part")
SLOT_PROGRESS_KEYS = ("leave_type_code", "leave_date", "day_part", "start_at", "end_at")

FIELD_LABELS_VI = {
    "leave_type_code": "Loại nghỉ (phép năm, nghỉ ốm, việc riêng, công tác, không lương)",
    "start_at": "Ngày/giờ bắt đầu nghỉ",
    "end_at": "Ngày/giờ kết thúc",
    "day_part": "Buổi nghỉ (buổi sáng, buổi chiều hay cả ngày)",
}

DAY_PART_LABELS_VI = {
    "morning": "Buổi sáng",
    "afternoon": "Buổi chiều",
    "full": "Cả ngày",
    "custom_hours": "Theo giờ",
}

LEAVE_TYPE_LABELS_VI = {
    "AL": "Nghỉ phép năm",
    "UL": "Nghỉ không lương",
    "SL": "Nghỉ ốm (BHXH)",
    "BT": "Công tác",
    "PR": "Nghỉ việc riêng có lương",
    "UR": "Nghỉ việc riêng không lương",
    "COMP": "Nghỉ bù",
    "OTHER": "Nghỉ khác",
}

GREETING_FOLDED = {
    "hi",
    "hello",
    "hey",
    "chao",
    "xin chao",
    "chao bot",
    "chao ban",
    "chao em",
    "chao ad",
    "alo",
    "help",
    "huong dan",
    "tu van",
    "ho tro",
    "menu",
    "?",
}
CLARIFY_KEYWORDS = {"la sao", "sao co", "sao vay", "gi vay", "nghia la sao", "nghia la gi", "chua hieu", "nhap sao", "nhan sao", "vi du"}
DRAFT_CANCEL_KEYWORDS = {"thoi", "bo qua", "khong nghi nua", "huy bo", "huy tao don", "dung lai"}
CONFIRM_KEYWORDS = ("đúng", "ok", "xác nhận", "chốt", "đồng ý", "chuẩn", "yes", "vâng", "ừ")


def _fold_vi(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text.lower().replace("đ", "d"))
    return "".join(c for c in nfkd if not unicodedata.combining(c)).strip()


def _get_employee_profile(db: Session, employee_id: uuid.UUID, now: datetime) -> dict[str, Any]:
    emp = db.get(Employee, employee_id)
    vn_now = now.astimezone(VN_TZ)
    bal_row = db.execute(
        select(LeaveBalance, LeaveType)
        .join(LeaveType, LeaveBalance.leave_type_id == LeaveType.id)
        .where(
            LeaveBalance.employee_id == employee_id,
            LeaveType.code == "AL",
            LeaveBalance.year == vn_now.year,
            LeaveBalance.month == vn_now.month,
        )
    ).first()
    full_name = emp.full_name if emp else "bạn"
    first_name = full_name.strip().split()[-1] if full_name.strip() else "bạn"
    return {
        "full_name": full_name,
        "first_name": first_name,
        "employee_code": emp.employee_code if emp else "",
        "attendance_mode": emp.attendance_mode if emp else "face",
        "al_available": str(bal_row[0].available_days) if bal_row else None,
        "al_total": str(bal_row[0].total_days) if bal_row else None,
    }


def _format_date_vn(iso_date: str) -> str:
    try:
        d = date.fromisoformat(iso_date)
        return f"{WEEKDAYS_VI[d.weekday()]}, {d.strftime('%d/%m/%Y')}"
    except Exception:
        return iso_date


def _reply_balance_query(db: Session, employee_id: uuid.UUID, now: datetime) -> dict[str, Any]:
    vn_now = now.astimezone(ZoneInfo("Asia/Ho_Chi_Minh"))
    row = db.execute(
        select(LeaveBalance, LeaveType)
        .join(LeaveType, LeaveBalance.leave_type_id == LeaveType.id)
        .where(
            LeaveBalance.employee_id == employee_id,
            LeaveBalance.year == vn_now.year,
            LeaveBalance.month == vn_now.month,
        )
    ).first()
    if not row:
        return {"action": "query_balance", "reply_text": f"Bạn chưa có bản ghi quỹ phép tháng {vn_now.month:02d}/{vn_now.year}."}
    bal, lt = row
    return {
        "action": "query_balance",
        "reply_text": (
            f"Quỹ {lt.name} tháng {vn_now.month:02d}/{vn_now.year}: "
            f"còn {bal.available_days}/{bal.total_days} ngày "
            f"(đang giữ: {bal.held_days}, đã dùng: {bal.used_days})."
        ),
    }


def _reply_attendance_query(db: Session, employee_id: uuid.UUID) -> dict[str, Any]:
    recs = db.scalars(
        select(ShiftReconciliation)
        .where(ShiftReconciliation.employee_id == employee_id)
        .order_by(ShiftReconciliation.work_date.desc())
        .limit(3)
    ).all()
    if not recs:
        return {"action": "query_attendance", "reply_text": "Chưa có dữ liệu đối chiếu ca nào được ghi nhận cho bạn."}
    lines = [
        f"• {r.work_date.strftime('%d/%m')}: [{r.status.value}] {r.explanation_text or f'Công {r.worked_units}, muộn {r.late_minutes}p'}"
        for r in recs
    ]
    return {"action": "query_attendance", "reply_text": "Kết quả đối chiếu công gần đây:\n" + "\n".join(lines)}


def _reply_leave_status_query(db: Session, employee_id: uuid.UUID) -> dict[str, Any]:
    rows = db.execute(
        select(LeaveRequest, LeaveType)
        .join(LeaveType, LeaveRequest.leave_type_id == LeaveType.id)
        .where(LeaveRequest.employee_id == employee_id)
        .order_by(LeaveRequest.created_at.desc())
        .limit(3)
    ).all()
    if not rows:
        return {"action": "query_leave_status", "reply_text": "Bạn chưa có đơn xin nghỉ nào trong hệ thống."}
    lines = [
        f"• {r.request_code} ({lt.name}, {r.total_days}d): {r.status.value}"
        for r, lt in rows
    ]
    return {"action": "query_leave_status", "reply_text": "Đơn xin nghỉ gần nhất:\n" + "\n".join(lines)}


def _build_greeting_reply(
    db: Session,
    employee_id: uuid.UUID,
    now: datetime,
    active_session: BotSession | None,
) -> str:
    prof = _get_employee_profile(db, employee_id, now)
    name = prof["first_name"]
    if active_session and active_session.status in (BotSessionStatus.COLLECTING, BotSessionStatus.CONFIRMING):
        p = active_session.extracted_payload or {}
        if active_session.status == BotSessionStatus.CONFIRMING:
            return (
                f"Chào {name}! Mình vẫn đang chờ bạn xác nhận đơn nghỉ đang soạn đó ạ.\n"
                "👉 Nhắn \"OK\" để gửi đơn ngay, hoặc nhắn \"hủy bỏ\" nếu bạn muốn đổi lịch khác nhé."
            )
        _, next_prompt = _build_natural_slot_prompt(db, p, prof, now)
        return f"Chào {name}! Mình tiếp tục giúp bạn hoàn tất đơn nghỉ đang dở nhé.\n{next_prompt}"

    bal_note = (
        f" (Quỹ Phép năm tháng này còn {prof['al_available']}/{prof['al_total']} ngày)"
        if prof["al_available"] is not None
        else ""
    )
    return (
        f"Chào {name}! Mình là trợ lý Nhân sự & Chấm công GST{bal_note}.\n"
        "Bạn có thể nhắn tự nhiên từng ý hoặc hỏi mình bất cứ lúc nào:\n"
        "• Xin nghỉ nhanh: \"Mai tôi muốn xin nghỉ\" (bot sẽ hỏi gọn từng bước, không cần gõ đủ một lúc)\n"
        "• Tra cứu phép & công: \"Còn mấy ngày phép?\", \"Hôm qua sao bị tính muộn?\"\n"
        "• Tư vấn chấm công: \"Quên quét mặt phải làm sao?\", \"Quy chế chấm công thế nào?\""
    )


def _reply_hr_consultation(db: Session, folded: str, prof: dict[str, Any]) -> dict[str, Any] | None:
    """Tư vấn cách chấm công Kiosk, quên quét mặt, mất mạng, đổi Zalo, rút đồng ý sinh trắc bằng giọng văn tự nhiên."""
    grace = policy_service.get_int(db, "default_grace_late_minutes")
    explain_h = policy_service.get_int(db, "explanation_deadline_hours")
    s_start = policy_service.get_str(db, "default_shift_start")
    s_end = policy_service.get_str(db, "default_shift_end")
    name = prof["first_name"]

    if any(k in folded for k in ("quen cham", "quen quet", "thieu cong", "thieu luot", "khong quet", "khong nhan dien", "mat mang")):
        return {
            "action": "hr_consultation",
            "reply_text": (
                f"{name} đừng lo nhé! Nếu lỡ quên quét mặt hoặc Kiosk chưa nhận diện được:\n"
                f"• Trường hợp camera Kiosk mất mạng tạm thời: dữ liệu vẫn lưu hàng chờ offline và tự đồng bộ khi có mạng.\n"
                f"• Trường hợp chưa có lượt quét hợp lệ: bạn gửi lý do giải trình trong vòng {explain_h} giờ sau ca ({s_end}) hoặc báo HR bổ sung công tay / xác nhận từ Hàng chờ bằng chứng trên {settings.web_portal_base_url}."
            ),
        }

    if any(k in folded for k in ("cham cong the nao", "cach cham cong", "su dung bot", "lam sao cham", "rut dong y", "khong dung khuon mat")):
        mode_note = (
            "Hiện tại tài khoản của bạn đang bật chế độ chấm công cổng nội bộ (miễn sinh trắc)."
            if prof.get("attendance_mode") == "alternative_pin"
            else f"Bình thường bạn chỉ cần nhìn thẳng vào Kiosk cổng ({settings.web_portal_base_url}/kiosk) lúc vào ca ({s_start}) và tan ca ({s_end}); hệ thống cho phép dung sai {grace} phút."
        )
        return {
            "action": "hr_consultation",
            "reply_text": (
                f"Hướng dẫn nhanh cho {name}:\n"
                f"• {mode_note}\n"
                f"• Nếu không muốn dùng dữ liệu khuôn mặt, bạn có thể vào Web Portal ({settings.web_portal_base_url}) bấm \"Rút đồng ý khuôn mặt\" để chuyển sang nút \"Chấm công cổng nội bộ\".\n"
                f"• Khi cần xin nghỉ trên Zalo, chỉ cần nhắn ngắn như \"Mai xin nghỉ\" — bot sẽ gợi ý phím chọn 1, 2, 3 rất nhanh!"
            ),
        }

    if any(k in folded for k in ("doi zalo", "lien ket zalo", "doi tai khoan")):
        return {
            "action": "hr_consultation",
            "reply_text": (
                f"Để đổi tài khoản Zalo mới, {name} đăng nhập Web Portal ({settings.web_portal_base_url}), mở mục \"Đổi tài khoản Zalo\" để lấy mã 1 lần rồi nhắn `LINK <mã>` cho bot là HR sẽ duyệt chuyển ngay ạ."
            ),
        }

    return None


def _try_apply_quick_reply(
    db: Session,
    raw_text: str,
    prev_payload: dict[str, Any],
    now: datetime,
) -> dict[str, Any] | None:
    """Cho phép chọn nhanh bằng phím số 1/2/3/4 hoặc từ khóa ngắn cho câu hỏi hiện tại mà không cần ép nhập đủ."""
    folded = _fold_vi(raw_text)
    awaiting = prev_payload.get("_awaiting_slot")
    vn_today = now.astimezone(VN_TZ).date()
    merged = dict(prev_payload)
    merged["intent"] = "create_leave"

    # Phím tắt theo đúng câu hỏi bot vừa hỏi
    if awaiting == "leave_date":
        if folded in ("1", "hom nay", "hn"):
            merged["leave_date"] = vn_today.isoformat()
            return merged
        if folded in ("2", "ngay mai", "mai"):
            merged["leave_date"] = (vn_today + timedelta(days=1)).isoformat()
            return merged
        if folded in ("3", "ngay kia", "mot"):
            merged["leave_date"] = (vn_today + timedelta(days=2)).isoformat()
            return merged
        m_date = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?", folded)
        if m_date:
            dd, mm = int(m_date.group(1)), int(m_date.group(2))
            yy = int(m_date.group(3)) if m_date.group(3) else vn_today.year
            if yy < 100:
                yy += 2000
            try:
                merged["leave_date"] = date(yy, mm, dd).isoformat()
                return merged
            except ValueError:
                return None

    if awaiting == "day_part" or (folded in {"ca ngay", "sang", "buoi sang", "chieu", "buoi chieu", "nua ngay sang", "nua ngay chieu"}):
        if folded in ("1", "ca ngay", "full"):
            merged["day_part"] = "full"
            return merged
        if folded in ("2", "sang", "buoi sang", "nua ngay sang"):
            merged["day_part"] = "morning"
            return merged
        if folded in ("3", "chieu", "buoi chieu", "nua ngay chieu"):
            merged["day_part"] = "afternoon"
            return merged

    if awaiting == "leave_type_code" or folded in {"phep nam", "khong luong", "nghi om", "cong tac", "viec rieng", "nghi bu", "al", "ul", "sl", "bt", "pr"}:
        quick_lt = {
            "1": "AL",
            "al": "AL",
            "phep nam": "AL",
            "2": "UL",
            "ul": "UL",
            "khong luong": "UL",
            "3": "SL",
            "sl": "SL",
            "nghi om": "SL",
            "4": "BT",
            "bt": "BT",
            "cong tac": "BT",
            "5": "PR",
            "pr": "PR",
            "viec rieng": "PR",
            "nghi bu": "COMP",
        }
        if folded in quick_lt:
            merged["leave_type_code"] = quick_lt[folded]
            return merged

    return None


def _build_natural_slot_prompt(
    db: Session,
    payload: dict[str, Any],
    prof: dict[str, Any],
    now: datetime,
) -> tuple[str, str]:
    """Hỏi từng trường còn thiếu thật tự nhiên kèm phím tắt 1/2/3 — trả về (next_slot, reply_text)."""
    s_start = policy_service.get_str(db, "default_shift_start")
    m_end = policy_service.get_str(db, "default_morning_end")
    a_start = policy_service.get_str(db, "default_afternoon_start")
    s_end = policy_service.get_str(db, "default_shift_end")
    vn_today = now.astimezone(VN_TZ).date()
    name = prof["first_name"]

    known_parts: list[str] = []
    if payload.get("leave_type_code"):
        known_parts.append(LEAVE_TYPE_LABELS_VI.get(payload["leave_type_code"], str(payload["leave_type_code"])))
    if payload.get("leave_date"):
        known_parts.append(_format_date_vn(str(payload["leave_date"])))
    if payload.get("day_part"):
        known_parts.append(DAY_PART_LABELS_VI.get(payload["day_part"], str(payload["day_part"])))
    ack = f"Dạ {name}, mình đã ghi nhận: {', '.join(known_parts)}.\n" if known_parts else f"Dạ {name}, "

    has_date = bool(payload.get("leave_date") or (payload.get("start_at") and payload.get("end_at")))
    if not has_date:
        d0 = vn_today.strftime("%d/%m")
        d1 = (vn_today + timedelta(days=1)).strftime("%d/%m")
        d2 = (vn_today + timedelta(days=2)).strftime("%d/%m")
        return (
            "leave_date",
            f"{ack}Bạn dự kiến nghỉ ngày nào ạ? (Có thể nhắn số 1–3 hoặc ngày dd/mm)\n"
            f"1️⃣ Hôm nay ({d0})\n"
            f"2️⃣ Ngày mai ({d1})\n"
            f"3️⃣ Ngày kia ({d2})",
        )

    if not payload.get("day_part"):
        return (
            "day_part",
            f"{ack}Bạn muốn nghỉ buổi nào ạ?\n"
            f"1️⃣ Cả ngày ({s_start}–{s_end})\n"
            f"2️⃣ Buổi sáng ({s_start}–{m_end})\n"
            f"3️⃣ Buổi chiều ({a_start}–{s_end})\n"
            "(Nhắn gọn số 1, 2 hoặc 3 giúp mình nhé)",
        )

    bal_hint = (
        f" (Quỹ Phép năm tháng này còn {prof['al_available']}/{prof['al_total']} ngày)"
        if prof.get("al_available") is not None
        else ""
    )
    return (
        "leave_type_code",
        f"{ack}Bạn chọn loại nghỉ nào ạ?{bal_hint}\n"
        "1️⃣ Nghỉ phép năm (AL — trừ phép, có lương)\n"
        "2️⃣ Nghỉ không lương (UL)\n"
        "3️⃣ Nghỉ ốm hưởng BHXH (SL)\n"
        "4️⃣ Công tác (BT)\n"
        "5️⃣ Việc riêng có lương (PR — cưới/tang)\n"
        "(Nhắn số 1–5 hoặc gõ tên loại nghỉ đều được ạ)",
    )


def _filled_slot_keys(payload: dict[str, Any]) -> set[str]:
    return {k for k in SLOT_PROGRESS_KEYS if payload.get(k)}


def _build_clarify_reply(payload: dict[str, Any] | None) -> str:
    p = payload or {}
    parts_known: list[str] = []
    if p.get("leave_type_code"):
        parts_known.append(LEAVE_TYPE_LABELS_VI.get(p["leave_type_code"], str(p["leave_type_code"])))
    if p.get("leave_date") and not p.get("start_at"):
        parts_known.append(f"ngày {p['leave_date']}")
    if p.get("day_part"):
        parts_known.append(DAY_PART_LABELS_VI.get(p["day_part"], str(p["day_part"])))
    known_note = f"Bot đã ghi nhận: {', '.join(parts_known)}.\n" if parts_known else ""
    return (
        f"{known_note}Để mình lên đơn giúp bạn, bạn cứ trả lời từng câu hỏi ngắn (hoặc nhắn số 1, 2, 3...) là được — không cần nhắn đủ một lúc đâu ạ.\n"
        "Hoặc nếu muốn gõ gọn 1 câu, có thể nhắn kiểu: \"Mai nghỉ sáng phép năm\" hay \"Xin nghỉ ốm ngày 29/11\".\n"
        "(Nếu không muốn tạo đơn nữa, nhắn \"hủy bỏ\" nhé.)"
    )


def _reply_policy_query(db: Session) -> dict[str, Any]:
    s_start = policy_service.get_str(db, "default_shift_start")
    s_end = policy_service.get_str(db, "default_shift_end")
    grace_late = policy_service.get_int(db, "default_grace_late_minutes")
    explain_h = policy_service.get_int(db, "explanation_deadline_hours")
    monthly_al = policy_service.get_float(db, "monthly_leave_days")
    sla_h = policy_service.get_int(db, "approval_sla_work_hours")
    two_lv = policy_service.get_float(db, "two_level_approval_threshold_days")
    bhxh_d = policy_service.get_int(db, "bhxh_reduction_threshold_days")
    return {
        "action": "query_policy",
        "reply_text": (
            f"Quy chế hiện hành của Công ty:\n"
            f"• Ca hành chính: {s_start} – {s_end} (dung sai đi muộn/về sớm: {grace_late} phút)\n"
            f"• Hạn gửi giải trình: trong {explain_h} giờ sau kết thúc ca\n"
            f"• Phép năm: tích lũy {monthly_al} ngày/tháng, duyệt 2 cấp khi từ {two_lv} ngày trở lên\n"
            f"• Hạn duyệt đơn: {sla_h} giờ làm việc; cảnh báo BHXH khi nghỉ ốm/không lương >= {bhxh_d} ngày/tháng."
        ),
    }


def _derive_datetimes_from_leave_date(db: Session, payload: dict[str, Any]) -> None:
    """Nếu đã có leave_date (YYYY-MM-DD) và day_part hợp lệ mà thiếu start_at/end_at -> suy giờ chuẩn theo Quy chế."""
    ldate = payload.get("leave_date")
    dpart = payload.get("day_part")
    if not ldate or not dpart or (payload.get("start_at") and payload.get("end_at")):
        return
    s_start = policy_service.get_str(db, "default_shift_start")
    m_end = policy_service.get_str(db, "default_morning_end")
    a_start = policy_service.get_str(db, "default_afternoon_start")
    s_end = policy_service.get_str(db, "default_shift_end")
    hours_map = {
        "morning": (f"{s_start}:00", f"{m_end}:00", 0.5),
        "afternoon": (f"{a_start}:00", f"{s_end}:00", 0.5),
        "full": (f"{s_start}:00", f"{s_end}:00", 1.0),
    }
    if dpart in hours_map:
        s_t, e_t, d_val = hours_map[dpart]
        payload["start_at"] = f"{ldate}T{s_t}+07:00"
        payload["end_at"] = f"{ldate}T{e_t}+07:00"
        if payload.get("total_days") is None:
            payload["total_days"] = d_val


def _handle_employee_query_or_cancel(
    db: Session,
    *,
    employee_id: uuid.UUID,
    zalo_user_id: str,
    group_id: str,
    msg_id: uuid.UUID,
    raw_text: str,
    now: datetime,
    active_session: BotSession | None = None,
) -> dict[str, Any] | None:
    """Truy vấn quỹ phép, trạng thái đơn, giải thích công (có tham số) & lệnh hủy 2 bước."""
    folded = _fold_vi(raw_text)

    # A. Hỏi quỹ phép / số ngày đã nghỉ trong tháng hiện tại
    if any(
        k in folded
        for k in (
            "con may ngay phep",
            "bao nhieu phep",
            "bao nhieu ngay phep",
            "quy phep",
            "so du phep",
            "da nghi may ngay",
            "nghi may ngay",
            "da nghi bao nhieu",
            "may ngay roi",
            "may ngay phep",
            "con may ngay",
            "da dung may",
            "het phep chua",
            "con phep khong",
        )
    ):
        return _reply_balance_query(db, employee_id, now)

    # A2. Hỏi quy chế công ty (ưu tiên trước câu hỏi cá nhân khi có từ khóa quy chế/quy định/tối đa)
    if any(k in folded for k in ("quy che", "quy dinh", "chinh sach", "gio lam viec", "duoc muon bao nhieu", "di muon toi da")):
        return _reply_policy_query(db)

    # B. Giải thích vì sao đi muộn / vắng / thiếu công
    if any(k in folded for k in ("vi sao", "tai sao", "di muon", "ve som", "kiem tra cong", "giai thich cong", "sao bi tinh")):
        return _reply_attendance_query(db, employee_id)

    # C. Tra cứu trạng thái đơn gần nhất
    if any(k in folded for k in ("trang thai don", "don cua toi", "xem don", "kiem tra don")):
        return _reply_leave_status_query(db, employee_id)

    # C2. Tư vấn cách chấm công Kiosk / quên quét mặt / lỗi khuôn mặt / đổi Zalo
    prof = _get_employee_profile(db, employee_id, now)
    consult_res = _reply_hr_consultation(db, folded, prof)
    if consult_res:
        return consult_res

    # D0. Hỏi làm rõ ("là sao", "hướng dẫn"...) khi đang hỏi dở -> giải thích, không trừ lượt retry
    if folded in CLARIFY_KEYWORDS or any(k in folded for k in ("nghia la sao", "nghia la gi", "la sao")):
        return {
            "action": "clarify_help",
            "reply_text": _build_clarify_reply(active_session.extracted_payload if active_session else None),
        }

    # D1. Hủy phiên soạn đơn đang hỏi dở nếu người dùng muốn dừng
    if active_session and (folded in DRAFT_CANCEL_KEYWORDS or (folded == "huy" and "LR-" not in raw_text.upper())):
        active_session.status = BotSessionStatus.EXPIRED
        db.flush()
        return {"action": "draft_cancelled", "reply_text": "Đã dừng phiên tạo đơn hiện tại. Khi cần xin nghỉ, bạn hãy nhắn lại cho Bot nhé."}

    # D. Hủy đơn qua chat (bước 1: tìm đơn & yêu cầu xác nhận OK)
    if folded.startswith("huy") or "huy don" in folded:
        m_code = re.search(r"LR-[A-Z0-9]+", raw_text.upper())
        cancellable = [LeaveRequestStatus.PENDING_APPROVAL, LeaveRequestStatus.APPROVED, LeaveRequestStatus.PENDING_EMPLOYEE_CONFIRM]
        stmt = (
            select(LeaveRequest, LeaveType)
            .join(LeaveType, LeaveRequest.leave_type_id == LeaveType.id)
            .where(LeaveRequest.employee_id == employee_id, LeaveRequest.status.in_(cancellable))
        )
        if m_code:
            stmt = stmt.where(LeaveRequest.request_code == m_code.group(0))
        row = db.execute(stmt.order_by(LeaveRequest.created_at.desc())).first()
        if not row:
            return {"action": "cancel_not_found", "reply_text": "Không tìm thấy đơn nào còn hiệu lực để hủy."}
        req, lt = row
        cancel_sess = BotSession(
            zalo_user_id=zalo_user_id,
            employee_id=employee_id,
            group_id=group_id,
            status=BotSessionStatus.CONFIRMING,
            retry_count=0,
            extracted_payload={"_cancel_request_id": str(req.id), "_cancel_code": req.request_code},
            last_message_id=msg_id,
            expires_at=now + timedelta(minutes=settings.bot_session_ttl_minutes),
        )
        db.add(cancel_sess)
        db.flush()
        return {
            "action": "ask_cancel_confirmation",
            "session_id": cancel_sess.id,
            "reply_text": f"Bạn xác nhận HỦY đơn {req.request_code} ({lt.name}, {req.total_days} ngày)? Trả lời OK để hủy và hoàn phép tự động.",
        }

    return None


WEEKDAYS_VI = ("Thứ 2", "Thứ 3", "Thứ 4", "Thứ 5", "Thứ 6", "Thứ 7", "CN")


def _format_dt_vn(iso_str: str) -> str:
    try:
        dt = datetime.fromisoformat(iso_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        loc = dt.astimezone(ZoneInfo("Asia/Ho_Chi_Minh"))
        return f"{WEEKDAYS_VI[loc.weekday()]}, {loc.strftime('%d/%m/%Y %H:%M')}"
    except Exception:
        return iso_str


def process_zalo_group_message(
    db: Session,
    *,
    zalo_msg_id: str,
    zalo_user_id: str,
    group_id: str,
    raw_text: str,
    is_bot_tagged: bool,
    llm_extractor: Callable[[str, dict[str, Any]], dict[str, Any]],
    is_group_chat: bool = False,
) -> dict[str, Any]:
    """
    Luồng 3: Chống trùng & lọc -> Nhận diện người gửi -> Rule chào hỏi -> LLM bóc tách ->
    Kiểm tra schema -> Hỏi lại tối đa 3 lần (hết mời form web) -> Nhắc lại xác nhận (KHÔNG nhắc lý do).
    """
    # 1. Chống trùng tin nhắn & chỉ nhận khi tag bot
    existing = db.scalar(select(ZaloInboundMessage).where(ZaloInboundMessage.zalo_msg_id == zalo_msg_id))
    if existing:
        return {"action": "ignored", "reason": "duplicate_message"}
    if not is_bot_tagged:
        return {"action": "ignored", "reason": "bot_not_tagged"}

    msg = ZaloInboundMessage(
        zalo_msg_id=zalo_msg_id,
        group_id=group_id,
        zalo_user_id=zalo_user_id,
        raw_text=raw_text,
        is_bot_tagged=is_bot_tagged,
    )
    db.add(msg)
    db.flush()

    # 2. Nhận diện người gửi: Zalo ID -> Mã NV
    link = db.scalar(
        select(ZaloLink).where(ZaloLink.zalo_user_id == zalo_user_id, ZaloLink.status == ZaloLinkStatus.ACTIVE)
    )
    if not link:
        return {
            "action": "guide_registration",
            "reply_text": "Tài khoản Zalo của bạn chưa được liên kết. Vui lòng lấy mã tại Kiosk rồi nhắn LINK <mã> cho bot.",
        }

    now = datetime.now(timezone.utc)
    session = db.scalar(
        select(BotSession)
        .where(
            BotSession.zalo_user_id == zalo_user_id,
            BotSession.group_id == group_id,
            BotSession.status.in_([BotSessionStatus.COLLECTING, BotSessionStatus.CONFIRMING]),
        )
        .order_by(BotSession.created_at.desc())
    )

    if session:
        exp = session.expires_at if session.expires_at.tzinfo else session.expires_at.replace(tzinfo=timezone.utc)
        if exp < now:
            session.status = BotSessionStatus.EXPIRED
            db.flush()
            session = None  # Tạo phiên mới cho yêu cầu mới thay vì kẹt ở phiên hết hạn

    # Rule chào hỏi / hỏi hướng dẫn tự nhiên theo ngữ cảnh (kể cả 'xin chào', không tốn lượt retry)
    clean_lower = raw_text.strip().lower()
    folded_input = _fold_vi(raw_text)
    if not folded_input or folded_input in GREETING_FOLDED:
        return {
            "action": "greeting",
            "reply_text": _build_greeting_reply(db, link.employee_id, now, session),
        }

    # Nếu đang ở bước chờ xác nhận (CONFIRMING)
    if session and session.status == BotSessionStatus.CONFIRMING:
        payload_cur = dict(session.extracted_payload or {})
        if any(k == clean_lower or f" {k}" in f" {clean_lower}" for k in CONFIRM_KEYWORDS):
            session.status = BotSessionStatus.COMPLETED
            db.flush()
            if payload_cur.get("_cancel_request_id"):
                return {
                    "action": "ready_for_leave_cancel",
                    "session_id": session.id,
                    "employee_id": link.employee_id,
                    "request_id": payload_cur["_cancel_request_id"],
                    "request_code": payload_cur.get("_cancel_code"),
                }
            return {
                "action": "ready_for_leave_creation",
                "session_id": session.id,
                "employee_id": link.employee_id,
                "raw_message_id": msg.id,
                "payload": session.extracted_payload,
            }
        # Người gửi báo sai -> nếu đang hỏi hủy thì hủy phiên hỏi, còn lại sửa lại (tính vào 3 lần)
        if payload_cur.get("_cancel_request_id"):
            session.status = BotSessionStatus.EXPIRED
            db.flush()
            return {"action": "cancel_aborted", "reply_text": f"Đã giữ nguyên đơn {payload_cur.get('_cancel_code')}, không hủy."}
        max_retries = policy_service.get_int(db, "bot_max_retries")
        session.retry_count += 1
        if session.retry_count >= max_retries:
            session.status = BotSessionStatus.FALLBACK_WEB
            db.flush()
            return {
                "action": "fallback_web",
                "session_id": session.id,
                "reply_text": f"Đã quá {max_retries} lần điều chỉnh. Mời bạn gửi đơn trực tiếp trên form web.",
            }
        session.status = BotSessionStatus.COLLECTING

    # Xử lý câu hỏi tra cứu / tư vấn / hủy đơn / giải thích trực tiếp (không tốn lượt retry LLM)
    query_res = _handle_employee_query_or_cancel(
        db,
        employee_id=link.employee_id,
        zalo_user_id=zalo_user_id,
        group_id=group_id,
        msg_id=msg.id,
        raw_text=raw_text,
        now=now,
        active_session=session,
    )
    if query_res:
        return query_res

    session_ttl = policy_service.get_int(db, "bot_session_ttl_minutes")
    max_retries = policy_service.get_int(db, "bot_max_retries")
    created_new_session = session is None
    if not session:
        session = BotSession(
            zalo_user_id=zalo_user_id,
            employee_id=link.employee_id,
            group_id=group_id,
            status=BotSessionStatus.COLLECTING,
            retry_count=0,
            extracted_payload={},
            last_message_id=msg.id,
            expires_at=now + timedelta(minutes=session_ttl),
        )
        db.add(session)
        db.flush()

    session.last_message_id = msg.id
    session.expires_at = now + timedelta(minutes=session_ttl)

    # 3. Thử bắt nhanh phím chọn 1/2/3/4 (khi bot đang hỏi từng bước), nếu không thì gọi LLM bóc tách
    prev_payload = dict(session.extracted_payload or {})
    quick_merged = None if created_new_session else _try_apply_quick_reply(db, raw_text, prev_payload, now)
    if quick_merged is not None:
        merged_payload = quick_merged
    else:
        try:
            merged_payload = llm_extractor(raw_text, prev_payload)
        except Exception:
            session.status = BotSessionStatus.FALLBACK_WEB
            db.flush()
            return {
                "action": "fallback_web",
                "session_id": session.id,
                "reply_text": "Hiện bot hơi bận khi đọc tin nhắn này. Bạn gửi đơn nhanh trên form web giúp mình nhé!",
            }

    # Nếu LLM phân loại đây là câu hỏi tra cứu / tư vấn / tán gẫu / thắc mắc / hủy phiên -> không tính retry!
    detected_intent = merged_payload.get("intent") or "create_leave"
    if detected_intent in (
        "query_balance",
        "query_attendance",
        "query_leave_status",
        "query_policy",
        "hr_consultation",
        "smalltalk",
        "clarify_help",
        "cancel_draft",
    ):
        if created_new_session or detected_intent == "cancel_draft":
            session.status = BotSessionStatus.EXPIRED
        else:
            session.extracted_payload = prev_payload
        db.flush()
        if detected_intent == "query_balance":
            return _reply_balance_query(db, link.employee_id, now)
        if detected_intent == "query_attendance":
            return _reply_attendance_query(db, link.employee_id)
        if detected_intent == "query_leave_status":
            return _reply_leave_status_query(db, link.employee_id)
        if detected_intent == "query_policy":
            return _reply_policy_query(db)
        if detected_intent in ("hr_consultation", "smalltalk"):
            ai_reply = (merged_payload.get("assistant_reply") or "").strip()
            if ai_reply:
                return {"action": detected_intent, "reply_text": ai_reply}
            return {
                "action": detected_intent,
                "reply_text": _build_greeting_reply(db, link.employee_id, now, None if created_new_session else session),
            }
        if detected_intent == "cancel_draft":
            return {"action": "draft_cancelled", "reply_text": "Dạ mình đã dừng phiên tạo đơn hiện tại. Khi nào cần hỗ trợ cứ nhắn lại nhé!"}
        return {"action": "clarify_help", "reply_text": _build_clarify_reply(prev_payload)}

    # Suy diễn start_at / end_at nếu đã có đủ leave_date + day_part
    _derive_datetimes_from_leave_date(db, merged_payload)

    # Lưu lại các tin nhắn gốc trong phiên để HR/Cấp trên đối chứng (thay vì chỉ lưu chữ "OK")
    history_texts = list(prev_payload.get("_raw_texts") or [])
    if raw_text.strip():
        history_texts.append(raw_text.strip())
    merged_payload["_raw_texts"] = history_texts

    has_leave_date = bool(merged_payload.get("leave_date"))
    missing = [
        f
        for f in REQUIRED_LEAVE_FIELDS
        if not merged_payload.get(f) and not (has_leave_date and f in ("start_at", "end_at"))
    ]

    # 4. Thiếu trường -> Hỏi 1 câu tự nhiên kèm phím 1/2/3; chỉ fallback web khi người dùng không bổ sung được thêm gì
    if missing:
        prev_slots = _filled_slot_keys(prev_payload)
        new_slots = _filled_slot_keys(merged_payload)
        made_progress = bool(new_slots - prev_slots)
        session.retry_count += 1
        if (not made_progress and session.retry_count >= max_retries) or session.retry_count >= max_retries + 3:
            session.status = BotSessionStatus.FALLBACK_WEB
            db.flush()
            return {
                "action": "fallback_web",
                "session_id": session.id,
                "reply_text": "Thông tin vẫn chưa khớp để tạo đơn qua chat. Bạn dùng nhanh form web giúp mình nhé!",
            }
        prof = _get_employee_profile(db, link.employee_id, now)
        next_slot, prompt_text = _build_natural_slot_prompt(db, merged_payload, prof, now)
        merged_payload["_awaiting_slot"] = next_slot
        session.extracted_payload = merged_payload
        db.flush()
        return {
            "action": "ask_clarification",
            "session_id": session.id,
            "missing_fields": missing,
            "awaiting_slot": next_slot,
            "retry_count": session.retry_count,
            "reply_text": prompt_text,
        }

    merged_payload.pop("_awaiting_slot", None)
    session.extracted_payload = merged_payload

    # 5. Đủ trường -> Nhắc lại để xác nhận (KHÔNG nhắc lý do nhạy cảm công khai!)
    session.status = BotSessionStatus.CONFIRMING
    db.flush()
    ltype_label = LEAVE_TYPE_LABELS_VI.get(merged_payload["leave_type_code"], merged_payload["leave_type_code"])
    part_label = DAY_PART_LABELS_VI.get(merged_payload["day_part"], merged_payload["day_part"])
    start_vn = _format_dt_vn(str(merged_payload["start_at"]))
    end_vn = _format_dt_vn(str(merged_payload["end_at"]))
    try:
        from app.services.leave_service import count_working_days

        wdays = count_working_days(
            db,
            datetime.fromisoformat(str(merged_payload["start_at"])),
            datetime.fromisoformat(str(merged_payload["end_at"])),
        )
        days_note = f" · tính {wdays} ngày công" if wdays > 0 else ""
    except Exception:
        days_note = ""
    group_tip = "\n(Gợi ý: bạn có thể nhắn riêng 1-1 cho Bot để bảo mật lý do.)" if is_group_chat else ""
    confirm_how = (
        'Vui lòng Trả lời (Reply) tin nhắn này với "OK" hoặc tag Bot kèm "OK" để gửi đơn.'
        if is_group_chat
        else '👉 Nhắn "OK" để mình gửi đơn lên quản lý duyệt ngay nhé (hoặc nhắn "hủy bỏ" nếu muốn chỉnh lại).'
    )
    summary = (
        f"Dạ mình đã chốt đủ thông tin: {ltype_label} · {part_label} "
        f"({start_vn} → {end_vn}{days_note}).\n"
        f"{confirm_how}{group_tip}"
    )
    return {
        "action": "ask_confirmation",
        "session_id": session.id,
        "reply_text": summary,
    }
