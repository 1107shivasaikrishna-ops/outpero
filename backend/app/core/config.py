from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(ROOT_DIR / ".env"), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # App & Security
    app_name: str = "AI Caller App"
    environment: Literal["development", "staging", "production", "test"] = "development"
    log_level: str = "INFO"
    secret_key: str = Field(default="dev-only-change-me-in-production-32-chars!!")
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7
    cors_origins: str = "http://localhost:5173,http://localhost:3000"

    # Initial admin seed
    admin_email: str = "admin@yourbusiness.com"
    admin_password: str = "ChangeMeNow!123"
    admin_name: str = "Business Admin"

    # Database
    database_url: str = "postgresql+asyncpg://aicaller:aicaller_dev_pass@localhost:5432/aicaller"

    # Business Ground Truth
    business_name: str = "Your Business Name"
    business_timezone: str = "Asia/Kolkata"
    business_hours_mon: str = "09:30-18:30"
    business_hours_tue: str = "09:30-18:30"
    business_hours_wed: str = "09:30-18:30"
    business_hours_thu: str = "09:30-18:30"
    business_hours_fri: str = "09:30-18:30"
    business_hours_sat: str = "10:00-14:00"
    business_hours_sun: str = ""
    business_lunch_break: str = "13:00-14:00"
    booking_window_days: int = 14
    default_slot_minutes: int = 30
    min_notice_minutes: int = 60

    # Handover & India DPDP Compliance
    human_handover_phone: str = "+919876543210"
    record_call_audio: bool = False
    data_retention_days: int = 90
    disclosure_recording_enabled: bool = True

    # Voice (Sarvam AI)
    sarvam_api_key: str = ""
    sarvam_stt_model: str = "saaras:v4"
    sarvam_tts_model: str = "bulbul:v4-flash"
    sarvam_tts_voice_en: str = "aparna_en_edtech"
    sarvam_tts_voice_hi: str = "aparna_hi_customer"
    sarvam_tts_voice_te: str = "aparna_en_edtech"

    # LLM Provider (sarvam | groq | openai_compat)
    llm_provider: Literal["sarvam", "groq", "openai_compat"] = "sarvam"
    llm_model: str = "sarvam-105b-conversations"
    llm_base_url: str = "https://api.sarvam.ai/v1"
    llm_api_key: str = ""
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"

    # Google Calendar
    google_calendar_provider: Literal["google", "mock"] = "mock"
    google_calendar_id: str = "primary"
    google_service_account_file: str = ""
    google_service_account_json: str = ""
    google_client_id: str = ""
    google_client_secret: str = ""
    google_refresh_token: str = ""

    # Email
    email_provider: Literal["resend", "gmail", "mock"] = "mock"
    email_from: str = "bookings@yourdomain.com"
    email_reply_to: str = ""
    resend_api_key: str = ""

    # Plivo Telephony
    telephony_provider: Literal["plivo", "mock"] = "mock"
    plivo_auth_id: str = ""
    plivo_auth_token: str = ""
    plivo_from_number: str = ""
    public_base_url: str = "http://localhost:8000"
    verify_plivo_webhooks: bool = True

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def weekly_hours(self) -> dict[int, str]:
        """Map Python weekday() (Mon=0..Sun=6) to HH:MM-HH:MM string."""
        return {
            0: self.business_hours_mon,
            1: self.business_hours_tue,
            2: self.business_hours_wed,
            3: self.business_hours_thu,
            4: self.business_hours_fri,
            5: self.business_hours_sat,
            6: self.business_hours_sun,
        }

    @field_validator("secret_key")
    @classmethod
    def check_secret_key(cls, value: str, info) -> str:
        env = info.data.get("environment", "development")
        lowered = value.lower()
        if env == "production" and (
            len(value) < 32
            or "change-me" in lowered
            or "dev-only" in lowered
            or "replace-with" in lowered
        ):
            raise ValueError("SECRET_KEY must be at least 32 random characters in production")
        return value

    @field_validator("admin_password")
    @classmethod
    def check_admin_password(cls, value: str, info) -> str:
        env = info.data.get("environment", "development")
        if env == "production" and (len(value) < 12 or "changemenow" in value.lower()):
            raise ValueError("ADMIN_PASSWORD must be changed to a strong password (12+ chars) in production")
        return value

    @field_validator("cors_origins")
    @classmethod
    def check_cors_origins(cls, value: str, info) -> str:
        env = info.data.get("environment", "development")
        if env == "production" and "*" in value:
            raise ValueError("Wildcard CORS_ORIGINS is not allowed in production")
        return value

    @field_validator("verify_plivo_webhooks")
    @classmethod
    def check_plivo_verify(cls, value: bool, info) -> bool:
        env = info.data.get("environment", "development")
        if env == "production" and not value:
            raise ValueError("VERIFY_PLIVO_WEBHOOKS must be true in production")
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
