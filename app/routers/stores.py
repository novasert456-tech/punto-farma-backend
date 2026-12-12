from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit, services
from ..database import get_db
from ..deps import client_ip, current_user, require_admin
from ..models import Category, Store, User
from ..schemas import CategoryIn, CategoryOut, CategoryUpdate, StoreIn, StoreOut, StoreUpdate

router = APIRouter(tags=["tiendas y clasificaciones"])


# ---------- Tiendas ----------
@router.post("/stores", response_model=StoreOut, status_code=201)
def create_store(p: StoreIn, request: Request, admin: User = Depends(require_admin),
                 db: Session = Depends(get_db)):
    try:
        store = services.create_store(db, p.name, p.address)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Ya existe una tienda con ese nombre")
    audit.log(db, "store_created", user=admin, detail=store.name, ip=client_ip(request))
    db.commit()
    return store


@router.get("/stores", response_model=list[StoreOut])
def list_stores(user: User = Depends(current_user), db: Session = Depends(get_db)):
    stmt = select(Store).order_by(Store.name)
    if user.role != "admin":
        stmt = stmt.where(Store.id == user.store_id)
    return db.scalars(stmt).all()


@router.patch("/stores/{store_id}", response_model=StoreOut)
def update_store(store_id: int, p: StoreUpdate, request: Request,
                 admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    store = db.get(Store, store_id)
    if not store:
        raise HTTPException(404, "Tienda no encontrada")
    data = p.model_dump(exclude_unset=True)
    for k, v in data.items():
        setattr(store, k, v)
    audit.log(db, "store_updated", user=admin, detail=f"{store.name}: {sorted(data)}", ip=client_ip(request))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Ya existe una tienda con ese nombre")
    return store


# ---------- Clasificaciones (definen factura o boleta) ----------
@router.get("/categories", response_model=list[CategoryOut])
def list_categories(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return db.scalars(select(Category).order_by(Category.name)).all()


@router.post("/categories", response_model=CategoryOut, status_code=201)
def create_category(p: CategoryIn, request: Request, admin: User = Depends(require_admin),
                    db: Session = Depends(get_db)):
    cat = Category(**p.model_dump())
    db.add(cat)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Ya existe una clasificación con ese nombre")
    audit.log(db, "category_created", user=admin, detail=f"{cat.name} -> {cat.voucher_type}",
              ip=client_ip(request))
    db.commit()
    return cat


@router.patch("/categories/{category_id}", response_model=CategoryOut)
def update_category(category_id: int, p: CategoryUpdate, request: Request,
                    admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    cat = db.get(Category, category_id)
    if not cat:
        raise HTTPException(404, "Clasificación no encontrada")
    data = p.model_dump(exclude_unset=True)
    old_type = cat.voucher_type
    for k, v in data.items():
        setattr(cat, k, v)
    detail = f"{cat.name}: {sorted(data)}"
    if cat.voucher_type != old_type:  # cambio sensible: queda registrado
        detail += f" comprobante {old_type}->{cat.voucher_type}"
    audit.log(db, "category_updated", user=admin, detail=detail, ip=client_ip(request))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Ya existe una clasificación con ese nombre")
    return cat
