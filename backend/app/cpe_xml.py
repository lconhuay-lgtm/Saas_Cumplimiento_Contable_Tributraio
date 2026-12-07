"""
Lee el XML (UBL 2.1) de un comprobante electronico y lo deja con la misma forma
que cpe.detalle_de (emisor, receptor, items, totales...). Sirve para las
boletas que llegan por pedido masivo: SUNAT entrega solo su XML, sin el JSON
de la consulta individual. Solo lectura; los nombres de las etiquetas se
buscan sin su espacio de nombres.
"""
import xml.etree.ElementTree as ET

# Tributos del catalogo 05 de SUNAT (TaxScheme/ID) -> etiqueta de la pantalla.
TRIBUTOS = {"1000": "IGV", "1016": "IVAP", "2000": "ISC", "7152": "ICBPER", "9999": "Otros tributos"}
BASES = {"1000": "Op. gravadas", "1016": "Op. gravadas", "9997": "Op. exoneradas", "9998": "Op. inafectas",
         "9996": "Op. gratuitas", "9995": "Exportación"}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _hijos(nodo, nombre: str) -> list:
    return [h for h in list(nodo) if _local(h.tag) == nombre] if nodo is not None else []


def _ruta(nodo, *nombres):
    """El primer nodo siguiendo esa ruta de hijos (o None)."""
    for nombre in nombres:
        encontrados = _hijos(nodo, nombre)
        if not encontrados:
            return None
        nodo = encontrados[0]
    return nodo


def _texto(nodo, *nombres) -> str:
    n = _ruta(nodo, *nombres) if nombres else nodo
    return (n.text or "").strip() if n is not None else ""


def _monto(nodo, *nombres) -> float | None:
    t = _texto(nodo, *nombres)
    try:
        return float(t) if t else None
    except ValueError:
        return None


def id_comprobante(contenido: bytes) -> str:
    """Serie-numero del comprobante ("EB01-3498"), o "" si el XML no se puede leer."""
    try:
        return _texto(ET.fromstring(contenido), "ID")
    except ET.ParseError:
        return ""


def _parte(raiz, nombre: str) -> dict:
    parte = _ruta(raiz, nombre, "Party")
    ident = _ruta(parte, "PartyIdentification", "ID")
    return {
        "doc": (ident.text or "").strip() if ident is not None else "",
        "tipo_doc": ident.get("schemeID", "") if ident is not None else "",
        "nombre": _texto(parte, "PartyLegalEntity", "RegistrationName"),
        "nombre_comercial": _texto(parte, "PartyName", "Name"),
        "direccion": _texto(parte, "PartyLegalEntity", "RegistrationAddress", "AddressLine", "Line"),
    }


def leer_ubl(contenido: bytes) -> dict:
    """Detalle del comprobante con la forma de cpe.detalle_de. Lanza ValueError si no es un XML de comprobante."""
    try:
        raiz = ET.fromstring(contenido)
    except ET.ParseError as e:
        raise ValueError("El XML del comprobante no se puede leer") from e
    emisor, receptor = _parte(raiz, "AccountingSupplierParty"), _parte(raiz, "AccountingCustomerParty")
    fecha = _texto(raiz, "IssueDate")  # aaaa-mm-dd
    if len(fecha) == 10 and fecha[4] == "-":
        fecha = f"{fecha[8:10]}/{fecha[5:7]}/{fecha[0:4]}"

    totales = []
    for sub in _hijos(_ruta(raiz, "TaxTotal"), "TaxSubtotal"):
        codigo = _texto(sub, "TaxCategory", "TaxScheme", "ID")
        base, impuesto = _monto(sub, "TaxableAmount"), _monto(sub, "TaxAmount")
        if codigo in BASES and base:
            totales.append({"etiqueta": BASES[codigo], "monto": base})
        if codigo in TRIBUTOS and impuesto:
            totales.append({"etiqueta": TRIBUTOS[codigo], "monto": impuesto})
    monetario = _ruta(raiz, "LegalMonetaryTotal")
    descuentos = _monto(monetario, "AllowanceTotalAmount")
    if descuentos:
        totales.append({"etiqueta": "Descuentos", "monto": descuentos})

    items = []
    for linea in _hijos(raiz, "InvoiceLine") + _hijos(raiz, "CreditNoteLine") + _hijos(raiz, "DebitNoteLine"):
        cantidad = next((n for n in list(linea) if _local(n.tag).endswith("Quantity")), None)
        valor = _monto(linea, "LineExtensionAmount")
        impuesto = _monto(linea, "TaxTotal", "TaxAmount")
        items.append({
            "cantidad": _monto(cantidad) if cantidad is not None else None,
            "unidad": cantidad.get("unitCode", "") if cantidad is not None else "",
            "codigo": _texto(linea, "Item", "SellersItemIdentification", "ID"),
            "descripcion": " ".join(_texto(d) for d in _hijos(_ruta(linea, "Item"), "Description")).strip(),
            "valor_unitario": _monto(linea, "Price", "PriceAmount"),
            "descuento": None,
            "icbper": None,
            "importe": round((valor or 0) + (impuesto or 0), 2) if valor is not None else None,
        })

    letras = next((_texto(n) for n in _hijos(raiz, "Note") if n.get("languageLocaleID") == "1000"), "")
    relacionados = []
    for referencia in _hijos(raiz, "BillingReference"):
        doc = _ruta(referencia, "InvoiceDocumentReference")
        if doc is not None:
            serie, _, numero = _texto(doc, "ID").partition("-")
            relacionados.append({"tipo": _texto(doc, "DocumentTypeCode"), "serie": serie, "numero": numero,
                                 "descripcion": ""})
    return {
        "emisor": {"ruc": emisor["doc"], "nombre": emisor["nombre"], "nombre_comercial": emisor["nombre_comercial"],
                   "direccion": emisor["direccion"]},
        "receptor": {"tipo_doc": receptor["tipo_doc"], "numero": receptor["doc"], "nombre": receptor["nombre"]},
        "fecha": fecha,
        "moneda": _texto(raiz, "DocumentCurrencyCode"),
        "estado": "",
        "items": items,
        "totales": totales,
        "total": _monto(monetario, "PayableAmount"),
        "total_letras": letras,
        "relacionados": relacionados,
        "observacion": "",
    }
