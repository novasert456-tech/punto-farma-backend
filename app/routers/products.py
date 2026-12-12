from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from .. import audit
from ..database import get_db
from ..deps import client_ip, current_user, require_admin
from ..models import Batch, Category, Product, Store, User
from ..schemas import ProductIn, ProductOut, ProductUpdate
from ..services import store_scope
from ..utils import today

router = APIRouter(prefix="/products", tags=["productos"])


def stock_map(db: Session, store_id: int | None = None, ids: list[int] | None = None) -> dict[int, int]:
    """Stock vendible por producto. store_id=None suma todas las tiendas (solo dueño)."""
    q = (select(Batch.product_id, func.coalesce(func.sum(Batch.quantity), 0))
         .join(Store, Store.id == Batch.store_id)
         .where(Batch.quantity > 0, Batch.expiry_date >= today(),
                Store.location_type != "central").group_by(Batch.product_id))
    if store_id is not None:
        q = q.where(Batch.store_id == store_id)
    if ids is not None:
        q = q.where(Batch.product_id.in_(ids))
    return {pid: int(total) for pid, total in db.execute(q)}


def _out(p: Product, stock: int) -> ProductOut:
    return ProductOut(id=p.id, code=p.code, name=p.name, active_ingredient=p.active_ingredient,
                      presentation=p.presentation, category_id=p.category_id,
                      category_name=p.category.name, voucher_type=p.category.voucher_type,
                      price_cents=p.price_cents, requires_prescription=p.requires_prescription,
                      controlled=p.controlled, min_stock=p.min_stock, is_active=p.is_active, stock=stock)


def _like(term: str) -> str:
    # escapa comodines para que el usuario no controle el patrón
    return "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _check_category(db: Session, category_id: int) -> None:
    cat = db.get(Category, category_id)
    if not cat or not cat.is_active:
        raise HTTPException(422, "La clasificación no existe o está inactiva")


@router.get("", response_model=list[ProductOut])
def list_products(q: str | None = Query(default=None, max_length=100),
                  store_id: int | None = None, include_inactive: bool = False,
                  limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0),
                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    sid = store_scope(user, store_id)
    if sid is not None:
        location = db.get(Store, sid)
        if location and location.location_type == "central":
            raise HTTPException(422, "Consulta el inventario central en /procurement/central-stock")
    stmt = (select(Product).options(selectinload(Product.category))
            .order_by(Product.name).limit(limit).offset(offset))
    if not (include_inactive and user.role == "admin"):
        stmt = stmt.where(Product.is_active.is_(True))
    if q:
        like = _like(q.strip())
        stmt = stmt.where(or_(Product.name.ilike(like, escape="\\"),
                              Product.code.ilike(like, escape="\\"),
                              Product.active_ingredient.ilike(like, escape="\\")))
    products = db.scalars(stmt).all()
    stocks = stock_map(db, sid, [p.id for p in products])
    return [_out(p, stocks.get(p.id, 0)) for p in products]


@router.get("/{product_id}", response_model=ProductOut)
def get_product(product_id: int, store_id: int | None = None,
                user: User = Depends(current_user), db: Session = Depends(get_db)):
    sid = store_scope(user, store_id)
    if sid is not None:
        location = db.get(Store, sid)
        if location and location.location_type == "central":
            raise HTTPException(422, "Consulta el inventario central en /procurement/central-stock")
    p = db.get(Product, product_id)
    if not p or (not p.is_active and user.role != "admin"):
        raise HTTPException(404, "Producto no encontrado")
    return _out(p, stock_map(db, sid, [p.id]).get(p.id, 0))


@router.post("", response_model=ProductOut, status_code=201)
def create_product(p: ProductIn, request: Request, admin: User = Depends(require_admin),
                   db: Session = Depends(get_db)):
    _check_category(db, p.category_id)
    data = p.model_dump()
    data["code"] = data["code"].upper()
    prod = Product(**data)
    db.add(prod)
    try:
        db.flush()
    except IntegrityError:
        raise HTTPException(409, "Ya existe un producto con ese código")
    audit.log(db, "product_created", user=admin, detail=f"{prod.code} {prod.name}", ip=client_ip(request))
    db.commit()
    db.refresh(prod)
    return _out(prod, 0)


@router.patch("/{product_id}", response_model=ProductOut)
def update_product(product_id: int, p: ProductUpdate, request: Request,
                   admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    prod = db.get(Product, product_id)
    if not prod:
        raise HTTPException(404, "Producto no encontrado")
    data = p.model_dump(exclude_unset=True)
    if data.get("category_id") is not None:
        _check_category(db, data["category_id"])
    elif "category_id" in data:
        raise HTTPException(422, "El producto no puede quedar sin clasificación")
    old_price, old_cat = prod.price_cents, prod.category_id
    for k, v in data.items():
        setattr(prod, k, v)
    detail = f"{prod.code}: {sorted(data)}"
    if "price_cents" in data and data["price_cents"] != old_price:
        detail += f" precio {old_price}->{data['price_cents']}"
    if "category_id" in data and data["category_id"] != old_cat:
        detail += f" clasificación {old_cat}->{data['category_id']}"
    audit.log(db, "product_updated", user=admin, detail=detail, ip=client_ip(request))
    db.commit()
    db.refresh(prod)
    return _out(prod, stock_map(db, None, [prod.id]).get(prod.id, 0))
