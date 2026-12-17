import os
import secrets
from dataclasses import dataclass


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    database_url: str
    media_dir: str
    admin_token: str
    corrections_file: str
    jwt_secret: str
    jwt_ttl_hours: int
    auth_dev_return_links: bool
    auth_required_for_data: bool
    auth_link_cooldown_seconds: int
    auth_link_ttl_minutes: int
    max_devices_per_user: int
    app_public_url: str
    smtp_enabled: bool
    smtp_host: str
    smtp_port: int
    smtp_use_ssl: bool
    smtp_user: str
    smtp_password: str
    smtp_from: str
    smtp_from_name: str
    admin_notify_email: str
    admin_ui_path: str
    yookassa_shop_id: str
    yookassa_secret_key: str
    app_name: str = "LandScope API"


def load_settings() -> Settings:
    admin_token = os.getenv("LANDSCOPE_ADMIN_TOKEN") or secrets.token_hex(16)
    jwt_secret = os.getenv("JWT_SECRET") or os.getenv("LANDSCOPE_ADMIN_TOKEN") or "landscope-local-jwt-secret"
    smtp_user = os.getenv("SMTP_USER", "").strip()
    smtp_password = os.getenv("SMTP_PASSWORD", "").replace(" ", "").strip()
    smtp_enabled = _parse_bool(os.getenv("SMTP_ENABLED"), bool(smtp_user and smtp_password))
    raw_admin_path = os.getenv("ADMIN_UI_PATH", "/ops-7f3a9c").strip() or "/ops-7f3a9c"
    admin_ui_path = ("/" + raw_admin_path.lstrip("/")).rstrip("/") or "/ops-7f3a9c"
    return Settings(
        database_url=os.getenv(
            "DATABASE_URL",
            "postgresql://postgres:postgres@db:5432/land_plots_db",
        ),
        media_dir=os.getenv("MEDIA_DIR", "/app/media"),
        admin_token=admin_token,
        corrections_file=os.getenv("CORRECTIONS_FILE", "local-data/corrections.json"),
        jwt_secret=jwt_secret,
        jwt_ttl_hours=int(os.getenv("JWT_TTL_HOURS", "72")),
        auth_dev_return_links=_parse_bool(os.getenv("AUTH_DEV_RETURN_LINKS"), True),
        auth_required_for_data=_parse_bool(os.getenv("AUTH_REQUIRED_FOR_DATA"), False),
        auth_link_cooldown_seconds=int(os.getenv("AUTH_LINK_COOLDOWN_SECONDS", "60")),
        auth_link_ttl_minutes=int(os.getenv("AUTH_LINK_TTL_MINUTES", "15")),
        max_devices_per_user=int(os.getenv("MAX_DEVICES_PER_USER", "2")),
        app_public_url=os.getenv("APP_PUBLIC_URL", "http://localhost").rstrip("/"),
        smtp_enabled=smtp_enabled,
        smtp_host=os.getenv("SMTP_HOST", "smtp.mail.ru").strip(),
        smtp_port=int(os.getenv("SMTP_PORT", "465")),
        smtp_use_ssl=_parse_bool(os.getenv("SMTP_USE_SSL"), True),
        smtp_user=smtp_user,
        smtp_password=smtp_password,
        smtp_from=os.getenv("SMTP_FROM", "").strip() or smtp_user,
        smtp_from_name=os.getenv("SMTP_FROM_NAME", "Ocenshik-plus").strip(),
        admin_notify_email=os.getenv("ADMIN_NOTIFY_EMAIL", "").strip() or smtp_user,
        admin_ui_path=admin_ui_path,
        yookassa_shop_id=os.getenv("YOOKASSA_SHOP_ID", "").strip(),
        yookassa_secret_key=os.getenv("YOOKASSA_SECRET_KEY", "").strip(),
    )


settings = load_settings()