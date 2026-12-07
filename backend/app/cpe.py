"""
Lector de comprobantes de pago (Fase 2 del modulo Comprobantes de pago, ver
PLAN_COMPROBANTES_DE_PAGO.md). Todo se guarda por RUC (CpeComprobante,
CpeArchivo): la misma empresa en dos estudios se baja una sola vez.

  1. sincronizar_lista: que comprobantes existen. La API no lista por fechas,
     asi que la lista sale de lo ya leido del SIRE y de las liquidaciones de
     compra (LiquidacionComprobante). Las boletas de venta (y sus notas)
     quedan "a_pedido": solo se bajan cuando alguien las pide.
  2. procesar_comprobante: datos completos (JSON con items) y archivos PDF,
     XML y CDR con app/cpe_sunat.py. El ZIP del XML casi siempre trae el CDR
     (R-...xml): se saca de ahi y se ahorra la llamada.
  3. Trabajos: una sola "cadena" en la cola "comprobantes" (los workers la
     atienden despues de la de consultas, asi los robots tienen prioridad).
     Cada eslabon trabaja hasta PRESUPUESTO_SEG y se vuelve a encolar si
     queda algo. La programa el scheduler cada madrugada
     (encolar_descargas_nocturnas) para los ultimos MESES_NOCTURNO meses.
  4. descargar_a_pedido: un comprobante en el momento (desde la pantalla).
  5. rescatar: si la API no lo entrega (500 siempre, como las facturas del BCP,
     o "antiguo"), los datos salen de la consulta anterior del Menu SOL
     (app/cpe_anterior.py): estado "reporte", con un HTML propio en lugar del PDF.
Solo consultas en SUNAT.
"""
import hashlib
import io
import logging
import os
import time
import zipfile
from datetime import date, datetime, timezone

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.almacenamiento import AlmacenamientoError, guardar_bytes, leer_documento
from app.comprobantes_vigentes import FUENTE_LC
from app import cpe_anterior
from app.cpe_sunat import (
    VIDA_TOKEN_SEG, Antiguo, ClienteCpe, ErrorCpe, ErrorIngreso, NoExiste, TokenVencido, clave_comprobante, codigo_api,
    obtener_token,
)
from app.database import SessionLocal
from app.hora_peru import hoy_peru
from app.models import CpeArchivo, CpeComprobante, CredencialSol, Empresa, LiquidacionComprobante, LiquidacionEmpresa, Tenant
from app.security import descifrar_clave_sol

logger = logging.getLogger("app.cpe")

# Tipos (tabla 10 del SIRE) que la Nueva Consulta entrega: factura, boleta,
# liquidacion de compra, notas de credito y debito.
TIPOS = ("01", "03", "04", "07", "08")
ARCHIVOS = ("pdf", "xml", "cdr")
# Un archivo o comprobante que fallo se vuelve a intentar hasta esto (en
# distintos eslabones o madrugadas); despues queda en "error".
MAX_INTENTOS = 5
MESES_NOCTURNO = 2
PRESUPUESTO_SEG = 10 * 60
PAUSA_ENTRE_COMPROBANTES_SEG = 0.3
# A pedido (desde la pantalla) se reintenta menos, para responder en segundos.
INTENTOS_A_PEDIDO = 5
CLAVE_CADENA = "cpe:cadena"
CLAVE_PAUSA = "cpe:pausa:{ruc}"  # RUC que no pudo entrar: se salta unas horas
PAUSA_SIN_INGRESO_SEG = 6 * 60 * 60
# La cadena puede esperar en la cola detras de los robots: su marca dura horas
# y cada eslabon la renueva. Si un worker muere, vence sola.
VIDA_CADENA_SEG = 3 * 60 * 60

_tokens: dict[str, tuple[str, float]] = {}  # ruc -> (token, vence); solo en memoria


def _ahora() -> datetime:
    return datetime.now(timezone.utc)


def _numero(numero: str) -> str:
    n = (numero or "").strip()
    return str(int(n)) if n.isdigit() else n.upper()


def _es_de_boleta(tipo: str, serie: str) -> bool:
    return tipo == "03" or (tipo in ("07", "08") and serie.upper().startswith(("B", "EB")))


def _periodo_desde(meses: int, hoy: date | None = None) -> str:
    hoy = hoy or hoy_peru()
    a, m = hoy.year, hoy.month - (meses - 1)
    while m < 1:
        a, m = a - 1, m + 12
    return f"{a}-{m:02d}"


def _descargable(estado: str, intentos: int) -> bool:
    return estado == "pendiente" or (estado == "error" and intentos < MAX_INTENTOS)


# ---------------------------------------------------------------- lista

def sincronizar_lista(db: Session, ruc: str, desde_periodo: str | None = None) -> int:
    """
    Crea los CpeComprobante que falten para el RUC a partir del SIRE y las
    liquidaciones de compra de cualquier empresa con ese RUC. No commitea.
    Devuelve cuantos creo.

    Todos los comprobantes del SIRE entran a la lista. Los que SUNAT entrega
    (TIPOS, con RUC del emisor) llevan sus 3 archivos por bajar; los demas
    (DAM, tickets, recibos de servicios publicos, papel, emisor sin RUC)
    quedan "manual": su sustento es un PDF que adjunta el estudio.
    """
    q = (
        db.query(LiquidacionComprobante)
        .join(Empresa, Empresa.id == LiquidacionComprobante.empresa_id)
        .filter(Empresa.ruc == ruc)
    )
    if desde_periodo:
        q = q.filter(LiquidacionComprobante.periodo >= desde_periodo)
    vistos = {
        (e, t, s, n)
        for e, t, s, n in db.query(
            CpeComprobante.ruc_emisor, CpeComprobante.tipo, CpeComprobante.serie, CpeComprobante.numero
        ).filter(CpeComprobante.ruc == ruc)
    }
    nuevos = 0
    for f in q.all():
        tipo = (f.tipo_comprobante or "").strip() or "00"
        serie, numero = (f.serie or "").strip().upper() or "-", _numero(f.numero)
        doc = (f.doc_contraparte or "").strip()
        electronico = tipo in TIPOS
        if f.libro == "RVIE" or tipo == "04":  # la liquidacion de compra la emite el comprador
            emisor = ruc
        elif len(doc) == 11 and doc.isdigit():
            emisor = doc
        else:
            emisor, electronico = doc[:11], False  # sin RUC no hay comprobante electronico que consultar
        clave = (emisor, tipo, serie, numero)
        if not numero or clave in vistos:
            continue
        vistos.add(clave)
        if not electronico:
            estado = "manual"
        elif f.libro == "RVIE" and _es_de_boleta(tipo, serie):
            estado = "a_pedido"
        else:
            estado = "pendiente"
        c = CpeComprobante(
            ruc=ruc, rol="emitido" if emisor == ruc else "recibido", libro=f.libro, ruc_emisor=emisor,
            tipo=tipo, serie=serie, numero=numero, periodo=f.periodo, fecha_emision=f.fecha_emision,
            doc_contraparte=doc, nombre_contraparte=(f.nombre_contraparte or "")[:200],
            moneda=f.moneda or "PEN", total=f.total or 0, origen="lc" if f.fuente == FUENTE_LC else "sire",
            datos={}, estado_consulta=estado,
        )
        tipos_archivo = ("pdf",) if estado == "manual" else ARCHIVOS
        c.archivos = [CpeArchivo(tipo=t, estado=estado, actualizado_en=_ahora()) for t in tipos_archivo]
        db.add(c)
        nuevos += 1
    db.flush()
    return nuevos


# ---------------------------------------------------------------- token

def credencial_del_ruc(db: Session, ruc: str) -> tuple[str, str] | None:
    """Usuario y clave SOL de la empresa con ese RUC cuya clave se valido mas recientemente."""
    fila = (
        db.query(CredencialSol)
        .join(Empresa, Empresa.id == CredencialSol.empresa_id)
        .join(Tenant, Tenant.id == Empresa.tenant_id)
        .filter(Empresa.ruc == ruc, Empresa.activo.is_(True), Tenant.activo.is_(True),
                Empresa.clave_sol_validada_en.isnot(None))
        .order_by(Empresa.clave_sol_validada_en.desc())
        .first()
    )
    if not fila:
        return None
    return fila.usuario_sol, descifrar_clave_sol(fila.clave_cifrada, fila.dek_cifrada)


def cliente_del_ruc(db: Session, ruc: str, renovar: bool = False, intentos: int | None = None) -> ClienteCpe:
    """ClienteCpe con un token vigente (reutiliza el del proceso si no vencio). Lanza ErrorIngreso."""
    guardado = _tokens.get(ruc)
    if guardado and not renovar and guardado[1] > time.time():
        return ClienteCpe(guardado[0], intentos)
    cred = credencial_del_ruc(db, ruc)
    if not cred:
        raise ErrorIngreso("No hay una Clave SOL validada para este RUC")
    token = obtener_token(ruc, *cred)
    _tokens[ruc] = (token, time.time() + VIDA_TOKEN_SEG)
    return ClienteCpe(token, intentos)


def consulta_anterior_del_ruc(db: Session, ruc: str) -> cpe_anterior.ConsultaAnterior:
    """La consulta anterior del Menu SOL abierta para el RUC. Lanza ErrorIngreso o ErrorCpe."""
    cred = credencial_del_ruc(db, ruc)
    if not cred:
        raise ErrorIngreso("No hay una Clave SOL validada para este RUC")
    return cpe_anterior.abrir_consulta(ruc, *cred)


# ---------------------------------------------------------------- descarga

def _cdr_del_xml(contenido: bytes) -> tuple[bytes, str] | None:
    """El CDR (R-...xml) que viene dentro del ZIP del XML, en un ZIP propio."""
    try:
        with zipfile.ZipFile(io.BytesIO(contenido)) as z:
            nombres = [n for n in z.namelist() if os.path.basename(n).upper().startswith("R-")]
            if not nombres:
                return None
            base = os.path.basename(nombres[0])
            salida = io.BytesIO()
            with zipfile.ZipFile(salida, "w", zipfile.ZIP_DEFLATED) as nuevo:
                nuevo.writestr(base, z.read(nombres[0]))
            return salida.getvalue(), os.path.splitext(base)[0] + ".zip"
    except zipfile.BadZipFile:
        return None


def _guardar(c: CpeComprobante, a: CpeArchivo, contenido: bytes, nombre: str) -> None:
    referencia = f"cpe/{c.ruc}/{c.periodo}/{c.ruc_emisor}-{c.tipo}-{c.serie}-{c.numero}-{a.tipo}.zip"
    a.referencia = guardar_bytes(referencia, contenido)
    a.nombre = (nombre or os.path.basename(referencia))[:200]
    a.tamano = len(contenido)
    a.sha256 = hashlib.sha256(contenido).hexdigest()
    a.estado, a.error = "ok", None


def _fallo(obj, e: Exception) -> None:
    obj.intentos += 1
    obj.error = str(e)[:500]
    if isinstance(obj, CpeArchivo):
        obj.estado = "error"
    else:
        obj.estado_consulta = "error"


def procesar_comprobante(db: Session, cliente: ClienteCpe, c: CpeComprobante) -> bool:
    """
    Baja lo que le falte al comprobante (datos y archivos) y commitea. Deja
    pasar TokenVencido para que el llamador renueve el permiso. Devuelve True
    si algo quedo resuelto (bajado o "no existe").
    """
    clave = clave_comprobante(c.ruc_emisor, codigo_api(c.tipo, c.serie), c.serie, c.numero, c.rol)
    ahora = _ahora()
    avanzo = False
    if _descargable(c.estado_consulta, c.intentos):
        try:
            datos = cliente.comprobante(clave)
            c.datos = datos
            c.estado_sunat = str(datos.get("indEstadoCpe") or "")[:4]
            c.procedencia = str(datos.get("indProcedencia") or "")[:4]
            c.estado_consulta, c.error, c.consultado_en = "ok", None, ahora
            avanzo = True
        except (NoExiste, Antiguo) as e:
            estado = "antiguo" if isinstance(e, Antiguo) else "no_existe"
            c.estado_consulta, c.error, c.consultado_en = estado, str(e)[:500], ahora
            avanzo = True
            for a in c.archivos:
                if a.estado != "ok":
                    a.estado, a.actualizado_en = estado, ahora
        except TokenVencido:
            raise
        except ErrorCpe as e:
            _fallo(c, e)
        if c.estado_consulta != "ok":
            db.commit()
            return avanzo
    archivos = {a.tipo: a for a in c.archivos}
    cdr_del_xml = None
    for tipo in ARCHIVOS:
        a = archivos.get(tipo)
        if a is None or not _descargable(a.estado, a.intentos):
            continue
        a.actualizado_en = ahora
        try:
            if tipo == "cdr" and cdr_del_xml:
                _guardar(c, a, *cdr_del_xml)
                avanzo = True
                continue
            contenido, nombre = cliente.archivo(clave, tipo)
            _guardar(c, a, contenido, nombre)
            avanzo = True
            if tipo == "xml":
                cdr_del_xml = _cdr_del_xml(contenido)
        except (NoExiste, Antiguo) as e:
            a.estado, a.error = ("antiguo" if isinstance(e, Antiguo) else "no_existe"), str(e)[:500]
            avanzo = True
        except TokenVencido:
            raise
        except (ErrorCpe, AlmacenamientoError) as e:
            _fallo(a, e)
    db.commit()
    return avanzo


# ---------------------------------------------------------------- respaldo: consulta anterior

SIN_ARCHIVO_REPORTE = "SUNAT no entrega este archivo; hay solo el reporte de su consulta"


def se_puede_rescatar(c: CpeComprobante) -> bool:
    """La consulta anterior tiene este tipo de comprobante (facturas y notas; boletas solo las emitidas)."""
    return cpe_anterior.tipo_consulta(c.rol, c.tipo, c.serie) is not None


def rescatar(db: Session, consulta: cpe_anterior.ConsultaAnterior, c: CpeComprobante) -> bool:
    """
    Trae los datos del comprobante de la consulta anterior y guarda un HTML
    propio con ellos como su "PDF". Commitea. True si lo resolvio; si la
    consulta anterior tampoco lo tiene o falla, deja el comprobante como estaba.
    """
    try:
        detalle = consulta.reporte(c.rol, c.ruc_emisor, c.tipo, c.serie, c.numero)
    except ErrorCpe as e:
        logger.info(f"Comprobante {c.ruc_emisor}-{c.tipo}-{c.serie}-{c.numero}: la consulta anterior falló ({e})")
        return False
    if not detalle:
        return False
    nombre = f"{c.ruc_emisor}-{c.tipo}-{c.serie}-{c.numero}-reporte-sunat.html"
    contenido = cpe_anterior.html_reporte(detalle, f"{c.serie}-{c.numero}")
    try:
        referencia = guardar_bytes(f"cpe/{c.ruc}/{c.periodo}/reporte/{nombre}", contenido)
    except AlmacenamientoError as e:
        logger.warning(f"Comprobante {c.serie}-{c.numero}: no se pudo guardar el reporte ({e})")
        return False
    ahora = _ahora()
    c.datos = {"reporte_sunat": detalle, "reporte_ref": referencia, "reporte_nombre": nombre}
    c.estado_sunat = str(detalle.get("ind_estado") or "")[:4]
    c.estado_consulta, c.error, c.consultado_en = "reporte", None, ahora
    if not any(a.tipo == "pdf" for a in c.archivos):
        c.archivos.append(CpeArchivo(tipo="pdf", estado="pendiente"))
    for a in c.archivos:
        a.actualizado_en = ahora
        if a.estado == "ok":
            continue  # p. ej. un PDF que el estudio ya adjunto
        if a.tipo == "pdf":
            a.referencia, a.nombre, a.tamano = referencia, nombre, len(contenido)
            a.sha256 = hashlib.sha256(contenido).hexdigest()
            a.estado, a.error = "ok", None
        else:
            a.estado, a.error = "no_existe", SIN_ARCHIVO_REPORTE
    db.commit()
    return True


def _pendientes(db: Session, ruc: str | None = None):
    """Comprobantes con datos o archivos por bajar (no los "a_pedido")."""
    con_archivos = db.query(CpeArchivo.comprobante_id).filter(
        or_(CpeArchivo.estado == "pendiente", (CpeArchivo.estado == "error") & (CpeArchivo.intentos < MAX_INTENTOS))
    )
    q = db.query(CpeComprobante).filter(
        CpeComprobante.estado_consulta.in_(("pendiente", "error", "ok")),
        or_(
            CpeComprobante.estado_consulta == "pendiente",
            (CpeComprobante.estado_consulta == "error") & (CpeComprobante.intentos < MAX_INTENTOS),
            (CpeComprobante.estado_consulta == "ok") & CpeComprobante.id.in_(con_archivos),
        ),
    )
    if ruc:
        q = q.filter(CpeComprobante.ruc == ruc)
    return q


def procesar_ruc(db: Session, ruc: str, hasta: float) -> dict:
    """Baja lo pendiente de un RUC hasta el instante `hasta` (time.time())."""
    from app.queue_conn import redis_conn

    hechos, avances, rescatados, vistos, cliente = 0, 0, 0, set(), None
    caidos: dict[str, int] = {}  # emisor -> comprobantes que fallaron del todo en este eslabon
    anterior: list = []  # la consulta anterior, abierta solo si hace falta (False: no se pudo)

    def respaldo():
        if not anterior:
            try:
                anterior.append(consulta_anterior_del_ruc(db, ruc))
            except (ErrorIngreso, ErrorCpe) as e:
                logger.warning(f"Comprobantes de {ruc}: no se pudo abrir la consulta anterior ({e})")
                anterior.append(False)
        return anterior[0] or None

    try:
        cliente = cliente_del_ruc(db, ruc)
        while time.time() < hasta:
            # Cada comprobante una sola vez por eslabon: lo que fallo espera al siguiente.
            q = _pendientes(db, ruc)
            if vistos:
                q = q.filter(CpeComprobante.id.not_in(vistos))
            lote = q.order_by(CpeComprobante.fecha_emision.desc()).limit(20).all()
            if not lote:
                break
            for c in lote:
                if time.time() >= hasta:
                    break
                vistos.add(c.id)
                # Algunos emisores dan 500 siempre (el BCP, 05/12/2026): tras 2 fallas
                # completas, lo demas de ese emisor va directo a la consulta anterior
                # en vez de gastar 8 intentos cada uno (o espera al siguiente eslabon).
                if caidos.get(c.ruc_emisor, 0) >= 2:
                    consulta = respaldo() if se_puede_rescatar(c) else None
                    if consulta and rescatar(db, consulta, c):
                        hechos, avances, rescatados = hechos + 1, avances + 1, rescatados + 1
                        time.sleep(PAUSA_ENTRE_COMPROBANTES_SEG)
                    continue
                try:
                    avanzo = procesar_comprobante(db, cliente, c)
                except TokenVencido:
                    db.rollback()
                    cliente = cliente_del_ruc(db, ruc, renovar=True)
                    avanzo = procesar_comprobante(db, cliente, c)
                if not avanzo and c.estado_consulta == "error":
                    caidos[c.ruc_emisor] = caidos.get(c.ruc_emisor, 0) + 1
                if c.estado_consulta in ("error", "antiguo") and se_puede_rescatar(c):
                    consulta = respaldo()
                    if consulta and rescatar(db, consulta, c):
                        avanzo, rescatados = True, rescatados + 1
                hechos += 1
                avances += int(avanzo)
                time.sleep(PAUSA_ENTRE_COMPROBANTES_SEG)
    except (ErrorIngreso, TokenVencido) as e:
        db.rollback()
        logger.warning(f"Comprobantes de {ruc}: no se pudo entrar a SUNAT ({e}); se salta unas horas")
        redis_conn.set(CLAVE_PAUSA.format(ruc=ruc), "1", ex=PAUSA_SIN_INGRESO_SEG)
        return {"ruc": ruc, "hechos": hechos, "avances": avances, "error": str(e)}
    logger.info(
        f"Comprobantes de {ruc}: {hechos} procesados, {avances} resueltos, {rescatados} por la consulta anterior "
        f"({cliente.llamadas} llamadas, {cliente.fallas} fallas)"
    )
    return {"ruc": ruc, "hechos": hechos, "avances": avances, "rescatados": rescatados,
            "llamadas": cliente.llamadas, "fallas": cliente.fallas}


# ---------------------------------------------------------------- trabajos

def _rucs_con_pendientes(db: Session) -> list[str]:
    from app.queue_conn import redis_conn

    rucs = [r for (r,) in _pendientes(db).with_entities(CpeComprobante.ruc).distinct().order_by(CpeComprobante.ruc)]
    return [r for r in rucs if not redis_conn.exists(CLAVE_PAUSA.format(ruc=r))]


def procesar_pendientes() -> dict:
    """Un eslabon de la cadena: trabaja PRESUPUESTO_SEG y, si queda algo, encola el siguiente."""
    from app.queue_conn import cola_comprobantes, redis_conn

    hasta = time.time() + PRESUPUESTO_SEG
    redis_conn.set(CLAVE_CADENA, "1", ex=VIDA_CADENA_SEG)
    db = SessionLocal()
    resultados = []
    try:
        for ruc in _rucs_con_pendientes(db):
            if time.time() >= hasta:
                break
            resultados.append(procesar_ruc(db, ruc, hasta))
        # Si en todo el eslabon no se resolvio nada (SUNAT caida o solo emisores que
        # fallan siempre), la cadena para hasta la proxima madrugada.
        queda = bool(_rucs_con_pendientes(db)) and any(r.get("avances") for r in resultados)
    except Exception:
        redis_conn.delete(CLAVE_CADENA)
        raise
    finally:
        db.close()
    if queda:
        redis_conn.set(CLAVE_CADENA, "1", ex=VIDA_CADENA_SEG)
        cola_comprobantes.enqueue(procesar_pendientes, job_timeout=PRESUPUESTO_SEG + 5 * 60)
    else:
        redis_conn.delete(CLAVE_CADENA)
    return {"rucs": resultados, "sigue": queda}


def iniciar_cadena() -> bool:
    """Encola procesar_pendientes si no hay ya una cadena viva. True si la encolo."""
    from app.queue_conn import cola_comprobantes, redis_conn

    if not redis_conn.set(CLAVE_CADENA, "1", nx=True, ex=VIDA_CADENA_SEG):
        return False
    cola_comprobantes.enqueue(procesar_pendientes, job_timeout=PRESUPUESTO_SEG + 5 * 60)
    return True


def rucs_con_comprobantes(db: Session, desde_periodo: str) -> list[str]:
    """
    RUC con clave validada que tienen comprobantes del SIRE o LC desde ese periodo
    y la Liquidacion en vivo activada en algun estudio (el modulo es parte de ella).
    """
    con_liquidacion = {
        r for (r,) in db.query(Empresa.ruc)
        .join(LiquidacionEmpresa, LiquidacionEmpresa.empresa_id == Empresa.id)
        .filter(Empresa.activo.is_(True), LiquidacionEmpresa.activa.is_(True))
    }
    return sorted(con_liquidacion & {
        r for (r,) in db.query(Empresa.ruc)
        .join(Tenant, Tenant.id == Empresa.tenant_id)
        .join(LiquidacionComprobante, LiquidacionComprobante.empresa_id == Empresa.id)
        .filter(Empresa.activo.is_(True), Tenant.activo.is_(True), Empresa.clave_sol_validada_en.isnot(None),
                LiquidacionComprobante.periodo >= desde_periodo)
        .distinct()
    })


def encolar_descargas(rucs: list[str] | None = None, desde_periodo: str | None = None) -> dict:
    """Actualiza la lista de los RUC y arranca la cadena. Sin rucs: todos los de los ultimos MESES_NOCTURNO meses."""
    desde = desde_periodo or _periodo_desde(MESES_NOCTURNO)
    db = SessionLocal()
    try:
        rucs = rucs or rucs_con_comprobantes(db, desde)
        nuevos = 0
        for ruc in rucs:
            nuevos += sincronizar_lista(db, ruc, desde)
        db.commit()
        pendientes = _pendientes(db).filter(CpeComprobante.ruc.in_(rucs)).count() if rucs else 0
    finally:
        db.close()
    encolada = iniciar_cadena() if pendientes else False
    return {"rucs": len(rucs), "desde": desde, "nuevos": nuevos, "pendientes": pendientes, "cadena_encolada": encolada}


def encolar_descargas_nocturnas() -> dict:
    return encolar_descargas()


# ---------------------------------------------------------------- a pedido

def descargar_a_pedido(db: Session, comprobante: CpeComprobante) -> CpeComprobante:
    """
    Baja ya lo que le falte a un comprobante (tambien una boleta "a_pedido" y
    lo que quedo en error). Lanza ErrorIngreso si no se pudo entrar a SUNAT.
    """
    if comprobante.estado_consulta in ("a_pedido", "error"):
        comprobante.estado_consulta, comprobante.intentos = "pendiente", 0
    for a in comprobante.archivos:
        if a.estado in ("a_pedido", "error"):
            a.estado, a.intentos = "pendiente", 0
    db.commit()
    cliente = cliente_del_ruc(db, comprobante.ruc, intentos=INTENTOS_A_PEDIDO)
    try:
        procesar_comprobante(db, cliente, comprobante)
    except TokenVencido:
        db.rollback()
        cliente = cliente_del_ruc(db, comprobante.ruc, renovar=True, intentos=INTENTOS_A_PEDIDO)
        procesar_comprobante(db, cliente, comprobante)
    if comprobante.estado_consulta in ("error", "antiguo") and se_puede_rescatar(comprobante):
        try:
            rescatar(db, consulta_anterior_del_ruc(db, comprobante.ruc), comprobante)
        except (ErrorIngreso, ErrorCpe) as e:
            logger.warning(f"Comprobante {comprobante.serie}-{comprobante.numero}: sin consulta anterior ({e})")
    db.refresh(comprobante)
    return comprobante


# ---------------------------------------------------------------- pantalla (Fase 3)

ESTADOS_SUNAT = {"0": "Activo", "1": "Baja", "2": "Anulado o revertido"}

# Totales segun de donde vino el comprobante: los de OSE/PSE traen
# procedenciaMasiva y los del portal de SUNAT procedenciaIndivual (asi, sin "d").
TOTALES_OSE = (
    ("Op. gravadas", "mtoTotalValVentaGrabado"), ("Op. exoneradas", "mtoTotalValVentaExonerado"),
    ("Op. inafectas", "mtoTotalValVentaInafecto"), ("Op. gratuitas", "mtoTotalValVentaGratuito"),
    ("Exportación", "mtoTotalValVentaExportacion"), ("Descuentos", "mtoTotalDtos"),
    ("Anticipos", "mtoTotalAnticipo"), ("ISC", "mtoSumISC"), ("IGV", "mtoSumIGV"), ("ICBPER", "mtoSumICBPER"),
    ("Otros cargos", "mtoSumOtrosCargos"), ("Otros tributos", "mtoSumOtrosTributos"), ("Redondeo", "mtoRedondeo"),
)
TOTALES_PORTAL = (
    ("Op. gravadas", "mtoOpGravado"), ("Op. exoneradas", "mtoOpExonerado"), ("Op. inafectas", "mtoOpInafecto"),
    ("Descuentos", "mtoDtos"), ("Anticipos", "mtoAnticipos"), ("Valor de venta", "mtoValorVenta"),
    ("ISC", "mtoISC"), ("IGV", "mtoIGV"), ("ICBPER", "mtoICBPER"), ("Otros cargos", "mtoOtrosCargos"),
    ("Otros tributos", "mtoOtrosTributos"), ("Retención del IR", "mtoIrRetencion"),
    ("Total liquidación", "mtoTotalLiquidacion"), ("Redondeo", "mtoRedondeo"),
)


def _monto(valor) -> float | None:
    if valor in (None, ""):
        return None
    try:
        return float(str(valor).replace(",", ""))
    except ValueError:
        return None


def _texto(valor) -> str:
    return str(valor or "").strip()


def detalle_de(datos: dict | None) -> dict | None:
    """El JSON de SUNAT ordenado para la pantalla: emisor, receptor, items, totales y relacionados."""
    if not datos:
        return None
    if isinstance(datos.get("reporte_sunat"), dict):  # vino de la consulta anterior (rescatar)
        return {**datos["reporte_sunat"], "de_reporte": True}
    emisor, receptor = datos.get("datosEmisor") or {}, datos.get("datosReceptor") or {}
    bloque, campos = datos.get("procedenciaMasiva"), TOTALES_OSE
    if not isinstance(bloque, dict) or not bloque:
        bloque = datos.get("procedenciaIndivual") or datos.get("procedenciaIndividual") or {}
        campos = TOTALES_PORTAL
    totales = []
    if isinstance(bloque, dict):
        for etiqueta, campo in campos:
            monto = _monto(bloque.get(campo))
            if monto:
                totales.append({"etiqueta": etiqueta, "monto": monto})
    items = [
        {
            "cantidad": _monto(i.get("cntItems")),
            "unidad": _texto(i.get("desUnidadMedida") or i.get("codUnidadMedida")),
            "codigo": _texto(i.get("desCodigo")),
            "descripcion": _texto(i.get("desItem")),
            "valor_unitario": _monto(i.get("mtoValUnitario")),
            "descuento": _monto(i.get("mtoDesc")),
            "icbper": _monto(i.get("mtoICBPER")),
            "importe": _monto(i.get("mtoImpTotal")),
        }
        for i in (datos.get("informacionItems") or []) if isinstance(i, dict)
    ]
    relacionados = [
        {"tipo": _texto(r.get("codCpeRel")), "serie": _texto(r.get("numSerieDocRel")),
         "numero": _texto(r.get("numDocRel")), "descripcion": _texto(r.get("desCpeRel"))}
        for r in (datos.get("informacionDocumentosRelacionados") or []) if isinstance(r, dict)
    ]
    total = _monto(bloque.get("mtoImporteTotal")) if isinstance(bloque, dict) else None
    return {
        "emisor": {"ruc": _texto(emisor.get("numRuc")), "nombre": _texto(emisor.get("desRazonSocialEmis")),
                   "nombre_comercial": _texto(emisor.get("desNomComercialEmis")),
                   "direccion": _texto(emisor.get("desDirEmis"))},
        "receptor": {"tipo_doc": _texto(receptor.get("codDocIdeRecep")),
                     "numero": _texto(receptor.get("numDocIdeRecep")),
                     "nombre": _texto(receptor.get("desRazonSocialRecep"))},
        "fecha": _texto(datos.get("fecEmision")),
        "moneda": _texto(datos.get("codMoneda")),
        "estado": ESTADOS_SUNAT.get(_texto(datos.get("indEstadoCpe")), ""),
        "items": items,
        "totales": totales,
        "total": total,
        "total_letras": _texto(datos.get("desMtoTotalLetras")),
        "relacionados": relacionados,
        "observacion": _texto(datos.get("desObservacion")),
    }


def avance_del_mes(db: Session, ruc: str, periodo: str) -> dict:
    """Cuantos comprobantes del mes quedan por bajar y si la cadena esta trabajando."""
    from app.queue_conn import redis_conn

    pendientes = _pendientes(db, ruc).filter(CpeComprobante.periodo == periodo).count()
    sin_ingreso = bool(redis_conn.exists(CLAVE_PAUSA.format(ruc=ruc)))
    cadena = bool(redis_conn.exists(CLAVE_CADENA))
    return {"pendientes": pendientes, "bajando": bool(pendientes and cadena and not sin_ingreso),
            "sin_ingreso": sin_ingreso}


def pedir_lo_que_falta(db: Session, ruc: str, periodo: str) -> dict:
    """
    Boton "Bajar lo que falta": completa la lista del mes, vuelve a intentar lo
    que quedo en error (aunque ya haya agotado sus intentos) y arranca la
    cadena. Las boletas de venta siguen a pedido, una por una.
    """
    sincronizar_lista(db, ruc, periodo)
    del_mes = db.query(CpeComprobante).filter(CpeComprobante.ruc == ruc, CpeComprobante.periodo == periodo)
    for c in del_mes.filter(CpeComprobante.estado_consulta == "error"):
        c.estado_consulta, c.intentos = "pendiente", 0
    ids = del_mes.filter(CpeComprobante.estado_consulta.in_(("ok", "pendiente"))).with_entities(CpeComprobante.id)
    for a in db.query(CpeArchivo).filter(CpeArchivo.comprobante_id.in_(ids), CpeArchivo.estado == "error"):
        a.estado, a.intentos = "pendiente", 0
    db.commit()
    avance = avance_del_mes(db, ruc, periodo)
    if avance["pendientes"] and not avance["sin_ingreso"]:
        iniciar_cadena()
        avance = avance_del_mes(db, ruc, periodo)
    return avance


CARPETAS = {"RVIE": "Ventas", "RCE": "Compras"}


def zip_del_mes(db: Session, ruc: str, periodo: str, libro: str | None, destino) -> int:
    """
    Escribe en `destino` (archivo abierto en binario) un ZIP con lo ya bajado
    del mes: Ventas/ y Compras/ con el PDF, el XML y el CDR de cada comprobante
    (sacados de los ZIP de SUNAT) y un resumen.csv. Devuelve cuantos archivos puso.
    """
    q = db.query(CpeComprobante).filter(CpeComprobante.ruc == ruc, CpeComprobante.periodo == periodo)
    if libro:
        q = q.filter(CpeComprobante.libro == libro)
    filas = q.order_by(CpeComprobante.libro, CpeComprobante.fecha_emision, CpeComprobante.serie,
                       CpeComprobante.numero).all()
    puestos: dict[str, str] = {}  # ruta -> sha256
    resumen = ["Libro;Fecha;Tipo;Serie;Numero;RUC emisor;Contraparte;Nombre;Moneda;Total;PDF;XML;CDR"]

    def poner(z, ruta: str, contenido: bytes):
        firma = hashlib.sha256(contenido).hexdigest()
        base, ext = os.path.splitext(ruta)
        n = 1
        while ruta in puestos:
            if puestos[ruta] == firma:
                return  # el CDR viene en el ZIP del XML y en el suyo
            n += 1
            ruta = f"{base} ({n}){ext}"
        puestos[ruta] = firma
        z.writestr(ruta, contenido)

    with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as z:
        for c in filas:
            carpeta = CARPETAS.get(c.libro, c.libro)
            estados = {a.tipo: ("reporte" if es_reporte(a) and a.estado == "ok" else a.estado) for a in c.archivos}
            for a in c.archivos:
                if a.estado != "ok" or not a.referencia:
                    continue
                try:
                    contenido = leer_documento(a.referencia)
                except AlmacenamientoError:
                    estados[a.tipo] = "error"
                    continue
                try:
                    with zipfile.ZipFile(io.BytesIO(contenido)) as interno:
                        for nombre in interno.namelist():
                            if not nombre.endswith("/"):
                                poner(z, f"{carpeta}/{os.path.basename(nombre)}", interno.read(nombre))
                except zipfile.BadZipFile:
                    poner(z, f"{carpeta}/{os.path.basename(a.nombre or a.referencia)}", contenido)
            fecha = c.fecha_emision.strftime("%d/%m/%Y") if c.fecha_emision else ""
            nombre = (c.nombre_contraparte or "").replace(";", ",")
            resumen.append(";".join([
                carpeta, fecha, c.tipo, c.serie, c.numero, c.ruc_emisor, c.doc_contraparte, nombre, c.moneda,
                f"{float(c.total or 0):.2f}", *(estados.get(t, "") for t in ARCHIVOS),
            ]))
        archivos = len(puestos)
        if archivos:
            z.writestr("resumen.csv", ("﻿" + "\r\n".join(resumen) + "\r\n").encode("utf-8"))
    return archivos


def archivo_suelto(contenido: bytes, tipo: str) -> tuple[bytes, str] | None:
    """El PDF, el XML o el CDR que viene dentro del ZIP de SUNAT: (contenido, nombre)."""
    try:
        with zipfile.ZipFile(io.BytesIO(contenido)) as z:
            nombres = [n for n in z.namelist() if not n.endswith("/")]
            es_cdr = [n for n in nombres if os.path.basename(n).upper().startswith("R-")]
            if tipo == "cdr":
                elegidos = es_cdr
            elif tipo == "xml":
                elegidos = [n for n in nombres if n.lower().endswith(".xml") and n not in es_cdr]
            else:
                elegidos = [n for n in nombres if n.lower().endswith(".pdf")]
            if not elegidos:
                return None
            return z.read(elegidos[0]), os.path.basename(elegidos[0])
    except zipfile.BadZipFile:
        return None


def resumen_por_ruc(db: Session, rucs: list[str], periodo: str) -> dict[str, dict]:
    """
    Panel del modulo Comprobantes: por RUC, cuantos comprobantes del mes hay y
    en que situacion (las mismas de la pantalla): listos, por_bajar, a_pedido,
    sin_sunat y sin_sustento (manuales sin PDF adjunto). Solo lee.
    """
    if not rucs:
        return {}
    vacio = {"total": 0, "listos": 0, "por_bajar": 0, "a_pedido": 0, "sin_sunat": 0, "sin_sustento": 0}
    resultado = {r: dict(vacio) for r in rucs}
    del_mes = db.query(CpeComprobante).filter(CpeComprobante.ruc.in_(rucs), CpeComprobante.periodo == periodo)
    incompletos = dict(
        del_mes.filter(
            CpeComprobante.estado_consulta == "ok",
            CpeComprobante.id.in_(
                db.query(CpeArchivo.comprobante_id).filter(CpeArchivo.estado.in_(("pendiente", "error")))
            ),
        )
        .with_entities(CpeComprobante.ruc, func.count(CpeComprobante.id))
        .group_by(CpeComprobante.ruc)
        .all()
    )
    for ruc, estado, n in (
        del_mes.with_entities(CpeComprobante.ruc, CpeComprobante.estado_consulta, func.count(CpeComprobante.id))
        .group_by(CpeComprobante.ruc, CpeComprobante.estado_consulta)
        .all()
    ):
        fila = resultado[ruc]
        fila["total"] += n
        if estado == "a_pedido":
            fila["a_pedido"] += n
        elif estado == "manual":
            fila["sin_sustento"] += n
        elif estado in ("no_existe", "antiguo"):
            fila["sin_sunat"] += n
        elif estado in ("ok", "reporte"):
            fila["listos"] += n
        else:
            fila["por_bajar"] += n
    for ruc, n in incompletos.items():
        resultado[ruc]["listos"] -= n
        resultado[ruc]["por_bajar"] += n
    con_adjunto = dict(
        del_mes.filter(
            CpeComprobante.estado_consulta == "manual",
            CpeComprobante.id.in_(
                db.query(CpeArchivo.comprobante_id).filter(CpeArchivo.tipo == "pdf", CpeArchivo.estado == "ok")
            ),
        )
        .with_entities(CpeComprobante.ruc, func.count(CpeComprobante.id))
        .group_by(CpeComprobante.ruc)
        .all()
    )
    for ruc, n in con_adjunto.items():
        resultado[ruc]["sin_sustento"] -= n
        resultado[ruc]["listos"] += n
    return resultado


# ---------------------------------------------------------------- sustento manual

TIPOS_ADJUNTO = {b"%PDF": ".pdf", b"\xff\xd8\xff": ".jpg", b"\x89PNG": ".png"}
MAX_ADJUNTO = 10 * 1024 * 1024


class AdjuntoInvalido(ValueError):
    pass


def es_adjunto(a: CpeArchivo) -> bool:
    """El archivo lo subio el estudio (no vino de SUNAT)."""
    return bool(a.referencia and "/manual/" in a.referencia)


def es_reporte(a: CpeArchivo) -> bool:
    """El "PDF" es el reporte armado con la consulta anterior de SUNAT (rescatar), no el original."""
    return bool(a.referencia and "/reporte/" in a.referencia)


def puede_adjuntar(c: CpeComprobante) -> bool:
    """
    Se adjunta el sustento cuando SUNAT no lo da: manuales, "no existe" o
    antiguos, los que solo tienen el reporte de SUNAT, o para cambiar un adjunto.
    """
    pdf = next((a for a in c.archivos if a.tipo == "pdf"), None)
    if pdf is not None and pdf.estado == "ok":
        return es_adjunto(pdf) or es_reporte(pdf)
    return c.estado_consulta in ("manual", "no_existe", "antiguo") or (pdf is not None and pdf.estado in ("no_existe", "antiguo"))


def guardar_adjunto(db: Session, c: CpeComprobante, contenido: bytes) -> CpeArchivo:
    """Guarda el PDF (o la imagen) que sustenta el comprobante como su archivo "pdf" y commitea."""
    if not puede_adjuntar(c):
        raise AdjuntoInvalido("Este comprobante ya tiene el PDF que entrega SUNAT.")
    if not contenido:
        raise AdjuntoInvalido("El archivo está vacío.")
    if len(contenido) > MAX_ADJUNTO:
        raise AdjuntoInvalido("El archivo pasa de 10 MB.")
    ext = next((e for firma, e in TIPOS_ADJUNTO.items() if contenido.startswith(firma)), None)
    if not ext:
        raise AdjuntoInvalido("Solo se aceptan PDF, JPG o PNG.")
    pdf = next((a for a in c.archivos if a.tipo == "pdf"), None)
    if pdf is None:
        pdf = CpeArchivo(tipo="pdf", estado="manual")
        c.archivos.append(pdf)
    base = f"{c.ruc_emisor or c.doc_contraparte or 'sin-doc'}-{c.tipo}-{c.serie}-{c.numero}"
    pdf.referencia = guardar_bytes(f"cpe/{c.ruc}/{c.periodo}/manual/{base}{ext}", contenido)
    pdf.nombre = f"{base}{ext}"[:200]
    pdf.tamano = len(contenido)
    pdf.sha256 = hashlib.sha256(contenido).hexdigest()
    pdf.estado, pdf.error, pdf.intentos, pdf.actualizado_en = "ok", None, 0, _ahora()
    db.commit()
    return pdf


def quitar_adjunto(db: Session, c: CpeComprobante) -> None:
    """Quita el sustento adjuntado (el archivo queda en el disco; deja de mostrarse)."""
    pdf = next((a for a in c.archivos if a.tipo == "pdf"), None)
    if pdf is None or not es_adjunto(pdf):
        raise AdjuntoInvalido("Este comprobante no tiene un PDF adjuntado por el estudio.")
    datos = c.datos or {}
    if c.estado_consulta == "reporte" and datos.get("reporte_ref"):
        # Vuelve el reporte de SUNAT que estaba antes del adjunto.
        pdf.referencia, pdf.nombre, pdf.estado = datos["reporte_ref"], datos.get("reporte_nombre"), "ok"
        pdf.tamano = pdf.sha256 = None
    else:
        vuelve = c.estado_consulta if c.estado_consulta in ("manual", "no_existe", "antiguo") else "no_existe"
        pdf.estado, pdf.referencia, pdf.nombre, pdf.tamano, pdf.sha256 = vuelve, None, None, None, None
    pdf.actualizado_en = _ahora()
    db.commit()
