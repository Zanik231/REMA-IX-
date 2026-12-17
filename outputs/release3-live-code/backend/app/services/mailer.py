import html
import logging
import os
import smtplib
from email.message import EmailMessage
from email.utils import formataddr

from ..config import settings

logger = logging.getLogger(__name__)

_SUBJECTS = {
    "verify_email": "Подтверждение почты — Ocenshik-plus",
    "magic_login": "Одноразовая ссылка для входа — Ocenshik-plus",
    "password_reset": "Сброс пароля — Ocenshik-plus",
    "org_invite": "Приглашение в команду — Ocenshik-plus",
}

_HEADINGS = {
    "verify_email": "Подтвердите ваш email",
    "magic_login": "Вход в Ocenshik-plus",
    "password_reset": "Сброс пароля в Ocenshik-plus",
    "org_invite": "Вас пригласили в команду Ocenshik-plus",
}

_BUTTONS = {
    "verify_email": "Подтвердить email",
    "magic_login": "Войти в аккаунт",
    "password_reset": "Сбросить пароль",
    "org_invite": "Принять приглашение",
}


def is_smtp_ready() -> bool:
    return bool(
        settings.smtp_enabled
        and settings.smtp_host
        and settings.smtp_user
        and settings.smtp_password
        and settings.smtp_from
    )


def send_auth_link_email(
    *,
    to_email: str,
    purpose: str,
    link_url: str,
    ttl_minutes: int,
    org_name: str | None = None,
) -> bool:
    if os.getenv("PYTEST_CURRENT_TEST"):
        return False
    if not is_smtp_ready():
        logger.info("SMTP is disabled or incomplete; email to %s skipped.", to_email)
        return False

    subject = _SUBJECTS.get(purpose, "Ссылка для входа — Ocenshik-plus")
    heading = _HEADINGS.get(purpose, "Ссылка Ocenshik-plus")
    btn_text = _BUTTONS.get(purpose, "Перейти по ссылке")
    extra_text = f"\nОрганизация: {org_name}\n" if org_name else "\n"
    extra_html = (
        f"<p style='margin:0 0 12px;color:#334155;'>Организация: <b>{html.escape(org_name)}</b></p>"
        if org_name
        else ""
    )

    text_body = (
        f"{heading}\n{extra_text}"
        f"Перейдите по одноразовой ссылке (действует {ttl_minutes} мин.):\n{link_url}\n\n"
        f"Если вы не запрашивали это письмо, просто проигнорируйте его."
    )
    safe_url = html.escape(link_url, quote=True)
    html_body = f"""<!doctype html>
<html lang="ru"><body style="font-family:Arial,sans-serif;background:#f8fafc;padding:24px;color:#0f172a;">
<div style="max-width:520px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;border-radius:10px;padding:24px;">
  <h2 style="margin:0 0 12px;font-size:20px;">{html.escape(heading)}</h2>
  {extra_html}
  <p style="margin:0 0 20px;color:#334155;">Ссылка одноразовая и действует {ttl_minutes} минут.</p>
  <p style="margin:0 0 20px;">
    <a href="{safe_url}" style="display:inline-block;background:#0f172a;color:#ffffff;text-decoration:none;padding:12px 20px;border-radius:6px;font-weight:bold;">
      {html.escape(btn_text)}
    </a>
  </p>
  <p style="margin:0;font-size:12px;color:#64748b;word-break:break-all;">Или скопируйте ссылку: {safe_url}</p>
</div></body></html>"""

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((settings.smtp_from_name, settings.smtp_from))
    msg["To"] = to_email
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")

    try:
        if settings.smtp_use_ssl or settings.smtp_port == 465:
            with smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=12) as smtp:
                smtp.login(settings.smtp_user, settings.smtp_password)
                smtp.send_message(msg)
        else:
            with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=12) as smtp:
                smtp.ehlo()
                smtp.starttls()
                smtp.ehlo()
                smtp.login(settings.smtp_user, settings.smtp_password)
                smtp.send_message(msg)
        logger.info("Sent %s email to %s", purpose, to_email)
        return True
    except Exception:
        logger.exception("Failed to send %s email to %s", purpose, to_email)
        return False

def send_admin_order_notification(
    *,
    buyer_email: str,
    order_uid: str,
    payment_code: str,
    plan_code: str,
    amount_rub: int,
) -> bool:
    if os.getenv("PYTEST_CURRENT_TEST"):
        return False
    target = settings.admin_notify_email
    if not is_smtp_ready() or not target:
        return False

    admin_url = f"{settings.app_public_url}{settings.admin_ui_path}"
    text_body = (
        f"Пользователь {buyer_email} отметил оплату заказа.\n"
        f"Заказ: {order_uid}\n"
        f"Код платежа: {payment_code}\n"
        f"Тариф: {plan_code}\n"
        f"Сумма: {amount_rub} ₽\n\n"
        f"Подтвердить оплату: {admin_url}\n"
    )
    msg = EmailMessage()
    msg["Subject"] = f"Новая оплата СБП {payment_code} ({amount_rub} ₽) — Ocenshik-plus"
    msg["From"] = formataddr((settings.smtp_from_name, settings.smtp_from))
    msg["To"] = target
    msg.set_content(text_body)
    try:
        if settings.smtp_use_ssl or settings.smtp_port == 465:
            with smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=12) as smtp:
                smtp.login(settings.smtp_user, settings.smtp_password)
                smtp.send_message(msg)
        else:
            with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=12) as smtp:
                smtp.ehlo()
                smtp.starttls()
                smtp.ehlo()
                smtp.login(settings.smtp_user, settings.smtp_password)
                smtp.send_message(msg)
        return True
    except Exception:
        logger.exception("Failed to send admin notification for order %s", order_uid)
        return False