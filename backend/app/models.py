"""Tablas de la base de datos.

Regla central: `point_logs` es el libro contable. Cada punto que se suma o se
resta queda allí, con su motivo. `users.annual_points` es solo una copia del
total del ciclo activo para que el ranking sea rápido.
"""
import enum
from datetime import date, datetime

from sqlalchemy import CheckConstraint, Enum, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base, UTCDateTime, utcnow


class Role(str, enum.Enum):
    joven = "joven"
    comite = "comite"


class ChallengeType(str, enum.Enum):
    semanal = "semanal"
    mensual = "mensual"
    evento = "evento"
    lectura = "lectura"
    servicio = "servicio"
    asistencia = "asistencia"
    otro = "otro"


class EvidenceType(str, enum.Enum):
    text = "text"                  # respuesta escrita
    link = "link"                  # enlace (foto, video, documento)
    confirmation = "confirmation"  # "Confirmo que participé"


class SubmissionStatus(str, enum.Enum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"


class PointSource(str, enum.Enum):
    challenge = "challenge"
    manual_committee = "manual_committee"


def _enum(cls):
    # native_enum=False guarda texto: funciona igual en SQLite y PostgreSQL.
    return Enum(cls, native_enum=False, length=20, values_callable=lambda e: [m.value for m in e])


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(30), unique=True, index=True)
    email: Mapped[str | None] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(String(100))
    full_name: Mapped[str] = mapped_column(String(120))
    group_name: Mapped[str | None] = mapped_column(String(60))
    # Datos personales: solo los ve el propio joven y el comité.
    birth_date: Mapped[date | None]
    phone: Mapped[str | None] = mapped_column(String(20))
    neighborhood: Mapped[str | None] = mapped_column(String(80))
    guardian_name: Mapped[str | None] = mapped_column(String(120))
    guardian_phone: Mapped[str | None] = mapped_column(String(20))
    consented_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # El comité lo marca cuando recibe la autorización firmada del acudiente.
    guardian_verified: Mapped[bool] = mapped_column(default=False)
    role: Mapped[Role] = mapped_column(_enum(Role), default=Role.joven)
    annual_points: Mapped[int] = mapped_column(default=0, index=True)
    is_active: Mapped[bool] = mapped_column(default=True)
    # Al cambiar la contraseña se incrementa y los tokens anteriores dejan de servir.
    token_version: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Cycle(Base):
    """Temporada de ranking (normalmente un año). Solo una puede estar activa."""

    __tablename__ = "cycles"
    __table_args__ = (
        Index(
            "uq_one_active_cycle", "is_active", unique=True,
            sqlite_where=text("is_active"), postgresql_where=text("is_active"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60))
    is_active: Mapped[bool] = mapped_column(default=True)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Challenge(Base):
    __tablename__ = "challenges"
    __table_args__ = (CheckConstraint("points > 0", name="ck_challenge_points"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text)
    points: Mapped[int]
    challenge_type: Mapped[ChallengeType] = mapped_column(_enum(ChallengeType))
    evidence_type: Mapped[EvidenceType] = mapped_column(_enum(EvidenceType))
    is_active: Mapped[bool] = mapped_column(default=True)
    due_date: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Submission(Base):
    __tablename__ = "submissions"
    __table_args__ = (
        # Un envío por joven, por reto y por ciclo. Si lo rechazan, se reenvía el mismo.
        UniqueConstraint("user_id", "challenge_id", "cycle_id", name="uq_submission"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    challenge_id: Mapped[int] = mapped_column(ForeignKey("challenges.id"), index=True)
    cycle_id: Mapped[int] = mapped_column(ForeignKey("cycles.id"))
    response_text: Mapped[str | None] = mapped_column(Text)
    evidence_url: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[SubmissionStatus] = mapped_column(
        _enum(SubmissionStatus), default=SubmissionStatus.pending, index=True
    )
    awarded_points: Mapped[int] = mapped_column(default=0)
    review_note: Mapped[str | None] = mapped_column(String(300))
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    user: Mapped[User] = relationship(foreign_keys=[user_id])
    challenge: Mapped[Challenge] = relationship()


class PointLog(Base):
    __tablename__ = "point_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    cycle_id: Mapped[int] = mapped_column(ForeignKey("cycles.id"), index=True)
    points_delta: Mapped[int]
    reason: Mapped[str] = mapped_column(String(300))
    source: Mapped[PointSource] = mapped_column(_enum(PointSource))
    submission_id: Mapped[int | None] = mapped_column(ForeignKey("submissions.id"))
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    user: Mapped[User] = relationship(foreign_keys=[user_id])
    author: Mapped[User] = relationship(foreign_keys=[created_by])


class Post(Base):
    """Muro de novedades que publica el comité."""

    __tablename__ = "posts"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(120))
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
