"""
Respaldo para los comprobantes que la API de la Nueva Consulta no entrega: la
consulta anterior del Menu SOL (11.9.5.1.1 "Consultar Factura, Boletas y Notas",
ww1.sunat.gob.pe/ol-ti-itconscpegem). Solo consultas.

Por que (verificado el 06/12/2026 con MISKY): la API responde 500 siempre a las
facturas del BCP (20100047218) -datos, PDF, XML y CDR-, mientras esta consulta
si las muestra. Lo que da es un "reporte" con los datos tributarios (emisor,
cliente, items, totales, leyenda): SUNAT avisa que no es representacion impresa
ni tiene validez tributaria. El XML de un comprobante recibido no se puede bajar
aqui (la pagina solo ofrece "Visualizar"; descargarFactura responde 404).

Pasos (los mismos de la pagina, sin Chrome):
  1. sesion del Menu SOL con la Clave SOL (cpe_sunat.sesion_sol);
  2. MenuInternet.htm?action=execute&code=11.9.5.1.1 y consultar.do?action=mostrarCriterios;
  3. POST consultar.do action=realizarConsulta (tipoConsulta, rucEmisor, serie, numero):
     responde un <textarea> con {"codeError": 0, "data": "[{...fila...}]"};
  4. GET consultar.do?action=verImprimirFactura&rowIndex=0: el reporte en HTML.
El HTML de SUNAT no se guarda tal cual: se leen sus datos y se arma un HTML propio
(sin scripts, todo escapado) que se ve en el visor de la app.
"""
import html as html_lib
import json
import re

import requests
from bs4 import BeautifulSoup

from app.cpe_sunat import ErrorCpe, ErrorIngreso, sesion_sol

OPCION = "11.9.5.1.1"
URL_OPCION = f"https://e-menu.sunat.gob.pe/cl-ti-itmenu/MenuInternet.htm?action=execute&code={OPCION}&s=ww1"
BASE = "https://ww1.sunat.gob.pe/ol-ti-itconscpegem/consultar.do"
TIMEOUT = 60

# tipoConsulta de la pagina: (rol, tipo del SIRE, es de boleta) -> codigo.
# Los recibidos de boleta no se pueden consultar aqui.
TIPOS_CONSULTA = {
    ("emitido", "01", False): "10", ("recibido", "01", False): "11",
    ("emitido", "07", False): "13", ("recibido", "07", False): "14",
    ("emitido", "08", False): "15", ("recibido", "08", False): "16",
    ("emitido", "03", True): "17", ("emitido", "07", True): "20", ("emitido", "08", True): "22",
}
MONEDAS = {"SOLES": "PEN", "DOLAR AMERICANO": "USD", "DOLARES AMERICANOS": "USD", "EURO": "EUR", "EUROS": "EUR"}
ESTADOS = {"0": "Activo", "1": "Baja", "2": "Anulado o revertido"}


def tipo_consulta(rol: str, tipo: str, serie: str) -> str | None:
    """Codigo tipoConsulta para ese comprobante, o None si esta consulta no lo tiene."""
    de_boleta = tipo == "03" or (serie or "").upper().startswith(("B", "EB"))
    return TIPOS_CONSULTA.get((rol, tipo, de_boleta))


def _texto(nodo) -> str:
    return re.sub(r"\s+", " ", nodo.get_text(" ") if nodo is not None else "").replace("\xa0", " ").strip()


def _monto(texto: str) -> float | None:
    limpio = re.sub(r"[^0-9.,\-]", "", texto or "").replace(",", "")
    try:
        return float(limpio) if limpio not in ("", "-", ".") else None
    except ValueError:
        return None


def _fecha(texto: str) -> str:
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", texto or "")
    return f"{m.group(3)}/{m.group(2)}/{m.group(1)}" if m else (texto or "")


def leer_fila(respuesta: str) -> list[dict]:
    """Filas del resultado de realizarConsulta (el JSON va dentro de un <textarea>). Lanza ErrorCpe."""
    m = re.search(r"<textarea[^>]*>(.*?)</textarea>", respuesta or "", re.S | re.I)
    try:
        cuerpo = json.loads(html_lib.unescape(m.group(1))) if m else None
    except ValueError:
        cuerpo = None
    if not isinstance(cuerpo, dict):
        raise ErrorCpe("La consulta anterior de SUNAT respondió algo inesperado")
    if str(cuerpo.get("codeError")) != "0":
        mensaje = str(cuerpo.get("messageError") or "")
        if re.search(r"no (existe|se encontr|hay)", mensaje, re.I):
            return []
        raise ErrorCpe(f"La consulta anterior de SUNAT respondió: {mensaje[:200]}")
    try:
        filas = json.loads(cuerpo.get("data") or "[]")
    except ValueError as e:
        raise ErrorCpe("La consulta anterior de SUNAT respondió algo inesperado") from e
    return [f for f in filas if isinstance(f, dict)]


def leer_reporte(contenido: str) -> dict:
    """
    El reporte de SUNAT (verImprimirFactura) como el detalle de la pantalla
    (mismas claves que cpe.detalle_de). Lanza ErrorCpe si no es un reporte.
    """
    sopa = BeautifulSoup(contenido or "", "html.parser")
    if "REPORTE DE COMPROBANTE" not in _texto(sopa).upper():
        raise ErrorCpe("La consulta anterior de SUNAT no devolvió el reporte del comprobante")
    datos = {"comprobante": {}, "emisor": {}, "cliente": {}}
    seccion = "comprobante"
    anterior = None
    for td in sopa.find_all("td"):
        t = _texto(td)
        mayus = t.upper()
        if mayus.startswith("DATOS DEL EMISOR"):
            seccion = "emisor"
        elif mayus.startswith("DATOS DEL CLIENTE"):
            seccion = "cliente"
        elif mayus.startswith("DETALLE"):
            seccion = "detalle"
        if t.startswith(":") and anterior and seccion in datos:
            datos[seccion].setdefault(anterior.upper(), t[1:].strip())
        if td.find("td") is None:
            anterior = t
    items = []
    cabecera = next((tr for tr in sopa.find_all("tr") if tr.find("table") is None
                     and "DESCRIPCI" in _texto(tr).upper() and "U.M." in _texto(tr).upper()), None)
    if cabecera is not None:
        for tr in cabecera.find_next_siblings("tr"):
            celdas = [_texto(td) for td in tr.find_all("td", recursive=False)]
            if len(celdas) < 8:
                continue
            items.append({
                "cantidad": _monto(celdas[0]), "unidad": celdas[1], "codigo": celdas[2], "descripcion": celdas[3],
                "valor_unitario": _monto(celdas[4]), "descuento": None, "icbper": _monto(celdas[7]),
                "importe": _monto(celdas[6]),
            })
    totales, total = [], None
    for etiqueta in sopa.find_all("td", class_="gamma"):
        valor = etiqueta.find_next_sibling("td", class_="totales")
        if valor is None:
            continue
        nombre, monto = _texto(etiqueta).rstrip(" *"), _monto(_texto(valor))
        if nombre.lower() == "importe total":
            total = monto
        elif monto:
            totales.append({"etiqueta": nombre, "monto": monto})
    leyenda = []
    titulo = next((td for td in sopa.find_all("td") if _texto(td).upper() == "LEYENDA"), None)
    if titulo is not None and titulo.find_parent("table") is not None:
        for td in titulo.find_parent("table").find_all("td"):
            t = _texto(td).lstrip("-").strip()
            if td is not titulo and t:
                leyenda.append(t)
    comp, emisor, cliente = datos["comprobante"], datos["emisor"], datos["cliente"]
    moneda = comp.get("MONEDA", "")
    return {
        "emisor": {"ruc": emisor.get("RUC", ""), "nombre": emisor.get("RAZÓN SOCIAL", ""), "nombre_comercial": "",
                   "direccion": emisor.get("DOMICILIO FISCAL", "")},
        "receptor": {"tipo_doc": cliente.get("TIPO DE DOCUMENTO", ""), "numero": cliente.get("NUMERO DE DOCUMENTO", ""),
                     "nombre": cliente.get("RAZÓN SOCIAL", "")},
        "fecha": _fecha(comp.get("FECHA DE EMISIÓN", "")),
        "moneda": MONEDAS.get(moneda.upper(), moneda),
        "estado": "",
        "items": items,
        "totales": totales,
        "total": total,
        "total_letras": "",
        "relacionados": [],
        "observacion": " · ".join(leyenda),
        "numero": comp.get("NÚMERO", ""),
        "tipo": comp.get("TIPO DE COMPROBANTE", ""),
    }


class ConsultaAnterior:
    """La consulta anterior abierta con la sesion de un RUC. Una por RUC y por trabajo."""

    def __init__(self, sesion: requests.Session):
        self.sesion = sesion
        self.llamadas = 0

    def _pedir(self, metodo: str, url: str, **kw) -> requests.Response:
        self.llamadas += 1
        try:
            r = self.sesion.request(metodo, url, timeout=TIMEOUT, **kw)
        except requests.RequestException as e:
            raise ErrorCpe(f"La consulta anterior de SUNAT no respondió ({e.__class__.__name__})") from e
        if r.status_code != 200:
            raise ErrorCpe(f"La consulta anterior de SUNAT respondió {r.status_code}")
        return r

    def abrir(self) -> "ConsultaAnterior":
        self._pedir("GET", URL_OPCION)
        self._pedir("GET", BASE + "?action=mostrarCriterios")
        return self

    def reporte(self, rol: str, ruc_emisor: str, tipo: str, serie: str, numero: str) -> dict | None:
        """
        Detalle del comprobante segun el reporte de SUNAT, con "estado" (Activo,
        Baja...). None si esta consulta no lo tiene. Lanza ErrorCpe.
        """
        tc = tipo_consulta(rol, tipo, serie)
        if tc is None:
            return None
        r = self._pedir("POST", BASE, data={
            "action": "realizarConsulta", "buscarPor": "porDoc", "tipoConsulta": tc,
            "rucEmisor": ruc_emisor if rol == "recibido" else "", "numDocideRecep": "",
            "serie": serie, "numero": numero, "fecDesde": "", "fecHasta": "",
        })
        filas = leer_fila(r.text)
        if not filas:
            return None
        detalle = leer_reporte(self._pedir("GET", BASE + "?action=verImprimirFactura&rowIndex=0").text)
        fila = filas[0]
        detalle["estado"] = ESTADOS.get(str(fila.get("indEstado") or ""), str(fila.get("estadoDesc") or ""))
        detalle["ind_estado"] = str(fila.get("indEstado") or "")
        return detalle


def abrir_consulta(ruc: str, usuario: str, clave: str) -> ConsultaAnterior:
    """Ingresa al Menu SOL y abre la consulta anterior. Lanza ErrorIngreso o ErrorCpe."""
    return ConsultaAnterior(sesion_sol(ruc, usuario, clave)).abrir()


# ---------------------------------------------------------------- reporte propio

def _e(valor) -> str:
    return html_lib.escape(str(valor if valor is not None else ""))


def _num(valor) -> str:
    return "" if valor is None else f"{valor:,.2f}"


def html_reporte(detalle: dict, titulo: str) -> bytes:
    """HTML propio (sin scripts, todo escapado) con los datos del reporte de SUNAT."""
    e, r = detalle.get("emisor") or {}, detalle.get("receptor") or {}
    filas = "".join(
        f"<tr><td class=n>{_num(i.get('cantidad'))}</td><td>{_e(i.get('unidad'))}</td><td>{_e(i.get('codigo'))}</td>"
        f"<td>{_e(i.get('descripcion'))}</td><td class=n>{_num(i.get('valor_unitario'))}</td>"
        f"<td class=n>{_num(i.get('importe'))}</td></tr>"
        for i in detalle.get("items") or []
    ) or "<tr><td colspan=6>Sin ítems en el reporte.</td></tr>"
    totales = "".join(
        f"<tr><td>{_e(t['etiqueta'])}</td><td class=n>{_num(t['monto'])}</td></tr>" for t in detalle.get("totales") or []
    )
    leyenda = f"<p><b>Leyenda:</b> {_e(detalle.get('observacion'))}</p>" if detalle.get("observacion") else ""
    pagina = f"""<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'"><title>{_e(titulo)}</title>
<style>
@page{{size:A4;margin:14mm;}}
body{{font-family:Arial,Helvetica,sans-serif;font-size:13px;color:#0f172a;margin:24px;-webkit-print-color-adjust:exact;print-color-adjust:exact;}} @media print{{body{{margin:0;}}}}
h1{{font-size:18px;margin:0 0 4px;}} .aviso{{background:#fffbeb;border:1px solid #fcd34d;color:#92400e;padding:8px 10px;border-radius:6px;margin:12px 0;}}
.grid{{display:flex;gap:24px;flex-wrap:wrap;margin:12px 0;}} .grid div{{min-width:240px;}} .et{{color:#64748b;font-size:11px;text-transform:uppercase;}}
table{{border-collapse:collapse;width:100%;margin-top:8px;}} th,td{{border-bottom:1px solid #e2e8f0;padding:6px;text-align:left;vertical-align:top;}}
th{{background:#f1f5f9;font-size:11px;text-transform:uppercase;color:#475569;}} .n{{text-align:right;white-space:nowrap;}}
.tot{{width:auto;margin-left:auto;min-width:280px;}} .total td{{font-weight:bold;font-size:14px;}}
</style></head><body>
<h1>{_e(detalle.get('tipo') or 'Comprobante')} {_e(detalle.get('numero'))}</h1>
<div class="aviso">Reporte de la consulta de SUNAT (Menú SOL). No es la representación impresa del comprobante ni tiene validez tributaria: SUNAT no entregó su PDF ni su XML.</div>
<div class="grid">
<div><div class="et">Emisor</div><b>{_e(e.get('nombre'))}</b><br>RUC {_e(e.get('ruc'))}<br>{_e(e.get('direccion'))}</div>
<div><div class="et">Cliente</div><b>{_e(r.get('nombre'))}</b><br>{_e(r.get('tipo_doc'))} {_e(r.get('numero'))}</div>
<div><div class="et">Fecha · moneda · estado</div>{_e(detalle.get('fecha'))} · {_e(detalle.get('moneda'))} · {_e(detalle.get('estado'))}</div>
</div>
<table><tr><th class=n>Cant.</th><th>U.M.</th><th>Código</th><th>Descripción</th><th class=n>Valor unit.</th><th class=n>Valor venta</th></tr>{filas}</table>
<table class="tot">{totales}<tr class="total"><td>Importe total</td><td class=n>{_num(detalle.get('total'))}</td></tr></table>
{leyenda}
</body></html>"""
    return pagina.encode("utf-8")


__all__ = ["ConsultaAnterior", "ErrorIngreso", "abrir_consulta", "html_reporte", "leer_fila", "leer_reporte", "tipo_consulta"]
