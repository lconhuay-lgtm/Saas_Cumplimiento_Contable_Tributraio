"""
Piezas compartidas del modulo Cumplimiento (SIRE y Deudas): que empresas
entran al cuadro y como se encolan sus lecturas a SUNAT -- las usan tanto
los botones "Consultar todas" (routers/sire.py, routers/deudas.py) como las
lecturas programadas (scheduler_job.py).
"""
from datetime import timedelta

from sqlalchemy import func, or_
from sqlalchemy.orm import Query, Session

from app.datos_por_ruc import clave_en_pausa
from app.models import CredencialSol, Empresa, Tenant
from app.queue_conn import cola_consultas
from app.rate_limit import espaciado_consultas_seg

ESTADOS_EN_CURSO = ("pendiente", "en_progreso")


def filtrar_activas_en_sunat(query: Query) -> Query:
    """
    A pedido: las empresas suspendidas, de baja de oficio, baja definitiva o
    cualquier estado que no sea ACTIVO no aparecen en Cumplimiento (ni se
    consultan para el). Sin estado leido todavia (None) se muestran -- es
    una empresa recien cargada, no una dada de baja.
    """
    return query.filter(
        or_(
            Empresa.estado_contribuyente.is_(None),
            func.upper(func.trim(Empresa.estado_contribuyente)) == "ACTIVO",
        )
    )


def empresas_de_tenants_activos(db: Session) -> Query:
    """Empresas activas de todos los tenants activos, para las lecturas programadas (sin usuario que pregunte)."""
    return (
        db.query(Empresa)
        .join(Tenant, Tenant.id == Empresa.tenant_id)
        .filter(Empresa.activo.is_(True), Tenant.activo.is_(True))
    )


def _cubre(lectora: dict, otra: dict) -> bool:
    """Si una lectura con los criterios `lectora` trae todo lo que pediria `otra` (p. ej. Detracciones: fechas y cuentas)."""
    for campo, valor in otra.items():
        suyo = lectora.get(campo)
        if campo == "fecha_desde":
            ok = suyo is not None and valor is not None and suyo <= valor
        elif campo == "fecha_hasta":
            ok = suyo is not None and valor is not None and suyo >= valor
        elif campo in ("tipos_cuenta", "tipos_pago"):
            ok = set(str(valor).split(",")) <= set(str(suyo or "").split(","))
        else:
            ok = suyo == valor
        if not ok:
            return False
    return True


def encolar_lecturas(
    db: Session, empresas, modelo_job, funcion_job, solicitado_por: str | None = None, datos_job=None,
    job_timeout: str = "10m",
) -> dict:
    """
    Crea un job 'pendiente' de `modelo_job` por empresa y lo programa en la
    cola espaciado igual que la consulta masiva del buzon. Salta las que no
    tienen credenciales SOL o ya tienen una lectura de este tipo en curso, y
    en las programadas (sin solicitado_por) las de clave rechazada hace poco.
    `datos_job`: campos extra del job (p. ej. los criterios de Detracciones),
    un dict igual para todas o una funcion empresa -> dict. Un solo robot por
    RUC entre estudios (app/datos_por_ruc.py): las demas se cuentan en
    "cubiertas_por_otro_estudio".
    """
    espaciado_seg = espaciado_consultas_seg()
    encoladas = 0
    saltadas = 0
    cubiertas = 0
    lectoras: dict[str, list[dict]] = {}
    for empresa in empresas:
        tiene_credencial = db.query(CredencialSol.id).filter(CredencialSol.empresa_id == empresa.id).first()
        ya_en_curso = (
            db.query(modelo_job.id)
            .filter(modelo_job.empresa_id == empresa.id, modelo_job.estado.in_(ESTADOS_EN_CURSO))
            .first()
        )
        if not tiene_credencial or ya_en_curso or (solicitado_por is None and clave_en_pausa(empresa)):
            saltadas += 1
            continue
        extra = datos_job(empresa) if callable(datos_job) else (datos_job or {})
        # Datos por RUC: si la misma empresa de otro estudio ya se encolo con criterios que
        # incluyen los de esta, no se manda otro robot: le llega la copia (app/datos_por_ruc.py).
        if empresa.clave_sol_validada_en is not None and any(
            _cubre(otro, extra) for otro in lectoras.get(empresa.ruc, [])
        ):
            cubiertas += 1
            continue
        if empresa.clave_sol_validada_en is not None:
            lectoras.setdefault(empresa.ruc, []).append(extra)
        job = modelo_job(empresa_id=empresa.id, solicitado_por=solicitado_por, estado="pendiente", **extra)
        db.add(job)
        db.commit()
        cola_consultas.enqueue_in(
            timedelta(seconds=encoladas * espaciado_seg),
            funcion_job,
            job.id,
            job_timeout=job_timeout,
        )
        encoladas += 1
    return {
        "empresas_encoladas": encoladas, "saltadas": saltadas, "cubiertas_por_otro_estudio": cubiertas,
        "espaciado_seg": espaciado_seg,
    }
