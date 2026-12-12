from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit
from ..database import get_db
from ..deps import client_ip, require_admin, require_manager
from ..models import Batch, Product, StockMovement, Store, Supplier, User
from ..schemas import BatchIn, BatchOut, StockAdjust, SupplierIn, SupplierOut
from ..services import require_store, store_scope
from ..utils import today

router = APIRouter(prefix="/inventory", tags=["inventario (dueño / encargado)"])


def batch_out(b: Batch) -> BatchOut:
    return BatchOut(id=b.id, store_id=b.store_id, product_id=b.product_id, product_name=b.product.name,
                    supplier_id=b.supplier_id, batch_number=b.batch_number,
                    expiry_date=b.expiry_date, quantity=b.quantity, cost_cents=b.cost_cents,
                    expired=b.expiry_date < today())


@router.post("/suppliers", response_model=SupplierOut, status_code=201)
def create_supplier(p: SupplierIn, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    s = Supplier(**p.model_dump())
    db.add(s)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Ya existe un proveedor con ese nombre")
    return s


@router.get("/suppliers", response_model=list[SupplierOut])
def list_suppliers(user: User = Depends(require_admin), db: Session = Depends(get_db)):
    return db.scalars(select(Supplier).order_by(Supplier.name)).all()


@router.post("/batches", response_model=BatchOut, status_code=201)
def receive_batch(p: BatchIn, request: Request, user: User = Depends(require_manager),
                  db: Session = Depends(get_db)):
    """Ingreso de mercadería a UNA tienda. Si el lote ya existe en esa tienda, suma cantidad."""
    sid = require_store(db, user, p.store_id)
    if not db.get(Product, p.product_id):
        raise HTTPException(404, "Producto no encontrado")
    if p.supplier_id and not db.get(Supplier, p.supplier_id):
        raise HTTPException(404, "Proveedor no encontrado")
    if p.expiry_date <= today():
        raise HTTPException(422, "No se puede ingresar un lote vencido o que vence hoy")
    batch = db.scalar(select(Batch).where(Batch.store_id == sid, Batch.product_id == p.product_id,
                                          Batch.batch_number == p.batch_number))
    if batch:
        if batch.expiry_date != p.expiry_date:
            raise HTTPException(409, "El lote existe con otra fecha de vencimiento")
        db.execute(update(Batch).where(Batch.id == batch.id)
                   .values(quantity=Batch.quantity + p.quantity))
        db.refresh(batch)
    else:
        data = p.model_dump()
        data["store_id"] = sid
        batch = Batch(**data)
        db.add(batch)
        db.flush()
    db.add(StockMovement(batch_id=batch.id, user_id=user.id, kind="purchase", delta=p.quantity))
    audit.log(db, "stock_received", user=user,
              detail=f"tienda {sid} producto {p.product_id} lote {p.batch_number} +{p.quantity}",
              ip=client_ip(request))
    db.commit()
    return batch_out(batch)


@router.get("/batches", response_model=list[BatchOut])
def list_batches(product_id: int | None = None, store_id: int | None = None,
                 only_with_stock: bool = True,
                 limit: int = Query(default=100, ge=1, le=500), offset: int = Query(default=0, ge=0),
                 user: User = Depends(require_manager), db: Session = Depends(get_db)):
    sid = store_scope(user, store_id)
    stmt = select(Batch).order_by(Batch.expiry_date, Batch.id).limit(limit).offset(offset)
    if sid is not None:
        location = db.get(Store, sid)
        if location and location.location_type == "central":
            raise HTTPException(422, "Consulta el inventario central en /procurement/central-stock")
        stmt = stmt.where(Batch.store_id == sid)
    else:
        stmt = stmt.join(Store, Store.id == Batch.store_id).where(Store.location_type != "central")
    if product_id is not None:
        stmt = stmt.where(Batch.product_id == product_id)
    if only_with_stock:
        stmt = stmt.where(Batch.quantity > 0)
    return [batch_out(b) for b in db.scalars(stmt)]


@router.post("/batches/{batch_id}/adjust", response_model=BatchOut)
def adjust_batch(batch_id: int, p: StockAdjust, request: Request,
                 user: User = Depends(require_manager), db: Session = Depends(get_db)):
    """Ajuste manual (merma, rotura, conteo físico). Exige motivo y queda auditado."""
    if p.delta == 0:
        raise HTTPException(422, "El ajuste no puede ser 0")
    batch = db.get(Batch, batch_id)
    # un encargado no puede tocar lotes de otra tienda (y no se revela que existen)
    if not batch or (user.role != "admin" and batch.store_id != user.store_id):
        raise HTTPException(404, "Lote no encontrado")
    res = db.execute(update(Batch).where(Batch.id == batch_id, Batch.quantity + p.delta >= 0)
                     .values(quantity=Batch.quantity + p.delta))
    if res.rowcount != 1:
        raise HTTPException(409, "El ajuste dejaría el stock en negativo")
    db.add(StockMovement(batch_id=batch_id, user_id=user.id, kind="adjustment",
                         delta=p.delta, reason=p.reason))
    audit.log(db, "stock_adjusted", user=user, detail=f"lote {batch_id} {p.delta:+d}: {p.reason}",
              ip=client_ip(request))
    db.commit()
    db.refresh(batch)
    return batch_out(batch)
