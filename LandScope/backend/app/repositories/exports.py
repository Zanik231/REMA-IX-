from typing import Any

from psycopg.types.json import Jsonb

from ..db import fetch_all, get_connection


def charge_export_and_log(
    user_id: int,
    device_id: int | None,
    export_type: str,
    rows_count: int,
    filters_json: dict[str, Any],
) -> dict[str, Any] | None:
    """Atomically verify & deduct export quota (subscription -> demo -> paid_single) and log export."""
    with get_connection() as connection:
        with connection.transaction():
            user = connection.execute(
                """
                SELECT id, demo_exports_left, paid_exports_left
                FROM users
                WHERE id = %s
                FOR UPDATE
                """,
                (user_id,),
            ).fetchone()
            if not user:
                return None

            sub = connection.execute(
                """
                SELECT s.id, s.organization_id
                FROM organization_members om
                JOIN subscriptions s ON s.organization_id = om.organization_id
                WHERE om.user_id = %s
                  AND om.status = 'active'
                  AND s.status = 'active'
                  AND (s.ends_at IS NULL OR s.ends_at > NOW())
                ORDER BY s.ends_at DESC NULLS LAST, s.id DESC
                LIMIT 1
                """,
                (user_id,),
            ).fetchone()

            org_id: int | None = None
            demo_left = int(user["demo_exports_left"])
            paid_left = int(user["paid_exports_left"])

            if sub:
                charge_source = "subscription"
                org_id = int(sub["organization_id"])
            elif demo_left > 0:
                updated = connection.execute(
                    """
                    UPDATE users
                    SET demo_exports_left = demo_exports_left - 1, updated_at = NOW()
                    WHERE id = %s
                    RETURNING demo_exports_left, paid_exports_left
                    """,
                    (user_id,),
                ).fetchone()
                charge_source = "demo"
                demo_left = int(updated["demo_exports_left"])
                paid_left = int(updated["paid_exports_left"])
            elif paid_left > 0:
                updated = connection.execute(
                    """
                    UPDATE users
                    SET paid_exports_left = paid_exports_left - 1, updated_at = NOW()
                    WHERE id = %s
                    RETURNING demo_exports_left, paid_exports_left
                    """,
                    (user_id,),
                ).fetchone()
                charge_source = "paid_single"
                demo_left = int(updated["demo_exports_left"])
                paid_left = int(updated["paid_exports_left"])
            else:
                return None

            connection.execute(
                """
                INSERT INTO export_logs (
                    user_id, organization_id, device_id, export_type, rows_count, charge_source, filters_json
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (user_id, org_id, device_id, export_type, rows_count, charge_source, Jsonb(filters_json)),
            )

            return {
                "chargeSource": charge_source,
                "demoExportsLeft": demo_left,
                "paidExportsLeft": paid_left,
            }


def list_user_export_logs(user_id: int) -> list[dict[str, Any]]:
    return fetch_all(
        """
        SELECT id, export_type, rows_count, charge_source, created_at
        FROM export_logs
        WHERE user_id = %s
        ORDER BY created_at DESC, id DESC
        LIMIT 50
        """,
        (user_id,),
    )