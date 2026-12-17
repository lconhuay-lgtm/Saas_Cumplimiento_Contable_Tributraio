"""
Modulo SIRE, fase C (app/hallazgos_sire.py): hallazgos del registro y su
revision. Datos ficticios.
"""
from app.models import CpeComprobante, LiquidacionComprobante, LiquidacionDeclaracion, LiquidacionRetencionPercepcion
from tests.test_datos_por_ruc import _validar
from tests.test_rbac_miembro import _armar_tenant_con_miembro
from tests.test_registro_sire import RUC, _fila
from tests.test_solo_sire import _solo_sire

PROVEEDOR = "20888888881"


def _armar(client, db):
    ctx = _armar_tenant_con_miembro(client, db)
    emp = ctx["empresa_asignada_id"]
    _solo_sire(db, emp)
    _validar(db, emp)
    # H1: compra anulada en SUNAT (el modulo Comprobantes ya la consulto).
    _fila(db, emp, "C1", "2026-11", "preliminar", "RCE", igv=180.0, numero="10")
    db.add(CpeComprobante(ruc=RUC, rol="recibido", libro="RCE", ruc_emisor=PROVEEDOR, tipo="01", serie="F001",
                          numero="10", periodo="2026-11", estado_sunat="2", estado_consulta="ok"))
    # H4: boleta de S/ 800 sin DNI; la de S/ 900 con DNI y la de S/ 500 sin DNI no cuentan.
    _fila(db, emp, "B1", "2026-11", "preliminar", "RVIE", igv=0.0, numero="5", doc="", tipo_comprobante="03",
          serie="B001", total=800.0, datos={"tipo doc identidad": "0"})
    _fila(db, emp, "B2", "2026-11", "preliminar", "RVIE", igv=0.0, numero="6", doc="71234567", tipo_comprobante="03",
          serie="B001", total=900.0, datos={"tipo doc identidad": "1"})
    _fila(db, emp, "B3", "2026-11", "preliminar", "RVIE", igv=0.0, numero="7", doc="", tipo_comprobante="03",
          serie="B001", total=500.0)
    # H5: compra de S/ 2,500 (C1 es de S/ 1,180: no).
    _fila(db, emp, "C2", "2026-11", "preliminar", "RCE", igv=381.36, numero="20", total=2500.0)
    # H7: nota de credito de compra sin referencia, y de venta que modifica una factura que no esta.
    _fila(db, emp, "N1", "2026-11", "preliminar", "RCE", igv=-18.0, numero="30", tipo_comprobante="07")
    _fila(db, emp, "N2", "2026-11", "preliminar", "RVIE", igv=-18.0, numero="40", tipo_comprobante="07",
          doc="20555555551", datos={"tipo cp modificado": "01", "serie cp modificado": "F001",
                                    "nro cp modificado": "99", "fecha emision doc modificado": "10/11/2026"})
    # H8: la misma factura en octubre (propuesta, sin presentar) y en noviembre.
    _fila(db, emp, "D1", "2026-10", "propuesta", "RCE", igv=90.0, numero="0050")
    _fila(db, emp, "D2", "2026-11", "preliminar", "RCE", igv=90.0, numero="50")
    # H9: percepcion de Aduanas sin su DAM; la otra si esta (tipo 50).
    _fila(db, emp, "M1", "2026-11", "preliminar", "RCE", igv=500.0, numero="777", tipo_comprobante="50",
          serie="118", doc="")
    db.add_all([
        LiquidacionRetencionPercepcion(empresa_id=emp, tipo="percepcion", origen="aduanas", documento="LC-1",
                                       periodo="2026-11", monto=350.0, referencia="118-2026-10-000123"),
        LiquidacionRetencionPercepcion(empresa_id=emp, tipo="percepcion", origen="aduanas", documento="LC-2",
                                       periodo="2026-11", monto=120.0, referencia="118-2026-10-000777"),
        # H10: el 0621 de noviembre no coincide con el registro presentado.
        LiquidacionDeclaracion(empresa_id=emp, periodo="2026-11", num_orden="9",
                               casillas={"100": 0, "131": 0, "107": 0, "178": 0}),
    ])
    db.commit()
    return ctx, emp


def test_hallazgos_del_registro(client, db_session):
    ctx, emp = _armar(client, db_session)
    url = f"/sire/empresas/{emp}/hallazgos?anio=2026"
    r = client.get(url, headers=ctx["headers_miembro"])
    assert r.status_code == 200, r.text
    datos = r.json()
    lista = datos["hallazgos"]
    por_tipo = {}
    for h in lista:
        por_tipo.setdefault(h["tipo"], []).append(h)
    assert set(por_tipo) == {"H1", "H4", "H5", "H7", "H8", "H9", "H10"}
    assert datos["puede_revisar"] is True and datos["reglas"]["boleta_identificar_desde"] == 700

    h1 = por_tipo["H1"][0]
    assert (h1["gravedad"], h1["monto"], h1["car"]) == ("alta", 180.0, "C1")
    assert h1["comprobante"]["estado_sunat"] == "2"  # el PDF a un clic
    assert [h["car"] for h in por_tipo["H4"]] == ["B1"]
    assert [(h["car"], h["gravedad"]) for h in por_tipo["H5"]] == [("C2", "baja")]
    assert sorted(h["detalle"]["motivo"] for h in por_tipo["H7"]) == ["no_esta", "sin_referencia"]
    h8 = por_tipo["H8"][0]
    assert (h8["gravedad"], h8["periodo"], h8["monto"]) == ("alta", "2026-11", 90.0)
    assert [v["periodo"] for v in h8["detalle"]["veces"]] == ["2026-10", "2026-11"]
    assert [h["detalle"]["dam"] for h in por_tipo["H9"]] == ["118-2026-10-000123"]
    conceptos = {d["concepto"] for d in por_tipo["H10"][0]["detalle"]["diferencias"]}
    assert "Crédito fiscal" in conceptos
    # Altas primero.
    assert lista[0]["gravedad"] == "alta"

    # Revision: justificar pide motivo; queda quien y cuando.
    put = f"/sire/empresas/{emp}/hallazgos/{h1['id']}"
    assert client.put(put, json={"estado": "justificado"}, headers=ctx["headers_miembro"]).status_code == 422
    r = client.put(put, json={"estado": "justificado", "motivo": "Se emitió nota de crédito en diciembre"},
                   headers=ctx["headers_miembro"])
    assert r.status_code == 200, r.text
    assert r.json()["estado"] == "justificado" and r.json()["revisado_por"]

    # La lista de todas las empresas cuenta los abiertos; el monto no suma los de gravedad baja.
    fila = client.get("/sire/panel?anio=2026", headers=ctx["headers_miembro"]).json()["empresas"][0]
    abiertos = [h for h in lista if h["id"] != h1["id"]]
    assert fila["hallazgos"]["abiertos"] == len(abiertos)
    assert fila["hallazgos"]["monto"] == round(sum(h["monto"] for h in abiertos if h["gravedad"] != "baja"), 2)

    # Corregido en SUNAT (se quita el duplicado de octubre): el hallazgo queda resuelto solo y la
    # revision del otro se conserva al recalcular.
    db_session.query(LiquidacionComprobante).filter(LiquidacionComprobante.car_sunat == "D1").delete()
    db_session.commit()
    lista = client.get(url, headers=ctx["headers_miembro"]).json()["hallazgos"]
    h8 = next(h for h in lista if h["tipo"] == "H8")
    assert h8["vigente"] is False and h8["resuelto_en"]
    assert next(h for h in lista if h["id"] == h1["id"])["estado"] == "justificado"


def test_revisar_requiere_llevar_la_empresa(client, db_session):
    ctx, emp = _armar(client, db_session)
    lista = client.get(f"/sire/empresas/{emp}/hallazgos?anio=2026", headers=ctx["headers_admin"]).json()["hallazgos"]
    # El admin puede; la empresa ajena no es del miembro (404).
    r = client.put(f"/sire/empresas/{emp}/hallazgos/{lista[0]['id']}", json={"estado": "no_aplica"},
                   headers=ctx["headers_admin"])
    assert r.status_code == 200 and r.json()["estado"] == "no_aplica"
    assert client.get(f"/sire/empresas/{ctx['empresa_ajena_id']}/hallazgos", headers=ctx["headers_miembro"]).status_code == 404
