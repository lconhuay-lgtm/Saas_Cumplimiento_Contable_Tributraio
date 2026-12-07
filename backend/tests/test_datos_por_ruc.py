"""
Datos por RUC (Fase 0 del modulo Comprobantes de pago, app/datos_por_ruc.py):
la misma empresa en dos estudios se lee una sola vez de SUNAT y la lectura se
copia al otro, solo si las dos claves SOL entraron bien. Datos ficticios.
"""
from datetime import date, datetime, timezone

from sqlalchemy.orm import sessionmaker

import adapter
import app.jobs as jobs
import app.jobs_liquidacion as jobs_liquidacion
import app.scheduler_job as scheduler_job
from app import cumplimiento
from app.cumplimiento import _cubre
from app.datos_por_ruc import hermanas, registrar_ingreso
from app.models import (
    ConsultaDeudasJob, ConsultaJob, ConsultaSireJob, Empresa, LiquidacionComprobante, LiquidacionEmpresa,
    LiquidacionEvento, LiquidacionLectura, MensajeBuzon, SireEstadoPeriodo, Tenant, Usuario,
)
from app.queue_conn import cola_consultas
from tests.test_comprobantes_vigentes import _comprobante
from tests.test_liquidacion_lecturas import _preparar_empresa
from tests.test_rbac_miembro import _crear_empresa, _registrar

RUC = "20494056934"
FECHA = "01/12/2026 10:00:00"
ASUNTO = "Resolucion de multa"


def _validar(db_session, *ids):
    for eid in ids:
        db_session.get(Empresa, eid).clave_sol_validada_en = datetime.now(timezone.utc)
    db_session.commit()


def _dos_estudios(client, db_session, validadas=True, ruc=RUC):
    ha = {"Authorization": f"Bearer {_registrar(client, 'a@example.com', 'Estudio A')}"}
    hb = {"Authorization": f"Bearer {_registrar(client, 'b@example.com', 'Estudio B')}"}
    a, b = _crear_empresa(client, ha, ruc), _crear_empresa(client, hb, ruc)
    if validadas:
        _validar(db_session, a, b)
    return a, b, ha, hb


def _worker(monkeypatch, db_session):
    monkeypatch.setattr(jobs, "SessionLocal", sessionmaker(bind=db_session.get_bind(), autoflush=False))
    monkeypatch.setattr(jobs, "adquirir_slot_global", lambda *a, **k: "turno")
    monkeypatch.setattr(jobs, "liberar_slot_global", lambda turno: None)
    monkeypatch.setattr(jobs, "limite_mensajes_por_consulta", lambda: 50)


def test_solo_comparten_las_claves_validadas(client, db_session):
    a, b, ha, hb = _dos_estudios(client, db_session, validadas=False)
    A, B = db_session.get(Empresa, a), db_session.get(Empresa, b)
    assert hermanas(db_session, A) == []
    registrar_ingreso(A, {"ok": True})
    db_session.commit()
    assert hermanas(db_session, A) == []  # la clave del otro estudio todavia no entro
    registrar_ingreso(B, {"ok": True})
    db_session.commit()
    assert [e.id for e in hermanas(db_session, A)] == [b]

    # SUNAT rechaza la clave: deja de compartir. Una falla cualquiera no cambia nada.
    registrar_ingreso(B, {"ok": False, "error": "SUNAT lento"})
    assert B.clave_sol_validada_en is not None
    registrar_ingreso(B, {"ok": False, "credenciales_rechazadas": True})
    assert B.clave_sol_validada_en is None
    registrar_ingreso(B, {"ok": True})
    db_session.commit()

    # Cambiar la clave la deja sin validar hasta que entre.
    r = client.patch(f"/empresas/{b}/credenciales", json={"usuario_sol": "OTRO", "clave_sol": "nueva"}, headers=hb)
    assert r.status_code == 200, r.text
    db_session.expire_all()
    assert db_session.get(Empresa, b).clave_sol_validada_en is None
    assert hermanas(db_session, db_session.get(Empresa, a)) == []

    # Un estudio inactivo no recibe nada.
    _validar(db_session, b)
    db_session.get(Tenant, db_session.get(Empresa, b).tenant_id).activo = False
    db_session.commit()
    assert hermanas(db_session, db_session.get(Empresa, a)) == []


def test_un_solo_robot_por_ruc(client, db_session, monkeypatch):
    a, b, ha, hb = _dos_estudios(client, db_session)
    sola = _crear_empresa(client, ha, "20600759893")
    encolados = []
    monkeypatch.setattr(cola_consultas, "enqueue_in", lambda espera, funcion, job_id, **kw: encolados.append(job_id))

    empresas = db_session.query(Empresa).order_by(Empresa.creado_en).all()
    r = cumplimiento.encolar_lecturas(db_session, empresas, ConsultaDeudasJob, jobs.ejecutar_consulta_deudas)
    assert (r["empresas_encoladas"], r["cubiertas_por_otro_estudio"]) == (2, 1)
    assert {j.empresa_id for j in db_session.query(ConsultaDeudasJob)} == {a, sola}

    # Detracciones: solo cubre si las fechas y cuentas de la otra estan dentro.
    amplia = {"modo": "semanal", "fecha_desde": date(2026, 10, 1), "fecha_hasta": date(2026, 12, 5), "tipos_cuenta": "1,2,3"}
    corta = {"modo": "semanal", "fecha_desde": date(2026, 11, 20), "fecha_hasta": date(2026, 12, 5), "tipos_cuenta": "1"}
    assert _cubre(amplia, corta) and not _cubre(corta, amplia)
    assert not _cubre(amplia, {**corta, "modo": "carga_inicial"})

    # Chequeo del buzon: las mismas reglas.
    monkeypatch.setattr(scheduler_job, "SessionLocal", sessionmaker(bind=db_session.get_bind(), autoflush=False))
    r = scheduler_job.encolar_chequeo_nocturno(espaciado_seg=1)
    assert (r["empresas_encoladas"], r["cubiertas_por_otro_estudio"]) == (2, 1)


def test_clave_rechazada_queda_en_pausa_para_los_robots_programados(client, db_session, monkeypatch):
    from datetime import timedelta

    from app.datos_por_ruc import DIAS_PAUSA_CLAVE_RECHAZADA, clave_en_pausa

    a, b, ha, hb = _dos_estudios(client, db_session, validadas=False)
    otra = _crear_empresa(client, ha, "20600759893")
    A, B = db_session.get(Empresa, a), db_session.get(Empresa, b)
    registrar_ingreso(A, {"ok": False, "credenciales_rechazadas": True})
    registrar_ingreso(B, {"ok": False, "error": "SUNAT lento"})  # una falla cualquiera no pausa
    db_session.commit()
    assert clave_en_pausa(A) and not clave_en_pausa(B)
    despues = A.clave_sol_rechazada_en + timedelta(days=DIAS_PAUSA_CLAVE_RECHAZADA, minutes=1)
    assert not clave_en_pausa(A, despues)  # a la semana se prueba otra vez

    encolados = []
    monkeypatch.setattr(cola_consultas, "enqueue_in", lambda espera, funcion, job_id, **kw: encolados.append(job_id))
    monkeypatch.setattr(scheduler_job, "SessionLocal", sessionmaker(bind=db_session.get_bind(), autoflush=False))
    r = scheduler_job.encolar_chequeo_nocturno(espaciado_seg=1)
    assert (r["empresas_encoladas"], r["en_pausa_clave_rechazada"]) == (2, 1)
    assert a not in {j.empresa_id for j in db_session.query(ConsultaJob).filter_by(origen="masiva")}
    # Lecturas programadas: se salta; pedidas por una persona, se hacen igual.
    empresas = db_session.query(Empresa).order_by(Empresa.creado_en).all()
    r = cumplimiento.encolar_lecturas(db_session, empresas, ConsultaDeudasJob, jobs.ejecutar_consulta_deudas)
    assert {j.empresa_id for j in db_session.query(ConsultaDeudasJob)} == {b, otra}
    usuario = db_session.query(Usuario).filter_by(email="a@example.com").one()
    cumplimiento.encolar_lecturas(db_session, [A], ConsultaSireJob, jobs.ejecutar_consulta_sire, solicitado_por=usuario.id)
    assert db_session.query(ConsultaSireJob).filter_by(empresa_id=a).count() == 1

    # Entrar bien o cambiar la clave la saca de la pausa.
    registrar_ingreso(A, {"ok": True})
    assert A.clave_sol_rechazada_en is None
    registrar_ingreso(B, {"ok": False, "credenciales_rechazadas": True})
    db_session.commit()
    r = client.patch(f"/empresas/{b}/credenciales", json={"usuario_sol": "OTRO", "clave_sol": "nueva"}, headers=hb)
    assert r.status_code == 200, r.text
    db_session.expire_all()
    assert db_session.get(Empresa, b).clave_sol_rechazada_en is None


def test_buzon_se_lee_una_vez_y_se_copia(client, db_session, monkeypatch):
    a, b, ha, hb = _dos_estudios(client, db_session)
    _worker(monkeypatch, db_session)
    monkeypatch.setattr(jobs, "guardar_documento", lambda ruta, eid, mid: f"documentos/{eid}/{mid}.pdf")
    avisos = []
    monkeypatch.setattr(jobs, "_notificar_mensajes_nuevos", lambda db, empresa, info: avisos.append((empresa.id, len(info))))
    mid = jobs._mensaje_id(FECHA, ASUNTO)
    monkeypatch.setattr(adapter, "consultar_buzon", lambda **kw: {
        "ok": True, "error": None, "razon_social_sunat": "MISKY SONKO S.A.C.", "condicion_domicilio": "Habido",
        "mensajes": [{"fecha": FECHA, "asunto": ASUNTO}], "documentos": {mid: "/descargas/x.pdf"},
        "mensajes_bandeja": [{"id_sunat": "999", "fecha": "02/12/2026 09:00:00", "asunto": "Aviso", "leido": True,
                              "contenido_texto": "Texto del aviso"}],
    })
    job = ConsultaJob(empresa_id=a, estado="pendiente", origen="masiva")
    db_session.add(job)
    db_session.commit()
    jobs.ejecutar_consulta_buzon(job.id)
    db_session.expire_all()

    propios = {m.mensaje_externo_id: m for m in db_session.query(MensajeBuzon).filter(MensajeBuzon.empresa_id == a)}
    copiados = {m.mensaje_externo_id: m for m in db_session.query(MensajeBuzon).filter(MensajeBuzon.empresa_id == b)}
    assert set(copiados) == set(propios) == {mid, "bm-999"}
    # El PDF no se copia: la misma referencia. "Leido" es de cada estudio.
    assert copiados[mid].documento_ref == propios[mid].documento_ref == f"documentos/{a}/{mid}.pdf"
    assert (copiados[mid].leido, copiados["bm-999"].leido, copiados["bm-999"].contenido_texto) == (False, True, "Texto del aviso")
    espejo = db_session.query(ConsultaJob).filter(ConsultaJob.empresa_id == b, ConsultaJob.compartida.is_(True)).one()
    assert (espejo.estado, espejo.origen, espejo.mensajes_nuevos) == ("completado", "masiva", 2)
    assert db_session.get(Empresa, b).razon_social == "MISKY SONKO S.A.C."
    assert db_session.get(Empresa, b).ultima_consulta_en is not None
    assert sorted(avisos) == sorted([(a, 2), (b, 2)])

    # Otra vuelta sin novedades: nada nuevo que copiar ni avisar.
    job2 = ConsultaJob(empresa_id=a, estado="pendiente", origen="masiva")
    db_session.add(job2)
    db_session.commit()
    jobs.ejecutar_consulta_buzon(job2.id)
    db_session.expire_all()
    assert db_session.query(MensajeBuzon).filter(MensajeBuzon.empresa_id == b).count() == 2
    assert len(avisos) == 2


def test_si_falla_la_consulta_masiva_el_otro_estudio_se_consulta_solo(client, db_session, monkeypatch):
    a, b, ha, hb = _dos_estudios(client, db_session)
    _worker(monkeypatch, db_session)
    monkeypatch.setattr(jobs.time, "sleep", lambda s: None)
    monkeypatch.setattr(adapter, "consultar_buzon", lambda **kw: {"ok": False, "error": "SUNAT no responde"})
    encolados = []
    monkeypatch.setattr(cola_consultas, "enqueue", lambda funcion, job_id, **kw: encolados.append(job_id))
    job = ConsultaJob(empresa_id=a, estado="pendiente", origen="masiva")
    db_session.add(job)
    db_session.commit()
    jobs.ejecutar_consulta_buzon(job.id)
    db_session.expire_all()
    (relevo,) = db_session.query(ConsultaJob).filter(ConsultaJob.empresa_id == b, ConsultaJob.origen == "relevo").all()
    assert encolados == [relevo.id]
    assert db_session.get(Empresa, a).clave_sol_validada_en is not None  # una falla cualquiera no la invalida


def test_sire_se_copia_al_otro_estudio(client, db_session, monkeypatch):
    a, b, ha, hb = _dos_estudios(client, db_session)
    _worker(monkeypatch, db_session)
    monkeypatch.setattr(adapter, "consultar_estado_sire", lambda **kw: {"ok": True, "error": None, "libros": {
        "RVIE": [{"periodo": "2026-10", "cod_estado": "01", "des_estado": "Presentado"}],
        "RCE": [{"periodo": "2026-10", "cod_estado": "03", "des_estado": "No presentado"}],
    }})
    job = ConsultaSireJob(empresa_id=a, estado="pendiente")
    db_session.add(job)
    db_session.commit()
    jobs.ejecutar_consulta_sire(job.id)
    db_session.expire_all()
    copiados = {(e.libro, e.presentado) for e in db_session.query(SireEstadoPeriodo).filter(SireEstadoPeriodo.empresa_id == b)}
    assert copiados == {("RVIE", True), ("RCE", False)}
    espejo = db_session.query(ConsultaSireJob).filter(ConsultaSireJob.empresa_id == b).one()
    assert (espejo.compartida, espejo.estado, espejo.periodos_actualizados) == (True, "completado", 2)

    # Sin la clave del otro estudio validada no se copia nada.
    db_session.get(Empresa, b).clave_sol_validada_en = None
    db_session.commit()
    job2 = ConsultaSireJob(empresa_id=a, estado="pendiente")
    db_session.add(job2)
    db_session.commit()
    jobs.ejecutar_consulta_sire(job2.id)
    assert db_session.query(ConsultaSireJob).filter(ConsultaSireJob.empresa_id == b).count() == 1


def test_liquidacion_se_activa_directamente_con_los_datos_del_otro_estudio(client, db_session, monkeypatch):
    ctx = _preparar_empresa(client, db_session)  # estudio A: empresa activada y con API del SIRE
    a = ctx["empresa_asignada_id"]
    ruc = db_session.get(Empresa, a).ruc
    hb = {"Authorization": f"Bearer {_registrar(client, 'b@example.com', 'Estudio B')}"}
    b = _crear_empresa(client, hb, ruc)
    admin_b = db_session.query(Usuario).filter(Usuario.email == "b@example.com").one()
    db_session.get(Empresa, b).asignado_a_usuario_id = admin_b.id
    db_session.get(LiquidacionEmpresa, a).api_estado = "ok"
    _validar(db_session, a, b)

    monkeypatch.setattr(jobs_liquidacion, "SessionLocal", sessionmaker(bind=db_session.get_bind(), autoflush=False))
    monkeypatch.setattr(jobs_liquidacion, "_esperar_turno_sire", lambda: None)
    monkeypatch.setattr(jobs_liquidacion, "obtener_token", lambda *args: "token")
    monkeypatch.setattr(jobs_liquidacion, "estados_periodos", lambda token, libro: {})
    lote = {"n": 1}
    monkeypatch.setattr(jobs_liquidacion, "descargar_propuesta", lambda token, libro, periodo, ticket=None: [
        _comprobante(f"{libro}-{periodo}-{i}", periodo, "p", libro=libro, numero=str(i)) for i in range(lote["n"])
    ])

    def _leer_sire_de_a():
        lecturas = jobs_liquidacion.crear_lecturas(db_session, a, None, "2026-10", ["sire"], rangos={"sire": ("2026-10", "2026-10")})
        db_session.commit()
        jobs_liquidacion.ejecutar_lecturas_liquidacion([l.id for l in lecturas])
        db_session.expire_all()

    def _item_b():
        return next(e for e in client.get("/liquidacion/empresas", headers=hb).json()["empresas"] if e["empresa_id"] == b)

    assert _item_b()["datos_en_otro_estudio"] is False  # A todavia no leyo nada
    _leer_sire_de_a()
    assert _item_b()["datos_en_otro_estudio"] is True

    # Al activarla se copia lo leido y sus lecturas; su SIRE se lee con la API del estudio A.
    r = client.post(f"/liquidacion/empresas/{b}/activar", json={"activa": True}, headers=hb)
    assert r.status_code == 200, r.text
    assert (r.json()["estado"], r.json()["api_compartida"], r.json()["datos_en_otro_estudio"]) == ("lista", True, False)
    C = LiquidacionComprobante
    assert db_session.query(C).filter(C.empresa_id == b).count() == 2  # ventas y compras
    assert db_session.query(LiquidacionLectura).filter(
        LiquidacionLectura.empresa_id == b, LiquidacionLectura.compartida.is_(True)).count() == 1
    assert db_session.query(LiquidacionEvento).filter(
        LiquidacionEvento.empresa_id == b, LiquidacionEvento.accion == "datos_compartidos").count() == 1

    # La siguiente lectura de A tambien le llega a B (ya activada).
    lote["n"] = 3
    _leer_sire_de_a()
    assert db_session.query(C).filter(C.empresa_id == b).count() == 6
    vista = client.get(f"/empresas/{b}/liquidacion/lecturas?periodo=2026-10", headers=hb).json()
    (sire,) = [l for l in vista["lecturas"] if l["fuente"] == "sire"]
    assert (sire["estado"], sire["compartida"]) == ("completado", True)
    assert vista["resumen"]["compras"]["cantidad"] == 3

    # Y la lectura de la madrugada va por un solo estudio (el que tiene API propia).
    monkeypatch.setattr(jobs_liquidacion, "encolar_lecturas", lambda lecturas, espera=None: None)
    r = jobs_liquidacion.encolar_liquidacion_automatica(date(2026, 11, 3))
    assert (r["empresas_encoladas"], r["cubiertas_por_otro_estudio"]) == (1, 1)
    assert r["detalle"][0].startswith(ruc)
    assert {l.empresa_id for l in db_session.query(LiquidacionLectura).filter(LiquidacionLectura.estado == "pendiente")} == {a}
