"""
Modulo Guias de remision (PLAN_GUIAS_DE_REMISION.md, Fase 1): guias de
remision electronicas (GRE) emitidas y recibidas por RUC, con su PDF y su XML
bajados de la Consulta de GRE de SUNAT (app/gre_sunat.py).

- La lista NO sale del SIRE (las guias no estan ahi): se lee de la busqueda
  masiva de SUNAT por mes (leer_lista_mes), en tramos de 15 dias; si un tramo
  pasa de 100 guias se parte en dias, luego en bloques de 4 horas, luego por
  serie y, si aun asi pasa, se completa por barrido de numeros de esa serie.
  Las recibidas se parten por emisor conocido y luego por su serie.
- Cada guia se guarda UNA vez por RUC (como los comprobantes). Las propias
  (emisor = receptor) salen en emitidas y recibidas: quedan como "emitida".
- Guias de baja (codEstado "02"): no se bajan sus archivos.
- El robot es el mismo eslabon de la cadena de comprobantes (cpe.procesar_pendientes):
  por cada RUC, primero sus comprobantes y luego sus guias.
- Los meses desde DESDE_HISTORICO se leen una vez; los MESES_NOCTURNO ultimos,
  cada noche (encolar_nocturno). "Traer de SUNAT" de una empresa (pedir_traer)
  pone su mes adelante.
"""
import hashlib
import logging
import time
from calendar import monthrange
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.almacenamiento import AlmacenamientoError, guardar_bytes
from app.cpe_sunat import ErrorCpe, ErrorIngreso, NoExiste, TokenVencido
from app.database import SessionLocal
from app.gre_sunat import RANGOS_HORAS, ClienteGre, Saturado, obtener_token_gre
from app.hora_peru import hoy_peru
from app.inicio_actividades import inicio_del_ruc
from app.models import Empresa, GreArchivo, GreGuia, GreLista, LiquidacionEmpresa, Tenant

logger = logging.getLogger("app.gre")

DESDE_HISTORICO = "2026-01"  # decision del usuario (07/12/2026)
MESES_NOCTURNO = 2
TIPOS = ("09", "31")  # remitente, transportista
ARCHIVOS = ("pdf", "xml")  # SUNAT no entrega el CDR de las guias
MAX_INTENTOS = 5
PAUSA_ENTRE_GUIAS_SEG = 0.3
MAX_FALLAS_BARRIDO = 15  # numeros seguidos que no existen: se termino la serie
BAJA = "02"
ESTADOS_SUNAT = {"01": "Emitida", "02": "Baja", "03": "No conformidad"}
SIN_ARCHIVO_BAJA = "Guía de baja en SUNAT: no se baja para no confundir el análisis"
CLAVE_LISTAS = "gre:listas"  # "ruc:periodo" con la lista por leer en SUNAT
CLAVE_TRABAJANDO = "gre:trabajando"  # RUC cuyas guias esta bajando la cadena (para el panel)
VIDA_TOKEN_SEG = 55 * 60

_tokens: dict[str, tuple[str, float]] = {}


def _ahora() -> datetime:
    return datetime.now(timezone.utc)


def _texto_redis(valor) -> str:
    return valor.decode() if isinstance(valor, bytes) else (valor or "")


def _descargable(estado: str, intentos: int) -> bool:
    return estado == "pendiente" or (estado == "error" and intentos < MAX_INTENTOS)


def _periodo_desde(meses: int, hoy: date | None = None) -> str:
    hoy = hoy or hoy_peru()
    a, m = hoy.year, hoy.month - (meses - 1)
    while m < 1:
        a, m = a - 1, m + 12
    return f"{a}-{m:02d}"


def periodos_desde(desde: str, hoy: date | None = None) -> list[str]:
    """Los meses desde `desde` (AAAA-MM) hasta el actual."""
    hoy = hoy or hoy_peru()
    a, m = int(desde[:4]), int(desde[5:7])
    salida = []
    while (a, m) <= (hoy.year, hoy.month):
        salida.append(f"{a}-{m:02d}")
        a, m = (a + 1, 1) if m == 12 else (a, m + 1)
    return salida


def identificador(g: GreGuia) -> str:
    return f"{g.ruc_emisor}-{g.tipo}-{g.serie}-{g.numero}"


def es_baja(g: GreGuia) -> bool:
    return (g.estado_sunat or "") == BAJA


def _fecha_hora(texto: str | None) -> tuple[date | None, str]:
    """'29/11/2026 20:56' (lista) o '2026-11-29T20:56:38' (detalle) -> (fecha, 'hh:mm')."""
    texto = (texto or "").strip()
    try:
        if "/" in texto[:10]:
            return datetime.strptime(texto[:10], "%d/%m/%Y").date(), texto[11:16]
        if texto:
            return date.fromisoformat(texto[:10]), texto[11:16]
    except ValueError:
        pass
    return None, ""


# ---------------------------------------------------------------- permiso

def credencial_del_ruc(db: Session, ruc: str):
    from app.cpe import credencial_del_ruc as credencial

    return credencial(db, ruc)


def cliente_del_ruc(db: Session, ruc: str, renovar: bool = False) -> ClienteGre:
    """ClienteGre con un token vigente (reutiliza el del proceso si no vencio). Lanza ErrorIngreso."""
    guardado = _tokens.get(ruc)
    if guardado and not renovar and guardado[1] > time.time():
        return ClienteGre(guardado[0])
    cred = credencial_del_ruc(db, ruc)
    if not cred:
        raise ErrorIngreso("No hay una Clave SOL validada para este RUC")
    token = obtener_token_gre(ruc, *cred)
    _tokens[ruc] = (token, time.time() + VIDA_TOKEN_SEG)
    return ClienteGre(token)


# ---------------------------------------------------------------- guardar lo que dice SUNAT

def _marcar_baja(g: GreGuia, ahora: datetime) -> bool:
    """Deja como "anulado" los archivos aun no bajados de una guia de baja. True si cambio alguno."""
    cambio = False
    for a in g.archivos:
        if a.estado not in ("ok", "anulado"):
            a.estado, a.error, a.actualizado_en = "anulado", SIN_ARCHIVO_BAJA, ahora
            cambio = True
    return cambio


def _nueva(ruc: str, ruc_emisor: str, ruc_receptor: str, tipo: str, serie: str, numero: str,
           fecha: date | None, hora: str, estado: str, des_estado: str) -> GreGuia:
    emitida = ruc_emisor == ruc
    g = GreGuia(
        ruc=ruc, rol="emitida" if emitida else "recibida", propia=emitida and ruc_receptor == ruc,
        ruc_emisor=ruc_emisor, ruc_receptor=ruc_receptor[:15], tipo=tipo, serie=serie.upper(), numero=numero,
        periodo=f"{fecha:%Y-%m}" if fecha else "", fecha_emision=fecha, hora_emision=hora,
        estado_sunat=estado[:4], des_estado=des_estado[:120], datos={}, estado_consulta="pendiente",
    )
    g.archivos = [GreArchivo(tipo=t, estado="pendiente") for t in ARCHIVOS]
    if es_baja(g):
        _marcar_baja(g, _ahora())
    return g


def _desde_detalle(g: GreGuia, datos: dict) -> None:
    """Completa la guia con su detalle de SUNAT."""
    emision = datos.get("emision") or {}
    traslado = datos.get("traslado") or {}
    fecha, hora = _fecha_hora(emision.get("fecEmision"))
    if fecha:
        g.fecha_emision, g.hora_emision, g.periodo = fecha, hora, f"{fecha:%Y-%m}"
    g.fecha_traslado = _fecha_hora(traslado.get("fecInicioTraslado"))[0]
    motivo = traslado.get("desMotivoTraslado") or ""
    if traslado.get("desMotivoTrasladoOtros"):
        motivo = f"{motivo}: {traslado['desMotivoTrasladoOtros']}".strip(": ")
    g.motivo = " ".join(str(motivo).split())[:120]
    if g.rol == "emitida":
        g.nombre_contraparte = str((datos.get("receptor") or {}).get("desNombre") or "")[:200]
        g.ruc_receptor = str((datos.get("receptor") or {}).get("numDocIdentidad") or g.ruc_receptor)[:15]
    else:
        g.nombre_contraparte = str((datos.get("emisor") or {}).get("desNombre") or "")[:200]
    if datos.get("codEstado"):
        g.estado_sunat = str(datos["codEstado"])[:4]
        g.des_estado = str(datos.get("desEstado") or ESTADOS_SUNAT.get(g.estado_sunat, ""))[:120]
    g.datos = datos


def _desde_item(db: Session, ruc: str, item: dict) -> tuple[GreGuia | None, bool]:
    """
    Guarda (sin commit) una guia de la lista de SUNAT. Devuelve (guia, nueva).
    Si ya estaba, actualiza su estado (pudo darse de baja).
    """
    tipo = str(item.get("codCpe") or "")
    serie = str(item.get("numSerie") or "").upper()
    numero = str(item.get("numCpe") or "").lstrip("0") or "0"
    ruc_emisor = str(item.get("rucEmisor") or "")
    if tipo not in TIPOS or not serie or not ruc_emisor:
        return None, False
    estado = str(item.get("codEstado") or "")
    des = str(item.get("desEstado") or "")
    if item.get("desSubEstado"):
        des = f"{des} - {item['desSubEstado']}".strip()
    existente = db.query(GreGuia).filter_by(ruc=ruc, ruc_emisor=ruc_emisor, tipo=tipo, serie=serie, numero=numero).first()
    if existente:
        if estado and estado != existente.estado_sunat:
            existente.estado_sunat, existente.des_estado = estado[:4], " ".join(des.split())[:120]
            if es_baja(existente):
                _marcar_baja(existente, _ahora())
        return existente, False
    fecha, hora = _fecha_hora(item.get("fecEmision"))
    g = _nueva(ruc, ruc_emisor, str(item.get("rucReceptor") or ""), tipo, serie, numero, fecha, hora, estado,
               " ".join(des.split()))
    db.add(g)
    return g, True


# ---------------------------------------------------------------- lista del mes

def _consultas(ruc: str) -> list[tuple[str, str, str]]:
    """(tipo, emisor, receptor) de cada busqueda: emitidas y recibidas de remitente y transportista."""
    return [(t, ruc, "") for t in TIPOS] + [(t, "", ruc) for t in TIPOS]


def _series_de(db: Session, ruc: str, tipo: str, items: list[dict], emisor: str | None = None) -> list[str]:
    """Series que uso el emisor (el RUC si no se dice) en guias de ese tipo del RUC (guardadas o vistas en esta lectura)."""
    emisor = emisor or ruc
    series = {s for (s,) in db.query(GreGuia.serie).filter(
        GreGuia.ruc == ruc, GreGuia.ruc_emisor == emisor, GreGuia.tipo == tipo).distinct()}
    series |= {str(i.get("numSerie") or "").upper() for i in items
               if i.get("rucEmisor") == emisor and i.get("codCpe") == tipo}
    return sorted(s for s in series if s)


def _emisores_de(db: Session, ruc: str, tipo: str, items: list[dict]) -> list[str]:
    """Quienes le mandaron guias de ese tipo al RUC (guardadas o vistas en esta lectura)."""
    emisores = {e for (e,) in db.query(GreGuia.ruc_emisor).filter(
        GreGuia.ruc == ruc, GreGuia.rol == "recibida", GreGuia.tipo == tipo).distinct()}
    emisores |= {str(i.get("rucEmisor") or "") for i in items if i.get("codCpe") == tipo and i.get("rucEmisor") != ruc}
    return sorted(e for e in emisores if e)


class _Lectura:
    """Lo que junta la lectura de un mes: items de la lista y tramos que pasaron de 100 aun por serie."""

    def __init__(self):
        self.items: list[dict] = []
        self.saturados: list[tuple] = []  # (dia, rango, tipo, emisor, receptor, serie)


def _leer(cliente: ClienteGre, db: Session, ruc: str, lectura: _Lectura, tipo: str, emisor: str, receptor: str,
          dias: list[date], rango: str = "", serie: str = "") -> None:
    try:
        lectura.items += cliente.lista(f"{dias[0]:%Y-%m-%d}", f"{dias[-1]:%Y-%m-%d}", tipo, emisor, receptor,
                                       serie, rango)
        return
    except Saturado:
        pass
    if len(dias) > 1:
        medio = len(dias) // 2
        _leer(cliente, db, ruc, lectura, tipo, emisor, receptor, dias[:medio], rango, serie)
        _leer(cliente, db, ruc, lectura, tipo, emisor, receptor, dias[medio:], rango, serie)
        return
    if not rango:
        for r in RANGOS_HORAS:
            _leer(cliente, db, ruc, lectura, tipo, emisor, receptor, dias, r, serie)
        return
    if not serie and emisor and not receptor:
        series = _series_de(db, ruc, tipo, lectura.items)
        for s in series:
            _leer(cliente, db, ruc, lectura, tipo, emisor, receptor, dias, rango, s)
        if series:
            return
    # Recibidas: se parte por cada emisor conocido y luego por sus series (no hay barrido de guias ajenas).
    if receptor and not emisor:
        emisores = _emisores_de(db, ruc, tipo, lectura.items)
        for e in emisores:
            _leer(cliente, db, ruc, lectura, tipo, e, receptor, dias, rango, "")
        if emisores:
            return
    if receptor and emisor and not serie:
        series = _series_de(db, ruc, tipo, lectura.items, emisor)
        for s in series:
            _leer(cliente, db, ruc, lectura, tipo, emisor, receptor, dias, rango, s)
        if series:
            return
    lectura.saturados.append((dias[0], rango, tipo, emisor, receptor, serie))


def _barrido(db: Session, cliente: ClienteGre, ruc: str, tipo: str, serie: str, dia: date, hasta: float) -> int:
    """
    Completa una serie emitida por el RUC alrededor de un dia con mas de 100
    guias en un bloque de 4 horas: pide guia por guia desde la ultima conocida
    anterior a ese dia hasta pasar el dia o MAX_FALLAS_BARRIDO numeros seguidos
    que no existen. Devuelve cuantas guias nuevas encontro.
    """
    conocidas = {int(n): f for n, f in db.query(GreGuia.numero, GreGuia.fecha_emision).filter(
        GreGuia.ruc == ruc, GreGuia.ruc_emisor == ruc, GreGuia.tipo == tipo, GreGuia.serie == serie) if n.isdigit()}
    anteriores = [n for n, f in conocidas.items() if f and f < dia]
    if not anteriores:
        logger.warning(f"Guías de {ruc}: la serie {serie} pasa de 100 el {dia} y no hay de dónde empezar el barrido")
        return 0
    numero, fallas, nuevas = max(anteriores), 0, 0
    while fallas < MAX_FALLAS_BARRIDO and time.time() < hasta:
        numero += 1
        if numero in conocidas:
            if conocidas[numero] and conocidas[numero] > dia:
                break
            fallas = 0
            continue
        try:
            datos = cliente.guia(f"{ruc}-{tipo}-{serie}-{numero}")
        except NoExiste:
            fallas += 1
            continue
        fallas = 0
        receptor = str((datos.get("receptor") or {}).get("numDocIdentidad") or "")
        fecha, hora = _fecha_hora((datos.get("emision") or {}).get("fecEmision"))
        g = _nueva(ruc, ruc, receptor, tipo, serie, str(numero), fecha, hora, str(datos.get("codEstado") or ""),
                   str(datos.get("desEstado") or ""))
        _desde_detalle(g, datos)
        g.estado_consulta, g.consultado_en = "ok", _ahora()
        if es_baja(g):
            _marcar_baja(g, _ahora())
        db.add(g)
        db.commit()
        nuevas += 1
        conocidas[numero] = fecha
        if fecha and fecha > dia:
            break
    return nuevas


def leer_lista_mes(db: Session, cliente: ClienteGre, ruc: str, periodo: str, hasta: float | None = None,
                   hoy: date | None = None) -> dict:
    """
    Lee de SUNAT la lista de guias del RUC en ese mes (emitidas y recibidas,
    remitente y transportista), guarda las nuevas y actualiza el estado de las
    que ya estaban. Commitea. Lanza TokenVencido / ErrorCpe para el llamador.
    """
    hoy = hoy or hoy_peru()
    hasta = hasta or time.time() + 30 * 60
    anio, mes = int(periodo[:4]), int(periodo[5:7])
    if (anio, mes) > (hoy.year, hoy.month):
        return {"periodo": periodo, "nuevas": 0, "guias": 0, "saturados": 0, "completa": True}
    ultimo = hoy.day if (anio, mes) == (hoy.year, hoy.month) else monthrange(anio, mes)[1]
    lectura = _Lectura()
    for tipo, emisor, receptor in _consultas(ruc):
        for ini, fin in ((1, min(15, ultimo)), (16, ultimo)):
            if ini > fin:
                continue
            _leer(cliente, db, ruc, lectura, tipo, emisor, receptor,
                  [date(anio, mes, d) for d in range(ini, fin + 1)])
    nuevas = 0
    for item in lectura.items:
        g, nueva = _desde_item(db, ruc, item)
        nuevas += int(nueva)
        if nueva:
            db.flush()  # la misma guia propia viene en emitidas y en recibidas
    db.commit()
    barridas, hechos = 0, set()
    for dia, _rango, tipo, emisor, receptor, serie in lectura.saturados:
        if (dia, tipo, emisor, serie) in hechos:
            continue
        hechos.add((dia, tipo, emisor, serie))
        if emisor and serie and not receptor:
            barridas += _barrido(db, cliente, ruc, tipo, serie, dia, hasta)
        else:
            logger.warning(f"Guías de {ruc}: más de 100 el {dia} (tipo {tipo}, emisor {emisor or '-'}, serie {serie or '-'}) "
                           "sin forma de acotar; quedan sin leer")
    guias = db.query(GreGuia).filter(GreGuia.ruc == ruc, GreGuia.periodo == periodo).count()
    fila = db.query(GreLista).filter_by(ruc=ruc, periodo=periodo).first()
    if not fila:
        fila = GreLista(ruc=ruc, periodo=periodo)
        db.add(fila)
    fila.leida_en, fila.guias, fila.saturados = _ahora(), guias, len(lectura.saturados)
    db.commit()
    # Si un barrido se corto por tiempo, la lista se vuelve a leer en el proximo eslabon (lo ya guardado no se repite).
    completa = not lectura.saturados or time.time() < hasta
    return {"periodo": periodo, "nuevas": nuevas + barridas, "guias": guias, "saturados": len(lectura.saturados),
            "completa": completa}


# ---------------------------------------------------------------- archivos

def _guardar(g: GreGuia, a: GreArchivo, contenido: bytes) -> None:
    nombre = f"{identificador(g)}.{a.tipo}"
    a.referencia = guardar_bytes(f"gre/{g.ruc}/{g.periodo}/{nombre}", contenido)
    a.nombre, a.tamano = nombre, len(contenido)
    a.sha256 = hashlib.sha256(contenido).hexdigest()
    a.estado, a.error = "ok", None


def _fallo(obj, e: Exception) -> None:
    obj.intentos += 1
    obj.error = str(e)[:500]
    if isinstance(obj, GreArchivo):
        obj.estado = "error"
    else:
        obj.estado_consulta = "error"


def procesar_guia(db: Session, cliente: ClienteGre, g: GreGuia) -> bool:
    """
    Baja lo que le falte a la guia (datos, PDF y XML) y commitea. Deja pasar
    TokenVencido. True si algo quedo resuelto.
    """
    ident = identificador(g)
    ahora = _ahora()
    avanzo = False
    if _descargable(g.estado_consulta, g.intentos):
        try:
            _desde_detalle(g, cliente.guia(ident))
            g.estado_consulta, g.error, g.consultado_en = "ok", None, ahora
            avanzo = True
        except NoExiste as e:
            g.estado_consulta, g.error, g.consultado_en = "no_existe", str(e)[:500], ahora
            avanzo = True
            for a in g.archivos:
                if a.estado != "ok":
                    a.estado, a.actualizado_en = "no_existe", ahora
        except TokenVencido:
            raise
        except ErrorCpe as e:
            _fallo(g, e)
        if g.estado_consulta != "ok":
            db.commit()
            return avanzo
    if es_baja(g):
        avanzo = _marcar_baja(g, ahora) or avanzo
        db.commit()
        return avanzo
    qr = str(((g.datos or {}).get("emision") or {}).get("desQr") or "")
    for a in g.archivos:
        if not _descargable(a.estado, a.intentos):
            continue
        a.actualizado_en = ahora
        try:
            try:
                contenido = cliente.archivo(ident, a.tipo)
            except (NoExiste, ErrorCpe):
                if a.tipo != "pdf" or not qr:
                    raise
                contenido = cliente.pdf_por_qr(qr)  # respaldo: el PDF del QR no pide permiso
            _guardar(g, a, contenido)
            avanzo = True
        except NoExiste as e:
            a.estado, a.error = "no_existe", str(e)[:500]
            avanzo = True
        except TokenVencido:
            raise
        except (ErrorCpe, AlmacenamientoError) as e:
            _fallo(a, e)
    db.commit()
    return avanzo


def _pendientes(db: Session, ruc: str | None = None):
    """Guias con datos o archivos por bajar."""
    con_archivos = db.query(GreArchivo.guia_id).filter(
        or_(GreArchivo.estado == "pendiente", (GreArchivo.estado == "error") & (GreArchivo.intentos < MAX_INTENTOS))
    )
    q = db.query(GreGuia).filter(
        or_(
            GreGuia.estado_consulta == "pendiente",
            (GreGuia.estado_consulta == "error") & (GreGuia.intentos < MAX_INTENTOS),
            (GreGuia.estado_consulta == "ok") & GreGuia.id.in_(con_archivos),
        ),
    )
    if ruc:
        q = q.filter(GreGuia.ruc == ruc)
    return q


# ---------------------------------------------------------------- listas por leer (Redis)

def listas_marcadas(ruc: str | None = None) -> list[tuple[str, str]]:
    """(ruc, periodo) con la lista por leer, el mes mas reciente primero."""
    from app.queue_conn import redis_conn

    pares = [tuple(_texto_redis(m).split(":", 1)) for m in redis_conn.smembers(CLAVE_LISTAS)]
    pares = [(r, p) for r, p in pares if not ruc or r == ruc]
    return sorted(pares, key=lambda x: (x[0], x[1]), reverse=True)


def marcar_lista(ruc: str, periodo: str) -> None:
    from app.queue_conn import redis_conn

    redis_conn.sadd(CLAVE_LISTAS, f"{ruc}:{periodo}")


def anotar_listas(db: Session, rucs: list[str], hoy: date | None = None) -> int:
    """Marca las listas por leer: los meses nunca leidos desde DESDE_HISTORICO y los MESES_NOCTURNO ultimos."""
    recientes = _periodo_desde(MESES_NOCTURNO, hoy)
    meses = periodos_desde(DESDE_HISTORICO, hoy)
    marcadas = 0
    for ruc in rucs:
        leidas = {p for (p,) in db.query(GreLista.periodo).filter(GreLista.ruc == ruc)}
        # Nada antes del inicio de actividades (app/inicio_actividades.py).
        inicio = inicio_del_ruc(db, ruc)
        desde = f"{inicio.year:04d}-{inicio.month:02d}" if inicio else ""
        for periodo in meses:
            if periodo < desde:
                continue
            if periodo not in leidas or periodo >= recientes:
                marcar_lista(ruc, periodo)
                marcadas += 1
    return marcadas


def rucs_del_modulo(db: Session) -> list[str]:
    """RUC con la Liquidacion en vivo activada en algun estudio y la Clave SOL validada (como Comprobantes)."""
    return sorted({
        r for (r,) in db.query(Empresa.ruc)
        .join(Tenant, Tenant.id == Empresa.tenant_id)
        .join(LiquidacionEmpresa, LiquidacionEmpresa.empresa_id == Empresa.id)
        .filter(Empresa.activo.is_(True), Tenant.activo.is_(True), LiquidacionEmpresa.activa.is_(True),
                Empresa.clave_sol_validada_en.isnot(None))
    })


# ---------------------------------------------------------------- robot (eslabon de la cadena de comprobantes)

def _en_pausa(ruc: str) -> bool:
    from app.cpe import CLAVE_PAUSA
    from app.queue_conn import redis_conn

    return bool(redis_conn.exists(CLAVE_PAUSA.format(ruc=ruc)))


def rucs_con_trabajo(db: Session) -> set[str]:
    """RUC con guias por bajar o listas por leer (sin pausa por clave)."""
    rucs = {r for (r,) in _pendientes(db).with_entities(GreGuia.ruc).distinct()} | {r for r, _ in listas_marcadas()}
    return {r for r in rucs if not _en_pausa(r)}


def tiene_trabajo(db: Session, ruc: str) -> bool:
    return bool(listas_marcadas(ruc)) or _pendientes(db, ruc).first() is not None


def procesar_ruc(db: Session, ruc: str, hasta: float) -> dict:
    """Lee las listas marcadas del RUC y baja sus guias pendientes hasta el instante `hasta`."""
    from app.cpe import CLAVE_PAUSA, PAUSA_SIN_INGRESO_SEG, _cede_el_turno
    from app.queue_conn import redis_conn

    listas, hechos, avances, cliente, vistos = [], 0, 0, None, set()

    def con_permiso(funcion, *args):
        nonlocal cliente
        try:
            return funcion(cliente, *args)
        except TokenVencido:
            db.rollback()
            cliente = cliente_del_ruc(db, ruc, renovar=True)
            return funcion(cliente, *args)

    redis_conn.set(CLAVE_TRABAJANDO, ruc, ex=int(max(hasta - time.time(), 0)) + 5 * 60)
    try:
        cliente = cliente_del_ruc(db, ruc)
        for _, periodo in listas_marcadas(ruc):
            if time.time() >= hasta or _cede_el_turno(ruc):
                break
            try:
                leida = con_permiso(lambda c, p: leer_lista_mes(db, c, ruc, p, hasta), periodo)
                listas.append(leida)
                if leida["completa"]:
                    redis_conn.srem(CLAVE_LISTAS, f"{ruc}:{periodo}")
            except ErrorCpe as e:  # SUNAT no respondio: la lista queda marcada para el proximo eslabon
                db.rollback()
                logger.warning(f"Guías de {ruc} {periodo}: no se pudo leer la lista ({e})")
        while time.time() < hasta and not _cede_el_turno(ruc):
            q = _pendientes(db, ruc)
            if vistos:
                q = q.filter(GreGuia.id.not_in(vistos))
            lote = q.order_by(GreGuia.fecha_emision.desc()).limit(20).all()
            if not lote:
                break
            for g in lote:
                if time.time() >= hasta:
                    break
                vistos.add(g.id)
                avanzo = con_permiso(lambda c, x: procesar_guia(db, c, x), g)
                hechos += 1
                avances += int(avanzo)
                time.sleep(PAUSA_ENTRE_GUIAS_SEG)
    except (ErrorIngreso, TokenVencido) as e:
        db.rollback()
        logger.warning(f"Guías de {ruc}: no se pudo entrar a SUNAT ({e}); se salta unas horas")
        redis_conn.set(CLAVE_PAUSA.format(ruc=ruc), "1", ex=PAUSA_SIN_INGRESO_SEG)
        return {"ruc": ruc, "guias": True, "hechos": hechos, "avances": avances, "error": str(e)}
    finally:
        redis_conn.delete(CLAVE_TRABAJANDO)
    nuevas = sum(x["nuevas"] for x in listas)
    logger.info(f"Guías de {ruc}: {len(listas)} listas leídas ({nuevas} nuevas), {hechos} procesadas, "
                f"{avances} resueltas ({cliente.llamadas if cliente else 0} llamadas)")
    return {"ruc": ruc, "guias": True, "listas": len(listas), "nuevas": nuevas, "hechos": hechos,
            "avances": avances + len(listas)}


def encolar_nocturno() -> dict:
    """Cada noche: marca las listas por leer de los RUC del modulo y arranca la cadena si hay algo."""
    from app.cpe import iniciar_cadena

    db = SessionLocal()
    try:
        rucs = rucs_del_modulo(db)
        marcadas = anotar_listas(db, rucs)
        pendientes = _pendientes(db).count()
    finally:
        db.close()
    encolada = iniciar_cadena() if (marcadas or pendientes) else False
    return {"rucs": len(rucs), "listas": marcadas, "pendientes": pendientes, "cadena_encolada": encolada}


# ---------------------------------------------------------------- pantalla

def avance_del_mes(db: Session, ruc: str, periodo: str) -> dict:
    """Cuantas guias del mes quedan por bajar, si la lista esta por leer y si la cadena trabaja."""
    from app.cpe import CLAVE_CADENA
    from app.queue_conn import redis_conn

    pendientes = _pendientes(db, ruc).filter(GreGuia.periodo == periodo).count()
    leyendo = (ruc, periodo) in set(listas_marcadas(ruc))
    lista = db.query(GreLista).filter_by(ruc=ruc, periodo=periodo).first()
    sin_ingreso = _en_pausa(ruc)
    cadena = bool(redis_conn.exists(CLAVE_CADENA))
    return {"pendientes": pendientes, "leyendo_lista": leyendo, "lista_leida_en": lista.leida_en if lista else None,
            "bajando": bool((pendientes or leyendo) and cadena and not sin_ingreso), "sin_ingreso": sin_ingreso}


def pedir_traer(db: Session, ruc: str, periodo: str) -> dict:
    """
    "Traer de SUNAT" de una empresa: vuelve a leer la lista del mes, reintenta
    lo que quedo en error y arranca la cadena con este RUC primero.
    """
    from app.cpe import CLAVE_PRIORIDAD, VIDA_PRIORIDAD_SEG, iniciar_cadena
    from app.queue_conn import redis_conn

    del_mes = db.query(GreGuia).filter(GreGuia.ruc == ruc, GreGuia.periodo == periodo)
    for g in del_mes.filter(GreGuia.estado_consulta == "error"):
        g.estado_consulta, g.intentos = "pendiente", 0
    ids = del_mes.with_entities(GreGuia.id)
    for a in db.query(GreArchivo).filter(GreArchivo.guia_id.in_(ids), GreArchivo.estado == "error"):
        a.estado, a.intentos = "pendiente", 0
    db.commit()
    marcar_lista(ruc, periodo)
    redis_conn.sadd(CLAVE_PRIORIDAD, ruc)
    redis_conn.expire(CLAVE_PRIORIDAD, VIDA_PRIORIDAD_SEG)
    iniciar_cadena()
    return avance_del_mes(db, ruc, periodo)
