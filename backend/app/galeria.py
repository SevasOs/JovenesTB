"""GALERÍA DE RECUERDOS: todo en un solo archivo. No modifica tus tablas ni tus rutas.

Para activarlo, en app/main.py (antes de  @app.get("/api/health")) agrega:

    from . import galeria
    app.include_router(galeria.router)

Necesita la librería de imágenes:  pip install pillow   (la misma de fotos.py)
Todos los usuarios con sesión ven la galería; solo el comité sube y borra.
"""
import base64
import io
import secrets
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response
from PIL import Image, ImageOps
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import ForeignKey, LargeBinary, String, inspect, select, text
from sqlalchemy.orm import Mapped, Session, mapped_column
from typing import Annotated

from .database import Base, UTCDateTime, engine, get_db, utcnow
from .deps import current_user, require_committee
from .models import User

BIG, THUMB = 3000, 800          # lado mayor, en píxeles (la foto grande casi no se reduce)
MAX_BYTES = 15 * 1024 * 1024
MAX_PIXELS = 60_000_000


class GalleryPhoto(Base):
    __tablename__ = "gallery_photos"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    caption: Mapped[str | None] = mapped_column(String(200))
    width: Mapped[int | None]    # tamaño de la foto: permite armar el mosaico sin esperar a que cargue
    height: Mapped[int | None]
    big: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    thumb: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


def _add_missing_columns() -> None:
    """Si la tabla ya existía (versión anterior), agrega las columnas nuevas sin borrar nada."""
    inspector = inspect(engine)
    if not inspector.has_table("gallery_photos"):
        return  # la crea el arranque de la app
    have = {column["name"] for column in inspector.get_columns("gallery_photos")}
    for name in ("width", "height"):
        if name not in have:
            with engine.begin() as connection:
                connection.execute(text(f"ALTER TABLE gallery_photos ADD COLUMN {name} INTEGER"))


_add_missing_columns()


class GalleryIn(BaseModel):
    photo: str = Field(max_length=22_000_000)  # "data:image/...;base64,..."
    caption: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None


def _jpeg(image: Image.Image, side: int) -> bytes:
    copy = image.copy()
    copy.thumbnail((side, side))  # conserva la proporción
    output = io.BytesIO()
    # Calidad 95 y sin reducir el color: a simple vista es igual al original.
    # Al guardar de nuevo se eliminan los metadatos (GPS).
    copy.save(output, "JPEG", quality=95 if side >= BIG else 85, subsampling=0, optimize=True)
    return output.getvalue()


def _process(data_url: str) -> tuple[bytes, bytes, int, int]:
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
        return _jpeg(image, BIG), _jpeg(image, THUMB), image.width, image.height
    except Exception:
        raise bad


def _item(photo: GalleryPhoto, author: str) -> dict:
    return {"id": photo.id, "caption": photo.caption, "author": author, "width": photo.width, "height": photo.height,
            "created_at": photo.created_at, "url": f"/api/gallery/file/{photo.key}",
            "thumb_url": f"/api/gallery/file/{photo.key}?size=thumb"}


router = APIRouter(prefix="/api", tags=["galería"])


@router.get("/gallery", dependencies=[Depends(current_user)])
def list_photos(db: Session = Depends(get_db)):
    query = (select(GalleryPhoto, User.full_name).join(User, User.id == GalleryPhoto.created_by)
             .order_by(GalleryPhoto.created_at.desc(), GalleryPhoto.id.desc()).limit(200))
    return [_item(photo, author) for photo, author in db.execute(query)]


@router.get("/gallery/file/{key}")
def photo_file(key: str, size: str = "big", db: Session = Depends(get_db)):
    # Sin token (las etiquetas <img> no lo envían): la dirección es aleatoria.
    column = GalleryPhoto.thumb if size == "thumb" else GalleryPhoto.big
    data = db.scalar(select(column).where(GalleryPhoto.key == key))
    if data is None:
        raise HTTPException(404, "Foto no encontrada")
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@router.post("/committee/gallery", status_code=201)
def upload(body: GalleryIn, author: User = Depends(require_committee), db: Session = Depends(get_db)):
    big, thumb, width, height = _process(body.photo)
    photo = GalleryPhoto(key=secrets.token_urlsafe(24), caption=body.caption or None, width=width,
                         height=height, big=big, thumb=thumb, created_by=author.id)
    db.add(photo)
    db.commit()
    return _item(photo, author.full_name)


@router.delete("/committee/gallery/{photo_id}", status_code=204, dependencies=[Depends(require_committee)])
def delete(photo_id: int, db: Session = Depends(get_db)):
    photo = db.get(GalleryPhoto, photo_id)
    if photo is None:
        raise HTTPException(404, "Foto no encontrada")
    db.delete(photo)
    db.commit()
