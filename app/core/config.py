"""Application configuration loaded from environment variables."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Dict, List

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ALLOWED_LLM_PROVIDER = "groq"
ALLOWED_LLM_MODEL = "openai/gpt-oss-20b"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_name: str = "Z-Operator"
    app_env: str = "development"
    app_debug: bool = False
    app_host: str = "127.0.0.1"
    app_port: int = 8000
    log_level: str = "INFO"

    # Authentication (comma-separated "user_id:api_key")
    api_keys: str = "default-user:zop-dev-key-change-me,user-alice:zop-alice-key-change-me"
    require_auth: bool = True

    # Storage & Database
    database_url: str = "sqlite:///./data/z_operator.db"
    database_url_unpooled: str = ""
    storage_dir: str = "./data/artifacts"
    browser_profiles_dir: str = "./data/browser_profiles"

    # Groq LLM Provider (STRICTLY locked)
    groq_api_key: str = ""
    llm_provider: str = ALLOWED_LLM_PROVIDER
    llm_model: str = ALLOWED_LLM_MODEL
    llm_reasoning_effort: str = "low"
    llm_timeout_seconds: float = 30.0
    # Optional force-LLM mode; normal chat uses known rules before LLM fallback.
    use_llm_for_chat: bool = False

    # LLM Budgets & Concurrency Defaults
    max_llm_calls_per_task: int = Field(default=10, ge=1)
    max_total_tokens_per_task: int = Field(default=12000, ge=100)
    max_concurrent_llm_requests: int = Field(default=1, ge=1)
    max_llm_retries: int = Field(default=2, ge=0)
    llm_cache_enabled: bool = True
    llm_cache_ttl_seconds: int = Field(default=86400, ge=0)
    llm_rate_limit_max_wait_seconds: float = Field(default=10.0, ge=0.0)

    # Browser Engine
    browser_headless: bool = True
    browser_default_timeout_ms: int = Field(default=5000, ge=1000)
    browser_max_sessions: int = Field(default=5, ge=1)
    allowed_hosts: str = "127.0.0.1,localhost,testserver"

    # CRM destinations keyed by authenticated user ID; no implicit demo destination.
    crm_targets: dict[str, str] = Field(default_factory=dict)
    zcrm_frontend_url: str = "http://localhost:5174"

    # One-click Z-CRM demo login (uses Z-CRM's public seeded Meridian demo account by default).
    demo_login_enabled: bool = True
    demo_zcrm_email: str = "admin@meridiancrm.demo"
    demo_zcrm_password: str = Field(default="Admin@12345", repr=False, exclude=True)
    demo_zcrm_api_key: str = Field(default="", repr=False, exclude=True)

    # Task Execution Guards
    task_max_steps: int = Field(default=25, ge=1)
    task_max_recovery_attempts: int = Field(default=2, ge=0)
    task_timeout_seconds: float = Field(default=180.0, ge=5.0)
    task_max_loop_repeats: int = Field(default=3, ge=1)

    # Human Approval
    approval_ttl_seconds: int = Field(default=600, ge=30)

    # Phase 3 — Excel Input Engine
    max_upload_size_mb: int = Field(default=10, ge=1, le=50)
    max_upload_rows: int = Field(default=5000, ge=1, le=50000)

    # Phase 3 — Bulk Operator
    bulk_default_batch_size: int = Field(default=25, ge=1, le=500)
    bulk_max_concurrency: int = Field(default=2, ge=1, le=10)

    # Phase 3 — Email Delivery (SMTP, Brevo HTTPS API, or mock)
    email_transport: str = "mock"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = Field(default="", repr=False, exclude=True)
    smtp_password: str = Field(default="", repr=False, exclude=True)
    smtp_use_tls: bool = True
    smtp_use_ssl: bool = False
    smtp_from_address: str = "noreply@z-operator.local"
    email_max_retries: int = Field(default=2, ge=0, le=5)
    brevo_api_key: str = Field(default="", repr=False, exclude=True)
    brevo_api_url: str = "https://api.brevo.com/v3/smtp/email"
    brevo_sender_name: str = "Z-Operator"

    # Phase 3 — WhatsApp Delivery (official Business API or mock)
    whatsapp_transport: str = "mock"
    whatsapp_api_url: str = "https://graph.facebook.com/v27.0"
    whatsapp_phone_number_id: str = ""
    whatsapp_access_token: str = Field(default="", repr=False, exclude=True)

    # Phase 3 — Scheduler & Notifications
    scheduler_enabled: bool = True
    scheduler_poll_seconds: float = Field(default=5.0, ge=0.1, le=300)
    scheduler_default_timezone: str = "UTC"
    notification_dedup_window_seconds: int = Field(default=300, ge=0)

    @field_validator("email_transport", "whatsapp_transport")
    @classmethod
    def validate_transport(cls, value: str, info) -> str:
        allowed = {"mock", "smtp", "brevo"} if info.field_name == "email_transport" else {"mock", "official_api"}
        if value not in allowed:
            raise ValueError(f"Transport must be one of {sorted(allowed)}")
        return value

    @field_validator("llm_provider")
    @classmethod
    def enforce_groq_provider(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized != ALLOWED_LLM_PROVIDER:
            raise ValueError(
                f"Only '{ALLOWED_LLM_PROVIDER}' is permitted as LLM provider; got '{value}'."
            )
        return normalized

    @field_validator("llm_model")
    @classmethod
    def enforce_locked_model(cls, value: str) -> str:
        normalized = value.strip()
        if normalized != ALLOWED_LLM_MODEL:
            raise ValueError(
                f"Only '{ALLOWED_LLM_MODEL}' is permitted as LLM model; got '{value}'."
            )
        return normalized

    @field_validator("llm_reasoning_effort")
    @classmethod
    def validate_reasoning_effort(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"low", "medium", "high"}:
            raise ValueError("llm_reasoning_effort must be one of: low, medium, high")
        return normalized

    @property
    def parsed_api_keys(self) -> Dict[str, str]:
        """Returns mapping of api_key -> user_id."""
        mapping: Dict[str, str] = {}
        for pair in self.api_keys.split(","):
            pair = pair.strip()
            if not pair or ":" not in pair:
                continue
            user_id, key = pair.split(":", 1)
            user_id, key = user_id.strip(), key.strip()
            if user_id and key:
                mapping[key] = user_id
        return mapping

    @property
    def parsed_allowed_hosts(self) -> List[str]:
        return [h.strip().lower() for h in self.allowed_hosts.split(",") if h.strip()]

    @property
    def storage_path(self) -> Path:
        path = Path(self.storage_dir)
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def browser_profiles_path(self) -> Path:
        path = Path(self.browser_profiles_dir)
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def base_demo_url(self) -> str:
        return f"http://{self.app_host}:{self.app_port}/demo-crm"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
