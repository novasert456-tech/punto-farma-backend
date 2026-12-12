from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from .. import audit
from ..config import get_settings
from ..database import get_db
from ..deps import client_ip, current_user, require_manager
from ..models import (
    VOUCHER_KINDS, Batch, Product, Sale, SaleItem, StockMovement, User, Voucher,
)
from ..schemas import SaleCreate, SaleLineOut, SaleOut, SaleVoid, VoucherOut
from ..services import next_voucher_number, require_store, store_scope
from ..utils import local_day_start_utc, today, utcnow

router = APIRouter(prefix="/sales", tags=["ventas"])


def _line(i: SaleItem) -> SaleLineOut:
    return SaleLineOut(product_id=i.product_id, product_name=i.product.name,
                       batch_number=i.batch.batch_number, quantity=i.quantity,
                       unit_price_cents=i.unit_price_cents,
                       line_total_cents=i.quantity * i.unit_price_cents)


def sale_out(s: Sale) -> SaleOut:
    vouchers = []
    for v in sorted(s.vouchers, key=lambda v: VOUCHER_KINDS.index(v.kind)):
        vouchers.append(VoucherOut(
            kind=v.kind, number=v.number, subtotal_cents=v.subtotal_cents,
            discount_cents=v.discount_cents, total_cents=v.total_cents,
            items=[_line(i) for i in s.items if i.voucher_id == v.id]))
    return SaleOut(
        id=s.id, store_id=s.store_id, status=s.status, user_id=s.user_id,
        payment_method=s.payment_method, subtotal_cents=s.subtotal_cents,
        discount_cents=s.discount_cents, total_cents=s.total_cents,
        customer_name=s.customer_name, prescription_ref=s.prescription_ref,
        void_reason=s.void_reason, created_at=s.created_at, vouchers=vouchers)


_LOAD = (selectinload(Sale.vouchers),
         selectinload(Sale.items).selectinload(SaleItem.product),
         selectinload(Sale.items).selectinload(SaleItem.batch))


def _load(db: Session, sale_id: int) -> Sale | None:
    return db.scalar(select(Sale).where(Sale.id == sale_id).options(*_LOAD))


def _can_see(user: User, sale: Sale) -> bool:
    if user.role == "admin":
        return True
    if user.role == "encargado":
        return sale.store_id == user.store_id
    return sale.user_id == user.id


@router.post("", response_model=SaleOut, status_code=201)
def create_sale(p: SaleCreate, request: Request, user: User = Depends(current_user),
                db: Session = Depends(get_db)):
    s = get_settings()
    sid = require_store(db, user, p.store_id)
    wanted: dict[int, int] = {}
    for it in p.items:  # une líneas repetidas del mismo producto
        wanted[it.product_id] = wanted.get(it.product_id, 0) + it.quantity
    if any(q > 10_000 for q in wanted.values()):
        raise HTTPException(422, "Cantidad demasiado grande para un producto")

    products = {x.id: x for x in db.scalars(
        select(Product).where(Product.id.in_(wanted)).options(selectinload(Product.category)))}
    if set(wanted) - set(products):
        raise HTTPException(404, "Algún producto no existe")
    inactive = [x.name for x in products.values() if not x.is_active]
    if inactive:
        raise HTTPException(409, f"Producto inactivo: {', '.join(inactive)}")

    # Reglas de medicamentos con receta / controlados
    if any(x.requires_prescription or x.controlled for x in products.values()) and not p.prescription_ref:
        raise HTTPException(422, "La venta incluye medicamentos con receta: indica el número de receta")
    if any(x.controlled for x in products.values()) and not p.customer_name:
        raise HTTPException(422, "Medicamento controlado: indica el nombre del cliente")

    # Precio y tipo de comprobante SIEMPRE desde la base de datos, nunca desde el cliente
    kind_of = {pid: products[pid].category.voucher_type for pid in wanted}
    sub_by_kind: dict[str, int] = {}
    for pid, q in wanted.items():
        sub_by_kind[kind_of[pid]] = sub_by_kind.get(kind_of[pid], 0) + products[pid].price_cents * q
    subtotal = sum(sub_by_kind.values())
    if p.discount_cents > subtotal:
        raise HTTPException(422, "El descuento no puede superar el subtotal")
    if user.role == "vendedor" and p.discount_cents * 100 > subtotal * s.seller_max_discount_pct:
        raise HTTPException(403, f"Descuento máximo para vendedores: {s.seller_max_discount_pct}%")

    sale = Sale(store_id=sid, user_id=user.id, payment_method=p.payment_method,
                subtotal_cents=subtotal, discount_cents=p.discount_cents,
                total_cents=subtotal - p.discount_cents,
                customer_name=p.customer_name, prescription_ref=p.prescription_ref)
    db.add(sale)
    db.flush()

    # Una venta -> un comprobante por tipo (factura / boleta). El descuento se reparte
    # proporcionalmente y el resto de centavos va al primer comprobante.
    kinds = [k for k in VOUCHER_KINDS if k in sub_by_kind]
    disc = {k: (p.discount_cents * sub_by_kind[k] // subtotal if subtotal else 0) for k in kinds}
    disc[kinds[0]] += p.discount_cents - sum(disc.values())
    vouchers: dict[str, Voucher] = {}
    for k in kinds:
        v = Voucher(sale_id=sale.id, store_id=sid, kind=k,
                    number=next_voucher_number(db, sid, k), subtotal_cents=sub_by_kind[k],
                    discount_cents=disc[k], total_cents=sub_by_kind[k] - disc[k])
        db.add(v)
        vouchers[k] = v
    db.flush()

    # FEFO en la tienda: primero lo que vence antes; nunca lotes vencidos
    for pid, qty in wanted.items():
        remaining = qty
        batches = db.scalars(select(Batch).where(
            Batch.store_id == sid, Batch.product_id == pid, Batch.quantity > 0,
            Batch.expiry_date >= today()).order_by(Batch.expiry_date, Batch.id)).all()
        for b in batches:
            if remaining == 0:
                break
            take = min(remaining, b.quantity)
            # UPDATE atómico: imposible vender más de lo que hay aunque haya ventas simultáneas
            res = db.execute(update(Batch).where(Batch.id == b.id, Batch.quantity >= take)
                             .values(quantity=Batch.quantity - take))
            if res.rowcount != 1:
                raise HTTPException(409, "El stock cambió mientras vendías, reintenta")
            db.add(SaleItem(sale_id=sale.id, voucher_id=vouchers[kind_of[pid]].id, product_id=pid,
                            batch_id=b.id, quantity=take, unit_price_cents=products[pid].price_cents))
            db.add(StockMovement(batch_id=b.id, user_id=user.id, kind="sale", delta=-take,
                                 sale_id=sale.id))
            remaining -= take
        if remaining > 0:
            raise HTTPException(409, f"Stock insuficiente de {products[pid].name} en esta tienda")

    nums = ", ".join(f"{k} {vouchers[k].number}" for k in kinds)
    audit.log(db, "sale_created", user=user,
              detail=f"venta {sale.id} tienda {sid} total {sale.total_cents} ({nums})",
              ip=client_ip(request))
    db.commit()
    return sale_out(_load(db, sale.id))


@router.get("", response_model=list[SaleOut])
def list_sales(date_from: date | None = None, date_to: date | None = None, store_id: int | None = None,
               limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0),
               user: User = Depends(current_user), db: Session = Depends(get_db)):
    stmt = select(Sale).order_by(Sale.id.desc()).limit(limit).offset(offset).options(*_LOAD)
    if user.role == "vendedor":  # el vendedor solo ve lo suyo (evita IDOR)
        store_scope(user, store_id)
        stmt = stmt.where(Sale.user_id == user.id)
    else:
        sid = store_scope(user, store_id)  # encargado: su tienda; dueño: la que pida o todas
        if sid is not None:
            stmt = stmt.where(Sale.store_id == sid)
    if date_from:
        stmt = stmt.where(Sale.created_at >= local_day_start_utc(date_from))
    if date_to:
        stmt = stmt.where(Sale.created_at < local_day_start_utc(date_to + timedelta(days=1)))
    return [sale_out(x) for x in db.scalars(stmt)]


@router.get("/{sale_id}", response_model=SaleOut)
def get_sale(sale_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    sale = _load(db, sale_id)
    if not sale or not _can_see(user, sale):  # mismo 404 para no revelar si existe
        raise HTTPException(404, "Venta no encontrada")
    return sale_out(sale)


@router.post("/{sale_id}/void", response_model=SaleOut)
def void_sale(sale_id: int, p: SaleVoid, request: Request, user: User = Depends(require_manager),
              db: Session = Depends(get_db)):
    sale = _load(db, sale_id)
    if not sale or not _can_see(user, sale):
        raise HTTPException(404, "Venta no encontrada")
    # marca como anulada solo si sigue completada (evita doble anulación simultánea)
    res = db.execute(update(Sale).where(Sale.id == sale_id, Sale.status == "completed")
                     .values(status="voided", void_reason=p.reason, voided_by=user.id,
                             voided_at=utcnow()))
    if res.rowcount != 1:
        raise HTTPException(409, "La venta ya está anulada")
    for it in sale.items:
        db.execute(update(Batch).where(Batch.id == it.batch_id)
                   .values(quantity=Batch.quantity + it.quantity))
        db.add(StockMovement(batch_id=it.batch_id, user_id=user.id, kind="void",
                             delta=it.quantity, reason=p.reason, sale_id=sale.id))
    audit.log(db, "sale_voided", user=user, detail=f"venta {sale_id}: {p.reason}", ip=client_ip(request))
    db.commit()
    db.expire_all()
    return sale_out(_load(db, sale_id))
