"""
Que empresas leen el SIRE (y bajan sus comprobantes de pago).

Antes solo las que tenian la Liquidacion en vivo activada. Desde el 15/12/2026
tambien las de "solo SIRE": sin la Liquidacion activada, pero con credenciales
propias de la API del SIRE que ya respondieron bien (Probar conexion). A esas se
les lee solo el SIRE (ventas y compras, app/jobs_liquidacion.encolar_sire_solo y
la historia de la tarde) y se bajan sus comprobantes (app/cpe.py); nada del 0621,
del Menu SOL, de Aduanas ni el calculo del IGV y la Renta.

Las credenciales de la API son las mismas para la Liquidacion y para el SIRE, y
se siguen guardando en LiquidacionEmpresa (api_client_id / api_secret_cifrado).
"""
from sqlalchemy import and_, or_

from app.models import LiquidacionEmpresa


def condicion_solo_sire():
    """Condicion SQL sobre LiquidacionEmpresa: sin la Liquidacion activada y con API propia que respondio bien."""
    L = LiquidacionEmpresa
    return and_(
        L.activa.is_(False), L.api_client_id.isnot(None), L.api_secret_cifrado.isnot(None), L.api_estado == "ok",
    )


def condicion_lee_sire():
    """Condicion SQL sobre LiquidacionEmpresa: la Liquidacion activada, o solo SIRE."""
    return or_(LiquidacionEmpresa.activa.is_(True), condicion_solo_sire())


def es_solo_sire(config: LiquidacionEmpresa | None) -> bool:
    return (
        config is not None and not config.activa and bool(config.api_client_id) and bool(config.api_secret_cifrado)
        and config.api_estado == "ok"
    )


def lee_sire(config: LiquidacionEmpresa | None) -> bool:
    return config is not None and (bool(config.activa) or es_solo_sire(config))
