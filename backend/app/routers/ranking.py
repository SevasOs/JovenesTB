"""Ranking anual, dashboard del joven e historial de puntos propio."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from ..database import get_db, utcnow
from ..deps import current_user, require_youth
from ..models import Challenge, Cycle, PointLog, Submission, SubmissionStatus, User
from ..schemas import CycleOut, DashboardOut, PointLogOut, RankingOut
from ..services.points import active_cycle
from ..services.ranking import ranking_rows

router = APIRouter(prefix="/api", tags=["ranking"])


def log_out(log: PointLog) -> PointLogOut:
    return PointLogOut(
        id=log.id, user_id=log.user_id, user_full_name=log.user.full_name,
        points_delta=log.points_delta, reason=log.reason, source=log.source,
        author_name=log.author.full_name, created_at=log.created_at,
    )


def logs_query(cycle_id: int):
    return (
        select(PointLog)
        .options(joinedload(PointLog.user), joinedload(PointLog.author))
        .where(PointLog.cycle_id == cycle_id)
        .order_by(PointLog.created_at.desc(), PointLog.id.desc())
    )


@router.get("/cycles", response_model=list[CycleOut], dependencies=[Depends(current_user)])
def cycles(db: Session = Depends(get_db)):
    active_cycle(db)
    db.commit()
    return db.scalars(select(Cycle).order_by(Cycle.id.desc())).all()


@router.get("/ranking", response_model=RankingOut, dependencies=[Depends(current_user)])
def ranking(cycle_id: int | None = None, db: Session = Depends(get_db)):
    cycle = db.get(Cycle, cycle_id) if cycle_id else active_cycle(db)
    if cycle is None:
        raise HTTPException(404, "Ciclo no encontrado")
    db.commit()
    return RankingOut(cycle=CycleOut.model_validate(cycle), rows=ranking_rows(db, cycle))


@router.get("/me/dashboard", response_model=DashboardOut)
def dashboard(user: User = Depends(require_youth), db: Session = Depends(get_db)):
    cycle = active_cycle(db)
    db.commit()
    rows = ranking_rows(db, cycle)

    def count(status: SubmissionStatus) -> int:
        return db.scalar(select(func.count()).select_from(Submission).where(
            Submission.user_id == user.id, Submission.cycle_id == cycle.id,
            Submission.status == status,
        ))

    # "Activos" = activos y sin vencer, más los que ya completó (para la barra de progreso).
    done_ids = select(Submission.challenge_id).where(
        Submission.user_id == user.id, Submission.cycle_id == cycle.id,
        Submission.status == SubmissionStatus.approved,
    )
    total = db.scalar(select(func.count()).select_from(Challenge).where(
        (Challenge.is_active & (Challenge.due_date.is_(None) | (Challenge.due_date >= utcnow())))
        | Challenge.id.in_(done_ids)
    ))
    return DashboardOut(
        cycle_name=cycle.name, points=user.annual_points,
        position=next((r.position for r in rows if r.user_id == user.id), None),
        total_youth=len(rows), completed=count(SubmissionStatus.approved),
        pending=count(SubmissionStatus.pending), active_challenges=total,
    )


@router.get("/me/points", response_model=list[PointLogOut])
def my_points(user: User = Depends(require_youth), db: Session = Depends(get_db)):
    cycle = active_cycle(db)
    db.commit()
    query = logs_query(cycle.id).where(PointLog.user_id == user.id).limit(50)
    return [log_out(log) for log in db.scalars(query)]
