import os
import uuid

import pytest
from fastapi.testclient import TestClient

# Keep pytest hermetic: no real email delivery, dev links enabled so the
# registration flow can be completed without an inbox.
os.environ["SMTP_ENABLED"] = "false"
os.environ["AUTH_DEV_RETURN_LINKS"] = "true"
os.environ["AUTH_REQUIRED_FOR_DATA"] = "false"

from app.config import settings
from app.db import get_connection
from app.main import app
from app.services import cache, geocoder


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _cleanup(emails: list[str]) -> None:
    if not emails:
        return
    with get_connection() as conn:
        with conn.transaction():
            uids = [r["id"] for r in conn.execute("SELECT id FROM users WHERE email = ANY(%s)", (emails,)).fetchall()]
            if uids:
                oids = [r["id"] for r in conn.execute("SELECT id FROM organizations WHERE owner_user_id = ANY(%s)", (uids,)).fetchall()]
                conn.execute("DELETE FROM export_logs WHERE user_id = ANY(%s)", (uids,))
                conn.execute("DELETE FROM payment_orders WHERE user_id = ANY(%s)", (uids,))
                if oids:
                    conn.execute("DELETE FROM subscriptions WHERE organization_id = ANY(%s)", (oids,))
                    conn.execute("DELETE FROM organization_members WHERE organization_id = ANY(%s)", (oids,))
                conn.execute("DELETE FROM organization_members WHERE user_id = ANY(%s)", (uids,))
                conn.execute("DELETE FROM user_devices WHERE user_id = ANY(%s)", (uids,))
                conn.execute("DELETE FROM auth_links WHERE user_id = ANY(%s) OR email = ANY(%s)", (uids, emails))
                if oids:
                    conn.execute("DELETE FROM organizations WHERE id = ANY(%s)", (oids,))
                conn.execute("DELETE FROM users WHERE id = ANY(%s)", (uids,))
            else:
                conn.execute("DELETE FROM auth_links WHERE email = ANY(%s)", (emails,))


def _reg(c: TestClient, prefix: str) -> tuple[str, str, int]:
    email = f"{prefix}_{uuid.uuid4().hex[:8]}@example.com"
    r1 = c.post("/api/auth/register", json={"email": email, "password": "Password123!", "fullName": "Smoke"})
    assert r1.status_code == 201, r1.text
    r2 = c.post("/api/auth/links/consume", json={"token": r1.json()["link"]["devToken"]})
    assert r2.status_code == 200, r2.text
    return email, r2.json()["accessToken"], r2.json()["user"]["id"]

def test_legacy_endpoints(client: TestClient):
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/report/total-count?section=land").status_code == 200
    assert "regions" in client.get("/api/meta/filters?section=land").json()
    assert isinstance(client.get("/api/catalog/commercial").json(), list)
    assert "items" in client.post("/api/listings", json={"section": "land", "page": 1, "pageSize": 5}).json()
    assert isinstance(client.post("/api/analog/find", json={"section": "land"}).json(), list)
    assert client.post("/api/report/calculate", json={"start": "2026-08-01", "end": "2026-11-30", "section": "land"}).status_code == 200


def test_auth_cooldown_and_devices(client: TestClient):
    emails = []
    try:
        email, tok, _ = _reg(client, "s_dev")
        emails.append(email)
        h = {"Authorization": f"Bearer {tok}"}
        assert client.post("/api/auth/links/request", json={"email": email, "purpose": "magic_login"}).status_code == 200
        assert client.post("/api/auth/links/request", json={"email": email, "purpose": "magic_login"}).status_code == 429
        d1 = client.post("/api/devices", headers=h, json={"deviceName": "PC1"})
        d2 = client.post("/api/devices", headers=h, json={"deviceName": "PC2"})
        assert d1.status_code == 201 and d2.status_code == 201
        assert client.post("/api/devices", headers=h, json={"deviceName": "PC3"}).status_code == 409
        assert client.delete(f"/api/devices/{d1.json()['device']['id']}", headers=h).status_code == 200
        assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {d1.json()['deviceToken']}"}).status_code == 401
        assert client.get("/api/auth/me", headers={**h, "X-Device-Key": d1.json()["deviceKey"]}).status_code == 401
        assert client.post("/api/devices", headers=h, json={"deviceName": "PC4"}).status_code == 201
    finally:
        _cleanup(emails)


def test_exports_and_sbp_billing(client: TestClient):
    emails = []
    try:
        email, tok, _ = _reg(client, "s_exp")
        emails.append(email)
        h = {"Authorization": f"Bearer {tok}"}
        assert client.post("/api/exports/catalog/xlsx", headers=h, json={"section": "land"}).status_code == 401
        dev = client.post("/api/devices", headers=h, json={"deviceName": "Export-PC"})
        assert dev.status_code == 201
        hd = {"Authorization": f"Bearer {dev.json()['deviceToken']}"}
        for _ in range(4):
            assert client.post("/api/exports/catalog/xlsx", headers=hd, json={"section": "land"}).status_code == 200
        assert client.post("/api/exports/report/csv", headers=hd, json={"start": "2026-08-01", "end": "2026-11-30", "section": "land"}).status_code == 200
        assert client.post("/api/exports/catalog/xlsx", headers=hd, json={"section": "land"}).status_code == 402
        uid = client.post("/api/billing/orders", headers=h, json={"planCode": "team_3"}).json()["orderUid"]
        assert client.post(f"/api/billing/orders/{uid}/mark-paid", headers=h).status_code == 200
        assert client.post(f"/api/billing/orders/{uid}/confirm", headers={"X-Admin-Token": settings.admin_token}).status_code == 200
        r7 = client.post("/api/exports/catalog/xlsx", headers=hd, json={"section": "commercial"})
        assert r7.status_code == 200 and r7.headers.get("x-export-charge-source") == "subscription"
    finally:
        _cleanup(emails)


def test_org_invite_flow(client: TestClient):
    emails = []
    try:
        e1, t1, _ = _reg(client, "s_own")
        e2, t2, id2 = _reg(client, "s_mem")
        emails.extend([e1, e2])
        h1, h2 = {"Authorization": f"Bearer {t1}"}, {"Authorization": f"Bearer {t2}"}
        uid = client.post("/api/billing/orders", headers=h1, json={"planCode": "team_3"}).json()["orderUid"]
        client.post(f"/api/billing/orders/{uid}/confirm", headers={"X-Admin-Token": settings.admin_token})
        inv = client.post("/api/org/invite", headers=h1, json={"email": e2})
        assert inv.status_code == 200
        assert client.post("/api/org/invite", headers=h1, json={"email": e2}).status_code == 429
        assert client.post("/api/org/invite/accept", headers=h2, json={"token": inv.json()["devToken"]}).status_code == 200
        assert client.get("/api/org", headers=h1).json()["membersCount"] == 2
        assert client.delete(f"/api/org/members/{id2}", headers=h1).status_code == 200
    finally:
        _cleanup(emails)


def test_schema_validation(client: TestClient):
    base = {
        "email": f"val_{uuid.uuid4().hex[:8]}@example.com",
        "password": "Password123!",
    }
    # Whitespace-only fullName, malformed email, 9-digit device id.
    assert client.post(
        "/api/auth/register", json={**base, "fullName": "   "}
    ).status_code == 422
    assert client.post(
        "/api/auth/register", json={**base, "email": "bad@", "fullName": "Valid"}
    ).status_code == 422
    assert client.post(
        "/api/auth/register", json={**base, "email": "bad@@example.com"}
    ).status_code == 422
    assert client.post(
        "/api/auth/login",
        json={
            "email": base["email"],
            "password": "Password123!",
            "deviceId": 123456789,
        },
    ).status_code == 422
    assert client.post(
        "/api/auth/register",
        json={**base, "fullName": "x" * 256},
    ).status_code == 422

    # fullName is optional and defaults to "user".
    email = f"default_{uuid.uuid4().hex[:8]}@example.com"
    try:
        registered = client.post(
            "/api/auth/register",
            json={"email": email, "password": "Password123!"},
        )
        assert registered.status_code == 201, registered.text
        consumed = client.post(
            "/api/auth/links/consume",
            json={"token": registered.json()["link"]["devToken"]},
        )
        assert consumed.status_code == 200, consumed.text
        assert consumed.json()["user"]["fullName"] == "user"
    finally:
        _cleanup([email])


def test_catalog_radius_search(client: TestClient):
    lat, lon = 56.4977, 84.9744
    response = client.get(
        "/api/catalog/commercial",
        params={"lat": lat, "lon": lon, "radiusKm": 20},
    )
    assert response.status_code == 200, response.text
    items = response.json()
    assert isinstance(items, list)
    for item in items:
        if item.get("distanceKm") is not None:
            assert item["distanceKm"] <= 20.0

    # A cluster with known coordinates proves distance filtering really runs.
    moscow = client.get(
        "/api/catalog/commercial",
        params={"lat": 55.79, "lon": 37.62, "radiusKm": 20},
    )
    assert moscow.status_code == 200, moscow.text
    moscow_items = moscow.json()
    assert len(moscow_items) >= 1
    assert all(
        item["distanceKm"] is None or item["distanceKm"] <= 20.0
        for item in moscow_items
    )

    # lat/lon must be supplied together, radius needs both.
    assert client.get(
        "/api/catalog/commercial", params={"lat": lat}
    ).status_code == 422
    assert client.get(
        "/api/catalog/commercial", params={"radiusKm": 20}
    ).status_code == 422

    page = client.post(
        "/api/catalog/commercial/search",
        json={
            "section": "commercial",
            "lat": lat,
            "lon": lon,
            "radiusKm": 20,
            "page": 1,
            "pageSize": 10,
        },
    )
    assert page.status_code == 200, page.text
    body = page.json()
    assert {"total", "pages", "items"} <= set(body)
    assert len(body["items"]) <= 10
    assert body["total"] >= len(body["items"])

    assert client.post(
        "/api/catalog/commercial/search", json={"lat": lat}
    ).status_code == 422
    assert client.post(
        "/api/catalog/commercial/search", json={"radiusKm": 10}
    ).status_code == 422


def test_geo_suggest_and_address_radius(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    class FakeResponse:
        def __init__(self, payload):
            self._payload = payload

        def raise_for_status(self) -> None:
            return None

        def json(self):
            return self._payload

    calls: list[dict] = []

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append({"url": url, "params": params, "headers": headers, "timeout": timeout})
        return FakeResponse(
            [
                {
                    "display_name": "Томск, улица Котовского, 6, Россия",
                    "lat": "56.4977",
                    "lon": "84.9744",
                }
            ]
        )

    monkeypatch.setattr(geocoder.httpx, "get", fake_get)
    cache.invalidate("geo:")

    suggest = client.get(
        "/api/geo/suggest", params={"q": "Томск, Котовского 6"}
    )
    assert suggest.status_code == 200, suggest.text
    items = suggest.json()
    assert items and items[0]["displayName"].startswith("Томск")
    assert items[0]["lat"] == pytest.approx(56.4977)
    assert items[0]["lon"] == pytest.approx(84.9744)
    assert calls and calls[0]["params"]["countrycodes"] == "ru"
    assert calls[0]["headers"]["User-Agent"] == "LandScope/1.0"
    assert calls[0]["timeout"] == 5.0

    # Radius search from a street address (600 m).
    nearby = client.get(
        "/api/catalog/commercial",
        params={"addressQuery": "Томск, Котовского 6", "radiusMeters": 600},
    )
    assert nearby.status_code == 200, nearby.text
    assert isinstance(nearby.json(), list)

    page = client.post(
        "/api/catalog/commercial/search",
        json={
            "addressQuery": "Томск, Котовского 6",
            "radiusMeters": 600,
            "page": 1,
            "pageSize": 10,
        },
    )
    assert page.status_code == 200, page.text
    body = page.json()
    assert body["center"]["radiusKm"] == pytest.approx(0.6)
    assert body["center"]["displayName"].startswith("Томск")
    assert body["center"]["lat"] == pytest.approx(56.4977)

    # Same address with a 30 km radius.
    wide = client.post(
        "/api/catalog/commercial/search",
        json={"addressQuery": "Томск, Котовского 6", "radiusKm": 30},
    )
    assert wide.status_code == 200, wide.text
    assert wide.json()["center"]["radiusKm"] == pytest.approx(30.0)

    # Land tab supports the same address/radius search.
    land = client.post(
        "/api/listings",
        json={
            "section": "land",
            "addressQuery": "Томск, Котовского 6",
            "radiusMeters": 600,
        },
    )
    assert land.status_code == 200, land.text
    assert land.json()["center"]["radiusKm"] == pytest.approx(0.6)

    # radiusKm and radiusMeters are mutually exclusive.
    assert client.post(
        "/api/catalog/commercial/search",
        json={
            "addressQuery": "Томск, Котовского 6",
            "radiusKm": 1,
            "radiusMeters": 600,
        },
    ).status_code == 422

    # Unknown address: Nominatim and the local fallback both return nothing.
    monkeypatch.setattr(geocoder.httpx, "get", lambda *a, **kw: FakeResponse([]))
    monkeypatch.setattr(geocoder, "_search_local_addresses", lambda *a, **kw: [])
    cache.invalidate("geo:")

    missing = client.post(
        "/api/catalog/commercial/search",
        json={"addressQuery": "Неизвестный проезд 987654", "radiusMeters": 600},
    )
    assert missing.status_code == 404, missing.text
    assert "Адрес не найден" in missing.json()["detail"]

    missing_get = client.get(
        "/api/catalog/commercial",
        params={"addressQuery": "Неизвестный проезд 987654", "radiusMeters": 600},
    )
    assert missing_get.status_code == 404, missing_get.text


def test_corrections_pg(client: TestClient):
    cid = None
    try:
        r = client.post("/api/corrections", json={"listingId": "1", "message": "Smoke correction test"})
        assert r.status_code == 201
        cid = r.json()["id"]
        ah = {"Authorization": f"Bearer {settings.admin_token}"}
        assert any(x["id"] == cid for x in client.get("/api/corrections", headers=ah).json())
        assert client.patch("/api/corrections", headers=ah, json={"id": cid, "status": "accepted"}).status_code == 200
        assert client.patch("/api/corrections", headers=ah, json={"id": cid, "status": "rejected"}).status_code == 404
    finally:
        if cid:
            with get_connection() as conn:
                with conn.transaction():
                    conn.execute("DELETE FROM corrections WHERE id = %s", (cid,))

def test_long_term_plans_admin_and_yookassa(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    from datetime import datetime
    from app.services import billing as billing_svc

    plans = {p["code"]: p for p in client.get("/api/plans").json()["plans"]}
    assert plans["team_3_6m"]["discountPercent"] == 12
    assert plans["team_3_12m"]["discountPercent"] == 25
    assert plans["team_3_12m"]["maxDevicesTotal"] == 6
    assert plans["solo_12m"]["billingMonths"] == 12

    assert client.get("/admin").status_code == 404
    assert client.get(settings.admin_ui_path).status_code == 200
    assert client.get("/api/admin/orders").status_code == 403
    assert client.get("/api/admin/users").status_code == 403

    emails = []
    try:
        email, tok, uid_num = _reg(client, "s_adm")
        emails.append(email)
        h = {"Authorization": f"Bearer {tok}"}
        adm = {"X-Admin-Token": settings.admin_token}

        o1 = client.post("/api/billing/orders", headers=h, json={"planCode": "team_3"}).json()
        assert client.post(f"/api/billing/orders/{o1['orderUid']}/mark-paid", headers=h).status_code == 200
        pend = client.get("/api/billing/orders/pending", headers=adm)
        assert pend.status_code == 200
        assert any(x["orderUid"] == o1["orderUid"] for x in pend.json()["orders"])

        c1 = client.post(f"/api/billing/orders/{o1['orderUid']}/confirm", headers=adm).json()
        end1 = datetime.fromisoformat(c1["granted"]["endsAt"].replace("Z", "+00:00"))

        # Extend with 12m same tier -> days add onto end1
        o2 = client.post("/api/billing/orders", headers=h, json={"planCode": "team_3_12m"}).json()
        from dataclasses import replace
        monkeypatch.setattr(billing_svc, "settings", replace(billing_svc.settings, yookassa_shop_id="test_shop", yookassa_secret_key="test_key"))

        class FakeYkResp:
            def raise_for_status(self): return None
            def json(self):
                return {
                    "id": "yk_123",
                    "status": "succeeded",
                    "paid": True,
                    "amount": {"value": f"{o2['amountRub']}.00", "currency": "RUB"},
                    "metadata": {"order_uid": o2["orderUid"]},
                }

        monkeypatch.setattr(billing_svc.httpx, "get", lambda *a, **kw: FakeYkResp())
        wh = client.post("/api/billing/webhook/yookassa", json={"event": "payment.succeeded", "object": {"id": "yk_123"}})
        assert wh.status_code == 200, wh.text
        end2 = datetime.fromisoformat(wh.json()["granted"]["endsAt"].replace("Z", "+00:00"))
        assert (end2 - end1).days >= 364

        users_r = client.get("/api/admin/users", headers=adm)
        assert users_r.status_code == 200
        assert any(u["id"] == uid_num and u["activePlanCode"] == "team_3_12m" for u in users_r.json()["users"])
        assert client.post(f"/api/admin/users/{uid_num}/toggle-active", headers=adm).json()["isActive"] is False
        assert client.post(f"/api/admin/users/{uid_num}/toggle-active", headers=adm).json()["isActive"] is True

        # Regular user JWT must get 403; role='admin' JWT gets 200 on admin + corrections
        assert client.get("/api/admin/orders", headers=h).status_code == 403
        with get_connection() as conn:
            with conn.transaction():
                conn.execute("UPDATE users SET role = 'admin' WHERE id = %s", (uid_num,))
        adm_jwt = client.post("/api/auth/login", json={"email": email, "password": "Password123!"}).json()["accessToken"]
        adm_h = {"Authorization": f"Bearer {adm_jwt}"}
        assert client.get("/api/admin/orders", headers=adm_h).status_code == 200
        assert client.get("/api/admin/users", headers=adm_h).status_code == 200
        assert client.get("/api/corrections", headers=adm_h).status_code == 200

        assert client.post("/api/auth/change-password", headers=adm_h, json={"currentPassword": "WrongPass1!", "newPassword": "NewPassword123!"}).status_code == 401
        assert client.post("/api/auth/change-password", headers=adm_h, json={"currentPassword": "Password123!", "newPassword": "NewPassword123!"}).status_code == 200
        assert client.post("/api/auth/login", json={"email": email, "password": "Password123!"}).status_code == 401
        assert client.post("/api/auth/login", json={"email": email, "password": "NewPassword123!"}).status_code == 200
    finally:
        _cleanup(emails)
