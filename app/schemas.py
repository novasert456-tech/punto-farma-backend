from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


Role = Literal["admin", "encargado", "vendedor"]
Payment = Literal["efectivo", "qr", "tarjeta"]
VoucherType = Literal["factura", "boleta"]


# ---------- Auth / usuarios ----------
class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    must_change_password: bool


class PasswordChange(Strict):
    current_password: str = Field(max_length=128)
    new_password: str = Field(max_length=128)


class UserCreate(Strict):
    username: str = Field(pattern=r"^[a-z0-9_.-]{3,50}$")
    full_name: str = Field(min_length=2, max_length=120)
    role: Role = "vendedor"
    store_id: int | None = None  # obligatorio para encargado/vendedor; vacío para admin
    temporary_password: str = Field(max_length=128)


class UserUpdate(Strict):
    full_name: str | None = Field(default=None, min_length=2, max_length=120)
    role: Role | None = None
    store_id: int | None = None
    is_active: bool | None = None


class PasswordReset(Strict):
    temporary_password: str = Field(max_length=128)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    username: str
    full_name: str
    role: str
    store_id: int | None
    is_active: bool
    must_change_password: bool
    created_at: datetime


# ---------- Tiendas y clasificaciones ----------
class StoreIn(Strict):
    name: str = Field(min_length=2, max_length=100)
    address: str | None = Field(default=None, max_length=200)
    legal_name: str | None = Field(default=None, min_length=2, max_length=150)
    nit: str | None = Field(default=None, min_length=1, max_length=30)


class BranchIn(Strict):
    name: str = Field(min_length=2, max_length=100)
    address: str | None = Field(default=None, max_length=200)


class BusinessUpdate(Strict):
    legal_name: str | None = Field(default=None, min_length=2, max_length=150)
    nit: str | None = Field(default=None, min_length=1, max_length=30)
    is_active: bool | None = None


class BusinessOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    legal_name: str
    nit: str | None
    is_active: bool


class StoreUpdate(Strict):
    name: str | None = Field(default=None, min_length=2, max_length=100)
    address: str | None = Field(default=None, max_length=200)
    is_active: bool | None = None


class StoreOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    address: str | None
    business_id: int | None
    parent_store_id: int | None
    location_type: Literal["store", "branch", "central"]
    is_active: bool


class CategoryIn(Strict):
    name: str = Field(min_length=2, max_length=80)
    voucher_type: VoucherType


class CategoryUpdate(Strict):
    name: str | None = Field(default=None, min_length=2, max_length=80)
    voucher_type: VoucherType | None = None
    is_active: bool | None = None


class CategoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    voucher_type: str
    is_active: bool


# ---------- Productos ----------
class ProductIn(Strict):
    code: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=2, max_length=150)
    category_id: int  # OBLIGATORIO: define si sale con factura o boleta
    active_ingredient: str | None = Field(default=None, max_length=150)
    presentation: str | None = Field(default=None, max_length=100)
    price_cents: int = Field(ge=0, le=100_000_000)
    requires_prescription: bool = False
    controlled: bool = False
    min_stock: int = Field(default=0, ge=0, le=1_000_000)


class ProductUpdate(Strict):
    name: str | None = Field(default=None, min_length=2, max_length=150)
    category_id: int | None = None
    active_ingredient: str | None = Field(default=None, max_length=150)
    presentation: str | None = Field(default=None, max_length=100)
    price_cents: int | None = Field(default=None, ge=0, le=100_000_000)
    requires_prescription: bool | None = None
    controlled: bool | None = None
    min_stock: int | None = Field(default=None, ge=0, le=1_000_000)
    is_active: bool | None = None


class ProductOut(BaseModel):
    id: int
    code: str
    name: str
    active_ingredient: str | None
    presentation: str | None
    category_id: int
    category_name: str
    voucher_type: str
    price_cents: int
    requires_prescription: bool
    controlled: bool
    min_stock: int
    is_active: bool
    stock: int  # unidades vendibles (lotes no vencidos) en la tienda consultada (o todas, para el dueño)


# ---------- Inventario ----------
class SupplierIn(Strict):
    name: str = Field(min_length=2, max_length=120)
    phone: str | None = Field(default=None, max_length=40)


class SupplierOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    phone: str | None


class BatchIn(Strict):
    store_id: int | None = None  # el dueño debe indicarla; encargado usa la suya
    product_id: int
    supplier_id: int | None = None
    batch_number: str = Field(min_length=1, max_length=60)
    expiry_date: date
    quantity: int = Field(gt=0, le=1_000_000)
    cost_cents: int = Field(default=0, ge=0, le=100_000_000)


class BatchOut(BaseModel):
    id: int
    store_id: int
    product_id: int
    product_name: str
    supplier_id: int | None
    batch_number: str
    expiry_date: date
    quantity: int
    cost_cents: int
    expired: bool


class StockAdjust(Strict):
    delta: int = Field(ge=-1_000_000, le=1_000_000)
    reason: str = Field(min_length=3, max_length=255)


# ---------- Central: solicitudes de catálogo y compras ----------
class CatalogRequestIn(Strict):
    store_id: int


class CatalogRequestOut(BaseModel):
    id: int
    store_id: int
    requested_by: int
    responded_by: int | None
    status: Literal["pending", "fulfilled", "cancelled"]
    snapshot: list[dict] | None
    created_at: datetime
    responded_at: datetime | None


class PurchaseOrderLineIn(Strict):
    target_store_id: int
    product_id: int
    quantity: int = Field(gt=0, le=1_000_000)
    unit_cost_cents: int = Field(ge=0, le=100_000_000)
    stock_request_line_id: int | None = None


class PurchaseOrderIn(Strict):
    supplier_id: int
    note: str | None = Field(default=None, max_length=255)
    lines: list[PurchaseOrderLineIn] = Field(min_length=1, max_length=200)


class PurchaseOrderOut(BaseModel):
    id: int
    supplier_id: int
    supplier_name: str
    created_by: int
    status: Literal[
        "draft", "approved", "ordered", "partially_received", "received", "rejected", "cancelled"
    ]
    total_cents: int
    note: str | None
    approved_by: int | None
    approved_at: datetime | None
    decision_reason: str | None
    created_at: datetime
    ordered_at: datetime | None
    lines: list[dict]


class PurchaseReceiptLineIn(Strict):
    order_line_id: int
    batch_number: str = Field(min_length=1, max_length=60)
    expiry_date: date
    received_quantity: int = Field(gt=0, le=1_000_000)
    accepted_quantity: int = Field(ge=0, le=1_000_000)
    rejection_reason: str | None = Field(default=None, max_length=255)


class PurchaseReceiptIn(Strict):
    lines: list[PurchaseReceiptLineIn] = Field(min_length=1, max_length=200)
    receipt_reference: str | None = Field(default=None, max_length=120)


class SupplierInvoiceIn(Strict):
    store_id: int
    buyer_nit: str | None
    invoice_number: str = Field(min_length=1, max_length=80)
    invoice_date: date
    total_cents: int = Field(ge=0, le=100_000_000_000)
    receipt_reference: str | None = Field(default=None, max_length=120)
    document_reference: str | None = Field(default=None, max_length=255)


class SupplierInvoiceOut(BaseModel):
    id: int
    order_id: int
    supplier_id: int
    supplier_name: str
    store_id: int
    store_name: str
    business_id: int
    legal_name: str
    nit: str | None
    invoice_number: str
    invoice_date: date
    total_cents: int
    paid_cents: int
    balance_cents: int
    receipt_reference: str | None
    document_reference: str | None
    created_by: int
    created_at: datetime


class SupplierPaymentIn(Strict):
    amount_cents: int = Field(gt=0, le=100_000_000_000)
    payment_method: str = Field(min_length=2, max_length=40)
    payment_reference: str | None = Field(default=None, max_length=120)


class PurchaseDispatchIn(Strict):
    reason: str = Field(min_length=3, max_length=255)
    quantity: int = Field(gt=0, le=1_000_000)


class StockRequestLineIn(Strict):
    product_id: int
    quantity: int = Field(gt=0, le=1_000_000)


class StockRequestIn(Strict):
    note: str | None = Field(default=None, max_length=255)
    lines: list[StockRequestLineIn] = Field(min_length=1, max_length=100)


class StockRequestOut(BaseModel):
    id: int
    store_id: int
    requested_by: int
    status: Literal["pending", "approved", "rejected", "fulfilled"]
    note: str | None
    decision_reason: str | None
    decided_by: int | None
    created_at: datetime
    decided_at: datetime | None
    lines: list[dict]


class StockRequestDecision(Strict):
    reason: str | None = Field(default=None, max_length=255)


# ---------- Ventas ----------
class SaleItemIn(Strict):
    product_id: int
    quantity: int = Field(ge=1, le=10_000)


class SaleCreate(Strict):
    store_id: int | None = None  # el dueño debe indicarla; los demás usan la suya
    items: list[SaleItemIn] = Field(min_length=1, max_length=100)
    payment_method: Payment
    discount_cents: int = Field(default=0, ge=0, le=100_000_000)
    customer_name: str | None = Field(default=None, max_length=120)
    prescription_ref: str | None = Field(default=None, max_length=60)


class SaleVoid(Strict):
    reason: str = Field(min_length=3, max_length=255)


class SaleLineOut(BaseModel):
    product_id: int
    product_name: str
    batch_number: str
    quantity: int
    unit_price_cents: int
    line_total_cents: int


class VoucherOut(BaseModel):
    kind: str
    number: int
    subtotal_cents: int
    discount_cents: int
    total_cents: int
    items: list[SaleLineOut]


class SaleOut(BaseModel):
    id: int
    store_id: int
    status: str
    user_id: int
    payment_method: str
    subtotal_cents: int
    discount_cents: int
    total_cents: int
    customer_name: str | None
    prescription_ref: str | None
    void_reason: str | None
    created_at: datetime
    vouchers: list[VoucherOut]


class AuditOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    user_id: int | None
    username: str | None
    action: str
    detail: str | None
    ip: str | None
    created_at: datetime
