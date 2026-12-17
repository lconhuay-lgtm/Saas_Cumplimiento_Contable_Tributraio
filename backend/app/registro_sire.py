"""
Modulo SIRE, fase A (PLAN_MODULO_SIRE.md): la consulta del Registro de Ventas
(RVIE) y de Compras (RCE) del ano, armada solo con lo que ya se lee. No hay
robots nuevos: los comprobantes son los de liquidacion_comprobantes (API del
SIRE, por empresa) y los PDF / XML / CDR los de cpe_comprobantes (por RUC).

En toda suma o lista vale lo de app/comprobantes_vigentes.py: el preliminar
(lo que registro la empresa) si el mes esta presentado; si no, la propuesta
mas las liquidaciones de compra del Menu SOL que la propuesta no trae. Los
montos ya vienen en soles aunque el comprobante sea en dolares, y las notas de
credito en negativo (app/calculo_liquidacion.py::sumar_sire).

- Ventas: base = "BI Gravada" + "Dscto BI"; IGV = "IGV / IPM" + "Dscto IGV".
- Compras: base = BI gravada DG + DGNG (importaciones incluidas); IGV (credito)
  = IGV DG + DGNG. El IGV del mes = IGV de ventas - IGV de compras, antes de
  saldos a favor, percepciones, retenciones y ajustes (eso es de la Liquidacion).
"""
import io
import re
from collections import defaultdict
from datetime import date, datetime, timezone

from sqlalchemy import and_, exists, func, or_
from sqlalchemy.orm import Session, aliased, selectinload

from app.comprobantes_vigentes import FUENTE_LC, FUENTE_PRELIMINAR, FUENTE_PROPUESTA, filtro_vigentes
from app.cpe import clave_cpe, es_reporte, estado_a_mostrar
from app.cronograma_sunat import grupo_para_empresa
from app.hora_peru import hoy_peru
from app.inicio_actividades import desde_periodo
from app.jobs_liquidacion import VIDA_MAXIMA_LECTURA
from app.lectura_sire import lee_sire
from app.moneda import importe_en_moneda, tipo_cambio_sire
from app.padrones import etiquetas, situaciones
from app.models import (
    ConsultaSireJob, CpeComprobante, CronogramaVencimiento, Empresa, LiquidacionComprobante, LiquidacionDeclaracion,
    LiquidacionEmpresa, LiquidacionLectura, SireEstadoPeriodo,
)

LIBROS = ("RVIE", "RCE")
NOMBRE_LIBRO = {"RVIE": "Ventas (RVIE)", "RCE": "Compras (RCE)"}
ORIGEN = {
    FUENTE_PROPUESTA: "Propuesta de SUNAT",
    FUENTE_PRELIMINAR: "Registrado por la empresa",
    FUENTE_LC: "Liquidación de compra (SOL)",
}
SIN_DOCUMENTO = "Sin documento (boletas a consumidor final)"
MAX_RESULTADOS = 300
PRINCIPALES = 10


def meses_del_anio(anio: int) -> list[str]:
    return [f"{anio}-{m:02d}" for m in range(1, 13)]


def _r(x) -> float:
    return round(float(x or 0), 2)


def _num(valor) -> float:
    try:
        return float(str(valor or "0").replace(",", ""))
    except ValueError:
        return 0.0


def base_de(f: LiquidacionComprobante) -> float:
    return (f.base_gravada or 0) + (f.descuento_base or 0) + (f.base_dgng or 0)


def igv_de(f: LiquidacionComprobante) -> float:
    return (f.igv or 0) + (f.descuento_igv or 0) + (f.igv_dgng or 0)


def tipo_cambio(f: LiquidacionComprobante) -> float | None:
    return tipo_cambio_sire(f.datos)


# ---------------------------------------------------------------- cifras del mes (todas las empresas)

def cifras_por_mes(db: Session, empresa_ids: list[str], desde: str, hasta: str) -> dict:
    """
    {empresa_id: {periodo: {libro: {cantidad, base, igv, no_gravado, exportacion, total, fuente}}}}
    en una sola consulta, con la misma regla que filtro_vigentes. fuente: "preliminar" o "propuesta".
    """
    if not empresa_ids:
        return {}
    C, P = LiquidacionComprobante, aliased(LiquidacionComprobante)
    en_propuesta = exists().where(
        P.empresa_id == C.empresa_id, P.libro == C.libro, P.fuente == FUENTE_PROPUESTA,
        P.car_sunat == C.car_sunat, P.periodo >= desde, P.periodo <= hasta,
    )
    filas = (
        db.query(
            C.empresa_id, C.libro, C.periodo, C.fuente, func.count(C.id),
            func.sum(C.base_gravada + C.descuento_base + C.base_dgng), func.sum(C.igv + C.descuento_igv + C.igv_dgng),
            func.sum(C.no_gravado), func.sum(C.exportacion), func.sum(C.total),
        )
        .filter(
            C.empresa_id.in_(empresa_ids), C.periodo >= desde, C.periodo <= hasta,
            C.fuente.in_((FUENTE_PRELIMINAR, FUENTE_PROPUESTA, FUENTE_LC)),
            or_(C.fuente != FUENTE_LC, ~en_propuesta),
        )
        .group_by(C.empresa_id, C.libro, C.periodo, C.fuente)
        .all()
    )
    por_fuente: dict = defaultdict(dict)
    for eid, libro, periodo, fuente, cantidad, base, igv, no_gravado, exportacion, total in filas:
        por_fuente[(eid, libro, periodo)][fuente] = (cantidad, base, igv, no_gravado, exportacion, total)
    salida: dict = defaultdict(lambda: defaultdict(dict))
    for (eid, libro, periodo), fuentes in por_fuente.items():
        if FUENTE_PRELIMINAR in fuentes:
            partes, fuente = [fuentes[FUENTE_PRELIMINAR]], FUENTE_PRELIMINAR
        else:
            partes, fuente = [fuentes[f] for f in (FUENTE_PROPUESTA, FUENTE_LC) if f in fuentes], FUENTE_PROPUESTA
        suma = [sum(float(p[i] or 0) for p in partes) for i in range(6)]
        salida[eid][periodo][libro] = {
            "cantidad": int(suma[0]), "base": _r(suma[1]), "igv": _r(suma[2]), "no_gravado": _r(suma[3]),
            "exportacion": _r(suma[4]), "total": _r(suma[5]), "fuente": fuente,
        }
    return salida


def presentacion(db: Session, empresas: list[Empresa], anio: int, hoy: date | None = None) -> dict:
    """
    {empresa_id: {periodo: {"rvie", "rce", "vence_el"}}}: estado de presentacion leido con la Clave SOL
    (Cumplimiento > SIRE). Por libro: "presentado" | "pendiente" (aun no vence) | "vencido" | None.
    """
    hoy = hoy or hoy_peru()
    ids = [e.id for e in empresas]
    if not ids:
        return {}
    vencimientos = {}
    for periodo, grupo, fecha in db.query(
        CronogramaVencimiento.periodo_tributario, CronogramaVencimiento.grupo, CronogramaVencimiento.fecha_vencimiento
    ).filter(CronogramaVencimiento.tipo == "sire", CronogramaVencimiento.periodo_tributario.like(f"{anio}-%")):
        vencimientos[(periodo, grupo)] = fecha.date() if isinstance(fecha, datetime) else fecha
    grupos = {e.id: grupo_para_empresa(e.ruc, e.es_buen_contribuyente) for e in empresas}
    salida: dict = defaultdict(dict)
    for f in db.query(SireEstadoPeriodo).filter(
        SireEstadoPeriodo.empresa_id.in_(ids), SireEstadoPeriodo.periodo.like(f"{anio}-%"),
        SireEstadoPeriodo.libro.in_(LIBROS),
    ):
        vence = vencimientos.get((f.periodo, grupos[f.empresa_id]))
        if f.presentado:
            situacion = "presentado"
        elif vence and vence >= hoy:
            situacion = "pendiente"
        else:
            situacion = "vencido"
        item = salida[f.empresa_id].setdefault(f.periodo, {"rvie": None, "rce": None, "vence_el": vence})
        item[f.libro.lower()] = situacion
    return salida


def sin_periodos_en_sunat(db: Session, empresa_ids: list[str]) -> set[str]:
    """
    Empresas a las que el robot de Cumplimiento > SIRE ya consulto (con la clave SOL) y SUNAT no les
    lista ningun periodo: no estan obligadas al SIRE. Solo se sugiere marcarlas "no lleva SIRE".
    """
    if not empresa_ids:
        return set()
    consultadas = {eid for (eid,) in db.query(ConsultaSireJob.empresa_id).filter(
        ConsultaSireJob.empresa_id.in_(empresa_ids), ConsultaSireJob.estado == "completado",
    ).distinct()}
    con_periodos = {eid for (eid,) in db.query(SireEstadoPeriodo.empresa_id).filter(
        SireEstadoPeriodo.empresa_id.in_(empresa_ids),
    ).distinct()}
    return consultadas - con_periodos


def ultima_lectura(db: Session, empresa_ids: list[str]) -> dict:
    if not empresa_ids:
        return {}
    L = LiquidacionLectura
    return dict(
        db.query(L.empresa_id, func.max(L.finalizado_en))
        .filter(L.empresa_id.in_(empresa_ids), L.fuente == "sire", L.estado == "completado")
        .group_by(L.empresa_id)
        .all()
    )


def meses_esperados(empresa: Empresa, anio: int, hoy: date | None = None) -> list[str]:
    """Los meses del ano que deberian tener registro: desde el inicio de actividades hasta el mes en curso."""
    actual = (hoy or hoy_peru()).strftime("%Y-%m")
    inicio = desde_periodo(empresa, f"{anio}-01")
    return [p for p in meses_del_anio(anio) if inicio <= p <= actual]


def meses_leidos(db: Session, empresa_ids: list[str], desde: str, hasta: str) -> dict:
    """
    {empresa_id: {meses}} con el SIRE ya leido: una lectura completada que los cubre
    (aunque el mes no tenga comprobantes) o comprobantes del SIRE guardados (copiados
    de otro estudio, por ejemplo). Misma regla que jobs_liquidacion.meses_sin_sire.
    """
    if not empresa_ids:
        return {}
    todos = meses_del_anio(int(desde[:4])) if desde[:4] == hasta[:4] else []
    salida: dict = defaultdict(set)
    L = LiquidacionLectura
    for eid, d, h in db.query(L.empresa_id, L.periodo_desde, L.periodo_hasta).filter(
        L.empresa_id.in_(empresa_ids), L.fuente == "sire", L.estado == "completado",
        L.periodo_desde <= hasta, L.periodo_hasta >= desde,
    ).distinct():
        salida[eid].update(m for m in todos if d <= m <= h)
    C = LiquidacionComprobante
    for eid, periodo in db.query(C.empresa_id, C.periodo).filter(
        C.empresa_id.in_(empresa_ids), C.fuente.in_((FUENTE_PRELIMINAR, FUENTE_PROPUESTA)),
        C.periodo >= desde, C.periodo <= hasta,
    ).distinct():
        salida[eid].add(periodo)
    return salida


def lecturas_en_curso(db: Session, empresa_ids: list[str]) -> dict:
    """{empresa_id: {desde, hasta, estado, etapa}} de la lectura del SIRE pendiente o en marcha (la mas reciente)."""
    if not empresa_ids:
        return {}
    L = LiquidacionLectura
    salida = {}
    for l in db.query(L).filter(
        L.empresa_id.in_(empresa_ids), L.fuente == "sire", L.estado.in_(("pendiente", "en_progreso")),
        L.creado_en >= datetime.now(timezone.utc) - VIDA_MAXIMA_LECTURA,
    ).order_by(L.creado_en):
        salida[l.empresa_id] = {"desde": l.periodo_desde, "hasta": l.periodo_hasta, "estado": l.estado, "etapa": l.etapa}
    return salida


def ultima_lectura_con_error(db: Session, empresa_id: str) -> dict | None:
    """La ultima lectura del SIRE terminada, si termino con error (para mostrar que dijo SUNAT)."""
    L = LiquidacionLectura
    ultima = (
        db.query(L).filter(L.empresa_id == empresa_id, L.fuente == "sire", L.estado.in_(("completado", "error")))
        .order_by(L.creado_en.desc()).first()
    )
    if ultima is None or ultima.estado != "error":
        return None
    return {"error": ultima.error, "fecha": ultima.finalizado_en, "desde": ultima.periodo_desde, "hasta": ultima.periodo_hasta}


def situacion_lectura(config: LiquidacionEmpresa | None) -> tuple[str, str | None]:
    """Si el SIRE de la empresa se lee y, si no, por que: ("lee" | "sin_probar" | "api_error" | "sin_api", detalle)."""
    if lee_sire(config):
        return "lee", None
    if config is not None and config.api_client_id and config.api_secret_cifrado:
        if config.api_estado == "error":
            return "api_error", config.api_mensaje
        if config.api_estado == "sin_probar":
            return "sin_probar", None
    return "sin_api", None


def anios_con_datos(db: Session, empresa_ids: list[str]) -> list[int]:
    if not empresa_ids:
        return []
    C = LiquidacionComprobante
    anios = {int(p[:4]) for (p,) in db.query(func.substr(C.periodo, 1, 4)).filter(C.empresa_id.in_(empresa_ids)).distinct()}
    return sorted(anios, reverse=True)


# ---------------------------------------------------------------- una empresa: filas con su comprobante

def _comprobantes_de(db: Session, ruc: str, filas: list[LiquidacionComprobante]) -> dict:
    """{id de la fila: CpeComprobante} para las filas que ya tienen su comprobante en el modulo Comprobantes."""
    claves = {f.id: clave_cpe(ruc, f)[0] for f in filas}
    if not claves:
        return {}
    encontrados = {}
    periodos = {f.periodo for f in filas}
    for c in (
        db.query(CpeComprobante).options(selectinload(CpeComprobante.archivos))
        .filter(CpeComprobante.ruc == ruc, CpeComprobante.periodo.in_(periodos))
    ):
        encontrados[(c.ruc_emisor, c.tipo, c.serie, c.numero)] = c
    faltan = {k for k in claves.values() if k not in encontrados}
    if faltan:  # el comprobante quedo en otro mes (p. ej. registrado despues): se busca por serie y numero
        series, numeros = {k[2] for k in faltan}, {k[3] for k in faltan}
        for c in (
            db.query(CpeComprobante).options(selectinload(CpeComprobante.archivos))
            .filter(CpeComprobante.ruc == ruc, CpeComprobante.serie.in_(series), CpeComprobante.numero.in_(numeros))
        ):
            encontrados.setdefault((c.ruc_emisor, c.tipo, c.serie, c.numero), c)
    return {fid: encontrados[k] for fid, k in claves.items() if k in encontrados}


def _comprobante(c: CpeComprobante | None) -> dict | None:
    if c is None:
        return None
    return {
        "id": c.id, "ruc_emisor": c.ruc_emisor, "tipo": c.tipo, "serie": c.serie, "numero": c.numero,
        "fecha_emision": c.fecha_emision, "doc_contraparte": c.doc_contraparte, "nombre_contraparte": c.nombre_contraparte,
        "moneda": c.moneda, "total": c.total, "tipo_cambio": c.tipo_cambio,
        "total_moneda": importe_en_moneda(c.moneda, c.total, c.tipo_cambio),
        "estado_consulta": c.estado_consulta, "estado_sunat": c.estado_sunat,
        "archivos": [
            {"tipo": a.tipo, "estado": estado_a_mostrar(c, a), "reporte": a.estado == "ok" and es_reporte(a), "nombre": a.nombre}
            for a in c.archivos
        ],
    }


def fila(f: LiquidacionComprobante, comprobante: CpeComprobante | None = None) -> dict:
    datos = f.datos or {}
    return {
        "id": f.id, "car": f.car_sunat, "periodo": f.periodo, "libro": f.libro, "fuente": f.fuente,
        "fecha_emision": f.fecha_emision, "tipo": f.tipo_comprobante, "serie": f.serie, "numero": f.numero,
        "tipo_doc": str(datos.get("tipo doc identidad") or ""), "doc_contraparte": f.doc_contraparte,
        "nombre_contraparte": f.nombre_contraparte,
        "base": _r(base_de(f)), "igv": _r(igv_de(f)), "no_gravado": _r(f.no_gravado), "exportacion": _r(f.exportacion),
        "total": _r(f.total), "moneda": f.moneda, "tipo_cambio": tipo_cambio(f),
        "total_moneda": importe_en_moneda(f.moneda, f.total, tipo_cambio(f)) if f.fuente != FUENTE_LC else None,
        "detraccion": f.detraccion, "dam": f.dam,
        "comprobante": _comprobante(comprobante),
    }


def _totales(filas: list[LiquidacionComprobante]) -> dict:
    return {
        "cantidad": len(filas),
        "base": _r(sum(base_de(f) for f in filas)),
        "igv": _r(sum(igv_de(f) for f in filas)),
        "no_gravado": _r(sum(f.no_gravado or 0 for f in filas)),
        "exportacion": _r(sum(f.exportacion or 0 for f in filas)),
        "total": _r(sum(f.total or 0 for f in filas)),
    }


def filas_vigentes(db: Session, empresa_id: str, libro: str, desde: str, hasta: str) -> list[LiquidacionComprobante]:
    C = LiquidacionComprobante
    return (
        db.query(C).filter(filtro_vigentes(db, empresa_id, libro, desde, hasta))
        .order_by(C.periodo, C.fecha_emision, C.serie, C.numero)
        .all()
    )


def registro_del_mes(db: Session, empresa: Empresa, libro: str, periodo: str) -> dict:
    """El registro de un libro en un mes, como lo muestra el SIRE web, con el PDF de cada comprobante."""
    filas = filas_vigentes(db, empresa.id, libro, periodo, periodo)
    con_archivos = bool(empresa.clave_sol_validada_en)
    comprobantes = _comprobantes_de(db, empresa.ruc, filas) if con_archivos else {}
    fuentes = {f.fuente for f in filas}
    return {
        "periodo": periodo,
        "libro": libro,
        "fuente": FUENTE_PRELIMINAR if FUENTE_PRELIMINAR in fuentes else FUENTE_PROPUESTA,
        "archivos_visibles": con_archivos,
        "totales": _totales(filas),
        "filas": _con_padron(db, filas, [fila(f, comprobantes.get(f.id)) for f in filas]),
    }


def _con_padron(db: Session, filas: list[LiquidacionComprobante], salida: list[dict]) -> list[dict]:
    """Agrega a cada fila la situacion de HOY de la contraparte en los padrones de SUNAT (fase E)."""
    sits = situaciones(db, {(f.doc_contraparte or "").strip() for f in filas})
    for f, d in zip(filas, salida):
        d["padron"] = etiquetas(sits.get((f.doc_contraparte or "").strip()))
    return salida


def _monto_buscado(texto: str) -> float | None:
    limpio = texto.replace(",", "").replace("S/", "").strip()
    if not re.fullmatch(r"-?\d+(\.\d{1,2})?", limpio):
        return None
    return float(limpio)


def buscar(db: Session, empresa: Empresa, anio: int, texto: str) -> dict:
    """
    Busca en el registro de todo el ano (ventas y compras): RUC o nombre de la
    contraparte, serie-numero (F001-123, sin ceros), solo el numero, o el monto
    total exacto.
    """
    C = LiquidacionComprobante
    q = texto.strip()
    condiciones = [
        func.upper(C.nombre_contraparte).contains(q.upper(), autoescape=True),
        C.doc_contraparte.startswith(q, autoescape=True),
    ]
    serie_numero = re.fullmatch(r"([A-Za-z0-9]{1,4})\s*-\s*0*(\d+)", q)
    if serie_numero:
        condiciones.append(and_(func.upper(C.serie) == serie_numero[1].upper(),
                                func.ltrim(C.numero, "0") == serie_numero[2]))
    elif q.isdigit():
        condiciones.append(func.ltrim(C.numero, "0") == (q.lstrip("0") or "0"))
    monto = _monto_buscado(q)
    if monto is not None:
        condiciones.append(func.abs(C.total - monto) < 0.005)
    desde, hasta = f"{anio}-01", f"{anio}-12"
    encontradas = []
    for libro in LIBROS:
        encontradas += (
            db.query(C).filter(filtro_vigentes(db, empresa.id, libro, desde, hasta), or_(*condiciones))
            .order_by(C.periodo.desc(), C.fecha_emision.desc())
            .limit(MAX_RESULTADOS + 1)
            .all()
        )
    encontradas.sort(key=lambda f: (f.periodo, f.fecha_emision or date.min), reverse=True)
    mas = len(encontradas) > MAX_RESULTADOS
    encontradas = encontradas[:MAX_RESULTADOS]
    comprobantes = _comprobantes_de(db, empresa.ruc, encontradas) if empresa.clave_sol_validada_en else {}
    return {
        "anio": anio, "texto": q, "mas": mas, "archivos_visibles": bool(empresa.clave_sol_validada_en),
        "resultados": _con_padron(db, encontradas, [fila(f, comprobantes.get(f.id)) for f in encontradas]),
    }


# ---------------------------------------------------------------- resumen anual de una empresa

def _declarado(casillas: dict) -> dict:
    """Lo declarado en el 0621 vigente, comparable con lo del registro (casillas netas de descuentos)."""
    c = {k: _num(v) for k, v in (casillas or {}).items()}
    igv_ventas = c["131"] if "131" in c else c.get("101", 0) - c.get("103", 0)
    credito = c.get("178", c.get("108", 0) + c.get("111", 0) + c.get("115", 0))
    return {
        "ventas_base": _r(c.get("100", 0) - c.get("102", 0)),
        "igv_ventas": _r(igv_ventas),
        "compras_base": _r(c.get("107", 0) + c.get("110", 0) + c.get("114", 0)),
        "credito": _r(credito),
        "resultado": _r(c.get("140", igv_ventas - credito)),
    }


def _principales(filas: list[LiquidacionComprobante]) -> dict:
    """Clientes o proveedores del ano por importe total, de mayor a menor, con el % acumulado (Pareto)."""
    grupos: dict = {}
    for f in filas:
        doc = (f.doc_contraparte or "").strip()
        clave = doc if doc and doc.strip("0- ") else ""
        g = grupos.setdefault(clave, {"doc": clave, "nombre": "", "cantidad": 0, "total": 0.0, "base": 0.0})
        g["nombre"] = g["nombre"] or (f.nombre_contraparte or "").strip()
        g["cantidad"] += 1
        g["total"] += f.total or 0
        g["base"] += base_de(f)
    ordenados = sorted(grupos.values(), key=lambda g: g["total"], reverse=True)
    total = sum(g["total"] for g in ordenados)
    acumulado, lista = 0.0, []
    for g in ordenados[:PRINCIPALES]:
        acumulado += g["total"]
        lista.append({
            **g, "nombre": g["nombre"] if g["doc"] else SIN_DOCUMENTO, "total": _r(g["total"]), "base": _r(g["base"]),
            "porcentaje": round(100 * g["total"] / total, 1) if total else 0,
            "acumulado": round(100 * acumulado / total, 1) if total else 0,
        })
    return {"total": _r(total), "contrapartes": len(ordenados), "lista": lista}


def _proveedores_nuevos(db: Session, empresa_id: str, compras: list[LiquidacionComprobante]) -> list[dict]:
    """Por mes, los proveedores que aparecen por primera vez en las compras guardadas de la empresa."""
    C = LiquidacionComprobante
    primero = dict(
        db.query(C.doc_contraparte, func.min(C.periodo))
        .filter(C.empresa_id == empresa_id, C.libro == "RCE", C.doc_contraparte != "")
        .group_by(C.doc_contraparte)
        .all()
    )
    inicio = db.query(func.min(C.periodo)).filter(C.empresa_id == empresa_id, C.libro == "RCE").scalar()
    por_mes: dict = defaultdict(dict)
    for f in compras:
        doc = (f.doc_contraparte or "").strip()
        if not doc or f.periodo == inicio or primero.get(doc) != f.periodo:
            continue  # el primer mes guardado no cuenta: ahi todos serian "nuevos"
        g = por_mes[f.periodo].setdefault(doc, {"doc": doc, "nombre": f.nombre_contraparte, "cantidad": 0, "total": 0.0})
        g["cantidad"] += 1
        g["total"] += f.total or 0
    return [
        {"periodo": p, "proveedores": sorted(({**g, "total": _r(g["total"])} for g in grupos.values()),
                                              key=lambda g: g["total"], reverse=True)}
        for p, grupos in sorted(por_mes.items())
    ]


def resumen_anual(db: Session, empresa: Empresa, anio: int) -> dict:
    meses = meses_del_anio(anio)
    desde, hasta = meses[0], meses[-1]
    cifras = cifras_por_mes(db, [empresa.id], desde, hasta).get(empresa.id, {})
    declaraciones = {
        d.periodo: d.casillas
        for d in db.query(LiquidacionDeclaracion).filter(
            LiquidacionDeclaracion.empresa_id == empresa.id, LiquidacionDeclaracion.vigente.is_(True),
            LiquidacionDeclaracion.periodo >= desde, LiquidacionDeclaracion.periodo <= hasta,
        )
    }
    estado = presentacion(db, [empresa], anio).get(empresa.id, {})
    filas_meses = []
    for p in meses:
        ventas, compras = cifras.get(p, {}).get("RVIE"), cifras.get(p, {}).get("RCE")
        filas_meses.append({
            "periodo": p, "ventas": ventas, "compras": compras,
            "igv_resultante": _r((ventas or {}).get("igv", 0) - (compras or {}).get("igv", 0)) if ventas or compras else None,
            "declarado": _declarado(declaraciones[p]) if p in declaraciones else None,
            "presentacion": estado.get(p),
        })
    ventas = filas_vigentes(db, empresa.id, "RVIE", desde, hasta)
    compras = filas_vigentes(db, empresa.id, "RCE", desde, hasta)
    return {
        "anio": anio,
        "meses": filas_meses,
        "clientes": _principales(ventas),
        "proveedores": _principales(compras),
        "proveedores_nuevos": _proveedores_nuevos(db, empresa.id, compras),
    }


# ---------------------------------------------------------------- Excel

def _total_moneda(f: LiquidacionComprobante) -> float | None:
    """Total en la moneda del comprobante (dolares); los montos del SIRE estan en soles (app/moneda.py)."""
    return importe_en_moneda(f.moneda, f.total, tipo_cambio(f)) if f.fuente != FUENTE_LC else None


COLUMNAS = {
    "RVIE": [
        ("Periodo", lambda f: f.periodo, 9), ("CAR SUNAT", lambda f: f.car_sunat, 28),
        ("Fecha de emisión", lambda f: f.fecha_emision, 12), ("Tipo CP", lambda f: f.tipo_comprobante, 7),
        ("Serie", lambda f: f.serie, 8), ("Número", lambda f: f.numero, 12),
        ("Tipo doc. identidad", lambda f: str((f.datos or {}).get("tipo doc identidad") or ""), 9),
        ("Nro. doc. identidad", lambda f: f.doc_contraparte, 13),
        ("Apellidos y nombres / Razón social", lambda f: f.nombre_contraparte, 40),
        ("BI gravada", lambda f: f.base_gravada, 14), ("Dscto. BI", lambda f: f.descuento_base, 12),
        ("IGV / IPM", lambda f: f.igv, 13), ("Dscto. IGV / IPM", lambda f: f.descuento_igv, 12),
        ("Exonerado", lambda f: _num((f.datos or {}).get("mto exonerado")), 12),
        ("Inafecto", lambda f: _num((f.datos or {}).get("mto inafecto")), 12),
        ("Valor facturado exportación", lambda f: f.exportacion, 14), ("Total CP", lambda f: f.total, 14),
        ("Moneda", lambda f: f.moneda, 7), ("Tipo de cambio", tipo_cambio, 9),
        ("Total en moneda", _total_moneda, 14),
        ("Origen", lambda f: ORIGEN.get(f.fuente, f.fuente), 24),
    ],
    "RCE": [
        ("Periodo", lambda f: f.periodo, 9), ("CAR SUNAT", lambda f: f.car_sunat, 28),
        ("Fecha de emisión", lambda f: f.fecha_emision, 12), ("Tipo CP", lambda f: f.tipo_comprobante, 7),
        ("Serie", lambda f: f.serie, 8), ("Número", lambda f: f.numero, 12),
        ("Tipo doc. identidad", lambda f: str((f.datos or {}).get("tipo doc identidad") or ""), 9),
        ("Nro. doc. identidad", lambda f: f.doc_contraparte, 13),
        ("Apellidos y nombres / Razón social", lambda f: f.nombre_contraparte, 40),
        ("BI gravado DG", lambda f: f.base_gravada, 14), ("IGV / IPM DG", lambda f: f.igv, 13),
        ("BI gravado DGNG", lambda f: f.base_dgng, 14), ("IGV / IPM DGNG", lambda f: f.igv_dgng, 13),
        ("Valor adq. no gravadas", lambda f: f.no_gravado, 14), ("Total CP", lambda f: f.total, 14),
        ("Moneda", lambda f: f.moneda, 7), ("Tipo de cambio", tipo_cambio, 9),
        ("Total en moneda", _total_moneda, 14),
        ("Detracción", lambda f: f.detraccion, 14), ("DAM o DSI", lambda f: f.dam, 16),
        ("Origen", lambda f: ORIGEN.get(f.fuente, f.fuente), 24),
    ],
}
COLUMNAS_SUMA = {"BI gravada", "Dscto. BI", "IGV / IPM", "Dscto. IGV / IPM", "Exonerado", "Inafecto",
                 "Valor facturado exportación", "Total CP", "BI gravado DG", "IGV / IPM DG", "BI gravado DGNG",
                 "IGV / IPM DGNG", "Valor adq. no gravadas"}


def excel_registro(db: Session, empresa: Empresa, libros: tuple[str, ...], desde: str, hasta: str, rango: str) -> tuple[bytes, int]:
    """Un .xlsx con una hoja por libro (columnas del SIRE) y su fila de totales. Devuelve (bytes, filas)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    wb.remove(wb.active)
    negrita, cabecera = Font(bold=True), PatternFill("solid", fgColor="E2E8F0")
    total_filas = 0
    for libro in libros:
        filas = filas_vigentes(db, empresa.id, libro, desde, hasta)
        total_filas += len(filas)
        columnas = COLUMNAS[libro]
        ws = wb.create_sheet(NOMBRE_LIBRO[libro])
        ws.cell(row=1, column=1, value=f"{NOMBRE_LIBRO[libro]} · {empresa.razon_social} · RUC {empresa.ruc} · {rango}").font = Font(bold=True, size=12)
        ws.cell(row=2, column=1, value="Fuente: SIRE (registrado por la empresa si el mes está presentado; si no, la propuesta de SUNAT). Montos en soles.")
        for i, (titulo, _, ancho) in enumerate(columnas, start=1):
            celda = ws.cell(row=4, column=i, value=titulo)
            celda.font, celda.fill = negrita, cabecera
            ws.column_dimensions[get_column_letter(i)].width = ancho
        for r, f in enumerate(filas, start=5):
            for i, (titulo, valor, _) in enumerate(columnas, start=1):
                celda = ws.cell(row=r, column=i, value=valor(f))
                if titulo in COLUMNAS_SUMA or titulo in ("Tipo de cambio", "Total en moneda"):
                    celda.number_format = "#,##0.00" if titulo != "Tipo de cambio" else "0.000"
                elif titulo == "Fecha de emisión":
                    celda.number_format = "DD/MM/YYYY"
        fila_total = 5 + len(filas)
        ws.cell(row=fila_total, column=1, value=f"Total ({len(filas)} comprobantes)").font = negrita
        for i, (titulo, valor, _) in enumerate(columnas, start=1):
            if titulo in COLUMNAS_SUMA:
                celda = ws.cell(row=fila_total, column=i, value=round(sum(float(valor(f) or 0) for f in filas), 2))
                celda.font, celda.number_format = negrita, "#,##0.00"
        ws.freeze_panes = "A5"
    salida = io.BytesIO()
    wb.save(salida)
    return salida.getvalue(), total_filas
