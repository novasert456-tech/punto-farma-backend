from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .models import Business, VOUCHER_KINDS, Store, User, VoucherCounter


def _create_voucher_counters(db: Session, store: Store) -> None:
    for kind in VOUCHER_KINDS:
        db.add(VoucherCounter(store_id=store.id, kind=kind, last_number=0))


def create_store(
    db: Session,
    name: str,
    address: str | None = None,
    legal_name: str | None = None,
    nit: str | None = None,
) -> Store:
    """Create a legal store and its first operating location."""
    business = Business(legal_name=legal_name or name, nit=nit)
    db.add(business)
    db.flush()
    store = Store(name=name, address=address, business_id=business.id, location_type="store")
    db.add(store)
    db.flush()
    _create_voucher_counters(db, store)
    db.flush()
    return store


def create_branch(db: Session, parent_store: Store, name: str, address: str | None = None) -> Store:
    """Create a branch with independent operations and its parent's legal identity."""
    if parent_store.location_type != "store" or parent_store.parent_store_id is not None:
        raise HTTPException(422, "Una sucursal debe depender directamente de una Tienda")
    branch = Store(
        name=name,
        address=address,
        business_id=parent_store.business_id,
        parent_store_id=parent_store.id,
        location_type="branch",
    )
    db.add(branch)
    db.flush()
    _create_voucher_counters(db, branch)
    db.flush()
    return branch


def ensure_central_inventory(db: Session) -> Store:
    """Return Central's non-fiscal stock location, creating it when needed."""
    location = db.scalar(select(Store).where(Store.location_type == "central"))
    if location:
        return location
    location = Store(
        name="CENTRAL-INVENTORY",
        business_id=None,
        parent_store_id=None,
        location_type="central",
    )
    db.add(location)
    db.flush()
    return location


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
    if not store or not store.is_active or store.location_type == "central":
        raise HTTPException(404, "Tienda no encontrada o inactiva")
    business = db.get(Business, store.business_id)
    if not business or not business.is_active:
        raise HTTPException(404, "Tienda no encontrada o inactiva")
    if store.parent_store_id is not None:
        parent = db.get(Store, store.parent_store_id)
        if not parent or not parent.is_active:
            raise HTTPException(404, "Tienda no encontrada o inactiva")
    return sid
