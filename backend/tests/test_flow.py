"""Flujo completo y reglas importantes."""


def challenge(**extra):
    return {"title": "Lee Juan 15", "description": "Resume lo aprendido", "points": 30,
            "challenge_type": "lectura", "evidence_type": "text", **extra}


def test_full_flow(client, committee, youth):
    # El intento de registrarse como comité se ignora.
    me = client.get("/api/auth/me", headers=youth).json()
    assert me["role"] == "joven" and me["username"] == "ana"

    cid = client.post("/api/committee/challenges", json=challenge(), headers=committee).json()["id"]
    url = f"/api/challenges/{cid}/submit"
    assert client.post(url, json={}, headers=youth).status_code == 400
    sid = client.post(url, json={"response_text": "Permanecer"}, headers=youth).json()["id"]
    assert client.post(url, json={"response_text": "otra"}, headers=youth).status_code == 409

    # Rechazar y reenviar
    review = f"/api/committee/submissions/{sid}"
    assert client.post(f"{review}/reject", json={"note": "Amplía"}, headers=committee).status_code == 200
    assert client.get("/api/challenges", headers=youth).json()[0]["my_status"] == "rechazado"
    assert client.post(url, json={"response_text": "Más completo"}, headers=youth).status_code == 201

    # Aprobar suma una sola vez
    assert client.post(f"{review}/approve", json={}, headers=committee).status_code == 200
    assert client.post(f"{review}/approve", json={}, headers=committee).status_code == 409
    dash = client.get("/api/me/dashboard", headers=youth).json()
    assert (dash["points"], dash["position"], dash["completed"]) == (30, 1, 1)

    # Ajuste manual e historial
    adjust = {"user_ids": [me["id"]], "points_delta": -10, "reason": "Corrección"}
    assert client.post("/api/committee/points", json=adjust, headers=committee).status_code == 201
    too_much = {**adjust, "points_delta": -100}
    assert client.post("/api/committee/points", json=too_much, headers=committee).status_code == 400
    history = client.get("/api/me/points", headers=youth).json()
    assert [h["points_delta"] for h in history] == [-10, 30]
    assert client.get("/api/committee/stats", headers=committee).json()["leader"]["points"] == 20

    # No se borra un reto con historial
    assert client.delete(f"/api/committee/challenges/{cid}", headers=committee).status_code == 409

    # Cerrar el ciclo deja todo en cero y conserva el anterior
    old = client.get("/api/ranking", headers=youth).json()["cycle"]["id"]
    closed = client.post("/api/committee/cycles/close", json={"new_cycle_name": "Ranking 2027"},
                         headers=committee)
    assert closed.status_code == 200
    assert client.get("/api/ranking", headers=youth).json()["rows"][0]["points"] == 0
    assert client.get(f"/api/ranking?cycle_id={old}", headers=youth).json()["rows"][0]["points"] == 20
    assert client.get("/api/challenges", headers=youth).json()[0]["my_status"] == "disponible"


def test_permissions(client, committee, youth):
    assert client.get("/api/ranking").status_code == 401
    assert client.get("/api/committee/stats", headers=youth).status_code == 403
    assert client.post("/api/committee/challenges", json=challenge(), headers=youth).status_code == 403
    assert client.get("/api/me/dashboard", headers=committee).status_code == 403


def test_due_date_and_evidence(client, committee, youth):
    old = challenge(due_date="2020-01-01T00:00:00Z")
    cid = client.post("/api/committee/challenges", json=old, headers=committee).json()["id"]
    r = client.post(f"/api/challenges/{cid}/submit", json={"response_text": "x"}, headers=youth)
    assert r.status_code == 400
    link = client.post("/api/committee/challenges", json=challenge(evidence_type="link"),
                       headers=committee).json()["id"]
    r = client.post(f"/api/challenges/{link}/submit",
                    json={"evidence_url": "javascript:alert(1)"}, headers=youth)
    assert r.status_code == 422


def test_accounts(client, committee, youth):
    uid = client.get("/api/auth/me", headers=youth).json()["id"]
    temp = client.post(f"/api/committee/users/{uid}/reset-password",
                       headers=committee).json()["temporary_password"]
    assert client.get("/api/auth/me", headers=youth).status_code == 401  # sesión cerrada
    login = {"identifier": "ana@example.com", "password": temp}
    assert client.post("/api/auth/login", json=login).status_code == 200
    client.patch(f"/api/committee/users/{uid}/active", json={"is_active": False}, headers=committee)
    assert client.post("/api/auth/login", json=login).status_code == 401
    bad = {"identifier": "lider", "password": "mala"}
    codes = [client.post("/api/auth/login", json=bad).status_code for _ in range(9)]
    assert codes[-1] == 429


def test_registration_rules(client, committee, monkeypatch):
    from app.config import settings
    base = {"first_name": "Leo", "last_name": "Paz", "username": "leo", "password": "Secreta123",
            "birth_date": "2012-03-01", "phone": "300 123 4567", "accept_data_policy": True}
    url = "/api/auth/register"
    assert client.post(url, json=base).status_code == 422  # menor sin acudiente
    minor = {**base, "guardian_name": "Marta Paz", "guardian_phone": "3107654321"}
    assert client.post(url, json={**minor, "accept_data_policy": False}).status_code == 422
    monkeypatch.setattr(settings, "invite_code", "TB2027")
    assert client.post(url, json=minor).status_code == 403
    r = client.post(url, json={**minor, "invite_code": " tb2027 "})
    assert r.status_code == 201
    user = r.json()["user"]
    assert user["group_name"] == "Hasta 14 años" and user["guardian_verified"] is False
    r = client.patch(f"/api/committee/users/{user['id']}/guardian",
                     json={"guardian_verified": True}, headers=committee)
    assert r.json()["guardian_verified"] is True
    # Los datos personales no salen en el ranking.
    assert "phone" not in client.get("/api/ranking", headers=committee).json()["rows"][0]
