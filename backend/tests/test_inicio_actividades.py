"""
Fecha de inicio de actividades (Ficha RUC): se lee en la misma pasada que el
estado del contribuyente y ninguna lectura pide a SUNAT meses anteriores
(app/inicio_actividades.py). Datos ficticios; nunca se llama a SUNAT.
"""
from datetime import date, datetime, timezone

from sqlalchemy.orm import sessionmaker

import app.gre as gre
import app.jobs as jobs
import app.jobs_liquidacion as jobs_liquidacion
from app import inicio_actividades
from app.models import Empresa, LiquidacionLectura
from ficha_ruc_texto import fecha_inicio_actividades


def test_fecha_de_la_ficha_ruc():
    # Asi sale en la Ficha RUC (PDF real, 26/09/2026): etiqueta y valor seguidos.
    pdf = ("Tipo de Contribuyente SOCIEDAD ANONIMA CERRADA SIMPLIFICA Fecha de Inscripción 19/01/2021 "
           "Fecha de Inicio de Actividades 01/01/2021 Estado del Contribuyente ACTIVO")
    assert fecha_inicio_actividades(pdf) == "01/01/2021"
    # En el iframe del Menu SOL la celda del valor puede venir en otra linea y con ":".
    assert fecha_inicio_actividades("Fecha de Inicio de Actividades:\n  15/03/2024\nEstado") == "15/03/2024"
    assert fecha_inicio_actividades("FECHA DE INICIO DE ACTIVIDADES : 02/12/2019") == "02/12/2019"
    # Sin la etiqueta, celda vacia (no se toma la fecha de otra etiqueta) o fecha imposible: None.
    assert fecha_inicio_actividades("Fecha de Inscripción 19/01/2021") is None
    assert fecha_inicio_actividades(
        "Fecha de Inicio de Actividades -\nEstado del Contribuyente ACTIVO\nFecha de Baja 31/12/2025") is None
    assert fecha_inicio_actividades("Fecha de Inicio de Actividades 45/13/2021") is None
    assert fecha_inicio_actividades(None) is None


def test_reglas_de_meses():
    e = Empresa(ruc="20111111111", razon_social="X", fecha_inicio_actividades=date(2024, 5, 17))
    sin = Empresa(ruc="20111111111", razon_social="X")
    assert inicio_actividades.periodo_inicio(e) == "2024-05"
    assert inicio_actividades.desde_periodo(e, "2020-01") == "2024-05"
    assert inicio_actividades.desde_periodo(e, "2025-12") == "2025-12"
    assert inicio_actividades.desde_aaaamm(e, "202001") == "202405"
    assert inicio_actividades.desde_fecha(e, date(2022, 1, 1)) == date(2024, 5, 1)
    # Sin fecha conocida: como antes.
    assert inicio_actividades.desde_periodo(sin, "2020-01") == "2020-01"
    assert inicio_actividades.desde_aaaamm(sin, "202001") == "202001"
    assert inicio_actividades.desde_fecha(None, date(2022, 1, 1)) == date(2022, 1, 1)


def test_el_robot_guarda_la_fecha(client, db_session):
    from tests.test_rbac_miembro import _armar_tenant_con_miembro

    ctx = _armar_tenant_con_miembro(client, db_session)
    empresa = db_session.get(Empresa, ctx["empresa_asignada_id"])
    jobs._actualizar_contribuyente(db_session, empresa, {"estado_contribuyente": "ACTIVO",
                                                         "fecha_inicio_actividades": "01/01/2021"})
    assert empresa.fecha_inicio_actividades == date(2021, 1, 1)
    # Si esta vez no se leyo (o vino mal), se queda la que habia.
    jobs._actualizar_contribuyente(db_session, empresa, {"fecha_inicio_actividades": None})
    jobs._actualizar_contribuyente(db_session, empresa, {"fecha_inicio_actividades": "31/02/2021"})
    assert empresa.fecha_inicio_actividades == date(2021, 1, 1)
    db_session.commit()
    assert client.get(f"/empresas/{empresa.id}", headers=ctx["headers_admin"]).json()["fecha_inicio_actividades"] == "2021-01-01"


def test_liquidacion_y_sire_no_leen_antes_del_inicio(client, db_session, monkeypatch):
    from tests.test_liquidacion_lecturas import _preparar_empresa

    ctx = _preparar_empresa(client, db_session)
    emp = ctx["empresa_asignada_id"]
    db_session.get(Empresa, emp).fecha_inicio_actividades = date(2026, 6, 10)
    db_session.commit()

    # El rango de cada fuente empieza en el mes de inicio; una que queda entera antes no se crea.
    lecturas = jobs_liquidacion.crear_lecturas(
        db_session, emp, None, "2026-11", ["declaraciones", "sire"],
        rangos={"declaraciones": ("2025-10", "2026-11"), "sire": ("2026-01", "2026-03")},
    )
    assert [(l.fuente, l.periodo_desde, l.periodo_hasta) for l in lecturas] == [("declaraciones", "2026-06", "2026-11")]

    # Historia del SIRE: solo los meses desde junio (diciembre 2026: de 2025-12 a 2026-11).
    monkeypatch.setattr(jobs_liquidacion, "SessionLocal", sessionmaker(bind=db_session.get_bind(), autoflush=False))
    encoladas = []
    monkeypatch.setattr(jobs_liquidacion, "encolar_lecturas", lambda lecturas, espera=None: encoladas.extend(
        (l.periodo_desde, l.periodo_hasta) for l in lecturas))
    db_session.query(LiquidacionLectura).delete()
    db_session.commit()
    r = jobs_liquidacion.encolar_historia_sire(date(2026, 12, 9))
    assert r["faltan_meses"] == 6 and encoladas == [("2026-09", "2026-11")]


def test_guias_desde_el_inicio(client, db_session):
    from tests.test_cpe import RUC, _empresa

    a, _ = _empresa(client, db_session)
    db_session.get(Empresa, a).fecha_inicio_actividades = date(2026, 10, 3)
    db_session.commit()
    assert inicio_actividades.inicio_del_ruc(db_session, RUC) == date(2026, 10, 3)
    gre.anotar_listas(db_session, [RUC], hoy=date(2026, 12, 9))
    assert sorted(p for _, p in gre.listas_marcadas(RUC)) == ["2026-10", "2026-11", "2026-12"]
