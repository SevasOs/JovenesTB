"""FOTOS DE PERFIL: todo en un solo archivo. No modifica tus tablas ni tus rutas.

Para activarlo, en app/main.py (antes de  @app.get("/api/health")) agrega:

    from . import fotos
    app.include_router(fotos.router)

y instala la librería de imágenes:  pip install pillow
"""
import base64
import io
import secrets

from fastapi import APIRouter, Depends, HTTPException, Response
from PIL import Image, ImageOps
from pydantic import BaseModel, Field
from sqlalchemy import ForeignKey, LargeBinary, String, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from .database import Base, get_db
from .deps import current_user, require_committee
from .models import User

SIZE = 400                      # la foto se guarda cuadrada, de 400 x 400
MAX_BYTES = 2 * 1024 * 1024
MAX_PIXELS = 25_000_000


# ---------- Tabla nueva (se crea sola al arrancar) ----------
class ProfilePhoto(Base):
    __tablename__ = "profile_photos"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    key: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    data: Mapped[bytes] = mapped_column(LargeBinary)


class PhotoIn(BaseModel):
    photo: str = Field(max_length=3_000_000)  # "data:image/...;base64,..."


def _to_jpeg(data_url: str) -> bytes:
    """Comprueba que sea una imagen real y la vuelve a guardar sin metadatos (GPS, etc.)."""
    bad = HTTPException(400, "No pudimos leer la foto. Usa una imagen JPG o PNG.")
    header, _, encoded = data_url.partition(",")
    if not (header.startswith("data:image/") and header.endswith(";base64")):
        raise bad
    try:
        raw = base64.b64decode(encoded, validate=True)
        if len(raw) > MAX_BYTES:
            raise bad
        image = Image.open(io.BytesIO(raw), formats=["JPEG", "PNG", "WEBP"])
        if image.width * image.height > MAX_PIXELS:
            raise bad
        image = ImageOps.exif_transpose(image).convert("RGB")
    except Exception:
        raise bad
    output = io.BytesIO()
    ImageOps.fit(image, (SIZE, SIZE)).save(output, "JPEG", quality=85)
    return output.getvalue()


# ---------- Rutas ----------
router = APIRouter(prefix="/api/photos", tags=["fotos"])


@router.get("", dependencies=[Depends(current_user)])
def all_photos(db: Session = Depends(get_db)) -> dict[int, str]:
    """{id del usuario: dirección de su foto}"""
    rows = db.execute(select(ProfilePhoto.user_id, ProfilePhoto.key))
    return {user_id: f"/api/photos/file/{key}" for user_id, key in rows}


@router.get("/file/{key}")
def photo_file(key: str, db: Session = Depends(get_db)):
    # Sin token (las etiquetas <img> no lo envían): la dirección es aleatoria.
    data = db.scalar(select(ProfilePhoto.data).where(ProfilePhoto.key == key))
    if data is None:
        raise HTTPException(404, "Foto no encontrada")
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@router.put("/me", status_code=204)
def save_my_photo(body: PhotoIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    data = _to_jpeg(body.photo)
    photo = db.get(ProfilePhoto, user.id) or ProfilePhoto(user_id=user.id)
    photo.key, photo.data = secrets.token_urlsafe(24), data  # clave nueva = dirección nueva
    db.add(photo)
    db.commit()


def _delete(db: Session, user_id: int) -> None:
    if photo := db.get(ProfilePhoto, user_id):
        db.delete(photo)
        db.commit()


@router.delete("/me", status_code=204)
def delete_my_photo(user: User = Depends(current_user), db: Session = Depends(get_db)):
    _delete(db, user.id)


@router.delete("/{user_id}", status_code=204, dependencies=[Depends(require_committee)])
def delete_photo(user_id: int, db: Session = Depends(get_db)):
    """El comité puede retirar una foto inapropiada."""
    _delete(db, user_id)
