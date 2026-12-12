from datetime import timedelta

from app.utils import today

from .conftest import auth
from .test_api import A, mk_batch, mk_product


def _create_supplier(client, headers):
    response = client.post("/inventory/suppliers", headers=headers, json={
        "name": "Distribuidora Sintetica",
    })
    assert response.status_code == 201, response.text
    return response.json()


def _create_order(client, headers, supplier_id, target_ids, product_id):
    response = client.post("/procurement/orders", headers=headers, json={
        "supplier_id": supplier_id,
        "note": "Pedido de prueba",
        "lines": [
            {"target_store_id": target_id, "product_id": product_id,
             "quantity": quantity, "unit_cost_cents": 125}
            for target_id, quantity in target_ids
        ],
    })
    assert response.status_code == 201, response.text
    return response.json()


def test_central_requests_store_catalog_and_location_responds(client):
    central = auth(client)
    product = mk_product(client, central, code="TEST-CATALOG-001")
    mk_batch(client, central, product["id"], qty=9, store=A)
    request_response = client.post("/catalog-requests", headers=central, json={"store_id": A})
    assert request_response.status_code == 201, request_response.text
    request_id = request_response.json()["id"]

    seller = auth(client, "vende")
    assert client.get("/catalog-requests", headers=seller).status_code == 403
    location_manager = auth(client, "encarga")
    assert client.get("/catalog-requests", headers=location_manager).json()[0]["id"] == request_id
    response = client.post(f"/catalog-requests/{request_id}/respond", headers=location_manager)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "fulfilled"
    item = next(row for row in response.json()["snapshot"] if row["product_id"] == product["id"])
    assert item["codigo_interno"] == "TEST-CATALOG-001"
    assert item["stock_disponible"] == 9
    assert client.post(f"/catalog-requests/{request_id}/respond",
                       headers=location_manager).status_code == 409


def test_central_receives_inspects_allocates_and_pays_store_specific_invoices(client):
    central = auth(client)
    stores = {store["id"]: store for store in client.get("/stores", headers=central).json()}
    store_a = stores[A]
    client.patch(f"/businesses/{store_a['business_id']}", headers=central, json={
        "legal_name": "Negocio Sintetico A", "nit": "TEST-NIT-A",
    })
    branch_response = client.post(f"/stores/{A}/branches", headers=central, json={
        "name": "Sucursal Sintetica A",
    })
    assert branch_response.status_code == 201, branch_response.text
    branch = branch_response.json()
    assert branch["business_id"] == store_a["business_id"]

    # An unrelated store represents a distinct legal business and gets a different invoice/NIT.
    client.patch(f"/businesses/{stores[2]['business_id']}", headers=central, json={
        "legal_name": "Negocio Sintetico B", "nit": "TEST-NIT-B",
    })

    product = mk_product(client, central, code="TEST-PROCUREMENT-001")
    supplier = _create_supplier(client, central)
    order = _create_order(client, central, supplier["id"],
                          [(A, 5), (branch["id"], 2), (2, 3)], product["id"])
    assert client.post(f"/procurement/orders/{order['id']}/place",
                       headers=central).status_code == 409
    approved = client.post(f"/procurement/orders/{order['id']}/approve",
                           headers=central, json={"reason": "Aprobado por Central"})
    assert approved.status_code == 200 and approved.json()["approved_by"]
    placed = client.post(f"/procurement/orders/{order['id']}/place", headers=central)
    assert placed.status_code == 200 and placed.json()["status"] == "ordered"
    lines = placed.json()["lines"]

    expiry = (today() + timedelta(days=180)).isoformat()
    receipt = client.post(f"/procurement/orders/{order['id']}/receipts", headers=central, json={
        "receipt_reference": "REC-TEST-001",
        "lines": [
            {"order_line_id": lines[0]["id"], "batch_number": "LOTE-TEST-A",
             "expiry_date": expiry, "received_quantity": 5, "accepted_quantity": 4,
             "rejection_reason": "1 unidad con empaque dañado"},
            {"order_line_id": lines[1]["id"], "batch_number": "LOTE-TEST-B",
             "expiry_date": expiry, "received_quantity": 2, "accepted_quantity": 2},
            {"order_line_id": lines[2]["id"], "batch_number": "LOTE-TEST-C",
             "expiry_date": expiry, "received_quantity": 3, "accepted_quantity": 3},
        ],
    })
    assert receipt.status_code == 200, receipt.text
    assert receipt.json()["status"] == "received"
    assert all(line["accepted_quantity"] == expected
               for line, expected in zip(receipt.json()["lines"], (4, 2, 3), strict=True))

    assert client.get("/procurement/central-stock", headers=central).json()
    assert client.get("/inventory/batches", headers=central).json() == []
    assert all(row["location_type"] != "central"
               for row in client.get("/stores", headers=central).json())

    invoices = []
    for store_id, nit, invoice_number in (
        (A, "TEST-NIT-A", "FACT-TEST-A-001"),
        (branch["id"], "TEST-NIT-A", "FACT-TEST-A-002"),
        (2, "TEST-NIT-B", "FACT-TEST-B-001"),
    ):
        response = client.post(f"/procurement/orders/{order['id']}/invoices", headers=central, json={
            "store_id": store_id,
            "buyer_nit": nit,
            "invoice_number": invoice_number,
            "invoice_date": today().isoformat(),
            "total_cents": 625,
            "receipt_reference": "REC-DIST-TEST",
        })
        assert response.status_code == 201, response.text
        assert response.json()["nit"] == nit
        invoices.append(response.json())

    mismatch = client.post(f"/procurement/orders/{order['id']}/invoices", headers=central, json={
        "store_id": A,
        "buyer_nit": "TEST-NIT-B",
        "invoice_number": "FACT-TEST-MISMATCH",
        "invoice_date": today().isoformat(),
        "total_cents": 10,
    })
    assert mismatch.status_code == 422

    paid = client.post(f"/procurement/invoices/{invoices[0]['id']}/payments",
                       headers=central, json={"amount_cents": 300, "payment_method": "transferencia"})
    assert paid.status_code == 201
    assert paid.json()["balance_cents"] == 325
    assert client.post(f"/procurement/invoices/{invoices[0]['id']}/payments",
                       headers=central, json={"amount_cents": 326, "payment_method": "transferencia"}).status_code == 409

    delivered = client.post(f"/procurement/order-lines/{lines[1]['id']}/dispatch",
                            headers=central, json={
        "reason": "Reposición solicitada por sucursal",
        "quantity": 2,
    })
    assert delivered.status_code == 200, delivered.text
    assert client.get(f"/products/{product['id']}", params={"store_id": branch["id"]},
                      headers=central).json()["stock"] == 2
    assert client.get("/procurement/central-stock", headers=central).json()[0]["quantity"] == 4
    assert client.post(f"/procurement/order-lines/{lines[1]['id']}/dispatch",
                       headers=central, json={
        "reason": "Reintento excedido",
        "quantity": 1,
    }).status_code == 409

    month = today()
    monthly = client.get("/procurement/accounting/monthly", headers=central, params={
        "year": month.year, "month": month.month, "store_id": A,
    })
    assert monthly.status_code == 200
    assert len(monthly.json()["invoices"]) == 1
    assert monthly.json()["invoices"][0]["nit"] == "TEST-NIT-A"
    assert len(monthly.json()["receipts"]) == 1
    assert monthly.json()["receipts"][0]["store_id"] == A
    receipts = client.get(f"/procurement/orders/{order['id']}/receipts", headers=central)
    assert receipts.status_code == 200
    assert receipts.json()[0]["lines"][0]["rejection_reason"] == "1 unidad con empaque dañado"


def test_store_stock_request_requires_central_approval_before_supplier_order(client):
    central = auth(client)
    manager = auth(client, "encarga")
    product = mk_product(client, central, code="TEST-REQUEST-001")
    request_response = client.post("/procurement/stock-requests", headers=manager, json={
        "note": "Reposición para prueba",
        "lines": [{"product_id": product["id"], "quantity": 6}],
    })
    assert request_response.status_code == 201, request_response.text
    stock_request = request_response.json()
    request_line = stock_request["lines"][0]
    assert stock_request["status"] == "pending"
    assert client.post(f"/procurement/orders/1/approve", headers=manager,
                       json={"reason": "no autorizado"}).status_code == 403
    assert client.post(f"/procurement/stock-requests/{stock_request['id']}/approve",
                       headers=central, json={"reason": "Aprobado por Central"}).status_code == 200

    supplier = _create_supplier(client, central)
    response = client.post("/procurement/orders", headers=central, json={
        "supplier_id": supplier["id"],
        "lines": [{
            "target_store_id": A,
            "product_id": product["id"],
            "quantity": 7,
            "unit_cost_cents": 100,
            "stock_request_line_id": request_line["id"],
        }],
    })
    assert response.status_code == 409
    response = client.post("/procurement/orders", headers=central, json={
        "supplier_id": supplier["id"],
        "lines": [{
            "target_store_id": A,
            "product_id": product["id"],
            "quantity": 6,
            "unit_cost_cents": 100,
            "stock_request_line_id": request_line["id"],
        }],
    })
    assert response.status_code == 201, response.text
    assert response.json()["lines"][0]["stock_request_line_id"] == request_line["id"]
    rejected = client.post(f"/procurement/orders/{response.json()['id']}/reject",
                           headers=central, json={"reason": "Cambio de prioridad"})
    assert rejected.status_code == 200 and rejected.json()["status"] == "rejected"


def test_only_central_can_order_receive_invoice_pay_and_dispatch(client):
    seller = auth(client, "vende")
    assert client.get("/procurement/orders", headers=seller).status_code == 403
    assert client.get("/procurement/central-stock", headers=seller).status_code == 403
    assert client.post("/catalog-requests", headers=seller, json={"store_id": A}).status_code == 403
