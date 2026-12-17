"""
Modulo SIRE, fase D (PLAN_MODULO_SIRE.md): las dos versiones de cada mes
presentado y lo que cambia entre lecturas.

- Propuesta vs registrado: de un mes presentado se lee el preliminar (lo que la
  empresa registro) y tambien la propuesta de SUNAT, que queda guardada con
  fuente "propuesta". Los calculos no cambian: siguen usando solo lo vigente
  (app/comprobantes_vigentes.py), donde el preliminar manda. La propuesta de un
  mes presentado se vuelve a pedir si falta o si tiene mas de
  DIAS_REFRESCO_PROPUESTA (propuesta_por_leer); SireVersion recuerda que se
  leyo aunque haya venido vacia o SUNAT no la haya dado.
- comparaciones(): por libro y mes presentado, lo que la empresa excluyo de la
  propuesta, lo que agrego y lo que registro con otro monto. De ahi salen los
  hallazgos H2 y H3 (app/hallazgos_sire.py).
- Historial de cambios (SireCambio, anotar_cambios): lo que cambia entre la
  lectura anterior y la nueva de un libro y periodo despues de presentado.

Un comprobante se reconoce por emisor (en compras) + tipo + serie + numero sin
ceros, no por el CAR: la propuesta y el preliminar no siempre lo traen igual.
Las boletas de venta pueden venir resumidas en rangos (numero inicial y final):
un numero suelto cuenta si cae dentro de un rango del otro lado.
"""
import re
from bisect import bisect_left
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.comprobantes_vigentes import FUENTE_PRELIMINAR, FUENTE_PROPUESTA
from app.models import LiquidacionComprobante, SireCambio, SireVersion

DIAS_REFRESCO_PROPUESTA = 30
MAX_CAMBIOS_POR_LECTURA = 300  # mas que esto de una vez es un cambio de formato, no del registro
TOLERANCIA_MONTO = 0.01
# La propuesta nunca trae las liquidaciones de compra (app/comprobantes_vigentes.py).
TIPOS_FUERA_DE_LA_PROPUESTA = {"04"}


# ---------------------------------------------------------------- ayudas

def _campo(datos: dict | None, *partes: str) -> str:
    """El primer valor no vacio de una columna del SIRE cuyo nombre (normalizado) contiene todas las partes."""
    for clave, valor in (datos or {}).items():
        if all(p in clave for p in partes) and str(valor or "").strip():
            return str(valor).strip()
    return ""


def _sin_ceros(numero: str) -> str:
    return (numero or "").strip().lstrip("0") or "0"


def _entero(texto: str) -> int | None:
    texto = re.sub(r"\D", "", texto or "")
    return int(texto) if texto else None


def _valor(f, campo: str):
    return f.get(campo) if isinstance(f, dict) else getattr(f, campo, None)


def montos(f) -> dict:
    """base, igv y total de una fila guardada o de una fila nueva de la lectura (dict), como base_de / igv_de."""
    v = lambda c: float(_valor(f, c) or 0)  # noqa: E731
    return {
        "base": round(v("base_gravada") + v("descuento_base") + v("base_dgng"), 2),
        "igv": round(v("igv") + v("descuento_igv") + v("igv_dgng"), 2),
        "total": round(v("total"), 2),
    }


def periodo_mas(periodo: str, n: int) -> str:
    total = int(periodo[:4]) * 12 + int(periodo[5:7]) - 1 + n
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def meses_entre(desde: str, hasta: str) -> int:
    """Cuantos meses van de desde a hasta ("AAAA-MM"); negativo si hasta es anterior."""
    return (int(hasta[:4]) - int(desde[:4])) * 12 + int(hasta[5:7]) - int(desde[5:7])


def clave_cp(libro: str, f) -> tuple:
    """(emisor, tipo, serie, numero sin ceros). En ventas el emisor es la empresa: va vacio."""
    emisor = _sin_ceros(_valor(f, "doc_contraparte") or "") if libro == "RCE" else ""
    return (emisor, (_valor(f, "tipo_comprobante") or "").strip(), (_valor(f, "serie") or "").strip().upper(),
            _sin_ceros(_valor(f, "numero") or ""))


class Indice:
    """Comprobantes de un lado (un mes, o todos los meses) para saber si otro esta, y en que periodo."""

    def __init__(self, libro: str):
        self.libro = libro
        self.exactas: dict[tuple, str] = {}
        self.rangos: dict[tuple, list] = defaultdict(list)
        self.numeros: dict[tuple, list] = defaultdict(list)  # (numero, periodo) por emisor-tipo-serie, para los rangos
        self._ordenado = True

    def agregar(self, f) -> None:
        clave = clave_cp(self.libro, f)
        periodo = _valor(f, "periodo") or ""
        self.exactas.setdefault(clave, periodo)
        ini, fin = _entero(_valor(f, "numero")), _entero(_campo(_valor(f, "datos"), "nro final"))
        if ini is not None:
            self.numeros[clave[:3]].append((ini, periodo))
            self._ordenado = False
        if ini is not None and fin is not None and fin > ini:
            self.rangos[clave[:3]].append((ini, fin, periodo))

    def donde(self, f) -> str | None:
        """Periodo en que esta el comprobante f (o el rango de f entero), o None."""
        clave = clave_cp(self.libro, f)
        if clave in self.exactas:
            return self.exactas[clave]
        ini = _entero(_valor(f, "numero"))
        if ini is None:
            return None
        fin = _entero(_campo(_valor(f, "datos"), "nro final"))
        fin = fin if fin is not None and fin > ini else ini
        for a, b, periodo in self.rangos.get(clave[:3], ()):
            if a <= ini and fin <= b:
                return periodo
        if fin > ini:
            # Un rango (boletas resumidas) esta si algun numero suelto del otro lado cae dentro.
            if not self._ordenado:
                for lista in self.numeros.values():
                    lista.sort()
                self._ordenado = True
            numeros = self.numeros.get(clave[:3], [])
            i = bisect_left(numeros, (ini, ""))
            if i < len(numeros) and numeros[i][0] <= fin:
                return numeros[i][1]
        return None


# ---------------------------------------------------------------- versiones leidas

def ultima_propuesta(db: Session, empresa_id: str, libro: str, periodo: str) -> datetime | None:
    """Cuando se leyo por ultima vez la propuesta (aunque haya venido vacia o con error), o None."""
    v = db.query(SireVersion.leido_en).filter(
        SireVersion.empresa_id == empresa_id, SireVersion.libro == libro, SireVersion.periodo == periodo,
        SireVersion.fuente == FUENTE_PROPUESTA,
    ).scalar()
    if v is not None:
        return v
    C = LiquidacionComprobante
    return db.query(func.max(C.leido_en)).filter(
        C.empresa_id == empresa_id, C.libro == libro, C.periodo == periodo, C.fuente == FUENTE_PROPUESTA,
    ).scalar()


def _sin_zona(momento: datetime) -> datetime:
    return momento.replace(tzinfo=None) if momento.tzinfo else momento


def propuesta_por_leer(db: Session, empresa_id: str, libro: str, periodo: str, ahora: datetime | None = None) -> bool:
    """La propuesta de un mes presentado falta o tiene mas de DIAS_REFRESCO_PROPUESTA."""
    ahora = ahora or datetime.now(timezone.utc)
    ultima = ultima_propuesta(db, empresa_id, libro, periodo)
    # Sin zona para comparar: SQLite (pruebas) devuelve las fechas sin zona.
    return ultima is None or _sin_zona(ultima) < _sin_zona(ahora.astimezone(timezone.utc)) - timedelta(days=DIAS_REFRESCO_PROPUESTA)


def registrar_version(db: Session, empresa_id: str, libro: str, periodo: str, fuente: str,
                      comprobantes: int | None, error: str | None = None, ahora: datetime | None = None) -> None:
    """Anota la lectura de una version (sin commit)."""
    v = db.query(SireVersion).filter(
        SireVersion.empresa_id == empresa_id, SireVersion.libro == libro, SireVersion.periodo == periodo,
        SireVersion.fuente == fuente,
    ).first()
    if v is None:
        v = SireVersion(empresa_id=empresa_id, libro=libro, periodo=periodo, fuente=fuente)
        db.add(v)
    v.leido_en = ahora or datetime.now(timezone.utc)
    v.comprobantes = comprobantes
    v.error = (error or "")[:300] or None


def meses_por_completar(db: Session, empresa_id: str, desde: str, hasta: str, ahora: datetime | None = None) -> list[str]:
    """
    Meses desde..hasta ya presentados (con preliminar) a los que les falta la propuesta o la
    tienen vieja, ordenados. Los lee la historia de cada tarde (encolar_historia_sire).
    """
    ahora = ahora or datetime.now(timezone.utc)
    limite = _sin_zona(ahora.astimezone(timezone.utc)) - timedelta(days=DIAS_REFRESCO_PROPUESTA)
    C = LiquidacionComprobante
    con_preliminar = set(db.query(C.libro, C.periodo).filter(
        C.empresa_id == empresa_id, C.fuente == FUENTE_PRELIMINAR, C.periodo >= desde, C.periodo <= hasta,
    ).distinct())
    if not con_preliminar:
        return []
    leidas = {
        (libro, periodo): leido for libro, periodo, leido in db.query(SireVersion.libro, SireVersion.periodo, SireVersion.leido_en).filter(
            SireVersion.empresa_id == empresa_id, SireVersion.fuente == FUENTE_PROPUESTA,
            SireVersion.periodo >= desde, SireVersion.periodo <= hasta,
        )
    }
    for libro, periodo, leido in db.query(C.libro, C.periodo, func.max(C.leido_en)).filter(
        C.empresa_id == empresa_id, C.fuente == FUENTE_PROPUESTA, C.periodo >= desde, C.periodo <= hasta,
    ).group_by(C.libro, C.periodo):
        leidas.setdefault((libro, periodo), leido)
    return sorted({
        periodo for libro, periodo in con_preliminar
        if leidas.get((libro, periodo)) is None or _sin_zona(leidas[(libro, periodo)]) < limite
    })


# ---------------------------------------------------------------- historial de cambios

def foto(f) -> dict:
    return {**montos(f), "periodo": _valor(f, "periodo") or ""}


def _distinta(a: dict, b: dict) -> bool:
    return a["periodo"] != b["periodo"] or any(abs(a[c] - b[c]) > TOLERANCIA_MONTO for c in ("base", "igv", "total"))


def anotar_cambios(db: Session, empresa_id: str, libro: str, periodo: str, fuente: str,
                   antes: dict, filas: list[dict], ahora: datetime) -> int:
    """
    Compara la lectura anterior de un libro y periodo (antes: {car: fila guardada}, del periodo y
    de los CAR de la lectura nueva) con la nueva (filas) y guarda lo que cambio. La primera lectura
    (antes vacio) no es un cambio. Sin commit. Devuelve cuantos cambios hubo.
    """
    if not antes:
        return 0
    nuevas = {f["car_sunat"][:40]: f for f in filas}
    cambios = []
    for car, f in nuevas.items():
        previa = antes.get(car)
        if previa is None:
            cambios.append(("agregado", f, None, foto(f)))
        elif _distinta(foto(previa), foto(f)):
            cambios.append(("modificado", f, foto(previa), foto(f)))
    for car, previa in antes.items():
        if car not in nuevas and previa.periodo == periodo:
            cambios.append(("quitado", previa, foto(previa), None))
    if not cambios:
        return 0
    if len(cambios) > MAX_CAMBIOS_POR_LECTURA:
        cuenta = defaultdict(int)
        for cambio, *_ in cambios:
            cuenta[cambio] += 1
        db.add(SireCambio(empresa_id=empresa_id, libro=libro, periodo=periodo, fuente=fuente, cambio="masivo",
                          detectado_en=ahora, despues=dict(cuenta)))
        return len(cambios)
    for cambio, f, previa, nueva in cambios:
        db.add(SireCambio(
            empresa_id=empresa_id, libro=libro, periodo=periodo, fuente=fuente, cambio=cambio, detectado_en=ahora,
            car_sunat=(_valor(f, "car_sunat") or "")[:40], tipo_comprobante=(_valor(f, "tipo_comprobante") or "")[:4],
            serie=(_valor(f, "serie") or "")[:20], numero=(_valor(f, "numero") or "")[:20],
            doc_contraparte=(_valor(f, "doc_contraparte") or "")[:15],
            nombre_contraparte=(_valor(f, "nombre_contraparte") or "")[:200], antes=previa, despues=nueva,
        ))
    return len(cambios)


# ---------------------------------------------------------------- propuesta vs registrado

def _resumen(filas: list) -> dict:
    return {"cantidad": len(filas), "igv": round(sum(montos(f)["igv"] for f in filas), 2),
            "total": round(sum(montos(f)["total"] for f in filas), 2)}


def comparaciones(db: Session, empresa_id: str, desde: str, hasta: str) -> list[dict]:
    """
    Por libro y mes presentado (con preliminar) de desde..hasta, ordenado:

      comparable   False si la propuesta del mes todavia no se leyo (o SUNAT no la dio)
      excluidos    filas de la propuesta que la empresa no registro en ningun mes
      en_otro_mes  [(fila de la propuesta, periodo en que se registro)]
      agregados    filas del registro que no estan en ninguna propuesta (sin las LC)
      distintos    [(fila de la propuesta, fila del registro)] con IGV o total distinto
    """
    C = LiquidacionComprobante
    # Lo registrado o propuesto en otros meses cuenta: una compra se puede anotar hasta 12 meses despues.
    filas = db.query(C).filter(
        C.empresa_id == empresa_id, C.fuente.in_((FUENTE_PRELIMINAR, FUENTE_PROPUESTA)),
        C.periodo >= periodo_mas(desde, -12), C.periodo <= periodo_mas(hasta, 12),
    ).all()
    del_mes: dict = defaultdict(lambda: {FUENTE_PRELIMINAR: [], FUENTE_PROPUESTA: []})
    registradas = {libro: Indice(libro) for libro in ("RVIE", "RCE")}
    propuestas = {libro: Indice(libro) for libro in ("RVIE", "RCE")}
    for f in filas:
        (registradas if f.fuente == FUENTE_PRELIMINAR else propuestas)[f.libro].agregar(f)
        if desde <= f.periodo <= hasta:
            del_mes[(f.libro, f.periodo)][f.fuente].append(f)
    versiones = {
        (v.libro, v.periodo): v for v in db.query(SireVersion).filter(
            SireVersion.empresa_id == empresa_id, SireVersion.fuente == FUENTE_PROPUESTA,
            SireVersion.periodo >= desde, SireVersion.periodo <= hasta,
        )
    }
    salida = []
    for (libro, periodo), lados in sorted(del_mes.items(), key=lambda x: (x[0][1], x[0][0] != "RVIE")):
        registro, propuesta = lados[FUENTE_PRELIMINAR], lados[FUENTE_PROPUESTA]
        if not registro:
            continue  # sin presentar, o presentado sin reemplazar la propuesta: no hay dos versiones
        v = versiones.get((libro, periodo))
        leida = max((f.leido_en for f in propuesta), default=None)
        comparable = bool(propuesta) or (v is not None and not v.error and v.comprobantes is not None)
        item = {
            "libro": libro, "periodo": periodo, "comparable": comparable,
            "propuesta_leida_en": (v.leido_en if v is not None else leida),
            "propuesta_error": v.error if v is not None and not propuesta else None,
            "registrado": _resumen(registro), "propuesta": _resumen(propuesta),
            "excluidos": [], "en_otro_mes": [], "agregados": [], "distintos": [],
        }
        salida.append(item)
        if not comparable:
            continue
        en_registro, en_propuesta = Indice(libro), Indice(libro)
        for f in registro:
            en_registro.agregar(f)
        for f in propuesta:
            en_propuesta.agregar(f)
        registro_por_clave = {clave_cp(libro, f): f for f in registro}
        for p in propuesta:
            if en_registro.donde(p) is not None:
                r = registro_por_clave.get(clave_cp(libro, p))
                if r is not None:
                    mp, mr = montos(p), montos(r)
                    if abs(mp["igv"] - mr["igv"]) > 1 or abs(mp["total"] - mr["total"]) > 1:
                        item["distintos"].append((p, r))
                continue
            otro = registradas[libro].donde(p)
            if otro is not None:
                item["en_otro_mes"].append((p, otro))
            else:
                item["excluidos"].append(p)
        for r in registro:
            if r.tipo_comprobante in TIPOS_FUERA_DE_LA_PROPUESTA and libro == "RCE":
                continue
            if en_propuesta.donde(r) is None and propuestas[libro].donde(r) is None:
                item["agregados"].append(r)
    return salida
