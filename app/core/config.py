from decimal import Decimal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Cấu hình hệ thống chấm công thông minh, CV thật, Gemini AI thật & Zalo Bot thật."""

    app_name: str = "GST Smart Attendance"
    app_env: str = "dev"
    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/gst_attendance"
    auth_secret_key: str = ""
    auth_token_expire_minutes: int = 480
    kiosk_idle_timeout_seconds: int = 60
    portal_idle_timeout_seconds: int = 900

    scan_dedup_minutes: int = 3
    stranger_retention_days: int = 30
    zalo_token_ttl_minutes: int = 5
    bot_session_ttl_minutes: int = 15
    bot_max_retries: int = 3
    explanation_deadline_hours: int = 24
    approval_sla_work_hours: int = 8
    max_approval_reminders: int = 2
    monthly_leave_days: Decimal = Decimal("1.00")
    allow_leave_carryover: bool = True

    # CV thật
    face_encryption_key: str = ""
    cv_models_dir: str = "models_cv"
    face_match_threshold: float = 0.40
    face_margin_threshold: float = 0.08
    liveness_threshold: float = 0.55
    stranger_snapshot_dir: str = "storage/strangers"

    # Gemini AI thật
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"

    # Zalo Bot / OA thật
    zalo_bot_mode: str = "bot_platform"  # 'bot_platform' (bot-api.zaloplatforms.com) hoặc 'oa' (Zalo Official Account v3)
    zalo_app_id: str = ""
    zalo_oa_secret_key: str = ""
    zalo_oa_access_token: str = ""
    zalo_bot_token: str = ""
    zalo_bot_secret_token: str = ""
    zalo_bot_name: str = "@Bot"
    web_portal_base_url: str = "http://127.0.0.1:8000"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


settings = Settings()
