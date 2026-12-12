from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from .. import audit
from ..database import get_db
from ..deps import client_ip, require_admin, require_manager
from ..models import (
    Batch, Business, CatalogRequest, Product, PurchaseReceipt, PurchaseReceiptLine, StockMovement,
    StockRequest, StockRequestLine, StockTransfer, Store, Supplier, SupplierInvoice,
    SupplierPayment, SupplierPurchaseOrder, SupplierPurchaseOrderLine, User,
)
from ..schemas import (
    CatalogRequestIn, CatalogRequestOut, PurchaseOrderIn, PurchaseOrderOut, PurchaseReceiptIn,
    PurchaseDispatchIn, StockRequestDecision, StockRequestIn, StockRequestOut,
    SupplierInvoiceIn, SupplierInvoiceOut, SupplierPaymentIn,
)
from ..services import ensure_central_inventory, require_store
from ..utils import today, utcnow
from .inventory import batch_out
from .products import stock_map

router = APIRouter(prefix="/procurement", tags=["central: catálogos y compras"])
catalog_router = APIRouter(prefix="/catalog-requests", tags=["central: solicitudes de catálogo"])


@router.post("/stock-requests", response_model=StockRequestOut, status_code=201)
def create_stock_request(p: StockRequestIn, request: Request,
                         manager: User = Depends(require_manager), db: Session = Depends(get_db)):
    if manager.role == "admin":
        raise HTTPException(403, "Las solicitudes de reposición se crean desde una tienda o sucursal")
    store_id = require_store(db, manager, manager.store_id)
    product_ids = [line.product_id for line in p.lines]
    if len(set(product_ids)) != len(product_ids):
        raise HTTPException(422, "No repitas productos en la misma solicitud")
    products = db.scalars(select(Product).where(Product.id.in_(product_ids))).all()
    if len(products) != len(set(product_ids)) or any(not product.is_active for product in products):
        raise HTTPException(404, "Producto no encontrado o inactivo")
    item = StockRequest(store_id=store_id, requested_by=manager.id, note=p.note)
    item.lines = [
        StockRequestLine(product_id=line.product_id, quantity=line.quantity)
        for line in p.lines
    ]
    db.add(item)
    db.flush()
    audit.log(db, "stock_request_created", user=manager,
              detail=f"solicitud {item.id}, ubicación {store_id}", ip=client_ip(request))
    db.commit()
    return _request_out(db.scalar(
        select(StockRequest).where(StockRequest.id == item.id)
        .options(selectinload(StockRequest.lines).selectinload(StockRequestLine.product))
    ))


@router.get("/stock-requests", response_model=list[StockRequestOut])
def list_stock_requests(user: User = Depends(require_manager), db: Session = Depends(get_db)):
    stmt = select(StockRequest).options(
        selectinload(StockRequest.lines).selectinload(StockRequestLine.product)
    ).order_by(StockRequest.id.desc())
    if user.role != "admin":
        stmt = stmt.where(StockRequest.store_id == user.store_id)
    return [_request_out(item) for item in db.scalars(stmt)]


@router.post("/stock-requests/{request_id}/approve", response_model=StockRequestOut)
def approve_stock_request(request_id: int, p: StockRequestDecision, request: Request,
                          admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    item = db.scalar(select(StockRequest).where(StockRequest.id == request_id).options(
        selectinload(StockRequest.lines).selectinload(StockRequestLine.product)
    ))
    if not item:
        raise HTTPException(404, "Solicitud de reposición no encontrada")
    if item.status != "pending":
        raise HTTPException(409, "La solicitud ya fue atendida")
    item.status = "approved"
    item.decided_by = admin.id
    item.decided_at = utcnow()
    item.decision_reason = p.reason
    audit.log(db, "stock_request_approved", user=admin,
              detail=f"solicitud {item.id}, ubicación {item.store_id}", ip=client_ip(request))
    db.commit()
    return _request_out(item)


@router.post("/stock-requests/{request_id}/reject", response_model=StockRequestOut)
def reject_stock_request(request_id: int, p: StockRequestDecision, request: Request,
                         admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    if not p.reason or len(p.reason.strip()) < 3:
        raise HTTPException(422, "Indica el motivo del rechazo")
    item = db.scalar(select(StockRequest).where(StockRequest.id == request_id).options(
        selectinload(StockRequest.lines).selectinload(StockRequestLine.product)
    ))
    if not item:
        raise HTTPException(404, "Solicitud de reposición no encontrada")
    if item.status != "pending":
        raise HTTPException(409, "La solicitud ya fue atendida")
    item.status = "rejected"
    item.decided_by = admin.id
    item.decided_at = utcnow()
    item.decision_reason = p.reason
    audit.log(db, "stock_request_rejected", user=admin,
              detail=f"solicitud {item.id}, ubicación {item.store_id}: {p.reason}",
              ip=client_ip(request))
    db.commit()
    return _request_out(item)


def _order_out(order: SupplierPurchaseOrder) -> PurchaseOrderOut:
    return PurchaseOrderOut(
        id=order.id,
        supplier_id=order.supplier_id,
        supplier_name=order.supplier.name,
        created_by=order.created_by,
        status=order.status,
        total_cents=order.total_cents,
        note=order.note,
        approved_by=order.approved_by,
        approved_at=order.approved_at,
        decision_reason=order.decision_reason,
        created_at=order.created_at,
        ordered_at=order.ordered_at,
        lines=[{
            "id": line.id,
            "stock_request_line_id": line.stock_request_line_id,
            "product_id": line.product_id,
            "product_code": line.product.code,
            "product_name": line.product.name,
            "target_store_id": line.target_store_id,
            "quantity": line.quantity,
            "received_quantity": line.received_quantity,
            "accepted_quantity": line.accepted_quantity,
            "distributed_quantity": line.distributed_quantity,
            "unit_cost_cents": line.unit_cost_cents,
        } for line in order.lines],
    )


def _request_out(item: StockRequest) -> StockRequestOut:
    return StockRequestOut(
        id=item.id,
        store_id=item.store_id,
        requested_by=item.requested_by,
        status=item.status,
        note=item.note,
        decision_reason=item.decision_reason,
        decided_by=item.decided_by,
        created_at=item.created_at,
        decided_at=item.decided_at,
        lines=[{
            "id": line.id,
            "product_id": line.product_id,
            "product_code": line.product.code,
            "product_name": line.product.name,
            "quantity": line.quantity,
            "ordered_quantity": line.ordered_quantity,
            "fulfilled_quantity": line.fulfilled_quantity,
        } for line in item.lines],
    )


def _load_order(db: Session, order_id: int) -> SupplierPurchaseOrder | None:
    return db.scalar(
        select(SupplierPurchaseOrder)
        .where(SupplierPurchaseOrder.id == order_id)
        .options(
            selectinload(SupplierPurchaseOrder.supplier),
            selectinload(SupplierPurchaseOrder.lines).selectinload(SupplierPurchaseOrderLine.product),
        )
    )


def _invoice_out(db: Session, invoice: SupplierInvoice) -> SupplierInvoiceOut:
    supplier = db.get(Supplier, invoice.supplier_id)
    if not supplier:
        raise HTTPException(500, "Falta la distribuidora de la factura")
    return SupplierInvoiceOut(
        id=invoice.id,
        order_id=invoice.order_id,
        supplier_id=invoice.supplier_id,
        supplier_name=supplier.name,
        store_id=invoice.store_id,
        store_name=invoice.destination_name,
        business_id=invoice.business_id,
        legal_name=invoice.buyer_legal_name,
        nit=invoice.buyer_nit,
        invoice_number=invoice.invoice_number,
        invoice_date=invoice.invoice_date,
        total_cents=invoice.total_cents,
        paid_cents=invoice.paid_cents,
        balance_cents=invoice.total_cents - invoice.paid_cents,
        receipt_reference=invoice.receipt_reference,
        document_reference=invoice.document_reference,
        created_by=invoice.created_by,
        created_at=invoice.created_at,
    )


@catalog_router.post("", response_model=CatalogRequestOut, status_code=201)
def request_catalog(p: CatalogRequestIn, request: Request,
                    admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    store = db.get(Store, p.store_id)
    if not store or not store.is_active or store.location_type == "central":
        raise HTTPException(404, "Tienda o sucursal no encontrada")
    if store.business_id is None:
        raise HTTPException(409, "La ubicación no tiene un negocio asociado")
    item = CatalogRequest(store_id=store.id, requested_by=admin.id)
    db.add(item)
    db.flush()
    audit.log(db, "catalog_requested", user=admin,
              detail=f"solicitud {item.id} para ubicación {store.id}", ip=client_ip(request))
    db.commit()
    return item


@catalog_router.get("", response_model=list[CatalogRequestOut])
def list_catalog_requests(user: User = Depends(require_manager), db: Session = Depends(get_db)):
    stmt = select(CatalogRequest).order_by(CatalogRequest.id.desc())
    if user.role != "admin":
        stmt = stmt.where(CatalogRequest.store_id == user.store_id)
    return db.scalars(stmt).all()


@catalog_router.post("/{request_id}/respond", response_model=CatalogRequestOut)
def respond_catalog_request(request_id: int, request: Request,
                            manager: User = Depends(require_manager), db: Session = Depends(get_db)):
    if manager.role == "admin":
        raise HTTPException(403, "La solicitud debe responderla la ubicación solicitada")
    item = db.get(CatalogRequest, request_id)
    if not item or item.store_id != manager.store_id:
        raise HTTPException(404, "Solicitud de catálogo no encontrada")
    if item.status != "pending":
        raise HTTPException(409, "La solicitud ya fue atendida")

    products = db.scalars(
        select(Product).where(Product.is_active.is_(True)).order_by(Product.name)
    ).all()
    stocks = stock_map(db, item.store_id, [product.id for product in products])
    item.snapshot = [{
        "product_id": product.id,
        "codigo_interno": product.code,
        "nombre": product.name,
        "descripcion": product.presentation,
        "precio_centavos": product.price_cents,
        "tipo_comprobante": product.category.voucher_type,
        "requiere_receta": product.requires_prescription,
        "controlado": product.controlled,
        "stock_disponible": stocks.get(product.id, 0),
    } for product in products]
    item.status = "fulfilled"
    item.responded_by = manager.id
    item.responded_at = utcnow()
    audit.log(db, "catalog_responded", user=manager,
              detail=f"solicitud {item.id}, ubicación {item.store_id}, {len(item.snapshot)} productos",
              ip=client_ip(request))
    db.commit()
    return item


@router.post("/orders", response_model=PurchaseOrderOut, status_code=201)
def create_purchase_order(p: PurchaseOrderIn, request: Request,
                          admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    supplier = db.get(Supplier, p.supplier_id)
    if not supplier:
        raise HTTPException(404, "Distribuidora no encontrada")
    seen: set[tuple[int, int]] = set()
    total = 0
    products: dict[int, Product] = {}
    request_lines: dict[int, StockRequestLine] = {}
    for line in p.lines:
        target_id = require_store(db, admin, line.target_store_id)
        product = products.get(line.product_id) or db.get(Product, line.product_id)
        if not product or not product.is_active:
            raise HTTPException(404, "Producto no encontrado o inactivo")
        key = (target_id, line.product_id)
        if key in seen:
            raise HTTPException(422, "Combina las líneas duplicadas del mismo producto y destino")
        seen.add(key)
        if line.stock_request_line_id is not None:
            request_line = db.get(StockRequestLine, line.stock_request_line_id)
            if not request_line:
                raise HTTPException(404, "Línea de solicitud de reposición no encontrada")
            stock_request = db.get(StockRequest, request_line.request_id)
            if (
                not stock_request
                or stock_request.status != "approved"
                or stock_request.store_id != target_id
                or request_line.product_id != line.product_id
            ):
                raise HTTPException(409, "La línea no coincide con una solicitud aprobada de ese destino")
            if line.stock_request_line_id in request_lines:
                raise HTTPException(422, "No repitas la línea de solicitud en el pedido")
            if line.quantity > request_line.quantity - request_line.ordered_quantity:
                raise HTTPException(409, "La cantidad supera lo aprobado que falta comprar")
            request_lines[line.stock_request_line_id] = request_line
        products[line.product_id] = product
        total += line.quantity * line.unit_cost_cents

    order = SupplierPurchaseOrder(
        supplier_id=supplier.id, created_by=admin.id, total_cents=total, note=p.note
    )
    order.lines = [
        SupplierPurchaseOrderLine(
            product_id=line.product_id,
            stock_request_line_id=line.stock_request_line_id,
            target_store_id=line.target_store_id,
            quantity=line.quantity,
            unit_cost_cents=line.unit_cost_cents,
        )
        for line in p.lines
    ]
    db.add(order)
    db.flush()
    for line in p.lines:
        if line.stock_request_line_id is not None:
            request_lines[line.stock_request_line_id].ordered_quantity += line.quantity
    audit.log(db, "supplier_order_created", user=admin,
              detail=f"orden {order.id}, distribuidora {supplier.id}, total {total}",
              ip=client_ip(request))
    db.commit()
    return _order_out(_load_order(db, order.id))


@router.post("/orders/{order_id}/approve", response_model=PurchaseOrderOut)
def approve_purchase_order(order_id: int, p: StockRequestDecision, request: Request,
                           admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    order = _load_order(db, order_id)
    if not order:
        raise HTTPException(404, "Pedido de compra no encontrado")
    if order.status != "draft":
        raise HTTPException(409, "Solo se pueden aprobar pedidos en borrador")
    order.status = "approved"
    order.approved_by = admin.id
    order.approved_at = utcnow()
    order.decision_reason = p.reason
    audit.log(db, "supplier_order_approved", user=admin,
              detail=f"pedido {order.id}: {p.reason or 'aprobado por Central'}",
              ip=client_ip(request))
    db.commit()
    return _order_out(_load_order(db, order.id))


@router.post("/orders/{order_id}/reject", response_model=PurchaseOrderOut)
def reject_purchase_order(order_id: int, p: StockRequestDecision, request: Request,
                          admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    if not p.reason or len(p.reason.strip()) < 3:
        raise HTTPException(422, "Indica el motivo del rechazo")
    order = _load_order(db, order_id)
    if not order:
        raise HTTPException(404, "Pedido de compra no encontrado")
    if order.status != "draft":
        raise HTTPException(409, "Solo se pueden rechazar pedidos en borrador")
    for line in order.lines:
        if line.stock_request_line_id is not None:
            request_line = db.get(StockRequestLine, line.stock_request_line_id)
            if request_line:
                request_line.ordered_quantity -= line.quantity
    order.status = "rejected"
    order.approved_by = admin.id
    order.approved_at = utcnow()
    order.decision_reason = p.reason
    audit.log(db, "supplier_order_rejected", user=admin,
              detail=f"pedido {order.id}: {p.reason}", ip=client_ip(request))
    db.commit()
    return _order_out(_load_order(db, order.id))


@router.get("/orders", response_model=list[PurchaseOrderOut])
def list_purchase_orders(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    orders = db.scalars(
        select(SupplierPurchaseOrder)
        .options(
            selectinload(SupplierPurchaseOrder.supplier),
            selectinload(SupplierPurchaseOrder.lines).selectinload(SupplierPurchaseOrderLine.product),
        )
        .order_by(SupplierPurchaseOrder.id.desc())
    ).all()
    return [_order_out(order) for order in orders]


@router.post("/orders/{order_id}/place", response_model=PurchaseOrderOut)
def place_purchase_order(order_id: int, request: Request,
                         admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    order = _load_order(db, order_id)
    if not order:
        raise HTTPException(404, "Pedido de compra no encontrado")
    if order.status != "approved":
        raise HTTPException(409, "El pedido debe aprobarse en Central antes de enviarlo")
    order.status = "ordered"
    order.ordered_at = utcnow()
    audit.log(db, "supplier_order_placed", user=admin, detail=f"orden {order.id}", ip=client_ip(request))
    db.commit()
    return _order_out(_load_order(db, order.id))


@router.post("/orders/{order_id}/receipts", response_model=PurchaseOrderOut)
def receive_purchase_order(order_id: int, p: PurchaseReceiptIn, request: Request,
                           admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    order = _load_order(db, order_id)
    if not order:
        raise HTTPException(404, "Pedido de compra no encontrado")
    if order.status not in ("ordered", "partially_received"):
        raise HTTPException(409, "El pedido no está abierto para recepción")
    line_ids = [line.order_line_id for line in p.lines]
    if len(set(line_ids)) != len(line_ids):
        raise HTTPException(422, "No repitas una línea dentro de la misma recepción")
    order_lines = {line.id: line for line in order.lines}
    for received in p.lines:
        line = order_lines.get(received.order_line_id)
        if not line:
            raise HTTPException(404, "La línea no pertenece a este pedido")
        if received.received_quantity > line.quantity - line.received_quantity:
            raise HTTPException(409, "La cantidad recibida supera lo pendiente")
        if received.accepted_quantity > received.received_quantity:
            raise HTTPException(422, "La cantidad aceptada no puede superar la recibida")
        if received.accepted_quantity < received.received_quantity and not received.rejection_reason:
            raise HTTPException(422, "Registra el motivo de la mercadería rechazada")
        if received.accepted_quantity and received.expiry_date <= today():
            raise HTTPException(422, "No se puede aceptar mercadería vencida o que vence hoy")

    central = ensure_central_inventory(db)
    receipt = PurchaseReceipt(
        order_id=order.id, received_by=admin.id, receipt_reference=p.receipt_reference
    )
    db.add(receipt)
    db.flush()
    for received in p.lines:
        line = order_lines[received.order_line_id]
        batch_id = None
        if received.accepted_quantity:
            batch = db.scalar(select(Batch).where(
                Batch.store_id == central.id,
                Batch.product_id == line.product_id,
                Batch.batch_number == received.batch_number,
            ))
            if batch:
                if batch.expiry_date != received.expiry_date:
                    raise HTTPException(409, "El lote ya existe con otra fecha de vencimiento")
                if batch.supplier_id not in (None, order.supplier_id):
                    raise HTTPException(409, "El lote ya está asociado a otra distribuidora")
                batch.supplier_id = order.supplier_id
                db.execute(update(Batch).where(Batch.id == batch.id)
                           .values(quantity=Batch.quantity + received.accepted_quantity))
            else:
                batch = Batch(
                    store_id=central.id,
                    product_id=line.product_id,
                    supplier_id=order.supplier_id,
                    batch_number=received.batch_number,
                    expiry_date=received.expiry_date,
                    quantity=received.accepted_quantity,
                    cost_cents=line.unit_cost_cents,
                )
                db.add(batch)
                db.flush()
            db.flush()
            batch_id = batch.id
            db.add(StockMovement(
                batch_id=batch.id, user_id=admin.id, kind="purchase",
                delta=received.accepted_quantity,
                reason=f"recepción central de pedido {order.id}",
            ))
        db.add(PurchaseReceiptLine(
            receipt_id=receipt.id,
            order_line_id=line.id,
            batch_id=batch_id,
            batch_number=received.batch_number,
            expiry_date=received.expiry_date,
            received_quantity=received.received_quantity,
            accepted_quantity=received.accepted_quantity,
            rejection_reason=received.rejection_reason,
        ))
        line.received_quantity += received.received_quantity
        line.accepted_quantity += received.accepted_quantity
    order.status = (
        "received" if all(line.received_quantity == line.quantity for line in order.lines)
        else "partially_received"
    )
    audit.log(db, "supplier_goods_received", user=admin,
              detail=f"pedido {order.id}, recepción {receipt.id}, inventario central {central.id}",
              ip=client_ip(request))
    db.commit()
    return _order_out(_load_order(db, order.id))


@router.post("/orders/{order_id}/invoices", response_model=SupplierInvoiceOut, status_code=201)
def register_supplier_invoice(order_id: int, p: SupplierInvoiceIn, request: Request,
                              admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    order = db.get(SupplierPurchaseOrder, order_id)
    if not order or order.status not in ("partially_received", "received"):
        raise HTTPException(404, "Pedido recibido no encontrado")
    store = db.get(Store, p.store_id)
    if not store or not store.is_active or store.location_type == "central" or not store.business_id:
        raise HTTPException(404, "Tienda o sucursal de destino no encontrada")
    business = db.get(Business, store.business_id)
    if not business or not business.is_active:
        raise HTTPException(404, "Tienda o sucursal de destino no encontrada")
    if p.buyer_nit != business.nit:
        raise HTTPException(422, "El NIT de la factura no coincide con el negocio de destino")
    if not any(line.target_store_id == store.id for line in order.lines):
        raise HTTPException(422, "Ese destino no forma parte del pedido")
    if not any(line.target_store_id == store.id and line.accepted_quantity > 0
               for line in order.lines):
        raise HTTPException(409, "No hay mercadería aceptada para ese destino")
    invoice = SupplierInvoice(
        order_id=order.id,
        supplier_id=order.supplier_id,
        store_id=store.id,
        business_id=business.id,
        destination_name=store.name,
        buyer_legal_name=business.legal_name,
        buyer_nit=business.nit,
        invoice_number=p.invoice_number,
        invoice_date=p.invoice_date,
        total_cents=p.total_cents,
        receipt_reference=p.receipt_reference,
        document_reference=p.document_reference,
        created_by=admin.id,
    )
    db.add(invoice)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Ese número de factura ya está registrado para la distribuidora")
    audit.log(db, "supplier_invoice_registered", user=admin,
              detail=f"factura de compra {invoice.id}, pedido {order.id}, destino {store.id}",
              ip=client_ip(request))
    db.commit()
    return _invoice_out(db, invoice)


@router.post("/invoices/{invoice_id}/payments", status_code=201)
def pay_supplier_invoice(invoice_id: int, p: SupplierPaymentIn, request: Request,
                         admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    invoice = db.get(SupplierInvoice, invoice_id)
    if not invoice:
        raise HTTPException(404, "Factura de distribuidora no encontrada")
    changed = db.execute(update(SupplierInvoice).where(
        SupplierInvoice.id == invoice_id,
        SupplierInvoice.paid_cents + p.amount_cents <= SupplierInvoice.total_cents,
    ).values(paid_cents=SupplierInvoice.paid_cents + p.amount_cents))
    if changed.rowcount != 1:
        raise HTTPException(409, "El pago supera el saldo pendiente")
    db.refresh(invoice)
    payment = SupplierPayment(
        invoice_id=invoice.id,
        paid_by=admin.id,
        amount_cents=p.amount_cents,
        payment_method=p.payment_method,
        payment_reference=p.payment_reference,
    )
    db.add(payment)
    audit.log(db, "supplier_invoice_paid", user=admin,
              detail=f"factura de compra {invoice.id}, pago {p.amount_cents}",
              ip=client_ip(request))
    db.commit()
    return {
        "invoice_id": invoice.id,
        "total_cents": invoice.total_cents,
        "paid_cents": invoice.paid_cents,
        "balance_cents": invoice.total_cents - invoice.paid_cents,
    }


@router.get("/invoices/monthly", response_model=list[SupplierInvoiceOut])
def monthly_supplier_invoices(
    year: int = Query(ge=2000, le=2200),
    month: int = Query(ge=1, le=12),
    store_id: int | None = None,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    start = date(year, month, 1)
    end = date(year + (month == 12), 1 if month == 12 else month + 1, 1)
    stmt = select(SupplierInvoice).where(
        SupplierInvoice.invoice_date >= start,
        SupplierInvoice.invoice_date < end,
    ).order_by(SupplierInvoice.store_id, SupplierInvoice.invoice_date, SupplierInvoice.id)
    if store_id is not None:
        stmt = stmt.where(SupplierInvoice.store_id == store_id)
    return [_invoice_out(db, invoice) for invoice in db.scalars(stmt)]


@router.get("/central-stock")
def central_stock(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    central = db.scalar(select(Store).where(Store.location_type == "central"))
    if not central:
        return []
    batches = db.scalars(
        select(Batch).where(Batch.store_id == central.id, Batch.quantity > 0)
        .order_by(Batch.expiry_date, Batch.id)
    ).all()
    return [batch_out(batch) for batch in batches]


@router.post("/order-lines/{line_id}/dispatch")
def dispatch_purchase_line(line_id: int, p: PurchaseDispatchIn, request: Request,
                           admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    line = db.get(SupplierPurchaseOrderLine, line_id)
    if not line:
        raise HTTPException(404, "Línea de pedido no encontrada")
    target_id = require_store(db, admin, line.target_store_id)
    quantity = p.quantity
    if quantity > line.accepted_quantity - line.distributed_quantity:
        raise HTTPException(409, "La cantidad supera lo aceptado o ya distribuido")
    central = ensure_central_inventory(db)
    transfer = StockTransfer(
        source_store_id=central.id,
        target_store_id=target_id,
        user_id=admin.id,
        reason=p.reason,
    )
    db.add(transfer)
    db.flush()
    remaining = quantity
    source_batches = db.scalars(
        select(Batch).join(PurchaseReceiptLine, PurchaseReceiptLine.batch_id == Batch.id)
        .where(
            PurchaseReceiptLine.order_line_id == line.id,
            Batch.store_id == central.id,
            Batch.quantity > 0,
            Batch.expiry_date >= today(),
        )
        .distinct()
        .order_by(Batch.expiry_date, Batch.id)
    ).all()
    for source in source_batches:
        if remaining == 0:
            break
        take = min(remaining, source.quantity)
        changed = db.execute(update(Batch).where(
            Batch.id == source.id, Batch.quantity >= take
        ).values(quantity=Batch.quantity - take))
        if changed.rowcount != 1:
            raise HTTPException(409, "El inventario central cambió; vuelve a intentar")
        destination = db.scalar(select(Batch).where(
            Batch.store_id == target_id,
            Batch.product_id == source.product_id,
            Batch.batch_number == source.batch_number,
        ))
        if destination:
            if destination.expiry_date != source.expiry_date:
                raise HTTPException(409, "El lote existe en destino con otra fecha de vencimiento")
            db.execute(update(Batch).where(Batch.id == destination.id)
                       .values(quantity=Batch.quantity + take))
        else:
            destination = Batch(
                store_id=target_id,
                product_id=source.product_id,
                supplier_id=source.supplier_id,
                batch_number=source.batch_number,
                expiry_date=source.expiry_date,
                quantity=take,
                cost_cents=source.cost_cents,
            )
            db.add(destination)
            db.flush()
        db.add_all([
            StockMovement(batch_id=source.id, user_id=admin.id, kind="transfer",
                          delta=-take, reason=p.reason, transfer_id=transfer.id),
            StockMovement(batch_id=destination.id, user_id=admin.id, kind="transfer",
                          delta=take, reason=p.reason, transfer_id=transfer.id),
        ])
        remaining -= take
    if remaining:
        raise HTTPException(409, "No hay suficiente mercadería aceptada disponible en Central")
    line.distributed_quantity += quantity
    if line.stock_request_line_id is not None:
        request_line = db.get(StockRequestLine, line.stock_request_line_id)
        if not request_line:
            raise HTTPException(409, "La línea de solicitud asociada ya no existe")
        request_line.fulfilled_quantity += quantity
        stock_request = db.get(StockRequest, request_line.request_id)
        if stock_request and all(
            request_line_item.fulfilled_quantity >= request_line_item.quantity
            for request_line_item in stock_request.lines
        ):
            stock_request.status = "fulfilled"
    audit.log(db, "central_stock_dispatched", user=admin,
              detail=f"transferencia {transfer.id}, pedido {line.order_id}, destino {target_id}, "
                     f"producto {line.product_id}, cantidad {quantity}",
              ip=client_ip(request))
    db.commit()
    return {
        "transfer_id": transfer.id,
        "source_store_id": central.id,
        "target_store_id": target_id,
        "product_id": line.product_id,
        "quantity": quantity,
        "reason": transfer.reason,
    }


@router.get("/accounting/monthly")
def monthly_accounting_bundle(
    year: int = Query(ge=2000, le=2200),
    month: int = Query(ge=1, le=12),
    store_id: int | None = None,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    start = date(year, month, 1)
    end = date(year + (month == 12), 1 if month == 12 else month + 1, 1)
    stmt = select(SupplierInvoice).where(
        SupplierInvoice.invoice_date >= start,
        SupplierInvoice.invoice_date < end,
    ).order_by(SupplierInvoice.store_id, SupplierInvoice.invoice_date, SupplierInvoice.id)
    if store_id is not None:
        stmt = stmt.where(SupplierInvoice.store_id == store_id)
    invoice_rows = db.scalars(stmt).all()
    invoices = [_invoice_out(db, invoice) for invoice in invoice_rows]
    relevant = {(invoice.order_id, invoice.store_id) for invoice in invoice_rows}
    receipts: dict[tuple[int, int], dict] = {}
    for order_id, destination_id in relevant:
        line_ids = db.scalars(select(SupplierPurchaseOrderLine.id).where(
            SupplierPurchaseOrderLine.order_id == order_id,
            SupplierPurchaseOrderLine.target_store_id == destination_id,
        )).all()
        if not line_ids:
            continue
        receipt_rows = db.scalars(select(PurchaseReceipt).where(
            PurchaseReceipt.order_id == order_id
        ).order_by(PurchaseReceipt.id)).all()
        for receipt in receipt_rows:
            receipt_lines = db.scalars(select(PurchaseReceiptLine).where(
                PurchaseReceiptLine.receipt_id == receipt.id,
                PurchaseReceiptLine.order_line_id.in_(line_ids),
            )).all()
            if not receipt_lines:
                continue
            key = (receipt.id, destination_id)
            receipts[key] = {
                "receipt_id": receipt.id,
                "order_id": order_id,
                "store_id": destination_id,
                "receipt_reference": receipt.receipt_reference,
                "received_at": receipt.received_at,
                "lines": [{
                    "order_line_id": item.order_line_id,
                    "batch_number": item.batch_number,
                    "expiry_date": item.expiry_date,
                    "received_quantity": item.received_quantity,
                    "accepted_quantity": item.accepted_quantity,
                    "rejected_quantity": item.received_quantity - item.accepted_quantity,
                    "rejection_reason": item.rejection_reason,
                } for item in receipt_lines],
            }
    return {
        "year": year,
        "month": month,
        "store_id": store_id,
        "invoices": [invoice.model_dump(mode="json") for invoice in invoices],
        "receipts": list(receipts.values()),
        "note": "Listado por destino para preparar la entrega mensual al contador. "
                "Las referencias de archivos y la exportación Excel/PDF aún no están implementadas.",
    }


@router.get("/invoices", response_model=list[SupplierInvoiceOut])
def list_supplier_invoices(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    invoices = db.scalars(
        select(SupplierInvoice).order_by(SupplierInvoice.invoice_date.desc(), SupplierInvoice.id.desc())
    ).all()
    return [_invoice_out(db, invoice) for invoice in invoices]


@router.get("/orders/{order_id}/receipts")
def list_purchase_receipts(order_id: int, admin: User = Depends(require_admin),
                           db: Session = Depends(get_db)):
    order = db.get(SupplierPurchaseOrder, order_id)
    if not order:
        raise HTTPException(404, "Pedido de compra no encontrado")
    receipts = db.scalars(
        select(PurchaseReceipt).where(PurchaseReceipt.order_id == order_id)
        .order_by(PurchaseReceipt.id)
    ).all()
    output = []
    for receipt in receipts:
        lines = db.scalars(
            select(PurchaseReceiptLine).where(PurchaseReceiptLine.receipt_id == receipt.id)
        ).all()
        output.append({
            "id": receipt.id,
            "order_id": receipt.order_id,
            "received_at": receipt.received_at,
            "receipt_reference": receipt.receipt_reference,
            "lines": [{
                "order_line_id": item.order_line_id,
                "batch_number": item.batch_number,
                "expiry_date": item.expiry_date,
                "received_quantity": item.received_quantity,
                "accepted_quantity": item.accepted_quantity,
                "rejection_reason": item.rejection_reason,
            } for item in lines],
        })
    return output
