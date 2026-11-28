import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.enums import BotSessionStatus, ZaloLinkStatus
from app.models.leave import BotSession, ZaloInboundMessage
from app.models.org import ZaloLink

REQUIRED_LEAVE_FIELDS = ("leave_type_code", "start_at", "end_at", "day_part")

FIELD_LABELS_VI = {
    "leave_type_code": "Loại nghỉ (phép năm, nghỉ ốm, công tác, không lương)",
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
    "SL": "Nghỉ ốm",
    "BT": "Công tác",
    "COMP": "Nghỉ bù",
    "OTHER": "Nghỉ khác",
}

GREETING_KEYWORDS = {"hi", "hello", "chào", "chào bot", "alo", "help", "hướng dẫn", "menu", "?"}
CONFIRM_KEYWORDS = ("đúng", "ok", "xác nhận", "chốt", "đồng ý", "chuẩn", "yes", "vâng", "ừ")


def _format_dt_vn(iso_str: str) -> str:
    try:
        dt = datetime.fromisoformat(iso_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(ZoneInfo("Asia/Ho_Chi_Minh")).strftime("%d/%m/%Y %H:%M")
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

    # Rule chào hỏi / chưa nhập yêu cầu (không làm tốn lượt retry)
    clean_lower = raw_text.strip().lower()
    if not clean_lower or clean_lower in GREETING_KEYWORDS:
        return {
            "action": "greeting",
            "reply_text": (
                "Chào bạn! Để xin nghỉ phép, hãy nhắn tự nhiên theo mẫu:\n"
                "• \"Mai em xin nghỉ buổi sáng đi khám bệnh\"\n"
                "• \"Xin nghỉ phép cả ngày 30/11 việc gia đình\""
            ),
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

    if not session:
        session = BotSession(
            zalo_user_id=zalo_user_id,
            employee_id=link.employee_id,
            group_id=group_id,
            status=BotSessionStatus.COLLECTING,
            retry_count=0,
            extracted_payload={},
            last_message_id=msg.id,
            expires_at=now + timedelta(minutes=settings.bot_session_ttl_minutes),
        )
        db.add(session)
        db.flush()

    session.last_message_id = msg.id
    session.expires_at = now + timedelta(minutes=settings.bot_session_ttl_minutes)

    # Nếu đang ở bước chờ xác nhận (CONFIRMING)
    if session.status == BotSessionStatus.CONFIRMING:
        if any(k == clean_lower or f" {k}" in f" {clean_lower}" for k in CONFIRM_KEYWORDS):
            session.status = BotSessionStatus.COMPLETED
            db.flush()
            return {
                "action": "ready_for_leave_creation",
                "session_id": session.id,
                "employee_id": link.employee_id,
                "raw_message_id": msg.id,
                "payload": session.extracted_payload,
            }
        # Người gửi báo sai -> sửa lại (tính vào giới hạn 3 lần)
        session.retry_count += 1
        if session.retry_count >= settings.bot_max_retries:
            session.status = BotSessionStatus.FALLBACK_WEB
            db.flush()
            return {
                "action": "fallback_web",
                "session_id": session.id,
                "reply_text": "Đã quá 3 lần điều chỉnh. Mời bạn gửi đơn trực tiếp trên form web.",
            }
        session.status = BotSessionStatus.COLLECTING

    # 3. LLM bóc tách ý định
    try:
        merged_payload = llm_extractor(raw_text, dict(session.extracted_payload or {}))
    except Exception:
        session.status = BotSessionStatus.FALLBACK_WEB
        db.flush()
        return {
            "action": "fallback_web",
            "session_id": session.id,
            "reply_text": "Bot đang gặp sự cố đọc tin nhắn. Mời bạn gửi đơn trên form web.",
        }

    # Lưu lại các tin nhắn gốc trong phiên để HR/Cấp trên đối chứng (thay vì chỉ lưu chữ "OK")
    history_texts = list((session.extracted_payload or {}).get("_raw_texts") or [])
    if raw_text.strip():
        history_texts.append(raw_text.strip())
    merged_payload["_raw_texts"] = history_texts

    session.extracted_payload = merged_payload
    missing = [f for f in REQUIRED_LEAVE_FIELDS if not merged_payload.get(f)]

    # 4. Kiểm tra đầu ra: thiếu -> hỏi lại tối đa 3 lần bằng tiếng Việt dễ hiểu
    if missing:
        session.retry_count += 1
        if session.retry_count >= settings.bot_max_retries:
            session.status = BotSessionStatus.FALLBACK_WEB
            db.flush()
            return {
                "action": "fallback_web",
                "session_id": session.id,
                "reply_text": "Thông tin vẫn chưa đủ sau 3 lần hỏi. Mời bạn dùng form web.",
            }
        missing_vi: list[str] = []
        for f in missing:
            label = FIELD_LABELS_VI.get(f, f)
            if f in ("start_at", "end_at") and "Ngày/giờ bắt đầu nghỉ" in missing_vi:
                continue
            missing_vi.append(label)
        db.flush()
        return {
            "action": "ask_clarification",
            "session_id": session.id,
            "missing_fields": missing,
            "retry_count": session.retry_count,
            "reply_text": f"Bạn bổ sung giúp bot thông tin còn thiếu ({session.retry_count}/{settings.bot_max_retries}): {', '.join(missing_vi)}.",
        }

    # 5. Đủ trường -> Nhắc lại để xác nhận (KHÔNG nhắc lý do nhạy cảm công khai!)
    session.status = BotSessionStatus.CONFIRMING
    db.flush()
    ltype_label = LEAVE_TYPE_LABELS_VI.get(merged_payload["leave_type_code"], merged_payload["leave_type_code"])
    part_label = DAY_PART_LABELS_VI.get(merged_payload["day_part"], merged_payload["day_part"])
    start_vn = _format_dt_vn(str(merged_payload["start_at"]))
    end_vn = _format_dt_vn(str(merged_payload["end_at"]))
    summary = (
        f"Đã ghi nhận: {ltype_label} · {part_label} "
        f"({start_vn} → {end_vn}).\n"
        f"Vui lòng Trả lời (Reply) tin nhắn này với \"OK\", hoặc nhắn \"@Bot AI cham cong OK\" để gửi đơn."
    )
    return {
        "action": "ask_confirmation",
        "session_id": session.id,
        "reply_text": summary,
    }
