from datetime import date, datetime

from sqlalchemy import (
    JSON, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Integer, String, Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base
from .utils import utcnow

VOUCHER_KINDS = ("factura", "boleta")


class Store(Base):
    """Operative location: a legal store or one of its branches."""
    __tablename__ = "stores"
    __table_args__ = (
        CheckConstraint("location_type IN ('store','branch','central')"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    address: Mapped[str | None] = mapped_column(String(200), nullable=True)
    business_id: Mapped[int | None] = mapped_column(ForeignKey("businesses.id"), nullable=True, index=True)
    parent_store_id: Mapped[int | None] = mapped_column(ForeignKey("stores.id"), nullable=True, index=True)
    location_type: Mapped[str] = mapped_column(String(10), default="store")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    business: Mapped["Business | None"] = relationship(back_populates="locations")
    parent: Mapped["Store | None"] = relationship(
        remote_side="Store.id", back_populates="branches"
    )
    branches: Mapped[list["Store"]] = relationship(back_populates="parent")


class Business(Base):
    """Legal identity for a store. Central operations are not a business entity."""
    __tablename__ = "businesses"
    __table_args__ = (UniqueConstraint("nit"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    legal_name: Mapped[str] = mapped_column(String(150))
    nit: Mapped[str | None] = mapped_column(String(30), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    locations: Mapped[list[Store]] = relationship(back_populates="business")


class Category(Base):
    """Clasificador de productos. Define qué comprobante sale: factura o boleta."""
    __tablename__ = "categories"
    __table_args__ = (CheckConstraint("voucher_type IN ('factura','boleta')"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    voucher_type: Mapped[str] = mapped_column(String(10))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20))  # admin (dueño) | encargado | vendedor
    store_id: Mapped[int | None] = mapped_column(ForeignKey("stores.id"), nullable=True)  # admin: None
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    token_version: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Supplier(Base):
    __tablename__ = "suppliers"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    phone: Mapped[str | None] = mapped_column(String(40), nullable=True)


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (CheckConstraint("price_cents >= 0"), CheckConstraint("min_stock >= 0"))
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(150), index=True)
    active_ingredient: Mapped[str | None] = mapped_column(String(150), nullable=True)
    presentation: Mapped[str | None] = mapped_column(String(100), nullable=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id"), index=True)
    price_cents: Mapped[int] = mapped_column(Integer)  # centavos de Bs
    requires_prescription: Mapped[bool] = mapped_column(Boolean, default=False)
    controlled: Mapped[bool] = mapped_column(Boolean, default=False)
    min_stock: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    category: Mapped[Category] = relationship()


class SupplierPurchaseOrder(Base):
    __tablename__ = "supplier_purchase_orders"
    __table_args__ = (
        CheckConstraint("status IN ('draft','approved','ordered','partially_received','received','rejected','cancelled')"),
        CheckConstraint("total_cents >= 0"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(24), default="draft", index=True)
    total_cents: Mapped[int] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decision_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    ordered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    supplier: Mapped[Supplier] = relationship()
    lines: Mapped[list["SupplierPurchaseOrderLine"]] = relationship(
        back_populates="order", cascade="all, delete-orphan"
    )


class SupplierPurchaseOrderLine(Base):
    __tablename__ = "supplier_purchase_order_lines"
    __table_args__ = (
        CheckConstraint("quantity > 0"),
        CheckConstraint("received_quantity >= 0 AND received_quantity <= quantity"),
        CheckConstraint("accepted_quantity >= 0 AND accepted_quantity <= received_quantity"),
        CheckConstraint("distributed_quantity >= 0 AND distributed_quantity <= accepted_quantity"),
        CheckConstraint("unit_cost_cents >= 0"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("supplier_purchase_orders.id"), index=True)
    stock_request_line_id: Mapped[int | None] = mapped_column(
        ForeignKey("stock_request_lines.id"), nullable=True, index=True
    )
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    target_store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"), index=True)
    quantity: Mapped[int] = mapped_column(Integer)
    received_quantity: Mapped[int] = mapped_column(Integer, default=0)
    accepted_quantity: Mapped[int] = mapped_column(Integer, default=0)
    distributed_quantity: Mapped[int] = mapped_column(Integer, default=0)
    unit_cost_cents: Mapped[int] = mapped_column(Integer)
    order: Mapped[SupplierPurchaseOrder] = relationship(back_populates="lines")
    product: Mapped[Product] = relationship()


class PurchaseReceipt(Base):
    __tablename__ = "purchase_receipts"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("supplier_purchase_orders.id"), index=True)
    received_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    receipt_reference: Mapped[str | None] = mapped_column(String(120), nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PurchaseReceiptLine(Base):
    __tablename__ = "purchase_receipt_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    receipt_id: Mapped[int] = mapped_column(ForeignKey("purchase_receipts.id"), index=True)
    order_line_id: Mapped[int] = mapped_column(ForeignKey("supplier_purchase_order_lines.id"), index=True)
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("batches.id"), nullable=True)
    batch_number: Mapped[str] = mapped_column(String(60))
    expiry_date: Mapped[date] = mapped_column(Date)
    received_quantity: Mapped[int] = mapped_column(Integer)
    accepted_quantity: Mapped[int] = mapped_column(Integer)
    rejection_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)


class SupplierInvoice(Base):
    __tablename__ = "supplier_invoices"
    __table_args__ = (
        UniqueConstraint("supplier_id", "invoice_number"),
        CheckConstraint("total_cents >= 0 AND paid_cents >= 0 AND paid_cents <= total_cents"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("supplier_purchase_orders.id"), index=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"), index=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"), index=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), index=True)
    destination_name: Mapped[str] = mapped_column(String(100))
    buyer_legal_name: Mapped[str] = mapped_column(String(150))
    buyer_nit: Mapped[str | None] = mapped_column(String(30), nullable=True)
    invoice_number: Mapped[str] = mapped_column(String(80))
    invoice_date: Mapped[date] = mapped_column(Date)
    total_cents: Mapped[int] = mapped_column(Integer)
    paid_cents: Mapped[int] = mapped_column(Integer, default=0)
    receipt_reference: Mapped[str | None] = mapped_column(String(120), nullable=True)
    document_reference: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class SupplierPayment(Base):
    __tablename__ = "supplier_payments"
    __table_args__ = (CheckConstraint("amount_cents > 0"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("supplier_invoices.id"), index=True)
    paid_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    amount_cents: Mapped[int] = mapped_column(Integer)
    payment_method: Mapped[str] = mapped_column(String(40))
    payment_reference: Mapped[str | None] = mapped_column(String(120), nullable=True)
    paid_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class StockRequest(Base):
    __tablename__ = "stock_requests"
    __table_args__ = (
        CheckConstraint("status IN ('pending','approved','rejected','fulfilled')"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"), index=True)
    requested_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    decision_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    lines: Mapped[list["StockRequestLine"]] = relationship(
        back_populates="request", cascade="all, delete-orphan"
    )


class StockRequestLine(Base):
    __tablename__ = "stock_request_lines"
    __table_args__ = (
        CheckConstraint("quantity > 0"),
        CheckConstraint("ordered_quantity >= 0 AND ordered_quantity <= quantity"),
        CheckConstraint("fulfilled_quantity >= 0 AND fulfilled_quantity <= ordered_quantity"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("stock_requests.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    quantity: Mapped[int] = mapped_column(Integer)
    ordered_quantity: Mapped[int] = mapped_column(Integer, default=0)
    fulfilled_quantity: Mapped[int] = mapped_column(Integer, default=0)
    request: Mapped[StockRequest] = relationship(back_populates="lines")
    product: Mapped[Product] = relationship()


class CatalogRequest(Base):
    __tablename__ = "catalog_requests"
    __table_args__ = (CheckConstraint("status IN ('pending','fulfilled','cancelled')"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"), index=True)
    requested_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    responded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    snapshot: Mapped[list[dict] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    responded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class StockTransfer(Base):
    __tablename__ = "stock_transfers"
    id: Mapped[int] = mapped_column(primary_key=True)
    source_store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"))
    target_store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    reason: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Batch(Base):
    __tablename__ = "batches"
    __table_args__ = (
        UniqueConstraint("product_id", "store_id", "batch_number"),
        CheckConstraint("quantity >= 0"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    supplier_id: Mapped[int | None] = mapped_column(ForeignKey("suppliers.id"), nullable=True)
    batch_number: Mapped[str] = mapped_column(String(60))
    expiry_date: Mapped[date] = mapped_column(Date, index=True)
    quantity: Mapped[int] = mapped_column(Integer)
    cost_cents: Mapped[int] = mapped_column(Integer, default=0)
    received_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    product: Mapped[Product] = relationship()


class StockMovement(Base):
    __tablename__ = "stock_movements"
    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("batches.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[str] = mapped_column(String(20))  # purchase | sale | void | adjustment | transfer
    delta: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    sale_id: Mapped[int | None] = mapped_column(ForeignKey("sales.id"), nullable=True)
    transfer_id: Mapped[int | None] = mapped_column(ForeignKey("stock_transfers.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class VoucherCounter(Base):
    """Último número emitido por tienda y tipo de comprobante."""
    __tablename__ = "voucher_counters"
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(10), primary_key=True)
    last_number: Mapped[int] = mapped_column(Integer, default=0)


class Sale(Base):
    __tablename__ = "sales"
    id: Mapped[int] = mapped_column(primary_key=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="completed")  # completed | voided
    payment_method: Mapped[str] = mapped_column(String(20))
    subtotal_cents: Mapped[int] = mapped_column(Integer)
    discount_cents: Mapped[int] = mapped_column(Integer, default=0)
    total_cents: Mapped[int] = mapped_column(Integer)
    customer_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    prescription_ref: Mapped[str | None] = mapped_column(String(60), nullable=True)
    void_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    voided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    voided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    items: Mapped[list["SaleItem"]] = relationship(back_populates="sale")
    vouchers: Mapped[list["Voucher"]] = relationship(back_populates="sale")


class Voucher(Base):
    """Comprobante interno (factura o boleta) generado al dividir una venta."""
    __tablename__ = "vouchers"
    __table_args__ = (UniqueConstraint("store_id", "kind", "number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    sale_id: Mapped[int] = mapped_column(ForeignKey("sales.id"), index=True)
    store_id: Mapped[int] = mapped_column(ForeignKey("stores.id"))
    kind: Mapped[str] = mapped_column(String(10))
    number: Mapped[int] = mapped_column(Integer)
    subtotal_cents: Mapped[int] = mapped_column(Integer)
    discount_cents: Mapped[int] = mapped_column(Integer, default=0)
    total_cents: Mapped[int] = mapped_column(Integer)
    sale: Mapped[Sale] = relationship(back_populates="vouchers")


class SaleItem(Base):
    __tablename__ = "sale_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    sale_id: Mapped[int] = mapped_column(ForeignKey("sales.id"), index=True)
    voucher_id: Mapped[int] = mapped_column(ForeignKey("vouchers.id"))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    batch_id: Mapped[int] = mapped_column(ForeignKey("batches.id"))
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price_cents: Mapped[int] = mapped_column(Integer)
    sale: Mapped[Sale] = relationship(back_populates="items")
    product: Mapped[Product] = relationship()
    batch: Mapped[Batch] = relationship()


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    username: Mapped[str | None] = mapped_column(String(50), nullable=True)
    action: Mapped[str] = mapped_column(String(50), index=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
