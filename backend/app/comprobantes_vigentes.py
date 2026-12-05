"""
Que comprobantes del SIRE valen para cada periodo (parametro 3.3: preliminar >
propuesta). Se guardan aparte por fuente en liquidacion_comprobantes:

- "preliminar": lo que la empresa registro al reemplazar la propuesta. Se lee
  solo de los meses que el SIRE da como "Presentado". Si existe, es lo que vale:
  trae las liquidaciones de compra (tipo 04) y los ajustes de la empresa.
- "propuesta": la que arma SUNAT. Nunca trae las liquidaciones de compra.
- "lc": las liquidaciones de compra emitidas en el mes, leidas del Menu SOL
  (11.5.9.1.3). Completan la propuesta mientras el mes no se presenta; la que
  ya venga en la propuesta (mismo CAR) no se cuenta dos veces.

Usar filtro_vigentes en toda consulta que sume o liste compras o ventas del
registro, en vez de filtrar por fuente == "propuesta".
"""
from sqlalchemy import and_, or_, select

from app.models import LiquidacionComprobante

FUENTE_PRELIMINAR = "preliminar"
FUENTE_PROPUESTA = "propuesta"
FUENTE_LC = "lc"


def periodos_con_preliminar(db, empresa_id: str, libro: str, desde: str, hasta: str) -> set[str]:
    C = LiquidacionComprobante
    return {p for (p,) in db.query(C.periodo).filter(
        C.empresa_id == empresa_id, C.libro == libro, C.fuente == FUENTE_PRELIMINAR,
        C.periodo >= desde, C.periodo <= hasta,
    ).distinct()}


def filtro_vigentes(db, empresa_id: str, libro: str, desde: str, hasta: str | None = None):
    """
    Condicion para LiquidacionComprobante con los comprobantes que valen en los
    periodos desde..hasta ("AAAA-MM", hasta=None: solo desde). Ya incluye la
    empresa, el libro y el rango de periodos.
    """
    C = LiquidacionComprobante
    hasta = hasta or desde
    con_preliminar = periodos_con_preliminar(db, empresa_id, libro, desde, hasta)
    de_la_propuesta = select(C.car_sunat).where(
        C.empresa_id == empresa_id, C.libro == libro, C.fuente == FUENTE_PROPUESTA,
        C.periodo >= desde, C.periodo <= hasta,
    )
    sin_preliminar = or_(
        C.fuente == FUENTE_PROPUESTA,
        and_(C.fuente == FUENTE_LC, C.car_sunat.not_in(de_la_propuesta)),
    )
    if con_preliminar:
        sin_preliminar = and_(sin_preliminar, C.periodo.not_in(con_preliminar))
        vigente = or_(and_(C.fuente == FUENTE_PRELIMINAR, C.periodo.in_(con_preliminar)), sin_preliminar)
    else:
        vigente = sin_preliminar
    return and_(C.empresa_id == empresa_id, C.libro == libro, C.periodo >= desde, C.periodo <= hasta, vigente)


def fuente_del_periodo(db, empresa_id: str, libro: str, periodo: str) -> str:
    """'preliminar' si el periodo ya tiene preliminar leido; si no, 'propuesta' (con las LC del Menu SOL)."""
    return FUENTE_PRELIMINAR if periodos_con_preliminar(db, empresa_id, libro, periodo, periodo) else FUENTE_PROPUESTA


def car_liquidacion_compra(doc_vendedor: str, serie: str, numero: str) -> str:
    """
    CAR SUNAT de una liquidacion de compra, igual al que trae el preliminar:
    documento del vendedor a 11 + "04" + serie + numero a 10
    ("0007732659504E0010000000497", KHASP 02/2026).
    """
    return f"{doc_vendedor.strip().zfill(11)}04{serie.strip().upper()}{numero.strip().lstrip('0').zfill(10)}"
