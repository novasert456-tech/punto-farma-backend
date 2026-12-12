import re
import threading
import time
import uuid
from collections import defaultdict, deque
from datetime import timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from .config import get_settings
from .models import User
from .utils import utcnow

ALGORITHM = "HS256"
_ph = PasswordHasher()  # Argon2id con parámetros por defecto
# Hash falso para igualar tiempos cuando el usuario no existe (evita enumerar usuarios).
DUMMY_HASH = _ph.hash("contraseña-falsa-para-igualar-tiempos")

_COMMON = {
    "password1234", "123456789012", "qwertyuiop12", "contraseña123", "admin1234567",
    "farmacia1234", "farmacia12345", "bolivia12345", "1234567890ab",
}


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _ph.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _ph.check_needs_rehash(password_hash)


def password_problems(password: str, username: str = "") -> list[str]:
    problems = []
    if len(password) < 12:
        problems.append("debe tener al menos 12 caracteres")
    if len(password) > 128:
        problems.append("no puede superar 128 caracteres")
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        problems.append("debe incluir letras y números")
    if username and username.lower() in password.lower():
        problems.append("no puede contener el nombre de usuario")
    if password.lower() in _COMMON or len(set(password)) < 5:
        problems.append("es demasiado común o predecible")
    return problems


def create_access_token(user: User) -> str:
    s = get_settings()
    now = utcnow()
    payload = {
        "sub": str(user.id),
        "tv": user.token_version,  # si cambia, todos los tokens anteriores mueren
        "jti": uuid.uuid4().hex,
        "iat": now,
        "exp": now + timedelta(minutes=s.access_token_minutes),
    }
    return jwt.encode(payload, s.secret_key, algorithm=ALGORITHM)


def decode_access_token(token: str) -> dict:
    # algorithms fijo: evita ataques de "alg: none" / confusión de algoritmo
    return jwt.decode(
        token, get_settings().secret_key, algorithms=[ALGORITHM],
        options={"require": ["exp", "iat", "sub", "tv"]},
    )


class SlidingWindowLimiter:
    """Límite en memoria por clave (IP). Con varios procesos usa Redis o el proxy."""

    def __init__(self) -> None:
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str, limit: int, window_s: int = 60) -> bool:
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > window_s:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


login_limiter = SlidingWindowLimiter()
