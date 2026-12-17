"""
Padrones publicos de SUNAT y tipo de cambio (PLAN_MODULO_SIRE.md, fase E).

SUNAT publica sin clave ni captcha (verificado el 17-dic-2026 desde el servidor):

  - padron reducido del RUC (www2.sunat.gob.pe/padron_reducido_ruc.zip, ~400 MB, 1.6 GB de texto,
    se actualiza cada dia ~07:45 UTC): RUC|NOMBRE|ESTADO|CONDICION DE DOMICILIO|... Se guarda solo
    lo de los RUC que aparecen en los registros del SIRE y de las propias empresas.
  - agentes de retencion, de percepcion (venta interna y los demas) y buenos contribuyentes
    (www.sunat.gob.pe/descarga/...): Ruc|Nombre/Razon|A partir del|Resolucion|
  - sujetos sin capacidad operativa (SSCO) y sus vinculados (Excel en padronesnotificaciones).
  - el tipo de cambio del dia (www.sunat.gob.pe/a/txt/tipoCambio.txt: "dd/mm/aaaa|compra|venta|").
    Solo el de hoy: el historico se arma guardandolo cada dia y, para fechas anteriores, con el
    que repiten los registros del SIRE de muchas empresas (tc_de_registros). La consulta mensual
    de SUNAT (e-consulta) y la serie del BCRP no se usan: piden token o tienen proteccion anti-robots.

El padron es una foto del dia: no dice desde cuando un RUC esta no habido. Desde la primera
lectura se guardan los cambios (PadronCambio), asi que "al emitir el comprobante" solo se sabe
para fechas posteriores a la primera lectura de ese RUC (situacion_en).
"""
import io
import logging
import os
import re
import tempfile
import zipfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

import requests
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.hora_peru import hoy_peru
from app.models import (
    Empresa, LiquidacionComprobante, PadronCambio, PadronContribuyente, PadronDescarga, PadronLista, TipoCambio,
)
from app.moneda import tipo_cambio_sire

logger = logging.getLogger(__name__)

URL_REDUCIDO = "http://www2.sunat.gob.pe/padron_reducido_ruc.zip"
URL_TIPO_CAMBIO = "https://www.sunat.gob.pe/a/txt/tipoCambio.txt"
LISTAS_TXT = {
    "agente_retencion": "https://www.sunat.gob.pe/descarga/AgentRet/AgenRet_TXT.zip",
    "buen_contribuyente": "https://www.sunat.gob.pe/descarga/BueCont/BueCont_TXT.zip",
    "agente_percepcion": "https://www.sunat.gob.pe/descarga/AgentRet/AgenPerc_TXT.zip",
    "agente_percepcion_vi": "https://www.sunat.gob.pe/descarga/AgentRet/AgenPercVI_TXT.zip",
}
LISTAS_EXCEL = {
    "ssco": "https://www.sunat.gob.pe/padronesnotificaciones/ssco/sujesincapacidadOperativa.xlsx",
    "ssco_vinculado": "https://www.sunat.gob.pe/padronesnotificaciones/relacion-ssco/descarga-relacion-ssco.xlsx",
}
NOMBRES_LISTA = {
    "agente_retencion": "Agente de retención",
    "buen_contribuyente": "Buen contribuyente",
    "agente_percepcion": "Agente de percepción",
    "agente_percepcion_vi": "Agente de percepción (venta interna)",
    "ssco": "Sin capacidad operativa (SSCO)",
    "ssco_vinculado": "Vinculado a un SSCO",
}
TAMANO_MINIMO_REDUCIDO = 100_000_000  # menos que esto: descarga cortada o pagina de error
VOTOS_MINIMOS_TC = 3  # emisores distintos que repiten el mismo tipo de cambio en una fecha
PARTE_MINIMA_TC = 0.6  # y que sean al menos esta parte de los emisores de esa fecha
DIAS_TC_SIN_PUBLICAR = 4  # sabados, domingos y feriados: vale el ultimo publicado
RUC = re.compile(r"^\d{11}$")
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; padrones)"}


def _texto(valor) -> str:
    return re.sub(r"\s+", " ", str(valor or "")).strip()


def _fecha(valor) -> date | None:
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    m = re.search(r"(\d{2})/(\d{2})/(\d{4})", str(valor or ""))
    if not m:
        return None
    try:
        return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None


def _ruc(valor) -> str:
    texto = _texto(valor)
    if texto.endswith(".0"):
        texto = texto[:-2]
    return texto if RUC.match(texto) else ""


# ---------------------------------------------------------------- lectura de los archivos

def leer_reducido(archivo, rucs: set[str]) -> dict[str, tuple[str, str, str]]:
    """{ruc: (nombre, estado, condicion)} de los RUC pedidos, leyendo el ZIP del padron reducido sin descomprimirlo entero."""
    claves = {r.encode() for r in rucs}
    salida = {}
    with zipfile.ZipFile(archivo) as z:
        nombre = next(i.filename for i in z.infolist() if i.filename.lower().endswith(".txt"))
        with z.open(nombre) as f:
            for linea in f:
                if linea[11:12] != b"|" or linea[:11] not in claves:
                    continue
                partes = linea.decode("latin-1").split("|")
                if len(partes) >= 4:
                    salida[partes[0]] = (_texto(partes[1])[:200], _texto(partes[2])[:40], _texto(partes[3])[:40])
    return salida


def leer_lista_txt(contenido: bytes) -> list[dict]:
    """Ruc|Nombre/Razon|A partir del|Resolucion| (agentes y buenos contribuyentes)."""
    filas = []
    with zipfile.ZipFile(io.BytesIO(contenido)) as z:
        nombre = next(i.filename for i in z.infolist() if i.filename.lower().endswith(".txt"))
        texto = z.read(nombre).decode("latin-1")
    for linea in texto.splitlines()[1:]:
        partes = linea.split("|")
        ruc = _ruc(partes[0]) if partes else ""
        if ruc and len(partes) >= 3:
            filas.append({"ruc": ruc, "nombre": _texto(partes[1])[:200], "desde": _fecha(partes[2]),
                          "resolucion": _texto(partes[3] if len(partes) > 3 else "")[:200], "firme": None})
    return filas


def _columna(cabecera: list[str], *palabras: str, evitar: str = "") -> int | None:
    for i, titulo in enumerate(cabecera):
        t = titulo.lower()
        if all(p in t for p in palabras) and not (evitar and t.startswith(evitar)):
            return i
    return None


def leer_ssco(contenido: bytes) -> list[dict]:
    """Excel de SSCO: RUC, razon social, resolucion, fecha de emision y fecha en que quedo firme."""
    import openpyxl

    hoja = openpyxl.load_workbook(io.BytesIO(contenido), read_only=True, data_only=True).active
    filas_excel = hoja.iter_rows(values_only=True)
    cabecera = [_texto(c) for c in next(filas_excel)]
    c_ruc = _columna(cabecera, "ruc")
    c_nombre = _columna(cabecera, "raz")
    c_resolucion = _columna(cabecera, "resoluci", evitar="fecha")
    c_emision = _columna(cabecera, "fecha", "emisi")
    c_firme = _columna(cabecera, "firme")
    if c_ruc is None or c_firme is None:
        raise ValueError(f"El Excel de SSCO cambio de columnas: {cabecera}")
    salida = []
    for fila in filas_excel:
        ruc = _ruc(fila[c_ruc]) if len(fila) > c_ruc else ""
        if not ruc:
            continue
        salida.append({
            "ruc": ruc, "nombre": _texto(fila[c_nombre] if c_nombre is not None else "")[:200],
            "resolucion": _texto(fila[c_resolucion] if c_resolucion is not None else "")[:200],
            "desde": _fecha(fila[c_emision]) if c_emision is not None else None, "firme": _fecha(fila[c_firme]),
        })
    return salida


def leer_vinculados(contenido: bytes) -> list[dict]:
    """Excel de la relacion de vinculados a SSCO: RUC, razon social y el supuesto que motiva la inclusion."""
    import openpyxl

    hoja = openpyxl.load_workbook(io.BytesIO(contenido), read_only=True, data_only=True).active
    filas_excel = hoja.iter_rows(values_only=True)
    cabecera = [_texto(c) for c in next(filas_excel)]
    c_ruc = _columna(cabecera, "ruc")
    c_nombre = _columna(cabecera, "raz")
    c_motivo = _columna(cabecera, "supuesto")
    if c_ruc is None:
        raise ValueError(f"El Excel de vinculados a SSCO cambio de columnas: {cabecera}")
    salida: dict[str, dict] = {}
    for fila in filas_excel:
        ruc = _ruc(fila[c_ruc]) if len(fila) > c_ruc else ""
        if ruc and ruc not in salida:
            salida[ruc] = {"ruc": ruc, "nombre": _texto(fila[c_nombre] if c_nombre is not None else "")[:200],
                           "resolucion": _texto(fila[c_motivo] if c_motivo is not None else "")[:200],
                           "desde": None, "firme": None}
    return list(salida.values())


def leer_tipo_cambio(texto: str) -> tuple[date, float, float] | None:
    """'17/12/2026|3.473|3.48|' -> (fecha, compra, venta)."""
    m = re.search(r"(\d{2}/\d{2}/\d{4})\|([\d.]+)\|([\d.]+)", texto or "")
    if not m:
        return None
    return _fecha(m.group(1)), float(m.group(2)), float(m.group(3))


# ---------------------------------------------------------------- guardado

def rucs_de_interes(db: Session) -> set[str]:
    """Contrapartes con RUC de los registros del SIRE y las propias empresas."""
    rucs = {d.strip() for (d,) in db.query(LiquidacionComprobante.doc_contraparte).distinct() if d}
    rucs |= {r for (r,) in db.query(Empresa.ruc).distinct() if r}
    return {r for r in rucs if RUC.match(r)}


def aplicar_reducido(db: Session, encontrados: dict[str, tuple[str, str, str]], hoy: date) -> dict:
    """Guarda el estado de hoy y anota los cambios. No commitea."""
    existentes = {c.ruc: c for c in db.query(PadronContribuyente).filter(PadronContribuyente.ruc.in_(list(encontrados)))} \
        if encontrados else {}
    nuevos = cambios = 0
    for ruc, (nombre, estado, condicion) in encontrados.items():
        c = existentes.get(ruc)
        if c is None:
            db.add(PadronContribuyente(ruc=ruc, nombre=nombre, estado=estado, condicion=condicion,
                                       desde=hoy, primera_vez=hoy, visto_en=hoy))
            nuevos += 1
            continue
        if (c.estado, c.condicion) != (estado, condicion):
            db.add(PadronCambio(ruc=ruc, fecha=hoy, estado_antes=c.estado, condicion_antes=c.condicion,
                                estado=estado, condicion=condicion))
            c.estado, c.condicion, c.desde = estado, condicion, hoy
            cambios += 1
        c.nombre, c.visto_en = nombre or c.nombre, hoy
    return {"nuevos": nuevos, "cambios": cambios}


def aplicar_lista(db: Session, lista: str, filas: list[dict], hoy: date) -> dict:
    """Reemplaza un padron: actualiza los que siguen, agrega los nuevos y marca retirados los que ya no estan. No commitea."""
    existentes = {p.ruc: p for p in db.query(PadronLista).filter(PadronLista.lista == lista)}
    vistos = set()
    for f in filas:
        if f["ruc"] in vistos:
            continue
        vistos.add(f["ruc"])
        p = existentes.get(f["ruc"])
        if p is None:
            p = PadronLista(lista=lista, ruc=f["ruc"])
            db.add(p)
        p.nombre, p.desde, p.firme, p.resolucion = f["nombre"], f["desde"], f["firme"], f["resolucion"]
        p.visto_en, p.retirado_en = hoy, None
    retirados = 0
    for ruc, p in existentes.items():
        if ruc not in vistos and p.retirado_en is None:
            p.retirado_en = hoy
            retirados += 1
    return {"filas": len(vistos), "retirados": retirados}


def guardar_tipo_cambio(db: Session, fecha: date, compra: float | None, venta: float, fuente: str,
                        votos: int | None = None) -> None:
    """El de SUNAT siempre manda; el de los registros solo llena fechas sin el de SUNAT. No commitea."""
    tc = db.get(TipoCambio, fecha)
    if tc is not None and tc.fuente == "sunat" and fuente != "sunat":
        return
    if tc is None:
        tc = TipoCambio(fecha=fecha)
        db.add(tc)
    tc.compra, tc.venta, tc.fuente, tc.votos = compra, venta, fuente, votos
    tc.leido_en = datetime.now(timezone.utc)


def tc_de_registros(db: Session, desde: date, hasta: date) -> dict[date, tuple[float, int]]:
    """
    {fecha: (tipo de cambio, votos)} que repiten los registros del SIRE de todas las empresas: el
    mismo valor en al menos VOTOS_MINIMOS_TC emisores distintos y PARTE_MINIMA_TC de los de esa fecha.
    Cada emisor vota una vez por fecha (en ventas el emisor es la empresa; en compras, el proveedor).
    """
    C = LiquidacionComprobante
    votos: dict[date, dict[str, float]] = defaultdict(dict)
    q = (
        db.query(C.fecha_emision, C.libro, C.empresa_id, C.doc_contraparte, C.datos)
        .filter(C.moneda == "USD", C.fecha_emision >= desde, C.fecha_emision <= hasta)
        .yield_per(2000)
    )
    for fecha, libro, empresa_id, doc, datos in q:
        tc = tipo_cambio_sire(datos)
        if not tc or not fecha:
            continue
        emisor = empresa_id if libro == "RVIE" else (doc or "").strip()
        votos[fecha].setdefault(emisor, round(tc, 3))
    salida = {}
    for fecha, por_emisor in votos.items():
        (valor, n), = Counter(por_emisor.values()).most_common(1)
        if n >= VOTOS_MINIMOS_TC and n >= PARTE_MINIMA_TC * len(por_emisor):
            salida[fecha] = (valor, n)
    return salida


def _registrar(db: Session, fuente: str, filas: int | None = None, error: str | None = None) -> None:
    d = db.get(PadronDescarga, fuente)
    if d is None:
        d = PadronDescarga(fuente=fuente)
        db.add(d)
    ahora = datetime.now(timezone.utc)
    d.intento_en, d.error = ahora, (error or None) and error[:300]
    if error is None:
        d.leido_en, d.filas = ahora, filas


def _bajar(url: str, timeout: int = 60) -> bytes:
    r = requests.get(url, headers=HEADERS, timeout=timeout)
    r.raise_for_status()
    return r.content


def _bajar_a_archivo(url: str, destino: str) -> int:
    with requests.get(url, headers=HEADERS, timeout=(30, 600), stream=True) as r:
        r.raise_for_status()
        total = 0
        with open(destino, "wb") as f:
            for parte in r.iter_content(1 << 20):
                f.write(parte)
                total += len(parte)
    return total


def actualizar_tipo_cambio(db: Session) -> dict | None:
    """El tipo de cambio que SUNAT publica hoy. Commitea."""
    try:
        leido = leer_tipo_cambio(_bajar(URL_TIPO_CAMBIO, 30).decode("latin-1"))
        if leido is None:
            raise ValueError("SUNAT no devolvio el tipo de cambio en el formato esperado")
        fecha, compra, venta = leido
        guardar_tipo_cambio(db, fecha, compra, venta, "sunat")
        _registrar(db, "tipo_cambio", 1)
        db.commit()
        return {"fecha": fecha.isoformat(), "venta": venta}
    except Exception as e:
        db.rollback()
        logger.exception("No se pudo leer el tipo de cambio de SUNAT")
        _registrar(db, "tipo_cambio", error=str(e))
        db.commit()
        return None


def actualizar_todo(hoy: date | None = None) -> dict:
    """
    Cada madrugada (scheduler, antes de los hallazgos): padron reducido de los RUC de interes,
    padrones de agentes, buenos contribuyentes y SSCO, tipo de cambio de hoy y el de los registros.
    Cada fuente por separado: si una falla, las demas se guardan igual.
    """
    hoy = hoy or hoy_peru()
    db = SessionLocal()
    resumen: dict = {}
    try:
        try:
            rucs = rucs_de_interes(db)
            with tempfile.TemporaryDirectory() as carpeta:
                archivo = os.path.join(carpeta, "padron_reducido_ruc.zip")
                tamano = _bajar_a_archivo(URL_REDUCIDO, archivo)
                if tamano < TAMANO_MINIMO_REDUCIDO:
                    raise ValueError(f"El padron reducido llego incompleto ({tamano} bytes)")
                encontrados = leer_reducido(archivo, rucs)
            resumen["reducido"] = {"buscados": len(rucs), "encontrados": len(encontrados),
                                   **aplicar_reducido(db, encontrados, hoy)}
            _registrar(db, "reducido", len(encontrados))
            db.commit()
        except Exception as e:
            db.rollback()
            logger.exception("No se pudo leer el padron reducido del RUC")
            _registrar(db, "reducido", error=str(e))
            db.commit()
        for lista, url in [*LISTAS_TXT.items(), *LISTAS_EXCEL.items()]:
            try:
                contenido = _bajar(url)
                filas = (leer_ssco(contenido) if lista == "ssco" else leer_vinculados(contenido) if lista == "ssco_vinculado"
                         else leer_lista_txt(contenido))
                if not filas:
                    raise ValueError("El padron llego vacio")
                resumen[lista] = aplicar_lista(db, lista, filas, hoy)
                _registrar(db, lista, resumen[lista]["filas"])
                db.commit()
            except Exception as e:
                db.rollback()
                logger.exception(f"No se pudo leer el padron {lista}")
                _registrar(db, lista, error=str(e))
                db.commit()
        resumen["tipo_cambio"] = actualizar_tipo_cambio(db)
        try:
            consenso = tc_de_registros(db, hoy - timedelta(days=460), hoy)
            for fecha, (valor, votos) in consenso.items():
                guardar_tipo_cambio(db, fecha, None, valor, "registros", votos)
            _registrar(db, "tc_registros", len(consenso))
            db.commit()
            resumen["tc_registros"] = len(consenso)
        except Exception as e:
            db.rollback()
            logger.exception("No se pudo armar el tipo de cambio de los registros")
            _registrar(db, "tc_registros", error=str(e))
            db.commit()
        logger.info(f"Padrones de SUNAT: {resumen}")
        return resumen
    finally:
        db.close()


def solo_tipo_cambio() -> dict | None:
    """A media manana: el tipo de cambio del dia, por si a la madrugada SUNAT aun no lo publicaba."""
    db = SessionLocal()
    try:
        return actualizar_tipo_cambio(db)
    finally:
        db.close()


# ---------------------------------------------------------------- consulta

@dataclass
class Situacion:
    """Lo que sabemos de un RUC por los padrones: su estado de hoy, sus cambios y sus listas."""
    ruc: str
    contribuyente: PadronContribuyente | None = None
    cambios: list[PadronCambio] = field(default_factory=list)
    listas: dict[str, PadronLista] = field(default_factory=dict)

    def lista(self, nombre: str, fecha: date | None = None) -> PadronLista | None:
        """La fila del padron si el RUC estaba en esa lista a esa fecha (sin fecha: hoy)."""
        p = self.listas.get(nombre)
        if p is None:
            return None
        if fecha is None:
            return p if p.retirado_en is None else None
        if p.desde and fecha < p.desde:
            return None
        if p.retirado_en and fecha >= p.retirado_en:
            return None
        return p

    def en_fecha(self, fecha: date | None) -> tuple[str, str] | None:
        """(estado, condicion) a esa fecha, o None si es anterior a la primera lectura del padron de este RUC."""
        c = self.contribuyente
        if c is None or fecha is None or fecha < c.primera_vez:
            return None
        estado, condicion = c.estado, c.condicion
        for cambio in sorted(self.cambios, key=lambda x: x.fecha, reverse=True):
            if cambio.fecha > fecha:
                estado, condicion = cambio.estado_antes, cambio.condicion_antes
        return estado, condicion


def situaciones(db: Session, rucs: set[str]) -> dict[str, Situacion]:
    """Situacion de cada RUC que figura en algun padron (los que no estan en ninguno no vienen)."""
    rucs = {r for r in rucs if r and RUC.match(r)}
    if not rucs:
        return {}
    salida: dict[str, Situacion] = {}
    lista_rucs = list(rucs)
    for i in range(0, len(lista_rucs), 1000):
        tramo = lista_rucs[i:i + 1000]
        for c in db.query(PadronContribuyente).filter(PadronContribuyente.ruc.in_(tramo)):
            salida.setdefault(c.ruc, Situacion(c.ruc)).contribuyente = c
        for cambio in db.query(PadronCambio).filter(PadronCambio.ruc.in_(tramo)):
            salida.setdefault(cambio.ruc, Situacion(cambio.ruc)).cambios.append(cambio)
        for p in db.query(PadronLista).filter(PadronLista.ruc.in_(tramo)):
            salida.setdefault(p.ruc, Situacion(p.ruc)).listas[p.lista] = p
    return salida


def problema(estado: str, condicion: str) -> tuple[str, bool] | None:
    """
    (texto, grave) si el estado o la condicion de domicilio son un problema: no habido o de baja
    es grave (el comprobante no da credito fiscal); no hallado o suspension temporal, a revisar.
    """
    estado, condicion = (estado or "").upper(), (condicion or "").upper()
    if condicion.startswith("NO HABIDO"):
        return condicion, True
    if estado.startswith("BAJA"):
        return estado, True
    if condicion.startswith("NO HALLADO"):
        return condicion, False
    if estado and estado != "ACTIVO":
        return estado, False
    return None


def etiquetas(s: Situacion | None) -> list[dict]:
    """Chips de la situacion de HOY de un RUC para el registro: {texto, tono rojo|ambar|gris}."""
    if s is None:
        return []
    salida = []
    if s.contribuyente is not None:
        p = problema(s.contribuyente.estado, s.contribuyente.condicion)
        if p:
            salida.append({"texto": p[0].capitalize(), "tono": "rojo" if p[1] else "ambar"})
    if s.lista("ssco"):
        salida.append({"texto": NOMBRES_LISTA["ssco"], "tono": "rojo"})
    if s.lista("ssco_vinculado"):
        salida.append({"texto": NOMBRES_LISTA["ssco_vinculado"], "tono": "ambar"})
    for lista in ("agente_retencion", "agente_percepcion", "agente_percepcion_vi", "buen_contribuyente"):
        if s.lista(lista):
            salida.append({"texto": NOMBRES_LISTA[lista], "tono": "gris"})
    return salida


def tipos_de_cambio(db: Session, fechas: set[date]) -> dict[date, tuple[float, str]]:
    """
    {fecha: (venta, fuente)}: el de SUNAT de esa fecha o el ultimo publicado hasta DIAS_TC_SIN_PUBLICAR
    antes (fines de semana y feriados); si no, el de los registros de esa misma fecha.
    """
    fechas = {f for f in fechas if f}
    if not fechas:
        return {}
    filas = db.query(TipoCambio).filter(
        TipoCambio.fecha >= min(fechas) - timedelta(days=DIAS_TC_SIN_PUBLICAR), TipoCambio.fecha <= max(fechas),
    ).all()
    sunat = {t.fecha: t.venta for t in filas if t.fuente == "sunat"}
    registros = {t.fecha: t.venta for t in filas if t.fuente != "sunat"}
    salida = {}
    for f in fechas:
        for atras in range(DIAS_TC_SIN_PUBLICAR + 1):
            d = f - timedelta(days=atras)
            if d in sunat:
                salida[f] = (sunat[d], "sunat")
                break
        else:
            if f in registros:
                salida[f] = (registros[f], "registros")
    return salida


def estado_descargas(db: Session) -> dict:
    """{fuente: {leido_en, filas, error}} para mostrar "padrones de SUNAT al ..."."""
    return {
        d.fuente: {"leido_en": d.leido_en.isoformat() if d.leido_en else None, "filas": d.filas, "error": d.error,
                   "intento_en": d.intento_en.isoformat() if d.intento_en else None}
        for d in db.query(PadronDescarga)
    }
