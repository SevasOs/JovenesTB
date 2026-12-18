"""Las pruebas usan su propia base de datos; nunca tocan jovenes.db."""
import os
import tempfile

os.environ["SECRET_KEY"] = "clave-solo-para-pruebas-" + "x" * 32
os.environ["INVITE_CODE"] = ""
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", f"sqlite:///{tempfile.mkdtemp()}/test.db")

import pytest
from fastapi.testclient import TestClient

from app.database import Base, SessionLocal, engine
from app.main import app
from app.models import Role, User
from app.routers.auth import failed_logins
from app.security import hash_password


@pytest.fixture
def client():
    Base.metadata.drop_all(engine)
    failed_logins.clear()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def committee(client):
    with SessionLocal() as db:
        db.add(User(username="lider", full_name="Líder Comité", role=Role.comite,
                    password_hash=hash_password("Secreta123")))
        db.commit()
    r = client.post("/api/auth/login", json={"identifier": "lider", "password": "Secreta123"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
def youth(client):
    r = client.post("/api/auth/register", json={
        "first_name": "Ana", "last_name": "Gómez", "username": "Ana",
        "email": "ana@example.com", "password": "Secreta123", "role": "comite",
        "birth_date": "2000-05-10", "phone": "3001234567", "accept_data_policy": True})
    assert r.status_code == 201
    return {"Authorization": f"Bearer {r.json()['access_token']}"}
