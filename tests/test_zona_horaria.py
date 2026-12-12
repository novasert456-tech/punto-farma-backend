from datetime import date, datetime, time, timedelta

from app import utils
from .conftest import auth
from .test_api import A, MED, mk_batch, mk_product, sell


def test_hoy_local_es_hora_de_bolivia(monkeypatch):
    # 02:00 UTC del 10/12 = 22:00 del 09/12 en Bolivia
    monkeypatch.setattr(utils, "utcnow", lambda: datetime(2026, 12, 10, 2, 0))
    assert utils.local_today() == date(2026, 12, 9)
    assert utils.local_day_start_utc(date(2026, 12, 9)) == datetime(2026, 12, 9, 4, 0)


def test_venta_nocturna_cuenta_en_el_dia_local(client):
    from app.database import SessionLocal
    from app.models import Sale
    h = auth(client)
    p = mk_product(client, h, price=500, category=MED)
    mk_batch(client, h, p["id"])
    sid = sell(client, h, [(p["id"], 1)]).json()["id"]
    hoy = utils.local_today()
    # 23:30 en Bolivia = 03:30 UTC del día siguiente
    with SessionLocal() as db:
        db.get(Sale, sid).created_at = datetime.combine(hoy, time(23, 30)) + timedelta(hours=4)
        db.commit()
    q = lambda d: client.get("/reports/sales-summary", headers=h,
                             params={"date_from": d.isoformat(), "date_to": d.isoformat()}).json()
    assert q(hoy)["sales_count"] == 1                      # cuenta en el día de Bolivia
    assert q(hoy + timedelta(days=1))["sales_count"] == 0  # no se escapa al día siguiente
    assert len(client.get("/sales", headers=h, params={"date_from": hoy.isoformat(), "date_to": hoy.isoformat()}).json()) == 1
    assert client.get("/sales", headers=h, params={"date_from": (hoy + timedelta(days=1)).isoformat()}).json() == []
