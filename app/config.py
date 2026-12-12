import os
from dataclasses import dataclass
from functools import lru_cache


def _list(name: str) -> list[str]:
    return [x.strip() for x in os.environ.get(name, "").split(",") if x.strip()]


@dataclass(frozen=True)
class Settings:
    env: str
    secret_key: str
    database_url: str
    access_token_minutes: int
    cors_origins: list[str]
    allowed_hosts: list[str]
    max_failed_logins: int
    lockout_minutes: int
    login_ip_limit_per_min: int
    seller_max_discount_pct: int
    tz_offset_hours: int  # Bolivia = -4 (sin horario de verano)

    @property
    def is_production(self) -> bool:
        return self.env == "production"


@lru_cache
def get_settings() -> Settings:
    secret = os.environ.get("FARMACIA_SECRET_KEY", "")
    # Falla cerrado: sin clave fuerte la app no arranca.
    if len(secret) < 32:
        raise RuntimeError(
            "FARMACIA_SECRET_KEY debe tener al menos 32 caracteres. "
            'Genera una con: python -c "import secrets; print(secrets.token_urlsafe(48))"'
        )
    return Settings(
        env=os.environ.get("FARMACIA_ENV", "production").lower(),
        secret_key=secret,
        database_url=os.environ.get("FARMACIA_DATABASE_URL", "sqlite:///./farmacia_v2.db"),
        access_token_minutes=int(os.environ.get("FARMACIA_ACCESS_TOKEN_MINUTES", "30")),
        cors_origins=_list("FARMACIA_CORS_ORIGINS"),
        allowed_hosts=_list("FARMACIA_ALLOWED_HOSTS"),
        max_failed_logins=int(os.environ.get("FARMACIA_MAX_FAILED_LOGINS", "5")),
        lockout_minutes=int(os.environ.get("FARMACIA_LOCKOUT_MINUTES", "15")),
        login_ip_limit_per_min=int(os.environ.get("FARMACIA_LOGIN_IP_LIMIT_PER_MIN", "10")),
        seller_max_discount_pct=int(os.environ.get("FARMACIA_SELLER_MAX_DISCOUNT_PCT", "10")),
        tz_offset_hours=max(-12, min(14, int(os.environ.get("FARMACIA_TZ_OFFSET_HOURS", "-4")))),
    )
