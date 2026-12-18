"""GÉNERO DEL PERFIL: todo en un solo archivo. No modifica tus tablas ni tus rutas.

Para activarlo, en app/main.py (antes de  @app.get("/api/health")) agrega:

    from . import genero
    app.include_router(genero.router)

Crea la tabla nueva  profile_gender  (se crea sola al arrancar). Necesita tener activo el módulo fotos.py.
Sirve para el color de la tarjeta de cumpleaños (azul / rosada). Solo el comité ve el género de los demás.
"""
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import ForeignKey, String, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from .database import Base, get_db
from .deps import current_user, require_committee
from .fotos import ProfilePhoto
from .models import User

Gender = Literal["hombre", "mujer"]


class ProfileGender(Base):
    __tablename__ = "profile_gender"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    gender: Mapped[str] = mapped_column(String(10))


class GenderIn(BaseModel):
    gender: Gender


router = APIRouter(prefix="/api/extra", tags=["género"])


@router.get("/me")
def my_profile(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Lo que falta para tener el perfil completo: género y foto."""
    row = db.get(ProfileGender, user.id)
    return {"gender": row.gender if row else None, "has_photo": db.get(ProfilePhoto, user.id) is not None}


def _save(db: Session, user_id: int, gender: str) -> None:
    row = db.get(ProfileGender, user_id) or ProfileGender(user_id=user_id)
    row.gender = gender
    db.add(row)
    db.commit()


@router.put("/me", status_code=204)
def set_my_gender(body: GenderIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _save(db, user.id, body.gender)


@router.get("/genders", dependencies=[Depends(require_committee)])
def all_genders(db: Session = Depends(get_db)) -> dict[int, str]:
    """{id del usuario: 'hombre' | 'mujer'}  (solo comité)."""
    return {user_id: gender for user_id, gender in db.execute(select(ProfileGender.user_id, ProfileGender.gender))}


@router.put("/{user_id}", status_code=204, dependencies=[Depends(require_committee)])
def set_gender_of(user_id: int, body: GenderIn, db: Session = Depends(get_db)):
    """El comité completa el género de quien se registró antes de que se pidiera."""
    if db.get(User, user_id) is not None:
        _save(db, user_id, body.gender)
