"""Settings. The only place the environment is read.

Field descriptions are not decoration: `scripts/write_env_example.py` renders them as the
comments in `.env.example`, so this class is the single source of truth for what a local
developer has to set.
"""

from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

#: What `.env.example` ships for the service key. Fine on a laptop, refused anywhere deployed.
PLACEHOLDER_SERVICE_KEY = "change-me"
#: A deployed key must be at least this long: `openssl rand -base64 32` gives 44 characters.
MIN_SERVICE_KEY_LENGTH = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="REGISTRY_",
        extra="forbid",  # a typo'd variable fails at boot, not silently six weeks later
    )

    # str, not PostgresDsn: a unix-socket DSN (postgresql+asyncpg://user:pass@/db?host=/run/...)
    # has an empty host, which PostgresDsn's stricter URL parser rejects outright even though
    # asyncpg/SQLAlchemy accept it fine.
    database_url: str = Field(
        description=(
            "Async Postgres DSN. Required, so no deployment falls back to a local default. "
            "Over TLS, add `?ssl=verify-full` and set PGSSLROOTCERT to the CA bundle "
            "(/etc/ssl/certs/ca-certificates.crt in the image): asyncpg has no "
            "`sslrootcert=system`, and `?ssl=require` does not check the certificate."
        ),
    )
    database_pool_size: int = Field(
        default=5,
        ge=1,
        description="Connections each pool keeps open. There are three pools per process.",
    )
    database_max_overflow: int = Field(
        default=10,
        ge=0,
        description=(
            "Extra connections each pool may open under load. Per process, at most "
            "3 x (pool size + overflow) connections, which must fit the database's max_connections "
            "across every instance."
        ),
    )
    seed_file: Path = Field(
        default=Path("data/recommended.json"),
        description="Feed-shaped document the seed command imports.",
    )
    environment: Literal["local", "test", "staging", "production"] = Field(
        default="production",
        description="Where this runs. A missing value means production, the strictest.",
    )
    dev_fetch_token: SecretStr | None = Field(
        default=None,
        description=(
            "Shared secret for the dev console's /dev/fetch route outside local. Unset means the "
            "route does not exist there. Set it from a secret store, never in a file."
        ),
    )
    base_url: str = Field(
        default="http://localhost:8000",
        description="Origin used to build the feed's absolute self link.",
    )
    service_keys: SecretStr | None = Field(
        default=None,
        description="Keys accepted for admin requests, comma separated. Unset disables them.",
    )
    read_only_service_keys: SecretStr | None = Field(
        default=None,
        description="Keys accepted for admin reads only (GET, HEAD and the feed check), comma "
        "separated. Any other admin request with one of these keys is refused.",
    )
    admin_token_issuer: str | None = Field(
        default=None, description="Token issuer (`iss`) for admin requests."
    )
    admin_jwks_url: str | None = Field(
        default=None, description="Where the issuer's signing keys are published."
    )
    admin_token_audience: str | None = Field(
        default=None, description="Token audiences accepted for admin requests, comma separated."
    )
    admin_allowed_email_domains: str = Field(
        default="edrlab.org",
        description="Allowed email domains for admin requests, comma separated.",
    )
    admin_dev_identity: bool = Field(
        default=False,
        description="Local development only.",
    )
    icon_worker_url: str | None = Field(
        default=None,
        description=(
            "The image Worker that turns an uploaded icon into a PNG and stores it in object "
            "storage. Unset means icon uploads answer 503. Set the three icon settings together."
        ),
    )
    icon_worker_secret: SecretStr | None = Field(
        default=None,
        description="Bearer token the image Worker expects. Set it from a secret store.",
    )
    icon_base_url: str | None = Field(
        default=None,
        description="Public address the stored icons are served from, without a trailing slash.",
    )
    locate_max_distance_km: int = Field(
        default=100,
        ge=1,
        le=1000,
        description=(
            "How far a catalog's point may be from a reader for /locate to rank it by distance, "
            "first. A starting value, expected to change with real data."
        ),
    )
    locate_nearby_distance_km: int = Field(
        default=50,
        ge=0,
        le=200,
        description=(
            "How far a region or country may be from a reader for /locate to also rank its "
            "catalogs, after the reader's own. 0 turns it off. At most 200, since every "
            "request measures each boundary piece within it."
        ),
    )

    @model_validator(mode="after")
    def _admin_configuration_fails_closed(self) -> "Settings":
        deployed = self.environment not in ("local", "test")
        if self.admin_dev_identity and self.environment != "local":
            raise ValueError("REGISTRY_ADMIN_DEV_IDENTITY is only allowed when environment=local")
        if self.admin_dev_identity and self.admin_token_issuer:
            # A dev identity is an unverified claim; it must not coexist with verified tokens.
            raise ValueError(
                "REGISTRY_ADMIN_DEV_IDENTITY cannot be on while REGISTRY_ADMIN_TOKEN_ISSUER is set"
            )
        if set(self.service_key_values) & set(self.read_only_service_key_values):
            raise ValueError(
                "A key cannot be in both REGISTRY_SERVICE_KEYS and REGISTRY_READ_ONLY_SERVICE_KEYS"
            )
        every_key = self.service_key_values + self.read_only_service_key_values
        if deployed and every_key:
            if any(key.lower() == PLACEHOLDER_SERVICE_KEY for key in every_key):
                raise ValueError("A service key still holds a placeholder value")
            if any(len(key) < MIN_SERVICE_KEY_LENGTH for key in every_key):
                raise ValueError(
                    f"Every service key needs {MIN_SERVICE_KEY_LENGTH}+ characters outside local"
                )
            if not (self.admin_token_issuer and self.admin_token_audiences and self.admin_jwks_url):
                raise ValueError(
                    "REGISTRY_ADMIN_TOKEN_ISSUER, REGISTRY_ADMIN_TOKEN_AUDIENCE and "
                    "REGISTRY_ADMIN_JWKS_URL are required once REGISTRY_SERVICE_KEYS is set "
                    "outside local"
                )
            if not self.admin_jwks_url.startswith("https://"):
                raise ValueError("REGISTRY_ADMIN_JWKS_URL must be https outside local")
        icon_settings = (self.icon_worker_url, self.icon_worker_secret, self.icon_base_url)
        if any(icon_settings) and not all(icon_settings):
            raise ValueError(
                "REGISTRY_ICON_WORKER_URL, REGISTRY_ICON_WORKER_SECRET and REGISTRY_ICON_BASE_URL "
                "are set together or not at all"
            )
        if deployed and self.icon_worker_url and not self.icon_worker_url.startswith("https://"):
            # The secret travels with every upload.
            raise ValueError("REGISTRY_ICON_WORKER_URL must be https outside local")
        if deployed and self.icon_base_url and not self.icon_base_url.startswith("https://"):
            # The icon link is served to reading apps and the back office, which load https only.
            raise ValueError("REGISTRY_ICON_BASE_URL must be https outside local")
        return self

    @property
    def service_key_values(self) -> tuple[str, ...]:
        return _split_keys(self.service_keys)

    @property
    def read_only_service_key_values(self) -> tuple[str, ...]:
        return _split_keys(self.read_only_service_keys)

    @property
    def admin_token_audiences(self) -> tuple[str, ...]:
        raw = self.admin_token_audience or ""
        return tuple(aud.strip() for aud in raw.split(",") if aud.strip())

    @property
    def allowed_email_domains(self) -> tuple[str, ...]:
        parts = (
            domain.strip().lower().lstrip("@")
            for domain in self.admin_allowed_email_domains.split(",")
        )
        return tuple(domain for domain in parts if domain)


def _split_keys(value: SecretStr | None) -> tuple[str, ...]:
    raw = value.get_secret_value() if value else ""
    return tuple(key.strip() for key in raw.split(",") if key.strip())
