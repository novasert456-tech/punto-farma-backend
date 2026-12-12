from .conftest import auth
from .test_api import A, mk_batch, mk_product


def test_each_store_has_its_own_business_and_nit(client):
    headers = auth(client)
    first = client.post("/stores", headers=headers, json={
        "name": "Tienda Sintetica Uno", "legal_name": "Negocio Sintetico Uno", "nit": "TEST-NIT-001",
    })
    second = client.post("/stores", headers=headers, json={
        "name": "Tienda Sintetica Dos", "legal_name": "Negocio Sintetico Dos", "nit": "TEST-NIT-002",
    })
    assert first.status_code == second.status_code == 201
    assert first.json()["business_id"] != second.json()["business_id"]
    assert first.json()["location_type"] == second.json()["location_type"] == "store"

    businesses = client.get("/businesses", headers=headers)
    assert businesses.status_code == 200
    by_id = {business["id"]: business for business in businesses.json()}
    assert by_id[first.json()["business_id"]]["nit"] == "TEST-NIT-001"
    assert by_id[second.json()["business_id"]]["nit"] == "TEST-NIT-002"
    assert client.post("/stores", headers=headers, json={
        "name": "Tienda Sintetica Tres", "nit": "TEST-NIT-001",
    }).status_code == 409


def test_branch_inherits_business_and_has_independent_stock(client):
    headers = auth(client)
    parent = next(store for store in client.get("/stores", headers=headers).json()
                  if store["id"] == A)
    branch_response = client.post(f"/stores/{A}/branches", headers=headers, json={
        "name": "Sucursal Sintetica Centro",
    })
    assert branch_response.status_code == 201, branch_response.text
    branch = branch_response.json()
    assert branch["location_type"] == "branch"
    assert branch["parent_store_id"] == A
    assert branch["business_id"] == parent["business_id"]

    product = mk_product(client, headers, code="TEST-BRANCH-SKU")
    mk_batch(client, headers, product["id"], "LOTE-MATRIZ", qty=10, store=A)
    mk_batch(client, headers, product["id"], "LOTE-SUCURSAL", qty=4, store=branch["id"])
    assert client.get(f"/products/{product['id']}", params={"store_id": A},
                      headers=headers).json()["stock"] == 10
    assert client.get(f"/products/{product['id']}", params={"store_id": branch["id"]},
                      headers=headers).json()["stock"] == 4
    assert client.post(f"/stores/{branch['id']}/branches", headers=headers, json={
        "name": "Sucursal No Permitida",
    }).status_code == 404


def test_store_user_cannot_access_sibling_branch(client):
    headers = auth(client)
    first = client.post(f"/stores/{A}/branches", headers=headers, json={
        "name": "Sucursal Sintetica A",
    }).json()
    second = client.post(f"/stores/{A}/branches", headers=headers, json={
        "name": "Sucursal Sintetica B",
    }).json()
    user_headers = auth(client, "vende")
    response = client.get("/products", params={"store_id": first["id"]}, headers=user_headers)
    assert response.status_code == 403
    assert first["id"] != second["id"]


def test_business_management_is_owner_only(client):
    assert client.get("/businesses", headers=auth(client, "vende")).status_code == 403


def test_inactive_business_blocks_new_branches_users_and_stock(client):
    headers = auth(client)
    store = client.post("/stores", headers=headers, json={
        "name": "Tienda Inactiva", "nit": "TEST-NIT-INACTIVE",
    }).json()
    business_id = store["business_id"]
    assert client.patch(f"/businesses/{business_id}", headers=headers,
                        json={"is_active": False}).status_code == 200
    assert client.post(f"/stores/{store['id']}/branches", headers=headers,
                       json={"name": "Sucursal Inactiva"}).status_code == 404
    assert client.post("/users", headers=headers, json={
        "username": "usuarioinactivo",
        "full_name": "Usuario Prueba",
        "temporary_password": "Temporal-Clave-55",
        "role": "vendedor",
        "store_id": store["id"],
    }).status_code == 404
    assert client.post("/inventory/batches", headers=headers, json={
        "store_id": store["id"],
        "product_id": 1,
        "batch_number": "LOTE-TEST-INACTIVE",
        "expiry_date": "2027-12-31",
        "quantity": 1,
    }).status_code == 404
