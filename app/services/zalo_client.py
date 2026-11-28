import hashlib
import hmac
import logging
from typing import Any

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)
ZALO_BOT_API_BASE = "https://bot-api.zaloplatforms.com"


def verify_zalo_bot_secret(secret_header: str | None) -> bool:
    """Xác thực header X-Bot-Api-Secret-Token theo spec bot.zaloplatforms.com."""
    expected = settings.zalo_bot_secret_token.strip()
    if not expected:
        return True
    if not secret_header:
        return False
    return hmac.compare_digest(secret_header.strip(), expected)


def verify_zalo_oa_signature(raw_body: bytes, timestamp: str | None, signature_header: str | None) -> bool:
    """
    Xác thực chữ ký webhook X-ZEvent-Signature từ Zalo Official Account:
    mac = "mac=" + sha256(app_id + data + timeStamp + OA_Secret_Key)
    """
    secret = settings.zalo_oa_secret_key.strip()
    if not secret:
        return True
    if not signature_header or not timestamp:
        return False

    raw_str = raw_body.decode("utf-8")
    payload = f"{settings.zalo_app_id}{raw_str}{timestamp}{secret}"
    expected_mac = "mac=" + hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return signature_header.strip().lower() == expected_mac.lower()


def set_zalo_bot_webhook(*, bot_token: str, webhook_url: str, secret_token: str) -> dict[str, Any]:
    """Đăng ký Webhook URL cho Zalo Bot qua API chính thức setWebhook."""
    url = f"{ZALO_BOT_API_BASE}/bot{bot_token}/setWebhook"
    res = httpx.post(
        url,
        json={"url": webhook_url, "secret_token": secret_token},
        timeout=15.0,
    )
    return {"status_code": res.status_code, "data": res.json()}


def send_zalo_reply(*, target_id: str, text: str, is_group: bool = False) -> dict[str, Any]:
    """
    Gửi tin nhắn thật ra Zalo:
    - mode='bot_platform': https://bot-api.zaloplatforms.com/bot<BOT_TOKEN>/sendMessage
    - mode='oa': Zalo OA API v3 (message/cs hoặc group/message)
    """
    if settings.zalo_bot_mode == "bot_platform":
        token = settings.zalo_bot_token.strip()
        if not token:
            return {"sent": False, "reason": "ZALO_BOT_TOKEN not configured"}
        url = f"{ZALO_BOT_API_BASE}/bot{token}/sendMessage"
        res = httpx.post(url, json={"chat_id": target_id, "text": text[:2000]}, timeout=10.0)
        try:
            resp_json = res.json()
        except Exception:
            resp_json = {"raw": res.text}
        return {"sent": res.is_success and bool(resp_json.get("ok")), "status_code": res.status_code, "response": resp_json}

    access_token = settings.zalo_oa_access_token.strip()
    if not access_token:
        return {"sent": False, "reason": "ZALO_OA_ACCESS_TOKEN not configured"}

    endpoint = (
        "https://openapi.zalo.me/v3.0/oa/group/message"
        if is_group
        else "https://openapi.zalo.me/v3.0/oa/message/cs"
    )
    recipient_key = "group_id" if is_group else "user_id"
    body = {
        "recipient": {recipient_key: target_id},
        "message": {"text": text},
    }
    res = httpx.post(
        endpoint,
        headers={"access_token": access_token, "Content-Type": "application/json"},
        json=body,
        timeout=10.0,
    )
    if not res.is_success:
        logger.warning("Zalo OA API error: %s %s", res.status_code, res.text)
    return {"sent": res.is_success, "status_code": res.status_code, "body": res.text}
