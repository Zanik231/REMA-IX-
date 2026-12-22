from typing import Any

from ..db import fetch_all, fetch_one, get_connection


def _plan_tier(code: str) -> str:
    for suffix in ("_6m", "_12m"):
        if code.endswith(suffix):
            return code[: -len(suffix)]
    return code


def list_active_plans() -> list[dict[str, Any]]:
    return fetch_all(
        """
        SELECT id, code, name, price_rub, duration_days, max_users, max_devices_per_user, exports_quota
        FROM plans
        WHERE is_active = TRUE
        ORDER BY price_rub ASC, id ASC
        """
    )


def get_plan_by_code(code: str) -> dict[str, Any] | None:
    return fetch_one(
        """
        SELECT id, code, name, price_rub, duration_days, max_users, max_devices_per_user, exports_quota
        FROM plans
        WHERE code = %s AND is_active = TRUE
        """,
        (code,),
    )


def get_primary_organization_for_user(user_id: int) -> dict[str, Any] | None:
    return fetch_one(
        """
        SELECT o.id, o.name, o.owner_user_id, om.role AS member_role, o.created_at
        FROM organization_members om
        JOIN organizations o ON o.id = om.organization_id
        LEFT JOIN subscriptions s
          ON s.organization_id = o.id
         AND s.status = 'active'
         AND (s.ends_at IS NULL OR s.ends_at > NOW())
        WHERE om.user_id = %s AND om.status = 'active'
        ORDER BY (s.id IS NOT NULL) DESC, (om.role = 'owner') DESC, o.id ASC
        LIMIT 1
        """,
        (user_id,),
    )


def get_owned_organization(user_id: int) -> dict[str, Any] | None:
    return fetch_one(
        """
        SELECT o.id, o.name, o.owner_user_id, om.role AS member_role, o.created_at
        FROM organizations o
        JOIN organization_members om ON om.organization_id = o.id
        WHERE o.owner_user_id = %s AND om.user_id = %s AND om.status = 'active'
        ORDER BY o.id ASC
        LIMIT 1
        """,
        (user_id, user_id),
    )


def get_active_org_subscription(organization_id: int) -> dict[str, Any] | None:
    return fetch_one(
        """
        SELECT s.id, s.organization_id, s.status, s.starts_at, s.ends_at,
               p.code AS plan_code, p.name AS plan_name, p.max_users, p.duration_days
        FROM subscriptions s
        JOIN plans p ON p.id = s.plan_id
        WHERE s.organization_id = %s
          AND s.status = 'active'
          AND (s.ends_at IS NULL OR s.ends_at > NOW())
        ORDER BY s.ends_at DESC NULLS LAST, s.id DESC
        LIMIT 1
        """,
        (organization_id,),
    )


def list_org_members(organization_id: int) -> list[dict[str, Any]]:
    return fetch_all(
        """
        SELECT om.user_id, u.email, u.full_name, om.role, om.status, om.joined_at
        FROM organization_members om
        JOIN users u ON u.id = om.user_id
        WHERE om.organization_id = %s AND om.status = 'active'
        ORDER BY (om.role = 'owner') DESC, om.joined_at ASC
        """,
        (organization_id,),
    )


def list_org_member_devices(organization_id: int) -> list[dict[str, Any]]:
    return fetch_all(
        """
        SELECT d.id, d.user_id, d.device_name, d.last_seen_at, d.is_active
        FROM user_devices d
        JOIN organization_members om ON om.user_id = d.user_id
        WHERE om.organization_id = %s AND om.status = 'active' AND d.is_active = TRUE
        ORDER BY d.user_id, d.last_seen_at DESC NULLS LAST, d.id DESC
        """,
        (organization_id,),
    )


def add_member_with_limit(organization_id: int, user_id: int, max_users: int | None) -> tuple[bool, int]:
    with get_connection() as connection:
        with connection.transaction():
            connection.execute("SELECT id FROM organizations WHERE id = %s FOR UPDATE", (organization_id,))
            existing = connection.execute(
                "SELECT id, status FROM organization_members WHERE organization_id = %s AND user_id = %s",
                (organization_id, user_id),
            ).fetchone()
            if existing and existing["status"] == "active":
                cnt = int(connection.execute(
                    "SELECT COUNT(*) AS cnt FROM organization_members WHERE organization_id = %s AND status = 'active'",
                    (organization_id,),
                ).fetchone()["cnt"])
                return True, cnt

            cnt = int(connection.execute(
                "SELECT COUNT(*) AS cnt FROM organization_members WHERE organization_id = %s AND status = 'active'",
                (organization_id,),
            ).fetchone()["cnt"])
            if max_users is not None and cnt >= max_users:
                return False, cnt

            if existing:
                connection.execute(
                    "UPDATE organization_members SET status = 'active', joined_at = NOW() WHERE id = %s",
                    (existing["id"],),
                )
            else:
                connection.execute(
                    """
                    INSERT INTO organization_members (organization_id, user_id, role, status)
                    VALUES (%s, %s, 'member', 'active')
                    """,
                    (organization_id, user_id),
                )
            return True, cnt + 1


def remove_org_member(organization_id: int, target_user_id: int) -> dict[str, Any] | None:
    with get_connection() as connection:
        with connection.transaction():
            return connection.execute(
                """
                UPDATE organization_members
                SET status = 'removed'
                WHERE organization_id = %s
                  AND user_id = %s
                  AND role <> 'owner'
                  AND status = 'active'
                RETURNING id, organization_id, user_id, role, status
                """,
                (organization_id, target_user_id),
            ).fetchone()


def create_payment_order(
    order_uid: str,
    user_id: int,
    organization_id: int | None,
    plan_id: int,
    amount_rub: int,
    payment_code: str,
    qr_payload: str,
) -> dict[str, Any]:
    with get_connection() as connection:
        with connection.transaction():
            return connection.execute(
                """
                INSERT INTO payment_orders (
                    order_uid, user_id, organization_id, plan_id,
                    amount_rub, payment_method, payment_code, qr_payload, status
                )
                VALUES (%s, %s, %s, %s, %s, 'sbp_qr', %s, %s, 'pending')
                RETURNING id, order_uid, user_id, organization_id, plan_id,
                          amount_rub, payment_method, payment_code, qr_payload, status,
                          user_marked_paid_at, confirmed_at, created_at
                """,
                (order_uid, user_id, organization_id, plan_id, amount_rub, payment_code, qr_payload),
            ).fetchone()


def set_order_external_payment_id(order_uid: str, external_payment_id: str) -> None:
    with get_connection() as connection:
        with connection.transaction():
            connection.execute(
                "UPDATE payment_orders SET external_payment_id = %s WHERE order_uid = %s",
                (external_payment_id, order_uid),
            )


def get_order_by_uid(order_uid: str) -> dict[str, Any] | None:
    return fetch_one(
        """
        SELECT po.*, p.code AS plan_code, p.name AS plan_name
        FROM payment_orders po
        JOIN plans p ON p.id = po.plan_id
        WHERE po.order_uid = %s
        """,
        (order_uid,),
    )


def list_user_orders(user_id: int) -> list[dict[str, Any]]:
    return fetch_all(
        """
        SELECT po.order_uid, po.amount_rub, po.payment_method, po.payment_code,
               po.qr_payload, po.status, po.user_marked_paid_at, po.confirmed_at, po.created_at,
               p.code AS plan_code, p.name AS plan_name
        FROM payment_orders po
        JOIN plans p ON p.id = po.plan_id
        WHERE po.user_id = %s
        ORDER BY po.created_at DESC, po.id DESC
        LIMIT 50
        """,
        (user_id,),
    )


def delete_user_order(user_id: int, order_uid: str) -> dict[str, Any] | None:
    """Удаляет заказ пользователя, пока он не оплачен и не подтверждён."""
    with get_connection() as connection:
        with connection.transaction():
            return connection.execute(
                """
                DELETE FROM payment_orders
                WHERE order_uid = %s AND user_id = %s AND status <> 'paid'
                RETURNING order_uid, status
                """,
                (order_uid, user_id),
            ).fetchone()


def mark_order_awaiting_confirm(order_uid: str, user_id: int) -> dict[str, Any] | None:
    with get_connection() as connection:
        with connection.transaction():
            return connection.execute(
                """
                UPDATE payment_orders po
                SET status = 'awaiting_confirm',
                    user_marked_paid_at = COALESCE(po.user_marked_paid_at, NOW())
                FROM plans p
                WHERE po.plan_id = p.id
                  AND po.order_uid = %s
                  AND po.user_id = %s
                  AND po.status IN ('pending', 'awaiting_confirm')
                RETURNING po.order_uid, po.status, po.user_marked_paid_at,
                          po.amount_rub, po.payment_code, p.code AS plan_code
                """,
                (order_uid, user_id),
            ).fetchone()


def confirm_order_and_grant_benefits(order_uid: str, confirmed_by: str) -> dict[str, Any] | None:
    with get_connection() as connection:
        with connection.transaction():
            order = connection.execute(
                """
                SELECT po.*, p.code AS plan_code, p.name AS plan_name, p.duration_days, p.exports_quota
                FROM payment_orders po
                JOIN plans p ON p.id = po.plan_id
                WHERE po.order_uid = %s
                FOR UPDATE OF po
                """,
                (order_uid,),
            ).fetchone()
            if not order:
                return None

            if order["status"] == "paid":
                return {
                    "alreadyPaid": True,
                    "orderUid": order["order_uid"],
                    "status": "paid",
                    "planCode": order["plan_code"],
                }

            connection.execute(
                """
                UPDATE payment_orders
                SET status = 'paid',
                    confirmed_at = NOW(),
                    confirmed_by = %s
                WHERE id = %s
                """,
                (confirmed_by, order["id"]),
            )

            granted: dict[str, Any]
            if order["plan_code"] == "single_export":
                quota = int(order["exports_quota"] or 1)
                user = connection.execute(
                    """
                    UPDATE users
                    SET paid_exports_left = paid_exports_left + %s, updated_at = NOW()
                    WHERE id = %s
                    RETURNING paid_exports_left
                    """,
                    (quota, order["user_id"]),
                ).fetchone()
                granted = {"type": "single_export", "paidExportsLeft": int(user["paid_exports_left"])}
            else:
                duration_days = int(order["duration_days"] or 30)
                org_id = order["organization_id"]
                if org_id is None:
                    org_row = connection.execute(
                        "SELECT id FROM organizations WHERE owner_user_id = %s ORDER BY id ASC LIMIT 1",
                        (order["user_id"],),
                    ).fetchone()
                    org_id = org_row["id"]

                existing_sub = connection.execute(
                    """
                    SELECT s.id, s.ends_at, p.code AS plan_code
                    FROM subscriptions s
                    JOIN plans p ON p.id = s.plan_id
                    WHERE s.organization_id = %s
                      AND s.status = 'active'
                      AND s.ends_at > NOW()
                    ORDER BY s.ends_at DESC, s.id DESC
                    LIMIT 1
                    """,
                    (org_id,),
                ).fetchone()

                connection.execute(
                    """
                    UPDATE subscriptions
                    SET status = 'expired'
                    WHERE organization_id = %s AND status = 'active'
                    """,
                    (org_id,),
                )

                same_tier = bool(
                    existing_sub and _plan_tier(existing_sub["plan_code"]) == _plan_tier(order["plan_code"])
                )
                base_end = existing_sub["ends_at"] if same_tier else None

                if base_end is not None:
                    sub = connection.execute(
                        """
                        INSERT INTO subscriptions (
                            organization_id, plan_id, status, starts_at, ends_at, created_by_user_id
                        )
                        VALUES (%s, %s, 'active', NOW(), %s + (%s * INTERVAL '1 day'), %s)
                        RETURNING id, organization_id, status, starts_at, ends_at
                        """,
                        (org_id, order["plan_id"], base_end, duration_days, order["user_id"]),
                    ).fetchone()
                else:
                    sub = connection.execute(
                        """
                        INSERT INTO subscriptions (
                            organization_id, plan_id, status, starts_at, ends_at, created_by_user_id
                        )
                        VALUES (%s, %s, 'active', NOW(), NOW() + (%s * INTERVAL '1 day'), %s)
                        RETURNING id, organization_id, status, starts_at, ends_at
                        """,
                        (org_id, order["plan_id"], duration_days, order["user_id"]),
                    ).fetchone()

                granted = {
                    "type": "subscription",
                    "subscriptionId": sub["id"],
                    "organizationId": sub["organization_id"],
                    "startsAt": sub["starts_at"],
                    "endsAt": sub["ends_at"],
                }

            return {
                "alreadyPaid": False,
                "orderUid": order["order_uid"],
                "status": "paid",
                "planCode": order["plan_code"],
                "granted": granted,
            }


def list_orders_for_admin(status_filter: str | None = None, only_open: bool = False) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if only_open:
        clauses.append("po.status IN ('awaiting_confirm', 'pending')")
    elif status_filter and status_filter != "all":
        clauses.append("po.status = %s")
        params.append(status_filter)

    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    return fetch_all(
        f"""
        SELECT po.order_uid, po.amount_rub, po.payment_method, po.payment_code,
               po.status, po.user_marked_paid_at, po.confirmed_at, po.confirmed_by,
               po.created_at, u.email AS buyer_email, p.code AS plan_code, p.name AS plan_name
        FROM payment_orders po
        JOIN users u ON u.id = po.user_id
        JOIN plans p ON p.id = po.plan_id
        {where_sql}
        ORDER BY (po.status = 'awaiting_confirm') DESC,
                 (po.status = 'pending') DESC,
                 po.created_at DESC,
                 po.id DESC
        LIMIT 150
        """,
        params,
    )


def list_users_for_admin() -> list[dict[str, Any]]:
    return fetch_all(
        """
        SELECT u.id, u.email, u.full_name, u.email_verified, u.demo_exports_left,
               u.paid_exports_left, u.is_active, u.created_at,
               (
                   SELECT COUNT(*) FROM user_devices ud
                   WHERE ud.user_id = u.id AND ud.is_active = TRUE
               ) AS active_devices_count,
               sub.plan_code AS active_plan_code,
               sub.ends_at AS subscription_ends_at
        FROM users u
        LEFT JOIN LATERAL (
            SELECT p.code AS plan_code, s.ends_at
            FROM organization_members om
            JOIN subscriptions s ON s.organization_id = om.organization_id
            JOIN plans p ON p.id = s.plan_id
            WHERE om.user_id = u.id
              AND om.status = 'active'
              AND s.status = 'active'
              AND (s.ends_at IS NULL OR s.ends_at > NOW())
            ORDER BY s.ends_at DESC NULLS LAST, s.id DESC
            LIMIT 1
        ) sub ON TRUE
        ORDER BY u.created_at DESC, u.id DESC
        LIMIT 200
        """
    )


def toggle_user_active(user_id: int) -> dict[str, Any] | None:
    with get_connection() as connection:
        with connection.transaction():
            return connection.execute(
                """
                UPDATE users
                SET is_active = NOT is_active, updated_at = NOW()
                WHERE id = %s
                RETURNING id, email, is_active
                """,
                (user_id,),
            ).fetchone()
