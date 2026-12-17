"""
Modulo SIRE, fase A (app/registro_sire.py, app/routers/registro_sire.py): la
consulta del registro del ano con lo que ya se lee. Datos ficticios.
"""
import io
from datetime import datetime, timezone

from openpyxl import load_workbook

from app.cronograma_sunat import grupo_para_empresa
from app.models import (
    CpeArchivo, CpeComprobante, CronogramaVencimiento, Empresa, LiquidacionComprobante, LiquidacionDeclaracion,
    SireEstadoPeriodo,
)
from tests.test_comprobantes_vigentes import _comprobante
from tests.test_datos_por_ruc import _validar
from tests.test_rbac_miembro import _armar_tenant_con_miembro
from tests.test_solo_sire import _solo_sire

RUC = "20111111111"


def _fila(db, emp, car, periodo, fuente, libro, igv=18.0, numero="1", doc="20888888881", nombre="PROVEEDOR", **extra):
    datos = {**_comprobante(car, periodo, fuente, igv=igv, libro=libro, numero=numero), "doc_contraparte": doc,
             "nombre_contraparte": nombre, **extra}
    datos["fecha_emision"] = datetime.strptime(datos["fecha_emision"], "%Y-%m-%d").date()
    db.add(LiquidacionComprobante(empresa_id=emp, libro=libro, fuente=fuente, **datos))


def _preparar(client, db):
    ctx = _armar_tenant_con_miembro(client, db)
    emp = ctx["empresa_asignada_id"]
    _solo_sire(db, emp)
    # Octubre sin presentar: vale la propuesta mas las liquidaciones de compra que no trae.
    _fila(db, emp, "V1", "2026-10", "propuesta", "RVIE", igv=180.0, numero="00000001", doc="20555555551", nombre="CLIENTE GRANDE")
    _fila(db, emp, "V2", "2026-10", "propuesta", "RVIE", igv=90.0, numero="2", doc="20555555552", nombre="CLIENTE CHICO")
    _fila(db, emp, "V3", "2026-10", "propuesta", "RVIE", igv=-18.0, numero="3", doc="20555555551", nombre="CLIENTE GRANDE", tipo_comprobante="07")
    _fila(db, emp, "C1", "2026-10", "propuesta", "RCE", igv=180.0, numero="10")
    _fila(db, emp, "C1", "2026-10", "lc", "RCE", igv=180.0, numero="10")  # ya esta en la propuesta: no se cuenta dos veces
    _fila(db, emp, "LC1", "2026-10", "lc", "RCE", igv=0.0, numero="11", doc="10777777771", nombre="AGRICULTOR",
          no_gravado=200.0, total=200.0, tipo_comprobante="04")
    # Noviembre presentado: vale el preliminar (la propuesta no cuenta).
    _fila(db, emp, "C2", "2026-11", "propuesta", "RCE", igv=900.0, numero="20")
    _fila(db, emp, "C3", "2026-11", "preliminar", "RCE", igv=36.0, numero="21", doc="20999999991", nombre="PROVEEDOR NUEVO")
    db.add_all([
        SireEstadoPeriodo(empresa_id=emp, libro="RVIE", periodo="2026-10", cod_estado="01", des_estado="Presentado", presentado=True),
        SireEstadoPeriodo(empresa_id=emp, libro="RCE", periodo="2026-10", cod_estado="03", des_estado="No presentado", presentado=False),
        CronogramaVencimiento(periodo_tributario="2026-10", grupo=grupo_para_empresa(RUC, False), tipo="sire",
                              fecha_vencimiento=datetime(2026, 11, 14, tzinfo=timezone.utc)),
        LiquidacionDeclaracion(empresa_id=emp, periodo="2026-10", num_orden="123", casillas={"100": 1400, "131": 252, "178": 180, "140": 72}),
    ])
    # El PDF de la primera factura ya se trajo (modulo Comprobantes, por RUC).
    c = CpeComprobante(ruc=RUC, rol="emitido", libro="RVIE", ruc_emisor=RUC, tipo="01", serie="F001", numero="1",
                       periodo="2026-10", estado_consulta="ok")
    c.archivos = [CpeArchivo(tipo="pdf", estado="ok", referencia="x/pdf.zip"), CpeArchivo(tipo="xml", estado="pendiente")]
    db.add(c)
    db.commit()
    return ctx, emp


def test_panel_del_anio_con_cifras_vigentes_y_presentacion(client, db_session):
    ctx, emp = _preparar(client, db_session)
    r = client.get("/sire/panel?anio=2026", headers=ctx["headers_miembro"])
    assert r.status_code == 200, r.text
    datos = r.json()
    assert datos["anio"] == 2026 and datos["ultimo_periodo"] == "2026-11"
    assert [e["empresa_id"] for e in datos["empresas"]] == [emp]  # la ajena no es del miembro
    fila = datos["empresas"][0]
    assert fila["lectura"] == "lee" and fila["archivos_visibles"] is False

    octubre = fila["meses"]["2026-10"]
    assert octubre["rvie"] == {"cantidad": 3, "base": 1400.0, "igv": 252.0, "no_gravado": 0.0, "exportacion": 0.0,
                               "total": 1652.0, "fuente": "propuesta"}
    assert (octubre["rce"]["cantidad"], octubre["rce"]["base"], octubre["rce"]["igv"], octubre["rce"]["no_gravado"]) == (2, 1000.0, 180.0, 200.0)
    assert octubre["presentacion"]["rvie"] == "presentado" and octubre["presentacion"]["rce"] == "vencido"
    noviembre = fila["meses"]["2026-11"]
    assert noviembre["rvie"] is None and (noviembre["rce"]["igv"], noviembre["rce"]["fuente"]) == (36.0, "preliminar")

    # El admin ve tambien la otra empresa (activa), sin credenciales.
    client.patch(f"/empresas/{ctx['empresa_ajena_id']}", json={"activo": True}, headers=ctx["headers_admin"])
    todas = client.get("/sire/panel?anio=2026", headers=ctx["headers_admin"]).json()["empresas"]
    assert {e["empresa_id"]: e["lectura"] for e in todas} == {emp: "lee", ctx["empresa_ajena_id"]: "sin_api"}


def test_registro_del_mes_con_pdf_solo_con_clave_validada(client, db_session):
    ctx, emp = _preparar(client, db_session)
    url = f"/empresas/{emp}"
    r = client.get(f"/sire{url}/registro?periodo=2026-10&libro=RVIE", headers=ctx["headers_miembro"]).json()
    assert r["fuente"] == "propuesta" and r["totales"]["cantidad"] == 3 and r["totales"]["igv"] == 252.0
    assert r["archivos_visibles"] is False and all(f["comprobante"] is None for f in r["filas"])

    _validar(db_session, emp)
    r = client.get(f"/sire{url}/registro?periodo=2026-10&libro=RVIE", headers=ctx["headers_miembro"]).json()
    factura = next(f for f in r["filas"] if f["car"] == "V1")
    assert factura["comprobante"]["serie"] == "F001"
    assert [(a["tipo"], a["estado"]) for a in factura["comprobante"]["archivos"]] == [("pdf", "ok"), ("xml", "pendiente")]
    assert next(f for f in r["filas"] if f["car"] == "V2")["comprobante"] is None

    compras = client.get(f"/sire{url}/registro?periodo=2026-10&libro=RCE", headers=ctx["headers_miembro"]).json()
    assert sorted(f["fuente"] for f in compras["filas"]) == ["lc", "propuesta"]
    nov = client.get(f"/sire{url}/registro?periodo=2026-11&libro=RCE", headers=ctx["headers_miembro"]).json()
    assert nov["fuente"] == "preliminar" and [f["car"] for f in nov["filas"]] == ["C3"]

    assert client.get(f"/sire{url}/registro?periodo=2026-13", headers=ctx["headers_miembro"]).status_code == 422
    assert client.get(f"/sire/empresas/{ctx['empresa_ajena_id']}/registro?periodo=2026-10",
                      headers=ctx["headers_miembro"]).status_code == 404


def test_buscar_en_el_anio(client, db_session):
    ctx, emp = _preparar(client, db_session)

    def buscar(q):
        r = client.get(f"/sire/empresas/{emp}/buscar", params={"q": q, "anio": 2026}, headers=ctx["headers_miembro"])
        assert r.status_code == 200, r.text
        return sorted(f["car"] for f in r.json()["resultados"])

    assert buscar("cliente grande") == ["V1", "V3"]
    assert buscar("20555555552") == ["V2"]
    assert buscar("F001-1") == ["V1"]  # sin ceros a la izquierda
    assert buscar("1,180.00") == ["C1", "V1"]  # monto total exacto
    assert buscar("propuesta") == []  # no busca en la fuente
    assert buscar("PROVEEDOR NUEVO") == ["C3"]  # el preliminar de noviembre, no la propuesta
    assert client.get(f"/sire/empresas/{emp}/buscar?q=a", headers=ctx["headers_miembro"]).status_code == 422


def test_resumen_anual(client, db_session):
    ctx, emp = _preparar(client, db_session)
    r = client.get(f"/sire/empresas/{emp}/resumen?anio=2026", headers=ctx["headers_miembro"])
    assert r.status_code == 200, r.text
    datos = r.json()
    assert datos["ruc"] == RUC and datos["lectura"] == "lee" and 2026 in datos["anios"]
    meses = {m["periodo"]: m for m in datos["meses"]}
    assert len(meses) == 12 and meses["2026-01"]["igv_resultante"] is None
    assert meses["2026-10"]["igv_resultante"] == 72.0
    assert meses["2026-10"]["declarado"] == {"ventas_base": 1400.0, "igv_ventas": 252.0, "compras_base": 0.0,
                                            "credito": 180.0, "resultado": 72.0}
    assert meses["2026-11"]["igv_resultante"] == -36.0 and meses["2026-11"]["declarado"] is None

    clientes = datos["clientes"]
    assert clientes["contrapartes"] == 2 and clientes["lista"][0]["nombre"] == "CLIENTE GRANDE"
    assert clientes["lista"][-1]["acumulado"] == 100.0
    # Octubre es el primer mes guardado: sus proveedores no cuentan como nuevos.
    assert [(m["periodo"], [p["doc"] for p in m["proveedores"]]) for m in datos["proveedores_nuevos"]] == [
        ("2026-11", ["20999999991"])]


def test_excel_del_registro(client, db_session):
    ctx, emp = _preparar(client, db_session)
    r = client.get(f"/sire/empresas/{emp}/excel?anio=2026", headers=ctx["headers_miembro"])
    assert r.status_code == 200, r.text
    assert f"SIRE {RUC} 2026.xlsx" in r.headers["content-disposition"]
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Ventas (RVIE)", "Compras (RCE)"]
    ventas = wb["Ventas (RVIE)"]
    assert ventas.cell(row=4, column=10).value == "BI gravada"
    assert ventas.cell(row=8, column=1).value == "Total (3 comprobantes)"
    assert ventas.cell(row=8, column=10).value == 1400.0
    assert wb["Compras (RCE)"].cell(row=8, column=1).value == "Total (3 comprobantes)"  # oct: propuesta + LC; nov: preliminar

    solo = client.get(f"/sire/empresas/{emp}/excel?periodo=2026-11&libro=RCE", headers=ctx["headers_miembro"])
    assert load_workbook(io.BytesIO(solo.content)).sheetnames == ["Compras (RCE)"]
    assert client.get(f"/sire/empresas/{emp}/excel?periodo=2026-09", headers=ctx["headers_miembro"]).status_code == 404
    assert client.get(f"/sire/empresas/{emp}/excel", headers=ctx["headers_miembro"]).status_code == 422
