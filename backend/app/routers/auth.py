"""Registro, inicio de sesión y cuenta propia."""
import secrets
import time
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db, utcnow
from ..deps import current_user
from ..models import Role, User
from ..schemas import (LoginIn, PasswordChangeIn, RegisterConfigOut, RegisterIn, TokenOut, UserOut,
                       age_from, group_for)
from ..security import create_token, hash_password, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])

# Freno a quien intenta adivinar contraseñas. Vive en memoria: suficiente para un
# solo servidor; con varios habría que moverlo a Redis.
MAX_FAILS, WINDOW_SECONDS = 8, 300
failed_logins: dict[str, list[float]] = defaultdict(list)


def _token_for(user: User) -> TokenOut:
    return TokenOut(access_token=create_token(user.id, user.token_version),
                    user=UserOut.model_validate(user))


@router.get("/register-config", response_model=RegisterConfigOut)
def register_config():
    return RegisterConfigOut(invite_required=bool(settings.invite_code))


@router.post("/register", response_model=TokenOut, status_code=201)
def register(data: RegisterIn, db: Session = Depends(get_db)):
    expected = settings.invite_code.strip().lower()
    if expected and not secrets.compare_digest(data.invite_code.lower().encode(), expected.encode()):
        raise HTTPException(403, "El código de invitación no es correcto. Pídelo a tu líder.")
    age = age_from(data.birth_date)
    minor = age < 18
    user = User(
        username=data.username,
        email=data.email.lower() if data.email else None,
        password_hash=hash_password(data.password),
        full_name=f"{data.first_name} {data.last_name}",
        group_name=group_for(age),
        birth_date=data.birth_date,
        phone=data.phone,
        neighborhood=data.neighborhood or None,
        guardian_name=data.guardian_name if minor else None,
        guardian_phone=data.guardian_phone if minor else None,
        consented_at=utcnow(),
        role=Role.joven,  # el registro público NUNCA crea cuentas del comité
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Ese usuario o correo ya está registrado")
    return _token_for(user)


@router.post("/login", response_model=TokenOut)
def login(data: LoginIn, request: Request, db: Session = Depends(get_db)):
    identifier = data.identifier.strip().lower()
    key = f"{request.client.host if request.client else '?'}:{identifier}"
    now = time.monotonic()
    failed_logins[key] = [t for t in failed_logins[key] if now - t < WINDOW_SECONDS]
    if len(failed_logins[key]) >= MAX_FAILS:
        raise HTTPException(429, "Demasiados intentos. Espera unos minutos.")

    user = db.scalar(select(User).where(or_(User.username == identifier, User.email == identifier)))
    if user is None or not verify_password(data.password, user.password_hash) or not user.is_active:
        failed_logins[key].append(now)
        raise HTTPException(401, "Usuario o contraseña incorrectos")
    failed_logins.pop(key, None)
    return _token_for(user)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)):
    return user


@router.post("/change-password", response_model=TokenOut)
def change_password(data: PasswordChangeIn, user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    if not verify_password(data.current_password, user.password_hash):
        raise HTTPException(400, "La contraseña actual no es correcta")
    user.password_hash = hash_password(data.new_password)
    user.token_version += 1
    db.commit()
    return _token_for(user)
