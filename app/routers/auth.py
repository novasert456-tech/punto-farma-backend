from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, security
from ..config import get_settings
from ..database import get_db
from ..deps import client_ip, user_allow_pending
from ..models import User
from ..schemas import PasswordChange, TokenOut, UserOut
from ..utils import utcnow
from datetime import timedelta

router = APIRouter(prefix="/auth", tags=["auth"])
_BAD = HTTPException(401, "Credenciales inválidas o cuenta bloqueada",
                     headers={"WWW-Authenticate": "Bearer"})


@router.post("/login", response_model=TokenOut)
def login(request: Request, form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    s = get_settings()
    ip = client_ip(request)
    if not security.login_limiter.allow(ip, s.login_ip_limit_per_min):
        raise HTTPException(429, "Demasiados intentos. Espera un minuto.")

    username = form.username.strip().lower()[:50]
    user = db.scalar(select(User).where(User.username == username))
    now = utcnow()

    if user is None:
        security.verify_password(security.DUMMY_HASH, form.password)  # igualar tiempos
        audit.log(db, "login_fail", username=username, detail="usuario inexistente", ip=ip)
        db.commit()
        raise _BAD

    if not user.is_active or (user.locked_until and user.locked_until > now):
        security.verify_password(security.DUMMY_HASH, form.password)
        audit.log(db, "login_blocked", user=user, ip=ip)
        db.commit()
        raise _BAD

    if not security.verify_password(user.password_hash, form.password):
        user.failed_attempts += 1
        detail = f"intento {user.failed_attempts}"
        if user.failed_attempts >= s.max_failed_logins:
            user.locked_until = now + timedelta(minutes=s.lockout_minutes)
            user.failed_attempts = 0
            detail += " - cuenta bloqueada"
        audit.log(db, "login_fail", user=user, detail=detail, ip=ip)
        db.commit()
        raise _BAD

    user.failed_attempts = 0
    user.locked_until = None
    if security.needs_rehash(user.password_hash):
        user.password_hash = security.hash_password(form.password)
    audit.log(db, "login_ok", user=user, ip=ip)
    db.commit()
    return TokenOut(access_token=security.create_access_token(user),
                    must_change_password=user.must_change_password)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(user_allow_pending)):
    return user


@router.post("/logout", status_code=204)
def logout(request: Request, user: User = Depends(user_allow_pending), db: Session = Depends(get_db)):
    user.token_version += 1  # invalida todos los tokens emitidos
    audit.log(db, "logout", user=user, ip=client_ip(request))
    db.commit()


@router.post("/change-password", response_model=TokenOut)
def change_password(payload: PasswordChange, request: Request,
                    user: User = Depends(user_allow_pending), db: Session = Depends(get_db)):
    if not security.verify_password(user.password_hash, payload.current_password):
        raise HTTPException(400, "La contraseña actual es incorrecta")
    problems = security.password_problems(payload.new_password, user.username)
    if payload.new_password == payload.current_password:
        problems.append("debe ser distinta de la actual")
    if problems:
        raise HTTPException(422, "Contraseña nueva inválida: " + "; ".join(problems))
    user.password_hash = security.hash_password(payload.new_password)
    user.must_change_password = False
    user.token_version += 1
    audit.log(db, "password_changed", user=user, ip=client_ip(request))
    db.commit()
    return TokenOut(access_token=security.create_access_token(user), must_change_password=False)
