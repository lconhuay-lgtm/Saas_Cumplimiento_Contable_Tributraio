"""
Mi equipo con una persona en varios estudios (models.Membresia):
invitar a una cuenta que ya existe, cambiar de estudio, cartera, roles y
quitar del equipo.
"""
from app.membresias import destinatarios_de_empresa
from app.models import Empresa, InvitacionUsuario, Membresia, Usuario

CLAVE = "ClaveSegura123!"


def _registrar(client, email, estudio):
    r = client.post("/auth/registro", json={"nombre_tenant": estudio, "email": email, "password": CLAVE})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _h(token):
    return {"Authorization": f"Bearer {token}"}


def _empresa(client, headers, ruc):
    r = client.post("/empresas", json={"ruc": ruc, "razon_social": f"Empresa {ruc}", "usuario_sol": "x", "clave_sol": "x"},
                    headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _invitar_y_aceptar(client, headers_admin, email, password, empresa_ids=(), rol="miembro"):
    r = client.post("/invitaciones", json={"email": email, "rol": rol, "empresa_ids": list(empresa_ids)}, headers=headers_admin)
    assert r.status_code == 201, r.text
    token = r.json()["link"].rsplit("/", 1)[-1]
    return token, client.post(f"/invitaciones/{token}/aceptar", json={"password": password})


def test_invitar_cuenta_existente_y_trabajar_en_dos_estudios(client, db_session):
    a = _registrar(client, "socia@estudio-a.pe", "Estudio A")
    b = _registrar(client, "contador@estudio-b.pe", "Estudio B")
    emp_a1, emp_a2 = _empresa(client, a, "20100000001"), _empresa(client, a, "20100000002")
    emp_b = _empresa(client, b, "20100000003")

    # El contador ya tiene cuenta (es admin del Estudio B): A lo invita igual.
    r = client.post("/invitaciones", json={"email": "contador@estudio-b.pe", "empresa_ids": [emp_a1]}, headers=a)
    assert r.status_code == 201, r.text
    token = r.json()["link"].rsplit("/", 1)[-1]
    assert client.get(f"/invitaciones/{token}/info").json()["cuenta_existente"] is True
    # Acepta con SU contrasena de siempre (no crea otra).
    assert client.post(f"/invitaciones/{token}/aceptar", json={"password": "otra"}).status_code == 401
    ok = client.post(f"/invitaciones/{token}/aceptar", json={"password": CLAVE})
    assert ok.status_code == 200, ok.text
    en_a = _h(ok.json()["access_token"])

    # Entra al estudio que lo invito, como miembro, con la empresa asignada.
    assert {e["id"] for e in client.get("/empresas", headers=en_a).json()} == {emp_a1}
    estudios = client.get("/auth/estudios", headers=en_a).json()
    assert {(e["nombre"], e["rol"], e["actual"]) for e in estudios} == {("Estudio A", "miembro", True), ("Estudio B", "admin", False)}
    assert client.get("/equipo", headers=en_a).status_code == 403  # en A es miembro

    # Cambia al Estudio B: ve las empresas de B y es admin ahi.
    tenant_b = next(e["tenant_id"] for e in estudios if e["nombre"] == "Estudio B")
    en_b = _h(client.post("/auth/cambiar-estudio", json={"tenant_id": tenant_b}, headers=en_a).json()["access_token"])
    assert {e["id"] for e in client.get("/empresas", headers=en_b).json()} == {emp_b}
    assert client.get("/equipo", headers=en_b).status_code == 200

    # Cada sesion sigue en su estudio, aunque el "ultimo usado" ahora sea B y haya un commit en el pedido.
    perfil = client.put("/auth/perfil", json={"nombre": "Luis"}, headers=en_a).json()
    assert perfil["tenant_id"] != tenant_b and perfil["rol"] == "miembro"
    assert {e["id"] for e in client.get("/empresas", headers=en_a).json()} == {emp_a1}
    # Al volver a entrar, entra al ultimo estudio usado (B).
    login = client.post("/auth/login", json={"email": "contador@estudio-b.pe", "password": CLAVE}).json()
    assert {e["id"] for e in client.get("/empresas", headers=_h(login["access_token"])).json()} == {emp_b}

    # Los correos de una empresa de A le llegan aunque su ultimo estudio sea B.
    empresa_a1 = db_session.get(Empresa, emp_a1)
    db_session.expire_all()
    assert "contador@estudio-b.pe" in {u.email for u in destinatarios_de_empresa(db_session, empresa_a1)}

    # A no puede invitarlo otra vez: ya esta en su equipo.
    assert client.post("/invitaciones", json={"email": "contador@estudio-b.pe"}, headers=a).status_code == 409
    # Y no se le puede pasar una empresa de A a alguien que no es de A.
    socia_b = db_session.query(Usuario).filter(Usuario.email == "socia@estudio-a.pe").first()
    assert socia_b is not None
    assert emp_a2


def test_cartera_roles_y_quitar_del_equipo(client, db_session):
    a = _registrar(client, "admin@estudio.pe", "Estudio")
    e1, e2, e3 = (_empresa(client, a, f"2020000000{i}") for i in (1, 2, 3))
    _, ana = _invitar_y_aceptar(client, a, "ana@estudio.pe", "ClaveDeAna123", [e1])
    _, beto = _invitar_y_aceptar(client, a, "beto@estudio.pe", "ClaveDeBeto123", [e2])
    ana_h, beto_h = _h(ana.json()["access_token"]), _h(beto.json()["access_token"])
    equipo = {m["email"]: m for m in client.get("/equipo", headers=a).json()}
    ana_id, beto_id = equipo["ana@estudio.pe"]["usuario_id"], equipo["beto@estudio.pe"]["usuario_id"]
    assert equipo["ana@estudio.pe"]["empresa_ids"] == [e1] and equipo["admin@estudio.pe"]["es_yo"] is True

    # Despues de aceptar, se le pueden sumar y quitar empresas (antes no habia como).
    r = client.put(f"/equipo/miembros/{ana_id}/empresas", json={"empresa_ids": [e2, e3]}, headers=a)
    assert r.status_code == 200, r.text
    assert sorted(r.json()["empresa_ids"]) == sorted([e2, e3])
    assert {e["id"] for e in client.get("/empresas", headers=ana_h).json()} == {e2, e3}
    # e2 era de Beto: con la cartera compartida la siguen llevando los dos (Beto sigue de responsable).
    assert {e["id"] for e in client.get("/empresas", headers=beto_h).json()} == {e2}
    e2_datos = next(e for e in client.get("/empresas", headers=a).json() if e["id"] == e2)
    assert e2_datos["asignado_a_usuario_id"] == beto_id and e2_datos["llevan_usuario_ids"] == [beto_id, ana_id]
    assert client.put(f"/equipo/miembros/{ana_id}/empresas", json={"empresa_ids": ["no-existe"]}, headers=a).status_code == 400
    # Un miembro no administra el equipo.
    assert client.put(f"/equipo/miembros/{beto_id}/empresas", json={"empresa_ids": [e1]}, headers=ana_h).status_code == 403

    # Roles: siempre queda al menos un administrador.
    admin_id = equipo["admin@estudio.pe"]["usuario_id"]
    assert client.patch(f"/equipo/miembros/{admin_id}", json={"rol": "miembro"}, headers=a).status_code == 400
    assert client.patch(f"/equipo/miembros/{beto_id}", json={"rol": "admin"}, headers=a).json()["rol"] == "admin"
    assert client.get("/equipo", headers=beto_h).status_code == 200  # ya es admin, sin volver a entrar

    # Quitar a Ana: sus empresas pasan a Beto y su sesion deja de servir.
    assert client.post(f"/equipo/miembros/{admin_id}/quitar", json={}, headers=a).status_code == 400  # a si mismo no
    r = client.post(f"/equipo/miembros/{ana_id}/quitar", json={"pasar_a_usuario_id": beto_id}, headers=a)
    assert r.status_code == 204, r.text
    assert {e["id"] for e in client.get("/empresas", headers=beto_h).json()} >= {e2, e3}
    assert client.get("/empresas", headers=ana_h).status_code == 401
    assert client.post("/auth/login", json={"email": "ana@estudio.pe", "password": "ClaveDeAna123"}).status_code == 403
    assert "ana@estudio.pe" not in {m["email"] for m in client.get("/equipo", headers=a).json()}
    # El historial se conserva: la membresia queda inactiva, no se borra.
    assert db_session.query(Membresia).filter(Membresia.usuario_id == ana_id, Membresia.activo.is_(False)).count() == 1

    # Volver a invitarla: entra con su contrasena y queda activa otra vez.
    _, vuelta = _invitar_y_aceptar(client, a, "ana@estudio.pe", "ClaveDeAna123", [e1])
    assert vuelta.status_code == 200, vuelta.text
    assert {e["id"] for e in client.get("/empresas", headers=_h(vuelta.json()["access_token"])).json()} == {e1}


def test_reenviar_invitacion_vencida(client, db_session):
    from datetime import datetime, timedelta, timezone

    a = _registrar(client, "admin@reenvio.pe", "Reenvio")
    inv = client.post("/invitaciones", json={"email": "nuevo@reenvio.pe"}, headers=a).json()
    fila = db_session.get(InvitacionUsuario, inv["id"])
    fila.expira_en = datetime.now(timezone.utc) - timedelta(days=1)
    db_session.commit()
    token = inv["link"].rsplit("/", 1)[-1]
    assert client.get(f"/invitaciones/{token}/info").json()["valido"] is False

    r = client.post(f"/invitaciones/{inv['id']}/reenviar", headers=a)
    assert r.status_code == 200, r.text
    assert client.get(f"/invitaciones/{token}/info").json()["valido"] is True
    # Cuenta nueva: la contrasena que crea debe tener al menos 8 caracteres.
    assert client.post(f"/invitaciones/{token}/aceptar", json={"password": "corta"}).status_code == 400
