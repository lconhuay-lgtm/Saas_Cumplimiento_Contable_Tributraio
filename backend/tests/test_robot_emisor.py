"""
Acceso del robot emisor (app/routers/robot_emisor.py): se crea con contrasena
y PIN, entrega solo la clave de empresas visibles, deja registro y se apaga
al quitarlo, al cambiar la contrasena, al salir del equipo o por falta de uso.
"""
from datetime import datetime, timedelta, timezone

import pytest

from app.models import AccesoRobot, CredencialSol, Empresa, Membresia, Usuario, VistaClaveSol
from app.routers import robot_emisor
from tests.test_clave_sol import CLAVE_CUENTA, _crear_pin, _permiso
from tests.test_rbac_miembro import _armar_tenant_con_miembro

ASIGNADA = "20111111111"


def _conectar(client, headers, **cambios):
    return client.post("/robot/accesos", json={"password": CLAVE_CUENTA, "pin": "2580", "nombre": "PC de prueba"} | cambios, headers=headers)


@pytest.fixture()
def conectado(client, db_session):
    """Un miembro con permiso y su robot ya conectado."""
    ctx = _armar_tenant_con_miembro(client, db_session)
    _permiso(client, db_session, ctx)
    _crear_pin(client, ctx["headers_miembro"])
    r = _conectar(client, ctx["headers_miembro"])
    assert r.status_code == 201, r.text
    assert r.headers["cache-control"] == "no-store"
    return ctx | {"id": r.json()["id"], "codigo": r.json()["codigo"], "robot": {"Authorization": f"Bearer {r.json()['codigo']}"}}


def _clave(client, headers, ruc=ASIGNADA):
    return client.post("/robot/clave-sol", json={"ruc": ruc}, headers=headers)


def test_conectar_pide_permiso_contrasena_y_pin(client, db_session):
    ctx = _armar_tenant_con_miembro(client, db_session)
    h = ctx["headers_miembro"]
    assert _conectar(client, h).status_code == 403
    _permiso(client, db_session, ctx)
    assert _conectar(client, h).status_code == 409  # sin PIN
    _crear_pin(client, h)
    assert _conectar(client, h, password="otra").status_code == 400
    for _ in range(4):
        assert _conectar(client, h, pin="9999").status_code == 400
    assert _conectar(client, h, pin="9999").status_code == 423  # el mismo bloqueo que al ver la clave
    assert _conectar(client, h).status_code == 423
    assert db_session.query(AccesoRobot).count() == 0


def test_entrega_solo_empresas_visibles_y_lo_registra(client, db_session, conectado):
    assert client.get("/robot/estado", headers=conectado["robot"]).json()["nombre"] == "PC de prueba"
    r = _clave(client, conectado["robot"])
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    assert (r.json()["ruc"], r.json()["usuario_sol"], r.json()["clave_sol"]) == (ASIGNADA, "x", "x")
    ajena = next(e["ruc"] for e in client.get("/empresas", headers=conectado["headers_admin"]).json() if e["id"] == conectado["empresa_ajena_id"])
    assert _clave(client, conectado["robot"], ajena).status_code == 404
    vista = db_session.query(VistaClaveSol).one()
    assert (vista.motivo, vista.detalle) == ("programa", "Robot emisor: PC de prueba")


def test_lista_solo_empresas_visibles_y_activas_sin_claves(client, db_session, conectado):
    r = client.get("/robot/empresas", headers=conectado["robot"])
    assert r.status_code == 200, r.text
    assert [(e["ruc"], e["tiene_clave"]) for e in r.json()] == [(ASIGNADA, True)]
    assert set(r.json()[0]) == {"ruc", "razon_social", "tiene_clave"}
    db_session.query(CredencialSol).delete()
    db_session.commit()
    assert client.get("/robot/empresas", headers=conectado["robot"]).json()[0]["tiene_clave"] is False
    db_session.query(Empresa).filter(Empresa.ruc == ASIGNADA).one().activo = False
    db_session.commit()
    assert client.get("/robot/empresas", headers=conectado["robot"]).json() == []
    assert client.get("/robot/empresas", headers=conectado["headers_miembro"]).status_code == 401  # una sesion no vale como robot
    assert db_session.query(VistaClaveSol).count() == 0


def test_el_codigo_no_se_guarda_ni_sirve_para_otra_cosa(client, db_session, conectado):
    acceso = db_session.query(AccesoRobot).one()
    assert conectado["codigo"] not in (acceso.codigo_hash, acceso.sello_password) and len(acceso.codigo_hash) == 64
    assert conectado["codigo"] not in client.get("/robot/accesos", headers=conectado["headers_miembro"]).text
    for ruta in ("/auth/me", "/empresas", "/robot/accesos"):
        assert client.get(ruta, headers=conectado["robot"]).status_code == 401, ruta
    for h in (conectado["headers_miembro"], {"Authorization": "Bearer robot_inventado"}):  # una sesion tampoco vale como robot
        assert _clave(client, h).status_code == 401


def test_quitarlo_lo_apaga(client, conectado):
    assert client.delete(f"/robot/accesos/{conectado['id']}", headers=conectado["headers_admin"]).status_code == 204
    assert _clave(client, conectado["robot"]).status_code == 401
    assert client.get("/robot/accesos", headers=conectado["headers_admin"]).json() == []


def test_un_miembro_no_ve_ni_quita_el_del_admin(client, conectado):
    _crear_pin(client, conectado["headers_admin"], "7391")
    del_admin = _conectar(client, conectado["headers_admin"], pin="7391").json()["id"]
    assert len(client.get("/robot/accesos", headers=conectado["headers_admin"]).json()) == 2
    assert [a["id"] for a in client.get("/robot/accesos", headers=conectado["headers_miembro"]).json()] == [conectado["id"]]
    assert client.delete(f"/robot/accesos/{del_admin}", headers=conectado["headers_miembro"]).status_code == 404


def test_se_apaga_al_cambiar_la_contrasena(client, conectado):
    r = client.post("/auth/cambiar-password", json={"password_actual": CLAVE_CUENTA, "password_nuevo": "OtraSegura456!"}, headers=conectado["headers_miembro"])
    assert r.status_code == 200, r.text
    assert _clave(client, conectado["robot"]).status_code == 401
    assert client.get("/robot/accesos", headers=conectado["headers_miembro"]).json()[0]["vigente"] is False


def test_se_apaga_sin_permiso_o_fuera_del_equipo(client, db_session, conectado):
    _permiso(client, db_session, conectado, False)
    assert _clave(client, conectado["robot"]).status_code == 403
    _permiso(client, db_session, conectado)
    assert _clave(client, conectado["robot"]).status_code == 200
    miembro = db_session.query(Usuario).filter(Usuario.email == "miembro@example.com").one()
    db_session.query(Membresia).filter(Membresia.usuario_id == miembro.id).one().activo = False
    db_session.commit()
    assert _clave(client, conectado["robot"]).status_code == 401


def test_se_apaga_por_falta_de_uso(client, db_session, conectado):
    db_session.query(AccesoRobot).one().ultimo_uso_en = datetime.now(timezone.utc) - timedelta(days=31)
    db_session.commit()
    assert _clave(client, conectado["robot"]).status_code == 401


def test_limite_diario(client, conectado, monkeypatch):
    monkeypatch.setattr(robot_emisor, "CLAVES_POR_DIA", 2)
    assert [_clave(client, conectado["robot"]).status_code for _ in range(3)] == [200, 200, 429]


def test_conectar_la_misma_pc_reemplaza_el_anterior_y_hay_un_tope(client, conectado):
    h = conectado["headers_miembro"]
    assert _conectar(client, h).status_code == 201
    assert _clave(client, conectado["robot"]).status_code == 401
    assert [_conectar(client, h, nombre=f"PC {n}").status_code for n in range(5)] == [201] * 4 + [409]
