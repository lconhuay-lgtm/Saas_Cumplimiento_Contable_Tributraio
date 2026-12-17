"""
Modulo SIRE, fase D (app/versiones_sire.py): las dos versiones de cada mes
presentado (propuesta de SUNAT y lo registrado), los hallazgos H2 / H3 y el
historial de cambios despues de presentado. Datos ficticios.
"""
from datetime import date, datetime, timedelta, timezone

from sqlalchemy.orm import sessionmaker

import app.hallazgos_sire as hallazgos_sire
import app.jobs_liquidacion as jobs_liquidacion
import app.routers.liquidacion as liquidacion
from app.models import CpeComprobante, Empresa, LiquidacionComprobante, LiquidacionLectura, SireCambio, SireVersion
from app.sire_api import ErrorApiSire
from app.versiones_sire import meses_por_completar, propuesta_por_leer
from tests.test_comprobantes_vigentes import _comprobante
from tests.test_datos_por_ruc import _validar
from tests.test_liquidacion_lecturas import _preparar_empresa
from tests.test_rbac_miembro import _armar_tenant_con_miembro
from tests.test_registro_sire import RUC, _fila
from tests.test_solo_sire import _solo_sire


def _armar(client, db):
    ctx = _armar_tenant_con_miembro(client, db)
    emp = ctx["empresa_asignada_id"]
    _solo_sire(db, emp)
    _validar(db, emp)
    # Noviembre presentado. Ventas: V2 esta en la propuesta y no en el registro; F001-3 se agrego;
    # las boletas 10 a 20 se registraron en un rango y la propuesta trae la 15 suelta.
    _fila(db, emp, "V1", "2026-11", "preliminar", "RVIE", igv=180.0, numero="1", doc="20555555551")
    _fila(db, emp, "V1", "2026-11", "propuesta", "RVIE", igv=180.0, numero="1", doc="20555555551")
    _fila(db, emp, "V2", "2026-11", "propuesta", "RVIE", igv=90.0, numero="2", doc="20555555552", nombre="CLIENTE")
    _fila(db, emp, "V3", "2026-11", "preliminar", "RVIE", igv=36.0, numero="3", doc="20555555553")
    _fila(db, emp, "BR", "2026-11", "preliminar", "RVIE", igv=0.0, numero="10", doc="", tipo_comprobante="03",
          serie="B001", total=300.0, datos={"nro final (rango)": "20"})
    _fila(db, emp, "B15", "2026-11", "propuesta", "RVIE", igv=0.0, numero="15", doc="", tipo_comprobante="03",
          serie="B001", total=20.0)
    # Compras.
    _fila(db, emp, "C1", "2026-11", "preliminar", "RCE", igv=180.0, numero="10")
    _fila(db, emp, "C1P", "2026-11", "propuesta", "RCE", igv=180.0, numero="0000010")  # el mismo, con ceros y otro CAR
    _fila(db, emp, "C2", "2026-11", "propuesta", "RCE", igv=90.0, numero="20")  # sin anotar, en plazo: H3
    _fila(db, emp, "C4", "2026-11", "propuesta", "RCE", igv=54.0, numero="40")  # anotada en diciembre: no es hallazgo
    _fila(db, emp, "C4", "2026-12", "preliminar", "RCE", igv=54.0, numero="40")
    _fila(db, emp, "C5", "2026-11", "propuesta", "RCE", igv=100.0, numero="50")  # registrada con mas IGV
    _fila(db, emp, "C5", "2026-11", "preliminar", "RCE", igv=150.0, numero="50")
    _fila(db, emp, "C6", "2026-11", "preliminar", "RCE", igv=50.0, numero="60")  # agregada: SUNAT no la tiene
    _fila(db, emp, "LC", "2026-11", "preliminar", "RCE", igv=0.0, numero="61", tipo_comprobante="04", doc="10777777771")
    _fila(db, emp, "C7", "2026-11", "propuesta", "RCE", igv=72.0, numero="70")  # de baja en SUNAT: bien excluida
    db.add(CpeComprobante(ruc=RUC, rol="recibido", libro="RCE", ruc_emisor="20888888881", tipo="01", serie="F001",
                          numero="70", periodo="2026-11", estado_sunat="1", estado_consulta="ok"))
    # Enero: una compra emitida en noviembre de 2025 que nunca se anoto (plazo vencido en 11/2026).
    _fila(db, emp, "E1", "2026-01", "preliminar", "RCE", igv=18.0, numero="100")
    _fila(db, emp, "E1", "2026-01", "propuesta", "RCE", igv=18.0, numero="100")
    _fila(db, emp, "C3", "2026-01", "propuesta", "RCE", igv=45.0, numero="30", fecha_emision="2025-11-05")
    # Octubre presentado sin la propuesta leida todavia: no se compara.
    _fila(db, emp, "O1", "2026-10", "preliminar", "RCE", igv=18.0, numero="200")
    db.commit()
    return ctx, emp


def test_propuesta_vs_registrado_y_hallazgos(client, db_session, monkeypatch):
    monkeypatch.setattr(hallazgos_sire, "hoy_peru", lambda: date(2026, 12, 16))
    ctx, emp = _armar(client, db_session)
    h = ctx["headers_miembro"]

    r = client.get(f"/sire/empresas/{emp}/versiones?anio=2026", headers=h)
    assert r.status_code == 200, r.text
    meses = {(m["libro"], m["periodo"]): m for m in r.json()["meses"]}
    assert set(meses) == {("RCE", "2026-01"), ("RCE", "2026-10"), ("RVIE", "2026-11"), ("RCE", "2026-11"), ("RCE", "2026-12")}
    assert meses[("RCE", "2026-10")]["comparable"] is False
    assert meses[("RCE", "2026-12")]["comparable"] is False
    ventas = meses[("RVIE", "2026-11")]
    assert (ventas["excluidos"]["cantidad"], ventas["agregados"]["cantidad"], ventas["distintos"]) == (1, 1, 0)
    compras = meses[("RCE", "2026-11")]
    assert (compras["excluidos"]["cantidad"], compras["en_otro_mes"], compras["distintos"], compras["agregados"]["cantidad"]) == (2, 1, 1, 1)
    assert compras["propuesta"]["cantidad"] == 5 and compras["registrado"]["cantidad"] == 4

    lista = client.get(f"/sire/empresas/{emp}/hallazgos?anio=2026", headers=h).json()["hallazgos"]
    h2 = {(x["car"], x["detalle"]["motivo"]): x for x in lista if x["tipo"] == "H2"}
    assert set(h2) == {("V2", "excluido"), ("V3", "agregado"), ("C5", "distinto"), ("C6", "agregado"), ("C3", "plazo_vencido")}
    assert (h2[("V2", "excluido")]["gravedad"], h2[("V2", "excluido")]["monto"]) == ("alta", 90.0)
    assert h2[("V3", "agregado")]["gravedad"] == "baja"
    assert (h2[("C5", "distinto")]["gravedad"], h2[("C5", "distinto")]["monto"]) == ("media", 50.0)
    assert h2[("C5", "distinto")]["detalle"]["propuesta"]["igv"] == 100.0
    assert h2[("C6", "agregado")]["gravedad"] == "media"
    assert h2[("C3", "plazo_vencido")]["gravedad"] == "baja"
    (h3,) = [x for x in lista if x["tipo"] == "H3"]
    assert (h3["car"], h3["gravedad"], h3["monto"]) == ("C2", "media", 90.0)
    assert h3["detalle"]["ultimo_periodo"] == "2027-11" and h3["detalle"]["meses_restantes"] == 11
    assert "11/2027" in h3["descripcion"]

    # Ya cerca del plazo: gravedad alta. Anotada despues (otro mes): el hallazgo se resuelve solo.
    monkeypatch.setattr(hallazgos_sire, "hoy_peru", lambda: date(2027, 9, 1))
    hallazgos_sire.recalcular(db_session, db_session.get(hallazgos_sire.Empresa, emp), 2026)
    assert db_session.query(hallazgos_sire.SireHallazgo).filter_by(empresa_id=emp, tipo="H3").one().gravedad == "alta"
    _fila(db_session, emp, "C2", "2026-12", "preliminar", "RCE", igv=90.0, numero="20")
    db_session.commit()
    hallazgos_sire.recalcular(db_session, db_session.get(hallazgos_sire.Empresa, emp), 2026)
    assert db_session.query(hallazgos_sire.SireHallazgo).filter_by(empresa_id=emp, tipo="H3").one().vigente is False


def test_lectura_guarda_las_dos_versiones_y_el_historial(client, db_session, monkeypatch):
    ctx = _preparar_empresa(client, db_session)
    emp, h = ctx["empresa_asignada_id"], ctx["headers_miembro"]
    # Empezo en octubre: la historia no tiene meses que faltan, solo el presentado por completar.
    db_session.get(Empresa, emp).fecha_inicio_actividades = date(2026, 10, 1)
    db_session.commit()
    monkeypatch.setattr(jobs_liquidacion, "SessionLocal", sessionmaker(bind=db_session.get_bind(), autoflush=False))
    monkeypatch.setattr(jobs_liquidacion, "_esperar_turno_sire", lambda: None)
    monkeypatch.setattr(jobs_liquidacion, "obtener_token", lambda *a: "token")
    monkeypatch.setattr(jobs_liquidacion, "hoy_peru", lambda: date(2026, 11, 3))
    monkeypatch.setattr(liquidacion, "hoy_peru", lambda: date(2026, 11, 3))
    monkeypatch.setattr(jobs_liquidacion, "estados_periodos", lambda token, libro: {"2026-10": "Presentado"})
    pedidos, preliminar, propuesta = [], {}, {"falla": False}

    def _propuesta(token, libro, periodo, ticket=None):
        pedidos.append(("propuesta", libro))
        if propuesta["falla"]:
            raise ErrorApiSire("SUNAT no respondió", reintentable=True)
        return [_comprobante(f"{libro}-1", periodo, "p", libro=libro), _comprobante(f"{libro}-2", periodo, "p", libro=libro, numero="2")]

    def _preliminar(token, libro, periodo, ticket=None):
        pedidos.append(("preliminar", libro))
        return [_comprobante(f"{libro}-{car}", periodo, "x", libro=libro, numero=car, igv=igv) for car, igv in preliminar.items()]

    monkeypatch.setattr(jobs_liquidacion, "descargar_propuesta", _propuesta)
    monkeypatch.setattr(jobs_liquidacion, "descargar_preliminar", _preliminar)

    def leer():
        pedidos.clear()
        lecturas = jobs_liquidacion.crear_lecturas(db_session, emp, None, "2026-10", ["sire"], rangos={"sire": ("2026-10", "2026-10")})
        db_session.commit()
        jobs_liquidacion.ejecutar_lecturas_liquidacion([l.id for l in lecturas])
        db_session.expire_all()
        return db_session.get(LiquidacionLectura, lecturas[0].id)

    # Primera lectura del mes presentado: el preliminar y tambien la propuesta. No hay cambios (es la base).
    preliminar.update({"1": 18.0, "3": 36.0})
    assert leer().estado == "completado"
    assert pedidos == [("preliminar", "RVIE"), ("propuesta", "RVIE"), ("preliminar", "RCE"), ("propuesta", "RCE")]
    C = LiquidacionComprobante
    assert db_session.query(C).filter(C.empresa_id == emp, C.fuente == "propuesta").count() == 4
    assert db_session.query(SireVersion).filter_by(empresa_id=emp).count() == 4
    assert db_session.query(SireCambio).count() == 0
    assert propuesta_por_leer(db_session, emp, "RCE", "2026-10") is False

    # La empresa rectifica: cambia el IGV de 1, quita 3 y agrega 4. La propuesta es reciente: no se pide.
    preliminar.clear()
    preliminar.update({"1": 27.0, "4": 9.0})
    assert leer().estado == "completado"
    assert pedidos == [("preliminar", "RVIE"), ("preliminar", "RCE")]
    cambios = {(c.libro, c.numero, c.cambio) for c in db_session.query(SireCambio)}
    assert cambios == {(libro, n, cambio) for libro in ("RVIE", "RCE")
                       for n, cambio in (("1", "modificado"), ("3", "quitado"), ("4", "agregado"))}
    mod = db_session.query(SireCambio).filter_by(libro="RCE", cambio="modificado").one()
    assert (mod.antes["igv"], mod.despues["igv"], mod.fuente) == (18.0, 27.0, "preliminar")

    vista = client.get(f"/sire/empresas/{emp}/versiones?anio=2026", headers=h).json()
    assert vista["cambios_total"] == 6 and {c["cambio"] for c in vista["cambios"]} == {"modificado", "quitado", "agregado"}

    # Pasado el plazo la propuesta se vuelve a pedir; si SUNAT no la da, se anota y la lectura sigue.
    vieja = datetime.now(timezone.utc) - timedelta(days=31)
    for v in db_session.query(SireVersion).filter_by(fuente="propuesta"):
        v.leido_en = vieja
    db_session.commit()
    assert meses_por_completar(db_session, emp, "2026-01", "2026-11") == ["2026-10"]
    propuesta["falla"] = True
    assert leer().estado == "completado"
    assert pedidos == [("preliminar", "RVIE"), ("propuesta", "RVIE"), ("preliminar", "RCE"), ("propuesta", "RCE")]
    v = db_session.query(SireVersion).filter_by(fuente="propuesta", libro="RCE").one()
    assert v.error == "SUNAT no respondió" and v.comprobantes is None
    assert db_session.query(C).filter(C.empresa_id == emp, C.fuente == "propuesta").count() == 4  # se conserva
    assert meses_por_completar(db_session, emp, "2026-01", "2026-11") == []

    # La historia de cada tarde completa los meses presentados con la propuesta vieja.
    for v in db_session.query(SireVersion).filter_by(fuente="propuesta"):
        v.leido_en = vieja
    db_session.commit()
    encoladas = []
    monkeypatch.setattr(jobs_liquidacion, "encolar_lecturas", lambda lecturas, espera=None: encoladas.append(
        [(l.fuente, l.periodo_desde, l.periodo_hasta) for l in lecturas]))
    r = jobs_liquidacion.encolar_historia_sire(date(2026, 11, 3))
    assert ("sire", "2026-10", "2026-10") in [x for e in encoladas for x in e]
    assert r["completados"] == 1


def test_no_lleva_sire(client, db_session):
    """Marcar una empresa que no lleva SIRE: sale del panel (solo con su filtro), no se lee y se puede deshacer."""
    from app.jobs_liquidacion import tiene_api_sire
    from app.models import ConsultaSireJob, LiquidacionEmpresa

    ctx = _armar_tenant_con_miembro(client, db_session)
    emp, h = ctx["empresa_asignada_id"], ctx["headers_miembro"]
    _solo_sire(db_session, emp)
    # El robot de Cumplimiento ya consulto y SUNAT no le lista periodos: se sugiere.
    db_session.add(ConsultaSireJob(empresa_id=emp, estado="completado"))
    db_session.commit()
    fila = next(f for f in client.get("/sire/panel?anio=2026", headers=h).json()["empresas"] if f["empresa_id"] == emp)
    assert fila["sugerir_sin_sire"] is True and fila["sin_sire"] is None

    url = f"/sire/empresas/{emp}/sin-sire"
    assert client.put(url, json={"sin_sire": True, "motivo": "RUS"}, headers=h).status_code == 422
    assert client.put(f"/sire/empresas/{ctx['empresa_ajena_id']}/sin-sire", json={"sin_sire": True, "motivo": "Nuevo RUS"},
                      headers=h).status_code == 404
    r = client.put(url, json={"sin_sire": True, "motivo": "Nuevo RUS"}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["sin_sire"]["motivo"] == "Nuevo RUS" and r.json()["sin_sire"]["por"]
    empresa = db_session.get(Empresa, emp)
    db_session.refresh(empresa)
    assert tiene_api_sire(db_session, empresa, db_session.get(LiquidacionEmpresa, emp)) is False
    fila = next(f for f in client.get("/sire/panel?anio=2026", headers=h).json()["empresas"] if f["empresa_id"] == emp)
    assert fila["sin_sire"]["motivo"] == "Nuevo RUS" and fila["sugerir_sin_sire"] is False
    resumen = client.get(f"/sire/empresas/{emp}/resumen?anio=2026", headers=h).json()
    assert resumen["sin_sire"]["motivo"] == "Nuevo RUS"
    assert client.post(f"/sire/empresas/{emp}/leer", headers=h).status_code == 409

    assert client.put(url, json={"sin_sire": False}, headers=h).json() == {"sin_sire": None}
    db_session.refresh(empresa)
    assert empresa.sin_sire_en is None and empresa.sin_sire_motivo is None


def test_importe_en_dolares(client, db_session):
    """Los montos del SIRE vienen en soles: el importe en dolares es total / tipo de cambio."""
    from app.moneda import importe_en_moneda

    assert importe_en_moneda("USD", 3700.0, 3.7) == 1000.0
    assert importe_en_moneda("PEN", 3700.0, 3.7) is None and importe_en_moneda("USD", 3700.0, None) is None
    ctx, emp = _armar(client, db_session)
    _fila(db_session, emp, "U1", "2026-11", "preliminar", "RCE", igv=564.41, numero="900", moneda="USD",
          total=3700.0, datos={"tipo cambio": "3.700"})
    db_session.commit()
    r = client.get(f"/sire/empresas/{emp}/registro?periodo=2026-11&libro=RCE", headers=ctx["headers_miembro"]).json()
    (u1,) = [f for f in r["filas"] if f["car"] == "U1"]
    assert (u1["total"], u1["tipo_cambio"], u1["total_moneda"]) == (3700.0, 3.7, 1000.0)


def test_sesion_se_renueva_mientras_se_usa(client, db_session):
    from app.security import JWT_SESION_MAXIMA_DIAS, crear_token, decodificar_token, token_renovado

    ctx = _armar_tenant_con_miembro(client, db_session)
    token = ctx["headers_miembro"]["Authorization"].split()[1]
    payload = decodificar_token(token)
    ahora = datetime.now(timezone.utc)
    # Recien emitido no se renueva; a la media hora si, y conserva el inicio de la sesion.
    assert token_renovado(token, ahora) is None
    nuevo = token_renovado(token, ahora + timedelta(minutes=31))
    assert nuevo and decodificar_token(nuevo)["ini"] == payload["ini"] and decodificar_token(nuevo)["sub"] == payload["sub"]
    # Pasado el maximo desde el login, ya no.
    assert token_renovado(token, ahora + timedelta(days=JWT_SESION_MAXIMA_DIAS, minutes=1)) is None
    # El token renovado vence a las 12 horas de uso, nunca despues del maximo.
    viejo = crear_token(payload["sub"], payload["tenant_id"], inicio=ahora - timedelta(days=JWT_SESION_MAXIMA_DIAS) + timedelta(hours=1))
    assert decodificar_token(viejo)["exp"] <= (ahora + timedelta(hours=1, seconds=5)).timestamp()
    # El backend lo manda en X-Token-Nuevo en una respuesta correcta.
    antiguo = crear_token(payload["sub"], payload["tenant_id"], inicio=ahora - timedelta(hours=2))
    import app.security as security
    from jose import jwt
    datos = decodificar_token(antiguo)
    datos["iat"] = int((ahora - timedelta(hours=1)).timestamp())
    antiguo = jwt.encode(datos, security.JWT_SECRET_KEY, algorithm=security.JWT_ALGORITHM)
    r = client.get("/sire/panel?anio=2026", headers={"Authorization": f"Bearer {antiguo}"})
    assert r.status_code == 200 and r.headers.get("X-Token-Nuevo")
    # Un token de un solo proposito (ingreso directo) nunca se renueva.
    from app.security import crear_token_ingreso_directo
    assert token_renovado(crear_token_ingreso_directo(payload["sub"], payload["tenant_id"], ctx["empresa_asignada_id"]),
                          ahora + timedelta(hours=1)) is None
