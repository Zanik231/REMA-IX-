import hashlib
import logging
import math
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

import bcrypt
import jwt

from ..config import settings
from ..repositories import auth as auth_repo
from ..schemas.common import validate_password_not_personal
from . import mailer

logger = logging.getLogger(__name__)


class ServiceHttpError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        self.status_code = status_code
        self.detail = detail
        super().__init__(detail)


class CooldownError(Exception):
    def __init__(self, detail: str, retry_after_seconds: int) -> None:
        self.detail = detail
        self.retry_after_seconds = retry_after_seconds
        super().__init__(detail)


def _hash_password(password: str) -> str:
    raw = password.encode("utf-8")
    if len(raw) > 72:
        raise ServiceHttpError(400, "Пароль не должен превышать 72 байта.")
    return bcrypt.hashpw(raw, bcrypt.gensalt()).decode("utf-8")


def _verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


def _hash_secret_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _serialize_user(user: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": user["id"],
        "email": user["email"],
        "fullName": user.get("full_name"),
        "role": user["role"],
        "emailVerified": bool(user["email_verified"]),
        "demoExportsLeft": int(user["demo_exports_left"]),
        "paidExportsLeft": int(user["paid_exports_left"]),
        "createdAt": user["created_at"],
    }


def _serialize_device(device: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": device["id"],
        "deviceName": device["device_name"],
        "userAgent": device.get("user_agent"),
        "lastIp": device.get("last_ip"),
        "isActive": bool(device["is_active"]),
        "lastSeenAt": device["last_seen_at"],
        "createdAt": device["created_at"],
    }


def _create_jwt(user: dict[str, Any], device_id: int | None = None) -> str:
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": str(user["id"]),
        "email": user["email"],
        "role": user["role"],
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=settings.jwt_ttl_hours)).timestamp()),
    }
    if device_id is not None:
        payload["device_id"] = device_id
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def _issue_link(
    user_id: int | None,
    email: str,
    purpose: str,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    try:
        auth_repo.cleanup_expired_auth_links()
    except Exception:
        logger.debug("cleanup_expired_auth_links skipped", exc_info=True)

    elapsed = auth_repo.get_latest_link_elapsed_seconds(email, purpose)
    cooldown = settings.auth_link_cooldown_seconds
    if elapsed is not None and elapsed < cooldown:
        retry_after = max(1, math.ceil(cooldown - elapsed))
        raise CooldownError(
            f"Повторная отправка ссылки будет доступна через {retry_after} сек.",
            retry_after,
        )

    raw_token = secrets.token_urlsafe(32)
    token_hash = _hash_secret_token(raw_token)
    link_row = auth_repo.create_auth_link(
        user_id=user_id,
        email=email,
        purpose=purpose,
        token_hash=token_hash,
        ttl_minutes=settings.auth_link_ttl_minutes,
        payload=payload,
    )

    query = urlencode({"token": raw_token, "purpose": purpose})
    dev_link = f"{settings.app_public_url}/auth/link?{query}"

    email_sent = mailer.send_auth_link_email(
        to_email=link_row["email"],
        purpose=purpose,
        link_url=dev_link,
        ttl_minutes=settings.auth_link_ttl_minutes,
    )

    if not email_sent and not settings.auth_dev_return_links:
        auth_repo.delete_auth_link_by_id(link_row["id"])
        raise ServiceHttpError(
            400,
            "Не удалось отправить письмо на указанный email. Проверьте правильность адреса и попробуйте снова.",
        )

    if purpose == "verify_email":
        auth_repo.invalidate_unused_links(email, "verify_email", except_id=link_row["id"])

    result: dict[str, Any] = {
        "purpose": purpose,
        "email": link_row["email"],
        "expiresAt": link_row["expires_at"],
        "cooldownSeconds": cooldown,
        "emailSent": email_sent,
    }
    if settings.auth_dev_return_links:
        logger.info("[DEV AUTH LINK] email=%s purpose=%s link=%s", link_row["email"], purpose, dev_link)
        result["devLink"] = dev_link
        result["devToken"] = raw_token
    return result


def register_user(email: str, password: str, full_name: str | None) -> dict[str, Any]:
    normalized_email = email.strip().lower()
    existing = auth_repo.get_user_by_email(normalized_email)
    if existing:
        raise ServiceHttpError(409, "Пользователь с таким email уже зарегистрирован.")

    password_hash = _hash_password(password)
    display_name = full_name.strip() if full_name and full_name.strip() else "user"

    # Пользователь попадает в users/organizations только после подтверждения почты по ссылке из письма.
    link_info = _issue_link(
        user_id=None,
        email=normalized_email,
        purpose="verify_email",
        payload={
            "pending_registration": True,
            "password_hash": password_hash,
            "full_name": display_name,
        },
    )
    return {
        "user": {
            "id": None,
            "email": normalized_email,
            "fullName": display_name,
            "role": "user",
            "emailVerified": False,
            "demoExportsLeft": 5,
            "paidExportsLeft": 0,
            "createdAt": None,
        },
        "link": link_info,
        "message": "Письмо для активации отправлено на вашу почту (ссылка действует 15 минут). Аккаунт будет создан после подтверждения email.",
    }


def request_auth_link(email: str, purpose: str) -> dict[str, Any]:
    normalized_email = email.strip().lower()
    user = auth_repo.get_user_by_email(normalized_email)
    if user:
        if not user["is_active"]:
            raise ServiceHttpError(403, "Аккаунт заблокирован.")
        link_info = _issue_link(user["id"], normalized_email, purpose)
    elif purpose == "verify_email":
        pending = auth_repo.get_latest_pending_registration_link(normalized_email)
        if not pending:
            raise ServiceHttpError(
                404,
                "Заявка на регистрацию не найдена или истекла. Пройдите регистрацию заново.",
            )
        link_info = _issue_link(
            user_id=None,
            email=normalized_email,
            purpose="verify_email",
            payload=pending.get("payload") or {},
        )
    else:
        raise ServiceHttpError(404, "Пользователь с таким email не найден.")

    return {
        "link": link_info,
        "message": "Одноразовая ссылка отправлена на вашу почту (действует 15 минут).",
    }


def verify_auth_link(raw_token: str) -> dict[str, Any]:
    token_hash = _hash_secret_token(raw_token.strip())
    link_row = auth_repo.get_auth_link_status(token_hash)
    if not link_row:
        raise ServiceHttpError(404, "Ссылка не найдена или недействительна.")
    if link_row["used_at"] is not None:
        raise ServiceHttpError(410, "Одноразовая ссылка уже использована.")
    if link_row["is_expired"]:
        raise ServiceHttpError(410, "Срок действия ссылки истёк (15 минут).")

    return {
        "valid": True,
        "purpose": link_row["purpose"],
        "email": link_row["email"],
        "expiresAt": link_row["expires_at"],
    }


def consume_auth_link(raw_token: str, new_password: str | None = None) -> dict[str, Any]:
    token_hash = _hash_secret_token(raw_token.strip())
    status_row = auth_repo.get_auth_link_status(token_hash)
    if not status_row:
        raise ServiceHttpError(404, "Ссылка не найдена или недействительна.")
    if status_row["used_at"] is not None:
        raise ServiceHttpError(410, "Одноразовая ссылка уже использована.")
    if status_row["is_expired"]:
        raise ServiceHttpError(410, "Срок действия ссылки истёк (15 минут).")
    if status_row["purpose"] == "password_reset" and not new_password:
        raise ServiceHttpError(400, "Для сброса пароля необходимо передать newPassword.")

    if status_row["purpose"] == "password_reset" and new_password:
        target_user = auth_repo.get_user_by_email(status_row["email"])
        personal_err = validate_password_not_personal(
            new_password,
            email=status_row["email"],
            full_name=target_user.get("full_name") if target_user else None,
        )
        if personal_err:
            raise ServiceHttpError(400, personal_err)

    new_password_hash = _hash_password(new_password) if status_row["purpose"] == "password_reset" and new_password else None

    consumed = auth_repo.consume_auth_link(token_hash)
    if not consumed:
        raise ServiceHttpError(410, "Одноразовая ссылка уже использована или истекла.")

    purpose = consumed["purpose"]
    user_id = consumed["user_id"]
    payload = consumed.get("payload") or {}

    if purpose == "verify_email" and user_id is None and payload.get("pending_registration"):
        existing = auth_repo.get_user_by_email(consumed["email"])
        if existing:
            user = auth_repo.mark_user_verified(existing["id"])
        else:
            pw_hash = payload.get("password_hash")
            if not pw_hash:
                raise ServiceHttpError(404, "Данные регистрации не найдены. Зарегистрируйтесь заново.")
            user = auth_repo.create_user_with_personal_org(
                consumed["email"],
                pw_hash,
                payload.get("full_name"),
                email_verified=True,
            )
        auth_repo.invalidate_unused_links(consumed["email"], "verify_email")
    else:
        if user_id is None:
            user = auth_repo.get_user_by_email(consumed["email"])
            if not user:
                raise ServiceHttpError(404, "Пользователь не найден.")
            user_id = user["id"]

        if purpose == "password_reset":
            assert new_password_hash is not None
            user = auth_repo.update_user_password(user_id, new_password_hash)
        else:
            user = auth_repo.mark_user_verified(user_id)

    if not user or not user["is_active"]:
        raise ServiceHttpError(403, "Аккаунт неактивен.")

    access_token = _create_jwt(user)
    return {
        "accessToken": access_token,
        "tokenType": "bearer",
        "purpose": purpose,
        "user": _serialize_user(user),
    }


def login_user(email: str, password: str, device_id: int | None = None) -> dict[str, Any]:
    normalized_email = email.strip().lower()
    user = auth_repo.get_user_by_email(normalized_email)
    if not user:
        pending = auth_repo.get_latest_pending_registration_link(normalized_email)
        if pending and _verify_password(password, (pending.get("payload") or {}).get("password_hash", "")):
            raise ServiceHttpError(403, "Сначала подтвердите email по одноразовой ссылке из письма.")
        raise ServiceHttpError(401, "Неверный email или пароль.")

    if not _verify_password(password, user["password_hash"]):
        raise ServiceHttpError(401, "Неверный email или пароль.")
    if not user["is_active"]:
        raise ServiceHttpError(403, "Аккаунт заблокирован.")
    if not user["email_verified"]:
        raise ServiceHttpError(403, "Сначала подтвердите email по одноразовой ссылке.")

    if device_id is not None:
        device = auth_repo.get_active_device_by_id(user["id"], device_id)
        if not device:
            raise ServiceHttpError(401, "Указанное устройство отключено или не найдено.")
        auth_repo.touch_device(device["id"])

    access_token = _create_jwt(user, device_id=device_id)
    return {
        "accessToken": access_token,
        "tokenType": "bearer",
        "user": _serialize_user(user),
    }


def authenticate_request(
    authorization: str | None,
    x_device_key: str | None,
    required: bool = True,
    require_device: bool = False,
) -> dict[str, Any] | None:
    if not authorization:
        if x_device_key:
            key_hash = _hash_secret_token(x_device_key.strip())
            active_device = auth_repo.get_any_active_device_by_key_hash(key_hash)
            if not active_device:
                raise ServiceHttpError(401, "Устройство отключено или ключ устройства недействителен.")
            auth_repo.touch_device(active_device["id"])
        if required:
            raise ServiceHttpError(401, "Требуется авторизация (Bearer token).")
        return None

    parts = authorization.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise ServiceHttpError(401, "Неверный заголовок Authorization (ожидается Bearer token).")

    raw_jwt = parts[1].strip()
    try:
        payload = jwt.decode(raw_jwt, settings.jwt_secret, algorithms=["HS256"])
    except jwt.ExpiredSignatureError:
        raise ServiceHttpError(401, "Срок действия токена истёк.")
    except jwt.InvalidTokenError:
        raise ServiceHttpError(401, "Недействительный токен авторизации.")

    try:
        user_id = int(payload["sub"])
    except (KeyError, ValueError, TypeError):
        raise ServiceHttpError(401, "Некорректные данные токена.")

    user = auth_repo.get_user_by_id(user_id)
    if not user or not user["is_active"]:
        raise ServiceHttpError(401, "Пользователь не найден или отключён.")

    verified_device_id: int | None = None
    token_device_id = payload.get("device_id")
    if token_device_id is not None:
        device = auth_repo.get_active_device_by_id(user_id, int(token_device_id))
        if not device:
            raise ServiceHttpError(401, "Устройство отключено. Повторно привяжите устройство.")
        auth_repo.touch_device(device["id"])
        verified_device_id = int(device["id"])

    if x_device_key:
        key_hash = _hash_secret_token(x_device_key.strip())
        device = auth_repo.get_active_device_by_key_hash(user_id, key_hash)
        if not device:
            raise ServiceHttpError(401, "Устройство отключено или ключ устройства недействителен.")
        auth_repo.touch_device(device["id"])
        verified_device_id = int(device["id"])

    if require_device and verified_device_id is None:
        raise ServiceHttpError(
            401,
            "Для этого действия требуется привязанное устройство (макс. 2 на аккаунт). Передайте X-Device-Key или deviceToken.",
        )

    user_copy = dict(user)
    user_copy["auth_device_id"] = verified_device_id
    return user_copy


def change_user_password(user: dict[str, Any], current_password: str, new_password: str) -> dict[str, Any]:
    if not _verify_password(current_password, user["password_hash"]):
        raise ServiceHttpError(401, "Неверный текущий пароль.")
    if current_password == new_password:
        raise ServiceHttpError(400, "Новый пароль должен отличаться от текущего.")
    personal_err = validate_password_not_personal(
        new_password, email=user.get("email"), full_name=user.get("full_name")
    )
    if personal_err:
        raise ServiceHttpError(400, personal_err)
    updated = auth_repo.update_user_password(user["id"], _hash_password(new_password))
    if not updated:
        raise ServiceHttpError(404, "Пользователь не найден.")
    return {
        "ok": True,
        "message": "Пароль успешно изменён.",
        "user": _serialize_user(updated),
    }


def get_me_profile(user: dict[str, Any]) -> dict[str, Any]:
    devices = auth_repo.list_active_devices(user["id"])
    subscription = auth_repo.get_active_subscription_summary(user["id"])
    return {
        "user": _serialize_user(user),
        "devices": [_serialize_device(d) for d in devices],
        "activeDevicesCount": len(devices),
        "maxDevices": settings.max_devices_per_user,
        "activeSubscription": subscription,
    }


def list_user_devices(user: dict[str, Any]) -> dict[str, Any]:
    devices = auth_repo.list_active_devices(user["id"])
    return {
        "devices": [_serialize_device(d) for d in devices],
        "activeCount": len(devices),
        "maxDevices": settings.max_devices_per_user,
    }


def add_user_device(
    user: dict[str, Any],
    device_name: str,
    device_key: str | None,
    user_agent: str | None,
    last_ip: str | None,
) -> dict[str, Any]:
    raw_key = device_key.strip() if device_key and device_key.strip() else secrets.token_urlsafe(24)
    key_hash = _hash_secret_token(raw_key)

    device, active_count = auth_repo.create_device_with_limit(
        user_id=user["id"],
        device_name=device_name.strip(),
        device_key_hash=key_hash,
        user_agent=user_agent,
        last_ip=last_ip,
        max_devices=settings.max_devices_per_user,
    )
    if device is None:
        raise ServiceHttpError(
            409,
            f"Достигнут лимит активных устройств (максимум {settings.max_devices_per_user}). Удалите одно устройство в личном кабинете.",
        )

    device_token = _create_jwt(user, device_id=device["id"])
    return {
        "device": _serialize_device(device),
        "deviceKey": raw_key,
        "deviceToken": device_token,
        "activeCount": active_count,
        "maxDevices": settings.max_devices_per_user,
    }


def remove_user_device(user: dict[str, Any], device_id: int) -> dict[str, Any]:
    revoked = auth_repo.revoke_device(user["id"], device_id)
    if not revoked:
        raise ServiceHttpError(404, "Активное устройство не найдено.")
    devices = auth_repo.list_active_devices(user["id"])
    return {
        "ok": True,
        "revokedDeviceId": revoked["id"],
        "activeCount": len(devices),
        "maxDevices": settings.max_devices_per_user,
    }