import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from .database import get_db
from .models import User

oauth2 = OAuth2PasswordBearer(tokenUrl="/auth/login")
_UNAUTH = HTTPException(
    status.HTTP_401_UNAUTHORIZED, "No autenticado", headers={"WWW-Authenticate": "Bearer"}
)


def client_ip(request: Request) -> str:
    # Si estás detrás de nginx/caddy, configura uvicorn con --proxy-headers
    # y --forwarded-allow-ips con la IP del proxy (nunca "*").
    return request.client.host if request.client else "unknown"


def user_allow_pending(token: str = Depends(oauth2), db: Session = Depends(get_db)) -> User:
    from .security import decode_access_token
    try:
        data = decode_access_token(token)
        user = db.get(User, int(data["sub"]))
    except (jwt.PyJWTError, ValueError):
        raise _UNAUTH
    if user is None or not user.is_active or user.token_version != data["tv"]:
        raise _UNAUTH
    return user


def current_user(user: User = Depends(user_allow_pending)) -> User:
    if user.must_change_password:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Debes cambiar tu contraseña primero")
    return user


def require_admin(user: User = Depends(current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Permiso insuficiente")
    return user


def require_manager(user: User = Depends(current_user)) -> User:
    """Dueño (admin) o encargado de tienda."""
    if user.role not in ("admin", "encargado"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Permiso insuficiente")
    return user
