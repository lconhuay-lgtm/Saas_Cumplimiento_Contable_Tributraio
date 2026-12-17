"""
Modulo SIRE, fase B (cobertura): que meses del ano faltan leer, por que una
empresa no se lee y "Leer ahora" (jobs_liquidacion.leer_sire_ahora). Datos ficticios.
"""
from datetime import date, datetime, timezone

import app.jobs_liquidacion as jobs_liquidacion
import app.registro_sire as registro_sire
import app.routers.registro_sire as router_sire
from app.models import Empresa, LiquidacionLectura
from tests.test_registro_sire import _preparar
from tests.test_rbac_miembro import _armar_tenant_con_miembro
from tests.test_solo_sire import _solo_sire

HOY = date(2026, 12, 9)


def _fijar_hoy(monkeypatch, hoy=HOY):
    for modulo in (jobs_liquidacion, registro_sire, router_sire):
        monkeypatch.setattr(modulo, "hoy_peru", lambda: hoy)


def _capturar(monkeypatch):
    encolados = []
    monkeypatch.setattr(jobs_liquidacion, "encolar_lecturas",
                        lambda lecturas, espera=None: encolados.append([(l.periodo_desde, l.periodo_hasta) for l in lecturas]))
    return encolados


def _leida(db, emp, desde, hasta, estado="completado", error=None):
    db.add(LiquidacionLectura(empresa_id=emp, fuente="sire", periodo_desde=desde, periodo_hasta=hasta, estado=estado,
                              error=error, finalizado_en=datetime.now(timezone.utc)))
    db.commit()


def test_meses_de_leer_ahora(client, db_session):
    ctx = _armar_tenant_con_miembro(client, db_session)
    empresa = db_session.get(Empresa, ctx["empresa_asignada_id"])
    # Hasta el dia 20: noviembre y diciembre, y el mes mas reciente que falta (octubre).
    assert jobs_liquidacion.meses_para_leer_ahora(db_session, empresa, HOY) == ["2026-10", "2026-11", "2026-12"]
    # Octubre ya leido: entra setiembre; van en dos tramos (dos trabajos).
    _leida(db_session, empresa.id, "2026-10", "2026-10")
    meses = jobs_liquidacion.meses_para_leer_ahora(db_session, empresa, HOY)
    assert meses == ["2026-09", "2026-11", "2026-12"]
    assert jobs_liquidacion.tramos(meses) == [("2026-09", "2026-09"), ("2026-11", "2026-12")]
    # Despues del dia 20, solo diciembre + lo que falte; nada antes del inicio de actividades.
    empresa.fecha_inicio_actividades = date(2026, 11, 3)
    db_session.commit()
    assert jobs_liquidacion.meses_para_leer_ahora(db_session, empresa, date(2026, 12, 21)) == ["2026-11", "2026-12"]


def test_leer_ahora(client, db_session, monkeypatch):
    _fijar_hoy(monkeypatch)
    encolados = _capturar(monkeypatch)
    ctx = _armar_tenant_con_miembro(client, db_session)
    emp = ctx["empresa_asignada_id"]
    url = f"/sire/empresas/{emp}/leer"

    # Sin credenciales que funcionen no se puede.
    assert client.post(url, headers=ctx["headers_miembro"]).status_code == 400
    _solo_sire(db_session, emp)
    _leida(db_session, emp, "2026-10", "2026-10")
    r = client.post(url, headers=ctx["headers_miembro"])
    assert r.status_code == 202, r.text
    assert r.json() == {"meses": ["2026-09", "2026-11", "2026-12"], "maximo": 3, "minutos": 12}
    assert encolados == [[("2026-09", "2026-09")], [("2026-11", "2026-12")]]
    # Con su lectura pendiente no se pide otra.
    assert client.post(url, headers=ctx["headers_miembro"]).status_code == 409

    # Con la clave SOL rechazada por SUNAT, tampoco.
    for l in db_session.query(LiquidacionLectura).filter(LiquidacionLectura.estado == "pendiente"):
        l.estado = "completado"
    db_session.get(Empresa, emp).clave_sol_rechazada_en = datetime.now(timezone.utc)
    db_session.commit()
    assert client.post(url, headers=ctx["headers_miembro"]).status_code == 409


def test_cobertura_en_el_panel_y_en_la_empresa(client, db_session, monkeypatch):
    _fijar_hoy(monkeypatch)
    ctx, emp = _preparar(client, db_session)  # SIRE guardado de octubre y noviembre
    _leida(db_session, emp, "2026-01", "2026-03")  # meses leidos sin comprobantes tambien cuentan
    db_session.add(LiquidacionLectura(empresa_id=emp, fuente="sire", periodo_desde="2026-12", periodo_hasta="2026-12",
                                      estado="pendiente", creado_en=datetime.now(timezone.utc)))
    db_session.commit()

    fila = client.get("/sire/panel?anio=2026", headers=ctx["headers_miembro"]).json()["empresas"][0]
    assert (fila["meses_esperados"], fila["meses_leidos"]) == (12, 5)
    assert fila["meses_sin_leer"] == ["2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09", "2026-12"]
    assert fila["en_curso"]["desde"] == "2026-12"

    # La otra empresa (sin credenciales) muestra igual su estado de presentacion.
    client.patch(f"/empresas/{ctx['empresa_ajena_id']}", json={"activo": True}, headers=ctx["headers_admin"])
    from app.models import SireEstadoPeriodo
    db_session.add(SireEstadoPeriodo(empresa_id=ctx["empresa_ajena_id"], libro="RVIE", periodo="2026-11",
                                     cod_estado="01", des_estado="Presentado", presentado=True))
    db_session.commit()
    ajena = next(e for e in client.get("/sire/panel?anio=2026", headers=ctx["headers_admin"]).json()["empresas"]
                 if e["empresa_id"] == ctx["empresa_ajena_id"])
    assert ajena["lectura"] == "sin_api" and ajena["meses"]["2026-11"]["presentacion"]["rvie"] == "presentado"
    assert ajena["meses_leidos"] == 0

    # En la pantalla de la empresa: solo el responsable carga las credenciales; quien la lleva puede leer.
    del_miembro = client.get(f"/sire/empresas/{emp}/resumen?anio=2026", headers=ctx["headers_miembro"]).json()
    assert del_miembro["puede_editar_api"] is True and del_miembro["puede_trabajar"] is True
    assert del_miembro["responsable_nombre"] and del_miembro["tiene_clave_sol"] is True
    assert del_miembro["api_estado"] == "ok" and del_miembro["meses_leidos"] == 5
    del_admin = client.get(f"/sire/empresas/{emp}/resumen?anio=2026", headers=ctx["headers_admin"]).json()
    assert del_admin["puede_editar_api"] is False and del_admin["puede_trabajar"] is True

    # Si la ultima lectura fallo, se ve que dijo SUNAT.
    for l in db_session.query(LiquidacionLectura).filter(LiquidacionLectura.estado == "pendiente"):
        l.estado, l.error = "error", "SUNAT no respondió"
    db_session.commit()
    r = client.get(f"/sire/empresas/{emp}/resumen?anio=2026", headers=ctx["headers_miembro"]).json()
    assert r["ultimo_error"]["error"] == "SUNAT no respondió" and r["en_curso"] is None
