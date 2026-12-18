"""Cálculo del ranking, tanto del ciclo activo como de ciclos cerrados."""
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Cycle, PointLog, Role, User
from ..schemas import RankingRow


def ranking_rows(db: Session, cycle: Cycle) -> list[RankingRow]:
    if cycle.is_active:
        query = (
            select(User, User.annual_points)
            .where(User.role == Role.joven, User.is_active)
            .order_by(User.annual_points.desc(), User.full_name)
        )
    else:
        # Los ciclos cerrados se reconstruyen desde el historial.
        total = func.sum(PointLog.points_delta)
        query = (
            select(User, total)
            .join(PointLog, PointLog.user_id == User.id)
            .where(PointLog.cycle_id == cycle.id)
            .group_by(User.id)
            .order_by(total.desc(), User.full_name)
        )

    rows: list[RankingRow] = []
    for index, (user, points) in enumerate(db.execute(query), start=1):
        # Empates comparten posición: 1, 1, 3...
        position = rows[-1].position if rows and rows[-1].points == points else index
        rows.append(RankingRow(
            position=position, user_id=user.id, full_name=user.full_name,
            username=user.username, group_name=user.group_name, points=points,
        ))
    return rows
