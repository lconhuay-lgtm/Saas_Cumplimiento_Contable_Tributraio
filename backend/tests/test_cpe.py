"""
Lector de comprobantes de pago (Fase 2, app/cpe.py y app/cpe_sunat.py): lista
desde el SIRE, token sin Chrome, reintentos ante los 500 al azar de SUNAT,
CDR sacado del ZIP del XML, boletas solo a pedido, datos por RUC y la cadena
de trabajos. Datos ficticios; nunca se llama a SUNAT.
"""
import base64
import io
import json
import zipfile
from datetime import date, datetime, timezone

import pytest
from sqlalchemy.orm import sessionmaker

import app.almacenamiento as almacenamiento
import app.cpe as cpe
import app.cpe_anterior as cpe_anterior
import app.cpe_sunat as cpe_sunat
import app.html_pdf as html_pdf
from app.cpe_sunat import ClienteCpe, ErrorIngreso, NoExiste, clave_comprobante, codigo_api
from app.models import CpeArchivo, CpeComprobante, Empresa, LiquidacionComprobante, LiquidacionEmpresa
from app.queue_conn import cola_comprobantes, redis_conn
from tests.test_comprobantes_vigentes import _comprobante
from tests.test_rbac_miembro import _crear_empresa, _registrar

RUC = "20494056934"
HTML_A_PDF_REAL = html_pdf.html_a_pdf  # antes de que la fixture lo reemplace
VENTANA_REAL = cpe.segundos_para_salir_de_ventana
PROVEEDOR = "20888888881"


def _zip(*archivos):
    salida = io.BytesIO()
    with zipfile.ZipFile(salida, "w") as z:
        for nombre, contenido in archivos:
            z.writestr(nombre, contenido)
    return salida.getvalue()


def _sire(db, empresa_id, car, periodo="2026-11", fuente="propuesta", **cambios):
    if "tipo" in cambios:
        cambios["tipo_comprobante"] = cambios.pop("tipo")
    datos = _comprobante(car, periodo, fuente) | {"fuente": fuente, "libro": "RCE"} | cambios
    datos["fecha_emision"] = date.fromisoformat(datos["fecha_emision"])
    db.add(LiquidacionComprobante(empresa_id=empresa_id, **datos))


def _validar(db, *ids):
    for eid in ids:
        db.get(Empresa, eid).clave_sol_validada_en = datetime.now(timezone.utc)
    db.commit()


def _activar_liquidacion(db, *ids):
    for eid in ids:
        db.merge(LiquidacionEmpresa(empresa_id=eid, activa=True))
    db.commit()


def _empresa(client, db, email="a@example.com", estudio="Estudio A", validar=True):
    h = {"Authorization": f"Bearer {_registrar(client, email, estudio)}"}
    eid = _crear_empresa(client, h, RUC)
    if validar:
        _validar(db, eid)
    return eid, h


def _cargar_sire(db, eid):
    _sire(db, eid, "V1", libro="RVIE", serie="F001", numero="00000303", doc_contraparte="20111111111")
    _sire(db, eid, "V2", libro="RVIE", tipo="03", serie="B001", numero="5", doc_contraparte="10203040")
    _sire(db, eid, "V3", libro="RVIE", tipo="07", serie="BC01", numero="2")
    _sire(db, eid, "C1", libro="RCE", serie="F002", numero="7066")
    _sire(db, eid, "C1", libro="RCE", serie="F002", numero="7066", fuente="preliminar")  # el mismo, otra fuente
    _sire(db, eid, "C2", libro="RCE", serie="E001", numero="9", doc_contraparte="10203040")  # sin RUC
    _sire(db, eid, "L1", libro="RCE", tipo="04", serie="E001", numero="488", fuente="lc", doc_contraparte="77326595")
    _sire(db, eid, "R1", libro="RCE", tipo="02", serie="E001", numero="1")  # no lo da la API
    db.commit()


class FakeSunat:
    """Responde como ClienteCpe con datos guardados por clave."""

    def __init__(self, faltan=(), sin_cdr_en_xml=False):
        self.faltan, self.sin_cdr_en_xml = set(faltan), sin_cdr_en_xml
        self.pedidos = []
        self._consultas = ["3"]
        self.llamadas = self.fallas = 0

    def comprobante(self, clave):
        self.pedidos.append((clave, "datos"))
        if clave in self.faltan:
            raise NoExiste("No hay resultados")
        return {"indEstadoCpe": "0", "indProcedencia": "3", "informacionItems": [{"des": "ITEM"}]}

    def archivo(self, clave, tipo):
        self.pedidos.append((clave, tipo))
        if tipo == "pdf":
            return _zip(("c.pdf", b"%PDF")), f"{clave}-PDF.zip"
        if tipo == "xml":
            partes = [("c.xml", b"<Invoice/>")] + ([] if self.sin_cdr_en_xml else [("R-c.xml", b"<CDR/>")])
            return _zip(*partes), f"{clave}-XML.zip"
        return _zip(("R-c.xml", b"<CDR/>")), f"{clave}-CDR.zip"

    # Pedido masivo: por defecto SUNAT no encuentra nada.
    zip_masivo = None
    estados_pedido = ("3",)

    def crear_pedido(self, ruc, cod_cpe, desde, hasta, tipo_descarga="1"):
        self.pedidos.append(("pedido", cod_cpe, desde, hasta))
        self._consultas = list(self.estados_pedido)
        return f"P{len([p for p in self.pedidos if p[0] == 'pedido'])}"

    def lista_pedidos(self, ruc):
        estado = self._consultas.pop(0) if len(self._consultas) > 1 else self._consultas[0]
        numero = f"P{len([p for p in self.pedidos if p[0] == 'pedido'])}"
        return [{"numPeticion": "OTRO", "codEstPedido": "3"},
                {"numPeticion": numero, "codEstPedido": estado, "cntTotalRegDescarga": 1 if self.zip_masivo else 0,
                 "idNomArcPedido": "arch-1", "indNube": "0"}]

    def descarga_pedido(self, ruc, id_archivo, ind_nube="0"):
        self.pedidos.append(("descarga", id_archivo))
        return self.zip_masivo


@pytest.fixture(autouse=True)
def _boletas_por_masivo(monkeypatch):
    """Las pruebas de antes tratan cualquier mes con boletas como "grande" (van por pedido masivo)."""
    monkeypatch.setattr(cpe, "UMBRAL_BOLETAS_NOCHE", 0)
    monkeypatch.setattr(cpe, "_dormir_pedido", lambda s: None)
    # Sin Chromium por defecto: el reporte queda en HTML (test_reporte_en_pdf prueba el PDF).
    monkeypatch.setattr(cpe.html_pdf, "html_a_pdf", lambda html: None)
    # Fuera de las ventanas de los robots, sea la hora que sea al correr las pruebas.
    monkeypatch.setattr(cpe, "segundos_para_salir_de_ventana", lambda ahora=None: 0)


@pytest.fixture()
def disco(tmp_path, monkeypatch):
    monkeypatch.setattr(almacenamiento, "LOCAL_BASE_DIR", str(tmp_path))
    monkeypatch.setattr(cpe, "PAUSA_ENTRE_COMPROBANTES_SEG", 0)
    return tmp_path


def test_codigos_de_la_api():
    assert codigo_api("01", "F001") == "01"
    assert codigo_api("07", "F001") == "F7"
    assert codigo_api("08", "E001") == "F8"
    assert codigo_api("07", "BC01") == "B7"
    assert codigo_api("07", "EB01") == "B7"
    assert clave_comprobante(RUC, "01", "F001", "303", "emitido") == f"{RUC}-01-F001-303-1"
    assert clave_comprobante(PROVEEDOR, "01", "F002", "7066", "recibido") == f"{PROVEEDOR}-01-F002-7066-2"


def test_la_lista_sale_del_sire_una_vez_por_ruc(client, db_session):
    a, _ = _empresa(client, db_session)
    b, _ = _empresa(client, db_session, "b@example.com", "Estudio B")  # la misma empresa en otro estudio
    _cargar_sire(db_session, a)
    _cargar_sire(db_session, b)

    assert cpe.sincronizar_lista(db_session, RUC) == 7
    assert cpe.sincronizar_lista(db_session, RUC) == 0
    db_session.commit()
    filas = {(c.libro, c.tipo, c.serie, c.numero): c for c in db_session.query(CpeComprobante).all()}
    assert set(filas) == {("RVIE", "01", "F001", "303"), ("RVIE", "03", "B001", "5"), ("RVIE", "07", "BC01", "2"),
                          ("RCE", "01", "F002", "7066"), ("RCE", "04", "E001", "488"),
                          ("RCE", "01", "E001", "9"), ("RCE", "02", "E001", "1")}
    factura = filas[("RVIE", "01", "F001", "303")]
    assert (factura.rol, factura.ruc_emisor, factura.estado_consulta) == ("emitido", RUC, "pendiente")
    compra = filas[("RCE", "01", "F002", "7066")]
    assert (compra.rol, compra.ruc_emisor) == ("recibido", PROVEEDOR)
    lc = filas[("RCE", "04", "E001", "488")]
    assert (lc.rol, lc.ruc_emisor, lc.origen) == ("emitido", RUC, "lc")
    # Boletas de venta y sus notas: solo a pedido.
    for k in (("RVIE", "03", "B001", "5"), ("RVIE", "07", "BC01", "2")):
        assert filas[k].estado_consulta == "a_pedido"
        assert {a.estado for a in filas[k].archivos} == {"a_pedido"}
    assert sorted(a.tipo for a in factura.archivos) == ["cdr", "pdf", "xml"]
    # Lo que SUNAT no entrega (emisor sin RUC, recibo por honorarios...) queda para sustento manual.
    for k in (("RCE", "01", "E001", "9"), ("RCE", "02", "E001", "1")):
        assert filas[k].estado_consulta == "manual"
        assert [(a.tipo, a.estado) for a in filas[k].archivos] == [("pdf", "manual")]


def test_descarga_datos_y_archivos_con_el_cdr_del_xml(client, db_session, disco):
    a, _ = _empresa(client, db_session)
    _cargar_sire(db_session, a)
    cpe.sincronizar_lista(db_session, RUC)
    db_session.commit()
    sunat = FakeSunat(faltan={f"{PROVEEDOR}-01-F002-7066-2"})

    for c in cpe._pendientes(db_session, RUC).all():
        cpe.procesar_comprobante(db_session, sunat, c)

    factura = db_session.query(CpeComprobante).filter_by(serie="F001").one()
    assert factura.estado_consulta == "ok" and factura.datos["informacionItems"]
    archivos = {x.tipo: x for x in factura.archivos}
    assert {x.estado for x in archivos.values()} == {"ok"}
    # El CDR salio del ZIP del XML: no se pidio /03.
    assert (f"{RUC}-01-F001-303-1", "cdr") not in sunat.pedidos
    with zipfile.ZipFile(io.BytesIO(almacenamiento.leer_documento(archivos["cdr"].referencia))) as z:
        assert z.namelist() == ["R-c.xml"]
    assert archivos["pdf"].referencia == f"cpe/{RUC}/2026-11/{RUC}-01-F001-303-pdf.zip"
    assert len(archivos["pdf"].sha256) == 64 and archivos["pdf"].tamano > 0

    # SUNAT no lo tiene: no se piden sus archivos.
    compra = db_session.query(CpeComprobante).filter_by(serie="F002").one()
    assert compra.estado_consulta == "no_existe"
    assert {x.estado for x in compra.archivos} == {"no_existe"}
    assert (f"{PROVEEDOR}-01-F002-7066-2", "pdf") not in sunat.pedidos
    # Las boletas no se tocaron.
    assert db_session.query(CpeComprobante).filter_by(serie="B001").one().estado_consulta == "a_pedido"
    assert cpe._pendientes(db_session, RUC).count() == 0


def test_reintenta_los_500_y_sin_cdr_en_el_xml_pide_el_cdr(client, db_session, disco, monkeypatch):
    monkeypatch.setattr(cpe_sunat, "_dormir", lambda s: None)

    class Resp:
        def __init__(self, estado, cuerpo):
            self.status_code, self.text = estado, json.dumps(cuerpo)
            self._cuerpo = cuerpo

        def json(self):
            return self._cuerpo

    respuestas = {
        "/comprobantes/X": [Resp(500, {}), Resp(500, {}), Resp(200, {"comprobantes": [{"indEstadoCpe": "0"}]})],
        "/comprobantes/X/03": [Resp(422, {"msg": "No hay resultados"})],
        "/comprobantes/Y": [Resp(500, {})] * 8,
    }
    cliente = ClienteCpe("token-de-prueba")
    cliente.sesion.get = lambda url, timeout: respuestas[url.replace(cpe_sunat.API, "")].pop(0)
    assert cliente.comprobante("X") == {"indEstadoCpe": "0"}
    assert (cliente.llamadas, cliente.fallas) == (3, 2)
    with pytest.raises(NoExiste, match="No hay resultados"):
        cliente.archivo("X", "cdr")
    with pytest.raises(cpe_sunat.ErrorCpe, match="8 intentos"):
        cliente.comprobante("Y")
    assert cliente.sesion.headers["Authorization"] == "Bearer token-de-prueba"

    # XML sin CDR adentro: se pide el CDR aparte. Una falla queda en "error" y se reintenta despues.
    a, _ = _empresa(client, db_session)
    _sire(db_session, a, "V1", libro="RVIE", serie="F001", numero="10")
    db_session.commit()
    cpe.sincronizar_lista(db_session, RUC)
    db_session.commit()
    sunat = FakeSunat(sin_cdr_en_xml=True)
    original = sunat.archivo

    def pdf_falla(clave, tipo):
        if tipo == "pdf":
            raise cpe_sunat.ErrorCpe("SUNAT no respondió después de 8 intentos (último: 500)")
        return original(clave, tipo)

    sunat.archivo = pdf_falla
    c = db_session.query(CpeComprobante).one()
    cpe.procesar_comprobante(db_session, sunat, c)
    archivos = {x.tipo: x for x in c.archivos}
    assert (archivos["pdf"].estado, archivos["pdf"].intentos) == ("error", 1)
    assert archivos["xml"].estado == archivos["cdr"].estado == "ok"
    assert (f"{RUC}-01-F001-10-1", "cdr") in sunat.pedidos
    assert cpe._pendientes(db_session, RUC).count() == 1  # el PDF vuelve a intentarse
    archivos["pdf"].intentos = cpe.MAX_INTENTOS
    db_session.commit()
    assert cpe._pendientes(db_session, RUC).count() == 0


def test_token_sin_chrome(monkeypatch):
    monkeypatch.setattr(cpe_sunat, "descubrir_login", lambda tipo: {
        "ok": True, "accion_url": "https://api-seguridad.sunat.gob.pe/v1/clientessol/x/oauth2/j_security_check",
        "state": "s", "original_url": "o", "lang": "es-PE", "error": None})
    enviado = {}

    class Sesion:
        def __init__(self, login_url, opcion_url):
            self.headers, self.login_url, self.opcion_url = {}, login_url, opcion_url

        def post(self, url, data, timeout):
            enviado.update(data)
            return type("R", (), {"url": self.login_url, "text": ""})()

        def get(self, url, timeout):
            assert "code=11.38.1.1.1" in url
            return type("R", (), {"url": self.opcion_url})()

    ok = ("https://e-menu.sunat.gob.pe/cl-ti-itmenu/MenuInternet.htm?pestana=*",
          "https://e-factura.sunat.gob.pe/app/contribuyentems/servicio/consultacpe/consulta/loader/nuevaconsulta.html?token=abc.def.ghi")
    monkeypatch.setattr(cpe_sunat.requests, "Session", lambda: Sesion(*ok))
    assert cpe_sunat.obtener_token(RUC, "USUARIO", "clave") == "abc.def.ghi"
    assert (enviado["custom_ruc"], enviado["j_username"], enviado["j_password"]) == (RUC, "USUARIO", "clave")
    # Clave de 13 y usuario en minusculas: SUNAT recibe lo mismo que desde su formulario (12 y mayusculas).
    cpe_sunat.obtener_token(RUC, "usuario", "Abcdefghijk1*")
    assert (enviado["j_username"], enviado["j_password"]) == ("USUARIO", "Abcdefghijk1")

    rechazo = ("https://api-seguridad.sunat.gob.pe/v1/clientessol/x/oauth2/login?state=s", "")
    monkeypatch.setattr(cpe_sunat.requests, "Session", lambda: Sesion(*rechazo))
    with pytest.raises(ErrorIngreso) as e:
        cpe_sunat.obtener_token(RUC, "USUARIO", "mala")
    assert e.value.rechazada


def test_pantalla_solo_con_clave_validada_y_boleta_a_pedido(client, db_session, disco, monkeypatch):
    a, ha = _empresa(client, db_session)
    b, hb = _empresa(client, db_session, "b@example.com", "Estudio B", validar=False)
    _, hc = _empresa(client, db_session, "c@example.com", "Estudio C")
    _cargar_sire(db_session, a)

    r = client.get(f"/empresas/{a}/comprobantes?periodo=2026-11&libro=RVIE", headers=ha)
    assert r.status_code == 200, r.text
    lista = r.json()["comprobantes"]
    assert [(c["serie"], c["estado_consulta"]) for c in lista] == [("B001", "a_pedido"), ("BC01", "a_pedido"), ("F001", "pendiente")]
    # El otro estudio con el mismo RUC no ve nada hasta que su clave entre bien.
    assert client.get(f"/empresas/{b}/comprobantes?periodo=2026-11", headers=hb).status_code == 403
    _validar(db_session, b)
    assert len(client.get(f"/empresas/{b}/comprobantes?periodo=2026-11", headers=hb).json()["comprobantes"]) == 7
    # Un estudio sin esa empresa: 404.
    boleta = lista[0]["id"]
    assert client.get(f"/empresas/{a}/comprobantes/{boleta}", headers=hc).status_code == 404
    assert client.get(f"/empresas/{a}/comprobantes?periodo=2026-1", headers=ha).status_code == 422

    sunat = FakeSunat()
    monkeypatch.setattr(cpe, "cliente_del_ruc", lambda db, ruc, renovar=False, intentos=None: sunat)
    r = client.post(f"/empresas/{b}/comprobantes/{boleta}/descargar", headers=hb)
    assert r.status_code == 200, r.text
    assert r.json()["estado_consulta"] == "ok" and r.json()["detalle"]["estado"] == "Activo"
    assert len(r.json()["detalle"]["items"]) == 1
    assert {x["estado"] for x in r.json()["archivos"]} == {"ok"}

    r = client.get(f"/empresas/{a}/comprobantes/{boleta}/archivos/pdf", headers=ha)
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/zip" and r.content[:2] == b"PK"
    r = client.get(f"/empresas/{a}/comprobantes/{boleta}/archivos/pdf?suelto=true", headers=ha)
    assert r.headers["content-type"] == "application/pdf" and r.content == b"%PDF"
    r = client.get(f"/empresas/{a}/comprobantes/{boleta}/archivos/xml?suelto=true", headers=ha)
    assert r.content == b"<Invoice/>" and "attachment" in r.headers["content-disposition"]
    assert client.get(f"/empresas/{a}/comprobantes/{boleta}/archivos/cdr?suelto=true", headers=ha).content == b"<CDR/>"
    assert client.get(f"/empresas/{a}/comprobantes/{lista[2]['id']}/archivos/pdf", headers=ha).status_code == 404

    def sin_ingreso(db, ruc, renovar=False, intentos=None):
        raise ErrorIngreso("SUNAT no aceptó el usuario o la Clave SOL", rechazada=True)

    monkeypatch.setattr(cpe, "cliente_del_ruc", sin_ingreso)
    r = client.post(f"/empresas/{a}/comprobantes/{lista[2]['id']}/descargar", headers=ha)
    assert r.status_code == 502 and "Clave SOL" in r.json()["detail"]


def test_cadena_nocturna(client, db_session, disco, monkeypatch):
    monkeypatch.setattr(cpe, "SessionLocal", sessionmaker(bind=db_session.get_bind(), autoflush=False))
    monkeypatch.setattr(cpe, "_periodo_desde", lambda meses, hoy=None: "2026-10")
    a, _ = _empresa(client, db_session)
    _cargar_sire(db_session, a)
    _sire(db_session, a, "VIEJO", libro="RVIE", serie="F001", numero="1", periodo="2026-01")  # fuera de los 2 meses
    db_session.commit()

    # Sin la Liquidacion en vivo activada no se baja nada.
    assert cpe.encolar_descargas_nocturnas()["rucs"] == 0
    _activar_liquidacion(db_session, a)
    r = cpe.encolar_descargas_nocturnas()
    assert (r["rucs"], r["nuevos"], r["pendientes"], r["cadena_encolada"]) == (1, 7, 3, True)
    assert cola_comprobantes.count == 1
    assert cpe.encolar_descargas_nocturnas()["cadena_encolada"] is False  # ya hay una cadena viva

    sunat = FakeSunat()
    monkeypatch.setattr(cpe, "cliente_del_ruc", lambda db, ruc, renovar=False, intentos=None: sunat)
    r = cpe.procesar_pendientes()
    assert r["sigue"] is False and r["rucs"][0]["hechos"] == 3
    assert not redis_conn.exists(cpe.CLAVE_CADENA)
    assert cola_comprobantes.count == 1  # no se encolo otro eslabon
    db_session.expire_all()
    assert db_session.query(CpeArchivo).filter_by(estado="ok").count() == 9

    # Un RUC que no puede entrar se salta unas horas y la cadena termina.
    _sire(db_session, a, "V9", libro="RVIE", serie="F001", numero="99")
    db_session.commit()
    cpe.encolar_descargas()

    def sin_ingreso(db, ruc, renovar=False, intentos=None):
        raise ErrorIngreso("SUNAT no aceptó el usuario o la Clave SOL", rechazada=True)

    monkeypatch.setattr(cpe, "cliente_del_ruc", sin_ingreso)
    r = cpe.procesar_pendientes()
    assert r["sigue"] is False and "Clave SOL" in r["rucs"][0]["error"]
    assert redis_conn.exists(cpe.CLAVE_PAUSA.format(ruc=RUC))
    assert date(2026, 11, 5) == db_session.query(CpeComprobante).filter_by(numero="99").one().fecha_emision


def test_antiguo_y_emisor_que_siempre_falla(client, db_session, disco, monkeypatch):
    monkeypatch.setattr(cpe_sunat, "_dormir", lambda s: None)

    class Resp:
        status_code, text = 422, ""

        def json(self):
            return {"cod": "422", "errors": [{"codError": "112", "desError": "Fecha de emisión mayor a 12 meses"}]}

    cliente = ClienteCpe("t")
    cliente.sesion.get = lambda url, timeout: Resp()
    with pytest.raises(cpe_sunat.Antiguo, match="mayor a 12 meses"):
        cliente.comprobante("X")

    monkeypatch.setattr(cpe, "SessionLocal", sessionmaker(bind=db_session.get_bind(), autoflush=False))
    a, _ = _empresa(client, db_session)
    for n in range(1, 5):  # 4 compras del mismo emisor, que SUNAT nunca responde
        _sire(db_session, a, f"C{n}", serie="FV11", numero=str(n))
    _sire(db_session, a, "VIEJA", libro="RVIE", serie="F001", numero="1")
    db_session.commit()
    cpe.sincronizar_lista(db_session, RUC)
    db_session.commit()

    class Sunat(FakeSunat):
        def comprobante(self, clave):
            if clave.startswith(PROVEEDOR):
                self.pedidos.append((clave, "datos"))
                raise cpe_sunat.ErrorCpe("SUNAT no respondió después de 8 intentos (último: 500)")
            raise cpe_sunat.Antiguo("Fecha de emisión mayor a 12 meses")

    sunat = Sunat()
    monkeypatch.setattr(cpe, "cliente_del_ruc", lambda db, ruc, renovar=False, intentos=None: sunat)

    def sin_consulta_anterior(db, ruc):
        raise ErrorIngreso("SUNAT no respondió al ingresar")

    monkeypatch.setattr(cpe, "consulta_anterior_del_ruc", sin_consulta_anterior)
    r = cpe.procesar_ruc(db_session, RUC, cpe.time.time() + 60)
    assert len([p for p in sunat.pedidos if p[0].startswith(PROVEEDOR)]) == 2  # tras 2 fallas, el resto espera
    vieja = db_session.query(CpeComprobante).filter_by(serie="F001").one()
    assert vieja.estado_consulta == "antiguo" and {x.estado for x in vieja.archivos} == {"antiguo"}
    assert r["avances"] == 1

    # Un eslabon sin nada resuelto no se vuelve a encolar.
    cpe.iniciar_cadena()
    antes = cola_comprobantes.count
    r = cpe.procesar_pendientes()
    assert r["sigue"] is False and cola_comprobantes.count == antes
    assert not redis_conn.exists(cpe.CLAVE_CADENA)


def test_detalle_ordena_el_json_de_sunat():
    ose = {
        "datosEmisor": {"numRuc": PROVEEDOR, "desRazonSocialEmis": "PROVEEDOR SAC", "desDirEmis": "AV. LIMA 1"},
        "datosReceptor": {"codDocIdeRecep": "6", "numDocIdeRecep": RUC, "desRazonSocialRecep": "CLIENTE SAC"},
        "fecEmision": "05/11/2026", "codMoneda": "PEN", "indEstadoCpe": "2", "desMtoTotalLetras": "CIENTO DIECIOCHO",
        "informacionItems": [{"cntItems": "2", "desUnidadMedida": "UNIDAD", "desItem": "Cable", "mtoValUnitario": 50,
                              "mtoImpTotal": "118.00"}],
        "procedenciaMasiva": {"mtoTotalValVentaGrabado": 100, "mtoSumIGV": "18.00", "mtoSumISC": 0,
                              "mtoImporteTotal": 118},
        "informacionDocumentosRelacionados": [{"codCpeRel": "01", "numSerieDocRel": "F001", "numDocRel": "9"}],
    }
    d = cpe.detalle_de(ose)
    assert d["emisor"]["nombre"] == "PROVEEDOR SAC" and d["receptor"]["numero"] == RUC
    assert d["estado"] == "Anulado o revertido" and d["total"] == 118
    assert d["items"][0] | {} == {"cantidad": 2.0, "unidad": "UNIDAD", "codigo": "", "descripcion": "Cable",
                                  "valor_unitario": 50.0, "descuento": None, "icbper": None, "importe": 118.0}
    assert d["totales"] == [{"etiqueta": "Op. gravadas", "monto": 100.0}, {"etiqueta": "IGV", "monto": 18.0}]
    assert d["relacionados"][0]["serie"] == "F001"
    # Emitido en el portal de SUNAT: los totales vienen en otro bloque.
    portal = cpe.detalle_de({"procedenciaIndivual": {"mtoOpGravado": 50, "mtoIGV": 9, "mtoImporteTotal": 59}})
    assert [t["etiqueta"] for t in portal["totales"]] == ["Op. gravadas", "IGV"] and portal["total"] == 59
    assert cpe.detalle_de({}) is None


def test_zip_del_mes_y_bajar_lo_que_falta(client, db_session, disco, monkeypatch):
    a, ha = _empresa(client, db_session)
    _cargar_sire(db_session, a)
    base = f"/empresas/{a}/comprobantes"
    assert client.get(f"{base}?periodo=2026-11", headers=ha).json()["pendientes"] == 3
    # Nada bajado todavia: no hay ZIP.
    assert client.get(f"{base}/zip?periodo=2026-11", headers=ha).status_code == 404

    sunat = FakeSunat(faltan={clave_comprobante(PROVEEDOR, "01", "F002", "7066", "recibido")})

    class Falla(FakeSunat):
        def archivo(self, clave, tipo):
            if tipo == "pdf" and "-04-" in clave:
                raise cpe_sunat.ErrorCpe("SUNAT no respondió después de 8 intentos (último: 500)")
            return sunat.archivo(clave, tipo)

    monkeypatch.setattr(cpe, "cliente_del_ruc", lambda db, ruc, renovar=False, intentos=None: Falla(faltan=sunat.faltan))
    for c in db_session.query(CpeComprobante).all():
        cpe.procesar_comprobante(db_session, Falla(faltan=sunat.faltan), c)
    lc = db_session.query(CpeComprobante).filter_by(tipo="04").one()
    pdf_lc = next(x for x in lc.archivos if x.tipo == "pdf")
    pdf_lc.intentos = cpe.MAX_INTENTOS  # ya agoto sus intentos
    db_session.commit()

    r = client.get(f"{base}/zip?periodo=2026-11", headers=ha)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        nombres = sorted(z.namelist())
        resumen = z.read("resumen.csv").decode("utf-8-sig").splitlines()
    # Factura emitida (F001) y la LC sin PDF: cada archivo una vez, el CDR del XML no se repite.
    assert nombres == ["Compras/R-c.xml", "Compras/c.xml", "Ventas/R-c.xml", "Ventas/c.pdf", "Ventas/c.xml",
                       "resumen.csv"]
    assert len(resumen) == 1 + 7 and any(";F002;7066;" in f and f.endswith(";no_existe;no_existe;no_existe")
                                         for f in resumen)
    r = client.get(f"{base}/zip?periodo=2026-11&libro=RCE", headers=ha)
    assert r.status_code == 200 and "compras" in r.headers["content-disposition"]

    # "Bajar lo que falta": reintenta el PDF que fallo aunque haya agotado sus intentos y arranca la cadena.
    r = client.post(f"{base}/bajar?periodo=2026-11", headers=ha)
    assert r.status_code == 200, r.text
    # La boleta de venta del mes queda anotada para el pedido masivo.
    assert r.json() == {"pendientes": 1, "bajando": True, "sin_ingreso": False, "masivo": True,
                        "masivo_estado": "en_cola"}
    assert redis_conn.sismember(cpe.CLAVE_PRIORIDAD, RUC)
    assert cola_comprobantes.count == 1 and redis_conn.exists(cpe.CLAVE_CADENA)
    db_session.expire_all()
    assert (pdf_lc.estado, pdf_lc.intentos) == ("pendiente", 0)
    assert client.get(f"{base}?periodo=2026-11", headers=ha).json()["bajando"] is True
    assert client.post(f"{base}/bajar?periodo=2026-1", headers=ha).status_code == 422


def test_panel_del_modulo_comprobantes(client, db_session, disco, monkeypatch):
    a, ha = _empresa(client, db_session)
    b, hb = _empresa(client, db_session, "b@example.com", "Estudio B", validar=False)
    _cargar_sire(db_session, a)
    client.get(f"/empresas/{a}/comprobantes?periodo=2026-11", headers=ha)  # arma la lista
    sunat = FakeSunat(faltan={clave_comprobante(PROVEEDOR, "01", "F002", "7066", "recibido")})
    factura = db_session.query(CpeComprobante).filter_by(serie="F001").one()
    cpe.procesar_comprobante(db_session, sunat, factura)
    for c in db_session.query(CpeComprobante).filter_by(serie="F002").all():
        cpe.procesar_comprobante(db_session, sunat, c)

    # El modulo solo muestra las empresas con la Liquidacion en vivo activada.
    assert client.get("/comprobantes/resumen?periodo=2026-11", headers=ha).json()["empresas"] == []
    _activar_liquidacion(db_session, a, b)
    r = client.get("/comprobantes/resumen?periodo=2026-11", headers=ha)
    assert r.status_code == 200, r.text
    (fila,) = r.json()["empresas"]
    assert fila["empresa_id"] == a and fila["clave_validada"] is True
    # F001 listo; boleta y nota de boleta a pedido; F002 no esta en SUNAT; la LC por bajar.
    assert (fila["total"], fila["listos"], fila["a_pedido"], fila["sin_sunat"], fila["por_bajar"]) == (7, 1, 2, 1, 1)
    assert fila["sin_sustento"] == 2
    # Que esta haciendo el robot con cada empresa ahora.
    assert (fila["actividad"], fila["masivo_estado"]) == (None, None)
    redis_conn.set(cpe.CLAVE_CADENA, "1")
    redis_conn.sadd(cpe.CLAVE_MASIVOS, f"{RUC}:2026-11")
    actividad = lambda: client.get("/comprobantes/resumen?periodo=2026-11", headers=ha).json()["empresas"][0]
    assert (actividad()["actividad"], actividad()["masivo_estado"]) == ("en_cola", "en_cola")  # la LC por bajar
    redis_conn.set(cpe.CLAVE_TRABAJANDO, RUC)
    redis_conn.set(cpe.CLAVE_PEDIDO.format(ruc=RUC, periodo="2026-11"), "123")
    assert (actividad()["actividad"], actividad()["masivo_estado"]) == ("trabajando", "preparando")
    redis_conn.set(cpe.CLAVE_PAUSA.format(ruc=RUC), "1")
    assert actividad()["actividad"] == "pausa" and actividad()["sin_ingreso"] is True
    redis_conn.delete(cpe.CLAVE_CADENA)
    redis_conn.delete(cpe.CLAVE_PAUSA.format(ruc=RUC))
    assert actividad()["actividad"] is None  # sin cadena no hay nadie trabajando

    # Otro estudio con el mismo RUC y la clave sin validar: ve la empresa, pero sin cifras.
    (otra,) = client.get("/comprobantes/resumen?periodo=2026-11", headers=hb).json()["empresas"]
    assert otra["empresa_id"] == b and otra["clave_validada"] is False and otra["total"] == 0
    assert client.get("/comprobantes/resumen?periodo=2026-13x", headers=ha).status_code == 422


def test_sustento_manual_adjuntar_y_quitar(client, db_session, disco, monkeypatch):
    a, ha = _empresa(client, db_session)
    _activar_liquidacion(db_session, a)
    _cargar_sire(db_session, a)
    base = f"/empresas/{a}/comprobantes"
    lista = client.get(f"{base}?periodo=2026-11&libro=RCE", headers=ha).json()["comprobantes"]
    rh = next(c for c in lista if c["tipo"] == "02")
    factura = next(c for c in lista if c["serie"] == "F002")
    assert rh["estado_consulta"] == "manual" and rh["puede_adjuntar"] is True
    assert factura["puede_adjuntar"] is False  # su PDF lo da SUNAT

    # Un manual no se pide a SUNAT.
    assert client.post(f"{base}/{rh['id']}/descargar", headers=ha).status_code == 400
    # Solo PDF, JPG o PNG.
    r = client.post(f"{base}/{rh['id']}/adjunto", headers=ha, files={"archivo": ("nota.txt", b"hola", "text/plain")})
    assert r.status_code == 400 and "PDF" in r.json()["detail"]
    assert client.post(f"{base}/{factura['id']}/adjunto", headers=ha,
                       files={"archivo": ("f.pdf", b"%PDF-1.4 x", "application/pdf")}).status_code == 400

    r = client.post(f"{base}/{rh['id']}/adjunto", headers=ha, files={"archivo": ("recibo.pdf", b"%PDF-1.4 rh", "application/pdf")})
    assert r.status_code == 200, r.text
    (pdf,) = r.json()["archivos"]
    assert (pdf["estado"], pdf["adjunto"]) == ("ok", True) and r.json()["puede_adjuntar"] is True
    r = client.get(f"{base}/{rh['id']}/archivos/pdf?suelto=true", headers=ha)
    assert r.headers["content-type"] == "application/pdf" and r.content == b"%PDF-1.4 rh"
    # Entra al ZIP del mes y al panel como completo.
    r = client.get(f"{base}/zip?periodo=2026-11", headers=ha)
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        assert f"Compras/{PROVEEDOR}-02-E001-1.pdf" in z.namelist()
    (fila,) = client.get("/comprobantes/resumen?periodo=2026-11", headers=ha).json()["empresas"]
    assert (fila["listos"], fila["sin_sustento"]) == (1, 1)

    r = client.delete(f"{base}/{rh['id']}/adjunto", headers=ha)
    assert r.status_code == 200 and r.json()["archivos"][0]["estado"] == "manual"
    assert client.delete(f"{base}/{rh['id']}/adjunto", headers=ha).status_code == 400


# Reporte de la consulta anterior (ol-ti-itconscpegem), con la forma real y datos ficticios.
REPORTE_HTML = """<html><body><table>
<tr><td><b>REPORTE DE COMPROBANTE ELECTR&Oacute;NICO</b></td></tr>
<tr><td><b>DATOS DEL COMPROBANTE:</b></td></tr>
<tr><td><table><tr><td>TIPO DE COMPROBANTE </td><td>: Factura </td><td></td><td>N&Uacute;MERO </td><td>: FV11-00000001 </td></tr>
<tr><td>FECHA DE EMISI&Oacute;N </td><td>: 2026-11-02 </td><td></td><td>MONEDA </td><td>: DOLAR AMERICANO </td></tr></table></td></tr>
<tr><td><b>DATOS DEL EMISOR:</b></td></tr>
<tr><td><table><tr><td>RUC </td><td>: 20888888881</td></tr><tr><td>RAZ&Oacute;N SOCIAL </td><td>: BANCO DEMO SA</td></tr>
<tr><td>DOMICILIO FISCAL</td><td>: AV. DEMO 1</td></tr></table></td></tr>
<tr><td><b>DATOS DEL CLIENTE:</b></td></tr>
<tr><td><table><tr><td>TIPO DE DOCUMENTO </td><td>: RUC </td></tr><tr><td>NUMERO DE DOCUMENTO </td><td>: 20494056934 </td></tr>
<tr><td>RAZ&Oacute;N SOCIAL </td><td>: CLIENTE DEMO SAC </td></tr></table></td></tr>
<tr><td><b>DETALLE:</b></td></tr>
<tr><td><table>
<tr><td><b>Cant.<br>(a)</b></td><td><b>U.M.</b></td><td><b>C&oacute;digo</b></td><td><b>Descripci&oacute;n</b></td>
<td><b>Valor Unit.</b></td><td><b>Precio Unit.</b></td><td><b>Valor V.</b></td><td><b>ICBPER</b></td></tr>
<tr><td> 1.00</td><td> UNIDAD</td><td></td><td>COMISION &lt;script&gt;x&lt;/script&gt;</td><td>69.00</td><td>69.00</td><td>69.00</td><td>0.00</td></tr>
</table></td></tr>
<tr><td><table><tr><td class="gamma"><b>Total valor venta inafecto</b></td><td class="totales">&#36; &nbsp; 69.00</td></tr>
<tr><td class="gamma"><b>Sumatoria IGV</b></td><td class="totales">&#36; &nbsp; 0</td></tr>
<tr><td class="gamma"><b>Importe total</b></td><td class="totales">&#36; &nbsp; 69.00</td></tr></table></td></tr>
<tr><td><table><tr><td class="gamma"><b>LEYENDA</b></td></tr><tr><td>-Giros y Transferencias</td></tr><tr><td>-</td></tr></table></td></tr>
</table></body></html>"""


def test_consulta_anterior_lee_la_busqueda_y_el_reporte():
    assert cpe_anterior.tipo_consulta("recibido", "01", "FV11") == "11"
    assert cpe_anterior.tipo_consulta("recibido", "07", "FC01") == "14"
    assert cpe_anterior.tipo_consulta("emitido", "03", "B001") == "17"
    assert cpe_anterior.tipo_consulta("emitido", "07", "BC01") == "20"
    assert cpe_anterior.tipo_consulta("recibido", "03", "B001") is None  # boletas recibidas: no estan aqui
    assert cpe_anterior.tipo_consulta("recibido", "50", "118") is None

    fila = json.dumps({"codeError": 0, "data": json.dumps([{"indEstado": "0", "estadoDesc": "Activo", "nroSerie": "FV11"}])})
    assert cpe_anterior.leer_fila(f"<html><body><textarea>{fila}</textarea></body></html>")[0]["indEstado"] == "0"
    vacio = json.dumps({"codeError": 1, "messageError": "No existe el comprobante consultado"})
    assert cpe_anterior.leer_fila(f"<textarea>{vacio}</textarea>") == []
    with pytest.raises(cpe_sunat.ErrorCpe):
        cpe_anterior.leer_fila("<html>Error</html>")

    d = cpe_anterior.leer_reporte(REPORTE_HTML)
    assert d["emisor"] == {"ruc": PROVEEDOR, "nombre": "BANCO DEMO SA", "nombre_comercial": "", "direccion": "AV. DEMO 1"}
    assert d["receptor"]["numero"] == RUC and d["receptor"]["nombre"] == "CLIENTE DEMO SAC"
    assert (d["fecha"], d["moneda"], d["numero"], d["total"]) == ("02/11/2026", "USD", "FV11-00000001", 69.0)
    assert d["items"][0]["cantidad"] == 1.0 and d["items"][0]["importe"] == 69.0
    assert d["totales"] == [{"etiqueta": "Total valor venta inafecto", "monto": 69.0}]
    assert d["observacion"] == "Giros y Transferencias"
    pagina = cpe_anterior.html_reporte(d, "FV11-1")
    assert b"<script" not in pagina and b"&lt;script&gt;" in pagina and b"validez tributaria" in pagina
    with pytest.raises(cpe_sunat.ErrorCpe):
        cpe_anterior.leer_reporte("<html>Sesion vencida</html>")


def test_rescate_por_la_consulta_anterior(client, db_session, disco, monkeypatch):
    a, ha = _empresa(client, db_session)
    for n in range(1, 6):  # 5 compras de un emisor que la API nunca responde (como el BCP)
        _sire(db_session, a, f"C{n}", serie="FV11", numero=str(n))
    db_session.commit()
    cpe.sincronizar_lista(db_session, RUC)
    db_session.commit()

    class Sunat(FakeSunat):
        def comprobante(self, clave):
            self.pedidos.append((clave, "datos"))
            raise cpe_sunat.ErrorCpe("SUNAT no respondió después de 8 intentos (último: 500)")

    class Anterior:
        def __init__(self):
            self.pedidos = []

        def reporte(self, rol, ruc_emisor, tipo, serie, numero):
            self.pedidos.append((rol, ruc_emisor, tipo, serie, numero))
            if numero == "5":
                return None  # tampoco esta en la consulta anterior
            return cpe_anterior.leer_reporte(REPORTE_HTML) | {"estado": "Activo", "ind_estado": "0"}

    sunat, anterior, abiertas = Sunat(), Anterior(), []
    monkeypatch.setattr(cpe, "cliente_del_ruc", lambda db, ruc, renovar=False, intentos=None: sunat)
    monkeypatch.setattr(cpe, "consulta_anterior_del_ruc", lambda db, ruc: abiertas.append(ruc) or anterior)
    r = cpe.procesar_ruc(db_session, RUC, cpe.time.time() + 60)
    assert abiertas == [RUC]  # se abre una sola vez por eslabon
    assert len(sunat.pedidos) == 2  # tras 2 fallas, el resto del emisor va directo a la consulta anterior
    assert len(anterior.pedidos) == 5 and anterior.pedidos[0] == ("recibido", PROVEEDOR, "01", "FV11", "1")
    assert r["rescatados"] == 4 and r["avances"] == 4

    db_session.expire_all()
    c1 = db_session.query(CpeComprobante).filter_by(numero="1").one()
    assert (c1.estado_consulta, c1.estado_sunat) == ("reporte", "0")
    assert c1.reintentos_reporte == 0 and c1.reintentar_en is not None  # provisional: se vuelve a pedir
    archivos = {x.tipo: x for x in c1.archivos}
    assert archivos["pdf"].estado == "ok" and cpe.es_reporte(archivos["pdf"])
    assert archivos["xml"].estado == archivos["cdr"].estado == "no_existe"
    assert db_session.query(CpeComprobante).filter_by(numero="5").one().estado_consulta != "reporte"

    base = f"/empresas/{a}/comprobantes"
    lista = client.get(f"{base}?periodo=2026-11", headers=ha).json()["comprobantes"]
    item = next(x for x in lista if x["numero"] == "1")
    pdf = next(x for x in item["archivos"] if x["tipo"] == "pdf")
    assert pdf["reporte"] is True and pdf["adjunto"] is False and item["puede_adjuntar"] is True
    detalle = client.get(f"{base}/{item['id']}", headers=ha).json()["detalle"]
    assert detalle["de_reporte"] is True and detalle["total"] == 69.0 and detalle["estado"] == "Activo"
    r = client.get(f"{base}/{item['id']}/archivos/pdf?suelto=true", headers=ha)
    assert r.headers["content-type"].startswith("text/html") and r.headers["content-security-policy"] == "sandbox"
    assert b"<script" not in r.content and b"BANCO DEMO SA" in r.content

    # Cuenta como completo en el panel y va al ZIP.
    _activar_liquidacion(db_session, a)
    (fila,) = client.get("/comprobantes/resumen?periodo=2026-11", headers=ha).json()["empresas"]
    assert (fila["listos"], fila["por_bajar"]) == (4, 1)
    r = client.get(f"{base}/zip?periodo=2026-11", headers=ha)
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        assert f"Compras/{PROVEEDOR}-01-FV11-1-reporte-sunat.html" in z.namelist()
        assert ";reporte;no_existe;no_existe" in z.read("resumen.csv").decode("utf-8")

    # El estudio puede adjuntar el PDF original; si lo quita, vuelve el reporte.
    r = client.post(f"{base}/{item['id']}/adjunto", headers=ha, files={"archivo": ("bcp.pdf", b"%PDF-1.4 bcp", "application/pdf")})
    assert r.status_code == 200, r.text
    pdf = next(x for x in r.json()["archivos"] if x["tipo"] == "pdf")
    assert pdf["adjunto"] is True and pdf["reporte"] is False
    r = client.delete(f"{base}/{item['id']}/adjunto", headers=ha)
    pdf = next(x for x in r.json()["archivos"] if x["tipo"] == "pdf")
    assert r.status_code == 200 and pdf["estado"] == "ok" and pdf["reporte"] is True


class Resp:
    def __init__(self, estado, cuerpo):
        self.status_code, self.text, self._cuerpo = estado, json.dumps(cuerpo), cuerpo

    def json(self):
        return self._cuerpo


def _ubl(serie, numero, total="118.00"):
    """XML UBL 2.1 de una boleta, con la forma de los que entrega el pedido masivo (datos ficticios)."""
    return f"""<?xml version="1.0" encoding="ISO-8859-1" standalone="no"?>
<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
 xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
 xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"
 xmlns:ext="urn:oasis:names:specification:ubl:schema:xsd:CommonExtensionComponents-2"
 xmlns:ds="http://www.w3.org/2000/09/xmldsig#">
<ext:UBLExtensions><ext:UBLExtension><ext:ExtensionContent><ds:Signature Id="SUNAT"><ds:SignedInfo>
<ds:Reference URI=""><ds:DigestValue>abc</ds:DigestValue></ds:Reference></ds:SignedInfo></ds:Signature>
</ext:ExtensionContent></ext:UBLExtension></ext:UBLExtensions>
<cbc:UBLVersionID>2.1</cbc:UBLVersionID><cbc:CustomizationID>2.0</cbc:CustomizationID>
<cbc:ID>{serie}-{numero}</cbc:ID><cbc:IssueDate>2026-11-05</cbc:IssueDate><cbc:InvoiceTypeCode>03</cbc:InvoiceTypeCode>
<cbc:Note languageLocaleID="1000">CIENTO DIECIOCHO Y 00/100 SOLES</cbc:Note>
<cbc:DocumentCurrencyCode>PEN</cbc:DocumentCurrencyCode>
<cac:AccountingSupplierParty><cac:Party><cac:PartyIdentification><cbc:ID schemeID="6">{RUC}</cbc:ID></cac:PartyIdentification>
<cac:PartyName><cbc:Name>DEMO</cbc:Name></cac:PartyName><cac:PartyLegalEntity><cbc:RegistrationName>EMPRESA DEMO SAC</cbc:RegistrationName>
<cac:RegistrationAddress><cac:AddressLine><cbc:Line>AV. DEMO 1</cbc:Line></cac:AddressLine></cac:RegistrationAddress>
</cac:PartyLegalEntity></cac:Party></cac:AccountingSupplierParty>
<cac:AccountingCustomerParty><cac:Party><cac:PartyIdentification><cbc:ID schemeID="1">10203040</cbc:ID></cac:PartyIdentification>
<cac:PartyLegalEntity><cbc:RegistrationName>CLIENTE DEMO ÑANDÚ</cbc:RegistrationName></cac:PartyLegalEntity></cac:Party></cac:AccountingCustomerParty>
<cac:TaxTotal><cbc:TaxAmount currencyID="PEN">18.00</cbc:TaxAmount><cac:TaxSubtotal>
<cbc:TaxableAmount currencyID="PEN">100.00</cbc:TaxableAmount><cbc:TaxAmount currencyID="PEN">18.00</cbc:TaxAmount>
<cac:TaxCategory><cac:TaxScheme><cbc:ID>1000</cbc:ID><cbc:Name>IGV</cbc:Name></cac:TaxScheme></cac:TaxCategory>
</cac:TaxSubtotal></cac:TaxTotal>
<cac:LegalMonetaryTotal><cbc:LineExtensionAmount currencyID="PEN">100.00</cbc:LineExtensionAmount>
<cbc:PayableAmount currencyID="PEN">{total}</cbc:PayableAmount></cac:LegalMonetaryTotal>
<cac:InvoiceLine><cbc:ID>1</cbc:ID><cbc:InvoicedQuantity unitCode="NIU">2</cbc:InvoicedQuantity>
<cbc:LineExtensionAmount currencyID="PEN">100.00</cbc:LineExtensionAmount>
<cac:TaxTotal><cbc:TaxAmount currencyID="PEN">18.00</cbc:TaxAmount></cac:TaxTotal>
<cac:Item><cbc:Description>Zapatilla</cbc:Description><cac:SellersItemIdentification><cbc:ID>Z1</cbc:ID></cac:SellersItemIdentification></cac:Item>
<cac:Price><cbc:PriceAmount currencyID="PEN">50.00</cbc:PriceAmount></cac:Price></cac:InvoiceLine>
</Invoice>""".encode("iso-8859-1")


def test_cliente_de_pedidos_masivos(monkeypatch):
    monkeypatch.setattr(cpe_sunat, "_dormir", lambda s: None)
    cliente, enviados = ClienteCpe("t"), []

    def post(url, timeout, json):
        enviados.append((url, json))
        return Resp(200, {"numRuc": RUC, "numPedido": "202612070001", "cntMesesMasivos": 6})

    cliente.sesion.post = post
    assert cliente.crear_pedido(RUC, "03", date(2026, 11, 1), date(2026, 11, 30)) == "202612070001"
    url, cuerpo = enviados[0]
    assert url == f"{cpe_sunat.API}/comprobantes/{RUC}/pedidos"
    assert cuerpo["fecEmision"] == "01/11/2026-30/11/2026" and cuerpo["codCpe"] == "03"
    assert (cuerpo["codTipoConsulta"], cuerpo["codFiltroCpe"], cuerpo["indPedido"], cuerpo["codTipDesc"]) == ("2", "1", "1", "1")

    def get(url, timeout, params):
        if url.endswith("/resultado"):
            assert params["numPorPagina"] == 20  # SUNAT rechaza 10 (codError 210)
            return Resp(200, {"cntTotalReg": 1, "pedidos": [{"numPeticion": "202612070001", "codEstPedido": "3"}]})
        assert params == {"idNomArcPedido": "arch-1", "indNube": "0"}
        return Resp(200, {"nomArchivo": "x.zip", "valArchivo": base64.b64encode(b"PK-zip").decode()})

    cliente.sesion.get = get
    assert cliente.lista_pedidos(RUC)[0]["codEstPedido"] == "3"
    assert cliente.descarga_pedido(RUC, "arch-1") == b"PK-zip"
    # SUNAT no acepta el pedido (p. ej. 10 pendientes): error claro, no "no existe".
    cliente.sesion.post = lambda url, timeout, json: Resp(422, {"errors": [{"codError": "150", "desError": "Tiene 10 pedidos pendientes"}]})
    with pytest.raises(cpe_sunat.ErrorCpe, match="no aceptó el pedido masivo: Tiene 10"):
        cliente.crear_pedido(RUC, "03", date(2026, 11, 1), date(2026, 11, 30))


def test_boletas_por_tamano_y_pedido_masivo(client, db_session, disco, monkeypatch):
    monkeypatch.setattr(cpe, "UMBRAL_BOLETAS_NOCHE", 2)
    monkeypatch.setattr(cpe, "SessionLocal", sessionmaker(bind=db_session.get_bind(), autoflush=False))
    monkeypatch.setattr(cpe, "_periodo_desde", lambda meses, hoy=None: "2026-10")
    a, ha = _empresa(client, db_session)
    _activar_liquidacion(db_session, a)
    for n in (1, 2, 3):  # noviembre: 3 boletas, mas que el umbral -> pedido masivo
        _sire(db_session, a, f"B{n}", libro="RVIE", tipo="03", serie="EB01", numero=str(n), doc_contraparte="10203040",
              fecha_emision=f"2026-11-0{n}")
    _sire(db_session, a, "NB", libro="RVIE", tipo="07", serie="BC01", numero="1")  # su nota: a pedido
    _sire(db_session, a, "OCT", libro="RVIE", tipo="03", serie="EB01", numero="900", periodo="2026-10",
          fecha_emision="2026-10-10")  # octubre: 1 boleta -> se baja de noche, una por una
    db_session.commit()

    sunat = FakeSunat()
    sunat.zip_masivo = _zip(("BOLETAEB01-1x.xml", _ubl("EB01", "1")), ("BOLETAEB01-2x.xml", _ubl("EB01", "00000002")),
                            ("BOLETAEB01-77x.xml", _ubl("EB01", "77")), ("leeme.txt", b"x"))
    sunat.estados_pedido = ("1", "1", "3")  # SUNAT lo tiene listo a la tercera consulta
    monkeypatch.setattr(cpe, "cliente_del_ruc", lambda db, ruc, renovar=False, intentos=None: sunat)
    r = cpe.encolar_descargas_nocturnas()
    assert (r["nuevos"], r["masivos"], r["pendientes"], r["cadena_encolada"]) == (5, 1, 1, True)
    estados = {(c.periodo, c.serie, c.numero): c.estado_consulta for c in db_session.query(CpeComprobante)}
    assert estados == {("2026-11", "EB01", "1"): "a_pedido", ("2026-11", "EB01", "2"): "a_pedido",
                       ("2026-11", "EB01", "3"): "a_pedido", ("2026-11", "BC01", "1"): "a_pedido",
                       ("2026-10", "EB01", "900"): "pendiente"}

    r = cpe.procesar_pendientes()
    assert r["masivos"] == {"pedidos": 1, "boletas": 2, "esperando": 0}
    assert [p for p in sunat.pedidos if p[0] == "pedido"] == [("pedido", "03", date(2026, 11, 1), date(2026, 11, 3))]
    assert r["rucs"][0]["hechos"] == 1  # la boleta de octubre
    assert not redis_conn.sismember(cpe.CLAVE_MASIVOS, f"{RUC}:2026-11")
    db_session.expire_all()
    b1 = db_session.query(CpeComprobante).filter_by(serie="EB01", numero="1").one()
    assert (b1.estado_consulta, b1.consultado_en) == ("ok", None)
    assert {x.tipo: x.estado for x in b1.archivos} == {"xml": "ok", "pdf": "a_pedido", "cdr": "a_pedido"}
    assert db_session.query(CpeComprobante).filter_by(serie="EB01", numero="3").one().estado_consulta == "a_pedido"

    base = f"/empresas/{a}/comprobantes"
    item = next(x for x in client.get(f"{base}?periodo=2026-11", headers=ha).json()["comprobantes"]
                if (x["serie"], x["numero"]) == ("EB01", "1"))
    d = client.get(f"{base}/{item['id']}", headers=ha).json()["detalle"]
    assert d["de_xml"] is True and d["total"] == 118.0 and d["fecha"] == "05/11/2026"
    assert d["receptor"] == {"tipo_doc": "1", "numero": "10203040", "nombre": "CLIENTE DEMO ÑANDÚ"}
    assert d["emisor"]["nombre"] == "EMPRESA DEMO SAC" and d["total_letras"].startswith("CIENTO")
    assert d["items"] == [{"cantidad": 2.0, "unidad": "NIU", "codigo": "Z1", "descripcion": "Zapatilla",
                           "valor_unitario": 50.0, "descuento": None, "icbper": None, "importe": 118.0}]
    assert d["totales"] == [{"etiqueta": "Op. gravadas", "monto": 100.0}, {"etiqueta": "IGV", "monto": 18.0}]
    assert b"<cbc:ID>EB01-1</cbc:ID>" in client.get(f"{base}/{item['id']}/archivos/xml?suelto=true", headers=ha).content

    # Otro pedido del mismo mes pide solo los dias que faltan (la boleta 3). SUNAT no la tiene:
    # no se vuelve a anotar ese mes en unos dias (salvo con "Bajar lo que falta").
    assert cpe.anotar_masivos(RUC, ["2026-11", "2026-09"]) == ["2026-11"]  # setiembre: fuera de los 6 meses
    assert cpe.procesar_masivo(db_session, sunat, RUC, "2026-11") == ("listo", 0)
    assert [p for p in sunat.pedidos if p[0] == "pedido"][-1] == ("pedido", "03", date(2026, 11, 3), date(2026, 11, 3))
    assert cpe.anotar_masivos(RUC, ["2026-11"]) == []
    r = client.post(f"{base}/bajar?periodo=2026-11", headers=ha)
    assert r.json()["masivo"] is True


def test_prioridad_del_boton_y_emisor_caido_por_24_horas(client, db_session, disco, monkeypatch):
    otro = "20600759893"

    def fila(ruc, emisor, numero, dia):
        c = CpeComprobante(ruc=ruc, rol="recibido", libro="RCE", ruc_emisor=emisor, tipo="01", serie="F001",
                           numero=numero, periodo="2026-11", fecha_emision=date(2026, 11, dia), datos={},
                           estado_consulta="pendiente")
        c.archivos = [CpeArchivo(tipo=t, estado="pendiente") for t in cpe.ARCHIVOS]
        db_session.add(c)

    fila(otro, PROVEEDOR, "50", 1)
    for n in (1, 2, 3):
        fila(RUC, PROVEEDOR, str(n), n)
    db_session.commit()
    # "Bajar lo que falta" pone su RUC primero; uno sin nada que bajar sale de la prioridad.
    assert cpe._rucs_con_trabajo(db_session) == [RUC, otro]
    redis_conn.sadd(cpe.CLAVE_PRIORIDAD, otro, "20111111111")
    assert cpe._rucs_con_trabajo(db_session) == [otro, RUC]
    assert not redis_conn.sismember(cpe.CLAVE_PRIORIDAD, "20111111111")
    assert cpe._cede_el_turno(RUC) and not cpe._cede_el_turno(otro)
    redis_conn.delete(cpe.CLAVE_PRIORIDAD)

    class Sunat(FakeSunat):
        def comprobante(self, clave):
            self.pedidos.append((clave, "datos"))
            if clave.startswith(PROVEEDOR):
                raise cpe_sunat.ErrorCpe("SUNAT no respondió después de 8 intentos (último: 500)")
            return super().comprobante(clave)

    sunat = Sunat()
    monkeypatch.setattr(cpe, "cliente_del_ruc", lambda db, ruc, renovar=False, intentos=None: sunat)
    monkeypatch.setattr(cpe, "consulta_anterior_del_ruc", lambda db, ruc: (_ for _ in ()).throw(ErrorIngreso("sin SOL")))
    al_proveedor = lambda: len([p for p in sunat.pedidos if p[0].startswith(PROVEEDOR)])  # noqa: E731

    # Si la API no entrego nada en la ultima hora (SUNAT entera caida), no se culpa al emisor.
    cpe.procesar_ruc(db_session, RUC, cpe.time.time() + 60)
    assert al_proveedor() == 2 and not redis_conn.exists(cpe.CLAVE_CAIDO.format(emisor=PROVEEDOR))
    # Con la API respondiendo a otro emisor, 2 fallas completas lo marcan por 24 h...
    fila(RUC, "20111111111", "9", 20)
    db_session.commit()
    cpe.procesar_ruc(db_session, RUC, cpe.time.time() + 60)
    assert al_proveedor() == 4 and redis_conn.ttl(cpe.CLAVE_CAIDO.format(emisor=PROVEEDOR)) > 23 * 3600
    # ...y en las vueltas siguientes (de este u otro RUC) ya no se le pregunta.
    cpe.procesar_ruc(db_session, RUC, cpe.time.time() + 60)
    cpe.procesar_ruc(db_session, otro, cpe.time.time() + 60)
    assert al_proveedor() == 4


def test_revision_de_bajas(client, db_session, disco):
    hoy = date(2026, 12, 7)

    def fila(numero, emision, consultado):
        c = CpeComprobante(ruc=RUC, rol="recibido", libro="RCE", ruc_emisor=PROVEEDOR, tipo="01", serie="F001",
                           numero=numero, periodo=f"{emision:%Y-%m}", fecha_emision=emision, consultado_en=consultado,
                           datos={"indEstadoCpe": "0"}, estado_sunat="0", estado_consulta="ok")
        db_session.add(c)
        return c

    temprano = fila("1", date(2026, 11, 2), datetime(2026, 11, 3, tzinfo=timezone.utc))  # bajado al dia siguiente
    fila("2", date(2026, 11, 2), datetime(2026, 11, 20, tzinfo=timezone.utc))  # bajado pasado el plazo de baja
    fila("3", date(2026, 12, 1), datetime(2026, 12, 2, tzinfo=timezone.utc))  # todavia en plazo: espera
    fila("4", date(2026, 11, 2), None)  # boleta del pedido masivo: no se revisa
    fila("5", date(2026, 9, 2), datetime(2026, 9, 3, tzinfo=timezone.utc))  # mas de 2 meses: no
    db_session.commit()
    assert cpe._por_revisar_baja(db_session, RUC, hoy) == [(temprano.id, RUC)]

    class Baja(FakeSunat):
        def comprobante(self, clave):
            self.pedidos.append((clave, "datos"))
            return {"indEstadoCpe": "1", "informacionItems": []}

    sunat = Baja()
    cpe.revisar_baja(db_session, sunat, temprano)
    assert temprano.estado_sunat == "1" and sunat.pedidos == [(f"{PROVEEDOR}-01-F001-1-2", "datos")]
    assert cpe._por_revisar_baja(db_session, RUC, hoy) == []  # una sola vez
    # Emisor caido: no se le pregunta, pero tampoco se reintenta.
    otro = fila("6", date(2026, 11, 4), datetime(2026, 11, 5, tzinfo=timezone.utc))
    db_session.commit()
    cpe.revisar_baja(db_session, sunat, otro, emisor_caido=True)
    assert len(sunat.pedidos) == 1 and cpe._por_revisar_baja(db_session, RUC, hoy) == []


def _bajar_todo(db_session, sunat=None):
    sunat = sunat or FakeSunat()
    for c in db_session.query(CpeComprobante).filter(CpeComprobante.estado_consulta != "manual").all():
        if c.estado_consulta == "a_pedido":
            c.estado_consulta = "pendiente"
            for a in c.archivos:
                a.estado = "pendiente"
        cpe.procesar_comprobante(db_session, sunat, c)


def test_descarga_con_opciones_resumen_y_zip_del_anio(client, db_session, disco, monkeypatch):
    a, ha = _empresa(client, db_session)
    _cargar_sire(db_session, a)
    _sire(db_session, a, "V9", periodo="2026-10", libro="RVIE", serie="F001", numero="250", doc_contraparte="20111111111")
    db_session.commit()
    base = f"/empresas/{a}/comprobantes"
    client.get(f"{base}?periodo=2026-11", headers=ha)
    client.get(f"{base}?periodo=2026-10", headers=ha)
    _bajar_todo(db_session)

    def nombres(r):
        assert r.status_code == 200, r.text
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            return sorted(z.namelist())

    # Cualquier combinacion de PDF, XML y CDR, con o sin el resumen.
    r = client.get(f"{base}/zip?periodo=2026-11&libro=RVIE&archivos=pdf", headers=ha)
    assert r.headers["x-archivos"] == "1"
    assert nombres(r) == ["Ventas/c.pdf", "resumen.csv"]
    # Solo XML: sin el CDR que viene dentro del ZIP del XML.
    assert nombres(client.get(f"{base}/zip?periodo=2026-11&libro=RVIE&archivos=xml&resumen=false", headers=ha)) == ["Ventas/c.xml"]
    assert nombres(client.get(f"{base}/zip?periodo=2026-11&libro=RVIE&archivos=cdr", headers=ha)) == ["Ventas/R-c.xml", "resumen.csv"]
    assert nombres(client.get(f"{base}/zip?periodo=2026-11&libro=RVIE&archivos=cdr,pdf", headers=ha)) == [
        "Ventas/R-c.xml", "Ventas/c.pdf", "resumen.csv"]
    assert "Ventas/R-c.xml" in nombres(client.get(f"{base}/zip?periodo=2026-11&libro=RVIE", headers=ha))
    assert client.get(f"{base}/zip?periodo=2026-11&archivos=otro", headers=ha).status_code == 422
    assert client.get(f"{base}/zip?periodo=2026-11&archivos=", headers=ha).status_code == 422
    # Un ZIP del año encolado con la version anterior (contenido=pdf_xml/todo) sigue funcionando.
    assert cpe.tipos_de_archivo("pdf_xml") == ("pdf", "xml") and cpe.tipos_de_archivo("todo") == cpe.ARCHIVOS
    # Nada de ese tipo: el aviso dice que falta.
    r = client.get(f"{base}/zip?periodo=2026-10&libro=RCE&archivos=pdf", headers=ha)
    assert r.status_code == 404 and "PDF" in r.json()["detail"]

    # Solo el resumen para Excel: del mes o del año.
    r = client.get(f"{base}/resumen?periodo=2026-11", headers=ha)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    lineas = r.content.decode("utf-8-sig").splitlines()
    assert lineas[0].startswith("Periodo;Libro;Fecha") and len(lineas) == 1 + 7
    r = client.get(f"{base}/resumen?anio=2026&libro=RVIE", headers=ha)
    lineas = r.content.decode("utf-8-sig").splitlines()
    assert len(lineas) == 1 + 4 and lineas[1].startswith("2026-10;Ventas;")
    assert "2026 ventas" in r.headers["content-disposition"]
    assert client.get(f"{base}/resumen", headers=ha).status_code == 422
    assert client.get(f"{base}/resumen?anio=1999", headers=ha).status_code == 422
    # Un rango de meses (cualquier mes, no solo el de la pantalla).
    r = client.get(f"{base}/resumen?desde=2026-10&hasta=2026-11&libro=RVIE", headers=ha)
    assert len(r.content.decode("utf-8-sig").splitlines()) == 1 + 4 and "2026-10 a 2026-11 ventas" in r.headers["content-disposition"]
    r = client.get(f"{base}/resumen?periodo=2026-10", headers=ha)
    assert len(r.content.decode("utf-8-sig").splitlines()) == 1 + 1
    for malo in ("desde=2026-11&hasta=2026-10", "desde=2026-10", "periodo=2026-10&anio=2026", "desde=2024-01&hasta=2026-11"):
        assert client.get(f"{base}/resumen?{malo}", headers=ha).status_code == 422, malo
    assert cpe.periodos_entre("2025-11", "2026-02") == ["2025-11", "2025-12", "2026-01", "2026-02"]
    assert cpe.periodos_entre("2026-11", "2027-05", hoy=date(2026, 12, 7)) == ["2026-11", "2026-12"]
    assert cpe.texto_rango("2026-01", "2026-12") == "2026" and cpe.texto_rango("2026-08", "2026-11") == "2026-08 a 2026-11"

    # El año: se encola adelante, se arma en segundo plano y queda para bajar.
    assert client.get(f"{base}/zip-anual", headers=ha).json() is None
    assert client.get(f"{base}/zip-anual/archivo", headers=ha).status_code == 404
    antes = cola_comprobantes.count
    r = client.post(f"{base}/zip-anual?anio=2026&libro=RVIE&archivos=xml,pdf", headers=ha)
    assert r.status_code == 200, r.text
    assert (r.json()["estado"], r.json()["total"]) == ("en_cola", 4)
    assert cola_comprobantes.count == antes + 1
    assert cola_comprobantes.jobs[0].func_name == "app.cpe.armar_zip_periodos"  # adelante en la cola
    # Pedir lo mismo otra vez no encola otro.
    client.post(f"{base}/zip-anual?anio=2026&libro=RVIE&archivos=xml,pdf", headers=ha)
    assert cola_comprobantes.count == antes + 1

    monkeypatch.setattr(cpe, "SessionLocal", sessionmaker(bind=db_session.get_bind(), autoflush=False))
    assert r.json()["tipos"] == "pdf,xml" and r.json()["resumen"] is True
    hecho = cpe.armar_zip_anual(a, RUC, 2026, "RVIE", "pdf,xml")
    assert hecho["estado"] == "listo" and hecho["hechos"] == 4 and "ruta" not in hecho
    estado = client.get(f"{base}/zip-anual", headers=ha).json()
    assert estado["estado"] == "listo" and estado["nombre"] == f"Comprobantes {RUC} 2026 ventas.zip"
    r = client.get(f"{base}/zip-anual/archivo", headers=ha)
    contenido = nombres(r)
    assert "2026-10/Ventas/c.pdf" in contenido and "2026-11/Ventas/c.xml" in contenido
    assert not any("R-" in n for n in contenido)
    # Otro estudio no ve el ZIP de esta empresa.
    _, hb = _empresa(client, db_session, "b@example.com", "Estudio B")
    assert client.get(f"{base}/zip-anual", headers=hb).status_code in (403, 404)


def test_reporte_en_pdf_y_conversion_de_los_html(client, db_session, disco, monkeypatch):
    a, ha = _empresa(client, db_session)
    _sire(db_session, a, "C1", serie="FV11", numero="1")
    _sire(db_session, a, "C2", serie="FV11", numero="2")
    db_session.commit()
    cpe.sincronizar_lista(db_session, RUC)
    db_session.commit()
    detalle = cpe_anterior.leer_reporte(REPORTE_HTML) | {"estado": "Activo", "ind_estado": "0"}

    class Anterior:
        def reporte(self, *args):
            return detalle

    # Uno quedo en HTML (antes del cambio, o Chromium fallo) y el otro sale ya en PDF.
    c1, c2 = sorted(db_session.query(CpeComprobante).all(), key=lambda c: c.numero)
    assert cpe.rescatar(db_session, Anterior(), c1)
    monkeypatch.setattr(cpe.html_pdf, "html_a_pdf", lambda html: b"%PDF-1.4 " + html[:20])
    assert cpe.rescatar(db_session, Anterior(), c2)
    pdf2 = next(x for x in c2.archivos if x.tipo == "pdf")
    assert pdf2.nombre.endswith("-reporte-sunat.pdf") and cpe.es_reporte(pdf2)
    assert c2.datos["reporte_ref"].endswith(".pdf")
    base = f"/empresas/{a}/comprobantes"
    r = client.get(f"{base}/{c2.id}/archivos/pdf?suelto=true", headers=ha)
    assert r.headers["content-type"] == "application/pdf" and r.content.startswith(b"%PDF")

    # La cadena pasa a PDF los que quedaron en HTML.
    pdf1 = next(x for x in c1.archivos if x.tipo == "pdf")
    assert pdf1.referencia.endswith(".html")
    # Si Chromium falla, no se toca nada y se intenta en el proximo eslabon.
    convertir = cpe.html_pdf.html_a_pdf
    monkeypatch.setattr(cpe.html_pdf, "html_a_pdf", lambda html: None)
    assert cpe.convertir_reportes_html(db_session, cpe.time.time() + 60) == 0
    assert pdf1.referencia.endswith(".html")
    monkeypatch.setattr(cpe.html_pdf, "html_a_pdf", convertir)
    assert cpe.convertir_reportes_html(db_session, cpe.time.time() + 60) == 1
    db_session.expire_all()
    assert pdf1.referencia.endswith(".pdf") and pdf1.nombre.endswith(".pdf") and c1.datos["reporte_ref"] == pdf1.referencia
    assert cpe.convertir_reportes_html(db_session, cpe.time.time() + 60) == 0


def test_chromium_de_la_imagen_pasa_el_reporte_a_pdf():
    if not html_pdf._navegador():
        pytest.skip("Sin Chromium en este entorno")
    detalle = cpe_anterior.leer_reporte(REPORTE_HTML) | {"estado": "Activo"}
    pdf = HTML_A_PDF_REAL(cpe_anterior.html_reporte(detalle, "FV11-1"))
    assert pdf and pdf.startswith(b"%PDF") and len(pdf) > 1000


def test_zip_de_un_rango_de_meses(client, db_session, disco, monkeypatch):
    a, ha = _empresa(client, db_session)
    _cargar_sire(db_session, a)
    _sire(db_session, a, "V9", periodo="2026-10", libro="RVIE", serie="F001", numero="250", doc_contraparte="20111111111")
    db_session.commit()
    base = f"/empresas/{a}/comprobantes"
    client.get(f"{base}?periodo=2026-11", headers=ha)
    client.get(f"{base}?periodo=2026-10", headers=ha)
    _bajar_todo(db_session)
    # Otro mes que el de la pantalla, al momento.
    r = client.get(f"{base}/zip?periodo=2026-10&archivos=pdf", headers=ha)
    assert r.status_code == 200 and "2026-10" in r.headers["content-disposition"]
    # Varios meses: en segundo plano, con su rango en el estado y en el nombre.
    r = client.post(f"{base}/zip-anual?desde=2026-10&hasta=2026-11&archivos=xml", headers=ha)
    assert r.status_code == 200, r.text
    assert (r.json()["desde"], r.json()["hasta"], r.json()["anio"], r.json()["total"]) == ("2026-10", "2026-11", 2026, 8)
    assert cola_comprobantes.jobs[0].args[2:4] == ("2026-10", "2026-11")
    assert client.post(f"{base}/zip-anual?desde=2026-11&hasta=2026-10", headers=ha).status_code == 422
    assert client.post(f"{base}/zip-anual?anio=2026&desde=2026-10&hasta=2026-11", headers=ha).status_code == 422
    monkeypatch.setattr(cpe, "SessionLocal", sessionmaker(bind=db_session.get_bind(), autoflush=False))
    hecho = cpe.armar_zip_periodos(a, RUC, "2026-10", "2026-11", None, "xml", False)
    assert hecho["estado"] == "listo" and hecho["nombre"] == f"Comprobantes {RUC} 2026-10 a 2026-11.zip"
    r = client.get(f"{base}/zip-anual/archivo", headers=ha)
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        nombres = z.namelist()
    assert "2026-10/Ventas/c.xml" in nombres and "2026-11/Compras/c.xml" in nombres
    assert "resumen.csv" not in nombres and not any(n.endswith(".pdf") for n in nombres)


def test_zip_de_todas_las_empresas(client, db_session, disco, monkeypatch):
    a, ha = _empresa(client, db_session)
    b = _crear_empresa(client, ha, "20600000001")
    c = _crear_empresa(client, ha, "20600000002")  # sin clave validada: no entra
    _validar(db_session, b)
    _activar_liquidacion(db_session, a, b, c)
    _cargar_sire(db_session, a)
    db_session.commit()
    client.get(f"/empresas/{a}/comprobantes?periodo=2026-11", headers=ha)
    _bajar_todo(db_session)
    assert client.get("/comprobantes/zip-masivo", headers=ha).json() is None
    assert client.get("/comprobantes/zip-masivo/archivo", headers=ha).status_code == 404
    assert client.post("/comprobantes/zip-masivo", headers=ha).status_code == 422
    assert client.post("/comprobantes/zip-masivo?desde=2026-11&hasta=2026-10", headers=ha).status_code == 422

    r = client.post("/comprobantes/zip-masivo?periodo=2026-11&archivos=xml,pdf", headers=ha)
    assert r.status_code == 200, r.text
    assert (r.json()["empresas"], r.json()["estado"], r.json()["total"]) == (2, "en_cola", 7)
    assert "rucs" not in r.json() and "ruta" not in r.json()
    job = cola_comprobantes.jobs[0]
    assert job.func_name == "app.cpe.armar_zip_masivo"
    # El mismo pedido otra vez no encola otro.
    antes = cola_comprobantes.count
    client.post("/comprobantes/zip-masivo?periodo=2026-11&archivos=xml,pdf", headers=ha)
    assert cola_comprobantes.count == antes

    monkeypatch.setattr(cpe, "SessionLocal", sessionmaker(bind=db_session.get_bind(), autoflush=False))
    hecho = cpe.armar_zip_masivo(*job.args)
    assert hecho["estado"] == "listo" and (hecho["empresas_hechas"], hecho["empresas_con_archivos"]) == (2, 1)
    assert hecho["nombre"] == "Comprobantes de todas las empresas 2026-11.zip"
    estado = client.get("/comprobantes/zip-masivo", headers=ha).json()
    assert estado["estado"] == "listo" and estado["archivos"] == hecho["archivos"]
    r = client.get("/comprobantes/zip-masivo/archivo", headers=ha)
    assert r.status_code == 200
    carpeta = cpe.carpeta_de_empresa(RUC, db_session.get(Empresa, a).razon_social)
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        nombres = z.namelist()
    assert f"{carpeta}/Ventas/c.xml" in nombres and f"{carpeta}/Compras/c.pdf" in nombres
    assert f"{carpeta}/resumen.csv" in nombres and all(n.startswith(f"{carpeta}/") for n in nombres)
    # Otro usuario no ve ese ZIP.
    _, hb = _empresa(client, db_session, "b@example.com", "Estudio B", validar=False)
    assert client.get("/comprobantes/zip-masivo", headers=hb).json() is None
    assert cpe.carpeta_de_empresa("20100000001", "A/B: C*D?  S.A.C.") == "20100000001 A B C D S.A.C"


def test_traer_de_sunat_de_todas_las_empresas(client, db_session, disco, monkeypatch):
    a, ha = _empresa(client, db_session)
    b = _crear_empresa(client, ha, "20600000001")
    c = _crear_empresa(client, ha, "20600000002")  # sin clave validada: no entra
    _validar(db_session, b)
    _activar_liquidacion(db_session, a, b, c)
    _cargar_sire(db_session, a)
    _sire(db_session, a, "V9", periodo="2026-10", libro="RVIE", serie="F001", numero="250", doc_contraparte="20111111111")
    db_session.commit()
    for malo in ("", "?desde=2099-01", "?desde=2020-01", "?desde=2026-13"):
        assert client.post(f"/comprobantes/traer{malo}", headers=ha).status_code == 422, malo

    r = client.post("/comprobantes/traer?desde=2026-11", headers=ha)
    assert r.status_code == 200, r.text
    assert r.json() == {"empresas": 2, "desde": "2026-11"}
    job = cola_comprobantes.jobs[0]
    assert job.func_name == "app.cpe.traer_de_sunat" and job.args[1] == "2026-11"
    assert client.get("/comprobantes/resumen?periodo=2026-11", headers=ha).json()["preparando"] is True

    monkeypatch.setattr(cpe, "SessionLocal", sessionmaker(bind=db_session.get_bind(), autoflush=False))
    hecho = cpe.traer_de_sunat(*job.args)
    assert hecho["nuevos"] > 0 and hecho["pendientes"] > 0 and hecho["masivos"] == 1 and hecho["cadena_encolada"]
    # Desde noviembre: octubre no entra; la boleta de venta queda para el pedido masivo y la cadena arranca.
    assert {p for (p,) in db_session.query(CpeComprobante.periodo).distinct()} == {"2026-11"}
    assert redis_conn.sismember(cpe.CLAVE_MASIVOS, f"{RUC}:2026-11") and redis_conn.exists(cpe.CLAVE_CADENA)
    fila = client.get("/comprobantes/resumen?periodo=2026-11", headers=ha).json()
    assert fila["preparando"] is False and fila["bajando"] is True

    # Lo que agoto sus intentos se vuelve a intentar.
    factura = db_session.query(CpeComprobante).filter_by(serie="F002").one()
    factura.estado_consulta, factura.intentos = "error", cpe.MAX_INTENTOS
    db_session.commit()
    assert cpe.traer_de_sunat([RUC], "2026-10")["reintentos"] == 1
    db_session.expire_all()
    assert (factura.estado_consulta, factura.intentos) == ("pendiente", 0)
    assert db_session.query(CpeComprobante).filter_by(periodo="2026-10").count() == 1


def test_anulados_en_sunat_no_bajan_sus_archivos(client, db_session, disco, monkeypatch):
    """Un comprobante de baja o anulado en SUNAT no baja PDF/XML/CDR ni entra al ZIP: va solo al resumen."""
    a, ha = _empresa(client, db_session)
    _cargar_sire(db_session, a)
    base = f"/empresas/{a}/comprobantes"
    client.get(f"{base}?periodo=2026-11", headers=ha)  # arma la lista
    anulada = f"{RUC}-01-F001-303-1"

    class ConAnulada(FakeSunat):
        def comprobante(self, clave):
            datos = super().comprobante(clave)
            return {**datos, "indEstadoCpe": "2"} if clave == anulada else datos

    sunat = ConAnulada(faltan={clave_comprobante(PROVEEDOR, "01", "F002", "7066", "recibido")})
    for c in cpe._pendientes(db_session, RUC).all():
        cpe.procesar_comprobante(db_session, sunat, c)
    factura = db_session.query(CpeComprobante).filter_by(serie="F001").one()
    assert (factura.estado_consulta, factura.estado_sunat) == ("ok", "2")
    assert {x.estado for x in factura.archivos} == {"anulado"}
    assert not [p for p in sunat.pedidos if p[0] == anulada and p[1] != "datos"]  # solo se consulto su estado
    assert cpe._pendientes(db_session, RUC).count() == 0

    # La pantalla lo muestra anulado y no deja bajar su XML.
    lista = client.get(f"{base}?periodo=2026-11", headers=ha).json()["comprobantes"]
    item = next(x for x in lista if x["serie"] == "F001")
    assert item["estado_sunat"] == "2" and {x["estado"] for x in item["archivos"]} == {"anulado"}
    r = client.get(f"{base}/{factura.id}/archivos/xml", headers=ha)
    assert r.status_code == 409 and "anulado" in r.json()["detail"]

    # Otro ya bajado que SUNAT da de baja despues (revision de bajas): sale del ZIP.
    lc = db_session.query(CpeComprobante).filter_by(tipo="04").one()
    assert {x.estado for x in lc.archivos} == {"ok"}
    lc.estado_sunat = "1"
    db_session.commit()
    r = client.get(f"{base}/zip?periodo=2026-11", headers=ha)
    assert r.status_code == 404  # no queda nada valido que bajar
    r = client.get(f"{base}/resumen?periodo=2026-11", headers=ha)
    assert r.status_code == 200, r.text
    lineas = r.content.decode("utf-8-sig").splitlines()
    assert ";Total;Total en moneda;Tipo de cambio;Estado SUNAT;PDF;XML;CDR" in lineas[0]
    assert any(";F001;" in f and f.endswith(";Anulado o revertido;anulado;anulado;anulado") for f in lineas)
    assert any(";E001;488;" in f and f.endswith(";Baja;anulado;anulado;anulado") for f in lineas)

    # Panel: los anulados aparte, no como listos ni por bajar.
    (cifras,) = cpe.resumen_por_ruc(db_session, [RUC], "2026-11").values()
    assert (cifras["anulados"], cifras["listos"], cifras["por_bajar"]) == (2, 0, 0)

    # La revision de bajas marca los archivos que faltaban.
    class Baja(FakeSunat):
        def comprobante(self, clave):
            return {"indEstadoCpe": "1"}

    otra = db_session.query(CpeComprobante).filter_by(serie="F002").one()
    otra.estado_consulta = "ok"
    for x in otra.archivos:
        x.estado = "pendiente"
    db_session.commit()
    cpe.revisar_baja(db_session, Baja(), otra)
    assert otra.estado_sunat == "1" and {x.estado for x in otra.archivos} == {"anulado"}


def test_ventanas_de_los_robots():
    utc = timezone.utc
    assert VENTANA_REAL(datetime(2026, 12, 9, 2, 30, tzinfo=utc)) == 150 * 60  # chequeo del buzon: hasta las 5:00
    assert VENTANA_REAL(datetime(2026, 12, 9, 13, 29, 30, tzinfo=utc)) == 30
    assert VENTANA_REAL(datetime(2026, 12, 9, 7, 0, tzinfo=utc)) == 150 * 60  # Liquidacion en vivo
    for hora in (0, 5, 10, 14, 23):
        assert VENTANA_REAL(datetime(2026, 12, 9, hora, 0, tzinfo=utc)) == 0


def test_historia_despues_de_lo_reciente_y_fuera_de_las_ventanas(client, db_session, disco, monkeypatch):
    """12 meses: la cadena baja primero los meses recientes de todos los RUC y despues la historia."""
    otro = "20600759893"
    monkeypatch.setattr(cpe, "SessionLocal", sessionmaker(bind=db_session.get_bind(), autoflush=False))
    desde = {cpe.MESES_NOCTURNO: "2026-11", cpe.MESES_HISTORIA: "2025-12", cpe.MESES_MASIVO: "2026-07"}
    monkeypatch.setattr(cpe, "_periodo_desde", lambda meses, hoy=None: desde[meses])

    def fila(ruc, numero, periodo):
        c = CpeComprobante(ruc=ruc, rol="recibido", libro="RCE", ruc_emisor=PROVEEDOR, tipo="01", serie="F001",
                           numero=numero, periodo=periodo, fecha_emision=date.fromisoformat(f"{periodo}-05"), datos={},
                           estado_consulta="pendiente")
        c.archivos = [CpeArchivo(tipo=t, estado="pendiente") for t in cpe.ARCHIVOS]
        db_session.add(c)

    fila(RUC, "1", "2026-03")  # historia: el RUC va primero por orden, pero esto espera
    fila(RUC, "2", "2026-11")
    fila(otro, "3", "2026-12")
    fila(otro, "4", "2026-01")
    db_session.commit()
    sunat = FakeSunat()
    monkeypatch.setattr(cpe, "cliente_del_ruc", lambda db, ruc, renovar=False, intentos=None: sunat)
    orden = lambda: [p[0].split("-")[3] for p in sunat.pedidos if p[1] == "datos"]  # noqa: E731
    estado = lambda n: db_session.query(CpeComprobante).filter_by(numero=n).one().estado_consulta  # noqa: E731

    # En la ventana de los robots: solo lo reciente; la historia queda para cuando termine.
    monkeypatch.setattr(cpe, "segundos_para_salir_de_ventana", lambda ahora=None: 600)
    r = cpe.procesar_pendientes()
    assert orden() == ["2", "3"]
    assert (r["sigue"], r["historia_en"]) == (False, 600)
    assert len(cola_comprobantes.scheduled_job_registry) == 1  # iniciar_cadena al terminar la ventana
    assert not redis_conn.exists(cpe.CLAVE_CADENA)  # un "Bajar lo que falta" puede arrancarla antes
    db_session.expire_all()
    assert (estado("1"), estado("4")) == ("pendiente", "pendiente")

    # "Bajar lo que falta" de un RUC: todo lo suyo, aunque sea historia y estemos en la ventana.
    redis_conn.sadd(cpe.CLAVE_PRIORIDAD, otro)
    cpe.procesar_pendientes()
    assert orden() == ["2", "3", "4"]
    assert not redis_conn.sismember(cpe.CLAVE_PRIORIDAD, otro)

    # Fuera de la ventana: la historia que falta.
    monkeypatch.setattr(cpe, "segundos_para_salir_de_ventana", lambda ahora=None: 0)
    r = cpe.procesar_pendientes()
    assert orden() == ["2", "3", "4", "1"] and r["historia_en"] == 0
    db_session.expire_all()
    assert cpe._pendientes(db_session).count() == 0


def test_la_lista_de_la_noche_cubre_13_meses(client, db_session, disco, monkeypatch):
    monkeypatch.setattr(cpe, "SessionLocal", sessionmaker(bind=db_session.get_bind(), autoflush=False))
    monkeypatch.setattr(cpe, "hoy_peru", lambda: date(2026, 12, 9))
    a, _ = _empresa(client, db_session)
    _activar_liquidacion(db_session, a)
    for n, periodo in enumerate(("2025-11", "2025-12", "2026-06", "2026-12")):
        _sire(db_session, a, f"H{n}", libro="RCE", serie="F002", numero=str(100 + n), periodo=periodo)
    db_session.commit()
    r = cpe.encolar_descargas()
    assert (r["desde"], r["nuevos"]) == ("2025-12", 3)  # 2025-11 queda fuera de los 12 meses anteriores
    assert sorted(p for (p,) in db_session.query(CpeComprobante.periodo)) == ["2025-12", "2026-06", "2026-12"]
