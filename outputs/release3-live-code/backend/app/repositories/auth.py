from typing import Any

from psycopg.types.json import Jsonb

from ..db import execute, fetch_all, fetch_one, get_connection


def get_user_by_email(email: str) -> dict[str, Any] | None:
    return fetch_one(
        """
        SELECT id, email, password_hash, full_name, role, email_verified,
               demo_exports_left, paid_exports_left, is_active, created_at, updated_at
        FROM users
        WHERE LOWER(email) = LOWER(%s)
        """,
        (email,),
    )


def get_user_by_id(user_id: int) -> dict[str, Any] | None:
    return fetch_one(
        """
        SELECT id, email, password_hash, full_name, role, email_verified,
               demo_exports_left, paid_exports_left, is_active, created_at, updated_at
        FROM users
        WHERE id = %s
        """,
        (user_id,),
    )


def create_user_with_personal_org(
    email: str,
    password_hash: str,
    full_name: str | None,
    email_verified: bool = False,
) -> dict[str, Any]:
    with get_connection() as connection:
        with connection.transaction():
            user = connection.execute(
                """
                INSERT INTO users (email, password_hash, full_name, email_verified)
                VALUES (LOWER(%s), %s, %s, %s)
                RETURNING id, email, password_hash, full_name, role, email_verified,
                          demo_exports_left, paid_exports_left, is_active, created_at, updated_at
                """,
                (email, password_hash, full_name, email_verified),
            ).fetchone()
            org_name = full_name.strip() if full_name and full_name.strip() else email.split("@")[0]
            org = connection.execute(
                """
                INSERT INTO organizations (name, owner_user_id)
                VALUES (%s, %s)
                RETURNING id
                """,
                (org_name, user["id"]),
            ).fetchone()
            connection.execute(
                """
                INSERT INTO organization_members (organization_id, user_id, role, status)
                VALUES (%s, %s, 'owner', 'active')
                """,
                (org["id"], user["id"]),
            )
            return user


def cleanup_expired_auth_links() -> int:
    return execute(
        """
        DELETE FROM auth_links
        WHERE expires_at <= NOW() - INTERVAL '1 hour'
           OR (used_at IS NOT NULL AND used_at <= NOW() - INTERVAL '7 days')
        """
    )


def delete_auth_link_by_id(link_id: int) -> None:
    execute("DELETE FROM auth_links WHERE id = %s", (link_id,))


def invalidate_unused_links(email: str, purpose: str, except_id: int | None = None) -> None:
    if except_id is not None:
        execute(
            """
            UPDATE auth_links
            SET used_at = NOW()
            WHERE LOWER(email) = LOWER(%s)
              AND purpose = %s
              AND used_at IS NULL
              AND id <> %s
            """,
            (email, purpose, except_id),
        )
    else:
        execute(
            """
            UPDATE auth_links
            SET used_at = NOW()
            WHERE LOWER(email) = LOWER(%s)
              AND purpose = %s
              AND used_at IS NULL
            """,
            (email, purpose),
        )


def get_latest_pending_registration_link(email: str) -> dict[str, Any] | None:
    return fetch_one(
        """
        SELECT id, email, payload, expires_at, created_at
        FROM auth_links
        WHERE LOWER(email) = LOWER(%s)
          AND purpose = 'verify_email'
          AND user_id IS NULL
          AND used_at IS NULL
          AND expires_at > NOW()
          AND COALESCE((payload->>'pending_registration')::boolean, FALSE) = TRUE
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (email,),
    )


def get_latest_link_elapsed_seconds(email: str, purpose: str) -> float | None:
    row = fetch_one(
        """
        SELECT EXTRACT(EPOCH FROM (NOW() - created_at)) AS elapsed_seconds
        FROM auth_links
        WHERE LOWER(email) = LOWER(%s) AND purpose = %s
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (email, purpose),
    )
    if not row or row["elapsed_seconds"] is None:
        return None
    return float(row["elapsed_seconds"])


def create_auth_link(
    user_id: int | None,
    email: str,
    purpose: str,
    token_hash: str,
    ttl_minutes: int,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    with get_connection() as connection:
        with connection.transaction():
            return connection.execute(
                """
                INSERT INTO auth_links (user_id, email, purpose, token_hash, payload, expires_at)
                VALUES (%s, LOWER(%s), %s, %s, %s, NOW() + (%s * INTERVAL '1 minute'))
                RETURNING id, user_id, email, purpose, expires_at, used_at, created_at
                """,
                (user_id, email, purpose, token_hash, Jsonb(payload or {}), ttl_minutes),
            ).fetchone()


def get_auth_link_status(token_hash: str) -> dict[str, Any] | None:
    return fetch_one(
        """
        SELECT id, user_id, email, purpose, payload, expires_at, used_at, created_at,
               (expires_at <= NOW()) AS is_expired
        FROM auth_links
        WHERE token_hash = %s
        """,
        (token_hash,),
    )


def consume_auth_link(token_hash: str) -> dict[str, Any] | None:
    with get_connection() as connection:
        with connection.transaction():
            return connection.execute(
                """
                UPDATE auth_links
                SET used_at = NOW()
                WHERE token_hash = %s
                  AND used_at IS NULL
                  AND expires_at > NOW()
                RETURNING id, user_id, email, purpose, payload, expires_at, used_at, created_at
                """,
                (token_hash,),
            ).fetchone()


def mark_user_verified(user_id: int) -> dict[str, Any] | None:
    with get_connection() as connection:
        with connection.transaction():
            return connection.execute(
                """
                UPDATE users
                SET email_verified = TRUE, updated_at = NOW()
                WHERE id = %s
                RETURNING id, email, password_hash, full_name, role, email_verified,
                          demo_exports_left, paid_exports_left, is_active, created_at, updated_at
                """,
                (user_id,),
            ).fetchone()


def update_user_password(user_id: int, password_hash: str) -> dict[str, Any] | None:
    with get_connection() as connection:
        with connection.transaction():
            return connection.execute(
                """
                UPDATE users
                SET password_hash = %s, email_verified = TRUE, updated_at = NOW()
                WHERE id = %s
                RETURNING id, email, password_hash, full_name, role, email_verified,
                          demo_exports_left, paid_exports_left, is_active, created_at, updated_at
                """,
                (password_hash, user_id),
            ).fetchone()


def list_active_devices(user_id: int) -> list[dict[str, Any]]:
    return fetch_all(
        """
        SELECT id, user_id, device_name, user_agent, last_ip, is_active, last_seen_at, created_at
        FROM user_devices
        WHERE user_id = %s AND is_active = TRUE
        ORDER BY created_at ASC, id ASC
        """,
        (user_id,),
    )


def create_device_with_limit(
    user_id: int,
    device_name: str,
    device_key_hash: str,
    user_agent: str | None,
    last_ip: str | None,
    max_devices: int,
) -> tuple[dict[str, Any] | None, int]:
    """Lock user row, verify active device slot limit, and insert new device."""
    with get_connection() as connection:
        with connection.transaction():
            connection.execute("SELECT id FROM users WHERE id = %s FOR UPDATE", (user_id,))
            existing = connection.execute(
                """
                SELECT id, user_id, device_name, user_agent, last_ip, is_active, last_seen_at, created_at
                FROM user_devices
                WHERE user_id = %s AND device_key_hash = %s AND is_active = TRUE
                LIMIT 1
                """,
                (user_id, device_key_hash),
            ).fetchone()
            count_row = connection.execute(
                "SELECT COUNT(*) AS cnt FROM user_devices WHERE user_id = %s AND is_active = TRUE",
                (user_id,),
            ).fetchone()
            active_count = int(count_row["cnt"])
            if existing:
                # Тот же браузер уже привязан (двойной запрос, повтор после ошибки) —
                # возвращаем существующую запись, чтобы не тратить слот.
                return existing, active_count
            if active_count >= max_devices:
                return None, active_count

            device = connection.execute(
                """
                INSERT INTO user_devices (user_id, device_name, device_key_hash, user_agent, last_ip, is_active)
                VALUES (%s, %s, %s, %s, %s, TRUE)
                RETURNING id, user_id, device_name, user_agent, last_ip, is_active, last_seen_at, created_at
                """,
                (user_id, device_name, device_key_hash, user_agent, last_ip),
            ).fetchone()
            return device, active_count + 1


def revoke_device(user_id: int, device_id: int) -> dict[str, Any] | None:
    with get_connection() as connection:
        with connection.transaction():
            return connection.execute(
                """
                UPDATE user_devices
                SET is_active = FALSE, revoked_at = NOW()
                WHERE id = %s AND user_id = %s AND is_active = TRUE
                RETURNING id, user_id, device_name, is_active, revoked_at
                """,
                (device_id, user_id),
            ).fetchone()


def get_active_device_by_id(user_id: int, device_id: int) -> dict[str, Any] | None:
    return fetch_one(
        """
        SELECT id, user_id, device_name, is_active, last_seen_at, created_at
        FROM user_devices
        WHERE id = %s AND user_id = %s AND is_active = TRUE
        """,
        (device_id, user_id),
    )


def get_active_device_by_key_hash(user_id: int, device_key_hash: str) -> dict[str, Any] | None:
    return fetch_one(
        """
        SELECT id, user_id, device_name, is_active, last_seen_at, created_at
        FROM user_devices
        WHERE user_id = %s AND device_key_hash = %s AND is_active = TRUE
        """,
        (user_id, device_key_hash),
    )


def get_any_active_device_by_key_hash(device_key_hash: str) -> dict[str, Any] | None:
    return fetch_one(
        """
        SELECT id, user_id, device_name, is_active, last_seen_at, created_at
        FROM user_devices
        WHERE device_key_hash = %s AND is_active = TRUE
        """,
        (device_key_hash,),
    )


def touch_device(device_id: int) -> None:
    execute("UPDATE user_devices SET last_seen_at = NOW() WHERE id = %s", (device_id,))


def get_active_subscription_summary(user_id: int) -> dict[str, Any] | None:
    return fetch_one(
        """
        SELECT s.id, p.code AS plan_code, p.name AS plan_name, s.status, s.starts_at, s.ends_at
        FROM organization_members om
        JOIN subscriptions s ON s.organization_id = om.organization_id
        JOIN plans p ON p.id = s.plan_id
        WHERE om.user_id = %s
          AND om.status = 'active'
          AND s.status = 'active'
          AND (s.ends_at IS NULL OR s.ends_at > NOW())
        ORDER BY s.ends_at DESC NULLS LAST, s.id DESC
        LIMIT 1
        """,
        (user_id,),
    )