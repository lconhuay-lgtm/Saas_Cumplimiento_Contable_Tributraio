"""
Liquidaciones de compra (tipo 04) leidas del Menu SOL (11.5.9.1.3) para la
revision de compras y el calculo del mes que aun no se presenta: la propuesta
del SIRE nunca las trae (KHASP 02/2026: propuesta 2 compras, preliminar 12).

La lista de SUNAT no trae montos; salen del XML (UBL SelfBilledInvoice):
- base gravada e IGV: el TaxSubtotal del IGV (codigo 1000) de la cabecera;
- no gravado: el valor de compra (LegalMonetaryTotal/LineExtensionAmount)
  menos la base gravada. KHASP E001-498: la cabecera da 40,392.17 exonerado,
  pero el valor de compra y lo que la empresa registro en el preliminar es
  40,391.00;
- total: TaxInclusiveAmount (el preliminar lo registra igual).
"""
import logging
import xml.etree.ElementTree as ET
from datetime import datetime

from app.comprobantes_vigentes import car_liquidacion_compra

logger = logging.getLogger(__name__)

_NS = {
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
}
# Tipo de documento del vendedor: lo que muestra la pantalla -> catalogo 06 (como en el SIRE).
TIPO_DOCUMENTO = {"DNI": "1", "RUC": "6", "CE": "4", "CARNET DE EXTRANJERIA": "4", "PASAPORTE": "7"}


def _monto(nodo, ruta: str) -> float:
    el = nodo.find(ruta, _NS) if nodo is not None else None
    try:
        return round(float((el.text or "0").strip()), 2) if el is not None else 0.0
    except ValueError:
        return 0.0


def montos_del_xml(xml: str) -> dict:
    """{"base_gravada", "igv", "no_gravado", "total", "moneda"} de la cabecera del XML."""
    texto = xml.strip()
    if texto.startswith("﻿"):
        texto = texto[1:]
    raiz = ET.fromstring(texto.encode("utf-8"))
    base = igv = 0.0
    total_impuestos = raiz.find("cac:TaxTotal", _NS)
    for sub in total_impuestos.findall("cac:TaxSubtotal", _NS) if total_impuestos is not None else []:
        codigo = (sub.findtext("cac:TaxCategory/cac:TaxScheme/cbc:ID", default="", namespaces=_NS) or "").strip()
        if codigo == "1000":
            base += _monto(sub, "cbc:TaxableAmount")
            igv += _monto(sub, "cbc:TaxAmount")
    totales = raiz.find("cac:LegalMonetaryTotal", _NS)
    valor = _monto(totales, "cbc:LineExtensionAmount")
    total = _monto(totales, "cbc:TaxInclusiveAmount") or _monto(totales, "cbc:PayableAmount")
    moneda = (raiz.findtext("cbc:DocumentCurrencyCode", default="PEN", namespaces=_NS) or "PEN").strip()
    return {
        "base_gravada": round(base, 2), "igv": round(igv, 2),
        "no_gravado": round(max(valor - base, 0.0), 2), "total": round(total or valor + igv, 2), "moneda": moneda[:3],
    }


def normalizar_liquidacion_compra(fila: dict) -> dict | None:
    """
    Una fila del lector (core_scraper/lectores_liquidacion._leer_liquidaciones_compra)
    con los campos de LiquidacionComprobante (libro RCE, fuente "lc"). None si
    no cuenta: no esta ACEPTADA o su XML no se pudo leer.
    """
    estado = (fila.get("estado") or "").strip().upper()
    if not estado.startswith("ACEPTAD"):
        return None
    try:
        fecha = datetime.strptime((fila.get("fecha_emision") or "").strip(), "%d/%m/%Y").date()
    except ValueError:
        return None
    try:
        montos = montos_del_xml(fila.get("xml") or "")
    except ET.ParseError:
        logger.warning(f"XML ilegible de la liquidacion de compra {fila.get('serie')}-{fila.get('numero')}")
        return None
    serie, numero = (fila.get("serie") or "").strip().upper(), (fila.get("numero") or "").strip().lstrip("0")
    doc = (fila.get("documento") or "").strip()
    tipo_doc = TIPO_DOCUMENTO.get((fila.get("tipo_documento") or "").strip().upper(), "")
    return {
        "car_sunat": car_liquidacion_compra(doc, serie, numero),
        "periodo": fecha.strftime("%Y-%m"),
        "fecha_emision": fecha.isoformat(),
        "tipo_comprobante": "04",
        "serie": serie,
        "numero": numero,
        "doc_contraparte": doc,
        "nombre_contraparte": (fila.get("nombre") or "").strip(),
        "base_gravada": montos["base_gravada"],
        "igv": montos["igv"],
        "descuento_base": 0.0,
        "descuento_igv": 0.0,
        "base_dgng": 0.0,
        "igv_dgng": 0.0,
        "no_gravado": montos["no_gravado"],
        "exportacion": 0.0,
        "total": montos["total"],
        "moneda": montos["moneda"],
        "detraccion": "",
        "dam": "",
        # Sin el XML (se guarda en el modulo Comprobantes de pago, no aca).
        "datos": {"origen": "menu_sol_11.5.9.1.3", "estado": estado, "tipo doc identidad": tipo_doc},
    }
