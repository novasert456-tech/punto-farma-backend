from sqlalchemy.orm import Session

from .models import AuditLog


def log(db: Session, action: str, *, user=None, username: str | None = None,
        detail: str | None = None, ip: str | None = None) -> None:
    """Agrega un registro de auditoría. Nunca pases contraseñas ni tokens en `detail`."""
    db.add(AuditLog(
        user_id=getattr(user, "id", None),
        username=username or getattr(user, "username", None),
        action=action,
        detail=(detail or "")[:500] or None,
        ip=ip,
    ))
