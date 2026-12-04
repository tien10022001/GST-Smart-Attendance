from datetime import datetime, timezone
from decimal import Decimal
import inspect
import re
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.enums import DayPart, LeaveRequestStatus, RequestSource
from app.models import Employee
from app.services import leave_service, onboarding_service
from app.services.llm_service import extract_leave_intent_with_gemini
from app.services.onboarding_service import DomainError
from app.services.zalo_bot_service import process_zalo_group_message
from app.services.zalo_client import send_zalo_reply, verify_zalo_bot_secret, verify_zalo_oa_signature

router = APIRouter()


class ZaloWebhookPayload(BaseModel):
    zalo_msg_id: str
    zalo_user_id: str
    group_id: str | None = None
    raw_text: str
    is_bot_tagged: bool = True
    zalo_display_name: str | None = None
    is_group_chat: bool = False


def _normalize_zalo_event(raw_json: dict) -> ZaloWebhookPayload | None:
    """Chuyển đổi payload từ Zalo Bot Platform (bot-api.zaloplatforms.com), Zalo OA v3, hoặc JSON chuẩn."""
    if "zalo_msg_id" in raw_json:
        return ZaloWebhookPayload(**raw_json)

    msg = raw_json.get("message") or raw_json.get("result", {}).get("message")
    if isinstance(msg, dict) and ("chat" in msg or "from" in msg):
        sender = msg.get("from", {})
        if sender.get("is_bot"):
            return None
        event_name = raw_json.get("event_name", "message.text.received")
        if event_name != "message.text.received" or not msg.get("text"):
            return None
        chat = msg.get("chat", {})
        chat_id = str(chat.get("id", "")) if chat.get("id") else None
        chat_type = str(chat.get("chat_type", "PRIVATE")).upper()
        return ZaloWebhookPayload(
            zalo_msg_id=str(msg.get("message_id") or uuid.uuid4()),
            zalo_user_id=str(sender.get("id", "")),
            zalo_display_name=sender.get("display_name") or sender.get("name"),
            group_id=chat_id,
            raw_text=msg["text"],
            is_bot_tagged=True,
            is_group_chat=(chat_type == "GROUP"),
        )

    sender = raw_json.get("sender", {})
    recipient = raw_json.get("recipient", {})
    oa_msg = raw_json.get("message", {})
    text = oa_msg.get("text", "")
    if not sender.get("id") or not text:
        return None
    bot_tag = settings.zalo_bot_name.lower() in text.lower() or raw_json.get("event_name") == "user_send_text"
    return ZaloWebhookPayload(
        zalo_msg_id=str(oa_msg.get("msg_id") or raw_json.get("msg_id") or uuid.uuid4()),
        zalo_user_id=str(sender.get("id", "")),
        group_id=str(recipient.get("group_id")) if recipient.get("group_id") else None,
        raw_text=text,
        is_bot_tagged=bot_tag,
        is_group_chat=bool(recipient.get("group_id")),
    )


def _strip_bot_mention(text: str) -> str:
    cleaned = text.strip()
    if settings.zalo_bot_name:
        pattern = re.compile(re.escape(settings.zalo_bot_name.strip()), re.IGNORECASE)
        cleaned = pattern.sub("", cleaned, count=1).strip(" ,:-")
    return cleaned


def _resolve_target_employee(db: Session, requester_id: uuid.UUID, target_name: str | None) -> uuid.UUID:
    if not target_name:
        return requester_id
    emps = db.scalars(select(Employee).where(Employee.full_name.ilike(f"%{target_name.strip()}%"))).all()
    if len(emps) == 1:
        return emps[0].id
    return requester_id


def _infer_total_days(payload: dict) -> Decimal:
    if payload.get("total_days") is not None:
        return Decimal(str(payload["total_days"]))
    part = payload.get("day_part", "full")
    if part in ("morning", "afternoon"):
        return Decimal("0.5")
    return Decimal("1.0")


@router.post("/webhook")
async def zalo_webhook(request: Request, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    """
    Webhook thật cho Zalo Bot Platform (bot-api.zaloplatforms.com) & Zalo OA v3 + Gemini AI.
    """
    raw_body = await request.body()

    if settings.zalo_bot_mode == "bot_platform":
        bot_secret = request.headers.get("X-Bot-Api-Secret-Token")
        if not verify_zalo_bot_secret(bot_secret):
            raise HTTPException(status_code=403, detail="Invalid X-Bot-Api-Secret-Token")

    try:
        raw_json = await request.json() if raw_body else {}
    except Exception:
        return {"ok": True, "status": "webhook_verified"}

    if settings.zalo_bot_mode == "oa":
        sig = request.headers.get("X-ZEvent-Signature")
        ts = str(raw_json.get("timestamp", "")) if isinstance(raw_json, dict) else None
        if not verify_zalo_oa_signature(raw_body, ts, sig):
            raise HTTPException(status_code=401, detail="Invalid Zalo OA webhook signature")

    body = _normalize_zalo_event(raw_json if isinstance(raw_json, dict) else {})
    if body is None:
        return {"ok": True, "action": "ignored"}

    reply_target = body.group_id or body.zalo_user_id

    # Nhánh liên kết tài khoản Zalo bằng mã 1 lần (Luồng 1)
    m_link = re.search(r"(?:^|\s)(?:link|lk)\s+([A-Za-z0-9_-]{6,32})(?:\s|$)", body.raw_text.strip(), re.IGNORECASE)
    if m_link:
        raw_token = m_link.group(1)
        try:
            link = onboarding_service.submit_zalo_link_token(
                db,
                raw_token=raw_token,
                zalo_user_id=body.zalo_user_id,
                zalo_display_name=body.zalo_display_name,
            )
            db.commit()
            reply = "Đã ghi nhận yêu cầu liên kết Zalo. Vui lòng chờ HR duyệt để hoàn tất."
            zalo_delivery = send_zalo_reply(target_id=reply_target, text=reply, is_group=body.is_group_chat)
            return {"action": "zalo_link_pending_hr", "link_id": link.id, "reply_text": reply, "zalo_delivery": zalo_delivery}
        except DomainError as exc:
            reply = str(exc)
            zalo_delivery = send_zalo_reply(target_id=reply_target, text=reply, is_group=body.is_group_chat)
            return {"action": "zalo_link_error", "reply_text": reply, "zalo_delivery": zalo_delivery}

    clean_text = _strip_bot_mention(body.raw_text)

    from app.services.zalo_bot_service import _get_employee_profile
    from app.models.org import ZaloLink
    from app.core.enums import ZaloLinkStatus

    active_link = db.scalar(
        select(ZaloLink).where(ZaloLink.zalo_user_id == body.zalo_user_id, ZaloLink.status == ZaloLinkStatus.ACTIVE)
    )
    emp_ctx = (
        _get_employee_profile(db, active_link.employee_id, datetime.now(timezone.utc))
        if active_link
        else None
    )

    def _run_llm(text: str, prev: dict) -> dict:
        fn = extract_leave_intent_with_gemini
        params = inspect.signature(fn).parameters
        kw = {}
        if "db" in params:
            kw["db"] = db
        if "employee_context" in params and emp_ctx:
            kw["employee_context"] = emp_ctx
        return fn(text, prev, **kw)

    # Nhánh xin nghỉ & tư vấn tự nhiên bằng ngôn ngữ tự nhiên với Gemini LLM thật (Luồng 3 -> 4)
    result = process_zalo_group_message(
        db,
        zalo_msg_id=body.zalo_msg_id,
        zalo_user_id=body.zalo_user_id,
        group_id=body.group_id or "direct",
        raw_text=clean_text,
        is_bot_tagged=body.is_bot_tagged,
        llm_extractor=_run_llm,
        is_group_chat=body.is_group_chat,
    )

    if result.get("action") == "ready_for_leave_creation":
        payload = result["payload"]
        requester_id = result["employee_id"]
        target_emp_id = _resolve_target_employee(db, requester_id, payload.get("target_employee_name"))
        raw_texts = payload.get("_raw_texts") or []
        original_message = " | ".join(raw_texts) if raw_texts else body.raw_text
        try:
            req = leave_service.create_leave_request(
                db,
                source=RequestSource.ZALO_BOT,
                requester_id=requester_id,
                employee_id=target_emp_id,
                leave_type_code=payload["leave_type_code"],
                start_at=datetime.fromisoformat(payload["start_at"]),
                end_at=datetime.fromisoformat(payload["end_at"]),
                day_part=DayPart(payload["day_part"]),
                total_days=_infer_total_days(payload),
                reason=payload.get("reason"),
                raw_message_id=result["raw_message_id"],
                raw_message_text=original_message,
                llm_extracted_json=payload,
                is_urgent=bool(payload.get("is_urgent", False)),
            )
            result["leave_request"] = {
                "id": str(req.id),
                "request_code": req.request_code,
                "status": req.status.value,
            }
            if req.status == LeaveRequestStatus.PENDING_UNPAID_CONFIRM:
                result["reply_text"] = (
                    f"Đơn {req.request_code} vượt số dư quỹ phép tháng. "
                    f"Vui lòng vào Web Portal ({settings.web_portal_base_url}) xác nhận chuyển phần dư sang nghỉ không lương."
                )
            elif req.status == LeaveRequestStatus.PENDING_EMPLOYEE_CONFIRM:
                result["reply_text"] = (
                    f"Đã tạo yêu cầu gửi hộ {req.request_code}. Đang chờ người nghỉ xác nhận."
                )
            else:
                result["reply_text"] = (
                    f"✅ Đã tạo đơn {req.request_code} thành công và chuyển sang hệ thống HR & Cấp trên chờ duyệt!"
                )
        except DomainError as exc:
            result["action"] = "leave_creation_rejected"
            result["reply_text"] = f"⚠️ Không thể tạo đơn: {exc}"
    elif result.get("action") == "ready_for_leave_cancel":
        try:
            cancelled = leave_service.cancel_leave_request(
                db,
                request_id=uuid.UUID(result["request_id"]),
                actor_id=result["employee_id"],
                reason="Hủy qua Zalo Bot",
            )
            result["reply_text"] = f"✅ Đã hủy đơn {cancelled.request_code} và hoàn quỹ phép tự động."
        except DomainError as exc:
            result["action"] = "leave_cancel_rejected"
            result["reply_text"] = f"⚠️ Không thể hủy đơn: {exc}"
    elif result.get("action") == "fallback_web":
        result["reply_text"] = (
            f"{result.get('reply_text', '')} Link form web: {settings.web_portal_base_url}/"
        ).strip()

    db.commit()

    reply_text = result.get("reply_text")
    if reply_text:
        is_live_platform = isinstance(raw_json, dict) and ("message" in raw_json or "result" in raw_json)
        if is_live_platform:
            background_tasks.add_task(send_zalo_reply, target_id=reply_target, text=reply_text, is_group=body.is_group_chat)
            result["zalo_delivery"] = {"queued": True}
        else:
            result["zalo_delivery"] = send_zalo_reply(target_id=reply_target, text=reply_text, is_group=body.is_group_chat)
    return result
