"""
Lector de comprobantes de pago (Fase 2 del modulo Comprobantes de pago, ver
PLAN_COMPROBANTES_DE_PAGO.md). Todo se guarda por RUC (CpeComprobante,
CpeArchivo): la misma empresa en dos estudios se baja una sola vez.

  1. sincronizar_lista: que comprobantes existen. La API no lista por fechas,
     asi que la lista sale de lo ya leido del SIRE y de las liquidaciones de
     compra (LiquidacionComprobante). Boletas de venta (y sus notas), segun el
     mes (_repartir_boletas): con pocas (UMBRAL_BOLETAS_NOCHE) se bajan una por
     una como lo demas; con muchas, las boletas llegan por pedido masivo
     (procesar_masivo: un ZIP con todos sus XML) y sus notas, PDF y CDR quedan
     "a_pedido" (se bajan cuando alguien los pide).
  2. procesar_comprobante: datos completos (JSON con items) y archivos PDF,
     XML y CDR con app/cpe_sunat.py. El ZIP del XML casi siempre trae el CDR
     (R-...xml): se saca de ahi y se ahorra la llamada.
  3. Trabajos: una sola "cadena" en la cola "comprobantes" (los workers la
     atienden despues de la de consultas, asi los robots tienen prioridad).
     Cada eslabon trabaja hasta PRESUPUESTO_SEG y se vuelve a encolar si
     queda algo. La programa el scheduler cada madrugada
     (encolar_descargas_nocturnas): la lista cubre MESES_HISTORIA meses y la
     cadena baja primero los ultimos MESES_NOCTURNO de todos los RUC y despues
     el historico, que cede el paso en las VENTANAS_ROBOTS_UTC.
  4. descargar_a_pedido: un comprobante en el momento (desde la pantalla).
  5. rescatar: si la API no lo entrega (500 siempre, como las facturas del BCP,
     o "antiguo"), los datos salen de la consulta anterior del Menu SOL
     (app/cpe_anterior.py): estado "reporte", con un reporte propio en lugar del
     PDF (HTML pasado a PDF con Chromium, app/html_pdf.py, para imprimirlo).
     Un emisor que falla asi queda marcado 24 h (CLAVE_CAIDO) para no gastar
     reintentos en el en cada vuelta. El reporte es provisional: se vuelve a
     pedir a la API con esperas crecientes (reintentar_reporte) mientras SUNAT
     lo entregue (12 meses); un emisor cuyos reportes fallan siempre queda
     "sin archivos" y se prueba uno solo por semana.
  6. revisar bajas: lo bajado en sus primeros DIAS_REVISION_BAJA dias se vuelve
     a consultar una vez (solo sus datos) por si el emisor lo dio de baja despues.
Solo consultas en SUNAT, salvo los pedidos masivos (una solicitud de consulta
visible en "Descarga de Resultados" del Menu SOL).
"""
import hashlib
import io
import logging
import os
import re
import time
import zipfile
from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.almacenamiento import AlmacenamientoError, guardar_bytes, leer_documento
from app.comprobantes_vigentes import FUENTE_LC
from app import cpe_anterior, cpe_xml, html_pdf
from app.cpe_sunat import (
    PEDIDO_LISTO, VIDA_TOKEN_SEG, Antiguo, ClienteCpe, ErrorCpe, ErrorIngreso, NoExiste, TokenVencido,
    clave_comprobante, codigo_api, obtener_token,
)
from app.database import SessionLocal
from app.hora_peru import hoy_peru
from app.models import CpeArchivo, CpeComprobante, CredencialSol, Empresa, LiquidacionComprobante, LiquidacionEmpresa, Tenant
from app.moneda import extranjera, importe_en_moneda, tipo_cambio_sire
from app.security import descifrar_clave_sol

logger = logging.getLogger("app.cpe")

# Tipos (tabla 10 del SIRE) que la Nueva Consulta entrega: factura, boleta,
# liquidacion de compra, notas de credito y debito.
TIPOS = ("01", "03", "04", "07", "08")
ARCHIVOS = ("pdf", "xml", "cdr")
# Un archivo o comprobante que fallo se vuelve a intentar hasta esto (en
# distintos eslabones o madrugadas); despues queda en "error".
MAX_INTENTOS = 5
# Meses recientes: se bajan primero, de todos los RUC, y a cualquier hora.
MESES_NOCTURNO = 2
# Historia: el mes en curso y los 12 anteriores (los que muestra la pantalla). Se baja
# despues de lo reciente y fuera de las VENTANAS_ROBOTS_UTC.
MESES_HISTORIA = 13
# Horas (UTC, en minutos del dia) en que trabajan los robots: chequeo del buzon
# (02:15 y 11:00) y Liquidacion en vivo (06:30). Ahi la cadena no baja historia, para
# no quitarles un worker; lo reciente y "Bajar lo que falta" si.
VENTANAS_ROBOTS_UTC = ((2 * 60, 5 * 60), (6 * 60 + 15, 9 * 60 + 30), (10 * 60 + 45, 13 * 60 + 30))
PRESUPUESTO_SEG = 10 * 60
PAUSA_ENTRE_COMPROBANTES_SEG = 0.3
# A pedido (desde la pantalla) se reintenta menos, para responder en segundos.
INTENTOS_A_PEDIDO = 5
CLAVE_CADENA = "cpe:cadena"
CLAVE_TRABAJANDO = "cpe:trabajando"  # RUC que la cadena esta bajando ahora (para el panel)
CLAVE_PAUSA = "cpe:pausa:{ruc}"  # RUC que no pudo entrar: se salta unas horas
PAUSA_SIN_INGRESO_SEG = 6 * 60 * 60
# La cadena puede esperar en la cola detras de los robots: su marca dura horas
# y cada eslabon la renueva. Si un worker muere, vence sola.
VIDA_CADENA_SEG = 3 * 60 * 60
# "Bajar lo que falta" pone su RUC primero en la cola de la cadena.
CLAVE_PRIORIDAD = "cpe:prioridad"
VIDA_PRIORIDAD_SEG = 3 * 60 * 60
# Emisor que la API no responde nunca (el BCP): 24 h directo a la consulta anterior.
# Solo se marca si la API si entrego algo en la ultima hora (no es SUNAT entera caida).
CLAVE_CAIDO = "cpe:caido:{emisor}"
VIDA_CAIDO_SEG = 24 * 60 * 60
CLAVE_API_OK = "cpe:api_ok"
# Boletas de venta: un mes con hasta esto se baja una por una; con mas, por pedido masivo.
# (07/12/2026: 6 de 50 RUC pasan de 100 al mes; QORI HOME tuvo 4.838 en 12/2025.)
UMBRAL_BOLETAS_NOCHE = 50
MESES_MASIVO = 6  # SUNAT da pedidos masivos solo de los ultimos 6 meses (cntMesesMasivos)
CLAVE_MASIVOS = "cpe:masivos"  # "ruc:periodo" con boletas por pedir en masivo
CLAVE_PEDIDO = "cpe:pedido:{ruc}:{periodo}"  # numero del pedido masivo en curso
VIDA_PEDIDO_SEG = 2 * 24 * 60 * 60
CLAVE_PEDIDOS_HOY = "cpe:pedidos_hoy:{ruc}"  # tope de pedidos creados por RUC al dia
MAX_PEDIDOS_DIA = 6
CLAVE_SIN_MAS = "cpe:masivo_sin_mas:{ruc}:{periodo}"  # SUNAT no tenia esas boletas: no repetir unos dias
ESPERA_PEDIDO_SEG = 60  # SUNAT suele tenerlo listo en segundos: se espera un poco en el mismo eslabon
# Una factura se puede dar de baja hasta 7 dias despues: lo bajado antes se revisa una vez.
DIAS_REVISION_BAJA = 10
# Reportes (rescatar): la API puede entregarlos despues (10/12/2026: 1.391 de 1.516 reportes
# nunca se habian pedido a la API por la marca de 24 h de su emisor). Se vuelven a pedir con
# estas esperas (dias; despues, la ultima) mientras el comprobante no pase de
# EDAD_MAXIMA_REINTENTO_DIAS: la API entrega 12 meses (codError 112 "antiguo" despues).
ESPERAS_REINTENTO_DIAS = (1, 3, 7, 14, 30)
EDAD_MAXIMA_REINTENTO_DIAS = 335
REINTENTOS_POR_RUC = 300  # por eslabon
FALLAS_SEGUIDAS_SUNAT = 10  # reintentos seguidos que fallan en un RUC: SUNAT anda mal, se sigue otro dia
# Emisor cuyos reportes fallan FALLAS_SIN_ARCHIVOS veces seguidas con la API respondiendo a
# otros (el BCP): "SUNAT no entrega sus archivos". Sus reportes no se piden uno por uno; pasada
# la espera se prueba uno solo (el primero que toque) y, si sale, vuelven todos.
FALLAS_SIN_ARCHIVOS = 3
CLAVE_FALLAS_EMISOR = "cpe:reintento_fallas:{emisor}"
VIDA_FALLAS_EMISOR_SEG = 90 * 24 * 60 * 60
CLAVE_SIN_ARCHIVOS = "cpe:sin_archivos:{emisor}"
ESPERA_SIN_ARCHIVOS_SEG = 7 * 24 * 60 * 60

_tokens: dict[str, tuple[str, float]] = {}  # ruc -> (token, vence); solo en memoria


def _ahora() -> datetime:
    return datetime.now(timezone.utc)


def _numero(numero: str) -> str:
    n = (numero or "").strip()
    return str(int(n)) if n.isdigit() else n.upper()


def clave_cpe(ruc: str, fila) -> tuple[tuple[str, str, str, str], bool]:
    """
    Con que CpeComprobante del RUC se une una fila del SIRE (LiquidacionComprobante):
    ((ruc_emisor, tipo, serie, numero sin ceros), si SUNAT lo entrega como electronico).
    La usan sincronizar_lista y el modulo SIRE (app/registro_sire.py).
    """
    tipo = (fila.tipo_comprobante or "").strip() or "00"
    serie, numero = (fila.serie or "").strip().upper() or "-", _numero(fila.numero)
    doc = (fila.doc_contraparte or "").strip()
    electronico = tipo in TIPOS
    if fila.libro == "RVIE" or tipo == "04":  # la liquidacion de compra la emite el comprador
        emisor = ruc
    elif len(doc) == 11 and doc.isdigit():
        emisor = doc
    else:
        emisor, electronico = doc[:11], False  # sin RUC no hay comprobante electronico que consultar
    return (emisor, tipo, serie, numero), electronico


def _es_de_boleta(tipo: str, serie: str) -> bool:
    return tipo == "03" or (tipo in ("07", "08") and serie.upper().startswith(("B", "EB")))


def _periodo_desde(meses: int, hoy: date | None = None) -> str:
    hoy = hoy or hoy_peru()
    a, m = hoy.year, hoy.month - (meses - 1)
    while m < 1:
        a, m = a - 1, m + 12
    return f"{a}-{m:02d}"


def segundos_para_salir_de_ventana(ahora: datetime | None = None) -> int:
    """0 fuera de las VENTANAS_ROBOTS_UTC; dentro, los segundos que faltan para que termine."""
    ahora = (ahora or _ahora()).astimezone(timezone.utc)
    minuto = ahora.hour * 60 + ahora.minute
    for inicio, fin in VENTANAS_ROBOTS_UTC:
        if inicio <= minuto < fin:
            return (fin - minuto) * 60 - ahora.second
    return 0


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
    # Los de antes, en moneda extranjera y sin tipo de cambio: se completa con el del SIRE (app/moneda.py).
    sin_tc = {
        (c.ruc_emisor, c.tipo, c.serie, c.numero): c
        for c in db.query(CpeComprobante).filter(
            CpeComprobante.ruc == ruc, CpeComprobante.moneda != "PEN", CpeComprobante.tipo_cambio.is_(None),
            CpeComprobante.origen != "lc",
        )
    }
    nuevos = 0
    for f in q.all():
        clave, electronico = clave_cpe(ruc, f)
        emisor, tipo, serie, numero = clave
        doc = (f.doc_contraparte or "").strip()
        if clave in sin_tc and f.fuente != FUENTE_LC:
            tc = tipo_cambio_sire(f.datos)
            if tc:
                sin_tc.pop(clave).tipo_cambio = tc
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
            tipo_cambio=tipo_cambio_sire(f.datos) if extranjera(f.moneda) and f.fuente != FUENTE_LC else None,
            datos={}, estado_consulta=estado,
        )
        tipos_archivo = ("pdf",) if estado == "manual" else ARCHIVOS
        c.archivos = [CpeArchivo(tipo=t, estado=estado, actualizado_en=_ahora()) for t in tipos_archivo]
        db.add(c)
        nuevos += 1
    db.flush()
    _repartir_boletas(db, ruc, desde_periodo)
    return nuevos


def _a_pendiente(c: CpeComprobante) -> None:
    c.estado_consulta, c.intentos = "pendiente", 0
    for a in c.archivos:
        if a.estado == "a_pedido":
            a.estado, a.intentos = "pendiente", 0


def _repartir_boletas(db: Session, ruc: str, desde_periodo: str | None = None) -> list[str]:
    """
    Boletas de venta (y sus notas) que estan "a_pedido": en los meses con pocas
    boletas pasan a "pendiente" y se bajan una por una de noche; en los demas
    las boletas quedan para el pedido masivo y sus notas a pedido. No commitea.
    Devuelve los periodos que van por pedido masivo.
    """
    q = db.query(CpeComprobante).filter(
        CpeComprobante.ruc == ruc, CpeComprobante.libro == "RVIE", CpeComprobante.estado_consulta == "a_pedido")
    if desde_periodo:
        q = q.filter(CpeComprobante.periodo >= desde_periodo)
    por_mes: dict[str, list[CpeComprobante]] = defaultdict(list)
    for c in q:
        por_mes[c.periodo].append(c)
    masivos = []
    for periodo, filas in sorted(por_mes.items()):
        boletas = db.query(func.count(CpeComprobante.id)).filter(
            CpeComprobante.ruc == ruc, CpeComprobante.periodo == periodo, CpeComprobante.libro == "RVIE",
            CpeComprobante.tipo == "03").scalar()
        if boletas <= UMBRAL_BOLETAS_NOCHE:
            for c in filas:
                _a_pendiente(c)
        elif any(c.tipo == "03" for c in filas):
            masivos.append(periodo)
    db.flush()
    return masivos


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


# indEstadoCpe de SUNAT: "0" activo, "1" de baja, "2" anulado o revertido.
ANULADOS = ("1", "2")
SIN_ARCHIVO_ANULADO = "Comprobante de baja o anulado en SUNAT: no se baja para no confundir el análisis"


def es_anulado(c: CpeComprobante) -> bool:
    """El comprobante esta de baja o anulado en SUNAT: sus archivos no se bajan ni van al ZIP."""
    return (c.estado_sunat or "") in ANULADOS


def _marcar_anulado(c: CpeComprobante, ahora: datetime) -> bool:
    """Deja como "anulado" los archivos aun no bajados. True si cambio alguno."""
    cambio = False
    for a in c.archivos:
        if a.estado != "ok" and a.estado != "anulado":
            a.estado, a.error, a.actualizado_en = "anulado", SIN_ARCHIVO_ANULADO, ahora
            cambio = True
    return cambio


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
    if es_anulado(c):
        avanzo = _marcar_anulado(c, ahora) or avanzo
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
    nombre, contenido = _reporte_en_pdf(
        f"{c.ruc_emisor}-{c.tipo}-{c.serie}-{c.numero}-reporte-sunat.html",
        cpe_anterior.html_reporte(detalle, f"{c.serie}-{c.numero}"),
    )
    try:
        referencia = guardar_bytes(f"cpe/{c.ruc}/{c.periodo}/reporte/{nombre}", contenido)
    except AlmacenamientoError as e:
        logger.warning(f"Comprobante {c.serie}-{c.numero}: no se pudo guardar el reporte ({e})")
        return False
    ahora = _ahora()
    era_antiguo = c.estado_consulta == "antiguo"
    c.datos = {"reporte_sunat": detalle, "reporte_ref": referencia, "reporte_nombre": nombre}
    c.estado_sunat = str(detalle.get("ind_estado") or "")[:4]
    c.estado_consulta, c.error, c.consultado_en = "reporte", None, ahora
    # Provisional: se vuelve a pedir a la API (reintentar_reporte), salvo lo que ya es antiguo para ella.
    c.reintentos_reporte = 0
    c.reintentar_en = None if era_antiguo else proximo_reintento(c, ahora)
    if not any(a.tipo == "pdf" for a in c.archivos):
        c.archivos.append(CpeArchivo(tipo="pdf", estado="pendiente"))
    for a in c.archivos:
        a.actualizado_en = ahora
        if a.estado == "ok":
            continue  # p. ej. un PDF que el estudio ya adjunto
        if a.tipo == "pdf":  # el reporte muestra el estado en SUNAT: sirve tambien si esta anulado
            a.referencia, a.nombre, a.tamano = referencia, nombre, len(contenido)
            a.sha256 = hashlib.sha256(contenido).hexdigest()
            a.estado, a.error = "ok", None
        elif es_anulado(c):
            a.estado, a.error = "anulado", SIN_ARCHIVO_ANULADO
        else:
            a.estado, a.error = "no_existe", SIN_ARCHIVO_REPORTE
    db.commit()
    return True


def proximo_reintento(c: CpeComprobante, ahora: datetime) -> datetime | None:
    """
    Cuando volver a pedir a la API un comprobante que quedo con el reporte, tras
    c.reintentos_reporte intentos. None: ya no (la API no entrega lo de mas de 12 meses).
    """
    n = c.reintentos_reporte or 0
    espera = ESPERAS_REINTENTO_DIAS[min(n, len(ESPERAS_REINTENTO_DIAS) - 1)]
    cuando = ahora + timedelta(days=espera)
    emision = c.fecha_emision or date(int(c.periodo[:4]), int(c.periodo[5:7]), 1)
    if cuando.date() > emision + timedelta(days=EDAD_MAXIMA_REINTENTO_DIAS):
        return None
    return cuando


def emisor_sin_archivos(emisor: str) -> bool:
    from app.queue_conn import redis_conn

    return bool(redis_conn.exists(CLAVE_SIN_ARCHIVOS.format(emisor=emisor)))


def _emisores_sin_archivos() -> set[str]:
    from app.queue_conn import redis_conn

    prefijo = CLAVE_SIN_ARCHIVOS.format(emisor="")
    return {_texto_redis(k)[len(prefijo):] for k in redis_conn.scan_iter(match=prefijo + "*")}


def _reintento_fallo(emisor: str, api_anda: bool) -> None:
    """Una falla mas de los reportes del emisor; con FALLAS_SIN_ARCHIVOS seguidas queda "sin archivos"."""
    from app.queue_conn import redis_conn

    if not api_anda:  # SUNAT entera no responde: no es culpa del emisor
        return
    clave = CLAVE_FALLAS_EMISOR.format(emisor=emisor)
    fallas = redis_conn.incr(clave)
    redis_conn.expire(clave, VIDA_FALLAS_EMISOR_SEG)
    if fallas >= FALLAS_SIN_ARCHIVOS:
        if not emisor_sin_archivos(emisor):
            logger.info(f"Emisor {emisor}: SUNAT no entrega sus archivos ({fallas} reintentos seguidos fallaron); "
                        f"se prueba uno por semana")
        redis_conn.set(CLAVE_SIN_ARCHIVOS.format(emisor=emisor), "1", ex=ESPERA_SIN_ARCHIVOS_SEG)


def _reintento_salio(emisor: str) -> None:
    from app.queue_conn import redis_conn

    redis_conn.delete(CLAVE_FALLAS_EMISOR.format(emisor=emisor), CLAVE_SIN_ARCHIVOS.format(emisor=emisor))
    redis_conn.set(CLAVE_API_OK, "1", ex=60 * 60)


def _reportes_por_reintentar(db: Session, ruc: str | None = None, ahora: datetime | None = None):
    """Reportes cuyo reintento ya toco, sin los de emisores "sin archivos" (esperan su prueba semanal)."""
    q = db.query(CpeComprobante).filter(
        CpeComprobante.estado_consulta == "reporte", CpeComprobante.reintentar_en.isnot(None),
        CpeComprobante.reintentar_en <= (ahora or _ahora()),
    )
    sin_archivos = _emisores_sin_archivos()
    if sin_archivos:
        q = q.filter(CpeComprobante.ruc_emisor.not_in(sin_archivos))
    if ruc:
        q = q.filter(CpeComprobante.ruc == ruc)
    return q


def reintentar_reporte(db: Session, cliente: ClienteCpe, c: CpeComprobante, api_anda: bool = True) -> bool:
    """
    Vuelve a pedir a la API un comprobante que solo tiene el reporte de SUNAT y
    commitea. Si sale, queda "ok" con sus datos (el reporte se guarda como
    constancia en datos), su PDF real si SUNAT lo da (si no, sigue el reporte) y
    el XML y el CDR por bajar en la cadena. Si no, se programa el siguiente
    intento (o ninguno, si ya es antiguo para la API). Deja pasar TokenVencido.
    True si se resolvio.
    """
    clave = clave_comprobante(c.ruc_emisor, codigo_api(c.tipo, c.serie), c.serie, c.numero, c.rol)
    ahora = _ahora()
    try:
        datos = cliente.comprobante(clave)
    except TokenVencido:
        raise
    except Antiguo:
        c.reintentar_en = None
        db.commit()
        return False
    except ErrorCpe as e:  # sin respuesta o "no existe" (la consulta anterior si lo tenia): otro dia
        logger.info(f"Comprobante {c.ruc_emisor}-{c.tipo}-{c.serie}-{c.numero}: la API sigue sin entregarlo ({e})")
        c.reintentos_reporte = (c.reintentos_reporte or 0) + 1
        c.reintentar_en = proximo_reintento(c, ahora)
        db.commit()
        _reintento_fallo(c.ruc_emisor, api_anda)
        return False
    constancia = {k: v for k, v in (c.datos or {}).items() if k.startswith("reporte_")}
    c.datos = {**datos, **constancia}
    c.estado_sunat = str(datos.get("indEstadoCpe") or "")[:4]
    c.procedencia = str(datos.get("indProcedencia") or "")[:4]
    c.estado_consulta, c.error, c.consultado_en, c.reintentar_en = "ok", None, ahora, None
    c.reintentos_reporte = (c.reintentos_reporte or 0) + 1
    _reintento_salio(c.ruc_emisor)
    logger.info(f"Comprobante {c.ruc_emisor}-{c.tipo}-{c.serie}-{c.numero}: la API ya lo entrega (era solo reporte)")
    archivos = {a.tipo: a for a in c.archivos}
    for tipo in ARCHIVOS:
        if tipo not in archivos:
            archivos[tipo] = CpeArchivo(tipo=tipo, estado="pendiente")
            c.archivos.append(archivos[tipo])
    if es_anulado(c):
        _marcar_anulado(c, ahora)
        db.commit()
        return True
    for tipo in ("xml", "cdr"):  # los que rescatar dejo "no existe": ahora los baja la cadena
        a = archivos[tipo]
        if a.estado != "ok":
            a.estado, a.intentos, a.error, a.actualizado_en = "pendiente", 0, None, ahora
    pdf = archivos["pdf"]
    if pdf.estado != "ok" or es_reporte(pdf):  # no se toca un PDF que adjunto el estudio
        try:
            contenido, nombre = cliente.archivo(clave, "pdf")
            _guardar(c, pdf, contenido, nombre)
            pdf.actualizado_en = ahora
        except TokenVencido:
            raise
        except (ErrorCpe, AlmacenamientoError) as e:  # queda el reporte (o se pide en la cadena)
            logger.info(f"Comprobante {c.serie}-{c.numero}: su PDF todavia no ({e})")
            if pdf.estado != "ok":
                pdf.estado, pdf.intentos, pdf.error = "pendiente", 0, None
    db.commit()
    return True


def _reporte_en_pdf(nombre_html: str, html: bytes) -> tuple[str, bytes]:
    """El reporte en PDF para poder imprimirlo; si Chromium falla, queda el HTML (y se convierte despues)."""
    pdf = html_pdf.html_a_pdf(html)
    if pdf is None:
        return nombre_html, html
    return nombre_html[: -len(".html")] + ".pdf", pdf


def convertir_reportes_html(db: Session, hasta: float, limite: int = 200) -> int:
    """
    Pasa a PDF los reportes que quedaron en HTML (los de antes del 07/12/2026 o
    si Chromium fallo). Si uno no se puede convertir, para: se intenta en el
    proximo eslabon. Devuelve cuantos convirtio.
    """
    pdfs = (
        db.query(CpeArchivo)
        .filter(CpeArchivo.tipo == "pdf", CpeArchivo.estado == "ok",
                CpeArchivo.referencia.like("%/reporte/%"), CpeArchivo.referencia.like("%.html"))
        .limit(limite)
        .all()
    )
    hechos = 0
    for a in pdfs:
        if time.time() >= hasta:
            break
        c = a.comprobante
        try:
            html = leer_documento(a.referencia)
        except AlmacenamientoError as e:
            logger.warning(f"Reporte {a.referencia}: no se pudo leer para pasarlo a PDF ({e})")
            continue
        nombre, pdf = _reporte_en_pdf(os.path.basename(a.referencia), html)
        if not nombre.endswith(".pdf"):
            break
        try:
            referencia = guardar_bytes(f"cpe/{c.ruc}/{c.periodo}/reporte/{nombre}", pdf)
        except AlmacenamientoError as e:
            logger.warning(f"Reporte {nombre}: no se pudo guardar el PDF ({e})")
            break
        a.referencia, a.nombre, a.tamano = referencia, nombre, len(pdf)
        a.sha256 = hashlib.sha256(pdf).hexdigest()
        if c.datos and c.datos.get("reporte_ref", "").endswith(".html"):
            c.datos = {**c.datos, "reporte_ref": referencia, "reporte_nombre": nombre}
        db.commit()
        hechos += 1
    if hechos:
        logger.info(f"Reportes de SUNAT pasados a PDF: {hechos}")
    return hechos


def _pendientes(db: Session, ruc: str | None = None, desde: str | None = None):
    """Comprobantes con datos o archivos por bajar (no los "a_pedido"), desde ese periodo si se da."""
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
    if desde:
        q = q.filter(CpeComprobante.periodo >= desde)
    return q


def procesar_ruc(db: Session, ruc: str, hasta: float, desde: str | None = None) -> dict:
    """Baja lo pendiente de un RUC (desde ese periodo, si se da) hasta el instante `hasta` (time.time())."""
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

    def caido(emisor: str) -> bool:
        # Un emisor "sin archivos" (sus reportes nunca salen por la API) tambien va directo al reporte.
        return (caidos.get(emisor, 0) >= 2 or bool(redis_conn.exists(CLAVE_CAIDO.format(emisor=emisor)))
                or emisor_sin_archivos(emisor))

    revisados, reintentados, recuperados, terminado = 0, 0, 0, False
    redis_conn.set(CLAVE_TRABAJANDO, ruc, ex=PRESUPUESTO_SEG + 5 * 60)
    try:
        cliente = cliente_del_ruc(db, ruc)
        while time.time() < hasta:
            if _cede_el_turno(ruc):
                break
            # Cada comprobante una sola vez por eslabon: lo que fallo espera al siguiente.
            q = _pendientes(db, ruc, desde)
            if vistos:
                q = q.filter(CpeComprobante.id.not_in(vistos))
            lote = q.order_by(CpeComprobante.fecha_emision.desc()).limit(20).all()
            if not lote:
                terminado = True
                break
            for c in lote:
                if time.time() >= hasta:
                    break
                vistos.add(c.id)
                # Algunos emisores dan 500 siempre (el BCP, 05/12/2026): tras 2 fallas
                # completas, lo demas de ese emisor va directo a la consulta anterior
                # en vez de gastar 8 intentos cada uno (o espera al siguiente eslabon).
                if caido(c.ruc_emisor):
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
                if c.estado_consulta == "ok":
                    redis_conn.set(CLAVE_API_OK, "1", ex=60 * 60)
                if not avanzo and c.estado_consulta == "error":
                    caidos[c.ruc_emisor] = caidos.get(c.ruc_emisor, 0) + 1
                    if caidos[c.ruc_emisor] >= 2 and redis_conn.exists(CLAVE_API_OK):
                        redis_conn.set(CLAVE_CAIDO.format(emisor=c.ruc_emisor), "1", ex=VIDA_CAIDO_SEG)
                if c.estado_consulta in ("error", "antiguo") and se_puede_rescatar(c):
                    consulta = respaldo()
                    if consulta and rescatar(db, consulta, c):
                        avanzo, rescatados = True, rescatados + 1
                hechos += 1
                avances += int(avanzo)
                time.sleep(PAUSA_ENTRE_COMPROBANTES_SEG)
        if terminado and not desde:
            redis_conn.srem(CLAVE_PRIORIDAD, ruc)
        if terminado:
            # Con lo pendiente terminado y tiempo de sobra: revisar si algo se dio de baja.
            for cid, _ in _por_revisar_baja(db, ruc):
                if time.time() >= hasta or _cede_el_turno(ruc):
                    break
                c = db.get(CpeComprobante, cid)
                try:
                    revisar_baja(db, cliente, c, caido(c.ruc_emisor))
                except TokenVencido:
                    db.rollback()
                    cliente = cliente_del_ruc(db, ruc, renovar=True)
                    revisar_baja(db, cliente, c, caido(c.ruc_emisor))
                revisados += 1
                time.sleep(PAUSA_ENTRE_COMPROBANTES_SEG)
            avances += revisados
        if terminado and not desde:
            # Y con lo que quede: los reportes cuyo reintento ya toco (solo en la pasada de historia).
            seguidas = 0
            ids = [cid for (cid,) in _reportes_por_reintentar(db, ruc).with_entities(CpeComprobante.id)
                   .order_by(CpeComprobante.fecha_emision.desc()).limit(REINTENTOS_POR_RUC)]
            for cid in ids:
                if time.time() >= hasta or _cede_el_turno(ruc) or seguidas >= FALLAS_SEGUIDAS_SUNAT:
                    break
                c = db.get(CpeComprobante, cid)
                if emisor_sin_archivos(c.ruc_emisor):  # quedo asi en esta misma vuelta: espera su prueba
                    continue
                api_anda = bool(redis_conn.exists(CLAVE_API_OK))
                try:
                    salio = reintentar_reporte(db, cliente, c, api_anda)
                except TokenVencido:
                    db.rollback()
                    cliente = cliente_del_ruc(db, ruc, renovar=True)
                    salio = reintentar_reporte(db, cliente, c, api_anda)
                reintentados += 1
                recuperados += int(salio)
                seguidas = 0 if salio else seguidas + 1
                time.sleep(PAUSA_ENTRE_COMPROBANTES_SEG)
            hechos += reintentados
            avances += recuperados
    except (ErrorIngreso, TokenVencido) as e:
        db.rollback()
        logger.warning(f"Comprobantes de {ruc}: no se pudo entrar a SUNAT ({e}); se salta unas horas")
        redis_conn.set(CLAVE_PAUSA.format(ruc=ruc), "1", ex=PAUSA_SIN_INGRESO_SEG)
        return {"ruc": ruc, "hechos": hechos, "avances": avances, "error": str(e)}
    logger.info(
        f"Comprobantes de {ruc}: {hechos} procesados, {avances} resueltos, {rescatados} por la consulta anterior, "
        f"{revisados} revisados por bajas, {recuperados} de {reintentados} reportes ya por la API "
        f"({cliente.llamadas} llamadas, {cliente.fallas} fallas)"
    )
    return {"ruc": ruc, "hechos": hechos, "avances": avances, "rescatados": rescatados, "revisados": revisados,
            "reintentados": reintentados, "recuperados": recuperados,
            "llamadas": cliente.llamadas, "fallas": cliente.fallas}


def _cede_el_turno(ruc: str) -> bool:
    """True si alguien pidio "Bajar lo que falta" de otro RUC y este no tiene prioridad."""
    from app.queue_conn import redis_conn

    prioridad = {p.decode() if isinstance(p, bytes) else p for p in redis_conn.smembers(CLAVE_PRIORIDAD)}
    return bool(prioridad) and ruc not in prioridad


# ---------------------------------------------------------------- bajas posteriores

def _por_revisar_baja(db: Session, ruc: str | None = None, hoy: date | None = None) -> list[tuple[str, str]]:
    """
    (id, ruc) de comprobantes bajados (por la API) en sus primeros
    DIAS_REVISION_BAJA dias, de los ultimos 2 meses, que ya pasaron ese plazo:
    se revisan una vez. Lo que vino por pedido masivo (sin consultado_en) y los
    reportes no se revisan.
    """
    hoy = hoy or hoy_peru()
    q = db.query(CpeComprobante.id, CpeComprobante.ruc, CpeComprobante.fecha_emision, CpeComprobante.consultado_en).filter(
        CpeComprobante.estado_consulta == "ok", CpeComprobante.consultado_en.isnot(None),
        CpeComprobante.fecha_emision <= hoy - timedelta(days=DIAS_REVISION_BAJA),
        CpeComprobante.fecha_emision >= hoy - timedelta(days=62),
    )
    if ruc:
        q = q.filter(CpeComprobante.ruc == ruc)
    return [(cid, r) for cid, r, fecha, consultado in q.order_by(CpeComprobante.fecha_emision)
            if consultado.date() < fecha + timedelta(days=DIAS_REVISION_BAJA)]


def revisar_baja(db: Session, cliente: ClienteCpe, c: CpeComprobante, emisor_caido: bool = False) -> None:
    """Vuelve a pedir solo los datos (estado) del comprobante y commitea. Se intenta una sola vez."""
    if not emisor_caido:
        clave = clave_comprobante(c.ruc_emisor, codigo_api(c.tipo, c.serie), c.serie, c.numero, c.rol)
        try:
            datos = cliente.comprobante(clave)
            if datos.get("indEstadoCpe") not in (None, "") and str(datos["indEstadoCpe"]) != (c.estado_sunat or ""):
                logger.info(f"Comprobante {c.serie}-{c.numero} de {c.ruc}: estado en SUNAT {c.estado_sunat} -> "
                            f"{datos['indEstadoCpe']}")
            c.datos = datos
            c.estado_sunat = str(datos.get("indEstadoCpe") or "")[:4]
            if es_anulado(c):
                _marcar_anulado(c, _ahora())
        except TokenVencido:
            raise
        except ErrorCpe as e:  # no existe, antiguo o sin respuesta: queda como estaba
            logger.info(f"Comprobante {c.serie}-{c.numero} de {c.ruc}: no se pudo revisar su estado ({e})")
    c.consultado_en = _ahora()
    db.commit()


# ---------------------------------------------------------------- trabajos

def _texto_redis(valor) -> str:
    return valor.decode() if isinstance(valor, bytes) else (valor or "")


def _rucs_con_trabajo(db: Session, desde: str | None = None) -> list[str]:
    """
    RUC con algo por bajar o por revisar (y sin pausa por clave): primero los
    pedidos con "Bajar lo que falta", luego los que tienen pendientes. Saca de
    la prioridad a los que ya no tienen nada. Con `desde`, solo cuentan los
    pendientes desde ese periodo, salvo los de los RUC con prioridad (todo lo suyo).
    """
    from app.queue_conn import redis_conn

    from app import gre

    prioridad = {_texto_redis(p) for p in redis_conn.smembers(CLAVE_PRIORIDAD)}
    pendientes = {r for (r,) in _pendientes(db, desde=desde).with_entities(CpeComprobante.ruc).distinct()}
    if desde and prioridad:
        pendientes |= {r for (r,) in _pendientes(db).filter(CpeComprobante.ruc.in_(prioridad))
                       .with_entities(CpeComprobante.ruc).distinct()}
    todos = pendientes | {r for _, r in _por_revisar_baja(db)} | gre.rucs_con_trabajo(db)
    if not desde:  # los reportes por reintentar van en la pasada de historia
        todos |= {r for (r,) in _reportes_por_reintentar(db).with_entities(CpeComprobante.ruc).distinct()}
    todos = {r for r in todos if not redis_conn.exists(CLAVE_PAUSA.format(ruc=r))}
    for p in prioridad - todos:
        redis_conn.srem(CLAVE_PRIORIDAD, p)
    return sorted(todos, key=lambda r: (r not in prioridad, r not in pendientes, r))


def procesar_pendientes() -> dict:
    """Un eslabon de la cadena: trabaja PRESUPUESTO_SEG y, si queda algo, encola el siguiente."""
    from app import gre
    from app.queue_conn import cola_comprobantes, redis_conn

    hasta = time.time() + PRESUPUESTO_SEG
    redis_conn.set(CLAVE_CADENA, "1", ex=VIDA_CADENA_SEG)
    db = SessionLocal()
    resultados, masivos = [], {}
    try:
        # Primero los pedidos masivos: pocas llamadas y muchas boletas resueltas.
        masivos = _procesar_masivos(db, hasta)
        convertir_reportes_html(db, hasta)
        # Primero los ultimos MESES_NOCTURNO de todos los RUC; despues la historia,
        # salvo mientras trabajan los robots (VENTANAS_ROBOTS_UTC).
        reciente = _periodo_desde(MESES_NOCTURNO)
        historia = not segundos_para_salir_de_ventana()
        hechos: set[tuple[str, str | None]] = set()
        con_guias: set[str] = set()
        while time.time() < hasta:
            # Se recalcula en cada vuelta: un "Bajar lo que falta" de otro RUC pasa adelante.
            siguiente = _siguiente_ruc(db, hechos, reciente, historia)
            if siguiente is None:
                break
            hechos.add(siguiente)
            ruc, desde = siguiente
            if (_pendientes(db, ruc, desde).first() is not None or _por_revisar_baja(db, ruc)
                    or (desde is None and _reportes_por_reintentar(db, ruc).first() is not None)):
                resultados.append(procesar_ruc(db, ruc, hasta, desde))
            # Luego sus guias de remision (app/gre.py), con lo que quede del eslabon.
            if (ruc not in con_guias and time.time() < hasta and not redis_conn.exists(CLAVE_PAUSA.format(ruc=ruc))
                    and gre.tiene_trabajo(db, ruc)):
                con_guias.add(ruc)
                resultados.append(gre.procesar_ruc(db, ruc, hasta))
        # Si en todo el eslabon no se resolvio nada (SUNAT caida o solo emisores que
        # fallan siempre), la cadena para hasta la proxima madrugada.
        avanzo = any(r.get("avances") for r in resultados) or masivos.get("boletas")
        con_trabajo = bool(_rucs_con_trabajo(db, reciente) or masivos.get("esperando"))
        if historia:
            con_trabajo = con_trabajo or bool(_rucs_con_trabajo(db))
        queda = con_trabajo and bool(avanzo)
        # Dentro de una ventana de robots, la historia que falta sigue cuando termina.
        despues = segundos_para_salir_de_ventana() if not queda and not historia and _rucs_con_trabajo(db) else 0
    except Exception:
        redis_conn.delete(CLAVE_CADENA)
        raise
    finally:
        redis_conn.delete(CLAVE_TRABAJANDO)
        db.close()
    if queda:
        redis_conn.set(CLAVE_CADENA, "1", ex=VIDA_CADENA_SEG)
        cola_comprobantes.enqueue(procesar_pendientes, job_timeout=PRESUPUESTO_SEG + 5 * 60)
    else:
        redis_conn.delete(CLAVE_CADENA)
        if despues:
            # Sin marca de cadena mientras espera: un "Bajar lo que falta" puede arrancarla antes.
            cola_comprobantes.enqueue_in(timedelta(seconds=despues + 60), iniciar_cadena)
    return {"rucs": resultados, "masivos": masivos, "sigue": queda, "historia_en": despues}


def _siguiente_ruc(db: Session, hechos: set, reciente: str, historia: bool) -> tuple[str, str | None] | None:
    """
    (ruc, desde) que toca en el eslabon: primero lo reciente de cada RUC (todo lo
    suyo si tiene prioridad) y, si `historia`, despues lo demas. None si no hay nada.
    """
    from app.queue_conn import redis_conn

    prioridad = {_texto_redis(p) for p in redis_conn.smembers(CLAVE_PRIORIDAD)}
    for ruc in _rucs_con_trabajo(db, reciente):
        paso = (ruc, None if ruc in prioridad else reciente)
        if paso not in hechos and (ruc, None) not in hechos:
            return paso
    if historia:
        for ruc in _rucs_con_trabajo(db):
            if (ruc, None) not in hechos:
                return ruc, None
    return None


# ---------------------------------------------------------------- pedidos masivos (boletas de venta)

_dormir_pedido = time.sleep  # reemplazable en las pruebas


def anotar_masivos(ruc: str, periodos: list[str]) -> list[str]:
    """Anota esos meses para pedido masivo (solo los que SUNAT da: ultimos MESES_MASIVO). Devuelve los anotados."""
    from app.queue_conn import redis_conn

    limite = _periodo_desde(MESES_MASIVO)
    anotados = [p for p in periodos if p >= limite and not redis_conn.exists(CLAVE_SIN_MAS.format(ruc=ruc, periodo=p))]
    for p in anotados:
        redis_conn.sadd(CLAVE_MASIVOS, f"{ruc}:{p}")
    return anotados


def _boletas_para_masivo(db: Session, ruc: str, periodo: str) -> list[CpeComprobante]:
    return db.query(CpeComprobante).filter(
        CpeComprobante.ruc == ruc, CpeComprobante.periodo == periodo, CpeComprobante.libro == "RVIE",
        CpeComprobante.tipo == "03", CpeComprobante.ruc_emisor == ruc, CpeComprobante.estado_consulta == "a_pedido",
    ).all()


def aplicar_masivo(db: Session, ruc: str, periodo: str, contenido: bytes) -> int:
    """
    Guarda el XML de cada boleta del ZIP de un pedido masivo y sus datos (leidos
    del XML). Su PDF y CDR quedan a pedido. Commitea. Devuelve cuantas resolvio.
    consultado_en queda vacio: no vino de la consulta individual.
    """
    faltan = {(c.serie.upper(), c.numero): c for c in _boletas_para_masivo(db, ruc, periodo)}
    ahora, aplicadas = _ahora(), 0
    try:
        z = zipfile.ZipFile(io.BytesIO(contenido))
    except zipfile.BadZipFile as e:
        raise ErrorCpe("El archivo del pedido masivo no es un ZIP") from e
    with z:
        for nombre in z.namelist():
            if not nombre.lower().endswith(".xml"):
                continue
            xml = z.read(nombre)
            serie, _, numero = cpe_xml.id_comprobante(xml).partition("-")
            c = faltan.pop((serie.upper(), _numero(numero)), None)
            if c is None:
                continue
            try:
                detalle = cpe_xml.leer_ubl(xml)
            except ValueError:
                continue
            base = f"{c.ruc_emisor}-{c.tipo}-{c.serie}-{c.numero}"
            salida = io.BytesIO()
            with zipfile.ZipFile(salida, "w", zipfile.ZIP_DEFLATED) as propio:
                propio.writestr(f"{base}.xml", xml)
            a = next((x for x in c.archivos if x.tipo == "xml"), None)
            if a is None:
                a = CpeArchivo(tipo="xml", estado="pendiente")
                c.archivos.append(a)
            try:
                _guardar(c, a, salida.getvalue(), f"{base}-XML.zip")
            except AlmacenamientoError as e:
                logger.warning(f"Boleta {c.serie}-{c.numero}: no se pudo guardar su XML ({e})")
                continue
            a.actualizado_en = ahora
            c.datos = {"xml_ubl": detalle}
            c.estado_consulta, c.error = "ok", None
            aplicadas += 1
    db.commit()
    return aplicadas


def procesar_masivo(db: Session, cliente: ClienteCpe, ruc: str, periodo: str) -> tuple[str, int]:
    """
    Boletas de venta de un mes por pedido masivo: crea el pedido (una vez),
    espera a que SUNAT lo tenga listo (unos segundos; si no, sigue otro dia) y
    aplica el ZIP. Devuelve (estado, boletas resueltas); estado: "listo",
    "esperando" o "nada".
    """
    from app.queue_conn import redis_conn

    clave = CLAVE_PEDIDO.format(ruc=ruc, periodo=periodo)
    filas = _boletas_para_masivo(db, ruc, periodo)
    if not filas or periodo < _periodo_desde(MESES_MASIVO):
        redis_conn.delete(clave)
        return "nada", 0
    numero = _texto_redis(redis_conn.get(clave))
    if not numero:
        del_dia = CLAVE_PEDIDOS_HOY.format(ruc=ruc)
        if int(redis_conn.get(del_dia) or 0) >= MAX_PEDIDOS_DIA:
            return "esperando", 0
        # Solo los dias que faltan: en el mes en curso no se vuelve a pedir lo ya bajado.
        a, m = (int(x) for x in periodo.split("-"))
        fechas = [c.fecha_emision for c in filas if c.fecha_emision]
        desde = min(fechas) if fechas else date(a, m, 1)
        hasta = max(fechas) if fechas else date(a, m, monthrange(a, m)[1])
        numero = cliente.crear_pedido(ruc, "03", desde, hasta)
        redis_conn.set(clave, numero, ex=VIDA_PEDIDO_SEG)
        redis_conn.incr(del_dia)
        redis_conn.expire(del_dia, 24 * 60 * 60)
        logger.info(f"Pedido masivo {numero} de {ruc}: {len(filas)} boletas de {periodo} ({desde} a {hasta})")
    limite = time.time() + ESPERA_PEDIDO_SEG
    while True:
        pedido = next((p for p in cliente.lista_pedidos(ruc) if str(p.get("numPeticion")) == numero), None)
        if pedido is None:  # SUNAT ya no lo muestra: la proxima vez se pide de nuevo
            redis_conn.delete(clave)
            return "esperando", 0
        if str(pedido.get("codEstPedido")) == PEDIDO_LISTO:
            break
        if time.time() >= limite:
            return "esperando", 0
        _dormir_pedido(10)
    redis_conn.delete(clave)
    resueltas = 0
    if int(pedido.get("cntTotalRegDescarga") or 0) and pedido.get("idNomArcPedido"):
        contenido = cliente.descarga_pedido(ruc, pedido["idNomArcPedido"], str(pedido.get("indNube") or "0"))
        resueltas = aplicar_masivo(db, ruc, periodo, contenido)
    logger.info(f"Pedido masivo {numero} de {ruc} {periodo}: {resueltas} de {len(filas)} boletas")
    if not resueltas:
        # SUNAT no tiene esas boletas: no se vuelve a pedir el mismo mes en unos dias.
        redis_conn.set(CLAVE_SIN_MAS.format(ruc=ruc, periodo=periodo), "1", ex=7 * 24 * 60 * 60)
    return "listo", resueltas


def _procesar_masivos(db: Session, hasta: float) -> dict:
    """Los meses anotados para pedido masivo (primero los de "Bajar lo que falta")."""
    from app.queue_conn import redis_conn

    prioridad = {_texto_redis(p) for p in redis_conn.smembers(CLAVE_PRIORIDAD)}
    entradas = sorted((_texto_redis(e) for e in redis_conn.smembers(CLAVE_MASIVOS)),
                      key=lambda e: (e.split(":")[0] not in prioridad, e))
    clientes: dict[str, ClienteCpe] = {}
    resultado = {"pedidos": 0, "boletas": 0, "esperando": 0}
    for entrada in entradas:
        if time.time() >= hasta:
            break
        ruc, _, periodo = entrada.partition(":")
        if redis_conn.exists(CLAVE_PAUSA.format(ruc=ruc)):
            continue
        redis_conn.set(CLAVE_TRABAJANDO, ruc, ex=PRESUPUESTO_SEG + 5 * 60)
        try:
            if ruc not in clientes:
                clientes[ruc] = cliente_del_ruc(db, ruc)
            try:
                estado, n = procesar_masivo(db, clientes[ruc], ruc, periodo)
            except TokenVencido:
                clientes[ruc] = cliente_del_ruc(db, ruc, renovar=True)
                estado, n = procesar_masivo(db, clientes[ruc], ruc, periodo)
        except (ErrorIngreso, TokenVencido) as e:
            db.rollback()
            logger.warning(f"Pedido masivo de {ruc}: no se pudo entrar a SUNAT ({e}); se salta unas horas")
            redis_conn.set(CLAVE_PAUSA.format(ruc=ruc), "1", ex=PAUSA_SIN_INGRESO_SEG)
            continue
        except (ErrorCpe, AlmacenamientoError) as e:
            db.rollback()
            logger.warning(f"Pedido masivo de {ruc} {periodo}: {e}")
            resultado["esperando"] += 1
            continue
        resultado["boletas"] += n
        if estado == "esperando":
            resultado["esperando"] += 1
        else:
            redis_conn.srem(CLAVE_MASIVOS, entrada)
            resultado["pedidos"] += int(estado == "listo")
    return resultado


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
    y que leen el SIRE en algun estudio: la Liquidacion en vivo activada o solo
    SIRE (app/lectura_sire.py).
    """
    from app.lectura_sire import condicion_lee_sire

    con_liquidacion = {
        r for (r,) in db.query(Empresa.ruc)
        .join(LiquidacionEmpresa, LiquidacionEmpresa.empresa_id == Empresa.id)
        .filter(Empresa.activo.is_(True), condicion_lee_sire())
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
    """
    Actualiza la lista de los RUC y arranca la cadena. Sin desde: los ultimos
    MESES_HISTORIA meses (la cadena baja primero los recientes). Sin rucs: todos
    los que tienen comprobantes en esos meses.
    """
    desde = desde_periodo or _periodo_desde(MESES_HISTORIA)
    db = SessionLocal()
    try:
        rucs = rucs or rucs_con_comprobantes(db, desde)
        nuevos, masivos = 0, []
        for ruc in rucs:
            nuevos += sincronizar_lista(db, ruc, desde)
            db.commit()
            masivos += [f"{ruc}:{p}" for p in anotar_masivos(ruc, _meses_para_masivo(db, ruc, desde))]
        pendientes = _pendientes(db).filter(CpeComprobante.ruc.in_(rucs)).count() if rucs else 0
        elegidos = set(rucs)
        por_revisar = sum(1 for _, r in _por_revisar_baja(db) if r in elegidos)
    finally:
        db.close()
    encolada = iniciar_cadena() if (pendientes or masivos or por_revisar) else False
    return {"rucs": len(rucs), "desde": desde, "nuevos": nuevos, "pendientes": pendientes, "masivos": len(masivos),
            "por_revisar": por_revisar, "cadena_encolada": encolada}


def encolar_descargas_nocturnas() -> dict:
    """Comprobantes de los ultimos meses y, en la misma cadena, las guias de remision (app/gre.py)."""
    from app import gre

    resultado = encolar_descargas()
    try:
        resultado["guias"] = gre.encolar_nocturno()
    except Exception:  # las guias no deben frenar los comprobantes
        logger.exception("No se pudieron anotar las guías de remisión de la noche")
    return resultado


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
    if isinstance(datos.get("xml_ubl"), dict):  # boleta de un pedido masivo: leido de su XML
        return {**datos["xml_ubl"], "de_xml": True}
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
    masivo = bool(redis_conn.sismember(CLAVE_MASIVOS, f"{ruc}:{periodo}"))
    masivo_estado = None
    if masivo:  # "preparando": SUNAT ya recibio el pedido y esta armando el archivo
        masivo_estado = "preparando" if redis_conn.exists(CLAVE_PEDIDO.format(ruc=ruc, periodo=periodo)) else "en_cola"
    return {"pendientes": pendientes, "bajando": bool((pendientes or masivo) and cadena and not sin_ingreso),
            "sin_ingreso": sin_ingreso, "masivo": masivo, "masivo_estado": masivo_estado}


def _meses_para_masivo(db: Session, ruc: str, desde_periodo: str) -> list[str]:
    """Meses con boletas de venta que esperan pedido masivo (las de meses chicos ya pasaron a pendiente)."""
    return [p for (p,) in db.query(CpeComprobante.periodo).filter(
        CpeComprobante.ruc == ruc, CpeComprobante.libro == "RVIE", CpeComprobante.tipo == "03",
        CpeComprobante.ruc_emisor == ruc, CpeComprobante.estado_consulta == "a_pedido",
        CpeComprobante.periodo >= desde_periodo,
    ).distinct()]


def pedir_lo_que_falta(db: Session, ruc: str, periodo: str) -> dict:
    """
    Boton "Bajar lo que falta": completa la lista del mes, vuelve a intentar lo
    que quedo en error (aunque ya haya agotado sus intentos), anota el pedido
    masivo de sus boletas si hace falta y arranca la cadena con este RUC primero.
    """
    from app.queue_conn import redis_conn

    sincronizar_lista(db, ruc, periodo)
    del_mes = db.query(CpeComprobante).filter(CpeComprobante.ruc == ruc, CpeComprobante.periodo == periodo)
    for c in del_mes.filter(CpeComprobante.estado_consulta == "error"):
        c.estado_consulta, c.intentos = "pendiente", 0
    ids = del_mes.filter(CpeComprobante.estado_consulta.in_(("ok", "pendiente"))).with_entities(CpeComprobante.id)
    for a in db.query(CpeArchivo).filter(CpeArchivo.comprobante_id.in_(ids), CpeArchivo.estado == "error"):
        a.estado, a.intentos = "pendiente", 0
    db.commit()
    if periodo in _meses_para_masivo(db, ruc, periodo):
        redis_conn.delete(CLAVE_SIN_MAS.format(ruc=ruc, periodo=periodo))  # pedido a mano: se intenta igual
        anotar_masivos(ruc, [periodo])
    avance = avance_del_mes(db, ruc, periodo)
    if (avance["pendientes"] or avance["masivo"]) and not avance["sin_ingreso"]:
        if avance["pendientes"]:
            redis_conn.sadd(CLAVE_PRIORIDAD, ruc)
            redis_conn.expire(CLAVE_PRIORIDAD, VIDA_PRIORIDAD_SEG)
        iniciar_cadena()
        avance = avance_del_mes(db, ruc, periodo)
    return avance


# ---------------------------------------------------------------- "Traer de SUNAT" de todas las empresas (panel)

CLAVE_TRAER_TODAS = "cpe:traer_todas"  # mientras se prepara la lista de "Traer de SUNAT" del panel
MAX_MESES_TRAER = 24


def pedir_traer_de_sunat(rucs: list[str], desde_periodo: str) -> dict:
    """
    Boton "Traer de SUNAT" del panel: encola (adelante) la preparacion de lo
    que falta de esos RUC desde ese mes; el robot lo trae en la cadena.
    """
    from app.queue_conn import cola_comprobantes, redis_conn

    unicos = sorted(set(rucs))
    redis_conn.set(CLAVE_TRAER_TODAS, desde_periodo, ex=60 * 60)
    cola_comprobantes.enqueue(traer_de_sunat, unicos, desde_periodo, job_timeout=60 * 60, at_front=True)
    return {"empresas": len(unicos), "desde": desde_periodo}


def traer_de_sunat(rucs: list[str], desde_periodo: str) -> dict:
    """
    Trabajo en segundo plano: lo mismo que "Traer de SUNAT" de cada empresa
    pero para varios RUC y desde un mes hasta hoy. Completa la lista, vuelve a
    intentar lo que quedo en error (aunque haya agotado sus intentos), anota
    los pedidos masivos de boletas y arranca la cadena.
    """
    from app.queue_conn import redis_conn

    db = SessionLocal()
    nuevos, reintentos, masivos = 0, 0, []
    try:
        for ruc in rucs:
            nuevos += sincronizar_lista(db, ruc, desde_periodo)
            del_rango = db.query(CpeComprobante).filter(CpeComprobante.ruc == ruc, CpeComprobante.periodo >= desde_periodo)
            for c in del_rango.filter(CpeComprobante.estado_consulta == "error"):
                c.estado_consulta, c.intentos = "pendiente", 0
                reintentos += 1
            ids = del_rango.filter(CpeComprobante.estado_consulta.in_(("ok", "pendiente"))).with_entities(CpeComprobante.id)
            for a in db.query(CpeArchivo).filter(CpeArchivo.comprobante_id.in_(ids), CpeArchivo.estado == "error"):
                a.estado, a.intentos = "pendiente", 0
                reintentos += 1
            db.commit()
            meses = _meses_para_masivo(db, ruc, desde_periodo)
            for p in meses:
                redis_conn.delete(CLAVE_SIN_MAS.format(ruc=ruc, periodo=p))  # pedido a mano: se intenta igual
            masivos += [f"{ruc}:{p}" for p in anotar_masivos(ruc, meses)]
        pendientes = _pendientes(db).filter(CpeComprobante.ruc.in_(rucs)).count() if rucs else 0
    finally:
        db.close()
        redis_conn.delete(CLAVE_TRAER_TODAS)
    encolada = iniciar_cadena() if (pendientes or masivos) else False
    logger.info(f"Traer de SUNAT de {len(rucs)} RUC desde {desde_periodo}: {nuevos} nuevos, {reintentos} reintentos, "
                f"{pendientes} pendientes, {len(masivos)} meses de boletas por pedido masivo")
    return {"rucs": len(rucs), "desde": desde_periodo, "nuevos": nuevos, "reintentos": reintentos,
            "pendientes": pendientes, "masivos": len(masivos), "cadena_encolada": encolada}


CARPETAS = {"RVIE": "Ventas", "RCE": "Compras"}


# Lo que pedia la primera version de la ventana "Descargar" (por si queda un trabajo encolado).
_CONTENIDOS_VIEJOS = {"pdf_xml": "pdf,xml", "todo": "pdf,xml,cdr"}
CABECERA_RESUMEN = ("Periodo;Libro;Fecha;Tipo;Serie;Numero;RUC emisor;Contraparte;Nombre;Moneda;Total;"
                    "Total en moneda;Tipo de cambio;Estado SUNAT;"
                    "PDF;XML;CDR")


def periodos_del_anio(anio: int, hoy: date | None = None) -> list[str]:
    """Los meses del año hasta el actual."""
    hoy = hoy or hoy_peru()
    ultimo = 12 if anio < hoy.year else hoy.month
    return [f"{anio}-{m:02d}" for m in range(1, ultimo + 1)]


def _del_periodo(db: Session, ruc: str, periodo: str, libro: str | None) -> list[CpeComprobante]:
    from sqlalchemy.orm import selectinload

    q = db.query(CpeComprobante).options(selectinload(CpeComprobante.archivos)).filter(
        CpeComprobante.ruc == ruc, CpeComprobante.periodo == periodo)
    if libro:
        q = q.filter(CpeComprobante.libro == libro)
    return q.order_by(CpeComprobante.libro, CpeComprobante.fecha_emision, CpeComprobante.serie,
                      CpeComprobante.numero).all()


def estado_a_mostrar(c: CpeComprobante, a: CpeArchivo) -> str:
    """Estado del archivo para la pantalla: los de un comprobante de baja o anulado se ven "anulado" (salvo el reporte de SUNAT)."""
    if es_anulado(c) and not (a.estado == "ok" and es_reporte(a)):
        return "anulado"
    return a.estado


def _estados_archivos(c: CpeComprobante) -> dict[str, str]:
    if es_anulado(c):
        return {a.tipo: "anulado" for a in c.archivos}
    return {a.tipo: ("reporte" if es_reporte(a) and a.estado == "ok" else a.estado) for a in c.archivos}


def _fila_resumen(c: CpeComprobante, estados: dict[str, str]) -> str:
    fecha = c.fecha_emision.strftime("%d/%m/%Y") if c.fecha_emision else ""
    nombre = (c.nombre_contraparte or "").replace(";", ",")
    return ";".join([
        c.periodo, CARPETAS.get(c.libro, c.libro), fecha, c.tipo, c.serie, c.numero, c.ruc_emisor, c.doc_contraparte,
        nombre, c.moneda, f"{float(c.total or 0):.2f}".replace(".", ","),
        # Del SIRE el total esta en soles: el importe en la moneda del comprobante va aparte (app/moneda.py).
        _decimal(importe_en_moneda(c.moneda, c.total, c.tipo_cambio)), _decimal(c.tipo_cambio, 3),
        ESTADOS_SUNAT.get(c.estado_sunat or "", ""),
        *(estados.get(t, "") for t in ARCHIVOS),
    ])


def _decimal(valor: float | None, decimales: int = 2) -> str:
    return "" if valor is None else f"{valor:.{decimales}f}".replace(".", ",")


def _csv(lineas: list[str]) -> bytes:
    """CSV con ; y BOM, montos con coma decimal: Excel en español lo abre con columnas y tildes."""
    return ("﻿" + "\r\n".join(lineas) + "\r\n").encode("utf-8")


def resumen_csv(db: Session, ruc: str, periodos: list[str], libro: str | None) -> tuple[bytes, int]:
    """Solo el resumen (una fila por comprobante) de esos meses: (CSV, filas)."""
    lineas = [CABECERA_RESUMEN]
    for periodo in periodos:
        lineas += [_fila_resumen(c, _estados_archivos(c)) for c in _del_periodo(db, ruc, periodo, libro)]
    return _csv(lineas), len(lineas) - 1


def tipos_de_archivo(texto: str | None) -> tuple[str, ...]:
    """'xml,pdf' -> ('pdf', 'xml'), en el orden de ARCHIVOS. ValueError si viene vacio o con otro tipo."""
    texto = _CONTENIDOS_VIEJOS.get(texto or "", texto or "")
    pedidos = {t.strip().lower() for t in texto.split(",") if t.strip()}
    if not pedidos or pedidos - set(ARCHIVOS):
        raise ValueError("Elige PDF, XML o CDR")
    return tuple(t for t in ARCHIVOS if t in pedidos)


def zip_del_mes(db: Session, ruc: str, periodo: str, libro: str | None, destino, tipos: tuple[str, ...] = ARCHIVOS,
                resumen: bool = True) -> int:
    """El ZIP de un mes (ver zip_de_periodos)."""
    return zip_de_periodos(db, ruc, [periodo], libro, destino, tipos, resumen)


def zip_de_periodos(db: Session, ruc: str, periodos: list[str], libro: str | None, destino,
                    tipos: tuple[str, ...] = ARCHIVOS, resumen: bool = True, avance=None) -> int:
    """
    Escribe en `destino` (archivo abierto en binario) un ZIP con lo ya bajado
    de esos meses: Ventas/ y Compras/ (dentro de una carpeta por mes si son
    varios) con los `tipos` de archivo pedidos (pdf, xml, cdr) de cada
    comprobante, sacados de los ZIP de SUNAT, y si `resumen` un resumen.csv.
    avance(hechos) se llama cada tanto. Devuelve cuantos archivos de
    comprobantes puso (sin contar el resumen).
    """
    with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as z:
        archivos, hechos = _volcar_ruc(z, {}, db, ruc, periodos, libro, tipos, resumen, "", avance, 0)
    if avance:
        avance(hechos)
    return archivos


def _volcar_ruc(z: zipfile.ZipFile, puestos: dict[str, str], db: Session, ruc: str, periodos: list[str],
                libro: str | None, tipos: tuple[str, ...], resumen: bool, prefijo: str, avance, hechos: int) -> tuple[int, int]:
    """
    Pone en el ZIP abierto los archivos de un RUC bajo `prefijo` (y su
    resumen.csv). Devuelve (archivos puestos, comprobantes recorridos en total).
    """
    por_mes = len(periodos) > 1
    antes = len(puestos)
    filas = [CABECERA_RESUMEN]

    def poner(ruta: str, contenido: bytes):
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

    for periodo in periodos:
        for c in _del_periodo(db, ruc, periodo, libro):
            carpeta = CARPETAS.get(c.libro, c.libro)
            if por_mes:
                carpeta = f"{periodo}/{carpeta}"
            carpeta = f"{prefijo}{carpeta}"
            estados = _estados_archivos(c)
            for a in ([] if es_anulado(c) else c.archivos):  # los de baja o anulados van solo al resumen
                if a.tipo not in tipos or a.estado != "ok" or not a.referencia:
                    continue
                try:
                    datos = leer_documento(a.referencia)
                except AlmacenamientoError:
                    estados[a.tipo] = "error"
                    continue
                try:
                    with zipfile.ZipFile(io.BytesIO(datos)) as interno:
                        for nombre in interno.namelist():
                            es_cdr = os.path.basename(nombre).upper().startswith("R-")
                            if nombre.endswith("/") or (es_cdr and "cdr" not in tipos):
                                continue  # el ZIP del XML trae tambien el CDR
                            poner(f"{carpeta}/{os.path.basename(nombre)}", interno.read(nombre))
                except zipfile.BadZipFile:
                    poner(f"{carpeta}/{os.path.basename(a.nombre or a.referencia)}", datos)
            filas.append(_fila_resumen(c, estados))
            hechos += 1
            if avance and hechos % 200 == 0:
                avance(hechos)
        if por_mes or prefijo:
            db.expunge_all()  # un año de QORI son decenas de miles de filas: no se guardan en la sesion
    archivos = len(puestos) - antes
    if archivos and resumen:
        z.writestr(f"{prefijo}resumen.csv", _csv(filas))
    return archivos, hechos


# ---------------------------------------------------------------- ZIP de varios meses o del año (en segundo plano)

CLAVE_ZIP_ANUAL = "cpe:zip_anual:{empresa_id}"  # JSON con el estado del ultimo ZIP de varios meses (o del año) pedido
VIDA_ZIP_ANUAL_SEG = 24 * 60 * 60
CARPETA_EXPORTACIONES = "exportaciones"


def carpeta_exportaciones() -> str:
    from app.almacenamiento import LOCAL_BASE_DIR

    carpeta = os.path.join(LOCAL_BASE_DIR, CARPETA_EXPORTACIONES)
    os.makedirs(carpeta, exist_ok=True)
    return carpeta


def _limpiar_exportaciones(carpeta: str, horas: int = 24) -> None:
    limite = time.time() - horas * 3600
    for nombre in os.listdir(carpeta):
        ruta = os.path.join(carpeta, nombre)
        try:
            if os.path.isfile(ruta) and os.path.getmtime(ruta) < limite:
                os.remove(ruta)
        except OSError:
            pass


def estado_zip_anual(empresa_id: str) -> dict | None:
    import json

    from app.queue_conn import redis_conn

    valor = redis_conn.get(CLAVE_ZIP_ANUAL.format(empresa_id=empresa_id))
    return json.loads(valor) if valor else None


def _anotar_zip_anual(empresa_id: str, estado: dict) -> None:
    import json

    from app.queue_conn import redis_conn

    redis_conn.set(CLAVE_ZIP_ANUAL.format(empresa_id=empresa_id), json.dumps(estado), ex=VIDA_ZIP_ANUAL_SEG)


MAX_MESES_ZIP = 24


def periodos_entre(desde: str, hasta: str, hoy: date | None = None) -> list[str]:
    """Los meses de desde a hasta (AAAA-MM), sin pasar del mes actual. ValueError si el rango no sirve."""
    hoy = hoy or hoy_peru()
    actual = f"{hoy.year}-{hoy.month:02d}"
    if desde > hasta:
        raise ValueError("El mes inicial va antes del final")
    if desde > actual:
        raise ValueError("Ese periodo todavía no empieza")
    anio, mes = int(desde[:4]), int(desde[5:7])
    periodos = []
    while True:
        p = f"{anio}-{mes:02d}"
        if p > hasta or p > actual:
            break
        periodos.append(p)
        anio, mes = (anio + 1, 1) if mes == 12 else (anio, mes + 1)
    if len(periodos) > MAX_MESES_ZIP:
        raise ValueError(f"Elige hasta {MAX_MESES_ZIP} meses")
    return periodos


def texto_rango(desde: str, hasta: str) -> str:
    """Para el nombre del ZIP: "2026" si es el año entero, "2026-11" si es un mes, "2026-08 a 2026-11" si no."""
    if desde == hasta:
        return desde
    if desde[:4] == hasta[:4] and desde.endswith("-01") and hasta.endswith("-12"):
        return desde[:4]
    return f"{desde} a {hasta}"


def pedir_zip_periodos(db: Session, empresa_id: str, ruc: str, desde: str, hasta: str, libro: str | None,
                       tipos: tuple[str, ...], resumen: bool = True) -> dict:
    """
    Encola el armado del ZIP de varios meses o del año (puede tardar minutos).
    Si ya hay uno igual armandose o listo, lo devuelve.
    """
    from app.queue_conn import cola_comprobantes

    periodos = periodos_entre(desde, hasta)
    hasta = periodos[-1]
    actual = estado_zip_anual(empresa_id)
    pedido = {"desde": desde, "hasta": hasta, "libro": libro or "", "tipos": ",".join(tipos), "resumen": resumen}
    if actual and {k: actual.get(k) for k in pedido} == pedido and actual["estado"] in ("en_cola", "armando", "listo"):
        if actual["estado"] != "listo" or os.path.exists(actual.get("ruta") or ""):
            return actual
    total = db.query(CpeComprobante).filter(CpeComprobante.ruc == ruc, CpeComprobante.periodo.in_(periodos))
    if libro:
        total = total.filter(CpeComprobante.libro == libro)
    estado = {**pedido, "anio": int(desde[:4]), "estado": "en_cola", "hechos": 0, "total": total.count(),
              "creado": _ahora().isoformat()}
    _anotar_zip_anual(empresa_id, estado)
    # Adelante en la cola de comprobantes: no espera a la descarga de la madrugada.
    cola_comprobantes.enqueue(armar_zip_periodos, empresa_id, ruc, desde, hasta, libro, pedido["tipos"], resumen,
                              job_timeout=60 * 60, at_front=True)
    return estado


def pedir_zip_anual(db: Session, empresa_id: str, ruc: str, anio: int, libro: str | None, tipos: tuple[str, ...],
                    resumen: bool = True) -> dict:
    """El ZIP del año completo (hasta el mes actual)."""
    return pedir_zip_periodos(db, empresa_id, ruc, f"{anio}-01", f"{anio}-12", libro, tipos, resumen)


def armar_zip_anual(empresa_id: str, ruc: str, anio: int, libro: str | None, tipos: str, resumen: bool = True) -> dict:
    """Los trabajos encolados antes del 07/12/2026 (solo año): mismo ZIP por rango."""
    return armar_zip_periodos(empresa_id, ruc, f"{anio}-01", periodos_del_anio(anio)[-1], libro, tipos, resumen)


def armar_zip_periodos(empresa_id: str, ruc: str, desde: str, hasta: str, libro: str | None, tipos: str,
                       resumen: bool = True) -> dict:
    """Trabajo en segundo plano: arma el ZIP de esos meses en exportaciones/ y anota su estado."""
    import uuid

    elegidos = tipos_de_archivo(tipos)
    rango = texto_rango(desde, hasta)
    estado = estado_zip_anual(empresa_id) or {"desde": desde, "hasta": hasta, "anio": int(desde[:4]), "libro": libro or "",
                                              "tipos": ",".join(elegidos), "resumen": resumen, "total": 0}
    carpeta = carpeta_exportaciones()
    _limpiar_exportaciones(carpeta)
    ruta = os.path.join(carpeta, f"cpe-{ruc}-{desde}-{hasta}-{uuid.uuid4().hex}.zip")
    estado.update(estado="armando", hechos=0)
    _anotar_zip_anual(empresa_id, estado)

    def avance(hechos: int):
        estado["hechos"] = hechos
        _anotar_zip_anual(empresa_id, estado)

    db = SessionLocal()
    try:
        with open(ruta, "wb") as destino:
            archivos = zip_de_periodos(db, ruc, periodos_entre(desde, hasta), libro, destino, elegidos, resumen, avance)
    except Exception as e:
        logger.exception(f"ZIP de {rango} de {ruc}: falló")
        if os.path.exists(ruta):
            os.remove(ruta)
        estado.update(estado="error", error=str(e)[:300])
        _anotar_zip_anual(empresa_id, estado)
        raise
    finally:
        db.close()
    if not archivos:
        os.remove(ruta)
        estado.update(estado="vacio")
    else:
        parte = {"RVIE": " ventas", "RCE": " compras"}.get(libro or "", "")
        estado.update(estado="listo", ruta=ruta, archivos=archivos, tamano=os.path.getsize(ruta),
                      nombre=f"Comprobantes {ruc} {rango}{parte}.zip")
    _anotar_zip_anual(empresa_id, estado)
    return {k: v for k, v in estado.items() if k != "ruta"}


# ---------------------------------------------------------------- ZIP de todas las empresas (modulo Comprobantes)

CLAVE_ZIP_MASIVO = "cpe:zip_masivo:{usuario_id}"  # JSON con el estado del ultimo ZIP de todas sus empresas
_RARO_EN_CARPETA = re.compile(r"[^\w .,&()-]+")


def estado_zip_masivo(usuario_id: str) -> dict | None:
    import json

    from app.queue_conn import redis_conn

    valor = redis_conn.get(CLAVE_ZIP_MASIVO.format(usuario_id=usuario_id))
    return json.loads(valor) if valor else None


def _anotar_zip_masivo(usuario_id: str, estado: dict) -> None:
    import json

    from app.queue_conn import redis_conn

    redis_conn.set(CLAVE_ZIP_MASIVO.format(usuario_id=usuario_id), json.dumps(estado), ex=VIDA_ZIP_ANUAL_SEG)


def carpeta_de_empresa(ruc: str, razon_social: str) -> str:
    """"20100000001 EMPRESA DEMO SAC": sin caracteres que Windows no acepta en una carpeta."""
    nombre = " ".join(_RARO_EN_CARPETA.sub(" ", razon_social or "").split()).strip(" .")[:60].strip(" .")
    return f"{ruc} {nombre}".strip()


def pedir_zip_masivo(db: Session, usuario_id: str, empresas: list[tuple[str, str]], desde: str, hasta: str,
                     libro: str | None, tipos: tuple[str, ...], resumen: bool = True) -> dict:
    """
    Encola el ZIP con lo ya bajado de todas esas empresas ((ruc, razon social),
    una carpeta por empresa) en esos meses. Si ya hay uno igual armandose o listo, lo devuelve.
    """
    from app.queue_conn import cola_comprobantes

    periodos = periodos_entre(desde, hasta)
    hasta = periodos[-1]
    unicas = sorted({ruc: nombre for ruc, nombre in empresas}.items(), key=lambda e: e[1])
    rucs = [r for r, _ in unicas]
    actual = estado_zip_masivo(usuario_id)
    pedido = {"desde": desde, "hasta": hasta, "libro": libro or "", "tipos": ",".join(tipos), "resumen": resumen,
              "rucs": ",".join(rucs)}
    if actual and {k: actual.get(k) for k in pedido} == pedido and actual["estado"] in ("en_cola", "armando", "listo"):
        if actual["estado"] != "listo" or os.path.exists(actual.get("ruta") or ""):
            return actual
    total = db.query(CpeComprobante).filter(CpeComprobante.ruc.in_(rucs), CpeComprobante.periodo.in_(periodos))
    if libro:
        total = total.filter(CpeComprobante.libro == libro)
    estado = {**pedido, "anio": int(desde[:4]), "empresas": len(unicas), "estado": "en_cola", "hechos": 0,
              "total": total.count(), "creado": _ahora().isoformat()}
    _anotar_zip_masivo(usuario_id, estado)
    cola_comprobantes.enqueue(armar_zip_masivo, usuario_id, [list(e) for e in unicas], desde, hasta, libro,
                              pedido["tipos"], resumen, job_timeout=3 * 60 * 60, at_front=True)
    return estado


def armar_zip_masivo(usuario_id: str, empresas: list[list[str]], desde: str, hasta: str, libro: str | None,
                     tipos: str, resumen: bool = True) -> dict:
    """Trabajo en segundo plano: un ZIP con una carpeta por empresa (y por mes si son varios)."""
    import uuid

    elegidos = tipos_de_archivo(tipos)
    rango = texto_rango(desde, hasta)
    estado = estado_zip_masivo(usuario_id) or {"desde": desde, "hasta": hasta, "anio": int(desde[:4]), "libro": libro or "",
                                                "tipos": ",".join(elegidos), "resumen": resumen, "total": 0,
                                                "empresas": len(empresas)}
    carpeta = carpeta_exportaciones()
    _limpiar_exportaciones(carpeta)
    ruta = os.path.join(carpeta, f"cpe-todas-{desde}-{hasta}-{uuid.uuid4().hex}.zip")
    estado.update(estado="armando", hechos=0, empresas_hechas=0)
    _anotar_zip_masivo(usuario_id, estado)

    def avance(hechos: int):
        estado["hechos"] = hechos
        _anotar_zip_masivo(usuario_id, estado)

    periodos = periodos_entre(desde, hasta)
    db = SessionLocal()
    archivos, hechos, con_archivos = 0, 0, 0
    try:
        with open(ruta, "wb") as destino, zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as z:
            puestos: dict[str, str] = {}
            for i, (ruc, nombre) in enumerate(empresas, 1):
                n, hechos = _volcar_ruc(z, puestos, db, ruc, periodos, libro, elegidos, resumen,
                                        f"{carpeta_de_empresa(ruc, nombre)}/", avance, hechos)
                archivos += n
                con_archivos += int(n > 0)
                estado["empresas_hechas"] = i
                avance(hechos)
    except Exception as e:
        logger.exception(f"ZIP de todas las empresas ({rango}) de {usuario_id}: falló")
        if os.path.exists(ruta):
            os.remove(ruta)
        estado.update(estado="error", error=str(e)[:300])
        _anotar_zip_masivo(usuario_id, estado)
        raise
    finally:
        db.close()
    if not archivos:
        os.remove(ruta)
        estado.update(estado="vacio")
    else:
        parte = {"RVIE": " ventas", "RCE": " compras"}.get(libro or "", "")
        estado.update(estado="listo", ruta=ruta, archivos=archivos, tamano=os.path.getsize(ruta),
                      empresas_con_archivos=con_archivos, nombre=f"Comprobantes de todas las empresas {rango}{parte}.zip")
    _anotar_zip_masivo(usuario_id, estado)
    return {k: v for k, v in estado.items() if k != "ruta"}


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
    sin_sunat, sin_sustento (manuales sin PDF adjunto) y anulados (de baja o
    anulados en SUNAT, que no se bajan). Solo lee.
    """
    if not rucs:
        return {}
    vacio = {"total": 0, "listos": 0, "por_bajar": 0, "a_pedido": 0, "sin_sunat": 0, "sin_sustento": 0, "anulados": 0}
    resultado = {r: dict(vacio) for r in rucs}
    del_mes = db.query(CpeComprobante).filter(CpeComprobante.ruc.in_(rucs), CpeComprobante.periodo == periodo)
    anulado = func.coalesce(CpeComprobante.estado_sunat, "").in_(ANULADOS)
    anulados = dict(
        del_mes.filter(CpeComprobante.estado_consulta.in_(("ok", "reporte")), anulado)
        .with_entities(CpeComprobante.ruc, func.count(CpeComprobante.id))
        .group_by(CpeComprobante.ruc)
        .all()
    )
    incompletos = dict(
        del_mes.filter(
            CpeComprobante.estado_consulta == "ok", ~anulado,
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
    for ruc, n in anulados.items():
        resultado[ruc]["listos"] -= n
        resultado[ruc]["anulados"] += n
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


def actividad_por_ruc(db: Session, rucs: list[str], periodo: str) -> dict[str, dict]:
    """
    Panel: que esta pasando ahora con cada RUC. actividad: "trabajando" (la
    cadena lo esta bajando), "en_cola" (la cadena esta viva y tiene algo por
    bajar o un pedido masivo), "pausa" (SUNAT no dejo entrar) o None; y el
    estado del pedido masivo de boletas del mes.
    """
    from app.queue_conn import redis_conn

    if not rucs:
        return {}
    cadena = bool(redis_conn.exists(CLAVE_CADENA))
    trabajando = _texto_redis(redis_conn.get(CLAVE_TRABAJANDO)) if cadena else ""
    masivos = {_texto_redis(e) for e in redis_conn.smembers(CLAVE_MASIVOS)}
    con_masivo = {e.partition(":")[0] for e in masivos}
    con_pendientes = set()
    if cadena:
        con_pendientes = {r for (r,) in _pendientes(db, None).filter(CpeComprobante.ruc.in_(rucs))
                          .with_entities(CpeComprobante.ruc).distinct()}
    resultado = {}
    for ruc in rucs:
        if redis_conn.exists(CLAVE_PAUSA.format(ruc=ruc)):
            actividad = "pausa"
        elif ruc == trabajando:
            actividad = "trabajando"
        elif cadena and (ruc in con_pendientes or ruc in con_masivo):
            actividad = "en_cola"
        else:
            actividad = None
        masivo_estado = None
        if f"{ruc}:{periodo}" in masivos:
            masivo_estado = "preparando" if redis_conn.exists(CLAVE_PEDIDO.format(ruc=ruc, periodo=periodo)) else "en_cola"
        resultado[ruc] = {"actividad": actividad, "masivo_estado": masivo_estado}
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
