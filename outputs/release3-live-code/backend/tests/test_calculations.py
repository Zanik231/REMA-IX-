from app.services.listings import normalize_row
from app.services.market_reports import calculate_report


def test_land_sotka_area_not_multiplied_by_100():
    row = normalize_row({
        "id": "101",
        "objectView": "Земля",
        "objectType": "Земельный участок",
        "area": 1000.0,
        "sourceAreaUnit": "sotka",
        "operation": "sale",
        "history": [{"id": 1, "date": "2026-12-01", "amount": 1000000.0, "basis": "total"}],
    })
    assert row["area"] == 10.0
    assert row["pricePerUnit"] == 100000.0


def test_one_ruble_listing_keeps_unit_price():
    row = normalize_row({
        "id": "102",
        "objectView": "Коммерческая",
        "objectType": "Здание",
        "area": 204.0,
        "operation": "sale",
        "history": [{"id": 2, "date": "2026-12-01", "amount": 1.0, "basis": "total"}],
    })
    assert row["price"] == 1.0
    assert row["pricePerUnit"] == 0.0


def test_market_report_includes_all_finite_unit_prices():
    rows = [
        {
            "id": "1",
            "objectView": "Коммерческая",
            "isLand": False,
            "operation": "sale",
            "area": 100.0,
            "pricePerUnit": 0.0,
            "datePublished": "2026-11-15",
        },
        {
            "id": "2",
            "objectView": "Коммерческая",
            "isLand": False,
            "operation": "sale",
            "area": 100.0,
            "pricePerUnit": 100000.0,
            "datePublished": "2026-11-15",
        },
    ]
    rep = calculate_report(rows, {"start": "2026-10-01", "end": "2026-12-01", "operation": "sale"}, "commercial")
    summary = rep["summary"]
    assert summary["totalAnnouncements"] == 2
    assert summary["averagePrice"] == 50000.0
    assert summary["medianPrice"] == 50000.0
