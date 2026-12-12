from datetime import date, timedelta

from app.utils import today

from .conftest import PW, auth, login

FUTURE = (today() + timedelta(days=200)).isoformat()
SOON = (today() + timedelta(days=30)).isoformat()
MED, CUIDADO = 1, 2   # categorías: Medicamentos (factura), Cuidado personal (boleta)
A, B = 1, 2           # tiendas


def mk_product(c, h, code="PARA500", price=250, category=MED, **kw):
    body = {"code": code, "name": kw.pop("name", "Paracetamol 500 mg"), "price_cents": price,
            "min_stock": 5, "category_id": category, **kw}
    r = c.post("/products", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def mk_batch(c, h, pid, number="L1", expiry=FUTURE, qty=100, store=A):
    r = c.post("/inventory/batches", headers=h, json={
        "store_id": store, "product_id": pid, "batch_number": number, "expiry_date": expiry, "quantity": qty})
    assert r.status_code == 201, r.text
    return r.json()


def sell(c, h, items, store=A, **kw):
    body = {"store_id": store, "items": [{"product_id": p, "quantity": q} for p, q in items],
            "payment_method": "efectivo", **kw}
    return c.post("/sales", headers=h, json=body)


# ---------------- Autenticación ----------------
def test_login_ok_y_mal(client):
    assert login(client).status_code == 200
    r = login(client, password="incorrecta")
    assert r.status_code == 401
    r2 = login(client, username="noexiste", password="loquesea")
    assert r2.status_code == 401 and r2.json() == r.json()


def test_bloqueo_tras_intentos_fallidos(client):
    for _ in range(5):
        assert login(client, "vende", "mala").status_code == 401
    assert login(client, "vende", PW).status_code == 401


def test_rate_limit_por_ip(client):
    codes = [login(client, f"u{i}", "x").status_code for i in range(12)]
    assert 429 in codes


def test_sin_token_o_token_falso(client):
    assert client.get("/products").status_code == 401
    assert client.get("/products", headers={"Authorization": "Bearer abc.def.ghi"}).status_code == 401


def test_token_alg_none_rechazado(client):
    import base64, json
    b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    forged = f'{b({"alg": "none", "typ": "JWT"})}.{b({"sub": "1", "tv": 0, "iat": 1, "exp": 9999999999})}.'
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {forged}"}).status_code == 401


def test_logout_invalida_token(client):
    h = auth(client)
    assert client.get("/auth/me", headers=h).status_code == 200
    assert client.post("/auth/logout", headers=h).status_code == 204
    assert client.get("/auth/me", headers=h).status_code == 401


def test_cambio_de_contrasena_y_politica(client):
    h = auth(client, "vende")
    assert client.post("/auth/change-password", headers=h,
                       json={"current_password": PW, "new_password": "corta1"}).status_code == 422
    assert client.post("/auth/change-password", headers=h,
                       json={"current_password": "mal", "new_password": "OtraClave-Nueva-77"}).status_code == 400
    r = client.post("/auth/change-password", headers=h,
                    json={"current_password": PW, "new_password": "OtraClave-Nueva-77"})
    assert r.status_code == 200
    assert client.get("/auth/me", headers=h).status_code == 401
    assert login(client, "vende", "OtraClave-Nueva-77").status_code == 200


def test_usuario_nuevo_debe_cambiar_clave(client):
    h = auth(client)
    r = client.post("/users", headers=h, json={
        "username": "nuevo", "full_name": "Nuevo Usuario", "store_id": A,
        "temporary_password": "Temporal-Clave-55"})
    assert r.status_code == 201
    rl = login(client, "nuevo", "Temporal-Clave-55")
    assert rl.status_code == 200 and rl.json()["must_change_password"] is True
    hn = {"Authorization": f"Bearer {rl.json()['access_token']}"}
    assert client.get("/products", headers=hn).status_code == 403
    assert client.get("/auth/me", headers=hn).status_code == 200
    r = client.post("/auth/change-password", headers=hn,
                    json={"current_password": "Temporal-Clave-55", "new_password": "Definitiva-Clave-88"})
    assert r.status_code == 200
    hn = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert client.get("/products", headers=hn).status_code == 200


# ---------------- Autorización por rol ----------------
def test_permisos_por_rol(client):
    hv, he = auth(client, "vende"), auth(client, "encarga")
    body = {"code": "X", "name": "Xx", "price_cents": 1, "category_id": MED}
    for h in (hv, he):  # ni vendedor ni encargado crean productos, usuarios, tiendas ni clasificaciones
        assert client.post("/products", headers=h, json=body).status_code == 403
        assert client.get("/users", headers=h).status_code == 403
        assert client.post("/stores", headers=h, json={"name": "Nueva"}).status_code == 403
        assert client.post("/categories", headers=h, json={"name": "Nueva", "voucher_type": "boleta"}).status_code == 403
        assert client.get("/audit", headers=h).status_code == 403
    # el vendedor tampoco ve inventario con costos ni reportes
    assert client.get("/inventory/batches", headers=hv).status_code == 403
    assert client.get("/reports/low-stock", headers=hv).status_code == 403
    # el encargado sí
    assert client.get("/inventory/batches", headers=he).status_code == 200
    assert client.get("/reports/low-stock", headers=he).status_code == 200


def test_mass_assignment_rechazado(client):
    h = auth(client)
    r = client.post("/users", headers=h, json={
        "username": "x1x", "full_name": "Xx", "temporary_password": "Temporal-Clave-55", "store_id": A,
        "token_version": 99})
    assert r.status_code == 422


def test_reglas_de_tienda_en_usuarios(client):
    h = auth(client)
    base = {"username": "nuevo1", "full_name": "Nuevo Uno", "temporary_password": "Temporal-Clave-55"}
    assert client.post("/users", headers=h, json={**base, "role": "vendedor"}).status_code == 422  # sin tienda
    assert client.post("/users", headers=h, json={**base, "role": "vendedor", "store_id": 99}).status_code == 404
    assert client.post("/users", headers=h, json={**base, "role": "admin", "store_id": A}).status_code == 422
    assert client.post("/users", headers=h, json={**base, "role": "encargado", "store_id": B}).status_code == 201


def test_admin_no_puede_desactivarse_ni_degradarse(client):
    h = auth(client)
    me = client.get("/auth/me", headers=h).json()
    assert client.patch(f"/users/{me['id']}", headers=h, json={"is_active": False}).status_code == 409
    assert client.patch(f"/users/{me['id']}", headers=h, json={"role": "vendedor", "store_id": A}).status_code == 409


def test_desactivar_usuario_cierra_sesion(client):
    ha, hv = auth(client), auth(client, "vende")
    uid = client.get("/auth/me", headers=hv).json()["id"]
    assert client.patch(f"/users/{uid}", headers=ha, json={"is_active": False}).status_code == 200
    assert client.get("/auth/me", headers=hv).status_code == 401


# ---------------- Clasificador y productos ----------------
def test_producto_exige_clasificacion(client):
    h = auth(client)
    r = client.post("/products", headers=h, json={"code": "SIN", "name": "Sin clasificar", "price_cents": 100})
    assert r.status_code == 422
    r = client.post("/products", headers=h, json={"code": "MAL", "name": "Mala", "price_cents": 100,
                                                  "category_id": 999})
    assert r.status_code == 422
    p = mk_product(client, h, "OK1", category=CUIDADO, name="Shampoo")
    assert p["voucher_type"] == "boleta" and p["category_name"] == "Cuidado personal"


def test_no_se_puede_quitar_la_clasificacion(client):
    h = auth(client)
    p = mk_product(client, h)
    assert client.patch(f"/products/{p['id']}", headers=h, json={"category_id": None}).status_code == 422
    r = client.patch(f"/products/{p['id']}", headers=h, json={"category_id": CUIDADO})
    assert r.status_code == 200 and r.json()["voucher_type"] == "boleta"


def test_cambiar_tipo_de_comprobante_es_solo_admin_y_queda_auditado(client):
    h, he = auth(client), auth(client, "encarga")
    assert client.patch(f"/categories/{CUIDADO}", headers=he, json={"voucher_type": "factura"}).status_code == 403
    r = client.patch(f"/categories/{CUIDADO}", headers=h, json={"voucher_type": "factura"})
    assert r.status_code == 200
    logs = client.get("/audit", params={"action": "category_updated"}, headers=h).json()
    assert "boleta->factura" in logs[0]["detail"]


def test_busqueda_con_comodines_y_sqli(client):
    h = auth(client)
    mk_product(client, h)
    assert len(client.get("/products", params={"q": "parac"}, headers=h).json()) == 1
    assert client.get("/products", params={"q": "%"}, headers=h).json() == []
    assert client.get("/products", params={"q": "' OR 1=1 --"}, headers=h).json() == []


def test_codigo_duplicado(client):
    h = auth(client)
    mk_product(client, h)
    r = client.post("/products", headers=h, json={"code": "para500", "name": "Otro", "price_cents": 1,
                                                  "category_id": MED})
    assert r.status_code == 409


# ---------------- Ventas: división factura / boleta ----------------
def test_venta_mixta_se_divide_en_factura_y_boleta(client):
    h = auth(client)
    jarabe = mk_product(client, h, "JARABE", price=1500, name="Jarabe", category=MED)
    shampoo = mk_product(client, h, "SHAMPOO", price=3000, name="Shampoo", category=CUIDADO)
    mk_batch(client, h, jarabe["id"])
    mk_batch(client, h, shampoo["id"])
    hv = auth(client, "vende")
    r = sell(client, hv, [(jarabe["id"], 2), (shampoo["id"], 1)])
    assert r.status_code == 201, r.text
    sale = r.json()
    assert sale["total_cents"] == 2 * 1500 + 3000          # un solo total para el cliente
    kinds = {v["kind"]: v for v in sale["vouchers"]}
    assert set(kinds) == {"factura", "boleta"}
    assert kinds["factura"]["total_cents"] == 3000 and kinds["factura"]["items"][0]["product_name"] == "Jarabe"
    assert kinds["boleta"]["total_cents"] == 3000 and kinds["boleta"]["items"][0]["product_name"] == "Shampoo"
    assert kinds["factura"]["number"] == 1 and kinds["boleta"]["number"] == 1


def test_numeracion_correlativa_por_tipo_y_por_tienda(client):
    h = auth(client)
    med = mk_product(client, h, "M1", category=MED)
    cui = mk_product(client, h, "C1", category=CUIDADO, name="Crema")
    for store in (A, B):
        mk_batch(client, h, med["id"], store=store)
        mk_batch(client, h, cui["id"], store=store)
    hv, hb = auth(client, "vende"), auth(client, "vendeb")
    n1 = sell(client, hv, [(med["id"], 1)], store=A).json()["vouchers"][0]["number"]
    n2 = sell(client, hv, [(med["id"], 1)], store=A).json()["vouchers"][0]["number"]
    b1 = sell(client, hv, [(cui["id"], 1)], store=A).json()["vouchers"][0]["number"]
    other = sell(client, hb, [(med["id"], 1)], store=B).json()["vouchers"][0]["number"]
    assert (n1, n2) == (1, 2)       # facturas de la tienda A
    assert b1 == 1                  # boletas llevan su propio contador
    assert other == 1               # la tienda B empieza desde 1


def test_venta_solo_boleta_o_solo_factura(client):
    h = auth(client)
    cui = mk_product(client, h, "C1", category=CUIDADO, name="Crema")
    mk_batch(client, h, cui["id"])
    sale = sell(client, h, [(cui["id"], 2)]).json()
    assert [v["kind"] for v in sale["vouchers"]] == ["boleta"]


def test_descuento_se_reparte_y_suma_exacto(client):
    h = auth(client)
    a = mk_product(client, h, "A1", price=1001, category=MED, name="Prod A")
    b = mk_product(client, h, "B1", price=2003, category=CUIDADO, name="Prod B")
    mk_batch(client, h, a["id"])
    mk_batch(client, h, b["id"])
    sale = sell(client, h, [(a["id"], 1), (b["id"], 1)], discount_cents=301).json()
    assert sum(v["discount_cents"] for v in sale["vouchers"]) == 301
    assert sum(v["total_cents"] for v in sale["vouchers"]) == sale["total_cents"] == 1001 + 2003 - 301


def test_el_tipo_de_comprobante_lo_define_el_servidor(client):
    h = auth(client)
    p = mk_product(client, h, category=CUIDADO)
    mk_batch(client, h, p["id"])
    body = {"store_id": A, "items": [{"product_id": p["id"], "quantity": 1, "voucher_type": "factura"}],
            "payment_method": "efectivo"}
    assert client.post("/sales", headers=h, json=body).status_code == 422  # campo no permitido
    assert client.post("/sales", headers=h, json={**body, "voucher_type": "factura"}).status_code == 422


def test_venta_fefo_y_stock(client):
    h = auth(client)
    p = mk_product(client, h)
    mk_batch(client, h, p["id"], "LARGO", FUTURE, 10)
    mk_batch(client, h, p["id"], "CORTO", SOON, 5)
    hv = auth(client, "vende")
    r = sell(client, hv, [(p["id"], 8)])
    assert r.status_code == 201, r.text
    items = r.json()["vouchers"][0]["items"]
    assert {i["batch_number"]: i["quantity"] for i in items} == {"CORTO": 5, "LARGO": 3}
    assert client.get(f"/products/{p['id']}", headers=hv).json()["stock"] == 7


def test_no_vende_mas_de_lo_que_hay_y_no_descuenta(client):
    h = auth(client)
    p = mk_product(client, h)
    mk_batch(client, h, p["id"], qty=3)
    assert sell(client, h, [(p["id"], 4)]).status_code == 409
    assert client.get(f"/products/{p['id']}", params={"store_id": A}, headers=h).json()["stock"] == 3


def test_lote_vencido_no_se_vende(client):
    from app.database import SessionLocal
    from app.models import Batch
    h = auth(client)
    p = mk_product(client, h)
    b = mk_batch(client, h, p["id"], qty=10)
    with SessionLocal() as db:
        db.get(Batch, b["id"]).expiry_date = today() - timedelta(days=1)
        db.commit()
    assert sell(client, h, [(p["id"], 1)]).status_code == 409
    assert client.get("/reports/expiring", headers=h).json()[0]["expired"] is True


def test_ingreso_de_lote_vencido_rechazado(client):
    h = auth(client)
    p = mk_product(client, h)
    r = client.post("/inventory/batches", headers=h, json={
        "store_id": A, "product_id": p["id"], "batch_number": "V",
        "expiry_date": today().isoformat(), "quantity": 5})
    assert r.status_code == 422


def test_cantidades_invalidas(client):
    h = auth(client)
    p = mk_product(client, h)
    mk_batch(client, h, p["id"])
    for q in (0, -5):
        assert sell(client, h, [(p["id"], q)]).status_code == 422


def test_receta_y_controlados(client):
    h = auth(client)
    p = mk_product(client, h, code="AMOX", requires_prescription=True)
    c = mk_product(client, h, code="TRAMA", controlled=True, name="Tramadol")
    mk_batch(client, h, p["id"])
    mk_batch(client, h, c["id"])
    assert sell(client, h, [(p["id"], 1)]).status_code == 422
    assert sell(client, h, [(p["id"], 1)], prescription_ref="REC-001").status_code == 201
    assert sell(client, h, [(c["id"], 1)], prescription_ref="REC-002").status_code == 422
    assert sell(client, h, [(c["id"], 1)], prescription_ref="REC-002", customer_name="Juan Pérez").status_code == 201


def test_limite_de_descuento_vendedor(client):
    h = auth(client)
    p = mk_product(client, h, price=1000)
    mk_batch(client, h, p["id"])
    hv = auth(client, "vende")
    assert sell(client, hv, [(p["id"], 1)], discount_cents=101).status_code == 403
    assert sell(client, hv, [(p["id"], 1)], discount_cents=100).status_code == 201
    assert sell(client, h, [(p["id"], 1)], discount_cents=500).status_code == 201
    assert sell(client, h, [(p["id"], 1)], discount_cents=5000).status_code == 422


# ---------------- Aislamiento entre tiendas ----------------
def test_stock_separado_por_tienda(client):
    h = auth(client)
    p = mk_product(client, h)
    mk_batch(client, h, p["id"], store=A, qty=10)
    mk_batch(client, h, p["id"], "LB", store=B, qty=4)
    hv, hb = auth(client, "vende"), auth(client, "vendeb")
    assert client.get(f"/products/{p['id']}", headers=hv).json()["stock"] == 10
    assert client.get(f"/products/{p['id']}", headers=hb).json()["stock"] == 4
    assert client.get(f"/products/{p['id']}", headers=h).json()["stock"] == 14                    # dueño: todas
    assert client.get(f"/products/{p['id']}", params={"store_id": B}, headers=h).json()["stock"] == 4
    assert sell(client, hb, [(p["id"], 5)], store=B).status_code == 409  # B solo tiene 4
    assert sell(client, hb, [(p["id"], 4)], store=B).status_code == 201
    assert client.get(f"/products/{p['id']}", headers=hv).json()["stock"] == 10  # A no cambió


def test_vendedor_y_encargado_no_cruzan_de_tienda(client):
    h, he, hv = auth(client), auth(client, "encarga"), auth(client, "vende")
    p = mk_product(client, h)
    mk_batch(client, h, p["id"], store=B, qty=10)
    assert sell(client, hv, [(p["id"], 1)], store=B).status_code == 403        # vendedor A vende en B
    assert client.get("/products", params={"store_id": B}, headers=hv).status_code == 403
    r = client.post("/inventory/batches", headers=he, json={                     # encargado A ingresa en B
        "store_id": B, "product_id": p["id"], "batch_number": "X", "expiry_date": FUTURE, "quantity": 5})
    assert r.status_code == 403
    r = client.post("/inventory/batches", headers=he, json={                     # sin store_id usa la suya
        "product_id": p["id"], "batch_number": "X", "expiry_date": FUTURE, "quantity": 5})
    assert r.status_code == 201 and r.json()["store_id"] == A
    assert client.get("/reports/low-stock", params={"store_id": B}, headers=he).status_code == 403


def test_dueno_debe_indicar_tienda_para_escribir(client):
    h = auth(client)
    p = mk_product(client, h)
    r = client.post("/inventory/batches", headers=h, json={
        "product_id": p["id"], "batch_number": "X", "expiry_date": FUTURE, "quantity": 5})
    assert r.status_code == 422
    body = {"items": [{"product_id": p["id"], "quantity": 1}], "payment_method": "efectivo"}
    assert client.post("/sales", headers=h, json=body).status_code == 422


def test_encargado_no_ajusta_lotes_de_otra_tienda(client):
    h, he = auth(client), auth(client, "encarga")
    p = mk_product(client, h)
    lote_b = mk_batch(client, h, p["id"], store=B, qty=10)
    assert client.post(f"/inventory/batches/{lote_b['id']}/adjust", headers=he,
                       json={"delta": -1, "reason": "intento"}).status_code == 404
    lote_a = mk_batch(client, h, p["id"], "LA", store=A, qty=10)
    assert client.post(f"/inventory/batches/{lote_a['id']}/adjust", headers=he,
                       json={"delta": -1, "reason": "rotura"}).json()["quantity"] == 9


def test_tienda_inactiva_no_vende(client):
    h = auth(client)
    p = mk_product(client, h)
    mk_batch(client, h, p["id"])
    assert client.patch(f"/stores/{A}", headers=h, json={"is_active": False}).status_code == 200
    assert sell(client, h, [(p["id"], 1)]).status_code == 404


def test_idor_ventas(client):
    h, he = auth(client), auth(client, "encarga")
    p = mk_product(client, h)
    mk_batch(client, h, p["id"])
    mk_batch(client, h, p["id"], "LB", store=B)
    h1, h2, hb = auth(client, "vende"), auth(client, "vende2"), auth(client, "vendeb")
    sid = sell(client, h1, [(p["id"], 1)]).json()["id"]
    assert client.get(f"/sales/{sid}", headers=h1).status_code == 200
    assert client.get(f"/sales/{sid}", headers=h2).status_code == 404   # otro vendedor, misma tienda
    assert client.get(f"/sales/{sid}", headers=hb).status_code == 404   # otra tienda
    assert client.get(f"/sales/{sid}", headers=he).status_code == 200   # encargado de esa tienda
    assert client.get(f"/sales/{sid}", headers=h).status_code == 200    # dueño
    assert client.get("/sales", headers=h2).json() == []
    sid_b = sell(client, hb, [(p["id"], 1)], store=B).json()["id"]
    assert client.get(f"/sales/{sid_b}", headers=he).status_code == 404  # encargado A no ve ventas de B
    assert len(client.get("/sales", headers=h).json()) == 2


def test_anular_venta(client):
    h, he, hv, hb = auth(client), auth(client, "encarga"), auth(client, "vende"), auth(client, "vendeb")
    p = mk_product(client, h)
    mk_batch(client, h, p["id"], qty=10)
    sid = sell(client, hv, [(p["id"], 4)]).json()["id"]
    assert client.post(f"/sales/{sid}/void", headers=hv, json={"reason": "error"}).status_code == 403
    assert client.post(f"/sales/{sid}/void", headers=hb, json={"reason": "error"}).status_code == 403
    r = client.post(f"/sales/{sid}/void", headers=he, json={"reason": "error de cobro"})
    assert r.status_code == 200 and r.json()["status"] == "voided"
    assert client.get(f"/products/{p['id']}", headers=hv).json()["stock"] == 10
    assert client.post(f"/sales/{sid}/void", headers=h, json={"reason": "otra vez"}).status_code == 409
    assert client.get(f"/products/{p['id']}", headers=hv).json()["stock"] == 10


# ---------------- Inventario, reportes, auditoría ----------------
def test_ajuste_no_deja_negativo_y_exige_motivo(client):
    h = auth(client)
    p = mk_product(client, h)
    b = mk_batch(client, h, p["id"], qty=5)
    assert client.post(f"/inventory/batches/{b['id']}/adjust", headers=h,
                       json={"delta": -6, "reason": "merma"}).status_code == 409
    assert client.post(f"/inventory/batches/{b['id']}/adjust", headers=h,
                       json={"delta": -2, "reason": ""}).status_code == 422
    r = client.post(f"/inventory/batches/{b['id']}/adjust", headers=h, json={"delta": -2, "reason": "rotura"})
    assert r.json()["quantity"] == 3


def test_reportes_por_tienda_y_consolidado(client):
    h, he = auth(client), auth(client, "encarga")
    med = mk_product(client, h, "M1", price=500, category=MED)
    cui = mk_product(client, h, "C1", price=300, category=CUIDADO, name="Crema")
    for s in (A, B):
        mk_batch(client, h, med["id"], store=s, qty=4, expiry=SOON)
        mk_batch(client, h, cui["id"], store=s, qty=50)
    sell(client, h, [(med["id"], 2), (cui["id"], 1)], store=A)
    sell(client, h, [(med["id"], 1)], store=B)
    t = today().isoformat()
    q = {"date_from": t, "date_to": t}
    low = client.get("/reports/low-stock", params={"store_id": A}, headers=h).json()
    assert [x["code"] for x in low] == ["M1"]                                  # 2 de stock <= mínimo 5
    assert len(client.get("/reports/expiring", params={"days": 60, "store_id": A}, headers=h).json()) == 1
    ea = client.get("/reports/sales-summary", params=q, headers=he).json()     # encargado: solo su tienda
    assert ea["store_id"] == A and ea["total_cents"] == 1300 and ea["sales_count"] == 1
    assert ea["by_voucher_kind"] == {"factura": {"count": 1, "total_cents": 1000},
                                     "boleta": {"count": 1, "total_cents": 300}}
    todo = client.get("/reports/sales-summary", params=q, headers=h).json()    # dueño: consolidado
    assert todo["total_cents"] == 1800 and todo["sales_count"] == 2
    assert {x["store"]: x["total_cents"] for x in todo["by_store"]} == {"Tienda A": 1300, "Tienda B": 500}
    assert client.get("/reports/sales-summary", params={**q, "store_id": B}, headers=he).status_code == 403


def test_auditoria_registra_y_no_guarda_secretos(client):
    login(client, "vende", "claveinventada-123")
    h = auth(client)
    logs = client.get("/audit", headers=h).json()
    assert {"login_fail", "login_ok"} <= {e["action"] for e in logs}
    assert "claveinventada" not in str(logs) and PW not in str(logs)


def test_cabeceras_de_seguridad(client):
    r = client.get("/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["cache-control"] == "no-store"
