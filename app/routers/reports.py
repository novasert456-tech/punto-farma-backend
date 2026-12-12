from datetime import date, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import require_admin, require_manager
from ..models import AuditLog, Batch, Product, Sale, SaleItem, Store, User, Voucher
from ..schemas import AuditOut
from ..services import store_scope
from ..utils import local_day_start_utc, today
from .inventory import batch_out
from .products import stock_map

router = APIRouter(tags=["reportes"])


@router.get("/reports/low-stock")
def low_stock(store_id: int | None = None, user: User = Depends(require_manager),
              db: Session = Depends(get_db)):
    sid = store_scope(user, store_id)
    products = db.scalars(select(Product).where(Product.is_active.is_(True))).all()
    stocks = stock_map(db, sid)
    return sorted(
        [{"id": p.id, "code": p.code, "name": p.name, "stock": stocks.get(p.id, 0),
          "min_stock": p.min_stock} for p in products if stocks.get(p.id, 0) <= p.min_stock],
        key=lambda r: r["stock"])


@router.get("/reports/expiring")
def expiring(days: int = Query(default=60, ge=0, le=730), store_id: int | None = None,
             user: User = Depends(require_manager), db: Session = Depends(get_db)):
    """Lotes con stock que vencen dentro de `days` días (incluye los ya vencidos)."""
    sid = store_scope(user, store_id)
    stmt = (select(Batch).where(Batch.quantity > 0, Batch.expiry_date <= today() + timedelta(days=days))
            .order_by(Batch.expiry_date))
    if sid is not None:
        stmt = stmt.where(Batch.store_id == sid)
    return [batch_out(b) for b in db.scalars(stmt)]


@router.get("/reports/sales-summary")
def sales_summary(date_from: date, date_to: date, store_id: int | None = None,
                  user: User = Depends(require_manager), db: Session = Depends(get_db)):
    sid = store_scope(user, store_id)
    start = local_day_start_utc(date_from)
    end = local_day_start_utc(date_to + timedelta(days=1))
    ok = [Sale.status == "completed", Sale.created_at >= start, Sale.created_at < end]
    if sid is not None:
        ok.append(Sale.store_id == sid)
    count, total = db.execute(select(func.count(Sale.id), func.coalesce(func.sum(Sale.total_cents), 0))
                              .where(*ok)).one()
    by_pay = {m: int(t) for m, t in db.execute(
        select(Sale.payment_method, func.sum(Sale.total_cents)).where(*ok).group_by(Sale.payment_method))}
    by_kind = {k: {"count": int(c), "total_cents": int(t)} for k, c, t in db.execute(
        select(Voucher.kind, func.count(Voucher.id), func.sum(Voucher.total_cents))
        .join(Sale, Sale.id == Voucher.sale_id).where(*ok).group_by(Voucher.kind))}
    top = db.execute(
        select(Product.name, func.sum(SaleItem.quantity).label("units"),
               func.sum(SaleItem.quantity * SaleItem.unit_price_cents))
        .join(SaleItem, SaleItem.product_id == Product.id).join(Sale, Sale.id == SaleItem.sale_id)
        .where(*ok).group_by(Product.id).order_by(func.sum(SaleItem.quantity).desc()).limit(10)).all()
    result = {"store_id": sid, "date_from": date_from, "date_to": date_to, "sales_count": count,
              "total_cents": int(total), "by_payment_method": by_pay, "by_voucher_kind": by_kind,
              "top_products": [{"name": n, "units": int(u), "total_cents": int(t)} for n, u, t in top]}
    if sid is None:  # consolidado del dueño: desglose por tienda
        result["by_store"] = [
            {"store_id": i, "store": n, "sales_count": int(c), "total_cents": int(t)}
            for i, n, c, t in db.execute(
                select(Store.id, Store.name, func.count(Sale.id), func.coalesce(func.sum(Sale.total_cents), 0))
                .join(Sale, Sale.store_id == Store.id).where(*ok).group_by(Store.id).order_by(Store.name))]
    return result


@router.get("/audit", response_model=list[AuditOut])
def audit_log(action: str | None = Query(default=None, max_length=50),
              limit: int = Query(default=100, ge=1, le=500), offset: int = Query(default=0, ge=0),
              admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    stmt = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit).offset(offset)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    return db.scalars(stmt).all()
