"""
Solo SIRE (app/lectura_sire.py, 15/12/2026): una empresa con credenciales de la
API del SIRE que funcionan, pero sin la Liquidacion en vivo activada, lee solo el
SIRE (cada tarde y en la historia) y baja sus comprobantes; nada del 0621, del
Menu SOL ni de Aduanas, y sin calculo. Datos ficticios.
"""
from datetime import date, datetime, timezone

from sqlalchemy.orm import sessionmaker

import app.jobs_liquidacion as jobs_liquidacion
from app.cpe import rucs_con_comprobantes
from app.models import Empresa, LiquidacionCalculo, LiquidacionComprobante, LiquidacionEmpresa, LiquidacionLectura
from tests.test_comprobantes_vigentes import _comprobante
from tests.test_datos_por_ruc import _validar
from tests.test_liquidacion_lecturas import _preparar_empresa
from tests.test_rbac_miembro import _crear_empresa, _registrar


def _solo_sire(db_session, empresa_id):
    db_session.add(LiquidacionEmpresa(
        empresa_id=empresa_id, activa=False, api_client_id="cliente-solo-sire", api_secret_cifrado=b"x",
        api_dek_cifrada=b"x", api_estado="ok",
    ))
    db_session.commit()


def _capturar(monkeypatch, db_session):
    monkeypatch.setattr(jobs_liquidacion, "SessionLocal", sessionmaker(bind=db_session.get_bind(), autoflush=False))
    encoladas = []
    monkeypatch.setattr(jobs_liquidacion, "encolar_lecturas", lambda lecturas, espera=None: encoladas.append((
        lecturas[0].empresa_id, espera.total_seconds() if espera else 0,
        {l.fuente: (l.periodo_desde, l.periodo_hasta) for l in lecturas},
    )))
    return encoladas


def _terminar(db_session):
    for l in db_session.query(LiquidacionLectura).filter(LiquidacionLectura.estado == "pendiente"):
        l.estado, l.finalizado_en = "completado", datetime.now(timezone.utc)
    db_session.commit()


def test_solo_sire_se_lee_cada_tarde_y_en_la_historia(client, db_session, monkeypatch):
    ctx = _preparar_empresa(client, db_session)  # liquidacion activada y con API
    emp, otra = ctx["empresa_asignada_id"], ctx["empresa_ajena_id"]
    db_session.get(LiquidacionEmpresa, emp).api_estado = "ok"
    client.patch(f"/empresas/{otra}", json={"activo": True}, headers=ctx["headers_admin"])
    _solo_sire(db_session, otra)
    encoladas = _capturar(monkeypatch, db_session)

    # Hasta el dia 20: el mes en curso y el anterior, en un solo trabajo. La activada no entra (va de madrugada).
    r = jobs_liquidacion.encolar_sire_solo(date(2026, 12, 9))
    assert (r["empresas"], r["minutos"]) == (1, 6)
    assert encoladas == [(otra, 0, {"sire": ("2026-11", "2026-12")})]
    # Con su lectura pendiente no se le encola otra.
    assert jobs_liquidacion.encolar_sire_solo(date(2026, 12, 9))["candidatas"] == 0
    _terminar(db_session)

    # Despues del dia 20, solo el mes en curso.
    encoladas.clear()
    jobs_liquidacion.encolar_sire_solo(date(2026, 12, 21))
    assert encoladas == [(otra, 0, {"sire": ("2026-12", "2026-12")})]
    _terminar(db_session)

    # Lo que no entra en el tiempo de la tarde queda para la siguiente.
    monkeypatch.setattr(jobs_liquidacion, "MINUTOS_SIRE_SOLO", 3)
    assert jobs_liquidacion.encolar_sire_solo(date(2026, 12, 9))["empresas"] == 0
    monkeypatch.setattr(jobs_liquidacion, "MINUTOS_SIRE_SOLO", 170)

    # La lectura de madrugada sigue siendo solo de las activadas.
    encoladas.clear()
    r = jobs_liquidacion.encolar_liquidacion_automatica(date(2026, 12, 9))
    assert {e for e, _, _ in encoladas} == {emp}
    _terminar(db_session)

    # La historia del SIRE (12 meses para Comprobantes) incluye a las de solo SIRE.
    encoladas.clear()
    jobs_liquidacion.encolar_historia_sire(date(2026, 12, 9))
    assert otra in {e for e, _, _ in encoladas}
    assert all(set(f) == {"sire"} for _, _, f in encoladas)

    # Con credenciales que fallan ya no se lee.
    _terminar(db_session)
    db_session.get(LiquidacionEmpresa, otra).api_estado = "error"
    db_session.commit()
    assert jobs_liquidacion.encolar_sire_solo(date(2026, 12, 9))["candidatas"] == 0


def test_otro_estudio_de_solo_sire_recibe_solo_el_sire(client, db_session, monkeypatch):
    ctx = _preparar_empresa(client, db_session)  # estudio A: liquidacion activada y con API
    a = ctx["empresa_asignada_id"]
    ruc = db_session.get(Empresa, a).ruc
    db_session.get(LiquidacionEmpresa, a).api_estado = "ok"
    hb = {"Authorization": f"Bearer {_registrar(client, 'b@example.com', 'Estudio B')}"}
    b = _crear_empresa(client, hb, ruc)
    _solo_sire(db_session, b)
    _validar(db_session, a, b)

    monkeypatch.setattr(jobs_liquidacion, "SessionLocal", sessionmaker(bind=db_session.get_bind(), autoflush=False))
    monkeypatch.setattr(jobs_liquidacion, "_esperar_turno_sire", lambda: None)
    monkeypatch.setattr(jobs_liquidacion, "obtener_token", lambda *args: "token")
    monkeypatch.setattr(jobs_liquidacion, "estados_periodos", lambda token, libro: {})
    monkeypatch.setattr(jobs_liquidacion, "leer_percepciones_importacion", lambda ruc, desde, hasta: [])
    monkeypatch.setattr(jobs_liquidacion, "descargar_propuesta", lambda token, libro, periodo, ticket=None: [
        _comprobante(f"{libro}-{periodo}", periodo, "p", libro=libro, numero="1")
    ])
    lecturas = jobs_liquidacion.crear_lecturas(
        db_session, a, None, "2026-10", ["sire", "aduanas"], rangos={"sire": ("2026-10", "2026-10"), "aduanas": ("2026-10", "2026-10")},
    )
    db_session.commit()
    jobs_liquidacion.ejecutar_lecturas_liquidacion([l.id for l in lecturas])
    db_session.expire_all()

    assert db_session.query(LiquidacionComprobante).filter(LiquidacionComprobante.empresa_id == b).count() == 2
    copiadas = db_session.query(LiquidacionLectura).filter(LiquidacionLectura.empresa_id == b).all()
    assert [(l.fuente, l.compartida) for l in copiadas] == [("sire", True)]
    assert db_session.query(LiquidacionCalculo).filter(LiquidacionCalculo.empresa_id == b).count() == 0

    # Sus comprobantes de pago se bajan aunque ningun estudio tenga la liquidacion activada.
    db_session.get(LiquidacionEmpresa, a).activa = False
    db_session.commit()
    assert rucs_con_comprobantes(db_session, "2026-01") == [ruc]
    db_session.get(LiquidacionEmpresa, b).api_estado = "error"
    db_session.get(LiquidacionEmpresa, a).api_estado = "error"
    db_session.commit()
    assert rucs_con_comprobantes(db_session, "2026-01") == []
