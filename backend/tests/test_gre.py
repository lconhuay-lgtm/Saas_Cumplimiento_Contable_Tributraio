"""
Modulo Guias de remision (app/gre.py, Fase 1 de PLAN_GUIAS_DE_REMISION.md):
lista del mes por tramos (con el tope de 100 guias de SUNAT, aca 3), guias
propias una vez, bajas sin archivos, barrido de numeros, PDF y XML con
respaldo del QR, el router de la empresa y el eslabon en la cadena de
comprobantes.
"""
from datetime import date, datetime

import pytest
from sqlalchemy.orm import sessionmaker

import app.almacenamiento as almacenamiento
import app.cpe as cpe
import app.gre as gre
from app.cpe_sunat import ErrorCpe, NoExiste
from app.gre_sunat import Saturado
from app.models import GreArchivo, GreGuia, GreLista
from app.queue_conn import cola_comprobantes, redis_conn
from tests.test_cpe import PROVEEDOR, RUC, _activar_liquidacion, _empresa

CLIENTE = "20111111111"
HOY = date(2026, 12, 7)


def _detalle(emisor, tipo, serie, numero, cuando, receptor=CLIENTE, estado="01"):
    return {
        "numRuc": emisor, "codCpe": tipo, "numSerie": serie, "numCpe": int(numero), "codEstado": estado,
        "desEstado": {"01": "Emitido", "02": "Baja"}[estado],
        "emision": {"fecEmision": cuando, "desQr": f"https://e-factura.sunat.gob.pe/v1/contribuyente/gre/comprobantes/descargaqr?hashqr={serie}{numero}"},
        "emisor": {"desNombre": f"EMISOR {emisor}"},
        "receptor": {"numDocIdentidad": receptor, "desNombre": f"DESTINO {receptor}"},
        "traslado": {"desMotivoTraslado": "Venta", "fecInicioTraslado": cuando[:10] + "T00:00:00"},
        "docRelacionado": [{"codTipoDocumento": "01", "numSerie": "F001", "numDocumento": "9"}],
    }


class FakeGre:
    """Responde como ClienteGre: guarda guias por identificador y respeta un tope por consulta."""

    def __init__(self, tope=100):
        self.tope = tope
        self.guias: dict[str, dict] = {}
        self.pedidos: list = []
        self.falla_pdf: set[str] = set()
        self.llamadas = 0

    def agregar(self, emisor, tipo, serie, numero, cuando, receptor=CLIENTE, estado="01"):
        self.guias[f"{emisor}-{tipo}-{serie}-{numero}"] = _detalle(emisor, tipo, serie, numero, cuando, receptor, estado)

    def lista(self, desde, hasta, tipo, emisor="", receptor="", serie="", rango_horas=""):
        self.pedidos.append(("lista", desde, hasta, tipo, emisor, receptor, serie, rango_horas))
        items = []
        for d in self.guias.values():
            cuando = datetime.fromisoformat(d["emision"]["fecEmision"])
            if not (desde <= f"{cuando:%Y-%m-%d}" <= hasta) or d["codCpe"] != tipo:
                continue
            if (emisor and d["numRuc"] != emisor) or (receptor and d["receptor"]["numDocIdentidad"] != receptor):
                continue
            if (serie and d["numSerie"] != serie) or (rango_horas and cuando.hour // 4 + 1 != int(rango_horas)):
                continue
            items.append({"rucEmisor": d["numRuc"], "rucReceptor": d["receptor"]["numDocIdentidad"], "codCpe": tipo,
                          "numSerie": d["numSerie"], "numCpe": d["numCpe"], "fecEmision": f"{cuando:%d/%m/%Y %H:%M}",
                          "codEstado": d["codEstado"], "desEstado": d["desEstado"]})
        if len(items) > self.tope:
            raise Saturado("Más de 100")
        return items

    def guia(self, ident):
        self.pedidos.append(("guia", ident))
        if ident not in self.guias:
            raise NoExiste("SUNAT no tiene esa guía")
        return self.guias[ident]

    def archivo(self, ident, tipo):
        self.pedidos.append((tipo, ident))
        if tipo == "pdf" and ident in self.falla_pdf:
            raise ErrorCpe("SUNAT no respondió después de 8 intentos (último: 0)")
        return b"%PDF-1.5 guia" if tipo == "pdf" else b"<DespatchAdvice/>"

    def pdf_por_qr(self, url):
        self.pedidos.append(("qr", url))
        return b"%PDF-1.5 qr"


@pytest.fixture()
def disco(tmp_path, monkeypatch):
    monkeypatch.setattr(almacenamiento, "LOCAL_BASE_DIR", str(tmp_path))
    monkeypatch.setattr(gre, "PAUSA_ENTRE_GUIAS_SEG", 0)
    monkeypatch.setattr(cpe, "PAUSA_ENTRE_COMPROBANTES_SEG", 0)
    return tmp_path


def _sunat_de_noviembre(tope=100):
    s = FakeGre(tope)
    s.agregar(RUC, "09", "EG07", "1", "2026-11-03T10:00:00")  # emitida a un cliente
    s.agregar(RUC, "09", "EG07", "2", "2026-11-05T11:00:00", receptor=RUC)  # propia: sale en las dos busquedas
    s.agregar(RUC, "09", "EG07", "3", "2026-11-20T09:00:00", estado="02")  # de baja
    s.agregar(PROVEEDOR, "09", "T001", "5", "2026-11-18T16:30:00", receptor=RUC)  # recibida
    s.agregar(RUC, "31", "EG03", "1", "2026-11-21T08:00:00")  # como transportista
    s.agregar(RUC, "09", "EG07", "9", "2026-10-30T10:00:00")  # de otro mes: no entra
    return s


def test_lista_del_mes_con_propias_y_bajas(client, db_session, disco):
    sunat = _sunat_de_noviembre()
    r = gre.leer_lista_mes(db_session, sunat, RUC, "2026-11", hoy=HOY)
    assert (r["nuevas"], r["guias"], r["saturados"]) == (5, 5, 0)
    # Cuatro busquedas (emitidas y recibidas, 09 y 31) en dos quincenas.
    assert len([p for p in sunat.pedidos if p[0] == "lista"]) == 8
    guias = {f"{g.serie}-{g.numero}": g for g in db_session.query(GreGuia).all()}
    assert set(guias) == {"EG07-1", "EG07-2", "EG07-3", "T001-5", "EG03-1"}
    propia = guias["EG07-2"]
    assert (propia.rol, propia.propia, propia.ruc_receptor) == ("emitida", True, RUC)
    assert (guias["T001-5"].rol, guias["T001-5"].hora_emision, guias["T001-5"].fecha_emision) == (
        "recibida", "16:30", date(2026, 11, 18))
    assert {a.estado for a in guias["EG07-3"].archivos} == {"anulado"}  # de baja: no se baja
    assert {a.estado for a in guias["EG07-1"].archivos} == {"pendiente"}
    assert db_session.query(GreLista).filter_by(ruc=RUC, periodo="2026-11").one().guias == 5

    # Si despues se da de baja, la lista lo actualiza y sus archivos no se bajan.
    sunat.guias[f"{RUC}-09-EG07-1"]["codEstado"] = "02"
    sunat.guias[f"{RUC}-09-EG07-1"]["desEstado"] = "Baja"
    assert gre.leer_lista_mes(db_session, sunat, RUC, "2026-11", hoy=HOY)["nuevas"] == 0
    db_session.refresh(guias["EG07-1"])
    assert guias["EG07-1"].estado_sunat == "02" and {a.estado for a in guias["EG07-1"].archivos} == {"anulado"}
    # Un mes futuro no se pide.
    assert gre.leer_lista_mes(db_session, sunat, RUC, "2027-01", hoy=HOY)["guias"] == 0


def test_mas_de_100_parte_por_dias_horas_serie_y_barrido(client, db_session, disco):
    sunat = FakeGre(tope=3)
    # Guias de octubre ya guardadas: dan las series del RUC y de donde arranca el barrido.
    sunat.agregar(RUC, "09", "TN01", "10", "2026-10-30T10:00:00")
    sunat.agregar(RUC, "09", "EG07", "39", "2026-10-29T10:00:00")
    gre.leer_lista_mes(db_session, sunat, RUC, "2026-10", hoy=HOY)
    # El 04/11 entre las 12 y las 16 h: 6 guias TN01 (pasan el tope aun por serie) y 2 EG07.
    for n in range(11, 17):
        sunat.agregar(RUC, "09", "TN01", str(n), f"2026-11-04T13:{n:02d}:00")
    sunat.agregar(RUC, "09", "EG07", "40", "2026-11-04T12:30:00")
    sunat.agregar(RUC, "09", "EG07", "41", "2026-11-04T09:00:00")
    sunat.agregar(RUC, "09", "TN01", "17", "2026-11-20T10:00:00")  # la siguiente, otro dia
    r = gre.leer_lista_mes(db_session, sunat, RUC, "2026-11", hoy=HOY)
    numeros = {(g.serie, g.numero) for g in db_session.query(GreGuia).filter_by(periodo="2026-11")}
    assert numeros == {("TN01", str(n)) for n in range(11, 18)} | {("EG07", "40"), ("EG07", "41")}
    assert r["saturados"] == 1 and r["guias"] == 9
    # Se partio por bloques de 4 horas y por serie antes de barrer.
    assert any(p[0] == "lista" and p[7] == "4" and p[6] == "TN01" for p in sunat.pedidos)
    # Las del barrido ya traen sus datos: no se vuelven a pedir.
    barrida = db_session.query(GreGuia).filter_by(serie="TN01", numero="13").one()
    assert barrida.estado_consulta == "ok" and barrida.nombre_contraparte == f"DESTINO {CLIENTE}"
    assert db_session.query(GreLista).filter_by(periodo="2026-11").one().saturados == 1
    assert r["completa"] is True
    # Sin tiempo para el barrido la lista queda por releer.
    assert gre.leer_lista_mes(db_session, sunat, RUC, "2026-11", hasta=1.0, hoy=HOY)["completa"] is False


def test_bajar_datos_pdf_y_xml_con_respaldo_del_qr(client, db_session, disco):
    sunat = _sunat_de_noviembre()
    sunat.falla_pdf.add(f"{PROVEEDOR}-09-T001-5")
    gre.leer_lista_mes(db_session, sunat, RUC, "2026-11", hoy=HOY)
    del sunat.guias[f"{RUC}-31-EG03-1"]  # SUNAT ya no la tiene
    for g in gre._pendientes(db_session, RUC).all():
        gre.procesar_guia(db_session, sunat, g)
    guias = {f"{g.serie}-{g.numero}": g for g in db_session.query(GreGuia).all()}
    emitida = guias["EG07-1"]
    assert emitida.estado_consulta == "ok" and emitida.motivo == "Venta"
    assert emitida.fecha_traslado == date(2026, 11, 3) and emitida.nombre_contraparte == f"DESTINO {CLIENTE}"
    archivos = {a.tipo: a for a in emitida.archivos}
    assert archivos["pdf"].referencia == f"gre/{RUC}/2026-11/{RUC}-09-EG07-1.pdf"
    assert almacenamiento.leer_documento(archivos["xml"].referencia) == b"<DespatchAdvice/>"
    # El PDF que fallo salio del QR; la recibida guarda el nombre del emisor.
    recibida = guias["T001-5"]
    assert almacenamiento.leer_documento(next(a for a in recibida.archivos if a.tipo == "pdf").referencia) == b"%PDF-1.5 qr"
    assert recibida.nombre_contraparte == f"EMISOR {PROVEEDOR}"
    # La de baja: datos si, archivos no.
    assert guias["EG07-3"].estado_consulta == "ok" and {a.estado for a in guias["EG07-3"].archivos} == {"anulado"}
    assert ("pdf", f"{RUC}-09-EG07-3") not in sunat.pedidos
    assert guias["EG03-1"].estado_consulta == "no_existe"
    assert gre._pendientes(db_session, RUC).count() == 0


def test_pantalla_de_la_empresa(client, db_session, disco):
    eid, h = _empresa(client, db_session)
    sunat = _sunat_de_noviembre()
    gre.leer_lista_mes(db_session, sunat, RUC, "2026-11", hoy=HOY)
    for g in gre._pendientes(db_session, RUC).all():
        gre.procesar_guia(db_session, sunat, g)
    base = f"/empresas/{eid}/guias"
    r = client.get(f"{base}?periodo=2026-11", headers=h)
    assert r.status_code == 200, r.text
    datos = r.json()
    assert len(datos["guias"]) == 5 and datos["pendientes"] == 0 and datos["lista_leida_en"]
    pestana = lambda p: sorted(f"{g['serie']}-{g['numero']}" for g in client.get(
        f"{base}?periodo=2026-11&pestana={p}", headers=h).json()["guias"])
    assert pestana("emitidas") == ["EG07-1", "EG07-2", "EG07-3"]
    assert pestana("recibidas") == ["T001-5"]
    assert pestana("transportista") == ["EG03-1"]
    assert client.get(f"{base}?periodo=2026-11&pestana=otra", headers=h).status_code == 422

    emitida = db_session.query(GreGuia).filter_by(serie="EG07", numero="1").one()
    r = client.get(f"{base}/{emitida.id}/archivos/pdf", headers=h)
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and "inline" in r.headers["content-disposition"]
    r = client.get(f"{base}/{emitida.id}/archivos/xml", headers=h)
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    baja = db_session.query(GreGuia).filter_by(serie="EG07", numero="3").one()
    assert client.get(f"{base}/{baja.id}/archivos/pdf", headers=h).status_code == 409

    # "Traer de SUNAT": vuelve a leer la lista, reintenta errores y arranca la cadena con este RUC.
    a = next(x for x in emitida.archivos if x.tipo == "xml")
    a.estado, a.intentos = "error", gre.MAX_INTENTOS
    db_session.commit()
    r = client.post(f"{base}/traer?periodo=2026-11", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["leyendo_lista"] is True and r.json()["bajando"] is True and r.json()["pendientes"] == 1
    assert redis_conn.sismember(gre.CLAVE_LISTAS, f"{RUC}:2026-11") and redis_conn.sismember(cpe.CLAVE_PRIORIDAD, RUC)
    assert cola_comprobantes.count == 1
    # Sin la clave validada no se ven.
    eid2, h2 = _empresa(client, db_session, "b@example.com", "Estudio B", validar=False)
    assert client.get(f"/empresas/{eid2}/guias?periodo=2026-11", headers=h2).status_code == 403


def test_eslabon_de_la_cadena_y_noche(client, db_session, disco, monkeypatch):
    sesiones = sessionmaker(bind=db_session.get_bind(), autoflush=False)
    monkeypatch.setattr(cpe, "SessionLocal", sesiones)
    monkeypatch.setattr(gre, "SessionLocal", sesiones)
    monkeypatch.setattr(gre, "hoy_peru", lambda: HOY)
    eid, _ = _empresa(client, db_session)
    sunat = _sunat_de_noviembre()
    monkeypatch.setattr(gre, "cliente_del_ruc", lambda db, ruc, renovar=False: sunat)

    # Sin la Liquidacion en vivo activada no entra al modulo.
    assert gre.encolar_nocturno()["rucs"] == 0
    _activar_liquidacion(db_session, eid)
    r = gre.encolar_nocturno()
    assert (r["rucs"], r["listas"], r["cadena_encolada"]) == (1, 12, True)  # ene-dic 2026
    r = cpe.procesar_pendientes()
    assert r["sigue"] is False
    (res,) = [x for x in r["rucs"] if x.get("guias")]
    assert (res["listas"], res["nuevas"]) == (12, 6)  # las 5 de noviembre y la de octubre
    assert gre.listas_marcadas() == [] and gre._pendientes(db_session).count() == 0
    assert db_session.query(GreArchivo).filter_by(estado="ok").count() == 10  # 5 guias activas con PDF y XML
    assert not redis_conn.exists(gre.CLAVE_TRABAJANDO)

    # La noche siguiente solo relee los 2 ultimos meses.
    redis_conn.delete(cpe.CLAVE_CADENA)
    assert gre.encolar_nocturno()["listas"] == 2
    assert sorted(p for _, p in gre.listas_marcadas()) == ["2026-11", "2026-12"]


def test_cliente_gre_codigos_de_sunat(monkeypatch):
    """SUNAT no usa 404: una guia o un XML que no existe es 422 cod 2047 / 2048; mas de 100 es 2021."""
    import app.gre_sunat as gre_sunat

    class Resp:
        def __init__(self, estado, cuerpo):
            self.status_code, self._cuerpo, self.text = estado, cuerpo, str(cuerpo)

        def json(self):
            return self._cuerpo

    respuestas = []
    cliente = gre_sunat.ClienteGre("t", intentos=2)
    monkeypatch.setattr(cliente.sesion, "get", lambda *a, **k: respuestas.pop(0))
    monkeypatch.setattr(gre_sunat, "_dormir", lambda s: None)
    error = lambda cod, msg: Resp(422, {"cod": 422, "errors": [{"cod": cod, "msg": msg}]})

    respuestas[:] = [error(2047, "Comprobante no existe.")]
    with pytest.raises(NoExiste):
        cliente.guia("20494056934-09-EG07-99999")
    respuestas[:] = [error(2048, "Documento xml no existe")]
    with pytest.raises(NoExiste):
        cliente.archivo("20494056934-09-EG07-99999", "xml")
    respuestas[:] = [error(2021, "Más de 100")]
    with pytest.raises(Saturado):
        cliente.lista("2026-11-01", "2026-11-15", "09", emisor=RUC)
    respuestas[:] = [Resp(500, {}), Resp(200, {"paginacion": {"totalRegistros": 0}, "items": []})]
    assert cliente.lista("2026-11-01", "2026-11-15", "09", emisor=RUC) == []


def test_recibidas_de_mas_de_100_se_parten_por_emisor_y_serie(client, db_session, disco):
    sunat = FakeGre(tope=3)
    # En octubre ya le mandaron guias PROVEEDOR (series T001 y T002) y CLIENTE.
    sunat.agregar(PROVEEDOR, "09", "T001", "1", "2026-10-10T10:00:00", receptor=RUC)
    sunat.agregar(PROVEEDOR, "09", "T002", "1", "2026-10-11T10:00:00", receptor=RUC)
    sunat.agregar(CLIENTE, "09", "EG01", "1", "2026-10-12T10:00:00", receptor=RUC)
    gre.leer_lista_mes(db_session, sunat, RUC, "2026-10", hoy=HOY)
    # El 04/11 de 12 a 16 h recibe 5 (pasa el tope) y PROVEEDOR solo 4 (tambien).
    for serie, n in (("T001", 2), ("T001", 3), ("T002", 2), ("T002", 3)):
        sunat.agregar(PROVEEDOR, "09", serie, str(n), f"2026-11-04T13:{n:02d}:00", receptor=RUC)
    sunat.agregar(CLIENTE, "09", "EG01", "2", "2026-11-04T14:00:00", receptor=RUC)
    r = gre.leer_lista_mes(db_session, sunat, RUC, "2026-11", hoy=HOY)
    assert (r["guias"], r["saturados"], r["completa"]) == (5, 0, True)
    assert {g.rol for g in db_session.query(GreGuia).filter_by(periodo="2026-11")} == {"recibida"}
    assert any(p[0] == "lista" and p[4] == PROVEEDOR and p[5] == RUC and p[6] == "T002" for p in sunat.pedidos)
