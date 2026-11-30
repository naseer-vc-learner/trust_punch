"""Every setting the server reads, in one place, from TRUSTPUNCH_* variables.

    TRUSTPUNCH_DB               database file (default: backend/data/trustpunch.db)
    TRUSTPUNCH_DEBUG=1          turn on /docs and /openapi.json (never on a shared network)
    TRUSTPUNCH_MIN_APP_VERSION  oldest app version the server still accepts (default 0.0.0)
    TRUSTPUNCH_MAX_BODY_BYTES   largest request body (default 2 MB)
    TRUSTPUNCH_MASTER_KEY_FILE  file holding the 32-byte master key that protects secrets
                                stored in the database (default: backend/data/master.key,
                                created on first use with owner-only permissions; keep a
                                production key outside the database's folder and backed up)
    TRUSTPUNCH_MFA_ISSUER       name authenticator apps show for the account (default TrustPunch)

Settings are read when asked for, not once at import, so a test (or the CLI)
that points TRUSTPUNCH_DB somewhere else is honoured straight away.
"""

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

VERSION = "0.3.0"
SERVICE = "trustpunch-api"

# The one company until multi-tenant sign-up exists (made by migration 0002).
DEFAULT_TENANT_ID = "00000000-0000-7000-8000-000000000001"

BACKEND_DIR = Path(__file__).resolve().parents[2]
_DEFAULT_DB = BACKEND_DIR / "data" / "trustpunch.db"
_DEFAULT_MASTER_KEY = BACKEND_DIR / "data" / "master.key"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TRUSTPUNCH_", extra="ignore")

    db: str = str(_DEFAULT_DB)
    debug: bool = False
    master_key_file: str = str(_DEFAULT_MASTER_KEY)
    mfa_issuer: str = Field(default="TrustPunch", min_length=1, max_length=40)
    min_app_version: str = Field(default="0.0.0", pattern=r"^\d+\.\d+\.\d+$")
    max_body_bytes: int = Field(default=2_000_000, ge=1_000, le=50_000_000)


def get_settings() -> Settings:
    return Settings()
