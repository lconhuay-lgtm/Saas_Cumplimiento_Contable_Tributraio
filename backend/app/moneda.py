"""
Importes en moneda extranjera (pedido del 17-dic: "vemos el importe en soles y a veces el tipo de
cambio, pero no el importe en dolares").

Los montos del SIRE (propuesta y preliminar) vienen en soles aunque el comprobante sea en dolares
(app/calculo_liquidacion.py::sumar_sire), con la moneda y el tipo de cambio en la fila. El importe
en la moneda del comprobante sale de dividir el total en soles entre el tipo de cambio: SUNAT
calcula los soles multiplicando, asi que vuelve exacto al centimo. Las liquidaciones de compra del
Menu SOL (fuente "lc") traen el total del XML, ya en su moneda, y no tienen tipo de cambio.
"""


def _num(valor) -> float:
    try:
        return float(str(valor or "0").replace(",", ""))
    except ValueError:
        return 0.0


def tipo_cambio_sire(datos: dict | None) -> float | None:
    """La columna de tipo de cambio de una fila del SIRE (datos), o None."""
    datos = datos or {}
    for clave in ("tipo cambio", "tipo de cambio", "tc"):
        if datos.get(clave):
            return _num(datos[clave]) or None
    return None


def extranjera(moneda: str | None) -> bool:
    return bool(moneda) and moneda.strip().upper() not in ("PEN", "")


def importe_en_moneda(moneda: str | None, total_soles: float | None, tipo_cambio: float | None) -> float | None:
    """El total en la moneda del comprobante (dolares) a partir del total en soles, o None."""
    if not extranjera(moneda) or not tipo_cambio or tipo_cambio <= 0:
        return None
    return round(float(total_soles or 0) / tipo_cambio, 2)
