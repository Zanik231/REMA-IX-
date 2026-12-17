"""Все тесты проекта в одном файле.

Фикстуры и фабрики — в conftest.py, фейки внешних сервисов — в helpers.py.
"""
import dataclasses
import uuid

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.db import get_connection
from app.services import billing as billing_svc
from app.services import geocoder

from .conftest import DEFAULT_PASSWORD, bearer, register_user
from .helpers import FakeResponse, FakeYookassaResponse, parse_iso


MOSCOW = {"lat": 55.79, "lon": 37.62}
TOMSK_ADDRESS = "Томск, Котовского 6"
TOMSK_DISPLAY = "Томск, улица Котовского, 6, Россия"
TOMSK_LAT, TOMSK_LON = 56.4977, 84.9744
TOMSK = {"lat": TOMSK_LAT, "lon": TOMSK_LON}

def test_legacy_endpoints(client: TestClient):
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/report/total-count?section=land").status_code == 200
    assert "regions" in client.get("/api/meta/filters?section=land").json()
    assert isinstance(client.get("/api/catalog/commercial").json(), list)
    assert "items" in client.post(
        "/api/listings", json={"section": "land", "page": 1, "pageSize": 5}
    ).json()
    assert isinstance(client.post("/api/analog/find", json={"section": "land"}).json(), list)
    assert client.post(
        "/api/report/calculate",
        json={"start": "2026-08-01", "end": "2026-11-30", "section": "land"},
    ).status_code == 200



def test_auth_cooldown_and_devices(client: TestClient, cleanup_users):
    u = register_user(client, "s_dev")
    cleanup_users.append(u.email)
    h = bearer(u.access_token)

    assert client.post(
        "/api/auth/links/request", json={"email": u.email, "purpose": "magic_login"}
    ).status_code == 200
    assert client.post(
        "/api/auth/links/request", json={"email": u.email, "purpose": "magic_login"}
    ).status_code == 429, "повторный запрос ссылки должен попадать в cooldown"

    d1 = client.post("/api/devices", headers=h, json={"deviceName": "PC1"})
    d2 = client.post("/api/devices", headers=h, json={"deviceName": "PC2"})
    assert d1.status_code == 201 and d2.status_code == 201
    assert client.post(
        "/api/devices", headers=h, json={"deviceName": "PC3"}
    ).status_code == 409, "третий девайс на solo-плане должен упираться в лимит"

    d1_payload = d1.json()
    assert client.delete(f"/api/devices/{d1_payload['device']['id']}", headers=h).status_code == 200

    assert client.get(
        "/api/auth/me", headers=bearer(d1_payload["deviceToken"])
    ).status_code == 401, "отозванный device-токен должен быть невалиден"
    assert client.get(
        "/api/auth/me", headers={**h, "X-Device-Key": d1_payload["deviceKey"]}
    ).status_code == 401, "deviceKey отозванного устройства должен быть невалиден"

    assert client.post("/api/devices", headers=h, json={"deviceName": "PC4"}).status_code == 201


def test_schema_validation(client: TestClient, cleanup_users):
    base = {
        "email": f"val_{uuid.uuid4().hex[:8]}@example.com",
        "password": DEFAULT_PASSWORD,
    }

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
        json={"email": base["email"], "password": DEFAULT_PASSWORD, "deviceId": 123456789},
    ).status_code == 422
    assert client.post(
        "/api/auth/register", json={**base, "fullName": "x" * 256}
    ).status_code == 422

    email = f"default_{uuid.uuid4().hex[:8]}@example.com"
    cleanup_users.append(email)
    registered = client.post(
        "/api/auth/register", json={"email": email, "password": DEFAULT_PASSWORD}
    )
    assert registered.status_code == 201, registered.text
    consumed = client.post(
        "/api/auth/links/consume", json={"token": registered.json()["link"]["devToken"]}
    )
    assert consumed.status_code == 200, consumed.text
    assert consumed.json()["user"]["fullName"] == "user"


def test_exports_quota_and_subscription_switch(
    client: TestClient, cleanup_users, admin_headers
):
    email, tok, _ = register_user(client, "s_exp")
    cleanup_users.append(email)
    h = bearer(tok)

    assert client.post(
        "/api/exports/catalog/xlsx", headers=h, json={"section": "land"}
    ).status_code == 401

    dev = client.post("/api/devices", headers=h, json={"deviceName": "Export-PC"})
    assert dev.status_code == 201
    hd = bearer(dev.json()["deviceToken"])

    for _ in range(4):
        assert client.post(
            "/api/exports/catalog/xlsx", headers=hd, json={"section": "land"}
        ).status_code == 200
    assert client.post(
        "/api/exports/report/csv",
        headers=hd,
        json={"start": "2026-08-01", "end": "2026-11-30", "section": "land"},
    ).status_code == 200

    assert client.post(
        "/api/exports/catalog/xlsx", headers=hd, json={"section": "land"}
    ).status_code == 402

    order_uid = client.post(
        "/api/billing/orders", headers=h, json={"planCode": "team_3"}
    ).json()["orderUid"]
    assert client.post(f"/api/billing/orders/{order_uid}/mark-paid", headers=h).status_code == 200
    assert client.post(
        f"/api/billing/orders/{order_uid}/confirm", headers=admin_headers
    ).status_code == 200

    r7 = client.post(
        "/api/exports/catalog/xlsx", headers=hd, json={"section": "commercial"}
    )
    assert r7.status_code == 200
    assert r7.headers.get("x-export-charge-source") == "subscription"


def test_org_invite_flow(client: TestClient, cleanup_users, admin_headers):
    e1, t1, _ = register_user(client, "s_own")
    e2, t2, id2 = register_user(client, "s_mem")
    cleanup_users.extend([e1, e2])
    h1, h2 = bearer(t1), bearer(t2)

    order_uid = client.post(
        "/api/billing/orders", headers=h1, json={"planCode": "team_3"}
    ).json()["orderUid"]
    client.post(f"/api/billing/orders/{order_uid}/confirm", headers=admin_headers)

    inv = client.post("/api/org/invite", headers=h1, json={"email": e2})
    assert inv.status_code == 200
    assert client.post("/api/org/invite", headers=h1, json={"email": e2}).status_code == 429
    assert client.post(
        "/api/org/invite/accept", headers=h2, json={"token": inv.json()["devToken"]}
    ).status_code == 200

    member_device = client.post(
        "/api/devices", headers=h2, json={"deviceName": "Colleague laptop"}
    )
    assert member_device.status_code == 201

    organization = client.get("/api/org", headers=h1).json()
    assert organization["membersCount"] == 2
    colleague = next(m for m in organization["members"] if m["userId"] == id2)
    assert any(d["deviceName"] == "Colleague laptop" for d in colleague["devices"])

    assert client.delete(f"/api/org/members/{id2}", headers=h1).status_code == 200


def test_radius_search_by_coordinates(client: TestClient):
    response = client.get(
        "/api/catalog/commercial", params={**TOMSK, "radiusKm": 20}
    )
    assert response.status_code == 200, response.text
    for item in response.json():
        if item.get("distanceKm") is not None:
            assert item["distanceKm"] <= 20.0

    moscow = client.get("/api/catalog/commercial", params={**MOSCOW, "radiusKm": 20})
    assert moscow.status_code == 200, moscow.text
    moscow_items = moscow.json()
    assert len(moscow_items) >= 1
    assert all(
        item["distanceKm"] is None or item["distanceKm"] <= 20.0 for item in moscow_items
    )


def test_radius_params_validation(client: TestClient):
    assert client.get("/api/catalog/commercial", params={"lat": TOMSK["lat"]}).status_code == 422
    assert client.get("/api/catalog/commercial", params={"radiusKm": 20}).status_code == 422

    assert client.post(
        "/api/catalog/commercial/search", json={"lat": TOMSK["lat"]}
    ).status_code == 422
    assert client.post(
        "/api/catalog/commercial/search", json={"radiusKm": 10}
    ).status_code == 422

    assert client.post(
        "/api/catalog/commercial/search",
        json={"addressQuery": TOMSK_ADDRESS, "radiusKm": 1, "radiusMeters": 600},
    ).status_code == 422


def test_search_pagination(client: TestClient):
    page = client.post(
        "/api/catalog/commercial/search",
        json={**TOMSK, "radiusKm": 20, "page": 1, "pageSize": 10},
    )
    assert page.status_code == 200, page.text
    body = page.json()
    assert {"total", "pages", "items"} <= set(body)
    assert len(body["items"]) <= 10
    assert body["total"] >= len(body["items"])


def _mock_nominatim(monkeypatch, calls: list[dict]) -> None:
    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append({"url": url, "params": params, "headers": headers, "timeout": timeout})
        return FakeResponse(
            [{"display_name": TOMSK_DISPLAY, "lat": str(TOMSK_LAT), "lon": str(TOMSK_LON)}]
        )

    monkeypatch.setattr(geocoder.httpx, "get", fake_get)


def test_suggest_calls_nominatim_correctly(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    calls: list[dict] = []
    _mock_nominatim(monkeypatch, calls)

    suggest = client.get("/api/geo/suggest", params={"q": TOMSK_ADDRESS})
    assert suggest.status_code == 200, suggest.text
    items = suggest.json()
    assert items and items[0]["displayName"].startswith("Томск")
    assert items[0]["lat"] == pytest.approx(TOMSK_LAT)
    assert items[0]["lon"] == pytest.approx(TOMSK_LON)

    assert calls and calls[0]["params"]["countrycodes"] == "ru"
    assert calls[0]["headers"]["User-Agent"] == "LandScope/1.0"
    assert calls[0]["timeout"] == 5.0


def test_address_radius_search(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    _mock_nominatim(monkeypatch, [])

    nearby = client.get(
        "/api/catalog/commercial",
        params={"addressQuery": TOMSK_ADDRESS, "radiusMeters": 600},
    )
    assert nearby.status_code == 200, nearby.text
    assert isinstance(nearby.json(), list)

    page = client.post(
        "/api/catalog/commercial/search",
        json={"addressQuery": TOMSK_ADDRESS, "radiusMeters": 600, "page": 1, "pageSize": 10},
    )
    assert page.status_code == 200, page.text
    center = page.json()["center"]
    assert center["radiusKm"] == pytest.approx(0.6)
    assert center["displayName"].startswith("Томск")
    assert center["lat"] == pytest.approx(TOMSK_LAT)

    wide = client.post(
        "/api/catalog/commercial/search",
        json={"addressQuery": TOMSK_ADDRESS, "radiusKm": 30},
    )
    assert wide.status_code == 200, wide.text
    assert wide.json()["center"]["radiusKm"] == pytest.approx(30.0)


    land = client.post(
        "/api/listings",
        json={"section": "land", "addressQuery": TOMSK_ADDRESS, "radiusMeters": 600},
    )
    assert land.status_code == 200, land.text
    assert land.json()["center"]["radiusKm"] == pytest.approx(0.6)


def test_unknown_address_returns_404(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(geocoder.httpx, "get", lambda *a, **kw: FakeResponse([]))
    monkeypatch.setattr(geocoder, "_search_local_addresses", lambda *a, **kw: [])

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



def test_corrections_lifecycle(client: TestClient, admin_headers):
    correction_headers = {"Authorization": "Bearer " + admin_headers["X-Admin-Token"]}
    cid = None
    try:
        r = client.post(
            "/api/corrections", json={"listingId": "1", "message": "Smoke correction test"}
        )
        assert r.status_code == 201
        cid = r.json()["id"]

        assert any(
            x["id"] == cid for x in client.get("/api/corrections", headers=correction_headers).json()
        )
        assert client.patch(
            "/api/corrections",
            headers=correction_headers,
            json={"id": cid, "status": "accepted"},
        ).status_code == 200
        assert client.patch(
            "/api/corrections",
            headers=correction_headers,
            json={"id": cid, "status": "rejected"},
        ).status_code == 404
    finally:
        if cid:
            with get_connection() as conn:
                with conn.transaction():
                    conn.execute("DELETE FROM corrections WHERE id = %s", (cid,))



def test_plans_catalog(client: TestClient):
    plans = {p["code"]: p for p in client.get("/api/plans").json()["plans"]}
    assert plans["team_3_6m"]["discountPercent"] == 12
    assert plans["team_3_12m"]["discountPercent"] == 25
    assert plans["team_3_12m"]["maxDevicesTotal"] == 6
    assert plans["solo_12m"]["billingMonths"] == 12


def test_admin_endpoints_require_admin(client: TestClient):
    assert client.get("/admin").status_code == 404
    assert client.get(settings.admin_ui_path).status_code == 200
    assert client.get("/api/admin/orders").status_code == 403
    assert client.get("/api/admin/users").status_code == 403


def test_billing_long_term_and_admin(
    client: TestClient,
    cleanup_users,
    admin_headers,
    monkeypatch: pytest.MonkeyPatch,
):
    email, tok, uid_num = register_user(client, "s_adm")
    cleanup_users.append(email)
    h = bearer(tok)

    o1 = client.post("/api/billing/orders", headers=h, json={"planCode": "team_3"}).json()
    assert client.post(f"/api/billing/orders/{o1['orderUid']}/mark-paid", headers=h).status_code == 200
    pend = client.get("/api/billing/orders/pending", headers=admin_headers)
    assert pend.status_code == 200
    assert any(x["orderUid"] == o1["orderUid"] for x in pend.json()["orders"])
    c1 = client.post(
        f"/api/billing/orders/{o1['orderUid']}/confirm", headers=admin_headers
    ).json()
    end1 = parse_iso(c1["granted"]["endsAt"])

    o2 = client.post("/api/billing/orders", headers=h, json={"planCode": "team_3_12m"}).json()
    monkeypatch.setattr(
        billing_svc,
        "settings",
        dataclasses.replace(
            billing_svc.settings, yookassa_shop_id="test_shop", yookassa_secret_key="test_key"
        ),
    )
    monkeypatch.setattr(
        billing_svc.httpx,
        "get",
        lambda *a, **kw: FakeYookassaResponse(o2["orderUid"], o2["amountRub"]),
    )
    wh = client.post(
        "/api/billing/webhook/yookassa",
        json={"event": "payment.succeeded", "object": {"id": "yk_123"}},
    )
    assert wh.status_code == 200, wh.text
    end2 = parse_iso(wh.json()["granted"]["endsAt"])
    assert (end2 - end1).days >= 364

    users_r = client.get("/api/admin/users", headers=admin_headers)
    assert users_r.status_code == 200
    assert any(
        u["id"] == uid_num and u["activePlanCode"] == "team_3_12m"
        for u in users_r.json()["users"]
    )
    assert client.post(
        f"/api/admin/users/{uid_num}/toggle-active", headers=admin_headers
    ).json()["isActive"] is False
    assert client.post(
        f"/api/admin/users/{uid_num}/toggle-active", headers=admin_headers
    ).json()["isActive"] is True

    assert client.get("/api/admin/orders", headers=h).status_code == 403

    with get_connection() as conn:
        with conn.transaction():
            conn.execute("UPDATE users SET role = 'admin' WHERE id = %s", (uid_num,))
    admin_jwt = client.post(
        "/api/auth/login", json={"email": email, "password": DEFAULT_PASSWORD}
    ).json()["accessToken"]
    ah = bearer(admin_jwt)
    assert client.get("/api/admin/orders", headers=ah).status_code == 200
    assert client.get("/api/admin/users", headers=ah).status_code == 200
    assert client.get("/api/corrections", headers=ah).status_code == 200


def test_change_password(client: TestClient, cleanup_users):
    email, tok, _ = register_user(client, "s_pwd")
    cleanup_users.append(email)
    h = bearer(tok)

    assert client.post(
        "/api/auth/change-password",
        headers=h,
        json={"currentPassword": "WrongPass1!", "newPassword": "NewPassword123!"},
    ).status_code == 401
    assert client.post(
        "/api/auth/change-password",
        headers=h,
        json={"currentPassword": DEFAULT_PASSWORD, "newPassword": "NewPassword123!"},
    ).status_code == 200

    assert client.post(
        "/api/auth/login", json={"email": email, "password": DEFAULT_PASSWORD}
    ).status_code == 401
    assert client.post(
        "/api/auth/login", json={"email": email, "password": "NewPassword123!"}
    ).status_code == 200
