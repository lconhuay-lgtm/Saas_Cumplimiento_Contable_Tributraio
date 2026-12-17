"""
Preliminar del SIRE y liquidaciones de compra (Fase 1 del modulo Comprobantes
de pago): que comprobantes valen en cada mes, el XML de las LC, la lectura con
el preliminar en los meses presentados y la vista de compras del ano.
Datos ficticios; los montos y el CAR copian los de KHASP 02/2026.
"""
import uuid
from datetime import date

from sqlalchemy.orm import sessionmaker

import app.jobs_liquidacion as jobs_liquidacion
import app.routers.liquidacion as liquidacion
import lectores_liquidacion
from app.comprobantes_vigentes import car_liquidacion_compra, filtro_vigentes, fuente_del_periodo, lc_fuera_del_preliminar
from app.liquidaciones_compra import montos_del_xml, normalizar_liquidacion_compra
from app.models import LiquidacionComprobante, LiquidacionLectura
from app.sire_api import presentado
from tests.test_liquidacion_lecturas import _preparar_empresa

XML_LC = """<?xml version="1.0" encoding="utf-8" standalone="no"?>
<SelfBilledInvoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:SelfBilledInvoice-2"
  xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
  xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
  <cbc:ID>E001-498</cbc:ID>
  <cbc:IssueDate>2026-02-24</cbc:IssueDate>
  <cbc:InvoiceTypeCode>04</cbc:InvoiceTypeCode>
  <cbc:DocumentCurrencyCode>PEN</cbc:DocumentCurrencyCode>
  <cac:TaxTotal>
    <cbc:TaxAmount currencyID="PEN">{igv}</cbc:TaxAmount>
    <cac:TaxSubtotal>
      <cbc:TaxableAmount currencyID="PEN">{base}</cbc:TaxableAmount>
      <cbc:TaxAmount currencyID="PEN">{igv}</cbc:TaxAmount>
      <cac:TaxCategory><cac:TaxScheme><cbc:ID>1000</cbc:ID><cbc:Name>IGV</cbc:Name></cac:TaxScheme></cac:TaxCategory>
    </cac:TaxSubtotal>
    <cac:TaxSubtotal>
      <cbc:TaxableAmount currencyID="PEN">40392.17</cbc:TaxableAmount>
      <cbc:TaxAmount currencyID="PEN">0.00</cbc:TaxAmount>
      <cac:TaxCategory><cac:TaxScheme><cbc:ID>9997</cbc:ID><cbc:Name>EXO</cbc:Name></cac:TaxScheme></cac:TaxCategory>
    </cac:TaxSubtotal>
  </cac:TaxTotal>
  <cac:LegalMonetaryTotal>
    <cbc:LineExtensionAmount currencyID="PEN">{valor}</cbc:LineExtensionAmount>
    <cbc:TaxInclusiveAmount currencyID="PEN">{total}</cbc:TaxInclusiveAmount>
    <cbc:PayableAmount currencyID="PEN">{total}</cbc:PayableAmount>
  </cac:LegalMonetaryTotal>
</SelfBilledInvoice>"""


def _xml(base="0.00", igv="0.00", valor="40391.00", total="40391.00"):
    return XML_LC.format(base=base, igv=igv, valor=valor, total=total)


def _fila_lc(numero="498", estado="ACEPTADA", fecha="24/02/2026", xml=None):
    return {"serie": "E001", "numero": numero, "fecha_emision": fecha, "tipo_documento": "DNI", "documento": "71765329",
            "nombre": "VENDEDOR UNO", "estado": estado, "xml": _xml() if xml is None else xml}


def _comprobante(car, periodo, fuente, igv=18.0, tipo="01", libro="RCE", numero="1"):
    base = {"fecha_emision": f"{periodo}-05", "tipo_comprobante": tipo, "serie": "F001", "numero": numero,
            "doc_contraparte": "20888888881", "nombre_contraparte": "PROVEEDOR", "base_gravada": igv / 0.18 if igv else 0.0,
            "igv": igv, "descuento_base": 0.0, "descuento_igv": 0.0, "base_dgng": 0.0, "igv_dgng": 0.0, "no_gravado": 0.0,
            "exportacion": 0.0, "total": igv / 0.18 * 1.18 if igv else 0.0, "moneda": "PEN", "detraccion": "", "dam": "",
            "datos": {}, "periodo": periodo, "car_sunat": car}
    return base


def test_car_y_montos_de_la_liquidacion_de_compra():
    # Igual al CAR del preliminar de KHASP 02/2026.
    assert car_liquidacion_compra("77326595", "E001", "497") == "0007732659504E0010000000497"
    assert car_liquidacion_compra("77326595 ", "e001", "00497") == "0007732659504E0010000000497"

    # Exonerada: el no gravado es el valor de compra (40,391), no lo que dice la cabecera (40,392.17).
    assert montos_del_xml(_xml()) == {"base_gravada": 0.0, "igv": 0.0, "no_gravado": 40391.0, "total": 40391.0, "moneda": "PEN"}
    # Gravada con IGV.
    assert montos_del_xml(_xml(base="1000.00", igv="180.00", valor="1000.00", total="1180.00")) == {
        "base_gravada": 1000.0, "igv": 180.0, "no_gravado": 0.0, "total": 1180.0, "moneda": "PEN"}

    lc = normalizar_liquidacion_compra(_fila_lc())
    assert (lc["car_sunat"], lc["periodo"], lc["fecha_emision"], lc["tipo_comprobante"]) == (
        "0007176532904E0010000000498", "2026-02", "2026-02-24", "04")
    assert (lc["doc_contraparte"], lc["no_gravado"], lc["total"], lc["datos"]["tipo doc identidad"]) == ("71765329", 40391.0, 40391.0, "1")
    # Solo cuentan las aceptadas y con XML legible.
    assert normalizar_liquidacion_compra(_fila_lc(estado="ANULADA")) is None
    assert normalizar_liquidacion_compra(_fila_lc(xml="<roto")) is None


def test_estado_presentado_del_sire():
    assert presentado("Presentado") and presentado(" presentado ")
    assert not presentado("No Presentado") and not presentado(None) and not presentado("")


def test_preliminar_manda_y_la_propuesta_se_completa_con_las_lc(db_session):
    emp = str(uuid.uuid4())
    aplicar = jobs_liquidacion.aplicar_comprobantes
    ahora = jobs_liquidacion._ahora_utc()
    # Setiembre: propuesta (2 facturas) y preliminar (las 2 + una LC).
    aplicar(db_session, emp, "RCE", "2026-09", [_comprobante("A", "2026-09", "p"), _comprobante("B", "2026-09", "p")], ahora)
    aplicar(db_session, emp, "RCE", "2026-09", [_comprobante("A", "2026-09", "x"), _comprobante("B", "2026-09", "x"),
                                                _comprobante("LC1", "2026-09", "x", igv=0, tipo="04")], ahora, fuente="preliminar")
    # Octubre: sin preliminar; propuesta (C) + dos LC del Menu SOL, una de ellas (C) ya en la propuesta.
    aplicar(db_session, emp, "RCE", "2026-10", [_comprobante("C", "2026-10", "p")], ahora)
    aplicar(db_session, emp, "RCE", "2026-10", [_comprobante("C", "2026-10", "lc"), _comprobante("LC2", "2026-10", "lc", tipo="04")],
            ahora, fuente="lc")
    # Una LC del Menu SOL en setiembre no cuenta: setiembre ya tiene preliminar.
    aplicar(db_session, emp, "RCE", "2026-09", [_comprobante("LC9", "2026-09", "lc", tipo="04")], ahora, fuente="lc")
    db_session.commit()

    def vigentes(desde, hasta=None):
        return sorted((c.periodo, c.car_sunat, c.fuente) for c in db_session.query(LiquidacionComprobante).filter(
            filtro_vigentes(db_session, emp, "RCE", desde, hasta)))

    assert vigentes("2026-09") == [("2026-09", "A", "preliminar"), ("2026-09", "B", "preliminar"), ("2026-09", "LC1", "preliminar")]
    assert vigentes("2026-10") == [("2026-10", "C", "propuesta"), ("2026-10", "LC2", "lc")]
    assert len(vigentes("2026-09", "2026-10")) == 5
    assert vigentes("2026-11") == []
    assert fuente_del_periodo(db_session, emp, "RCE", "2026-09") == "preliminar"
    assert fuente_del_periodo(db_session, emp, "RCE", "2026-10") == "propuesta"
    # Las ventas no se mezclan con las compras.
    assert db_session.query(LiquidacionComprobante).filter(filtro_vigentes(db_session, emp, "RVIE", "2026-09")).count() == 0

    # Alerta: LC9 se emitio en setiembre (ya con preliminar) y no esta en ningun preliminar.
    assert [c.car_sunat for c in lc_fuera_del_preliminar(db_session, emp, "2026-09")] == ["LC9"]
    # Octubre no tiene preliminar: sus LC ya se suman a la propuesta, no hay alerta.
    assert lc_fuera_del_preliminar(db_session, emp, "2026-10") == []
    # Si la LC esta en el preliminar de su mes o de otro mes posterior, tampoco.
    aplicar(db_session, emp, "RCE", "2026-09", [_comprobante("LC9", "2026-09", "lc", tipo="04"),
                                                _comprobante("LC1", "2026-09", "lc", tipo="04")], ahora, fuente="lc")
    aplicar(db_session, emp, "RCE", "2026-11", [_comprobante("LC9", "2026-11", "x", tipo="04")], ahora, fuente="preliminar")
    db_session.commit()
    assert lc_fuera_del_preliminar(db_session, emp, "2026-01", "2026-12") == []


def test_lectura_con_preliminar_y_liquidaciones_de_compra(client, db_session, monkeypatch):
    ctx = _preparar_empresa(client, db_session)
    emp, h = ctx["empresa_asignada_id"], ctx["headers_miembro"]
    monkeypatch.setattr(jobs_liquidacion, "SessionLocal", sessionmaker(bind=db_session.get_bind(), autoflush=False))
    monkeypatch.setattr(jobs_liquidacion, "_esperar_turno_sire", lambda: None)
    monkeypatch.setattr(jobs_liquidacion, "obtener_token", lambda *a: "token")
    monkeypatch.setattr(jobs_liquidacion, "hoy_peru", lambda: date(2026, 11, 3))
    monkeypatch.setattr(liquidacion, "hoy_peru", lambda: date(2026, 11, 3))
    # Agosto y setiembre presentados (agosto sin preliminar: se declaro sin reemplazar), octubre no.
    monkeypatch.setattr(jobs_liquidacion, "estados_periodos", lambda token, libro: {
        "2026-08": "Presentado", "2026-09": "Presentado", "2026-10": "No Presentado"})
    pedidos = []

    def _propuesta(token, libro, periodo, ticket=None):
        pedidos.append(("propuesta", libro, periodo))
        return [_comprobante(f"{libro}-P-{periodo}", periodo, "p", libro=libro)]

    def _preliminar(token, libro, periodo, ticket=None):
        pedidos.append(("preliminar", libro, periodo))
        if periodo == "2026-08":
            return None
        return [_comprobante(f"{libro}-P-{periodo}", periodo, "x", libro=libro),
                _comprobante(f"{libro}-LC-{periodo}", periodo, "x", igv=0, tipo="04", libro=libro)]

    sol = []

    def _menu_sol(**kw):
        sol.append(kw["liquidaciones_compra"])
        kw["on_progreso"]("leyendo_liquidaciones_compra")
        return {"ok": True, "error": None, "resultados": {"liquidaciones_compra": {"ok": True, "error": None, "filas": [
            _fila_lc("7", fecha="10/10/2026"), _fila_lc("8", estado="RECHAZADA", fecha="11/10/2026"),
        ]}}}

    monkeypatch.setattr(jobs_liquidacion, "descargar_propuesta", _propuesta)
    monkeypatch.setattr(jobs_liquidacion, "descargar_preliminar", _preliminar)
    monkeypatch.setattr(lectores_liquidacion, "leer_menu_sol", _menu_sol)

    lecturas = jobs_liquidacion.crear_lecturas(db_session, emp, None, "2026-10", ["liquidaciones_compra", "sire"],
                                               rangos={"sire": ("2026-08", "2026-10")})
    db_session.commit()
    jobs_liquidacion.ejecutar_lecturas_liquidacion([l.id for l in lecturas])

    db_session.expire_all()
    assert {l.fuente: (l.estado, l.error) for l in db_session.query(LiquidacionLectura)} == {
        "liquidaciones_compra": ("completado", None), "sire": ("completado", None)}
    assert sol == [(date(2026, 10, 1), date(2026, 10, 31))]
    # Presentado: primero el preliminar; sin preliminar (agosto), la propuesta. No presentado: solo la propuesta.
    # Presentado con preliminar (setiembre): tambien la propuesta, para compararlas (modulo SIRE, fase D).
    assert pedidos == [
        ("preliminar", "RVIE", "2026-08"), ("propuesta", "RVIE", "2026-08"),
        ("preliminar", "RCE", "2026-08"), ("propuesta", "RCE", "2026-08"),
        ("preliminar", "RVIE", "2026-09"), ("propuesta", "RVIE", "2026-09"),
        ("preliminar", "RCE", "2026-09"), ("propuesta", "RCE", "2026-09"),
        ("propuesta", "RVIE", "2026-10"), ("propuesta", "RCE", "2026-10"),
    ]
    (lc,) = db_session.query(LiquidacionComprobante).filter(LiquidacionComprobante.fuente == "lc").all()
    assert (lc.periodo, lc.serie, lc.numero, lc.libro, lc.no_gravado) == ("2026-10", "E001", "7", "RCE", 40391.0)

    # Revision de compras: setiembre sale del preliminar (con su LC); octubre, de la propuesta mas la LC del Menu SOL.
    setiembre = client.get(f"/empresas/{emp}/liquidacion/compras?periodo=2026-09", headers=h).json()
    assert setiembre["fuente"] == "preliminar" and setiembre["liquidaciones_compra"] == 0
    assert sorted((f["tipo_comprobante"], f["fuente"]) for f in setiembre["filas"]) == [("01", "preliminar"), ("04", "preliminar")]
    octubre = client.get(f"/empresas/{emp}/liquidacion/compras?periodo=2026-10", headers=h).json()
    assert octubre["fuente"] == "propuesta" and octubre["liquidaciones_compra"] == 1
    assert sorted((f["tipo_comprobante"], f["fuente"]) for f in octubre["filas"]) == [("01", "propuesta"), ("04", "lc")]
    vista = client.get(f"/empresas/{emp}/liquidacion/lecturas?periodo=2026-10", headers=h).json()
    assert vista["resumen"]["liquidaciones_compra"] == {"cantidad": 1, "monto": 40391.0, "fuera_del_preliminar": 0}
    assert vista["resumen"]["compras"]["cantidad"] == 2
    assert octubre["lc_fuera_del_preliminar"] == [] and setiembre["lc_fuera_del_preliminar"] == []

    # Una LC aceptada de setiembre que no esta en el preliminar (como KHASP E001-492): no cuenta y se avisa.
    jobs_liquidacion.aplicar_comprobantes(db_session, emp, "RCE", "2026-09", [normalizar_liquidacion_compra(
        _fila_lc("492", fecha="20/09/2026"))], jobs_liquidacion._ahora_utc(), fuente="lc")
    db_session.commit()
    setiembre = client.get(f"/empresas/{emp}/liquidacion/compras?periodo=2026-09", headers=h).json()
    assert len(setiembre["filas"]) == 2
    (fuera,) = setiembre["lc_fuera_del_preliminar"]
    assert (fuera["serie"], fuera["numero"], fuera["periodo"], fuera["doc_vendedor"], fuera["vendedor"], fuera["total"]) == (
        "E001", "492", "2026-09", "71765329", "VENDEDOR UNO", 40391.0)
    vista = client.get(f"/empresas/{emp}/liquidacion/lecturas?periodo=2026-09", headers=h).json()
    assert vista["resumen"]["liquidaciones_compra"]["fuera_del_preliminar"] == 1

    # Compras del ano: enero a noviembre (mes en curso).
    anual = client.get(f"/empresas/{emp}/liquidacion/compras/anual?anio=2026", headers=h).json()
    meses = {m["periodo"]: m for m in anual["meses"]}
    assert list(meses) == [f"2026-{m:02d}" for m in range(1, 12)]
    assert (meses["2026-01"]["leido"], meses["2026-01"]["fuente"]) == (False, None)
    assert (meses["2026-08"]["fuente"], meses["2026-08"]["cantidad"]) == ("propuesta", 1)
    assert (meses["2026-09"]["fuente"], meses["2026-09"]["cantidad"], meses["2026-09"]["liquidaciones_compra"]) == ("preliminar", 2, 1)
    assert (meses["2026-10"]["fuente"], meses["2026-10"]["cantidad"], meses["2026-10"]["liquidaciones_compra"]) == ("propuesta", 2, 1)
    assert anual["totales"]["cantidad"] == 5 and len(anual["filas"]) == 5
    assert (meses["2026-09"]["lc_fuera_del_preliminar"], meses["2026-10"]["lc_fuera_del_preliminar"]) == (1, 0)
    assert anual["totales"]["lc_fuera_del_preliminar"] == 1
    assert [f["numero"] for f in anual["lc_fuera_del_preliminar"]] == ["492"]
    assert anual["puede_leer"] is True and anual["tiene_api"] is True and anual["en_curso"] is False
    assert client.get(f"/empresas/{emp}/liquidacion/compras/anual?anio=2027", headers=h).status_code == 400
    assert client.get(f"/empresas/{ctx['empresa_ajena_id']}/liquidacion/compras/anual?anio=2026", headers=h).status_code == 404

    # Leer el ano: todo lo que no tiene preliminar (enero a noviembre; setiembre queda en medio y se relee).
    encoladas = []
    monkeypatch.setattr(liquidacion, "encolar_lecturas", lambda lecturas: encoladas.append(
        [(l.fuente, l.periodo_desde, l.periodo_hasta) for l in lecturas]))
    r = client.post(f"/empresas/{emp}/liquidacion/compras/anual/leer", json={"anio": 2026}, headers=h)
    assert r.status_code == 202, r.text
    assert r.json() == {"desde": "2026-01", "hasta": "2026-11", "meses": 11}
    assert encoladas == [[("sire", "2026-01", "2026-11")]]
    assert client.post(f"/empresas/{emp}/liquidacion/compras/anual/leer", json={"anio": 2026}, headers=h).status_code == 409
