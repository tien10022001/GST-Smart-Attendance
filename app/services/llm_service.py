import json
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from app.core.config import settings

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


class LeaveIntentSchema(BaseModel):
    """Schema JSON bắt buộc khi Gemini LLM bóc tách tin nhắn xin nghỉ phép trên Zalo."""

    leave_type_code: str | None = Field(
        default=None,
        description="Mã loại nghỉ: 'AL' (nghỉ phép năm), 'UL' (không lương), 'SL' (nghỉ ốm), 'BT' (công tác), 'COMP' (nghỉ bù). Để null nếu không rõ.",
    )
    target_employee_name: str | None = Field(
        default=None,
        description="Tên đồng nghiệp nếu người nhắn đang xin nghỉ hộ người khác; để null nếu tự xin cho bản thân.",
    )
    start_at: str | None = Field(
        default=None,
        description="Thời điểm bắt đầu nghỉ định dạng ISO-8601 có múi giờ +07:00 (VD: 2026-11-28T08:00:00+07:00). Để null nếu thiếu ngày hoặc thiếu buổi.",
    )
    end_at: str | None = Field(
        default=None,
        description="Thời điểm kết thúc nghỉ định dạng ISO-8601 có múi giờ +07:00 (VD: 2026-11-28T12:00:00+07:00). Để null nếu thiếu ngày hoặc thiếu buổi.",
    )
    day_part: str | None = Field(
        default=None,
        description="'full' (cả ngày), 'morning' (buổi sáng 08:00-12:00), 'afternoon' (buổi chiều 13:30-17:00), 'custom_hours' (giờ cụ thể). Để null nếu không rõ.",
    )
    total_days: float | None = Field(
        default=None,
        description="Số ngày nghỉ (VD: 0.5 cho nửa ngày, 1.0 cho 1 ngày, 2.0 cho 2 ngày).",
    )
    reason: str | None = Field(default=None, description="Lý do xin nghỉ trích từ tin nhắn.")
    is_urgent: bool = Field(default=False, description="True nếu tin nhắn mang tính khẩn cấp / đột xuất.")


def extract_leave_intent_with_gemini(raw_text: str, current_payload: dict) -> dict:
    """
    Gọi Google Gemini API thật (Structured Output) để bóc tách ý định tiếng Việt.
    Kết hợp với dữ liệu đã thu thập từ các lượt hỏi trước trong bot_sessions.
    """
    if not settings.gemini_api_key.strip():
        raise RuntimeError("Chưa cấu hình GEMINI_API_KEY trong file .env.")

    now_vn = datetime.now(VN_TZ)
    system_prompt = (
        "Bạn là trợ lý AI bóc tách đơn xin nghỉ phép/công tác từ tin nhắn tiếng Việt trong nhóm Zalo công ty.\n"
        f"Thời gian hiện tại (giờ Việt Nam): {now_vn.isoformat()} (Thứ {now_vn.weekday() + 2}, ngày {now_vn.strftime('%d/%m/%Y')}).\n"
        "Quy ước giờ làm việc mặc định: Buổi sáng 08:00-12:00 (0.5 ngày), Buổi chiều 13:30-17:00 (0.5 ngày), Cả ngày 08:00-17:00 (1.0 ngày).\n"
        "KHÔNG ĐƯỢC tự đoán hoặc bịa ngày/buổi nếu nhân viên không nói rõ; trường nào thiếu hãy trả về null.\n"
        "Hãy gộp thông tin đã có từ các lượt trước (nếu có) với tin nhắn mới nhất."
    )
    user_prompt = (
        f"Dữ liệu đã có từ lượt trước: {json.dumps(current_payload or {}, ensure_ascii=False)}\n"
        f"Tin nhắn mới từ nhân viên: {raw_text}"
    )

    client = genai.Client(
        api_key=settings.gemini_api_key.strip(),
        http_options=types.HttpOptions(api_version="v1beta"),
    )
    response = client.models.generate_content(
        model=settings.gemini_model,
        contents=user_prompt,
        config=types.GenerateContentConfig(
            system_instruction=system_prompt,
            response_mime_type="application/json",
            response_schema=LeaveIntentSchema,
            temperature=0.1,
        ),
    )

    parsed = json.loads(response.text)
    merged = dict(current_payload or {})
    for k, v in parsed.items():
        if v is not None:
            merged[k] = v
    return merged
