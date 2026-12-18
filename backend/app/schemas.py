"""Esquemas Pydantic: validan lo que entra y definen lo que sale de la API."""
from datetime import date, datetime
from typing import Annotated
from zoneinfo import ZoneInfo

from pydantic import (AfterValidator, BaseModel, ConfigDict, EmailStr, Field, HttpUrl,
                      StringConstraints, computed_field, model_validator)

from .config import settings
from .models import ChallengeType, EvidenceType, PointSource, Role, SubmissionStatus


def _check_password(value: str) -> str:
    # bcrypt solo admite 72 bytes (las tildes y la ñ ocupan 2).
    if len(value.encode()) > 72:
        raise ValueError("La contraseña es demasiado larga")
    return value


Password = Annotated[str, Field(min_length=8, max_length=72), AfterValidator(_check_password)]
Username = Annotated[
    str,
    StringConstraints(strip_whitespace=True, to_lower=True, min_length=3, max_length=30,
                      pattern=r"^[a-zA-Z0-9_.]+$"),
]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=120)]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)]


Phone = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^\+?[0-9 ]{7,18}$")]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)]


def age_from(birth_date: date) -> int:
    today = datetime.now(ZoneInfo(settings.timezone)).date()
    had_birthday = (today.month, today.day) >= (birth_date.month, birth_date.day)
    return today.year - birth_date.year - (0 if had_birthday else 1)


def group_for(age: int) -> str:
    if age <= 14:
        return "Hasta 14 años"
    if age <= 17:
        return "15-17 años"
    if age <= 25:
        return "18-25 años"
    return "26 o más"


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------- Autenticación ----------
class AccountIn(BaseModel):
    """Lo mínimo para una cuenta (lo usa también create_committee.py)."""
    first_name: Name
    last_name: Name
    username: Username
    password: Password


class RegisterIn(AccountIn):
    email: EmailStr | None = None
    birth_date: date
    phone: Phone
    neighborhood: ShortText | None = None
    guardian_name: ShortText | None = None
    guardian_phone: Phone | None = None
    accept_data_policy: bool
    invite_code: ShortText = ""

    @model_validator(mode="after")
    def check_rules(self):
        age = age_from(self.birth_date)
        if not 10 <= age <= 99:
            raise ValueError("Revisa tu fecha de nacimiento")
        if age < 18 and not (self.guardian_name and self.guardian_phone):
            raise ValueError("Si eres menor de edad, escribe el nombre y celular de tu acudiente")
        if not self.accept_data_policy:
            raise ValueError("Debes aceptar el tratamiento de datos")
        return self


class RegisterConfigOut(BaseModel):
    invite_required: bool


class LoginIn(BaseModel):
    identifier: str = Field(min_length=1, max_length=254)  # usuario o correo
    password: str = Field(min_length=1, max_length=200)


class PasswordChangeIn(BaseModel):
    current_password: str = Field(max_length=200)
    new_password: Password


class UserOut(ORMModel):
    id: int
    username: str
    email: str | None
    full_name: str
    group_name: str | None
    birth_date: date | None
    phone: str | None
    neighborhood: str | None
    guardian_name: str | None
    guardian_phone: str | None
    guardian_verified: bool
    role: Role
    annual_points: int
    is_active: bool
    created_at: datetime

    @computed_field
    @property
    def age(self) -> int | None:
        return age_from(self.birth_date) if self.birth_date else None


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


# ---------- Retos ----------
class ChallengeIn(BaseModel):
    title: Title
    description: LongText
    points: int = Field(gt=0, le=10000)
    challenge_type: ChallengeType
    evidence_type: EvidenceType
    is_active: bool = True
    due_date: datetime | None = None


class ChallengeOut(ORMModel, ChallengeIn):
    id: int
    created_at: datetime


class MySubmissionOut(ORMModel):
    id: int
    status: SubmissionStatus
    response_text: str | None
    evidence_url: str | None
    awarded_points: int
    review_note: str | None


class ChallengeForYouthOut(ChallengeOut):
    my_status: str  # disponible | pendiente | completado | rechazado | vencido
    my_submission: MySubmissionOut | None = None


# ---------- Envíos ----------
class SubmissionIn(BaseModel):
    response_text: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] | None = None
    evidence_url: HttpUrl | None = None  # solo http/https (bloquea "javascript:")
    confirmed: bool = False


class SubmissionReviewOut(MySubmissionOut):
    created_at: datetime
    user_id: int
    user_full_name: str
    challenge_id: int
    challenge_title: str
    challenge_points: int


class ApproveIn(BaseModel):
    points: int | None = Field(default=None, gt=0, le=10000)  # vacío = puntos del reto
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] | None = None


class RejectIn(BaseModel):
    note: Reason


# ---------- Puntos y ranking ----------
class ManualPointsIn(BaseModel):
    user_ids: list[int] = Field(min_length=1, max_length=500)
    points_delta: int = Field(ge=-10000, le=10000)
    reason: Reason


class PointLogOut(BaseModel):
    id: int
    user_id: int
    user_full_name: str
    points_delta: int
    reason: str
    source: PointSource
    author_name: str
    created_at: datetime


class RankingRow(BaseModel):
    position: int
    user_id: int
    full_name: str
    username: str
    group_name: str | None
    points: int


class CycleOut(ORMModel):
    id: int
    name: str
    is_active: bool
    started_at: datetime
    closed_at: datetime | None


class RankingOut(BaseModel):
    cycle: CycleOut
    rows: list[RankingRow]


class DashboardOut(BaseModel):
    cycle_name: str
    points: int
    position: int | None
    total_youth: int
    completed: int
    pending: int
    active_challenges: int


class StatsOut(BaseModel):
    total_youth: int
    active_challenges: int
    pending_submissions: int
    leader: RankingRow | None
    cycle_name: str


class CloseCycleIn(BaseModel):
    new_cycle_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=60)]


# ---------- Usuarios y muro ----------
class UserActiveIn(BaseModel):
    is_active: bool


class GuardianVerifiedIn(BaseModel):
    guardian_verified: bool


class TempPasswordOut(BaseModel):
    temporary_password: str


class PostIn(BaseModel):
    title: Title
    body: LongText


class PostOut(ORMModel, PostIn):
    id: int
    created_at: datetime
