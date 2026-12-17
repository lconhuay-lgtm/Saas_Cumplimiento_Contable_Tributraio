"""
Hallazgos del modulo SIRE (PLAN_MODULO_SIRE.md, fase C): lo que SUNAT puede
observar en el registro de una empresa, con datos que ya tenemos. SUNAT cruza
estos mismos datos de forma automatica (esquelas, cartas inductivas); aqui se
hace antes, para que el responsable lo corrija o lo justifique.

  H1  comprobante de baja o anulado en SUNAT anotado en el registro
  H4  boleta de venta de mas de S/ 700 sin el documento del comprador
  H5  compra de S/ 2,000 (o US$ 500) o mas: verificar que se pago por banco
  H7  nota de credito o debito sin el comprobante que modifica, o que no esta
      en el registro, o de otro periodo
  H8  el mismo comprobante anotado dos veces
  H9  percepcion de importacion de Aduanas cuya DAM no esta en el registro de compras
  H10 lo registrado en el SIRE distinto de lo declarado en el 0621

Se calculan sobre el registro vigente (app/comprobantes_vigentes.py) de un ano
y se guardan en SireHallazgo (una fila por hallazgo, con su clave), para que la
lista de todas las empresas no recalcule y para que la revision del
responsable (Corregido / Justificado / No aplica) se conserve entre calculos.

Los montos y umbrales de REGLAS los tiene que validar el contador (seccion 7.5
del plan): la pantalla los muestra como "reglas por validar".
"""
import logging
import re
from collections import defaultdict
from datetime import date, datetime, timezone

from sqlalchemy.orm import Session

from app.comprobantes_vigentes import FUENTE_PRELIMINAR
from app.hora_peru import hoy_peru
from app.models import (
    Empresa, LiquidacionComprobante, LiquidacionDeclaracion, LiquidacionRetencionPercepcion, SireHallazgo,
)
from app.registro_sire import _comprobantes_de, _declarado, _r, base_de, cifras_por_mes, filas_vigentes, igv_de, tipo_cambio

logger = logging.getLogger(__name__)

REGLAS = {
    "boleta_identificar_desde": 700.0,  # H4: monto desde el que la boleta debe identificar al comprador
    "bancarizacion_soles": 2000.0,  # H5: Ley 28194
    "bancarizacion_dolares": 500.0,
    "tolerancia_declarado": 10.0,  # H10: diferencias menores no se muestran (como la conciliacion de la Liquidacion)
}

TIPOS = {
    "H1": {
        "titulo": "Comprobante de baja o anulado en SUNAT",
        "explicacion": "Está anotado en el registro, pero SUNAT lo tiene de baja o anulado. En compras, su IGV no "
                       "da crédito fiscal ni el gasto tiene sustento; en ventas, se estaría declarando una venta que no existe.",
    },
    "H4": {
        "titulo": "Boleta de más de S/ 700 sin documento del comprador",
        "explicacion": "Las boletas por encima del monto deben identificar al comprador con su DNI u otro documento.",
    },
    "H5": {
        "titulo": "Compra que debe pagarse por banco (bancarización)",
        "explicacion": "Desde S/ 2,000 o US$ 500, si no se paga con un medio de pago del sistema financiero se pierde el "
                       "crédito fiscal y el gasto. Solo es un recordatorio para verificar el pago: no prueba que falte.",
    },
    "H7": {
        "titulo": "Nota de crédito o débito por revisar",
        "explicacion": "La nota debe indicar el comprobante que modifica y ese comprobante debe estar en el registro. "
                       "Si modifica uno de otro periodo, conviene revisar en qué mes se imputó el ajuste.",
    },
    "H8": {
        "titulo": "Comprobante anotado dos veces",
        "explicacion": "La misma serie y número del mismo emisor aparece más de una vez en el año. En compras, el "
                       "IGV se estaría usando dos veces como crédito.",
    },
    "H9": {
        "titulo": "Importación con percepción sin la DAM en compras",
        "explicacion": "Aduanas cobró una percepción por esta DAM (liquidación de cobranza), pero la DAM no aparece en el "
                       "registro de compras: el IGV de la importación podría no estar tomándose como crédito.",
    },
    "H10": {
        "titulo": "Registrado distinto de lo declarado (0621)",
        "explicacion": "Los totales del SIRE del mes no coinciden con las casillas del 0621. Puede tener explicación "
                       "(prorrata, ajustes, compras anotadas en otro mes), pero SUNAT compara las dos cosas.",
    },
}

ESTADOS = ("abierto", "corregido", "justificado", "no_aplica")
GRAVEDADES = ("alta", "media", "baja")
DOCS_VACIOS = {"", "-", "0"}


# ---------------------------------------------------------------- ayudas

def _campo(datos: dict | None, *partes: str) -> str:
    """El primer valor no vacio de una columna del SIRE cuyo nombre (normalizado) contiene todas las partes."""
    for clave, valor in (datos or {}).items():
        if all(p in clave for p in partes) and str(valor or "").strip():
            return str(valor).strip()
    return ""


def _sin_ceros(numero: str) -> str:
    return (numero or "").strip().lstrip("0") or "0"


def _doc_vacio(doc: str) -> bool:
    doc = (doc or "").strip()
    return doc in DOCS_VACIOS or not doc.strip("0- ")


def _periodo_de_fecha(texto: str) -> str | None:
    """'dd/mm/aaaa' o 'aaaa-mm-dd' -> 'aaaa-mm'."""
    texto = (texto or "").strip()
    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", texto)
    if m:
        return f"{m.group(3)}-{m.group(2)}"
    m = re.match(r"(\d{4})-(\d{2})-\d{2}", texto)
    return f"{m.group(1)}-{m.group(2)}" if m else None


def _comprobante(f: LiquidacionComprobante) -> dict:
    return {
        "car": f.car_sunat, "periodo": f.periodo, "libro": f.libro, "tipo": f.tipo_comprobante, "serie": f.serie,
        "numero": f.numero, "fecha_emision": f.fecha_emision.isoformat() if f.fecha_emision else None,
        "doc": f.doc_contraparte, "nombre": f.nombre_contraparte, "base": _r(base_de(f)), "igv": _r(igv_de(f)),
        "total": _r(f.total), "moneda": f.moneda,
    }


def _hallazgo(tipo: str, periodo: str, gravedad: str, monto: float, descripcion: str, *, libro: str = "",
              fila: LiquidacionComprobante | None = None, clave: str = "", detalle: dict | None = None) -> dict:
    car = fila.car_sunat if fila is not None else ""
    return {
        "clave": f"{tipo}:{periodo}:{libro}:{clave or car}"[:160], "tipo": tipo, "periodo": periodo, "libro": libro,
        "car_sunat": car, "gravedad": gravedad, "monto": _r(abs(monto)), "descripcion": descripcion[:300],
        "detalle": {**({"comprobante": _comprobante(fila)} if fila is not None else {}), **(detalle or {})},
    }


def _texto_cp(f: LiquidacionComprobante) -> str:
    return f"{f.serie or '-'}-{f.numero or ''}"


def _forma_de_pago(datos) -> str:
    """"contado" / "credito" si la consulta de SUNAT o el XML del comprobante lo dicen; "" si no."""
    pendientes = [datos]
    while pendientes:
        nodo = pendientes.pop()
        if isinstance(nodo, dict):
            for clave, valor in nodo.items():
                if "formapago" in clave.lower().replace("_", "") and isinstance(valor, str):
                    v = valor.lower()
                    if "contado" in v:
                        return "contado"
                    if "cr" in v:
                        return "credito"
                pendientes.append(valor)
        elif isinstance(nodo, list):
            pendientes.extend(nodo)
    return ""


# ---------------------------------------------------------------- cada hallazgo

def _h1(cpe: dict, filas: list[LiquidacionComprobante]) -> list[dict]:
    salida = []
    for f in filas:
        c = cpe.get(f.id)
        if c is None or c.estado_sunat not in ("1", "2"):
            continue
        estado = "de baja" if c.estado_sunat == "1" else "anulado"
        compras = f.libro == "RCE"
        salida.append(_hallazgo(
            "H1", f.periodo, "alta" if compras else "media", igv_de(f),
            f"{_texto_cp(f)} de {f.nombre_contraparte or f.doc_contraparte or 'sin nombre'} está {estado} en SUNAT"
            + (" y su IGV entra al crédito fiscal" if compras and igv_de(f) else ""),
            libro=f.libro, fila=f, detalle={"estado_sunat": c.estado_sunat},
        ))
    return salida


def _h4(ventas: list[LiquidacionComprobante]) -> list[dict]:
    umbral = REGLAS["boleta_identificar_desde"]
    salida = []
    for f in ventas:
        if f.tipo_comprobante != "03" or (f.total or 0) <= umbral:
            continue
        final = _campo(f.datos, "nro final")
        if final and _sin_ceros(final) != _sin_ceros(f.numero):
            continue  # resumen de un rango de boletas: el total es de varias
        tipo_doc = str((f.datos or {}).get("tipo doc identidad") or "").strip()
        if not (_doc_vacio(f.doc_contraparte) or tipo_doc in DOCS_VACIOS):
            continue
        salida.append(_hallazgo(
            "H4", f.periodo, "media", f.total,
            f"Boleta {_texto_cp(f)} por S/ {f.total:,.2f} sin documento del comprador",
            libro="RVIE", fila=f,
        ))
    return salida


def _h5(cpe: dict, compras: list[LiquidacionComprobante]) -> list[dict]:
    salida = []
    for f in compras:
        if f.tipo_comprobante not in ("01", "03"):
            continue
        total = f.total or 0
        tc = tipo_cambio(f)
        dolares = total / tc if f.moneda == "USD" and tc else None
        if total < REGLAS["bancarizacion_soles"] and (dolares is None or dolares < REGLAS["bancarizacion_dolares"]):
            continue
        c = cpe.get(f.id)
        forma = _forma_de_pago(c.datos) if c is not None else ""
        if forma == "credito":
            forma_texto = " (al crédito)"
        elif forma == "contado":
            forma_texto = " al contado"
        else:
            forma_texto = ""
        salida.append(_hallazgo(
            "H5", f.periodo, "media" if forma == "contado" else "baja", igv_de(f),
            f"{_texto_cp(f)} de {f.nombre_contraparte or f.doc_contraparte} por S/ {total:,.2f}{forma_texto}: "
            "verificar que se pagó por banco",
            libro="RCE", fila=f, detalle={"forma_pago": forma},
        ))
    return salida


def _h7(ventas: list[LiquidacionComprobante], compras: list[LiquidacionComprobante]) -> list[dict]:
    salida = []
    for libro, filas in (("RVIE", ventas), ("RCE", compras)):
        indice = {
            ((f.doc_contraparte or "").strip() if libro == "RCE" else "", f.tipo_comprobante,
             (f.serie or "").strip().upper(), _sin_ceros(f.numero))
            for f in filas if f.tipo_comprobante not in ("07", "08")
        }
        leidos = {f.periodo for f in filas}
        for f in filas:
            if f.tipo_comprobante not in ("07", "08"):
                continue
            nota = "Nota de crédito" if f.tipo_comprobante == "07" else "Nota de débito"
            d = f.datos or {}
            serie = _campo(d, "serie", "modificado").upper()
            numero = _campo(d, "nro", "modificado") or _campo(d, "numero", "modificado")
            tipo = _campo(d, "tipo", "cp", "modificado") or _campo(d, "tipo", "modificado")
            fecha = _campo(d, "fecha", "modificado")
            if not serie or not numero:
                salida.append(_hallazgo(
                    "H7", f.periodo, "media", igv_de(f),
                    f"{nota} {_texto_cp(f)} sin el comprobante que modifica", libro=libro, fila=f,
                    detalle={"motivo": "sin_referencia"},
                ))
                continue
            referencia = f"{serie}-{numero}"
            periodo_ref = _periodo_de_fecha(fecha)
            clave = ((f.doc_contraparte or "").strip() if libro == "RCE" else "", tipo, serie, _sin_ceros(numero))
            if periodo_ref and periodo_ref in leidos and clave not in indice:
                salida.append(_hallazgo(
                    "H7", f.periodo, "media", igv_de(f),
                    f"{nota} {_texto_cp(f)} modifica {referencia}, que no está en el registro de {periodo_ref[5:]}/{periodo_ref[:4]}",
                    libro=libro, fila=f, detalle={"motivo": "no_esta", "referencia": referencia, "periodo_referencia": periodo_ref},
                ))
            elif periodo_ref and periodo_ref != f.periodo:
                salida.append(_hallazgo(
                    "H7", f.periodo, "baja", igv_de(f),
                    f"{nota} {_texto_cp(f)} modifica {referencia} de {periodo_ref[5:]}/{periodo_ref[:4]} (otro periodo)",
                    libro=libro, fila=f, detalle={"motivo": "otro_periodo", "referencia": referencia, "periodo_referencia": periodo_ref},
                ))
    return salida


def _h8(ventas: list[LiquidacionComprobante], compras: list[LiquidacionComprobante]) -> list[dict]:
    salida = []
    for libro, filas in (("RVIE", ventas), ("RCE", compras)):
        grupos: dict = defaultdict(list)
        for f in filas:
            serie, numero = (f.serie or "").strip().upper(), (f.numero or "").strip()
            if not serie or not numero or f.tipo_comprobante in ("", "00"):
                continue
            emisor = (f.doc_contraparte or "").strip() if libro == "RCE" else ""
            grupos[(emisor, f.tipo_comprobante, serie, _sin_ceros(numero))].append(f)
        for (emisor, tipo, serie, numero), repetidas in grupos.items():
            if len(repetidas) < 2:
                continue
            repetidas.sort(key=lambda f: (f.periodo, f.car_sunat))
            ultima, extras = repetidas[-1], repetidas[1:]
            meses = sorted({f.periodo for f in repetidas})
            donde = "el mismo mes" if len(meses) == 1 else ", ".join(f"{m[5:]}/{m[:4]}" for m in meses)
            salida.append(_hallazgo(
                "H8", ultima.periodo, "alta" if libro == "RCE" else "media", sum(igv_de(f) for f in extras),
                f"{_texto_cp(ultima)}{' de ' + ultima.nombre_contraparte if libro == 'RCE' and ultima.nombre_contraparte else ''} "
                f"está {len(repetidas)} veces ({donde})",
                libro=libro, fila=ultima, clave=f"{emisor}-{tipo}-{serie}-{numero}",
                detalle={"veces": [{"periodo": f.periodo, "car": f.car_sunat, "total": _r(f.total)} for f in repetidas]},
            ))
    return salida


def _h9(db: Session, empresa: Empresa, anio: int, compras: list[LiquidacionComprobante]) -> list[dict]:
    lcs = db.query(LiquidacionRetencionPercepcion).filter(
        LiquidacionRetencionPercepcion.empresa_id == empresa.id, LiquidacionRetencionPercepcion.origen == "aduanas",
        LiquidacionRetencionPercepcion.cuenta.is_(True),
        LiquidacionRetencionPercepcion.periodo >= f"{anio}-01", LiquidacionRetencionPercepcion.periodo <= f"{anio}-12",
    ).all()
    if not lcs:
        return []
    # Las DAM de compras de cualquier mes guardado (la DAM se anota a veces en otro mes que la LC).
    dams = [
        f for f in db.query(LiquidacionComprobante).filter(
            LiquidacionComprobante.empresa_id == empresa.id, LiquidacionComprobante.libro == "RCE",
            LiquidacionComprobante.tipo_comprobante.like("5%"),
        )
    ]
    leidos = {f.periodo for f in compras}
    salida = []
    for lc in lcs:
        partes = (lc.referencia or "").split("-")  # aduana-ano-regimen-numero
        if len(partes) != 4 or not any(p >= lc.periodo for p in leidos):
            continue
        aduana, numero = partes[0], _sin_ceros(partes[3])
        encontrada = any(
            (_sin_ceros(f.numero) == numero and (not f.serie or aduana in f.serie or f.serie in aduana))
            or numero in re.sub(r"\D", " ", f.dam or "").split()
            or (lc.referencia and lc.referencia in (f.dam or ""))
            for f in dams
        )
        if encontrada:
            continue
        salida.append(_hallazgo(
            "H9", lc.periodo, "media", lc.monto,
            f"DAM {lc.referencia} con percepción de S/ {lc.monto:,.2f} (LC {lc.documento}) que no está en el registro de compras",
            libro="RCE", clave=lc.documento,
            detalle={"dam": lc.referencia, "lc": lc.documento, "percepcion": _r(lc.monto),
                     "fecha_liquidacion": lc.fecha_emision.isoformat() if lc.fecha_emision else None},
        ))
    return salida


CONCEPTOS_H10 = (
    ("ventas_base", "Ventas (base)", "RVIE", "base"),
    ("igv_ventas", "IGV de ventas", "RVIE", "igv"),
    ("compras_base", "Compras (base)", "RCE", "base"),
    ("credito", "Crédito fiscal", "RCE", "igv"),
)


def _h10(db: Session, empresa: Empresa, anio: int) -> list[dict]:
    desde, hasta = f"{anio}-01", f"{anio}-12"
    declaraciones = {
        d.periodo: d for d in db.query(LiquidacionDeclaracion).filter(
            LiquidacionDeclaracion.empresa_id == empresa.id, LiquidacionDeclaracion.vigente.is_(True),
            LiquidacionDeclaracion.periodo >= desde, LiquidacionDeclaracion.periodo <= hasta,
        )
    }
    if not declaraciones:
        return []
    cifras = cifras_por_mes(db, [empresa.id], desde, hasta).get(empresa.id, {})
    tolerancia = REGLAS["tolerancia_declarado"]
    salida = []
    for periodo, decl in sorted(declaraciones.items()):
        libros = cifras.get(periodo, {})
        # Solo con el registro presentado (preliminar): la propuesta todavia puede cambiar.
        if not libros or any(v.get("fuente") != FUENTE_PRELIMINAR for v in libros.values()):
            continue
        declarado = _declarado(decl.casillas)
        diferencias = []
        for clave, texto, libro, campo in CONCEPTOS_H10:
            registrado = (libros.get(libro) or {}).get(campo, 0) or 0
            diferencia = _r(registrado - declarado[clave])
            if abs(diferencia) > tolerancia:
                diferencias.append({"concepto": texto, "registrado": _r(registrado), "declarado": declarado[clave],
                                    "diferencia": diferencia, "igv": campo == "igv"})
        if not diferencias:
            continue
        monto = max((abs(d["diferencia"]) for d in diferencias if d["igv"]), default=0)
        salida.append(_hallazgo(
            "H10", periodo, "media", monto,
            "Diferencia en " + ", ".join(d["concepto"].lower() for d in diferencias),
            clave="mes", detalle={"diferencias": diferencias, "num_orden": decl.num_orden},
        ))
    return salida


# ---------------------------------------------------------------- calculo y guardado

def calcular(db: Session, empresa: Empresa, anio: int) -> list[dict]:
    desde, hasta = f"{anio}-01", f"{anio}-12"
    ventas = filas_vigentes(db, empresa.id, "RVIE", desde, hasta)
    compras = filas_vigentes(db, empresa.id, "RCE", desde, hasta)
    # El estado en SUNAT y la forma de pago salen del modulo Comprobantes (datos por RUC): solo
    # con la clave SOL validada, la misma regla que muestra los PDF (app/registro_sire.py).
    cpe = _comprobantes_de(db, empresa.ruc, ventas + compras) if empresa.clave_sol_validada_en else {}
    hallazgos = (
        _h1(cpe, ventas + compras) + _h4(ventas) + _h5(cpe, compras) + _h7(ventas, compras)
        + _h8(ventas, compras) + _h9(db, empresa, anio, compras) + _h10(db, empresa, anio)
    )
    unicos = {}
    for h in hallazgos:
        unicos.setdefault(h["clave"], h)
    return list(unicos.values())


def recalcular(db: Session, empresa: Empresa, anio: int, ahora: datetime | None = None) -> None:
    """
    Pone al dia los hallazgos del ano: crea los nuevos, actualiza los que siguen y marca resueltos
    (vigente False) los que ya no se cumplen. La revision del responsable se conserva. Commitea.
    """
    ahora = ahora or datetime.now(timezone.utc)
    nuevos = {h["clave"]: h for h in calcular(db, empresa, anio)}
    existentes = {
        h.clave: h for h in db.query(SireHallazgo).filter(
            SireHallazgo.empresa_id == empresa.id,
            SireHallazgo.periodo >= f"{anio}-01", SireHallazgo.periodo <= f"{anio}-12",
        )
    }
    for clave, h in nuevos.items():
        fila = existentes.get(clave)
        if fila is None:
            fila = SireHallazgo(empresa_id=empresa.id, clave=clave, detectado_en=ahora)
            db.add(fila)
        for campo in ("tipo", "periodo", "libro", "car_sunat", "gravedad", "monto", "descripcion", "detalle"):
            setattr(fila, campo, h[campo])
        fila.vigente, fila.resuelto_en, fila.actualizado_en = True, None, ahora
    for clave, fila in existentes.items():
        if clave not in nuevos and fila.vigente:
            fila.vigente, fila.resuelto_en, fila.actualizado_en = False, ahora, ahora
    db.commit()


def recalcular_seguro(db: Session, empresa_id: str, periodos: list[str]) -> None:
    """Despues de una lectura del SIRE: recalcula los anos de esos periodos sin romper la lectura si algo falla."""
    try:
        empresa = db.get(Empresa, empresa_id)
        if empresa is None:
            return
        for anio in sorted({int(p[:4]) for p in periodos if p}):
            recalcular(db, empresa, anio)
    except Exception:
        db.rollback()
        logger.exception(f"No se pudieron recalcular los hallazgos del SIRE de {empresa_id}")


def recalcular_todas(hoy: date | None = None) -> dict:
    """
    Cada madrugada: los hallazgos del ano de todas las empresas con registro del SIRE (y en el
    primer trimestre tambien los del ano anterior, que todavia se presenta y corrige).
    """
    from app.database import SessionLocal

    hoy = hoy or hoy_peru()
    anios = [hoy.year] + ([hoy.year - 1] if hoy.month <= 3 else [])
    db = SessionLocal()
    hechas, fallas = 0, 0
    try:
        for anio in anios:
            ids = [eid for (eid,) in db.query(LiquidacionComprobante.empresa_id).filter(
                LiquidacionComprobante.periodo >= f"{anio}-01", LiquidacionComprobante.periodo <= f"{anio}-12",
            ).distinct()]
            for eid in ids:
                try:
                    recalcular(db, db.get(Empresa, eid), anio)
                    hechas += 1
                except Exception:
                    db.rollback()
                    fallas += 1
                    logger.exception(f"Hallazgos del SIRE: fallo {eid} {anio}")
        logger.info(f"Hallazgos del SIRE recalculados: {hechas} empresa-ano(s), {fallas} con error")
        return {"recalculadas": hechas, "con_error": fallas}
    finally:
        db.close()


def abiertos_por_empresa(db: Session, empresa_ids: list[str], anio: int) -> dict:
    """
    {empresa_id: {"abiertos": n, "monto": s, "altas": n}} de los hallazgos vigentes sin revisar del
    ano. El monto en riesgo no suma los de gravedad baja (recordatorios, como la bancarizacion).
    """
    if not empresa_ids:
        return {}
    salida: dict = {}
    for eid, gravedad, monto in db.query(SireHallazgo.empresa_id, SireHallazgo.gravedad, SireHallazgo.monto).filter(
        SireHallazgo.empresa_id.in_(empresa_ids), SireHallazgo.vigente.is_(True), SireHallazgo.estado == "abierto",
        SireHallazgo.periodo >= f"{anio}-01", SireHallazgo.periodo <= f"{anio}-12",
    ):
        s = salida.setdefault(eid, {"abiertos": 0, "monto": 0.0, "altas": 0})
        s["abiertos"] += 1
        if gravedad != "baja":
            s["monto"] = _r(s["monto"] + (monto or 0))
        s["altas"] += gravedad == "alta"
    return salida
