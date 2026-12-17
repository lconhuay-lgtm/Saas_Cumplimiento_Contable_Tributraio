"""
Lecturas de la Liquidacion en vivo (Bloque 1 del piloto). Un solo trabajo por
empresa lee en orden las fuentes pedidas, cada una con su fila en
LiquidacionLectura (estado / etapa / registros / error), asi nunca hay dos
sesiones SOL de la misma empresa a la vez:
  1. declaraciones: los 0621 con sus casillas (Mis Declaraciones y Pagos)
  2. retenciones, percepciones, liquidaciones de compra emitidas y cuenta de
     control (una sola sesion del Menu SOL)
  3. aduanas: percepciones de importacion (consulta publica, sin clave)
  4. sire: ventas y compras del periodo (API oficial): el preliminar si el mes
     ya se presento y si no la propuesta (app/comprobantes_vigentes.py)
Todo es de solo lectura. Cada fuente reemplaza lo guardado en su rango con la
lectura completa de SUNAT. Se piden con el boton "Leer datos de SUNAT" y, cada
madrugada, solas (encolar_liquidacion_automatica, al final).
"""
import logging
import time
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func

from app.aduanas_lc import ErrorAduanas, leer_percepciones_importacion
from app.database import SessionLocal
from app.hora_peru import ZONA_PERU, hoy_peru
from app.models import (
    CredencialSol, Empresa, LiquidacionComprobante, LiquidacionCuentaControl, LiquidacionDeclaracion,
    LiquidacionEmpresa, LiquidacionLectura, LiquidacionRetencionPercepcion, SireCambio, SireVersion,
)
from app.comprobantes_vigentes import FUENTE_LC, FUENTE_PRELIMINAR, FUENTE_PROPUESTA
from app.datos_por_ruc import clave_en_pausa, copiar_filas, hermanas, registrar_ingreso, una_por_ruc
from app.inicio_actividades import desde_periodo
from app.lectura_sire import condicion_lee_sire, condicion_solo_sire, es_solo_sire
from app.liquidaciones_compra import normalizar_liquidacion_compra
from app.rate_limit import adquirir_slot_global, liberar_slot_global
from app.versiones_sire import (
    anotar_cambios as anotar_cambios_sire, meses_por_completar, propuesta_por_leer, registrar_version,
)
from app.security import descifrar_clave_sol
from app.sire_api import (
    ErrorApiSire, TicketPendiente, descargar_preliminar, descargar_propuesta, estados_periodos, obtener_token, presentado,
)

logger = logging.getLogger("app.jobs_liquidacion")

# Orden en que se leen (ver arriba).
FUENTES = ("declaraciones", "retenciones", "percepciones", "liquidaciones_compra", "cuenta_control", "aduanas", "sire")
FUENTES_SOL = ("retenciones", "percepciones", "liquidaciones_compra", "cuenta_control")# Parametro 3.10: historial de 13 meses y, como minimo, desde enero del ano del periodo.
MESES_HISTORIAL = 13
# La cuenta de control muestra como maximo un ano por consulta.
MESES_CUENTA_CONTROL = 12
# Una lectura que sigue "pendiente" o "en_progreso" despues de esto se da por muerta.
VIDA_MAXIMA_LECTURA = timedelta(hours=2)
# El SIRE respondio 429 al pedir varias propuestas seguidas (28/10/2026): una
# por minuto en todo el sistema, por si el limite es por IP y no por empresa.
CLAVE_TURNO_SIRE = "liquidacion:sire:turno"
SEGUNDOS_ENTRE_PEDIDOS_SIRE = 60
ESPERA_MAXIMA_CUPO_SEG = 20 * 60
# Ticket del SIRE que no termino a tiempo: el proximo intento lo baja en vez de
# pedir otro. Pasadas 6 horas se pide uno nuevo (por si SUNAT lo perdio).
CLAVE_TICKET_SIRE = "liquidacion:sire:ticket:{empresa}:{libro}:{periodo}"
VIDA_TICKET_SIRE_SEG = 6 * 60 * 60
# Parametro 3.13: una lectura automatica del SIRE o de Aduanas que falla se
# vuelve a intentar a los 30 minutos, hasta 3 veces y hasta las 7:00 a.m.
FUENTES_CON_REINTENTO = ("aduanas", "sire")
REINTENTOS_AUTOMATICOS = 3
ESPERA_REINTENTO = timedelta(minutes=30)
HORA_LIMITE_REINTENTO = 7


def sumar_meses(periodo: str, n: int) -> str:
    """("2026-10", -13) -> "2025-09"."""
    total = int(periodo[:4]) * 12 + int(periodo[5:7]) - 1 + n
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def rango_fuente(fuente: str, periodo: str, hoy: date) -> tuple[str, str]:
    """Periodos ("AAAA-MM") que lee cada fuente para el periodo pedido."""
    if fuente in ("declaraciones", "aduanas"):
        return min(sumar_meses(periodo, -MESES_HISTORIAL), f"{periodo[:4]}-01"), periodo
    if fuente == "cuenta_control":
        # SUNAT solo acepta periodos anteriores al mes en curso.
        hasta = min(sumar_meses(periodo, -1), sumar_meses(hoy.strftime("%Y-%m"), -1))
        return sumar_meses(hasta, -(MESES_CUENTA_CONTROL - 1)), hasta
    return periodo, periodo


def _fechas_del_mes(periodo: str, hoy: date) -> tuple[date, date]:
    """Del dia 1 al ultimo dia del mes (o hasta hoy, si es el mes en curso)."""
    ini = date(int(periodo[:4]), int(periodo[5:7]), 1)
    fin = (ini + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    return ini, min(fin, hoy)


def _fecha(iso: str | None) -> date | None:
    try:
        return date.fromisoformat(iso) if iso else None
    except ValueError:
        return None


# --- Guardar lo leido ---

def marcar_vigentes(db, empresa_id: str, periodos: set[str]) -> None:
    """Para cada periodo manda el 0621 presentado al ultimo (parametro CA7)."""
    for periodo in periodos:
        filas = db.query(LiquidacionDeclaracion).filter(
            LiquidacionDeclaracion.empresa_id == empresa_id, LiquidacionDeclaracion.periodo == periodo,
        ).all()
        ultima = max(
            filas,
            key=lambda d: (d.fecha_presentacion or date.min, int(d.num_orden) if d.num_orden.isdigit() else 0),
            default=None,
        )
        for d in filas:
            d.vigente = d is ultima


def aplicar_declaraciones(db, empresa_id: str, declaraciones: list[dict], ahora: datetime) -> int:
    """Alta o actualizacion de cada 0621 por numero de orden. Nunca borra: es el historial."""
    ordenes = [d["num_orden"][:20] for d in declaraciones]
    existentes = {
        d.num_orden: d
        for d in db.query(LiquidacionDeclaracion).filter(
            LiquidacionDeclaracion.empresa_id == empresa_id, LiquidacionDeclaracion.num_orden.in_(ordenes or [""]),
        )
    }
    periodos = set()
    for d, orden in zip(declaraciones, ordenes):
        fila = existentes.get(orden)
        if fila is None:
            fila = LiquidacionDeclaracion(empresa_id=empresa_id, num_orden=orden)
            db.add(fila)
            existentes[orden] = fila
        fila.periodo = d["periodo"][:7]
        fila.rectificatoria = bool(d["rectificatoria"])
        fila.fecha_presentacion = _fecha(d.get("fecha_presentacion"))
        fila.casillas = d["casillas"]
        fila.leido_en = ahora
        periodos.add(fila.periodo)
    db.flush()
    marcar_vigentes(db, empresa_id, periodos)
    return len(existentes)


def aplicar_comprobantes(
    db, empresa_id: str, libro: str, periodo: str, filas: list[dict], ahora: datetime, fuente: str = "propuesta",
    anotar_cambios: bool = False,
) -> int:
    """
    Reemplaza los comprobantes del libro y periodo por la lectura completa (por CAR SUNAT).
    anotar_cambios: guarda en el historial lo que cambio desde la lectura anterior (mes presentado,
    app/versiones_sire.py).
    """
    base = db.query(LiquidacionComprobante).filter(
        LiquidacionComprobante.empresa_id == empresa_id,
        LiquidacionComprobante.libro == libro,
        LiquidacionComprobante.fuente == fuente,
    )
    cars = [f["car_sunat"][:40] for f in filas]
    existentes = {c.car_sunat: c for c in base.filter(LiquidacionComprobante.car_sunat.in_(cars or [""]))}
    if anotar_cambios:
        # Antes de tocar nada: lo guardado del periodo y lo de los CAR que llegan (pueden venir de otro mes).
        antes = {c.car_sunat: c for c in base.filter(LiquidacionComprobante.periodo == periodo)}
        antes.update(existentes)
        anotar_cambios_sire(db, empresa_id, libro, periodo, fuente, antes, filas, ahora)
    for f, car in zip(filas, cars):
        fila = existentes.get(car)
        if fila is None:
            fila = LiquidacionComprobante(empresa_id=empresa_id, libro=libro, fuente=fuente, car_sunat=car)
            db.add(fila)
            existentes[car] = fila
        fila.periodo = f["periodo"][:7]
        fila.fecha_emision = _fecha(f.get("fecha_emision"))
        fila.tipo_comprobante = f["tipo_comprobante"][:4]
        fila.serie = f["serie"][:20]
        fila.numero = f["numero"][:20]
        fila.doc_contraparte = f["doc_contraparte"][:15]
        fila.nombre_contraparte = f["nombre_contraparte"][:200]
        for campo in ("base_gravada", "igv", "descuento_base", "descuento_igv", "base_dgng", "igv_dgng",
                      "no_gravado", "exportacion", "total"):
            setattr(fila, campo, f[campo])
        fila.moneda = f["moneda"][:3]
        fila.detraccion = f["detraccion"][:40]
        fila.dam = f["dam"][:40]
        fila.datos = f["datos"]
        fila.leido_en = ahora
    for c in base.filter(LiquidacionComprobante.periodo == periodo):
        if c.car_sunat not in existentes:
            db.delete(c)
    return len(existentes)


def aplicar_retenciones_percepciones(
    db, empresa_id: str, tipo: str, origen: str, filas: list[dict], desde: str, hasta: str, ahora: datetime,
) -> int:
    """Reemplaza las retenciones o percepciones de un origen en los periodos desde..hasta por la lectura completa."""
    base = db.query(LiquidacionRetencionPercepcion).filter(
        LiquidacionRetencionPercepcion.empresa_id == empresa_id,
        LiquidacionRetencionPercepcion.tipo == tipo,
        LiquidacionRetencionPercepcion.origen == origen,
    )
    claves = [(f["ruc_agente"][:15], f["documento"][:40]) for f in filas]
    existentes = {
        (r.ruc_agente, r.documento): r
        for r in base.filter(LiquidacionRetencionPercepcion.documento.in_([d for _, d in claves] or [""]))
    }
    for f, clave in zip(filas, claves):
        fila = existentes.get(clave)
        if fila is None:
            fila = LiquidacionRetencionPercepcion(
                empresa_id=empresa_id, tipo=tipo, origen=origen, ruc_agente=clave[0], documento=clave[1],
            )
            db.add(fila)
            existentes[clave] = fila
        fila.periodo = f["periodo"][:7]
        fila.fecha_emision = _fecha(f.get("fecha_emision"))
        fila.fecha_pago = _fecha(f.get("fecha_pago"))
        fila.monto = f["monto"]
        fila.cuenta = bool(f["cuenta"])
        fila.referencia = (f.get("referencia") or "")[:40]
        fila.leido_en = ahora
    for r in base.filter(LiquidacionRetencionPercepcion.periodo >= desde, LiquidacionRetencionPercepcion.periodo <= hasta):
        if (r.ruc_agente, r.documento) not in existentes:
            db.delete(r)
    return len(set(claves))


def aplicar_cuenta_control(
    db, empresa_id: str, filas: list[dict], grupos: list[tuple[str, str]], desde: str, hasta: str, ahora: datetime,
) -> int:
    """
    Reemplaza, para cada consulta que si se leyo (tipo, RUC del agente), los
    periodos desde..hasta: un periodo que SUNAT ya no lista se borra.
    """
    for tipo, ruc_agente in grupos:
        del_grupo = {f["periodo"]: f for f in filas if f["tipo"] == tipo and f["ruc_agente"] == ruc_agente}
        existentes = {
            c.periodo: c
            for c in db.query(LiquidacionCuentaControl).filter(
                LiquidacionCuentaControl.empresa_id == empresa_id,
                LiquidacionCuentaControl.tipo == tipo,
                LiquidacionCuentaControl.ruc_agente == ruc_agente,
                LiquidacionCuentaControl.periodo >= desde,
                LiquidacionCuentaControl.periodo <= hasta,
            )
        }
        for periodo, f in del_grupo.items():
            fila = existentes.get(periodo)
            if fila is None:
                fila = LiquidacionCuentaControl(empresa_id=empresa_id, periodo=periodo, tipo=tipo, ruc_agente=ruc_agente)
                db.add(fila)
            fila.monto_base = f["monto_base"]
            fila.monto = f["monto"]
            fila.leido_en = ahora
        for periodo, c in existentes.items():
            if periodo not in del_grupo:
                db.delete(c)
    return len(filas)


# --- Datos por RUC: la misma empresa en otros estudios (app/datos_por_ruc.py) ---

def _tablas_de_la_fuente(fuente: str, desde: str | None, hasta: str | None) -> list[tuple]:
    """(modelo, condiciones) de lo que guarda cada fuente en el rango de periodos (sin rango: todo)."""
    C, R, D, K = LiquidacionComprobante, LiquidacionRetencionPercepcion, LiquidacionDeclaracion, LiquidacionCuentaControl

    def rango(M):
        return [M.periodo >= desde, M.periodo <= hasta] if desde and hasta else []

    return {
        "declaraciones": [(D, rango(D))],
        "retenciones": [(R, [R.tipo == "retencion", R.origen == "comprobante", *rango(R)])],
        "percepciones": [(R, [R.tipo == "percepcion", R.origen == "comprobante", *rango(R)])],
        "aduanas": [(R, [R.tipo == "percepcion", R.origen == "aduanas", *rango(R)])],
        "cuenta_control": [(K, rango(K))],
        "liquidaciones_compra": [(C, [C.fuente == FUENTE_LC, *rango(C)])],
        "sire": [
            (C, [C.fuente.in_((FUENTE_PRELIMINAR, FUENTE_PROPUESTA)), *rango(C)]),
            (SireVersion, rango(SireVersion)),
            (SireCambio, rango(SireCambio)),
        ],
    }.get(fuente, [])


def _con_liquidacion(db, empresas: list[Empresa]) -> list[Empresa]:
    activas = {
        eid for (eid,) in db.query(LiquidacionEmpresa.empresa_id).filter(
            LiquidacionEmpresa.empresa_id.in_([e.id for e in empresas]), LiquidacionEmpresa.activa.is_(True),
        )
    }
    return [e for e in empresas if e.id in activas]


def _con_sire(db, empresas: list[Empresa]) -> list[Empresa]:
    """Las que leen el SIRE: con la liquidacion activada o solo SIRE (app/lectura_sire.py)."""
    if not empresas:
        return []
    leen = {
        eid for (eid,) in db.query(LiquidacionEmpresa.empresa_id).filter(
            LiquidacionEmpresa.empresa_id.in_([e.id for e in empresas]), condicion_lee_sire(),
        )
    }
    return [e for e in empresas if e.id in leen]


def _foto(db, empresa: Empresa, periodo: str) -> None:
    from app.calculo_liquidacion import calcular_periodo, guardar_foto

    guardar_foto(db, empresa.id, periodo, calcular_periodo(db, empresa, periodo), hoy_peru())


def compartir_liquidacion(db, empresa: Empresa, lecturas: list[LiquidacionLectura]) -> int:
    """
    Lo que se leyo bien para la Liquidacion en vivo de una empresa pasa a la
    misma empresa en los otros estudios que la tienen activada: sus datos en
    el rango de cada lectura, la lectura (compartida=True) y la foto del calculo.
    A las que son solo SIRE (app/lectura_sire.py) les pasa solo el SIRE, sin foto.
    """
    completas = [l for l in lecturas if l.estado == "completado"]
    if not completas:
        return 0
    copiadas = 0
    for otra in _con_sire(db, hermanas(db, empresa)):
        activa = not es_solo_sire(db.get(LiquidacionEmpresa, otra.id))
        suyas = completas if activa else [l for l in completas if l.fuente == "sire"]
        if not suyas:
            continue
        try:
            for l in suyas:
                for modelo, condiciones in _tablas_de_la_fuente(l.fuente, l.periodo_desde, l.periodo_hasta):
                    copiar_filas(db, modelo, empresa.id, otra.id, *condiciones)
                db.add(LiquidacionLectura(
                    empresa_id=otra.id, solicitado_por=None, fuente=l.fuente, periodo_desde=l.periodo_desde,
                    periodo_hasta=l.periodo_hasta, estado="completado", registros_leidos=l.registros_leidos,
                    iniciado_en=l.iniciado_en, finalizado_en=l.finalizado_en, compartida=True,
                ))
            db.commit()
            copiadas += 1
        except Exception:
            logger.exception(f"No se pudo copiar la liquidacion de {empresa.ruc} a la empresa {otra.id}")
            db.rollback()
            continue
        if not activa:
            continue
        try:
            _foto(db, otra, max(l.periodo_hasta for l in completas))
            db.commit()
        except Exception:
            logger.exception(f"Calculo de liquidacion de la empresa {otra.id} (copia de {empresa.ruc})")
            db.rollback()
    return copiadas


def origen_de_liquidacion(db, empresa: Empresa) -> Empresa | None:
    """La misma empresa en otro estudio con la Liquidacion en vivo activada y lo leido mas reciente (o None)."""
    candidatas = _con_liquidacion(db, hermanas(db, empresa))
    if not candidatas:
        return None
    ultima = dict(
        db.query(LiquidacionLectura.empresa_id, func.max(LiquidacionLectura.finalizado_en))
        .filter(LiquidacionLectura.empresa_id.in_([e.id for e in candidatas]), LiquidacionLectura.estado == "completado")
        .group_by(LiquidacionLectura.empresa_id)
        .all()
    )
    con_datos = [e for e in candidatas if ultima.get(e.id)]
    return max(con_datos, key=lambda e: ultima[e.id]) if con_datos else None


def copiar_datos_liquidacion(db, origen: Empresa, destino: Empresa) -> int:
    """
    Al activar la Liquidacion en vivo de una empresa que otro estudio ya tiene:
    todo lo leido de SUNAT para ella y sus lecturas (compartida=True). No hace
    commit. Devuelve cuantas lecturas se copiaron.
    """
    for fuente in FUENTES:
        for modelo, condiciones in _tablas_de_la_fuente(fuente, None, None):
            copiar_filas(db, modelo, origen.id, destino.id, *condiciones)
    lecturas = db.query(LiquidacionLectura).filter(
        LiquidacionLectura.empresa_id == origen.id, LiquidacionLectura.estado == "completado",
    ).all()
    for l in lecturas:
        db.add(LiquidacionLectura(
            empresa_id=destino.id, solicitado_por=None, fuente=l.fuente, periodo_desde=l.periodo_desde,
            periodo_hasta=l.periodo_hasta, estado="completado", registros_leidos=l.registros_leidos,
            iniciado_en=l.iniciado_en, finalizado_en=l.finalizado_en, compartida=True,
        ))
    return len(lecturas)


def api_sire_del_ruc(db, empresa: Empresa, config: LiquidacionEmpresa | None, credencial: CredencialSol | None):
    """
    Credenciales para la API del SIRE: las de la empresa o, si no las tiene,
    las de la misma empresa en otro estudio (con su usuario y clave SOL, que
    son con los que se crearon). (client_id, client_secret, usuario_sol, clave_sol) o None.
    """
    if config is not None and config.api_client_id and config.api_secret_cifrado and credencial is not None:
        return (config.api_client_id, descifrar_clave_sol(config.api_secret_cifrado, config.api_dek_cifrada),
                credencial.usuario_sol, descifrar_clave_sol(credencial.clave_cifrada, credencial.dek_cifrada))
    for otra in hermanas(db, empresa):
        suya = db.get(LiquidacionEmpresa, otra.id)
        cred = db.query(CredencialSol).filter(CredencialSol.empresa_id == otra.id).first()
        if suya is not None and suya.api_client_id and suya.api_secret_cifrado and suya.api_estado == "ok" and cred:
            return (suya.api_client_id, descifrar_clave_sol(suya.api_secret_cifrado, suya.api_dek_cifrada),
                    cred.usuario_sol, descifrar_clave_sol(cred.clave_cifrada, cred.dek_cifrada))
    return None


def tiene_api_sire(db, empresa: Empresa, config: LiquidacionEmpresa | None) -> bool:
    """
    Si el SIRE de la empresa se puede leer: con su API o con la de la misma empresa en otro estudio.
    Las marcadas como que no llevan SIRE (modulo SIRE) no se leen.
    """
    if empresa.sin_sire_en is not None:
        return False
    if config is not None and config.api_client_id and config.api_secret_cifrado:
        return True
    for otra in hermanas(db, empresa):
        suya = db.get(LiquidacionEmpresa, otra.id)
        if suya is not None and suya.api_client_id and suya.api_secret_cifrado and suya.api_estado == "ok":
            return True
    return False


# --- Crear y ejecutar ---

def lecturas_en_curso(db, empresa_id: str, ahora: datetime) -> list[LiquidacionLectura]:
    return db.query(LiquidacionLectura).filter(
        LiquidacionLectura.empresa_id == empresa_id,
        LiquidacionLectura.estado.in_(("pendiente", "en_progreso")),
        LiquidacionLectura.creado_en >= ahora - VIDA_MAXIMA_LECTURA,
    ).all()


def crear_lecturas(
    db, empresa_id: str, usuario_id: str | None, periodo: str, fuentes: list[str],
    rangos: dict[str, tuple[str, str]] | None = None,
) -> list[LiquidacionLectura]:
    """
    `rangos`: periodos de alguna fuente distintos de los de rango_fuente (la lectura automatica lee menos historia).
    Ninguna fuente lee antes del inicio de actividades (app/inicio_actividades.py); una cuyo rango
    queda entero antes no se crea.
    """
    hoy = hoy_peru()
    empresa = db.get(Empresa, empresa_id)
    lecturas = []
    for fuente in sorted(set(fuentes), key=FUENTES.index):
        desde, hasta = (rangos or {}).get(fuente) or rango_fuente(fuente, periodo, hoy)
        desde = desde_periodo(empresa, desde)
        if desde > hasta:
            continue
        lectura = LiquidacionLectura(
            empresa_id=empresa_id, solicitado_por=usuario_id, fuente=fuente,
            periodo_desde=desde, periodo_hasta=hasta, estado="pendiente",
        )
        db.add(lectura)
        lecturas.append(lectura)
    db.flush()
    return lecturas


def encolar_lecturas(lecturas: list[LiquidacionLectura], espera: timedelta | None = None) -> None:
    from app.queue_conn import cola_consultas

    if not lecturas:
        return
    ids = [l.id for l in lecturas]
    if espera:
        cola_consultas.enqueue_in(espera, ejecutar_lecturas_liquidacion, ids, job_timeout="90m")
    else:
        cola_consultas.enqueue(ejecutar_lecturas_liquidacion, ids, job_timeout="90m")


# --- Lectura automatica de cada madrugada (Fase 3, adelantada al piloto) ---
# Parametros 3.1 y 3.2 con un cambio: el Menu SOL iba a las 6:00 a.m., pero a
# esa hora empieza la consulta masiva del buzon (panel maestro) y compiten por
# los mismos cupos de SUNAT. Todo empieza a la 1:30 a.m., un trabajo por
# empresa para el mes que se sigue (periodo_a_seguir):
#   - SIRE y Aduanas (solo el mes): todas las noches.
#   - Retenciones y percepciones: lunes y jueves, y a diario desde 5 dias
#     habiles antes del vencimiento hasta que aparezca el 0621.
#   - 0621: esos mismos dias, mientras falte el del mes anterior.
#   - Cuenta de control: esos mismos dias, si la ultima lectura tiene mas de una semana.
# Mientras se sigue el mes anterior, otro trabajo lee el SIRE y Aduanas del mes
# en curso, para su proyeccion (sin el Menu SOL: no abre otra sesion con la clave).
DIAS_SOL = (0, 3)  # lunes y jueves
DIAS_HABILES_ANTES_DEL_VENCIMIENTO = 5
# Hasta este dia se sigue el mes anterior si su 0621 no aparece (igual que periodosElegibles() del frontend).
DIA_LIMITE_MES_ANTERIOR = 20
DIAS_REFRESCO_CUENTA_CONTROL = 7
# Cada empresa pide 2 propuestas al SIRE, que acepta una por minuto.
ESPACIADO_AUTOMATICO_SEG = 2 * SEGUNDOS_ENTRE_PEDIDOS_SIRE


def dias_habiles_hasta(hoy: date, vence: date) -> int:
    """Dias habiles (lunes a viernes) de hoy al vencimiento: 0 el mismo dia, negativo si ya vencio."""
    paso = 1 if vence >= hoy else -1
    dias, dia = 0, hoy
    while dia != vence:
        dia += timedelta(days=paso)
        if dia.weekday() < 5:
            dias += paso
    return dias


def _declarado(db, empresa_id: str, periodo: str) -> bool:
    return db.query(LiquidacionDeclaracion.id).filter(
        LiquidacionDeclaracion.empresa_id == empresa_id, LiquidacionDeclaracion.periodo == periodo,
    ).first() is not None


def periodo_a_seguir(db, empresa_id: str, hoy: date) -> str:
    """El mes anterior hasta que aparezca su 0621 (o hasta el dia 20); despues, el mes en curso."""
    actual = hoy.strftime("%Y-%m")
    anterior = sumar_meses(actual, -1)
    if hoy.day <= DIA_LIMITE_MES_ANTERIOR and not _declarado(db, empresa_id, anterior):
        return anterior
    return actual


def plan_automatico(db, empresa: Empresa, config: LiquidacionEmpresa, hoy: date) -> tuple[str, dict[str, tuple[str, str]]]:
    """Periodo que sigue la empresa y las fuentes que se leen esta noche, con su rango."""
    from app.calculo_liquidacion import vencimiento

    periodo = periodo_a_seguir(db, empresa.id, hoy)
    fuentes = {"aduanas": (periodo, periodo)}
    if tiene_api_sire(db, empresa, config):
        fuentes["sire"] = (periodo, periodo)
    vence = vencimiento(db, empresa, periodo)
    if hoy.weekday() in DIAS_SOL or (vence and dias_habiles_hasta(hoy, vence) <= DIAS_HABILES_ANTES_DEL_VENCIMIENTO):
        fuentes["retenciones"] = fuentes["percepciones"] = fuentes["liquidaciones_compra"] = (periodo, periodo)
        if not _declarado(db, empresa.id, sumar_meses(hoy.strftime("%Y-%m"), -1)):
            fuentes["declaraciones"] = (sumar_meses(periodo, -2), periodo)
        desde, hasta = rango_fuente("cuenta_control", periodo, hoy)
        reciente = db.query(LiquidacionLectura.id).filter(
            LiquidacionLectura.empresa_id == empresa.id,
            LiquidacionLectura.fuente == "cuenta_control",
            LiquidacionLectura.estado == "completado",
            LiquidacionLectura.periodo_hasta >= hasta,
            LiquidacionLectura.finalizado_en >= datetime.now(timezone.utc) - timedelta(days=DIAS_REFRESCO_CUENTA_CONTROL),
        ).first()
        if reciente is None:
            fuentes["cuenta_control"] = (desde, hasta)
    return periodo, fuentes


def _empresas_de_la_noche(db) -> tuple[list[Empresa], list[Empresa], set[str]]:
    """
    Empresas con la liquidacion activada que leen los robots: una por RUC (de
    preferencia el estudio con API del SIRE propia; los demas estudios reciben la
    copia, compartir_liquidacion). Devuelve (a leer, cubiertas, ids con clave SOL).
    """
    from app.cumplimiento import empresas_de_tenants_activos, filtrar_activas_en_sunat

    empresas = (
        filtrar_activas_en_sunat(empresas_de_tenants_activos(db))
        .join(LiquidacionEmpresa, LiquidacionEmpresa.empresa_id == Empresa.id)
        .filter(LiquidacionEmpresa.activa.is_(True))
        .order_by(Empresa.razon_social)
        .all()
    )
    con_clave = {eid for (eid,) in db.query(CredencialSol.empresa_id)}
    con_api = {
        eid for (eid,) in db.query(LiquidacionEmpresa.empresa_id).filter(
            LiquidacionEmpresa.api_client_id.isnot(None), LiquidacionEmpresa.api_secret_cifrado.isnot(None),
        )
    }
    a_leer, cubiertas = una_por_ruc(sorted(empresas, key=lambda e: e.id not in con_api))
    return [e for e in empresas if e in a_leer], cubiertas, con_clave


def _empresas_con_sire(db) -> tuple[list[Empresa], set[str]]:
    """
    Como _empresas_de_la_noche, pero con todas las que leen el SIRE: las de la
    liquidacion activada y las de solo SIRE (app/lectura_sire.py). Una por RUC;
    las demas reciben la copia (compartir_liquidacion). Devuelve (a leer, ids con clave SOL).
    """
    from app.cumplimiento import empresas_de_tenants_activos, filtrar_activas_en_sunat

    empresas = (
        filtrar_activas_en_sunat(empresas_de_tenants_activos(db))
        .join(LiquidacionEmpresa, LiquidacionEmpresa.empresa_id == Empresa.id)
        .filter(condicion_lee_sire(), Empresa.sin_sire_en.is_(None))
        .order_by(Empresa.razon_social)
        .all()
    )
    con_clave = {eid for (eid,) in db.query(CredencialSol.empresa_id)}
    con_api = {
        eid for (eid,) in db.query(LiquidacionEmpresa.empresa_id).filter(
            LiquidacionEmpresa.api_client_id.isnot(None), LiquidacionEmpresa.api_secret_cifrado.isnot(None),
        )
    }
    a_leer, _ = una_por_ruc(sorted(empresas, key=lambda e: e.id not in con_api))
    return [e for e in empresas if e in a_leer], con_clave


def encolar_liquidacion_automatica(hoy: date | None = None) -> dict:
    """Cada madrugada: uno o dos trabajos por empresa activada, espaciados para respetar el cupo del SIRE."""
    hoy = hoy or hoy_peru()
    db = SessionLocal()
    try:
        empresas, cubiertas, con_clave = _empresas_de_la_noche(db)
        actual = hoy.strftime("%Y-%m")
        encoladas, saltadas, trabajos = [], 0, 0
        for empresa in empresas:
            if (empresa.id not in con_clave or clave_en_pausa(empresa)
                    or lecturas_en_curso(db, empresa.id, datetime.now(timezone.utc))):
                saltadas += 1
                continue
            periodo, fuentes = plan_automatico(db, empresa, db.get(LiquidacionEmpresa, empresa.id), hoy)
            del_dia = [(periodo, fuentes)]
            if periodo != actual:
                en_curso = {"aduanas": (actual, actual)}
                if "sire" in fuentes:
                    en_curso["sire"] = (actual, actual)
                del_dia.append((actual, en_curso))
            for p, f in del_dia:
                lecturas = crear_lecturas(db, empresa.id, None, p, list(f), rangos=f)
                db.commit()
                encolar_lecturas(lecturas, espera=timedelta(seconds=trabajos * ESPACIADO_AUTOMATICO_SEG))
                trabajos += 1
            encoladas.append(f"{empresa.ruc} " + " + ".join(f"{p} {','.join(sorted(f))}" for p, f in del_dia))
        logger.info(
            f"Lectura automatica de liquidacion: {len(encoladas)} empresa(s), {trabajos} trabajo(s), "
            f"{saltadas} saltada(s), {len(cubiertas)} cubierta(s) por otro estudio"
        )
        return {
            "empresas_encoladas": len(encoladas), "trabajos": trabajos, "saltadas": saltadas,
            "cubiertas_por_otro_estudio": len(cubiertas), "detalle": encoladas,
        }
    finally:
        db.close()


# --- Historia del SIRE (12 meses para Comprobantes de pago) ---
# La lista de comprobantes (app/cpe.py) sale del SIRE guardado, y la lectura de
# cada madrugada solo trae el mes que se sigue. Cada tarde, de 6 p.m. a 9 p.m. de
# Lima (antes del chequeo del buzon), se leen de a pocos los meses que faltan de
# los 12 anteriores: unos 40 meses por tarde, un pedido al SIRE por minuto. Con lo
# que sobra se completan los meses presentados sin propuesta o con la propuesta de
# mas de 30 dias (fase D del modulo SIRE, app/versiones_sire.py): asi tambien se
# releen los preliminares y queda el historial de cambios despues de presentado.
MESES_HISTORIA_SIRE = 12
MESES_POR_LECTURA_HISTORIA = 3
# Un mes presentado son 2 libros, cada uno con el preliminar y la propuesta: 4 minutos con el turno del SIRE.
MINUTOS_POR_MES_HISTORIA = 4
MINUTOS_HISTORIA_SIRE = 170


def meses_sin_sire(db, empresa_id: str, desde: str, hasta: str) -> list[str]:
    """Meses desde..hasta sin lectura del SIRE completada ni comprobantes del SIRE guardados."""
    meses, p = [], desde
    while p <= hasta:
        meses.append(p)
        p = sumar_meses(p, 1)
    leidos = set()
    for d, h in db.query(LiquidacionLectura.periodo_desde, LiquidacionLectura.periodo_hasta).filter(
        LiquidacionLectura.empresa_id == empresa_id, LiquidacionLectura.fuente == "sire",
        LiquidacionLectura.estado == "completado",
        LiquidacionLectura.periodo_desde <= hasta, LiquidacionLectura.periodo_hasta >= desde,
    ):
        leidos.update(m for m in meses if d <= m <= h)
    C = LiquidacionComprobante
    leidos |= {m for (m,) in db.query(C.periodo).filter(
        C.empresa_id == empresa_id, C.fuente.in_((FUENTE_PRELIMINAR, FUENTE_PROPUESTA)),
        C.periodo >= desde, C.periodo <= hasta,
    ).distinct()}
    return [m for m in meses if m not in leidos]


def tramo_de_historia(faltan: list[str], maximo: int = MESES_POR_LECTURA_HISTORIA) -> tuple[str, str, int]:
    """El tramo seguido mas reciente de los meses que faltan (ordenados), de hasta `maximo` meses: (desde, hasta, n)."""
    hasta = desde = faltan[-1]
    n = 1
    while n < maximo and sumar_meses(desde, -1) in faltan:
        desde, n = sumar_meses(desde, -1), n + 1
    return desde, hasta, n


def encolar_historia_sire(hoy: date | None = None) -> dict:
    """
    Cada tarde: un tramo de meses sin SIRE por empresa (las que mas les faltan
    primero), espaciados para no pasar de MINUTOS_HISTORIA_SIRE. Lo que no
    entra, o falla, se lee la tarde siguiente.
    """
    hoy = hoy or hoy_peru()
    actual = hoy.strftime("%Y-%m")
    desde, hasta = sumar_meses(actual, -MESES_HISTORIA_SIRE), sumar_meses(actual, -1)
    db = SessionLocal()
    try:
        empresas, con_clave = _empresas_con_sire(db)
        ahora = datetime.now(timezone.utc)
        candidatas = []
        for empresa in empresas:
            if (empresa.id not in con_clave or clave_en_pausa(empresa)
                    or not tiene_api_sire(db, empresa, db.get(LiquidacionEmpresa, empresa.id))
                    or lecturas_en_curso(db, empresa.id, ahora)):
                continue
            # Nada antes del inicio de actividades: esos meses no tienen SIRE (app/inicio_actividades.py).
            desde_empresa = desde_periodo(empresa, desde)
            faltan = meses_sin_sire(db, empresa.id, desde_empresa, hasta) if desde_empresa <= hasta else []
            if faltan:
                candidatas.append((empresa, faltan))
        candidatas.sort(key=lambda c: (-len(c[1]), c[0].ruc))
        minutos, encoladas, meses, ya = 0, [], 0, set()
        for empresa, faltan in candidatas:
            inicio, fin, n = tramo_de_historia(faltan)
            if minutos + n * MINUTOS_POR_MES_HISTORIA > MINUTOS_HISTORIA_SIRE:
                continue
            lecturas = crear_lecturas(db, empresa.id, None, fin, ["sire"], rangos={"sire": (inicio, fin)})
            db.commit()
            encolar_lecturas(lecturas, espera=timedelta(minutes=minutos) if minutos else None)
            minutos += n * MINUTOS_POR_MES_HISTORIA
            meses += n
            ya.add(empresa.id)
            encoladas.append(f"{empresa.ruc} {inicio}..{fin}")
        faltan_total = sum(len(f) for _, f in candidatas)

        # Con lo que sobra: meses presentados sin la propuesta, o con la propuesta vieja (fase D).
        por_completar = []
        for empresa in empresas:
            if (empresa.id in ya or empresa.id not in con_clave or clave_en_pausa(empresa)
                    or not tiene_api_sire(db, empresa, db.get(LiquidacionEmpresa, empresa.id))
                    or lecturas_en_curso(db, empresa.id, ahora)):
                continue
            desde_empresa = desde_periodo(empresa, desde)
            completar = meses_por_completar(db, empresa.id, desde_empresa, hasta, ahora) if desde_empresa <= hasta else []
            if completar:
                por_completar.append((empresa, completar))
        por_completar.sort(key=lambda c: (c[1][-1], len(c[1]), c[0].ruc), reverse=True)  # los meses recientes primero
        completados = 0
        for empresa, completar in por_completar:
            inicio, fin, n = tramo_de_historia(completar)
            if minutos + n * MINUTOS_POR_MES_HISTORIA > MINUTOS_HISTORIA_SIRE:
                continue
            lecturas = crear_lecturas(db, empresa.id, None, fin, ["sire"], rangos={"sire": (inicio, fin)})
            db.commit()
            encolar_lecturas(lecturas, espera=timedelta(minutes=minutos) if minutos else None)
            minutos += n * MINUTOS_POR_MES_HISTORIA
            completados += n
            encoladas.append(f"{empresa.ruc} {inicio}..{fin} (propuesta)")
        logger.info(
            f"Historia del SIRE: {len(encoladas)} lectura(s), {meses} mes(es) nuevos y {completados} por completar "
            f"esta tarde; faltaban {faltan_total} mes(es) en {len(candidatas)} empresa(s) y "
            f"{sum(len(c) for _, c in por_completar)} por completar en {len(por_completar)}"
        )
        return {"empresas": len(encoladas), "meses": meses, "minutos": minutos, "faltan_meses": faltan_total,
                "faltan_empresas": len(candidatas), "completados": completados,
                "por_completar": sum(len(c) for _, c in por_completar), "detalle": encoladas}
    finally:
        db.close()


# --- Solo SIRE (app/lectura_sire.py) ---
# Empresas con API del SIRE pero sin la Liquidacion en vivo activada: cada tarde,
# de 3 p.m. a 6 p.m. de Lima (antes de la historia del SIRE), se les lee el mes
# en curso y, hasta el dia 20, tambien el anterior (todavia puede cambiar). No va
# en la lectura de la madrugada para no alargarla: esa ya ocupa a los robots.
# Primero las que hace mas tiempo no se leen; lo que no entra va la tarde siguiente.
MINUTOS_SIRE_SOLO = 170
# Lo reciente casi siempre tiene la propuesta del dia anterior: el preliminar de los 2 libros y a veces la propuesta.
MINUTOS_POR_MES_SOLO = 3


def encolar_sire_solo(hoy: date | None = None) -> dict:
    """
    Cada tarde: el SIRE del mes en curso (y del anterior hasta el dia 20) de las
    empresas de solo SIRE. Las que tienen la misma empresa (mismo RUC) con la
    liquidacion activada en otro estudio no se leen: reciben la copia de esa.
    """
    hoy = hoy or hoy_peru()
    actual = hoy.strftime("%Y-%m")
    desde = sumar_meses(actual, -1) if hoy.day <= DIA_LIMITE_MES_ANTERIOR else actual
    db = SessionLocal()
    try:
        empresas, con_clave = _empresas_con_sire(db)
        solo = {
            eid for (eid,) in db.query(LiquidacionEmpresa.empresa_id).filter(condicion_solo_sire())
        }
        ahora = datetime.now(timezone.utc)
        candidatas = []
        for empresa in empresas:
            if (empresa.id not in solo or empresa.id not in con_clave or clave_en_pausa(empresa)
                    or lecturas_en_curso(db, empresa.id, ahora)):
                continue
            inicio = desde_periodo(empresa, desde)
            if inicio > actual:
                continue
            ultima = db.query(func.max(LiquidacionLectura.finalizado_en)).filter(
                LiquidacionLectura.empresa_id == empresa.id, LiquidacionLectura.fuente == "sire",
                LiquidacionLectura.estado == "completado", LiquidacionLectura.periodo_hasta >= actual,
            ).scalar()
            # Sin zona para comparar (SQLite de las pruebas las devuelve sin zona); nunca leidas, primero.
            candidatas.append((ultima.replace(tzinfo=None) if ultima else datetime.min, empresa, inicio))
        candidatas.sort(key=lambda c: (c[0], c[1].ruc))
        minutos, encoladas = 0, []
        for _, empresa, inicio in candidatas:
            n = 1 if inicio == actual else 2
            if minutos + n * MINUTOS_POR_MES_SOLO > MINUTOS_SIRE_SOLO:
                continue
            lecturas = crear_lecturas(db, empresa.id, None, actual, ["sire"], rangos={"sire": (inicio, actual)})
            db.commit()
            encolar_lecturas(lecturas, espera=timedelta(minutes=minutos) if minutos else None)
            minutos += n * MINUTOS_POR_MES_SOLO
            encoladas.append(f"{empresa.ruc} {inicio}..{actual}")
        logger.info(f"SIRE de solo SIRE: {len(encoladas)} de {len(candidatas)} empresa(s) esta tarde, {minutos} min")
        return {"empresas": len(encoladas), "candidatas": len(candidatas), "minutos": minutos, "detalle": encoladas}
    finally:
        db.close()


# --- "Leer ahora" del modulo SIRE (PLAN_MODULO_SIRE.md, fase B) ---
# A pedido de una persona, sin esperar a la tarde: lo reciente (como encolar_sire_solo)
# y, si cabe, los meses mas recientes que todavia no se leyeron. Como mucho 3 meses
# (~9 minutos de un robot con el turno del SIRE): el resto lo completa la historia de
# cada tarde, para no ocupar los 2 robots que tambien hacen el buzon.
MESES_LECTURA_AHORA = 3


def meses_para_leer_ahora(db, empresa: Empresa, hoy: date | None = None) -> list[str]:
    """Los meses ("AAAA-MM", ordenados) que lee "Leer ahora"."""
    hoy = hoy or hoy_peru()
    actual = hoy.strftime("%Y-%m")
    reciente = sumar_meses(actual, -1) if hoy.day <= DIA_LIMITE_MES_ANTERIOR else actual
    inicio = desde_periodo(empresa, reciente)
    meses = [m for m in (reciente, actual) if m >= inicio]
    if not meses:
        return []
    historia = desde_periodo(empresa, sumar_meses(actual, -MESES_HISTORIA_SIRE))
    faltan = [m for m in meses_sin_sire(db, empresa.id, historia, actual) if m not in meses] if historia <= actual else []
    while len(meses) < MESES_LECTURA_AHORA and faltan:
        meses.append(faltan.pop())  # el mas reciente primero
    return sorted(set(meses))


def tramos(meses: list[str]) -> list[tuple[str, str]]:
    """Meses ordenados -> tramos seguidos [(desde, hasta)]."""
    salida: list[list[str]] = []
    for m in meses:
        if salida and sumar_meses(salida[-1][1], 1) == m:
            salida[-1][1] = m
        else:
            salida.append([m, m])
    return [(d, h) for d, h in salida]


def leer_sire_ahora(db, empresa: Empresa, usuario_id: str | None, hoy: date | None = None) -> list[str]:
    """
    Crea y encola la lectura del SIRE de "Leer ahora". Devuelve los meses. Commitea.
    Un trabajo por tramo seguido: ejecutar_lecturas_liquidacion toma una lectura por fuente.
    """
    meses = meses_para_leer_ahora(db, empresa, hoy)
    por_tramo = [
        crear_lecturas(db, empresa.id, usuario_id, hasta, ["sire"], rangos={"sire": (desde, hasta)})
        for desde, hasta in tramos(meses)
    ]
    db.commit()
    for lecturas in por_tramo:
        encolar_lecturas(lecturas)
    return meses


def _ahora_utc() -> datetime:
    return datetime.now(timezone.utc)


def _clave_ticket(empresa_id: str, libro: str, periodo: str) -> str:
    return CLAVE_TICKET_SIRE.format(empresa=empresa_id, libro=libro, periodo=periodo)


def ticket_guardado(empresa_id: str, libro: str, periodo: str) -> str | None:
    from app.queue_conn import redis_conn

    try:
        valor = redis_conn.get(_clave_ticket(empresa_id, libro, periodo))
    except Exception:
        logger.warning("No se pudo leer el ticket guardado del SIRE", exc_info=True)
        return None
    return valor.decode() if isinstance(valor, bytes) else valor


def guardar_ticket(empresa_id: str, libro: str, periodo: str, ticket: str) -> None:
    """nx: si ya estaba guardado (se reintento con el mismo ticket) conserva su vencimiento de 6 horas."""
    from app.queue_conn import redis_conn

    try:
        redis_conn.set(_clave_ticket(empresa_id, libro, periodo), ticket, ex=VIDA_TICKET_SIRE_SEG, nx=True)
    except Exception:
        logger.warning("No se pudo guardar el ticket del SIRE", exc_info=True)


def borrar_ticket(empresa_id: str, libro: str, periodo: str) -> None:
    from app.queue_conn import redis_conn

    try:
        redis_conn.delete(_clave_ticket(empresa_id, libro, periodo))
    except Exception:
        logger.warning("No se pudo borrar el ticket del SIRE", exc_info=True)


def leer_propuesta(
    db, empresa_id: str, token: str, libro: str, periodo: str, al_empezar=None, fuente: str = "propuesta",
) -> list[dict] | None:
    """
    La propuesta (o el preliminar, fuente="preliminar") de un libro y periodo,
    reusando el ticket que quedo pendiente en un intento anterior. Si SUNAT
    dice que no hay comprobantes pero ya habia leidos, no se borran: se avisa
    con un error. al_empezar: se llama despues de esperar el turno, al empezar
    la descarga (para la etapa en pantalla). Con el preliminar devuelve None
    si la empresa no lo tiene en ese periodo.
    """
    clave = libro if fuente == "propuesta" else f"{libro}:{fuente}"
    previo = ticket_guardado(empresa_id, clave, periodo)
    if previo is None:
        _esperar_turno_sire()  # el cupo de 1 por minuto es para pedir archivos nuevos
    if al_empezar:
        al_empezar()
    descargar = descargar_propuesta if fuente == "propuesta" else descargar_preliminar
    try:
        filas = descargar(token, libro, periodo, ticket=previo)
    except TicketPendiente as e:
        guardar_ticket(empresa_id, clave, periodo, e.ticket)
        raise
    except ErrorApiSire:
        if previo:
            borrar_ticket(empresa_id, clave, periodo)
        raise
    if previo:
        borrar_ticket(empresa_id, clave, periodo)
    if filas is None:
        return None
    if not filas:
        guardados = db.query(LiquidacionComprobante.id).filter(
            LiquidacionComprobante.empresa_id == empresa_id,
            LiquidacionComprobante.libro == libro,
            LiquidacionComprobante.fuente == fuente,
            LiquidacionComprobante.periodo == periodo,
        ).count()
        if guardados:
            nombre = "ventas" if libro == "RVIE" else "compras"
            raise ErrorApiSire(
                f"El SIRE informó 0 comprobantes de {nombre} de {periodo}, pero ya había {guardados} leídos: "
                "se conservan.", reintentable=False,
            )
    return filas


def _leer_propuesta_del_presentado(db, empresa_id: str, token: str, libro: str, periodo: str, reportar, etapa: str) -> None:
    """
    La propuesta de un mes ya presentado (la segunda version). reportar: escribe la etapa en
    pantalla. Un ticket pendiente corta la lectura como siempre.
    """
    reportar("esperando_turno_sire")
    try:
        filas = leer_propuesta(
            db, empresa_id, token, libro, periodo, al_empezar=lambda: reportar(etapa), fuente="propuesta",
        )
        ahora = datetime.now(timezone.utc)
        aplicar_comprobantes(db, empresa_id, libro, periodo, filas, ahora, fuente="propuesta", anotar_cambios=True)
        registrar_version(db, empresa_id, libro, periodo, "propuesta", len(filas), ahora=ahora)
    except TicketPendiente:
        raise
    except ErrorApiSire as e:
        logger.warning(f"Propuesta {libro} {periodo} de la empresa {empresa_id} (mes presentado): {e}")
        db.rollback()
        registrar_version(db, empresa_id, libro, periodo, "propuesta", None, error=str(e))
    db.commit()


def estados_sire(token: str, ruc: str) -> dict[str, dict[str, str]]:
    """{"RVIE": {"2026-02": "Presentado", ...}, "RCE": {...}}; vacio si el SIRE no responde (se lee la propuesta)."""
    estados = {}
    for libro in ("RVIE", "RCE"):
        try:
            estados[libro] = estados_periodos(token, libro)
        except ErrorApiSire as e:
            logger.warning(f"Estados del SIRE {libro} de {ruc}: {e}")
            estados[libro] = {}
    return estados


def programar_reintentos(db, fallidas: list[LiquidacionLectura], ahora: datetime | None = None) -> list[LiquidacionLectura]:
    """
    Parametro 3.13: las lecturas automaticas (sin usuario) que fallaron se
    vuelven a pedir en un solo trabajo a los 30 minutos, mientras sea antes de
    las 7:00 a.m. de Lima y no se haya intentado ya 1 + 3 veces hoy.
    """
    ahora = ahora or _ahora_utc()
    automaticas = [l for l in fallidas if l.solicitado_por is None and l.fuente in FUENTES_CON_REINTENTO]
    if not automaticas:
        return []
    lima = ahora.astimezone(ZONA_PERU)
    limite = lima.replace(hour=HORA_LIMITE_REINTENTO, minute=0, second=0, microsecond=0)
    if lima + ESPERA_REINTENTO > limite:
        return []
    inicio_del_dia = lima.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    rangos = {}
    for l in automaticas:
        intentos = db.query(LiquidacionLectura.id).filter(
            LiquidacionLectura.empresa_id == l.empresa_id,
            LiquidacionLectura.fuente == l.fuente,
            LiquidacionLectura.periodo_desde == l.periodo_desde,
            LiquidacionLectura.periodo_hasta == l.periodo_hasta,
            LiquidacionLectura.solicitado_por.is_(None),
            LiquidacionLectura.creado_en >= inicio_del_dia,
        ).count()
        if intentos <= REINTENTOS_AUTOMATICOS:
            rangos[l.fuente] = (l.periodo_desde, l.periodo_hasta)
    if not rangos:
        return []
    periodo = max(hasta for _, hasta in rangos.values())
    nuevas = crear_lecturas(db, automaticas[0].empresa_id, None, periodo, list(rangos), rangos=rangos)
    db.commit()
    encolar_lecturas(nuevas, espera=ESPERA_REINTENTO)
    logger.info(f"Reintento de liquidacion en 30 min: {automaticas[0].empresa_id} {', '.join(sorted(rangos))}")
    return nuevas


def _esperar_turno_sire(espera_maxima_seg: int = 30 * 60) -> None:
    from app.queue_conn import redis_conn

    inicio = time.time()
    while not redis_conn.set(CLAVE_TURNO_SIRE, "1", nx=True, ex=SEGUNDOS_ENTRE_PEDIDOS_SIRE):
        if time.time() - inicio > espera_maxima_seg:
            raise ErrorApiSire("El SIRE está ocupado con otras lecturas. Intenta de nuevo en unos minutos.")
        time.sleep(5)


def ejecutar_lecturas_liquidacion(lectura_ids: list[str]) -> None:
    db = SessionLocal()

    def _guardar(lectura: LiquidacionLectura, **campos) -> None:
        # La etapa la escribe otra sesion (_reportero): sin refrescar, poner
        # etapa=None no se detecta como cambio y la ultima etapa quedaba.
        db.refresh(lectura)
        for k, v in campos.items():
            setattr(lectura, k, v)
        db.commit()

    def _reportero(lectura_id: str):
        def _reportar(etapa: str | None) -> None:
            db_etapa = SessionLocal()
            try:
                fila = db_etapa.get(LiquidacionLectura, lectura_id)
                if fila:
                    fila.etapa = (etapa or None) and etapa[:30]
                    db_etapa.commit()
            finally:
                db_etapa.close()
        return _reportar

    def _empezar(lectura: LiquidacionLectura) -> None:
        _guardar(lectura, estado="en_progreso", iniciado_en=datetime.now(timezone.utc), etapa=None, error=None)

    def _terminar(lectura: LiquidacionLectura, registros: int) -> None:
        _guardar(lectura, estado="completado", registros_leidos=registros, etapa=None, finalizado_en=datetime.now(timezone.utc))

    def _fallar(lectura: LiquidacionLectura, mensaje: str, registros: int = 0) -> None:
        db.rollback()
        _guardar(
            lectura, estado="error", error=(mensaje or "Error desconocido")[:1000], etapa=None,
            registros_leidos=registros, finalizado_en=datetime.now(timezone.utc),
        )

    try:
        lecturas = {
            l.fuente: l
            for l in db.query(LiquidacionLectura).filter(LiquidacionLectura.id.in_(lectura_ids))
            if l.estado == "pendiente"
        }
        if not lecturas:
            return
        empresa_id = next(iter(lecturas.values())).empresa_id
        empresa = db.get(Empresa, empresa_id)
        credencial = db.query(CredencialSol).filter(CredencialSol.empresa_id == empresa_id).first()
        if empresa is None:
            for l in lecturas.values():
                _fallar(l, "Empresa no encontrada")
            return
        clave = descifrar_clave_sol(credencial.clave_cifrada, credencial.dek_cifrada) if credencial else None
        hoy = hoy_peru()
        # Si SUNAT rechaza la clave no se vuelve a intentar con ella: varios
        # intentos fallidos seguidos pueden bloquear el usuario SOL.
        clave_rechazada = None

        def _sin_clave(lectura) -> bool:
            if credencial is None:
                _fallar(lectura, "La empresa no tiene clave SOL guardada.")
                return True
            if clave_rechazada:
                _fallar(lectura, clave_rechazada)
                return True
            return False

        # 1. Declaraciones 0621
        lectura = lecturas.get("declaraciones")
        if lectura and not _sin_clave(lectura):
            _empezar(lectura)
            try:
                from lectores_liquidacion import leer_declaraciones_0621

                token_slot = adquirir_slot_global(espera_maxima_seg=ESPERA_MAXIMA_CUPO_SEG)
                try:
                    r = leer_declaraciones_0621(
                        ruc=empresa.ruc, usuario_sol=credencial.usuario_sol, clave_sol=clave,
                        razon_social=empresa.razon_social, desde=lectura.periodo_desde, hasta=lectura.periodo_hasta,
                        headless=False, on_progreso=_reportero(lectura.id),
                    )
                finally:
                    liberar_slot_global(token_slot)
                registrar_ingreso(empresa, r)
                if r["ok"]:
                    _terminar(lectura, aplicar_declaraciones(db, empresa.id, r["declaraciones"], datetime.now(timezone.utc)))
                else:
                    if r.get("credenciales_rechazadas"):
                        clave_rechazada = r["error"]
                    _fallar(lectura, r["error"])
            except Exception as e:
                logger.exception(f"Lectura 0621 {lectura.id}")
                _fallar(lectura, str(e))

        # 2. Menu SOL: retenciones, percepciones y cuenta de control en una sola sesion
        sol = [lecturas[f] for f in FUENTES_SOL if f in lecturas]
        sol = [l for l in sol if not _sin_clave(l)]
        if sol:
            for l in sol:
                _empezar(l)
            try:
                from lectores_liquidacion import leer_menu_sol

                rangos = {}
                for l in sol:
                    rangos[l.fuente] = (
                        (l.periodo_desde, l.periodo_hasta) if l.fuente == "cuenta_control"
                        else _fechas_del_mes(l.periodo_desde, hoy)
                    )
                reporteros = {l.fuente: _reportero(l.id) for l in sol}

                def _reportar_sol(etapa: str | None) -> None:
                    # "leyendo_<fuente>" va a esa fuente; el inicio de sesion, a todas.
                    destino = reporteros.get((etapa or "").removeprefix("leyendo_"))
                    for reportar in ([destino] if destino else reporteros.values()):
                        reportar(etapa)

                token_slot = adquirir_slot_global(espera_maxima_seg=ESPERA_MAXIMA_CUPO_SEG)
                try:
                    r = leer_menu_sol(
                        ruc=empresa.ruc, usuario_sol=credencial.usuario_sol, clave_sol=clave,
                        razon_social=empresa.razon_social, headless=False, on_progreso=_reportar_sol, **rangos,
                    )
                finally:
                    liberar_slot_global(token_slot)
                registrar_ingreso(empresa, r)
                if not r["ok"]:
                    if r.get("credenciales_rechazadas"):
                        clave_rechazada = r["error"]
                    for l in sol:
                        _fallar(l, r["error"])
                else:
                    ahora = datetime.now(timezone.utc)
                    for l in sol:
                        res = r["resultados"].get(l.fuente) or {"ok": False, "error": "No se leyó", "filas": []}
                        if l.fuente == "cuenta_control":
                            n = aplicar_cuenta_control(
                                db, empresa.id, res["filas"], res.get("grupos") or [], l.periodo_desde, l.periodo_hasta, ahora,
                            )
                            db.commit()
                            if res["ok"]:
                                _terminar(l, n)
                            else:
                                _guardar(l, estado="error", error=(res["error"] or "")[:1000], etapa=None,
                                         registros_leidos=n, finalizado_en=datetime.now(timezone.utc))
                        elif l.fuente == "liquidaciones_compra":
                            if res["ok"]:
                                filas = [f for f in map(normalizar_liquidacion_compra, res["filas"]) if f]
                                _terminar(l, aplicar_comprobantes(
                                    db, empresa.id, "RCE", l.periodo_desde, filas, ahora, fuente=FUENTE_LC,
                                ))
                                db.commit()
                            else:
                                _fallar(l, res["error"])
                        elif res["ok"]:
                            tipo = "retencion" if l.fuente == "retenciones" else "percepcion"
                            _terminar(l, aplicar_retenciones_percepciones(
                                db, empresa.id, tipo, "comprobante", res["filas"], l.periodo_desde, l.periodo_hasta, ahora,
                            ))
                        else:
                            _fallar(l, res["error"])
            except Exception as e:
                logger.exception(f"Lectura Menu SOL de {empresa.ruc}")
                for l in sol:
                    if l.estado == "en_progreso":
                        _fallar(l, str(e))

        # Lecturas de SIRE o Aduanas que vale la pena volver a intentar (parametro 3.13).
        para_reintentar = []

        # 3. Aduanas (publica, sin clave)
        lectura = lecturas.get("aduanas")
        if lectura:
            _empezar(lectura)
            try:
                desde = date(int(lectura.periodo_desde[:4]), int(lectura.periodo_desde[5:7]), 1)
                filas = leer_percepciones_importacion(empresa.ruc, desde, _fechas_del_mes(lectura.periodo_hasta, hoy)[1])
                _terminar(lectura, aplicar_retenciones_percepciones(
                    db, empresa.id, "percepcion", "aduanas", filas, lectura.periodo_desde, lectura.periodo_hasta,
                    datetime.now(timezone.utc),
                ))
            except ErrorAduanas as e:
                _fallar(lectura, str(e))
                para_reintentar.append(lectura)
            except Exception as e:
                logger.exception(f"Lectura Aduanas {lectura.id}")
                _fallar(lectura, str(e))
                para_reintentar.append(lectura)

        # 4. SIRE por la API oficial
        lectura = lecturas.get("sire")
        if lectura and not _sin_clave(lectura):
            _empezar(lectura)
            config = db.get(LiquidacionEmpresa, empresa.id)
            leidos = 0
            try:
                # Sin API propia vale la de la misma empresa en otro estudio (datos por RUC).
                api = api_sire_del_ruc(db, empresa, config, credencial)
                if api is None:
                    raise ErrorApiSire("Faltan las credenciales de la API del SIRE.", reintentable=False)
                cliente, secreto, usuario_api, clave_api = api
                token = obtener_token(cliente, secreto, empresa.ruc, usuario_api, clave_api)
                # Varios meses: el historial de compras de la revision de compras (Fase 5), un mes a la vez.
                # Mes presentado: vale el preliminar (lo que la empresa registro, con sus
                # liquidaciones de compra); si no hay preliminar, o el mes no se presento, la propuesta.
                estados = estados_sire(token, empresa.ruc)
                periodo = lectura.periodo_desde
                while periodo <= lectura.periodo_hasta:
                    for libro, etapa in (("RVIE", "leyendo_ventas"), ("RCE", "leyendo_compras")):
                        es_presentado = presentado(estados[libro].get(periodo))
                        fuentes_libro = ["preliminar", "propuesta"] if es_presentado else ["propuesta"]
                        leida = None
                        for fuente in fuentes_libro:
                            _reportero(lectura.id)("esperando_turno_sire")
                            filas = leer_propuesta(
                                db, empresa.id, token, libro, periodo,
                                al_empezar=lambda etapa=etapa: _reportero(lectura.id)(etapa), fuente=fuente,
                            )
                            if filas is None:
                                continue  # presentado sin preliminar: se lee la propuesta
                            ahora = datetime.now(timezone.utc)
                            # Historial de cambios (fase D del modulo SIRE): solo despues de presentado.
                            leidos += aplicar_comprobantes(
                                db, empresa.id, libro, periodo, filas, ahora, fuente=fuente, anotar_cambios=es_presentado,
                            )
                            registrar_version(db, empresa.id, libro, periodo, fuente, len(filas), ahora=ahora)
                            db.commit()
                            leida = fuente
                            break
                        # Mes presentado con su preliminar: tambien la propuesta de SUNAT, para comparar lo
                        # que se registro con lo que SUNAT propuso (app/versiones_sire.py). Si SUNAT no la da,
                        # se anota y la lectura sigue: el registro ya esta.
                        if leida == "preliminar" and propuesta_por_leer(db, empresa.id, libro, periodo):
                            _leer_propuesta_del_presentado(db, empresa.id, token, libro, periodo, _reportero(lectura.id), etapa)
                    periodo = sumar_meses(periodo, 1)
                _terminar(lectura, leidos)
            except ErrorApiSire as e:
                _fallar(lectura, str(e), leidos)
                if e.reintentable:
                    para_reintentar.append(lectura)
            except Exception as e:
                logger.exception(f"Lectura SIRE {lectura.id}")
                _fallar(lectura, str(e), leidos)
                para_reintentar.append(lectura)

        logger.info(f"Lecturas de liquidacion de {empresa.ruc}: " + ", ".join(f"{l.fuente}={l.estado}" for l in lecturas.values()))

        # Datos por RUC: lo leido pasa a la misma empresa en otros estudios con la liquidacion activada.
        try:
            compartir_liquidacion(db, empresa, list(lecturas.values()))
        except Exception:
            logger.exception(f"Copia de la liquidacion de {empresa.ruc} a otros estudios")
            db.rollback()

        # Hallazgos del modulo SIRE (app/hallazgos_sire.py) con el registro nuevo, de esta empresa y
        # de las que recibieron la copia. Si algo falla, lo recalcula la madrugada.
        sire = lecturas.get("sire")
        if sire is not None and sire.estado == "completado":
            from app.hallazgos_sire import recalcular_seguro

            periodos = [sire.periodo_desde, sire.periodo_hasta]
            for eid in [empresa.id] + [o.id for o in _con_sire(db, hermanas(db, empresa))]:
                recalcular_seguro(db, eid, periodos)

        # 5. Foto del calculo con los datos nuevos (Bloque 2). Una falla aca no ensucia las lecturas.
        #    Las de solo SIRE no tienen calculo (app/lectura_sire.py).
        try:
            from app.calculo_liquidacion import calcular_periodo, guardar_foto

            if not es_solo_sire(db.get(LiquidacionEmpresa, empresa.id)):
                periodo = max(l.periodo_hasta for l in lecturas.values())
                guardar_foto(db, empresa.id, periodo, calcular_periodo(db, empresa, periodo), hoy_peru())
                db.commit()
        except Exception:
            logger.exception(f"Calculo de liquidacion de {empresa.ruc}")
            db.rollback()

        # 6. Reintento de lo que fallo en la lectura automatica (parametro 3.13).
        try:
            programar_reintentos(db, para_reintentar)
        except Exception:
            logger.exception(f"Reintento de liquidacion de {empresa.ruc}")
            db.rollback()
    except Exception:
        logger.exception(f"Error en las lecturas de liquidacion {lectura_ids}")
        db.rollback()
        for l in db.query(LiquidacionLectura).filter(
            LiquidacionLectura.id.in_(lectura_ids), LiquidacionLectura.estado.in_(("pendiente", "en_progreso")),
        ):
            l.estado, l.error, l.finalizado_en = "error", "Error inesperado en la lectura", datetime.now(timezone.utc)
        db.commit()
    finally:
        db.close()
