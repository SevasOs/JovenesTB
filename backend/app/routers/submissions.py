"""Revisión de evidencias por parte del comité."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session, joinedload

from ..database import get_db, utcnow
from ..deps import require_committee
from ..models import PointSource, Submission, SubmissionStatus, User
from ..schemas import ApproveIn, MySubmissionOut, RejectIn, SubmissionReviewOut
from ..services.points import add_points

router = APIRouter(prefix="/api/committee/submissions", tags=["revisión"])


@router.get("", response_model=list[SubmissionReviewOut], dependencies=[Depends(require_committee)])
def list_submissions(status: SubmissionStatus = SubmissionStatus.pending,
                     db: Session = Depends(get_db)):
    query = (
        select(Submission)
        .options(joinedload(Submission.user), joinedload(Submission.challenge))
        .where(Submission.status == status)
        .order_by(Submission.created_at)
        .limit(200)
    )
    return [
        SubmissionReviewOut(
            **MySubmissionOut.model_validate(s).model_dump(),
            created_at=s.created_at, user_id=s.user_id, user_full_name=s.user.full_name,
            challenge_id=s.challenge_id, challenge_title=s.challenge.title,
            challenge_points=s.challenge.points,
        )
        for s in db.scalars(query)
    ]


def _claim(db: Session, submission_id: int, **values) -> Submission:
    """Cambia un envío SOLO si sigue pendiente (evita sumar puntos dos veces)."""
    result = db.execute(
        update(Submission)
        .where(Submission.id == submission_id, Submission.status == SubmissionStatus.pending)
        .values(reviewed_at=utcnow(), **values)
    )
    if result.rowcount != 1:
        db.rollback()
        if db.get(Submission, submission_id) is None:
            raise HTTPException(404, "Envío no encontrado")
        raise HTTPException(409, "Este envío ya fue revisado")
    return db.get(Submission, submission_id, populate_existing=True)


@router.post("/{submission_id}/approve", response_model=MySubmissionOut)
def approve(submission_id: int, data: ApproveIn, reviewer: User = Depends(require_committee),
            db: Session = Depends(get_db)):
    submission = _claim(db, submission_id, status=SubmissionStatus.approved,
                        reviewed_by=reviewer.id, review_note=data.note or None)
    points = data.points or submission.challenge.points
    submission.awarded_points = points
    add_points(db, user_id=submission.user_id, delta=points,
               reason=f"Reto aprobado: {submission.challenge.title}",
               source=PointSource.challenge, author_id=reviewer.id, submission_id=submission.id)
    db.commit()
    return submission


@router.post("/{submission_id}/reject", response_model=MySubmissionOut)
def reject(submission_id: int, data: RejectIn, reviewer: User = Depends(require_committee),
           db: Session = Depends(get_db)):
    submission = _claim(db, submission_id, status=SubmissionStatus.rejected,
                        reviewed_by=reviewer.id, review_note=data.note)
    db.commit()
    return submission
