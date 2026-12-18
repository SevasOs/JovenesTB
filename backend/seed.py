"""Datos de PRUEBA:  python seed.py   (no usar en producción: claves públicas)."""
from datetime import timedelta

from sqlalchemy import select

from app.database import SessionLocal, utcnow
from app.main import init_db
from app.models import Challenge, ChallengeType, EvidenceType, Post, PointSource, Role, User
from app.security import hash_password
from app.services.points import add_points

PASSWORD = "Prueba1234"


def main() -> None:
    init_db()
    with SessionLocal() as db:
        if db.scalar(select(User.id).limit(1)):
            raise SystemExit("La base de datos ya tiene usuarios; no se cargó nada.")

        def user(username, name, role=Role.joven, group=None):
            u = User(username=username, full_name=name, role=role, group_name=group,
                     password_hash=hash_password(PASSWORD))
            db.add(u)
            return u

        admin = user("comite", "Comité de Jóvenes", Role.comite)
        ana = user("ana", "Ana Gómez", group="15-17 años")
        luis = user("luis", "Luis Pérez", group="18-25 años")
        sara = user("sara", "Sara Ruiz", group="12-14 años")
        db.flush()

        week = utcnow() + timedelta(days=7)
        for title, description, points, kind, evidence in [
            ("Lee Juan 15", "Cuéntanos con tus palabras qué aprendiste.", 30,
             ChallengeType.lectura, EvidenceType.text),
            ("Servicio en el barrio", "Sube una foto a Drive y pega el enlace.", 80,
             ChallengeType.servicio, EvidenceType.link),
            ("Asistencia al culto juvenil", "Confirma que participaste este sábado.", 20,
             ChallengeType.asistencia, EvidenceType.confirmation),
        ]:
            db.add(Challenge(title=title, description=description, points=points,
                             challenge_type=kind, evidence_type=evidence, due_date=week))

        for u, points in [(ana, 50), (luis, 70), (sara, 40)]:
            add_points(db, user_id=u.id, delta=points, reason="Puntos de ejemplo",
                       source=PointSource.manual_committee, author_id=admin.id)
        db.add(Post(title="¡Bienvenidos!", body="Ya pueden participar en los retos del año."))
        db.commit()
    print(f"Datos de prueba creados. Usuarios: comite, ana, luis, sara. Clave: {PASSWORD}")


if __name__ == "__main__":
    main()
