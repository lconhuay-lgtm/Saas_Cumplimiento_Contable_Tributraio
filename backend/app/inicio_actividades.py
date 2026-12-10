"""
Fecha de inicio de actividades (Empresa.fecha_inicio_actividades, leida de la
Ficha RUC por el robot del buzon): ninguna lectura le pide a SUNAT meses
anteriores. Una sola regla para todos los modulos: cada lectura empieza en el
mes mas reciente entre su inicio de siempre y el mes de inicio de la empresa.
Si la fecha todavia no se conoce, se lee como antes (nada empeora).
"""
from datetime import date

from app.models import Empresa


def periodo_inicio(empresa: Empresa | None) -> str | None:
    """"AAAA-MM" del inicio de actividades, o None si no se conoce."""
    f = getattr(empresa, "fecha_inicio_actividades", None)
    return f"{f.year:04d}-{f.month:02d}" if f else None


def desde_periodo(empresa: Empresa | None, desde: str) -> str:
    """El periodo "AAAA-MM" desde el que se lee: `desde`, o el mes de inicio si es posterior."""
    inicio = periodo_inicio(empresa)
    return max(desde, inicio) if inicio else desde


def desde_aaaamm(empresa: Empresa | None, desde: str) -> str:
    """Igual que desde_periodo, con periodos "AAAAMM" (pantallas del Menu SOL)."""
    return desde_periodo(empresa, f"{desde[:4]}-{desde[4:6]}").replace("-", "")


def desde_fecha(empresa: Empresa | None, desde: date) -> date:
    """La fecha desde la que se lee: `desde`, o el primer dia del mes de inicio si es posterior."""
    f = getattr(empresa, "fecha_inicio_actividades", None)
    return max(desde, f.replace(day=1)) if f else desde


def inicio_del_ruc(db, ruc: str) -> date | None:
    """La fecha de inicio conocida para un RUC (cualquier estudio: es un dato de SUNAT)."""
    fila = (
        db.query(Empresa.fecha_inicio_actividades)
        .filter(Empresa.ruc == ruc, Empresa.fecha_inicio_actividades.isnot(None))
        .order_by(Empresa.estado_contribuyente_verificado_en.desc().nullslast())
        .first()
    )
    return fila[0] if fila else None
