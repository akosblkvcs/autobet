"""Runtime configuration, loaded from the environment."""

import ipaddress
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BeforeValidator, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from autobet import crypto
from autobet.logs import LogLevel


def _split(value: object) -> object:
    """Turn comma separated items from the environment into a list."""
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]

    return value


Emails = Annotated[tuple[str, ...], NoDecode, BeforeValidator(_split)]


def _loopback(host: str) -> bool:
    """Whether this bind address can be reached from no machine but this one."""
    if host == "localhost":
        return True

    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class Settings(BaseSettings):
    """Everything the app needs to run, sourced from environment variables."""

    model_config = SettingsConfigDict(hide_input_in_errors=True)

    @field_validator("encryption_key")
    @classmethod
    def _usable(cls, value: str) -> str:
        """A typo here would only surface on the first credential read."""
        if value:
            crypto.key(value)

        return value

    @model_validator(mode="after")
    def _closed(self) -> Self:
        """A sign-in that production can waive is not a sign-in."""
        if self.auth_required:
            return self

        if self.environment != "development":
            raise ValueError("AUTH_REQUIRED=False is only allowed in development")

        if not _loopback(self.http_host):
            raise ValueError(
                f"AUTH_REQUIRED=False needs a loopback HTTP_HOST, not {self.http_host!r}"
            )

        return self

    @model_validator(mode="after")
    def _trusted(self) -> Self:
        """The code and the client secret travel to the issuer, so it means TLS."""
        issuer = self.oidc_issuer

        if issuer and not issuer.startswith("https://") and self.environment != "development":
            raise ValueError("OIDC_ISSUER must be an https:// URL")

        return self

    environment: Literal["development", "production"] = "development"
    log_level: LogLevel = "INFO"
    data_dir: Path = Path("data")

    encryption_key: str = ""

    database_url: str = "postgresql://postgres:postgres@localhost:5433/autobet"

    http_host: str = "127.0.0.1"
    http_port: int = 8000

    auth_required: bool = True
    """Whether a page needs a sign-in. Development only; `_closed` enforces that."""

    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: SecretStr = SecretStr("")
    oidc_redirect_url: str = ""
    admin_emails: Emails = ()

    @property
    def telegram_session(self) -> Path:
        """Telethon's SQLite session."""
        return self.data_dir / "telethon.session"

    @property
    def telegram_media_dir(self) -> Path:
        """Where screenshots land, one file per message."""
        return self.data_dir / "media"

    @property
    def market_families(self) -> Path:
        """The bet types `make markets` harvests from the book."""
        return self.data_dir / "markets.json"


def load_settings() -> Settings:
    """Build settings from the current environment."""
    return Settings()
