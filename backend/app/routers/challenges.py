"""Retos: el joven los ve y envía evidencia; el comité los administra."""
from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..database import get_db, utcnow
from ..deps import require_committee, require_youth
from ..models import Challenge, EvidenceType, Submission, SubmissionStatus, User
from ..schemas import (ChallengeForYouthOut, ChallengeIn, ChallengeOut, MySubmissionOut,
                       SubmissionIn)
from ..services.points import active_cycle

router = APIRouter(prefix="/api", tags=["retos"])


def _is_expired(challenge: Challenge) -> bool:
    return challenge.due_date is not None and challenge.due_date < utcnow()


def _get_challenge(db: Session, challenge_id: int) -> Challenge:
    challenge = db.get(Challenge, challenge_id)
    if challenge is None:
        raise HTTPException(404, "Reto no encontrado")
    return challenge


# ---------- Jóvenes ----------
@router.get("/challenges", response_model=list[ChallengeForYouthOut])
def list_for_youth(user: User = Depends(require_youth), db: Session = Depends(get_db)):
    cycle = active_cycle(db)
    mine = {
        s.challenge_id: s for s in db.scalars(
            select(Submission).where(Submission.user_id == user.id, Submission.cycle_id == cycle.id)
        )
    }
    result = []
    for challenge in db.scalars(select(Challenge).order_by(Challenge.created_at.desc())):
        submission = mine.get(challenge.id)
        # Los retos desactivados solo se muestran si el joven ya participó.
        if not challenge.is_active and submission is None:
            continue
        if submission and submission.status == SubmissionStatus.approved:
            status = "completado"
        elif submission and submission.status == SubmissionStatus.pending:
            status = "pendiente"
        elif _is_expired(challenge) or not challenge.is_active:
            status = "vencido"
        elif submission:
            status = "rechazado"
        else:
            status = "disponible"
        result.append(ChallengeForYouthOut(
            **ChallengeOut.model_validate(challenge).model_dump(),
            my_status=status,
            my_submission=MySubmissionOut.model_validate(submission) if submission else None,
        ))
    return result


@router.post("/challenges/{challenge_id}/submit", response_model=MySubmissionOut, status_code=201)
def submit(challenge_id: int, data: SubmissionIn, user: User = Depends(require_youth),
           db: Session = Depends(get_db)):
    challenge = _get_challenge(db, challenge_id)
    if not challenge.is_active or _is_expired(challenge):
        raise HTTPException(400, "Este reto ya no está disponible")

    if challenge.evidence_type == EvidenceType.text and not data.response_text:
        raise HTTPException(400, "Escribe tu respuesta")
    if challenge.evidence_type == EvidenceType.link and not data.evidence_url:
        raise HTTPException(400, "Pega el enlace de tu evidencia")
    if challenge.evidence_type == EvidenceType.confirmation and not data.confirmed:
        raise HTTPException(400, "Debes confirmar tu participación")

    cycle = active_cycle(db)
    submission = db.scalar(select(Submission).where(
        Submission.user_id == user.id, Submission.challenge_id == challenge.id,
        Submission.cycle_id == cycle.id,
    ))
    if submission and submission.status != SubmissionStatus.rejected:
        raise HTTPException(409, "Ya enviaste este reto")
    if submission is None:
        submission = Submission(user_id=user.id, challenge_id=challenge.id, cycle_id=cycle.id)
        db.add(submission)

    submission.response_text = data.response_text or None
    submission.evidence_url = str(data.evidence_url) if data.evidence_url else None
    submission.status = SubmissionStatus.pending
    submission.review_note = submission.reviewed_by = submission.reviewed_at = None
    submission.created_at = utcnow()
    try:
        db.commit()
    except IntegrityError:  # doble clic: dos peticiones a la vez
        db.rollback()
        raise HTTPException(409, "Ya enviaste este reto")
    return submission


# ---------- Comité ----------
@router.get("/committee/challenges", response_model=list[ChallengeOut],
            dependencies=[Depends(require_committee)])
def list_all(db: Session = Depends(get_db)):
    return db.scalars(select(Challenge).order_by(Challenge.created_at.desc())).all()


@router.post("/committee/challenges", response_model=ChallengeOut, status_code=201,
             dependencies=[Depends(require_committee)])
def create(data: ChallengeIn, db: Session = Depends(get_db)):
    challenge = Challenge(**data.model_dump())
    db.add(challenge)
    db.commit()
    return challenge


@router.put("/committee/challenges/{challenge_id}", response_model=ChallengeOut,
            dependencies=[Depends(require_committee)])
def edit(challenge_id: int, data: ChallengeIn, db: Session = Depends(get_db)):
    challenge = _get_challenge(db, challenge_id)
    for field, value in data.model_dump().items():
        setattr(challenge, field, value)
    db.commit()
    return challenge


@router.delete("/committee/challenges/{challenge_id}", status_code=204,
               dependencies=[Depends(require_committee)])
def delete(challenge_id: int, db: Session = Depends(get_db)):
    challenge = _get_challenge(db, challenge_id)
    if db.scalar(select(Submission.id).where(Submission.challenge_id == challenge_id).limit(1)):
        raise HTTPException(409, "El reto ya tiene envíos: desactívalo para conservar el historial")
    db.delete(challenge)
    db.commit()
    return Response(status_code=204)
