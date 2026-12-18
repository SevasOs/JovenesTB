"""Dependencias de autorización. El rol se lee SIEMPRE de la base de datos."""
import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from .database import get_db
from .models import Role, User
from .security import decode_token

bearer = HTTPBearer(auto_error=False)


def current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> User:
    unauthorized = HTTPException(401, "Tu sesión no es válida. Inicia sesión de nuevo.")
    if credentials is None:
        raise unauthorized
    try:
        payload = decode_token(credentials.credentials)
        user = db.get(User, int(payload["sub"]))
    except (jwt.InvalidTokenError, ValueError):
        raise unauthorized
    if user is None or not user.is_active or user.token_version != payload["ver"]:
        raise unauthorized
    return user


def require_youth(user: User = Depends(current_user)) -> User:
    if user.role != Role.joven:
        raise HTTPException(403, "Esta función es solo para jóvenes")
    return user


def require_committee(user: User = Depends(current_user)) -> User:
    if user.role != Role.comite:
        raise HTTPException(403, "Esta función es solo para el comité")
    return user
