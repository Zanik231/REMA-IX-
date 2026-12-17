from datetime import datetime


def parse_iso(dt: str) -> datetime:
    return datetime.fromisoformat(dt.replace("Z", "+00:00"))


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self):
        return self._payload


class FakeYookassaResponse(FakeResponse):
    def __init__(self, order_uid: str, amount_rub: int):
        super().__init__(
            {
                "id": "yk_123",
                "status": "succeeded",
                "paid": True,
                "amount": {"value": f"{amount_rub}.00", "currency": "RUB"},
                "metadata": {"order_uid": order_uid},
            }
        )