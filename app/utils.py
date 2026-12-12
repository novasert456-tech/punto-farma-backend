from datetime import date, datetime, time, timedelta, timezone

from .config import get_settings


def utcnow() -> datetime:
    """UTC naive (consistente en SQLite y Postgres). Todo se guarda en UTC."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def local_today() -> date:
    """El "hoy" del negocio (hora de Bolivia por defecto), sin depender de la zona del servidor."""
    return (utcnow() + timedelta(hours=get_settings().tz_offset_hours)).date()


def local_day_start_utc(d: date) -> datetime:
    """Inicio del día local `d` expresado en UTC (así se filtra lo que se guarda en UTC)."""
    return datetime.combine(d, time.min) - timedelta(hours=get_settings().tz_offset_hours)


def today() -> date:
    """Usado para vencimientos: el día local del negocio."""
    return local_today()
