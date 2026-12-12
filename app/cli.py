"""Uso:  python -m app.cli create-admin"""
import argparse
import getpass
import sys

from sqlalchemy import select

from . import security
from .database import Base, SessionLocal, engine
from .models import Category, Store, User
from .services import create_store


def create_admin(username: str) -> int:
    Base.metadata.create_all(engine)
    username = username.strip().lower()
    pw = getpass.getpass("Contraseña (no se muestra): ")
    if pw != getpass.getpass("Repite la contraseña: "):
        print("Las contraseñas no coinciden.")
        return 1
    problems = security.password_problems(pw, username)
    if problems:
        print("Contraseña inválida: " + "; ".join(problems))
        return 1
    with SessionLocal() as db:
        if db.scalar(select(User).where(User.username == username)):
            print("Ese usuario ya existe.")
            return 1
        db.add(User(username=username, full_name=username, role="admin",
                    password_hash=security.hash_password(pw)))
        # Datos iniciales (editables luego desde el sistema): una tienda y clasificaciones base
        if not db.scalar(select(Store)):
            create_store(db, "Tienda principal")
        if not db.scalar(select(Category)):
            for name, kind in (("Medicamentos", "factura"), ("Cuidado personal", "boleta"),
                               ("Mamaderas y bebé", "boleta"), ("Otros", "boleta")):
                db.add(Category(name=name, voucher_type=kind))
        db.commit()
    print(f"Administrador '{username}' creado.")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create-admin")
    c.add_argument("--username", default="admin")
    args = ap.parse_args()
    sys.exit(create_admin(args.username))
