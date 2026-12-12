from datetime import date, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import require_admin, require_manager
from ..models import (
    AuditLog, Batch, CatalogRequest, Product, Sale, SaleItem, StockRequest, Store,
    SupplierInvoice, SupplierPurchaseOrder, User, Voucher,
)
from ..schemas import AuditOut
from ..services import store_scope
from ..utils import local_day_start_utc, today
from .inventory import batch_out
from .products import stock_map

router = APIRouter(tags=["reportes"])


@router.get("/reports/central-dashboard")
def central_dashboard(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Consolidated current-day operational overview for the Central owner."""
    day = today()
    start = local_day_start_utc(day)
    end = local_day_start_utc(day + timedelta(days=1))
    locations = db.scalars(
        select(Store).where(Store.location_type.in_(("store", "branch")))
        .order_by(Store.business_id, Store.location_type, Store.name)
    ).all()
    active_products = db.scalars(
        select(Product).where(Product.is_active.is_(True)).order_by(Product.id)
    ).all()

    sales_by_location = {
        store_id: (int(count), int(total))
        for store_id, count, total in db.execute(
            select(Sale.store_id, func.count(Sale.id),
                   func.coalesce(func.sum(Sale.total_cents), 0))
            .where(Sale.status == "completed", Sale.created_at >= start, Sale.created_at < end)
            .group_by(Sale.store_id)
        )
    }
    staff_by_location = {
        store_id: int(count)
        for store_id, count in db.execute(
            select(User.store_id, func.count(User.id))
            .where(User.is_active.is_(True), User.store_id.is_not(None))
            .group_by(User.store_id)
        )
    }
    stock_requests_by_location = {
        store_id: int(count)
        for store_id, count in db.execute(
            select(StockRequest.store_id, func.count(StockRequest.id))
            .where(StockRequest.status == "pending")
            .group_by(StockRequest.store_id)
        )
    }
    catalog_requests_by_location = {
        store_id: int(count)
        for store_id, count in db.execute(
            select(CatalogRequest.store_id, func.count(CatalogRequest.id))
            .where(CatalogRequest.status == "pending")
            .group_by(CatalogRequest.store_id)
        )
    }
    invoice_balance_by_location = {
        store_id: int(balance)
        for store_id, balance in db.execute(
            select(SupplierInvoice.store_id,
                   func.sum(SupplierInvoice.total_cents - SupplierInvoice.paid_cents))
            .where(SupplierInvoice.total_cents > SupplierInvoice.paid_cents)
            .group_by(SupplierInvoice.store_id)
        )
    }

    rows = []
    for location in locations:
        stock = stock_map(db, location.id, [product.id for product in active_products])
        low_stock_count = sum(
            stock.get(product.id, 0) <= product.min_stock for product in active_products
        )
        sale_count, sales_total = sales_by_location.get(location.id, (0, 0))
        rows.append({
            "store_id": location.id,
            "name": location.name,
            "location_type": location.location_type,
            "business_id": location.business_id,
            "parent_store_id": location.parent_store_id,
            "is_active": location.is_active,
            "active_staff": staff_by_location.get(location.id, 0),
            "sales_today_count": sale_count,
            "sales_today_cents": sales_total,
            "low_stock_products": low_stock_count,
            "pending_stock_requests": stock_requests_by_location.get(location.id, 0),
            "pending_catalog_requests": catalog_requests_by_location.get(location.id, 0),
            "unpaid_supplier_invoices_cents": invoice_balance_by_location.get(location.id, 0),
        })

    procurement_statuses = {
        status_name: int(count)
        for status_name, count in db.execute(
            select(SupplierPurchaseOrder.status, func.count(SupplierPurchaseOrder.id))
            .group_by(SupplierPurchaseOrder.status)
        )
    }
    central = db.scalar(select(Store).where(Store.location_type == "central"))
    central_stock_units = 0
    if central:
        central_stock_units = int(db.scalar(
            select(func.coalesce(func.sum(Batch.quantity), 0))
            .where(Batch.store_id == central.id)
        ) or 0)
    total_sales = sum(row["sales_today_cents"] for row in rows)
    total_sales_count = sum(row["sales_today_count"] for row in rows)
    pending_requests = sum(row["pending_stock_requests"] for row in rows)
    pending_catalogs = sum(row["pending_catalog_requests"] for row in rows)
    return {
        "business_date": day,
        "summary": {
            "active_locations": sum(row["is_active"] for row in rows),
            "sales_today_count": total_sales_count,
            "sales_today_cents": total_sales,
            "pending_stock_requests": pending_requests,
            "pending_catalog_requests": pending_catalogs,
            "unpaid_supplier_invoices_cents": sum(
                row["unpaid_supplier_invoices_cents"] for row in rows
            ),
            "central_stock_units": central_stock_units,
            "purchase_orders_by_status": procurement_statuses,
        },
        "locations": rows,
        "not_yet_available": [
            "cash_and_shift_closures",
            "SIN_delivery_and_rejection_status",
            "offline_sync_health",
            "controlled_medicine_register",
        ],
    }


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
    else:
        stmt = stmt.join(Store, Store.id == Batch.store_id).where(Store.location_type != "central")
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
