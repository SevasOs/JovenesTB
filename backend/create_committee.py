"""Crea una cuenta del comité:  python create_committee.py"""
from getpass import getpass

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.database import SessionLocal
from app.main import init_db
from app.models import Role, User
from app.schemas import AccountIn
from app.security import hash_password


def main() -> None:
    init_db()
    try:
        data = AccountIn(
            first_name=input("Nombre: "),
            last_name=input("Apellido: "),
            username=input("Usuario (letras, números, punto o guion bajo): "),
            password=getpass("Contraseña (mín. 8; no se ve al escribir): "),
        )
    except ValidationError as error:
        for item in error.errors():
            print(f"Error en {item['loc'][0]}: {item['msg']}")
        raise SystemExit(1)

    with SessionLocal() as db:
        db.add(User(
            username=data.username, password_hash=hash_password(data.password),
            full_name=f"{data.first_name} {data.last_name}", role=Role.comite,
        ))
        try:
            db.commit()
        except IntegrityError:
            raise SystemExit("Ese usuario ya existe.")
    print(f"Listo. Cuenta del comité '{data.username}' creada.")


if __name__ == "__main__":
    main()
