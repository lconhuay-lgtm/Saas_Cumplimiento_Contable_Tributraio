"""
Reportes provisionales (app/cpe.py::reintentar_reporte): un comprobante que
quedo solo con el reporte de la consulta anterior se vuelve a pedir a la API
con esperas crecientes mientras SUNAT lo entregue (12 meses); un emisor cuyos
reportes fallan siempre queda "sin archivos" y se prueba uno por semana.
Datos ficticios; nunca se llama a SUNAT.
"""
from datetime import date, datetime, timedelta, timezone

import app.cpe as cpe
import app.cpe_sunat as cpe_sunat
from app.models import CpeArchivo, CpeComprobante
from app.queue_conn import redis_conn
from tests.test_cpe import PROVEEDOR, RUC, FakeSunat, _empresa, disco  # noqa: F401 (fixture)

OTRO = "20100130204"


def _reporte(db, numero, emisor=PROVEEDOR, dias=20, vence=True):
    emision = date.today() - timedelta(days=dias)
    ref = f"cpe/{RUC}/{emision:%Y-%m}/reporte/{emisor}-{numero}.pdf"
    c = CpeComprobante(
        ruc=RUC, rol="recibido", libro="RCE", ruc_emisor=emisor, tipo="01", serie="FV11", numero=numero,
        periodo=f"{emision:%Y-%m}", fecha_emision=emision, estado_consulta="reporte", estado_sunat="0",
        datos={"reporte_sunat": {"estado": "Activo"}, "reporte_ref": ref, "reporte_nombre": "r.pdf"},
        reintentar_en=datetime.now(timezone.utc) - timedelta(minutes=1) if vence else None,
    )
    c.archivos = [CpeArchivo(tipo="pdf", estado="ok", referencia=ref, nombre="r.pdf"),
                  CpeArchivo(tipo="xml", estado="no_existe", error=cpe.SIN_ARCHIVO_REPORTE),
                  CpeArchivo(tipo="cdr", estado="no_existe", error=cpe.SIN_ARCHIVO_REPORTE)]
    db.add(c)
    db.commit()
    return c


class SinEmisor(FakeSunat):
    """La API responde a todos menos a `caido` (como el BCP)."""

    def __init__(self, caido=PROVEEDOR):
        super().__init__()
        self.caido = caido

    def comprobante(self, clave):
        if self.caido and clave.startswith(self.caido):
            self.pedidos.append((clave, "datos"))
            raise cpe_sunat.ErrorCpe("SUNAT no respondió después de 8 intentos (último: 500)")
        return super().comprobante(clave)


def _al(sunat, emisor):
    return len([p for p in sunat.pedidos if p[0].startswith(emisor) and p[1] == "datos"])


def test_calendario_de_reintentos():
    ahora = datetime(2026, 12, 10, 3, tzinfo=timezone.utc)
    c = CpeComprobante(periodo="2026-11", fecha_emision=date(2026, 11, 20), reintentos_reporte=0)
    esperas = []
    for n in range(7):
        c.reintentos_reporte = n
        esperas.append((cpe.proximo_reintento(c, ahora) - ahora).days)
    assert esperas == [1, 3, 7, 14, 30, 30, 30]
    # Pasados ~11 meses de la emision la API ya no lo entrega: no se programa mas.
    c.fecha_emision = date(2026, 1, 15)
    c.reintentos_reporte = 4
    assert cpe.proximo_reintento(c, ahora) is None
    c.fecha_emision = None  # sin fecha: cuenta desde el periodo
    c.periodo, c.reintentos_reporte = "2026-11", 0
    assert cpe.proximo_reintento(c, ahora) == ahora + timedelta(days=1)


def test_el_reintento_recupera_el_comprobante(client, db_session, disco, monkeypatch):  # noqa: F811
    c = _reporte(db_session, "1")
    _reporte(db_session, "2", vence=False)  # definitivo: no se toca
    _reporte(db_session, "3", emisor=OTRO, dias=1)
    db_session.query(CpeComprobante).filter_by(numero="3").one().reintentar_en = (
        datetime.now(timezone.utc) + timedelta(days=2))  # todavia no le toca
    db_session.commit()
    sunat = FakeSunat()
    monkeypatch.setattr(cpe, "cliente_del_ruc", lambda db, ruc, renovar=False, intentos=None: sunat)
    assert cpe._rucs_con_trabajo(db_session) == [RUC]
    assert cpe._rucs_con_trabajo(db_session, "2000-01") == []  # solo en la pasada de historia
    r = cpe.procesar_ruc(db_session, RUC, cpe.time.time() + 60)
    assert (r["reintentados"], r["recuperados"], r["avances"]) == (1, 1, 1)

    db_session.expire_all()
    c = db_session.get(CpeComprobante, c.id)
    assert (c.estado_consulta, c.reintentar_en, c.reintentos_reporte) == ("ok", None, 1)
    assert c.datos["reporte_ref"] and c.datos["indProcedencia"] == "3"  # el reporte queda como constancia
    archivos = {a.tipo: a for a in c.archivos}
    assert archivos["pdf"].estado == "ok" and not cpe.es_reporte(archivos["pdf"])  # el PDF real
    assert archivos["xml"].estado == archivos["cdr"].estado == "pendiente"
    # El XML y el CDR los baja la cadena en la vuelta normal.
    cpe.procesar_ruc(db_session, RUC, cpe.time.time() + 60)
    db_session.expire_all()
    assert {a.tipo: a.estado for a in db_session.get(CpeComprobante, c.id).archivos} == {
        "pdf": "ok", "xml": "ok", "cdr": "ok"}
    assert db_session.query(CpeComprobante).filter_by(numero="2").one().estado_consulta == "reporte"
    assert db_session.query(CpeComprobante).filter_by(numero="3").one().estado_consulta == "reporte"
    assert cpe._rucs_con_trabajo(db_session) == []


def test_falla_programa_el_siguiente_y_antiguo_termina(client, db_session, disco, monkeypatch):  # noqa: F811
    c = _reporte(db_session, "1")
    v = _reporte(db_session, "2", emisor=OTRO)

    class Sunat(SinEmisor):
        def comprobante(self, clave):
            if clave.startswith(OTRO):
                self.pedidos.append((clave, "datos"))
                raise cpe_sunat.Antiguo("Emisión mayor a 12 meses")
            return super().comprobante(clave)

    sunat = Sunat()
    monkeypatch.setattr(cpe, "cliente_del_ruc", lambda db, ruc, renovar=False, intentos=None: sunat)
    antes = datetime.now(timezone.utc)
    cpe.procesar_ruc(db_session, RUC, cpe.time.time() + 60)
    db_session.expire_all()
    c, v = db_session.get(CpeComprobante, c.id), db_session.get(CpeComprobante, v.id)
    assert c.estado_consulta == "reporte" and c.reintentos_reporte == 1
    espera = c.reintentar_en.replace(tzinfo=timezone.utc) - antes
    assert timedelta(days=2, hours=23) < espera < timedelta(days=3, hours=1)
    assert cpe.es_reporte(next(a for a in c.archivos if a.tipo == "pdf"))  # sigue el reporte
    assert v.estado_consulta == "reporte" and v.reintentar_en is None  # ya es antiguo para la API


def test_emisor_sin_archivos_se_prueba_uno_por_semana(client, db_session, disco, monkeypatch):  # noqa: F811
    for n in range(1, 6):
        _reporte(db_session, str(n), dias=n)
    _reporte(db_session, "9", emisor=OTRO)
    sunat = SinEmisor()
    monkeypatch.setattr(cpe, "cliente_del_ruc", lambda db, ruc, renovar=False, intentos=None: sunat)
    redis_conn.set(cpe.CLAVE_API_OK, "1", ex=3600)  # la API responde a otros emisores

    cpe.procesar_ruc(db_session, RUC, cpe.time.time() + 60)
    # 3 fallas seguidas: el emisor queda "sin archivos" y los otros 2 no se piden.
    assert _al(sunat, PROVEEDOR) == 3 and _al(sunat, OTRO) == 1
    assert cpe.emisor_sin_archivos(PROVEEDOR)
    assert redis_conn.ttl(cpe.CLAVE_SIN_ARCHIVOS.format(emisor=PROVEEDOR)) > 6 * 24 * 3600
    assert cpe._reportes_por_reintentar(db_session).count() == 0
    # Un comprobante nuevo de ese emisor va directo al reporte, sin pasar por la API.
    nuevo = CpeComprobante(ruc=RUC, rol="recibido", libro="RCE", ruc_emisor=PROVEEDOR, tipo="01", serie="FV11",
                           numero="77", periodo=f"{date.today():%Y-%m}", fecha_emision=date.today(), datos={},
                           estado_consulta="pendiente")
    nuevo.archivos = [CpeArchivo(tipo=t, estado="pendiente") for t in cpe.ARCHIVOS]
    db_session.add(nuevo)
    db_session.commit()
    monkeypatch.setattr(cpe, "consulta_anterior_del_ruc", lambda db, ruc: None)
    cpe.procesar_ruc(db_session, RUC, cpe.time.time() + 60)
    assert _al(sunat, PROVEEDOR) == 3
    db_session.delete(nuevo)
    db_session.commit()

    # Una semana despues: se prueba uno solo; si falla, otra semana.
    redis_conn.delete(cpe.CLAVE_SIN_ARCHIVOS.format(emisor=PROVEEDOR))
    cpe.procesar_ruc(db_session, RUC, cpe.time.time() + 60)
    assert _al(sunat, PROVEEDOR) == 4 and cpe.emisor_sin_archivos(PROVEEDOR)
    # Si la prueba sale, vuelven todos los que ya tocaban.
    redis_conn.delete(cpe.CLAVE_SIN_ARCHIVOS.format(emisor=PROVEEDOR))
    sunat.caido = None
    r = cpe.procesar_ruc(db_session, RUC, cpe.time.time() + 60)
    assert r["recuperados"] == 1 and not redis_conn.exists(cpe.CLAVE_FALLAS_EMISOR.format(emisor=PROVEEDOR))
    db_session.expire_all()
    estados = sorted(c.estado_consulta for c in db_session.query(CpeComprobante).filter_by(ruc_emisor=PROVEEDOR))
    assert estados.count("ok") == 1  # los demas ya tienen fecha (3 dias) y esperan su turno


def test_sunat_caida_no_culpa_al_emisor(client, db_session, disco, monkeypatch):  # noqa: F811
    for n in range(1, 6):
        _reporte(db_session, str(n), dias=n)
    sunat = SinEmisor()
    monkeypatch.setattr(cpe, "cliente_del_ruc", lambda db, ruc, renovar=False, intentos=None: sunat)
    monkeypatch.setattr(cpe, "FALLAS_SEGUIDAS_SUNAT", 4)
    cpe.procesar_ruc(db_session, RUC, cpe.time.time() + 60)
    # Sin respuestas de la API en la ultima hora: no se marca al emisor y se corta a las 4 seguidas.
    assert _al(sunat, PROVEEDOR) == 4 and not cpe.emisor_sin_archivos(PROVEEDOR)
    assert cpe._reportes_por_reintentar(db_session).count() == 1


def test_la_pantalla_dice_cuando_se_reintenta(client, db_session, disco):  # noqa: F811
    eid, h = _empresa(client, db_session)
    c = _reporte(db_session, "1")
    base = f"/empresas/{eid}/comprobantes"
    (item,) = client.get(f"{base}?periodo={c.periodo}", headers=h).json()["comprobantes"]
    assert item["reintentar_en"] and item["emisor_sin_archivos"] is False
    redis_conn.set(cpe.CLAVE_SIN_ARCHIVOS.format(emisor=PROVEEDOR), "1", ex=60)
    assert client.get(f"{base}/{c.id}", headers=h).json()["emisor_sin_archivos"] is True
