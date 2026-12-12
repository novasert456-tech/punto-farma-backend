from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .models import VOUCHER_KINDS, Store, User, VoucherCounter


def create_store(db: Session, name: str, address: str | None = None) -> Store:
    """Crea la tienda y sus contadores de comprobantes (factura y boleta)."""
    store = Store(name=name, address=address)
    db.add(store)
    db.flush()
    for kind in VOUCHER_KINDS:
        db.add(VoucherCounter(store_id=store.id, kind=kind, last_number=0))
    db.flush()
    return store


def next_voucher_number(db: Session, store_id: int, kind: str) -> int:
    """Número correlativo atómico por tienda y tipo (sin saltos ni repetidos)."""
    res = db.execute(update(VoucherCounter)
                     .where(VoucherCounter.store_id == store_id, VoucherCounter.kind == kind)
                     .values(last_number=VoucherCounter.last_number + 1))
    if res.rowcount != 1:
        raise HTTPException(500, "Contador de comprobantes no configurado para la tienda")
    return db.scalar(select(VoucherCounter.last_number)
                     .where(VoucherCounter.store_id == store_id, VoucherCounter.kind == kind))


def store_scope(user: User, requested: int | None) -> int | None:
    """Admin (dueño): la tienda que pida, o None = todas.
    Encargado/vendedor: SIEMPRE su tienda; si piden otra -> 403."""
    if user.role == "admin":
        return requested
    if requested is not None and requested != user.store_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No puedes acceder a otra tienda")
    return user.store_id


def require_store(db: Session, user: User, requested: int | None) -> int:
    """Para escrituras: debe haber una tienda concreta, existente y activa."""
    sid = store_scope(user, requested)
    if sid is None:
        raise HTTPException(422, "Indica la tienda (store_id)")
    store = db.get(Store, sid)
    if not store or not store.is_active:
        raise HTTPException(404, "Tienda no encontrada o inactiva")
    return sid
