"""Hash de contraseñas (bcrypt) y tokens JWT."""
from datetime import timedelta

import bcrypt
import jwt

from .config import settings
from .database import utcnow

ALGORITHM = "HS256"


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), password_hash.encode())
    except ValueError:  # contraseña de más de 72 bytes o hash corrupto
        return False


def create_token(user_id: int, token_version: int) -> str:
    payload = {
        "sub": str(user_id),
        "ver": token_version,
        "exp": utcnow() + timedelta(minutes=settings.access_token_minutes),
    }
    return jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)


def decode_token(token: str) -> dict:
    return jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM],
                      options={"require": ["sub", "exp", "ver"]})
