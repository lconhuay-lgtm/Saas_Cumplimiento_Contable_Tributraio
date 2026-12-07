"""
Datos por RUC (Fase 0 del modulo Comprobantes de pago, PLAN_COMPROBANTES_DE_PAGO.md
seccion 3; decision del 05/12/2026): si la misma empresa (mismo RUC) esta en
varios estudios, lo que dice SUNAT se lee una sola vez y lo ven todos.

- Cada estudio sigue teniendo sus propias filas (empresa_id): lo que decide
  cada uno (Revisado, decisiones de compras, tareas, responsables, notas,
  mensajes leidos) sigue siendo suyo. Lo que se comparte es la LECTURA: cuando
  un robot termina bien, la misma lectura se aplica a la empresa de los otros
  estudios con las mismas funciones aplicar_* (compartir), y queda su job
  marcado compartida=True. Los PDF del buzon no se copian: se reusa la referencia.
- La programacion (encolar_lecturas, chequeo del buzon, liquidacion de la
  madrugada) manda un solo robot por RUC (una_por_ruc).
- Condicion de seguridad (aprobada el 05/12/2026): solo comparten las empresas
  cuya Clave SOL entro bien al menos una vez (Empresa.clave_sol_validada_en);
  si no, registrando un RUC ajeno se veria el buzon de otro. Se borra si SUNAT
  rechaza la clave o si se cambia (routers/empresas.py).
"""
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import inspect

from app.models import Empresa, Tenant

logger = logging.getLogger("app.datos_por_ruc")

# Clave SOL rechazada por SUNAT: los robots programados no la prueban de nuevo en estos
# dias (o hasta que el estudio la cambie). Despues se intenta una vez por semana, por si el
# cliente la arreglo en SUNAT. Las consultas a mano (boton Consultar) siempre se hacen.
DIAS_PAUSA_CLAVE_RECHAZADA = 7


def registrar_ingreso(empresa: Empresa, resultado: dict) -> None:
    """Despues de un robot: la clave queda validada si entro y deja de estarlo si SUNAT la rechazo."""
    if resultado.get("ok"):
        empresa.clave_sol_validada_en = datetime.now(timezone.utc)
        empresa.clave_sol_rechazada_en = None
    elif resultado.get("credenciales_rechazadas"):
        empresa.clave_sol_validada_en = None
        empresa.clave_sol_rechazada_en = datetime.now(timezone.utc)


def clave_en_pausa(empresa: Empresa, ahora: datetime | None = None) -> bool:
    """True si SUNAT rechazo su clave hace menos de DIAS_PAUSA_CLAVE_RECHAZADA dias."""
    rechazada = empresa.clave_sol_rechazada_en
    if rechazada is None:
        return False
    ahora = ahora or datetime.now(timezone.utc)
    if rechazada.tzinfo is None:
        rechazada = rechazada.replace(tzinfo=timezone.utc)
    if ahora.tzinfo is None:
        ahora = ahora.replace(tzinfo=timezone.utc)
    return ahora - rechazada < timedelta(days=DIAS_PAUSA_CLAVE_RECHAZADA)


def hermanas(db, empresa: Empresa) -> list[Empresa]:
    """
    La misma empresa (mismo RUC) en otros estudios activos, con la clave SOL
    validada. Vacio si la clave de esta empresa no esta validada.
    """
    if empresa.clave_sol_validada_en is None:
        return []
    return (
        db.query(Empresa)
        .join(Tenant, Tenant.id == Empresa.tenant_id)
        .filter(
            Empresa.ruc == empresa.ruc, Empresa.id != empresa.id, Empresa.activo.is_(True), Tenant.activo.is_(True),
            Empresa.clave_sol_validada_en.isnot(None),
        )
        .order_by(Empresa.creado_en)
        .all()
    )


def compartir(db, empresa: Empresa, modelo_job, job, aplicar, campos: tuple[str, ...] = ()) -> int:
    """
    Copia una lectura que ya termino bien (y ya se guardo) a cada hermana: le
    crea su job (compartida=True, con los `campos` del job original) y llama a
    aplicar(hermana, job_hermana), que guarda los datos y llena los conteos
    del job sin hacer commit. aplicar puede devolver una funcion que se llama
    despues del commit (p. ej. avisar por correo). Una falla con una hermana
    no toca a las demas ni a la lectura original. Devuelve cuantas se copiaron.
    """
    copiadas = 0
    for hermana in hermanas(db, empresa):
        try:
            espejo = modelo_job(
                empresa_id=hermana.id, solicitado_por=None, estado="en_progreso", compartida=True,
                iniciado_en=job.iniciado_en or datetime.now(timezone.utc), **{c: getattr(job, c) for c in campos},
            )
            db.add(espejo)
            db.flush()
            despues = aplicar(hermana, espejo)
            espejo.estado = "completado"
            espejo.finalizado_en = datetime.now(timezone.utc)
            db.commit()
            copiadas += 1
            if callable(despues):
                despues()
        except Exception:
            logger.exception(f"No se pudo copiar la lectura {modelo_job.__name__} de {empresa.ruc} a la empresa {hermana.id}")
            db.rollback()
    if copiadas:
        logger.info(f"{modelo_job.__name__} de {empresa.ruc}: copiada a {copiadas} estudio(s) mas")
    return copiadas


def una_por_ruc(empresas, cubre=None) -> tuple[list, list]:
    """
    Para la programacion: de las empresas que comparten (clave validada), deja
    una sola por RUC; las demas reciben la copia de su lectura. cubre(lectora,
    otra) -> bool decide si la lectura de la primera sirve para la otra (p. ej.
    si sus criterios de busqueda la incluyen). Devuelve (a_leer, cubiertas).
    """
    lectoras: dict[str, list] = {}
    a_leer, cubiertas = [], []
    for e in empresas:
        if e.clave_sol_validada_en is None:
            a_leer.append(e)
            continue
        if any(cubre is None or cubre(l, e) for l in lectoras.get(e.ruc, [])):
            cubiertas.append(e)
            continue
        lectoras.setdefault(e.ruc, []).append(e)
        a_leer.append(e)
    return a_leer, cubiertas


def copiar_filas(db, modelo, origen_id: str, destino_id: str, *condiciones) -> int:
    """
    Reemplaza las filas de `modelo` de la empresa destino que cumplen las
    condiciones por una copia de las de la empresa origen (todas las columnas
    menos id y empresa_id). Para las tablas de lo leido de SUNAT, no para las
    de lo que decide cada estudio.
    """
    db.query(modelo).filter(modelo.empresa_id == destino_id, *condiciones).delete(synchronize_session=False)
    columnas = [a.key for a in inspect(modelo).column_attrs if a.key not in ("id", "empresa_id")]
    filas = db.query(modelo).filter(modelo.empresa_id == origen_id, *condiciones).all()
    for fila in filas:
        db.add(modelo(empresa_id=destino_id, **{c: getattr(fila, c) for c in columnas}))
    return len(filas)
