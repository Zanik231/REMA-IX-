import os
import uuid
from typing import NamedTuple

import pytest
from fastapi.testclient import TestClient
from app.config import settings
from app.db import get_connection
from app.main import app
from app.services import cache

os.environ["SMTP_ENABLED"] = "false"
os.environ["AUTH_DEV_RETURN_LINKS"] = "true"
os.environ["AUTH_REQUIRED_FOR_DATA"] = "false"


DEFAULT_PASSWORD = "StrongKey7#9"


class RegisteredUser(NamedTuple):
    email: str
    access_token: str
    id: int


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def admin_headers():
    return {"X-Admin-Token": settings.admin_token}


@pytest.fixture(autouse=True)
def _reset_geo_cache():
    cache.invalidate("geo:")
    yield


@pytest.fixture
def cleanup_users():
    emails: list[str] = []
    yield emails
    _cleanup(emails)



def register_user(client: TestClient, prefix: str) -> RegisteredUser:
    email = f"{prefix}_{uuid.uuid4().hex[:8]}@example.com"
    r1 = client.post(
        "/api/auth/register",
        json={"email": email, "password": DEFAULT_PASSWORD, "fullName": "Smoke"},
    )
    assert r1.status_code == 201, r1.text
    r2 = client.post("/api/auth/links/consume", json={"token": r1.json()["link"]["devToken"]})
    assert r2.status_code == 200, r2.text
    return RegisteredUser(email, r2.json()["accessToken"], r2.json()["user"]["id"])


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _cleanup(emails: list[str]) -> None:
    if not emails:
        return
    with get_connection() as conn:
        with conn.transaction():
            uids = [
                r["id"]
                for r in conn.execute(
                    "SELECT id FROM users WHERE email = ANY(%s)", (emails,)
                ).fetchall()
            ]
            if not uids:
                conn.execute("DELETE FROM auth_links WHERE email = ANY(%s)", (emails,))
                return
            oids = [
                r["id"]
                for r in conn.execute(
                    "SELECT id FROM organizations WHERE owner_user_id = ANY(%s)",
                    (uids,),
                ).fetchall()
            ]
            conn.execute("DELETE FROM export_logs WHERE user_id = ANY(%s)", (uids,))
            conn.execute("DELETE FROM payment_orders WHERE user_id = ANY(%s)", (uids,))
            if oids:
                conn.execute(
                    "DELETE FROM subscriptions WHERE organization_id = ANY(%s)",
                    (oids,),
                )
                conn.execute(
                    "DELETE FROM organization_members WHERE organization_id = ANY(%s)",
                    (oids,),
                )
            conn.execute(
                "DELETE FROM organization_members WHERE user_id = ANY(%s)", (uids,)
            )
            conn.execute("DELETE FROM user_devices WHERE user_id = ANY(%s)", (uids,))
            conn.execute(
                "DELETE FROM auth_links WHERE user_id = ANY(%s) OR email = ANY(%s)",
                (uids, emails),
            )
            if oids:
                conn.execute("DELETE FROM organizations WHERE id = ANY(%s)", (oids,))
            conn.execute("DELETE FROM users WHERE id = ANY(%s)", (uids,))
