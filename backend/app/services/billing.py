import logging
import math
import secrets
from typing import Any
from urllib.parse import urlencode

import httpx

from ..config import settings
from ..repositories import auth as auth_repo
from ..repositories import billing as billing_repo
from . import mailer
from .auth import CooldownError, ServiceHttpError, _hash_secret_token, authenticate_request

logger = logging.getLogger(__name__)


def _plan_meta(row: dict[str, Any]) -> dict[str, Any]:
    code = row["code"]
    tier = billing_repo._plan_tier(code)
    duration_days = row["duration_days"]
    billing_months: int | None = None
    discount_percent = 0
    if duration_days == 30:
        billing_months = 1
    elif duration_days == 180:
        billing_months = 6
        discount_percent = 12
    elif duration_days == 365:
        billing_months = 12
        discount_percent = 25

    price_rub = int(row["price_rub"])
    price_per_month = (
        round(price_rub / billing_months)
        if billing_months and price_rub > 0
        else None
    )
    max_users = row["max_users"]
    max_dev_per_user = int(row["max_devices_per_user"])
    max_devices_total = int(max_users) * max_dev_per_user if max_users is not None else None
    return {
        "code": code,
        "tier": tier,
        "name": row["name"],
        "priceRub": price_rub,
        "durationDays": duration_days,
        "billingMonths": billing_months,
        "discountPercent": discount_percent,
        "pricePerMonthRub": price_per_month,
        "maxUsers": max_users,
        "maxDevicesPerUser": max_dev_per_user,
        "maxDevicesTotal": max_devices_total,
        "exportsQuota": row["exports_quota"],
    }


def list_plans() -> dict[str, Any]:
    rows = billing_repo.list_active_plans()
    return {"plans": [_plan_meta(r) for r in rows]}


def get_my_organization(user: dict[str, Any]) -> dict[str, Any]:
    org = billing_repo.get_primary_organization_for_user(user["id"])
    if not org:
        raise ServiceHttpError(404, "Организация пользователя не найдена.")
    sub = billing_repo.get_active_org_subscription(org["id"])
    members = billing_repo.list_org_members(org["id"])
    member_devices = billing_repo.list_org_member_devices(org["id"])
    return {
        "organization": {
            "id": org["id"],
            "name": org["name"],
            "myRole": org["member_role"],
            "createdAt": org["created_at"],
        },
        "activeSubscription": {
            "id": sub["id"],
            "planCode": sub["plan_code"],
            "planName": sub["plan_name"],
            "maxUsers": sub["max_users"],
            "startsAt": sub["starts_at"],
            "endsAt": sub["ends_at"],
        } if sub else None,
        "members": [
            {
                "userId": m["user_id"],
                "email": m["email"],
                "fullName": m["full_name"],
                "role": m["role"],
                "joinedAt": m["joined_at"],
                "devices": [
                    {"id": d["id"], "deviceName": d["device_name"],
                     "lastSeenAt": d["last_seen_at"]}
                    for d in member_devices if d["user_id"] == m["user_id"]
                ],
            }
            for m in members
        ],
        "membersCount": len(members),
        "maxUsers": sub["max_users"] if sub else 1,
    }


def invite_org_member(owner: dict[str, Any], invite_email: str) -> dict[str, Any]:
    normalized_email = invite_email.strip().lower()
    if normalized_email == owner["email"].lower():
        raise ServiceHttpError(400, "Нельзя пригласить самого себя.")

    org = billing_repo.get_owned_organization(owner["id"])
    if not org:
        raise ServiceHttpError(403, "Приглашать участников может только владелец организации.")

    sub = billing_repo.get_active_org_subscription(org["id"])
    if not sub:
        raise ServiceHttpError(403, "Для приглашения команды нужна активная подписка (team_3 или unlimited).")
    if sub["max_users"] is not None:
        members = billing_repo.list_org_members(org["id"])
        if len(members) >= int(sub["max_users"]):
            raise ServiceHttpError(
                409,
                f"Достигнут лимит пользователей по тарифу ({sub['max_users']}).",
            )

    elapsed = auth_repo.get_latest_link_elapsed_seconds(normalized_email, "org_invite")
    cooldown = settings.auth_link_cooldown_seconds
    if elapsed is not None and elapsed < cooldown:
        retry_after = max(1, math.ceil(cooldown - elapsed))
        raise CooldownError(
            f"Повторная отправка приглашения будет доступна через {retry_after} сек.",
            retry_after,
        )

    raw_token = secrets.token_urlsafe(32)
    link = auth_repo.create_auth_link(
        user_id=None,
        email=normalized_email,
        purpose="org_invite",
        token_hash=_hash_secret_token(raw_token),
        ttl_minutes=settings.auth_link_ttl_minutes,
        payload={"organization_id": org["id"], "invited_by": owner["id"]},
    )
    query = urlencode({"token": raw_token, "purpose": "org_invite"})
    dev_link = f"{settings.app_public_url}/auth/link?{query}"

    email_sent = mailer.send_auth_link_email(
        to_email=link["email"],
        purpose="org_invite",
        link_url=dev_link,
        ttl_minutes=settings.auth_link_ttl_minutes,
        org_name=org["name"],
    )

    resp: dict[str, Any] = {
        "purpose": "org_invite",
        "email": link["email"],
        "organizationId": org["id"],
        "expiresAt": link["expires_at"],
        "cooldownSeconds": cooldown,
        "emailSent": email_sent,
    }
    if settings.auth_dev_return_links:
        resp["devLink"] = dev_link
        resp["devToken"] = raw_token
    return resp


def accept_org_invite(user: dict[str, Any], raw_token: str) -> dict[str, Any]:
    token_hash = _hash_secret_token(raw_token.strip())
    status_row = auth_repo.get_auth_link_status(token_hash)
    if not status_row or status_row["purpose"] != "org_invite":
        raise ServiceHttpError(404, "Приглашение не найдено.")
    if status_row["used_at"] is not None:
        raise ServiceHttpError(410, "Приглашение уже использовано.")
    if status_row["is_expired"]:
        raise ServiceHttpError(410, "Срок действия приглашения истёк.")
    if status_row["email"].lower() != user["email"].lower():
        raise ServiceHttpError(403, "Приглашение выписано на другой email.")

    payload = status_row["payload"] or {}
    org_id = int(payload["organization_id"])
    sub = billing_repo.get_active_org_subscription(org_id)
    max_users = sub["max_users"] if sub else 1

    added, cnt = billing_repo.add_member_with_limit(org_id, user["id"], max_users)
    if not added:
        raise ServiceHttpError(409, f"В организации нет свободных мест (лимит тарифа: {max_users}).")

    auth_repo.consume_auth_link(token_hash)
    return {"ok": True, "organizationId": org_id, "membersCount": cnt}


def kick_org_member(owner: dict[str, Any], target_user_id: int) -> dict[str, Any]:
    org = billing_repo.get_owned_organization(owner["id"])
    if not org:
        raise ServiceHttpError(403, "Удалять участников может только владелец организации.")
    removed = billing_repo.remove_org_member(org["id"], target_user_id)
    if not removed:
        raise ServiceHttpError(404, "Участник не найден или является владельцем.")
    return {"ok": True, "removedUserId": target_user_id}

def _require_admin(admin_token_header: str | None, authorization: str | None = None) -> None:
    if admin_token_header and secrets.compare_digest(admin_token_header, settings.admin_token):
        return
    if authorization:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() == "bearer" and token:
            if secrets.compare_digest(token.strip(), settings.admin_token):
                return
            user = authenticate_request(authorization, None, required=True, require_device=False)
            if user and user.get("role") == "admin":
                return
            raise ServiceHttpError(403, "Требуются права администратора.")
    raise ServiceHttpError(403, "Требуются права администратора или X-Admin-Token.")


def create_sbp_order(user: dict[str, Any], plan_code: str) -> dict[str, Any]:
    plan = billing_repo.get_plan_by_code(plan_code)
    if not plan or plan["price_rub"] <= 0:
        raise ServiceHttpError(400, "Выбранный тариф не требует оплаты или не найден.")

    org = billing_repo.get_owned_organization(user["id"]) or billing_repo.get_primary_organization_for_user(user["id"])
    org_id = org["id"] if org else None

    order_uid = f"ord_{secrets.token_hex(8)}"
    payment_code = f"LS-{secrets.token_hex(3).upper()}"
    amount_rub = int(plan["price_rub"])
    amount_kop = amount_rub * 100
    qr_payload = (
        f"ST00012|Name=LandScope SelfEmployed|PersonalAcc=40817810000000000000|"
        f"BankName=SBP TEST|BIC=044525974|Sum={amount_kop}|"
        f"Purpose=Oplata {plan['code']} kod {payment_code}"
    )

    order = billing_repo.create_payment_order(
        order_uid=order_uid,
        user_id=user["id"],
        organization_id=org_id,
        plan_id=plan["id"],
        amount_rub=amount_rub,
        payment_code=payment_code,
        qr_payload=qr_payload,
    )

    confirmation_url: str | None = None
    if settings.yookassa_shop_id and settings.yookassa_secret_key:
        try:
            yk_resp = httpx.post(
                "https://api.yookassa.ru/v3/payments",
                auth=(settings.yookassa_shop_id, settings.yookassa_secret_key),
                headers={"Idempotence-Key": order_uid},
                json={
                    "amount": {"value": f"{amount_rub}.00", "currency": "RUB"},
                    "capture": True,
                    "confirmation": {"type": "redirect", "return_url": f"{settings.app_public_url}/billing"},
                    "description": f"LandScope: {plan['name']} ({payment_code})",
                    "metadata": {"order_uid": order_uid, "plan_code": plan["code"], "user_id": str(user["id"])},
                },
                timeout=10.0,
            )
            yk_resp.raise_for_status()
            yk_data = yk_resp.json()
            if yk_data.get("id"):
                billing_repo.set_order_external_payment_id(order_uid, yk_data["id"])
            confirmation_url = (yk_data.get("confirmation") or {}).get("confirmation_url")
        except Exception:
            logger.exception("YooKassa payment creation failed for %s; falling back to manual SBP", order_uid)

    return {
        "orderUid": order["order_uid"],
        "planCode": plan["code"],
        "planName": plan["name"],
        "amountRub": order["amount_rub"],
        "paymentMethod": order["payment_method"],
        "paymentCode": order["payment_code"],
        "qrPayload": order["qr_payload"],
        "confirmationUrl": confirmation_url,
        "status": order["status"],
        "createdAt": order["created_at"],
    }


def list_my_orders(user: dict[str, Any]) -> dict[str, Any]:
    rows = billing_repo.list_user_orders(user["id"])
    return {
        "orders": [
            {
                "orderUid": r["order_uid"],
                "planCode": r["plan_code"],
                "planName": r["plan_name"],
                "amountRub": r["amount_rub"],
                "paymentCode": r["payment_code"],
                "qrPayload": r["qr_payload"],
                "status": r["status"],
                "userMarkedPaidAt": r["user_marked_paid_at"],
                "confirmedAt": r["confirmed_at"],
                "createdAt": r["created_at"],
            }
            for r in rows
        ]
    }


def delete_my_order(user: dict[str, Any], order_uid: str) -> dict[str, Any]:
    removed = billing_repo.delete_user_order(user["id"], order_uid)
    if not removed:
        raise ServiceHttpError(404, "Заказ не найден или уже оплачен.")
    return {"ok": True, "orderUid": removed["order_uid"], "status": removed["status"]}


def mark_order_paid_by_user(user: dict[str, Any], order_uid: str) -> dict[str, Any]:
    row = billing_repo.mark_order_awaiting_confirm(order_uid, user["id"])
    if not row:
        raise ServiceHttpError(404, "Заказ не найден или уже закрыт.")
    mailer.send_admin_order_notification(
        buyer_email=user["email"],
        order_uid=row["order_uid"],
        payment_code=row["payment_code"],
        plan_code=row["plan_code"],
        amount_rub=int(row["amount_rub"]),
    )
    return {
        "orderUid": row["order_uid"],
        "status": row["status"],
        "userMarkedPaidAt": row["user_marked_paid_at"],
        "message": "Отметка принята. Ожидает подтверждения оплаты.",
    }


def confirm_order_by_admin(
    order_uid: str,
    admin_token_header: str | None,
    authorization: str | None = None,
) -> dict[str, Any]:
    _require_admin(admin_token_header, authorization)
    result = billing_repo.confirm_order_and_grant_benefits(order_uid, confirmed_by="admin_token")
    if not result:
        raise ServiceHttpError(404, "Заказ не найден.")
    return result


def list_admin_orders(
    admin_token_header: str | None,
    status_filter: str | None = None,
    only_open: bool = False,
    authorization: str | None = None,
) -> dict[str, Any]:
    _require_admin(admin_token_header, authorization)
    rows = billing_repo.list_orders_for_admin(status_filter=status_filter, only_open=only_open)
    return {
        "orders": [
            {
                "orderUid": r["order_uid"],
                "buyerEmail": r["buyer_email"],
                "planCode": r["plan_code"],
                "planName": r["plan_name"],
                "amountRub": r["amount_rub"],
                "paymentMethod": r["payment_method"],
                "paymentCode": r["payment_code"],
                "status": r["status"],
                "userMarkedPaidAt": r["user_marked_paid_at"],
                "confirmedAt": r["confirmed_at"],
                "confirmedBy": r["confirmed_by"],
                "createdAt": r["created_at"],
            }
            for r in rows
        ]
    }


def list_admin_users(
    admin_token_header: str | None,
    authorization: str | None = None,
) -> dict[str, Any]:
    _require_admin(admin_token_header, authorization)
    rows = billing_repo.list_users_for_admin()
    return {
        "users": [
            {
                "id": r["id"],
                "email": r["email"],
                "fullName": r["full_name"],
                "emailVerified": bool(r["email_verified"]),
                "demoExportsLeft": int(r["demo_exports_left"]),
                "paidExportsLeft": int(r["paid_exports_left"]),
                "activeDevicesCount": int(r["active_devices_count"]),
                "maxDevices": settings.max_devices_per_user,
                "activePlanCode": r["active_plan_code"],
                "subscriptionEndsAt": r["subscription_ends_at"],
                "isActive": bool(r["is_active"]),
                "createdAt": r["created_at"],
            }
            for r in rows
        ]
    }


def toggle_admin_user_active(
    admin_token_header: str | None,
    user_id: int,
    authorization: str | None = None,
) -> dict[str, Any]:
    _require_admin(admin_token_header, authorization)
    row = billing_repo.toggle_user_active(user_id)
    if not row:
        raise ServiceHttpError(404, "Пользователь не найден.")
    return {"id": row["id"], "email": row["email"], "isActive": bool(row["is_active"])}


def handle_yookassa_webhook(payload: dict[str, Any]) -> dict[str, Any]:
    if not settings.yookassa_shop_id or not settings.yookassa_secret_key:
        raise ServiceHttpError(503, "ЮKassa не настроена.")
    event = payload.get("event")
    payment_id = (payload.get("object") or {}).get("id")
    if not payment_id:
        raise ServiceHttpError(400, "Отсутствует object.id в webhook ЮKassa.")
    if event != "payment.succeeded":
        return {"ok": True, "ignored": True, "event": event}

    resp = httpx.get(
        f"https://api.yookassa.ru/v3/payments/{payment_id}",
        auth=(settings.yookassa_shop_id, settings.yookassa_secret_key),
        timeout=10.0,
    )
    resp.raise_for_status()
    payment = resp.json()
    if payment.get("status") != "succeeded" or payment.get("paid") is not True:
        raise ServiceHttpError(400, "Платёж не подтверждён в ЮKassa.")

    order_uid = (payment.get("metadata") or {}).get("order_uid")
    if not order_uid:
        raise ServiceHttpError(400, "В metadata платежа отсутствует order_uid.")

    order = billing_repo.get_order_by_uid(order_uid)
    if not order:
        raise ServiceHttpError(404, "Заказ не найден.")
    paid_rub = round(float((payment.get("amount") or {}).get("value") or 0))
    if paid_rub != int(order["amount_rub"]):
        raise ServiceHttpError(400, "Сумма платежа не совпадает с суммой заказа.")

    billing_repo.set_order_external_payment_id(order_uid, str(payment["id"]))
    result = billing_repo.confirm_order_and_grant_benefits(order_uid, confirmed_by=f"yookassa:{payment['id']}")
    if not result:
        raise ServiceHttpError(404, "Заказ не найден.")
    return result
