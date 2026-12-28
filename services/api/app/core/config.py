from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_CONFIG_PATH = Path(__file__).resolve()
API_ROOT = _CONFIG_PATH.parents[2]
# In the repository this file is services/api/app/core/config.py, four levels
# below the root. The API image copies only services/api to /app, so there is
# no repository root above it; fall back to the API root instead of crashing.
REPOSITORY_ROOT = _CONFIG_PATH.parents[4] if len(_CONFIG_PATH.parents) > 4 else API_ROOT


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPOSITORY_ROOT / ".env", API_ROOT / ".env"),
        extra="ignore",
        case_sensitive=False,
    )

    app_env: Literal["development", "test", "production"] = "development"
    app_secret_key: str = Field(min_length=32)
    database_url: str
    alembic_database_url: str | None = None
    # Pool sizing for PostgreSQL (ignored for SQLite). Request sessions close
    # before streaming bodies are sent, so connections are held only briefly.
    db_pool_size: int = Field(default=10, ge=1, le=100)
    db_max_overflow: int = Field(default=10, ge=0, le=100)
    db_pool_timeout_seconds: float = Field(default=10.0, ge=1.0, le=120.0)
    # Bearer token for GET /api/v1/metrics; the endpoint is disabled when unset.
    metrics_token: SecretStr | None = None
    cors_origins: list[str] = ["http://localhost:3000"]
    cookie_secure: bool = True
    registration_enabled: bool | None = None
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    session_ttl_seconds: int = Field(default=604800, ge=300, le=2592000)
    session_cookie_name: str = "multi_session"
    csrf_cookie_name: str = "multi_csrf"
    megacmd_executable_directory: Path = Path.home() / "AppData/Local/MEGAcmd"
    megacmd_poc_enabled: bool = False
    megacmd_command_timeout_seconds: float = Field(default=20.0, ge=1.0, le=120.0)
    mega_service_url: str | None = None
    mega_service_timeout_seconds: float = Field(default=120.0, ge=5.0, le=600.0)
    mega_sync_max_items: int = Field(default=100000, ge=1, le=1000000)
    mega_sync_max_folders: int = Field(default=10000, ge=1, le=100000)
    media_probe_timeout_seconds: float = Field(default=60.0, ge=5.0, le=300.0)
    transcode_max_global: int = Field(default=2, ge=1, le=16)
    transcode_max_per_user: int = Field(default=1, ge=1, le=8)
    transcode_max_per_account: int = Field(default=1, ge=1, le=4)
    transcode_threads: int = Field(default=2, ge=1, le=16)
    transcode_crf: int = Field(default=23, ge=16, le=35)
    transcode_idle_timeout_seconds: float = Field(default=120.0, ge=10.0, le=600.0)
    # Local cache that decouples playback from the provider's throughput. MEGA
    # delivers ~0.5 MB/s for these accounts, so the browser reads from disk while
    # a single background filler pulls from the provider.
    media_cache_enabled: bool = True
    media_cache_dir: Path = REPOSITORY_ROOT / ".cache" / "media"
    media_cache_max_bytes: int = Field(default=20 * 1024**3, ge=256 * 1024**2)
    media_cache_chunk_bytes: int = Field(default=16 * 1024**2, ge=64 * 1024, le=256 * 1024**2)
    media_cache_idle_seconds: float = Field(default=1800.0, ge=60.0, le=86400.0)
    thumbnail_retention_days: int = Field(default=7, ge=1, le=90)
    terabox_client_id: str | None = None
    terabox_client_secret: SecretStr | None = None
    terabox_private_secret: SecretStr | None = None
    terabox_redirect_uri: str | None = None
    terabox_frontend_redirect_url: str | None = None
    terabox_state_ttl_seconds: int = Field(default=600, ge=60, le=1800)

    @field_validator("cors_origins")
    @classmethod
    def origins_must_be_explicit(cls, value: list[str]) -> list[str]:
        if not value or "*" in value:
            raise ValueError("CORS origins must be explicit")
        return value

    @model_validator(mode="after")
    def validate_production(self) -> "Settings":
        if self.app_env == "production" and not self.cookie_secure:
            raise ValueError("Secure cookies are required in production")
        if self.app_env == "production" and "replace-with" in self.app_secret_key:
            raise ValueError("A unique application secret is required in production")
        if (
            self.app_env == "production"
            and self.metrics_token is not None
            and len(self.metrics_token.get_secret_value()) < 32
        ):
            raise ValueError("METRICS_TOKEN must be at least 32 characters in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
