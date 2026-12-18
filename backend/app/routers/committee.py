"""Panel del comité: métricas, puntos manuales, usuarios y ciclos."""
import secrets

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from ..database import get_db, utcnow
from ..deps import require_committee
from ..models import (Challenge, Cycle, PointSource, Role, Submission, SubmissionStatus, User)
from ..schemas import (CloseCycleIn, CycleOut, GuardianVerifiedIn, ManualPointsIn, PointLogOut, StatsOut,
                       TempPasswordOut, UserActiveIn, UserOut)
from ..security import hash_password
from ..services.points import active_cycle, add_points
from ..services.ranking import ranking_rows
from .ranking import log_out, logs_query

router = APIRouter(prefix="/api/committee", tags=["comité"],
                   dependencies=[Depends(require_committee)])


def _count(db: Session, model, *conditions) -> int:
    return db.scalar(select(func.count()).select_from(model).where(*conditions))


@router.get("/stats", response_model=StatsOut)
def stats(db: Session = Depends(get_db)):
    cycle = active_cycle(db)
    db.commit()
    rows = ranking_rows(db, cycle)
    return StatsOut(
        total_youth=_count(db, User, User.role == Role.joven, User.is_active),
        active_challenges=_count(
            db, Challenge, Challenge.is_active,
            Challenge.due_date.is_(None) | (Challenge.due_date >= utcnow())),
        pending_submissions=_count(db, Submission, Submission.status == SubmissionStatus.pending),
        leader=rows[0] if rows and rows[0].points > 0 else None,
        cycle_name=cycle.name,
    )


@router.post("/points", response_model=list[PointLogOut], status_code=201)
def manual_points(data: ManualPointsIn, author: User = Depends(require_committee),
                  db: Session = Depends(get_db)):
    """Suma o resta puntos a varios jóvenes. Es todo o nada."""
    if data.points_delta == 0:
        raise HTTPException(400, "El ajuste no puede ser 0")
    ids = set(data.user_ids)
    users = db.scalars(select(User).where(
        User.id.in_(ids), User.role == Role.joven, User.is_active)).all()
    if len(users) != len(ids):
        raise HTTPException(400, "Algún usuario no existe, está inactivo o no es joven")
    negative = [u.full_name for u in users if u.annual_points + data.points_delta < 0]
    if negative:
        raise HTTPException(400, f"Quedarían con puntaje negativo: {', '.join(negative)}")

    for user in users:
        add_points(db, user_id=user.id, delta=data.points_delta, reason=data.reason,
                   source=PointSource.manual_committee, author_id=author.id)
    db.commit()
    query = logs_query(active_cycle(db).id).limit(len(users))
    return [log_out(log) for log in db.scalars(query)]


@router.get("/point-logs", response_model=list[PointLogOut])
def point_logs(db: Session = Depends(get_db)):
    cycle = active_cycle(db)
    db.commit()
    return [log_out(log) for log in db.scalars(logs_query(cycle.id).limit(100))]


# ---------- Usuarios ----------
@router.get("/users", response_model=list[UserOut])
def users(search: str = "", min_points: int | None = None, db: Session = Depends(get_db)):
    query = select(User).where(User.role == Role.joven)
    if search.strip():
        term = search.strip()
        query = query.where(or_(User.full_name.icontains(term, autoescape=True),
                                User.username.icontains(term, autoescape=True)))
    if min_points is not None:
        query = query.where(User.annual_points >= min_points)
    return db.scalars(query.order_by(User.annual_points.desc(), User.full_name)).all()


def _get_youth(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None or user.role != Role.joven:
        raise HTTPException(404, "Joven no encontrado")
    return user


@router.post("/users/{user_id}/reset-password", response_model=TempPasswordOut)
def reset_password(user_id: int, db: Session = Depends(get_db)):
    user = _get_youth(db, user_id)
    temporary = secrets.token_urlsafe(9)
    user.password_hash = hash_password(temporary)
    user.token_version += 1  # cierra sus sesiones abiertas
    db.commit()
    return TempPasswordOut(temporary_password=temporary)


@router.patch("/users/{user_id}/active", response_model=UserOut)
def set_active(user_id: int, data: UserActiveIn, db: Session = Depends(get_db)):
    user = _get_youth(db, user_id)
    user.is_active = data.is_active
    db.commit()
    return user


@router.patch("/users/{user_id}/guardian", response_model=UserOut)
def set_guardian_verified(user_id: int, data: GuardianVerifiedIn, db: Session = Depends(get_db)):
    user = _get_youth(db, user_id)
    user.guardian_verified = data.guardian_verified
    db.commit()
    return user


# ---------- Ciclos ----------
@router.post("/cycles/close", response_model=CycleOut)
def close_cycle(data: CloseCycleIn, db: Session = Depends(get_db)):
    """Cierra el ciclo actual y abre uno nuevo en cero. No borra ningún dato."""
    if _count(db, Submission, Submission.status == SubmissionStatus.pending):
        raise HTTPException(409, "Revisa los envíos pendientes antes de cerrar el ciclo")
    current = active_cycle(db)
    current.is_active = False
    current.closed_at = utcnow()
    db.flush()  # primero se desactiva: solo puede haber un ciclo activo
    new_cycle = Cycle(name=data.new_cycle_name)
    db.add(new_cycle)
    db.execute(update(User).values(annual_points=0))
    db.commit()
    return new_cycle
