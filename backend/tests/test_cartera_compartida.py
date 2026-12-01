"""
Cartera compartida (app/cartera.py): varias personas llevan la misma
empresa; el responsable es uno solo.
"""
from app.membresias import destinatarios_de_empresa
from app.models import Empresa, EmpresaAcceso

CLAVE = "ClaveSegura123!"


def _h(token):
    return {"Authorization": f"Bearer {token}"}


def _estudio(client):
    r = client.post("/auth/registro", json={"nombre_tenant": "Estudio", "email": "admin@estudio.pe", "password": CLAVE})
    assert r.status_code == 201, r.text
    return _h(r.json()["access_token"])


def _empresa(client, headers, ruc):
    r = client.post("/empresas", json={"ruc": ruc, "razon_social": f"Empresa {ruc}", "usuario_sol": "x", "clave_sol": "x"},
                    headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _persona(client, admin, email, empresa_ids=()):
    r = client.post("/invitaciones", json={"email": email, "rol": "miembro", "empresa_ids": list(empresa_ids)}, headers=admin)
    assert r.status_code == 201, r.text
    token = r.json()["link"].rsplit("/", 1)[-1]
    ok = client.post(f"/invitaciones/{token}/aceptar", json={"password": "ClaveLarga123"})
    assert ok.status_code == 200, ok.text
    headers = _h(ok.json()["access_token"])
    yo = client.get("/auth/me", headers=headers).json()["id"]
    return headers, yo


def _ids(client, headers):
    return {e["id"] for e in client.get("/empresas", headers=headers).json()}


def _empresa_de(client, admin, empresa_id):
    return next(e for e in client.get("/empresas", headers=admin).json() if e["id"] == empresa_id)


def test_dos_personas_llevan_el_mismo_grupo(client, db_session):
    admin = _estudio(client)
    e1, e2, e3 = (_empresa(client, admin, f"2030000000{i}") for i in (1, 2, 3))
    ana, ana_id = _persona(client, admin, "ana@estudio.pe", [e1, e2])
    # La invitacion de Beto trae las mismas empresas: no se las quita a Ana.
    beto, beto_id = _persona(client, admin, "beto@estudio.pe", [e1, e2])
    assert _ids(client, ana) == {e1, e2}
    assert _ids(client, beto) == {e1, e2}

    # Ana llego primero: es la responsable; Beto la lleva tambien.
    d1 = _empresa_de(client, admin, e1)
    assert d1["asignado_a_usuario_id"] == ana_id and d1["llevan_usuario_ids"] == [ana_id, beto_id]

    # Sumarle e3 a Beto desde Mi equipo no toca la cartera de Ana.
    r = client.put(f"/equipo/miembros/{beto_id}/empresas", json={"empresa_ids": [e1, e2, e3]}, headers=admin)
    assert r.status_code == 200, r.text
    assert set(r.json()["empresa_ids"]) == {e1, e2, e3} and r.json()["responsable_ids"] == [e3]
    assert _ids(client, ana) == {e1, e2}
    assert _ids(client, beto) == {e1, e2, e3}

    # Los correos de e1 les llegan a los dos (y al admin).
    db_session.expire_all()
    correos = {u.email for u in destinatarios_de_empresa(db_session, db_session.get(Empresa, e1))}
    assert correos == {"admin@estudio.pe", "ana@estudio.pe", "beto@estudio.pe"}
    correos_e3 = {u.email for u in destinatarios_de_empresa(db_session, db_session.get(Empresa, e3))}
    assert correos_e3 == {"admin@estudio.pe", "beto@estudio.pe"}

    # El filtro de tareas "de Ana" incluye las empresas que comparte.
    assert client.get(f"/tareas?asignado_a_usuario_id={ana_id}", headers=admin).status_code == 200


def test_responsable_pasa_a_quien_la_sigue_llevando(client, db_session):
    admin = _estudio(client)
    e1 = _empresa(client, admin, "20400000001")
    ana, ana_id = _persona(client, admin, "ana@estudio.pe", [e1])
    beto, beto_id = _persona(client, admin, "beto@estudio.pe", [e1])

    # Se la quitan a Ana (la responsable): Beto queda de responsable y Ana deja de verla.
    assert client.put(f"/equipo/miembros/{ana_id}/empresas", json={"empresa_ids": []}, headers=admin).status_code == 200
    d = _empresa_de(client, admin, e1)
    assert d["asignado_a_usuario_id"] == beto_id and d["llevan_usuario_ids"] == [beto_id]
    assert _ids(client, ana) == set()

    # Y si nadie la lleva, queda sin responsable.
    assert client.put(f"/equipo/miembros/{beto_id}/empresas", json={"empresa_ids": []}, headers=admin).status_code == 200
    d = _empresa_de(client, admin, e1)
    assert d["asignado_a_usuario_id"] is None and d["llevan_usuario_ids"] == []


def test_cambiar_responsable_no_le_quita_la_empresa_al_anterior(client, db_session):
    admin = _estudio(client)
    e1 = _empresa(client, admin, "20500000001")
    ana, ana_id = _persona(client, admin, "ana@estudio.pe", [e1])
    beto, beto_id = _persona(client, admin, "beto@estudio.pe")

    r = client.patch(f"/empresas/{e1}", json={"activo": True, "asignado_a_usuario_id": beto_id}, headers=admin)
    assert r.status_code == 200, r.text
    assert r.json()["asignado_a_usuario_id"] == beto_id and set(r.json()["llevan_usuario_ids"]) == {ana_id, beto_id}
    assert r.json()["llevan_usuario_ids"][0] == beto_id  # el responsable primero
    assert _ids(client, ana) == {e1} and _ids(client, beto) == {e1}


def test_quien_lleva_la_empresa_desde_su_detalle(client, db_session):
    admin = _estudio(client)
    e1 = _empresa(client, admin, "20600000001")
    ana, ana_id = _persona(client, admin, "ana@estudio.pe", [e1])
    beto, beto_id = _persona(client, admin, "beto@estudio.pe")

    r = client.put(f"/empresas/{e1}/personas", json={"usuario_ids": [ana_id, beto_id]}, headers=admin)
    assert r.status_code == 200, r.text
    assert r.json()["llevan_usuario_ids"] == [ana_id, beto_id]
    assert _ids(client, beto) == {e1}

    # Sacar a la responsable de la lista: pasa a Beto.
    r = client.put(f"/empresas/{e1}/personas", json={"usuario_ids": [beto_id]}, headers=admin)
    assert r.json()["asignado_a_usuario_id"] == beto_id and r.json()["llevan_usuario_ids"] == [beto_id]
    assert _ids(client, ana) == set()

    # Solo un admin, y solo con gente del equipo.
    assert client.put(f"/empresas/{e1}/personas", json={"usuario_ids": [beto_id]}, headers=beto).status_code == 403
    assert client.put(f"/empresas/{e1}/personas", json={"usuario_ids": ["no-es-del-equipo"]}, headers=admin).status_code == 400


def test_quitar_del_equipo_deja_la_empresa_con_quien_la_compartia(client, db_session):
    admin = _estudio(client)
    e1, e2 = _empresa(client, admin, "20700000001"), _empresa(client, admin, "20700000002")
    ana, ana_id = _persona(client, admin, "ana@estudio.pe", [e1, e2])
    beto, beto_id = _persona(client, admin, "beto@estudio.pe", [e1])

    r = client.post(f"/equipo/miembros/{ana_id}/quitar", json={}, headers=admin)
    assert r.status_code == 204, r.text
    # e1 la compartia con Beto: ahora el es el responsable. e2 era solo de Ana: queda sin nadie.
    assert _empresa_de(client, admin, e1)["asignado_a_usuario_id"] == beto_id
    d2 = _empresa_de(client, admin, e2)
    assert d2["asignado_a_usuario_id"] is None and d2["llevan_usuario_ids"] == []
    assert db_session.query(EmpresaAcceso).filter(EmpresaAcceso.usuario_id == ana_id).count() == 0


def test_liquidacion_trabaja_quien_la_lleva_y_la_api_solo_el_responsable(client, db_session):
    admin = _estudio(client)
    e1 = _empresa(client, admin, "20800000001")
    ana, ana_id = _persona(client, admin, "ana@estudio.pe", [e1])
    beto, beto_id = _persona(client, admin, "beto@estudio.pe", [e1])

    de_beto = client.get(f"/empresas/{e1}/liquidacion", headers=beto).json()
    assert de_beto["puede_trabajar"] is True and de_beto["puede_editar_api"] is False
    de_ana = client.get(f"/empresas/{e1}/liquidacion", headers=ana).json()
    assert de_ana["puede_trabajar"] is True and de_ana["puede_editar_api"] is True
    # Beto puede cambiar el regimen (trabajo del dia), pero no las credenciales de la API.
    assert client.put(f"/empresas/{e1}/liquidacion/regimen", json={"regimen": "general"}, headers=beto).status_code == 200
    r = client.put(f"/empresas/{e1}/liquidacion/api", json={"client_id": "clienteid123", "client_secret": "secreto12345"}, headers=beto)
    assert r.status_code in (400, 403)


def test_miembro_que_crea_una_empresa_la_lleva_y_borrarla_limpia_la_cartera(client, db_session):
    admin = _estudio(client)
    ana, ana_id = _persona(client, admin, "ana@estudio.pe")
    e1 = _empresa(client, ana, "20900000001")
    d = _empresa_de(client, admin, e1)
    assert d["asignado_a_usuario_id"] == ana_id and d["llevan_usuario_ids"] == [ana_id]
    assert client.delete(f"/empresas/{e1}", headers=admin).status_code == 204
    assert db_session.query(EmpresaAcceso).count() == 0
