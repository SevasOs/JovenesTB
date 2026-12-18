"""Lógica de puntos. Todo cambio de puntaje pasa por `add_points`."""
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..config import settings
from ..models import Cycle, PointLog, PointSource, User


def active_cycle(db: Session) -> Cycle:
    cycle = db.scalar(select(Cycle).where(Cycle.is_active))
    if cycle is None:  # primera ejecución
        year = datetime.now(ZoneInfo(settings.timezone)).year
        cycle = Cycle(name=f"Ranking {year}")
        db.add(cycle)
        db.flush()
    return cycle


def add_points(db: Session, *, user_id: int, delta: int, reason: str, source: PointSource,
               author_id: int, submission_id: int | None = None) -> None:
    """Registra el movimiento y actualiza el total. No hace commit."""
    db.add(PointLog(
        user_id=user_id, cycle_id=active_cycle(db).id, points_delta=delta, reason=reason,
        source=source, created_by=author_id, submission_id=submission_id,
    ))
    # Suma dentro de la base de datos: dos aprobaciones simultáneas no se pisan.
    db.execute(
        update(User).where(User.id == user_id)
        .values(annual_points=User.annual_points + delta)
    )
