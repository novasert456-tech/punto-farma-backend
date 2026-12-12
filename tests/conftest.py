import os
import tempfile

_tmp = tempfile.mkdtemp()
os.environ["FARMACIA_SECRET_KEY"] = "test-secret-key-" + "x" * 40
os.environ["FARMACIA_ENV"] = "test"
os.environ["FARMACIA_DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import security  # noqa: E402
from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Category, User  # noqa: E402
from app.services import create_store  # noqa: E402

PW = "Clave-Segura-2026"


@pytest.fixture()
def client():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    security.login_limiter.reset()
    with SessionLocal() as db:
        a = create_store(db, "Tienda A")   # id 1
        b = create_store(db, "Tienda B")   # id 2
        db.add(Category(name="Medicamentos", voucher_type="factura"))        # id 1
        db.add(Category(name="Cuidado personal", voucher_type="boleta"))     # id 2
        h = security.hash_password(PW)
        db.add_all([
            User(username="admin", full_name="Dueño", role="admin", password_hash=h),
            User(username="encarga", full_name="Encargada A", role="encargado", store_id=a.id, password_hash=h),
            User(username="vende", full_name="Vendedor A", role="vendedor", store_id=a.id, password_hash=h),
            User(username="vende2", full_name="Vendedor A2", role="vendedor", store_id=a.id, password_hash=h),
            User(username="vendeb", full_name="Vendedor B", role="vendedor", store_id=b.id, password_hash=h),
        ])
        db.commit()
    with TestClient(app) as c:
        yield c


def login(client, username="admin", password=PW):
    r = client.post("/auth/login", data={"username": username, "password": password})
    return r


def auth(client, username="admin"):
    r = login(client, username)
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}
