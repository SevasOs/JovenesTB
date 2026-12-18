"""Agrega la columna users.gender a una base ya existente (sin borrar datos).

Uso, desde la carpeta backend/:   python -m app.add_gender_column
Se puede ejecutar varias veces sin problema.
"""
from sqlalchemy import inspect, text

from .database import engine


def main() -> None:
    if "gender" in {c["name"] for c in inspect(engine).get_columns("users")}:
        print("users.gender ya existe. No hay nada que hacer.")
        return
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE users ADD COLUMN gender VARCHAR(20)"))
    print("Listo: se agregó users.gender. Los jóvenes anteriores quedan con género vacío.")


if __name__ == "__main__":
    main()
