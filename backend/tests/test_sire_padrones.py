"""
Modulo SIRE, fase E (app/padrones.py): padrones publicos de SUNAT (padron reducido, agentes,
buenos contribuyentes, SSCO), tipo de cambio, y los hallazgos P1-P5 y H6. Datos ficticios.
"""
import io
import zipfile
from datetime import date, datetime

import openpyxl
from sqlalchemy.orm import sessionmaker

import app.hallazgos_sire as hallazgos_sire
import app.padrones as padrones
from app.models import LiquidacionEmpresa, LiquidacionRetencionPercepcion, PadronCambio, PadronContribuyente, PadronLista, TipoCambio
from tests.test_datos_por_ruc import _validar
from tests.test_rbac_miembro import _armar_tenant_con_miembro
from tests.test_registro_sire import RUC, _fila
from tests.test_solo_sire import _solo_sire

CABECERA = "RUC|NOMBRE O RAZÓN SOCIAL|ESTADO DEL CONTRIBUYENTE|CONDICIÓN DE DOMICILIO|UBIGEO|TIPO DE VÍA|\n"


def _zip(nombre: str, texto: str) -> bytes:
    salida = io.BytesIO()
    with zipfile.ZipFile(salida, "w") as z:
        z.writestr(nombre, texto.encode("latin-1"))
    return salida.getvalue()


def _reducido(*lineas: str) -> bytes:
    return _zip("padron_reducido_ruc.txt", CABECERA + "".join(l + "|-|-|\n" for l in lineas))


def _lista(*lineas: str) -> bytes:
    return _zip("AgenRet_TXT.txt", "Ruc|Nombre/Razon|A partir del|Resolucion|\n" + "".join(l + "|\n" for l in lineas))


def _excel(filas: list[tuple]) -> bytes:
    libro = openpyxl.Workbook()
    for f in filas:
        libro.active.append(list(f))
    salida = io.BytesIO()
    libro.save(salida)
    return salida.getvalue()


SSCO = _excel([
    ("RUC", "Razón social", "Domicilio fiscal", "Resolución de atribución como SSCO",
     "Fecha de emisión de la resolución de atribución", "Fecha en la que la resolución de atribución quedó firme"),
    (20333333331, "FANTASMA S.A.C.", "LIMA", "RI 024-024-0000001/SUNAT", datetime(2026, 9, 1), datetime(2026, 10, 1)),
])
VINCULADOS = _excel([
    ("Ítem", "Número de RUC", "Denominación o razón social", "Supuesto específico que motiva la inclusión"),
    (1, "20333333332", "PRIMA DEL FANTASMA S.A.C.", "Titular de la EIRL SSCO posee más de 20% de la sociedad"),
    (None, "20333333332", "PRIMA DEL FANTASMA S.A.C.", "Otro supuesto"),
])


def test_lectura_de_los_archivos():
    archivo = io.BytesIO(_reducido("20888888881|PROVEEDOR S.A.C.|ACTIVO|NO HABIDO", "20999999991|OTRO|BAJA DE OFICIO|HABIDO",
                                   "10123456781|PEÑA PEREZ JUAN|ACTIVO|HABIDO"))
    leidos = padrones.leer_reducido(archivo, {"20888888881", "10123456781", "20000000000"})
    assert leidos == {"20888888881": ("PROVEEDOR S.A.C.", "ACTIVO", "NO HABIDO"), "10123456781": ("PEÑA PEREZ JUAN", "ACTIVO", "HABIDO")}
    (agente,) = padrones.leer_lista_txt(_lista("20111111111|EMPRESA AGENTE|01/02/2026|RS R.S.229-2024"))
    assert (agente["ruc"], agente["desde"], agente["resolucion"]) == ("20111111111", date(2026, 2, 1), "RS R.S.229-2024")
    (ssco,) = padrones.leer_ssco(SSCO)
    assert (ssco["ruc"], ssco["desde"], ssco["firme"]) == ("20333333331", date(2026, 9, 1), date(2026, 10, 1))
    (vinculado,) = padrones.leer_vinculados(VINCULADOS)
    assert vinculado["ruc"] == "20333333332" and "20%" in vinculado["resolucion"]
    assert padrones.leer_tipo_cambio("17/12/2026|3.473|3.48|") == (date(2026, 12, 17), 3.473, 3.48)
    assert padrones.leer_tipo_cambio("<html>error</html>") is None
    assert padrones.problema("ACTIVO", "HABIDO") is None
    assert padrones.problema("ACTIVO", "NO HABIDO") == ("NO HABIDO", True)
    assert padrones.problema("BAJA DE OFICIO", "HABIDO") == ("BAJA DE OFICIO", True)
    assert padrones.problema("ACTIVO", "NO HALLADO SE MUDO DE DOMICILIO")[1] is False


def test_historial_del_padron_y_listas(db_session):
    db = db_session
    padrones.aplicar_reducido(db, {"20888888881": ("PROV", "ACTIVO", "HABIDO")}, date(2026, 10, 1))
    db.commit()
    r = padrones.aplicar_reducido(db, {"20888888881": ("PROV", "ACTIVO", "NO HABIDO")}, date(2026, 11, 10))
    db.commit()
    assert r == {"nuevos": 0, "cambios": 1}
    s = padrones.situaciones(db, {"20888888881"})["20888888881"]
    assert s.en_fecha(date(2026, 9, 1)) is None  # antes de la primera lectura no se sabe
    assert s.en_fecha(date(2026, 10, 20)) == ("ACTIVO", "HABIDO")
    assert s.en_fecha(date(2026, 11, 10)) == ("ACTIVO", "NO HABIDO")
    assert db.query(PadronCambio).count() == 1

    hoy = date(2026, 12, 1)
    padrones.aplicar_lista(db, "agente_retencion", padrones.leer_lista_txt(_lista("20111111111|A|01/02/2026|R", "20222222221|B|01/01/2020|R")), hoy)
    db.commit()
    r = padrones.aplicar_lista(db, "agente_retencion", padrones.leer_lista_txt(_lista("20111111111|A|01/02/2026|R")), date(2026, 12, 2))
    db.commit()
    assert r == {"filas": 1, "retirados": 1}
    b = padrones.situaciones(db, {"20222222221"})["20222222221"]
    assert b.lista("agente_retencion") is None and b.lista("agente_retencion", date(2026, 11, 1)) is not None
    a = padrones.situaciones(db, {"20111111111"})["20111111111"]
    assert a.lista("agente_retencion", date(2026, 1, 15)) is None and a.lista("agente_retencion", date(2026, 3, 1))


def test_tipo_de_cambio_de_sunat_y_de_los_registros(client, db_session):
    ctx = _armar_tenant_con_miembro(client, db_session)
    emp = ctx["empresa_asignada_id"]
    # El 10/11 cuatro proveedores usan 3.400 y uno 3.500: vale 3.400. El 11/11 solo dos: no alcanza.
    for i, tc in enumerate(["3.400", "3.400", "3.400", "3.400", "3.500"]):
        _fila(db_session, emp, f"U{i}", "2026-11", "preliminar", "RCE", numero=str(i), doc=f"2077777777{i}", moneda="USD",
              fecha_emision="2026-11-10", datos={"tipo cambio": tc})
    for i in range(2):
        _fila(db_session, emp, f"W{i}", "2026-11", "preliminar", "RCE", numero=str(50 + i), doc=f"2066666666{i}",
              moneda="USD", fecha_emision="2026-11-11", datos={"tipo cambio": "3.410"})
    db_session.commit()
    consenso = padrones.tc_de_registros(db_session, date(2026, 11, 1), date(2026, 11, 30))
    assert consenso == {date(2026, 11, 10): (3.4, 4)}

    padrones.guardar_tipo_cambio(db_session, date(2026, 11, 13), 3.39, 3.395, "sunat")  # viernes
    padrones.guardar_tipo_cambio(db_session, date(2026, 11, 10), None, 3.4, "registros", 4)
    db_session.commit()
    padrones.guardar_tipo_cambio(db_session, date(2026, 11, 13), None, 3.5, "registros", 9)  # no pisa al de SUNAT
    db_session.commit()
    assert db_session.get(TipoCambio, date(2026, 11, 13)).fuente == "sunat"
    tcs = padrones.tipos_de_cambio(db_session, {date(2026, 11, 10), date(2026, 11, 15), date(2026, 11, 25)})
    # El domingo 15 vale el del viernes 13; el 25 no tiene ninguno cerca.
    assert tcs == {date(2026, 11, 10): (3.4, "registros"), date(2026, 11, 15): (3.395, "sunat")}


def test_actualizar_todo_con_fallas_parciales(client, db_session, monkeypatch):
    ctx = _armar_tenant_con_miembro(client, db_session)
    emp = ctx["empresa_asignada_id"]
    _fila(db_session, emp, "C1", "2026-11", "preliminar", "RCE", doc="20888888881")
    db_session.commit()
    monkeypatch.setattr(padrones, "SessionLocal", sessionmaker(bind=db_session.get_bind(), autoflush=False))
    monkeypatch.setattr(padrones, "TAMANO_MINIMO_REDUCIDO", 10)
    contenido = {
        padrones.URL_TIPO_CAMBIO: b"17/12/2026|3.473|3.48|",
        padrones.LISTAS_TXT["agente_retencion"]: _lista("20888888881|PROV|01/01/2020|R"),
        padrones.LISTAS_EXCEL["ssco"]: SSCO,
        padrones.LISTAS_EXCEL["ssco_vinculado"]: VINCULADOS,
    }

    def bajar(url, timeout=60):
        if url not in contenido:
            raise padrones.requests.HTTPError("404")
        return contenido[url]

    def bajar_a_archivo(url, destino):
        datos = _reducido("20888888881|PROV|ACTIVO|NO HABIDO", "20555555555|AJENO|ACTIVO|HABIDO")
        open(destino, "wb").write(datos)
        return len(datos)

    monkeypatch.setattr(padrones, "_bajar", bajar)
    monkeypatch.setattr(padrones, "_bajar_a_archivo", bajar_a_archivo)
    r = padrones.actualizar_todo(date(2026, 12, 17))
    assert r["reducido"]["encontrados"] == 1 and r["agente_retencion"]["filas"] == 1 and r["ssco"]["filas"] == 1
    assert r["tipo_cambio"] == {"fecha": "2026-12-17", "venta": 3.48}
    db_session.expire_all()
    assert db_session.get(PadronContribuyente, "20888888881").condicion == "NO HABIDO"
    assert db_session.get(PadronContribuyente, "20555555555") is None  # no aparece en ningun registro
    estado = padrones.estado_descargas(db_session)
    assert estado["reducido"]["filas"] == 1 and estado["buen_contribuyente"]["error"]  # fallo solo ese


def test_hallazgos_de_los_padrones(client, db_session, monkeypatch):
    monkeypatch.setattr(hallazgos_sire, "hoy_peru", lambda: date(2026, 12, 16))
    db = db_session
    ctx = _armar_tenant_con_miembro(client, db)
    emp, h = ctx["empresa_asignada_id"], ctx["headers_miembro"]
    _solo_sire(db, emp)
    _validar(db, emp)
    # Primera lectura del padron el 1/10: NOHAB ya estaba no habido; CAMBIO paso a no habido el 1/11.
    padrones.aplicar_reducido(db, {"20100000001": ("NOHAB", "ACTIVO", "NO HABIDO"), "20100000002": ("CAMBIO", "ACTIVO", "HABIDO"),
                                   "20100000003": ("CLIENTE BAJA", "BAJA DE OFICIO", "HABIDO")}, date(2026, 10, 1))
    db.commit()
    padrones.aplicar_reducido(db, {"20100000002": ("CAMBIO", "ACTIVO", "NO HABIDO")}, date(2026, 11, 1))
    for lista, filas in [
        ("agente_retencion", [{"ruc": RUC, "nombre": "EMPRESA", "desde": date(2026, 1, 1), "firme": None, "resolucion": ""},
                              {"ruc": "20100000005", "nombre": "AGENTE", "desde": date(2020, 1, 1), "firme": None, "resolucion": ""}]),
        ("agente_percepcion_vi", [{"ruc": "20100000006", "nombre": "GRIFO", "desde": date(2020, 1, 1), "firme": None, "resolucion": ""}]),
        ("ssco", padrones.leer_ssco(SSCO)),
        ("ssco_vinculado", padrones.leer_vinculados(VINCULADOS)),
    ]:
        padrones.aplicar_lista(db, lista, filas, date(2026, 10, 1))
    db.get(LiquidacionEmpresa, emp).activa = True  # lee las percepciones (P3)
    db.add(LiquidacionRetencionPercepcion(empresa_id=emp, tipo="percepcion", origen="comprobante", ruc_agente="20100000006",
                                          documento="P001-1", periodo="2026-12", monto=20))
    padrones.guardar_tipo_cambio(db, date(2026, 11, 5), 3.39, 3.40, "sunat")
    compra = dict(libro="RCE", fuente="preliminar")
    _fila(db, emp, "A", "2026-09", numero="1", doc="20100000001", nombre="NOHAB", igv=180.0, **compra)  # antes de leer: media
    _fila(db, emp, "B", "2026-11", numero="2", doc="20100000001", nombre="NOHAB", igv=180.0, **compra)  # ya no habido: alta
    _fila(db, emp, "C", "2026-10", numero="3", doc="20100000002", nombre="CAMBIO", igv=180.0, **compra)  # habido al emitir: P4
    _fila(db, emp, "D", "2026-10", numero="4", doc="20333333331", nombre="FANTASMA", igv=90.0, **compra,
          fecha_emision="2026-10-15")  # SSCO firme
    _fila(db, emp, "E", "2026-09", numero="5", doc="20333333331", nombre="FANTASMA", igv=90.0, **compra,
          fecha_emision="2026-09-15")  # SSCO aun no firme
    _fila(db, emp, "F", "2026-10", numero="6", doc="20333333332", nombre="PRIMA", igv=90.0, **compra)  # vinculado
    _fila(db, emp, "G", "2026-10", numero="7", doc="20100000004", nombre="SIN EXCEPCION", igv=180.0, **compra)  # P2
    _fila(db, emp, "H", "2026-10", numero="8", doc="20100000005", nombre="AGENTE", igv=180.0, **compra)  # exceptuado
    _fila(db, emp, "I", "2026-10", numero="9", doc="20100000004", nombre="SIN EXCEPCION", igv=180.0, detraccion="X", **compra)
    _fila(db, emp, "J", "2026-10", numero="10", doc="20100000006", nombre="GRIFO", igv=18.0, **compra)  # P3
    _fila(db, emp, "K", "2026-11", numero="11", doc="20100000006", nombre="GRIFO", igv=18.0, **compra)  # percibido en 12
    _fila(db, emp, "U", "2026-11", numero="12", doc="20100000007", nombre="DOLARES", igv=342.0, moneda="USD",
          datos={"tipo cambio": "3.420"}, **compra)  # H6: 3.420 vs 3.400
    _fila(db, emp, "V", "2026-11", "preliminar", "RVIE", numero="13", doc="20100000003", nombre="CLIENTE BAJA")
    db.commit()

    r = client.get(f"/sire/empresas/{emp}/hallazgos?anio=2026", headers=h).json()
    assert {"P1", "P2", "P3", "P4", "P5", "H6"} <= set(r["tipos"])
    por = {}
    for x in r["hallazgos"]:
        if x["tipo"] in ("P1", "P2", "P3", "P4", "P5", "H6"):
            por.setdefault(x["tipo"], []).append(x)
    p1 = {x["car"]: x["gravedad"] for x in por["P1"]}
    assert p1 == {"A": "media", "B": "alta"}
    p4 = sorted((x["libro"], x["detalle"]["doc"]) for x in por["P4"])
    assert p4 == [("RCE", "20100000002"), ("RVIE", "20100000003")]
    p5 = {(x["car"] or x["detalle"].get("doc")): x["gravedad"] for x in por["P5"]}
    assert p5 == {"D": "alta", "E": "media", "20333333332": "baja"}
    # El agente de retencion y la compra con detraccion quedan fuera; las demas de mas de S/ 700, por proveedor y mes.
    p2 = {(x["periodo"], x["detalle"]["doc"]): x for x in por["P2"]}
    assert ("2026-10", "20100000005") not in p2 and ("2026-10", "20100000006") not in p2
    g = p2[("2026-10", "20100000004")]
    assert g["detalle"]["cantidad"] == 1 and g["monto"] == round(1180.0 * 0.03, 2) and g["gravedad"] == "baja"
    (p3,) = por["P3"]
    assert p3["periodo"] == "2026-10" and p3["detalle"]["doc"] == "20100000006"
    (h6,) = por["H6"]
    assert h6["car"] == "U" and h6["gravedad"] == "media" and h6["detalle"]["oficial"] == 3.4
    assert h6["monto"] == round(342.0 - 342.0 * 3.4 / 3.42, 2)

    # El registro del mes muestra la situacion de hoy de cada contraparte.
    filas = client.get(f"/sire/empresas/{emp}/registro?periodo=2026-10&libro=RCE", headers=h).json()["filas"]
    chips = {f["car"]: [c["texto"] for c in f["padron"]] for f in filas}
    assert chips["C"] == ["No habido"] and chips["D"] == ["Sin capacidad operativa (SSCO)"] and chips["G"] == []
    assert chips["H"] == ["Agente de retención"]
