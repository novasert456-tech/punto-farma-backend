from .conftest import auth
from .test_api import A, B, mk_batch, mk_product, sell


def test_central_dashboard_consolidates_locations_and_reports_missing_modules(client):
    central = auth(client)
    product = mk_product(client, central, code="TEST-DASHBOARD-001", price=250)
    mk_batch(client, central, product["id"], "LOTE-DASH-A", qty=4, store=A)
    mk_batch(client, central, product["id"], "LOTE-DASH-B", qty=9, store=B)

    sale_a = sell(client, auth(client, "vende"), [(product["id"], 1)], store=A)
    sale_b = sell(client, auth(client, "vendeb"), [(product["id"], 2)], store=B)
    assert sale_a.status_code == sale_b.status_code == 201

    request = client.post("/procurement/stock-requests", headers=auth(client, "encarga"), json={
        "lines": [{"product_id": product["id"], "quantity": 3}],
    })
    assert request.status_code == 201
    catalog = client.post("/catalog-requests", headers=central, json={"store_id": A})
    assert catalog.status_code == 201

    response = client.get("/reports/central-dashboard", headers=central)
    assert response.status_code == 200, response.text
    dashboard = response.json()
    assert dashboard["summary"]["active_locations"] == 2
    assert dashboard["summary"]["sales_today_count"] == 2
    assert dashboard["summary"]["sales_today_cents"] == 750
    rows = {location["store_id"]: location for location in dashboard["locations"]}
    assert rows[A]["pending_stock_requests"] == 1
    assert rows[A]["pending_catalog_requests"] == 1
    assert rows[A]["sales_today_count"] == 1
    assert rows[B]["sales_today_count"] == 1
    assert "cash_and_shift_closures" in dashboard["not_yet_available"]
    assert client.get("/reports/central-dashboard", headers=auth(client, "vende")).status_code == 403
