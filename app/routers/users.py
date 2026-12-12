from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit, security
from ..database import get_db
from ..deps import client_ip, require_admin
from ..models import Business, Store, User
from ..schemas import PasswordReset, UserCreate, UserOut, UserUpdate

router = APIRouter(prefix="/users", tags=["usuarios (admin)"])


def _check_store(db: Session, role: str, store_id: int | None) -> None:
    if role == "admin":
        if store_id is not None:
            raise HTTPException(422, "El dueño (admin) no pertenece a una tienda: deja store_id vacío")
        return
    if store_id is None:
        raise HTTPException(422, "Encargados y vendedores necesitan una tienda (store_id)")
    store = db.get(Store, store_id)
    if not store or not store.is_active or store.location_type == "central":
        raise HTTPException(404, "Tienda no encontrada o inactiva")
    business = db.get(Business, store.business_id)
    if not business or not business.is_active:
        raise HTTPException(404, "Tienda no encontrada o inactiva")
    if store.parent_store_id is not None:
        parent = db.get(Store, store.parent_store_id)
        if not parent or not parent.is_active:
            raise HTTPException(404, "Tienda no encontrada o inactiva")


def _check_pw(pw: str, username: str) -> None:
    problems = security.password_problems(pw, username)
    if problems:
        raise HTTPException(422, "Contraseña inválida: " + "; ".join(problems))


@router.post("", response_model=UserOut, status_code=201)
def create_user(p: UserCreate, request: Request, admin: User = Depends(require_admin),
                db: Session = Depends(get_db)):
    _check_pw(p.temporary_password, p.username)
    _check_store(db, p.role, p.store_id)
    user = User(username=p.username, full_name=p.full_name, role=p.role, store_id=p.store_id,
                password_hash=security.hash_password(p.temporary_password),
                must_change_password=True)
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        raise HTTPException(409, "Ese nombre de usuario ya existe")
    audit.log(db, "user_created", user=admin, detail=f"{p.username} ({p.role})", ip=client_ip(request))
    db.commit()
    return user


@router.get("", response_model=list[UserOut])
def list_users(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    return db.scalars(select(User).order_by(User.username)).all()


@router.patch("/{user_id}", response_model=UserOut)
def update_user(user_id: int, p: UserUpdate, request: Request,
                admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "Usuario no encontrado")
    data = p.model_dump(exclude_unset=True)
    if user.id == admin.id and (data.get("is_active") is False or data.get("role", "admin") != "admin"):
        raise HTTPException(409, "No puedes quitarte tus propios permisos ni desactivarte")
    if "role" in data or "store_id" in data:
        _check_store(db, data.get("role", user.role), data["store_id"] if "store_id" in data else user.store_id)
    for k, v in data.items():
        setattr(user, k, v)
    if "role" in data or "store_id" in data or data.get("is_active") is False:
        user.token_version += 1  # cierra sesiones abiertas
    audit.log(db, "user_updated", user=admin, detail=f"{user.username}: {sorted(data)}", ip=client_ip(request))
    db.commit()
    return user


@router.post("/{user_id}/reset-password", status_code=204)
def reset_password(user_id: int, p: PasswordReset, request: Request,
                   admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "Usuario no encontrado")
    _check_pw(p.temporary_password, user.username)
    user.password_hash = security.hash_password(p.temporary_password)
    user.must_change_password = True
    user.failed_attempts = 0
    user.locked_until = None
    user.token_version += 1
    audit.log(db, "password_reset", user=admin, detail=user.username, ip=client_ip(request))
    db.commit()
