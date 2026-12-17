"""
Modulo SIRE del menu (PLAN_MODULO_SIRE.md): la consulta del Registro de
Ventas y de Compras del ano con lo que ya se lee (app/registro_sire.py, fase A)
y la cobertura (fase B): que meses del ano faltan leer, por que una empresa no
se lee y "Leer ahora". Fase C: hallazgos del registro y su revision
(app/hallazgos_sire.py). Fase D: propuesta de SUNAT vs registrado por mes e
historial de cambios despues de presentado (app/versiones_sire.py). Fase E: padrones publicos
de SUNAT y tipo de cambio (app/padrones.py) en los hallazgos y en cada fila del registro. Las credenciales se guardan y prueban con las rutas de la
Liquidacion (/empresas/{id}/liquidacion/api y /probar), que no exigen activarla.
El estado de presentacion sigue en Cumplimiento > SIRE (app/routers/sire.py).
"""
import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.acceso import filtrar_empresas_visibles, obtener_empresa_visible
from app.cartera import puede_trabajar
from app.cumplimiento import filtrar_activas_en_sunat
from app.database import get_db
from app.deps import get_usuario_actual
from app.hora_peru import hoy_peru
from app.datos_por_ruc import clave_en_pausa
from app.jobs_liquidacion import MESES_LECTURA_AHORA, leer_sire_ahora, tiene_api_sire
from app.jobs_liquidacion import lecturas_en_curso as lecturas_pendientes
from app.hallazgos_sire import REGLAS, TIPOS, abiertos_por_empresa, recalcular
from app.lectura_sire import lee_sire
from app.padrones import estado_descargas
from app.models import CredencialSol, Empresa, LiquidacionComprobante, LiquidacionEmpresa, SireCambio, SireHallazgo, Usuario
from app.versiones_sire import DIAS_REFRESCO_PROPUESTA, comparaciones
from app.registro_sire import (
    LIBROS, _comprobante, _comprobantes_de, anios_con_datos, buscar, cifras_por_mes, excel_registro, lecturas_en_curso, meses_del_anio,
    meses_esperados, meses_leidos, presentacion, registro_del_mes, resumen_anual, sin_periodos_en_sunat,
    situacion_lectura, ultima_lectura, ultima_lectura_con_error,
)

router = APIRouter(prefix="/sire", tags=["modulo-sire"])

PERIODO = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
LIBRO = "^(RVIE|RCE)$"


def _nombre(usuario: Usuario | None) -> str | None:
    if usuario is None:
        return None
    return " ".join(p for p in (usuario.nombre, usuario.apellidos) if p) or usuario.email


def _periodo(periodo: str) -> str:
    if not PERIODO.match(periodo or ""):
        raise HTTPException(status_code=422, detail="El periodo va como AAAA-MM")
    if periodo > hoy_peru().strftime("%Y-%m"):
        raise HTTPException(status_code=422, detail="Ese mes todavía no empieza")
    return periodo


def _anio(anio: int) -> int:
    if not 2000 <= anio <= hoy_peru().year:
        raise HTTPException(status_code=422, detail="Año fuera de rango")
    return anio


def _anio_elegido(anio: int | None, anios: list[int]) -> int:
    if anio:
        return _anio(anio)
    actual = hoy_peru().year
    return actual if actual in anios or not anios else anios[0]


def _config(db: Session, empresa_id: str) -> LiquidacionEmpresa | None:
    return db.get(LiquidacionEmpresa, empresa_id)


@router.get("/panel")
def panel(anio: int | None = None, usuario: Usuario = Depends(get_usuario_actual), db: Session = Depends(get_db)):
    """Todas las empresas que ve el usuario con las cifras del registro de cada mes del año y su presentación."""
    empresas = (
        filtrar_activas_en_sunat(filtrar_empresas_visibles(db.query(Empresa), usuario))
        .filter(Empresa.activo.is_(True))
        .order_by(Empresa.razon_social)
        .all()
    )
    ids = [e.id for e in empresas]
    anios = anios_con_datos(db, ids)
    anio = _anio_elegido(anio, anios)
    meses = meses_del_anio(anio)
    cifras = cifras_por_mes(db, ids, meses[0], meses[-1])
    estados = presentacion(db, empresas, anio)
    lecturas = ultima_lectura(db, ids)
    configs = {c.empresa_id: c for c in db.query(LiquidacionEmpresa).filter(LiquidacionEmpresa.empresa_id.in_(ids))} if ids else {}
    leidos = meses_leidos(db, ids, meses[0], meses[-1])
    en_curso = lecturas_en_curso(db, ids)
    hallazgos = abiertos_por_empresa(db, ids, anio)
    sin_periodos = sin_periodos_en_sunat(db, ids)
    responsables = {
        u.id: _nombre(u)
        for u in db.query(Usuario).filter(Usuario.id.in_({e.asignado_a_usuario_id for e in empresas if e.asignado_a_usuario_id}))
    }
    marcaron = {
        u.id: _nombre(u)
        for u in db.query(Usuario).filter(Usuario.id.in_({e.sin_sire_por_usuario_id for e in empresas if e.sin_sire_por_usuario_id}))
    }

    filas = []
    for e in empresas:
        lectura, detalle = situacion_lectura(configs.get(e.id))
        de_la_empresa, de_estado = cifras.get(e.id, {}), estados.get(e.id, {})
        filas.append({
            "empresa_id": e.id, "ruc": e.ruc, "razon_social": e.razon_social,
            "responsable_id": e.asignado_a_usuario_id, "responsable_nombre": responsables.get(e.asignado_a_usuario_id),
            "lectura": lectura, "lectura_detalle": detalle, "ultima_lectura": lecturas.get(e.id),
            "archivos_visibles": bool(e.clave_sol_validada_en),
            **_cobertura(e, anio, leidos.get(e.id, set())),
            "en_curso": en_curso.get(e.id),
            "hallazgos": hallazgos.get(e.id),
            "sin_sire": _sin_sire(e, marcaron),
            "sugerir_sin_sire": e.sin_sire_en is None and e.id in sin_periodos and not de_la_empresa,
            "meses": {
                p: {"rvie": de_la_empresa.get(p, {}).get("RVIE"), "rce": de_la_empresa.get(p, {}).get("RCE"),
                    "presentacion": de_estado.get(p)}
                for p in meses if p in de_la_empresa or p in de_estado
            },
        })
    con_datos = [p for f in filas for p, m in f["meses"].items() if m["rvie"] or m["rce"]]
    return {
        "anio": anio,
        "anios": sorted(set(anios) | {hoy_peru().year}, reverse=True),
        "ultimo_periodo": max(con_datos) if con_datos else None,
        "responsables": sorted(({"id": k, "nombre": v} for k, v in responsables.items()), key=lambda r: r["nombre"] or ""),
        "empresas": filas,
    }


def _sin_sire(empresa: Empresa, nombres: dict) -> dict | None:
    if empresa.sin_sire_en is None:
        return None
    return {"en": empresa.sin_sire_en, "motivo": empresa.sin_sire_motivo or "",
            "por": nombres.get(empresa.sin_sire_por_usuario_id)}


def _cobertura(empresa: Empresa, anio: int, leidos: set[str]) -> dict:
    """Cuantos meses del ano (hasta hoy, desde el inicio de actividades) ya tienen el SIRE leido."""
    esperados = meses_esperados(empresa, anio)
    return {"meses_esperados": len(esperados), "meses_leidos": len([m for m in esperados if m in leidos]),
            "meses_sin_leer": [m for m in esperados if m not in leidos]}


def _cabecera(db: Session, empresa: Empresa, usuario: Usuario, anio: int) -> dict:
    config = _config(db, empresa.id)
    lectura, detalle = situacion_lectura(config)
    responsable = db.get(Usuario, empresa.asignado_a_usuario_id) if empresa.asignado_a_usuario_id else None
    tiene_clave = db.query(CredencialSol.id).filter(CredencialSol.empresa_id == empresa.id).first() is not None
    leidos = meses_leidos(db, [empresa.id], f"{anio}-01", f"{anio}-12").get(empresa.id, set())
    return {
        "empresa_id": empresa.id, "ruc": empresa.ruc, "razon_social": empresa.razon_social,
        "lectura": lectura, "lectura_detalle": detalle,
        "ultima_lectura": ultima_lectura(db, [empresa.id]).get(empresa.id),
        "archivos_visibles": bool(empresa.clave_sol_validada_en),
        # Fase B: quien puede cargar las credenciales y leer, y como va el ano.
        "responsable_nombre": _nombre(responsable),
        "puede_editar_api": bool(empresa.asignado_a_usuario_id) and empresa.asignado_a_usuario_id == usuario.id,
        "puede_trabajar": puede_trabajar(db, empresa, usuario),
        "tiene_api": bool(config and config.api_client_id and config.api_secret_cifrado),
        "api_estado": config.api_estado if config else "sin_configurar",
        "api_mensaje": config.api_mensaje if config else None,
        "api_probado_en": config.api_probado_en if config else None,
        "tiene_clave_sol": tiene_clave,
        "clave_en_pausa": clave_en_pausa(empresa),
        "en_curso": lecturas_en_curso(db, [empresa.id]).get(empresa.id),
        "hallazgos": abiertos_por_empresa(db, [empresa.id], anio).get(empresa.id),
        "ultimo_error": ultima_lectura_con_error(db, empresa.id),
        **_cobertura(empresa, anio, leidos),
        "sin_sire": _sin_sire(empresa, {empresa.sin_sire_por_usuario_id: _nombre(db.get(Usuario, empresa.sin_sire_por_usuario_id))}
                              if empresa.sin_sire_por_usuario_id else {}),
        "sugerir_sin_sire": empresa.sin_sire_en is None and not leidos and bool(sin_periodos_en_sunat(db, [empresa.id])),
    }


@router.get("/empresas/{empresa_id}/resumen")
def resumen(empresa_id: str, anio: int | None = None, usuario: Usuario = Depends(get_usuario_actual),
            db: Session = Depends(get_db)):
    """Resumen anual: ventas, compras e IGV mes a mes (con el 0621 si se leyó), principales clientes y proveedores."""
    empresa = obtener_empresa_visible(empresa_id, usuario, db)
    anios = anios_con_datos(db, [empresa.id])
    anio = _anio_elegido(anio, anios)
    return {
        **_cabecera(db, empresa, usuario, anio),
        "anios": sorted(set(anios) | {hoy_peru().year}, reverse=True),
        **resumen_anual(db, empresa, anio),
    }


@router.get("/empresas/{empresa_id}/registro")
def registro(empresa_id: str, periodo: str = Query(..., description="AAAA-MM"), libro: str = Query("RVIE", pattern=LIBRO),
             usuario: Usuario = Depends(get_usuario_actual), db: Session = Depends(get_db)):
    """El registro de ventas o de compras de un mes, fila por fila, con los PDF / XML / CDR ya traídos."""
    _periodo(periodo)
    empresa = obtener_empresa_visible(empresa_id, usuario, db)
    return registro_del_mes(db, empresa, libro, periodo)


@router.get("/empresas/{empresa_id}/buscar")
def buscar_en_el_anio(empresa_id: str, q: str = Query(..., min_length=2, max_length=100), anio: int | None = None,
                      usuario: Usuario = Depends(get_usuario_actual), db: Session = Depends(get_db)):
    """Busca en ventas y compras del año: RUC o nombre, serie-número, número o monto total."""
    empresa = obtener_empresa_visible(empresa_id, usuario, db)
    anio = _anio(anio) if anio else hoy_peru().year
    if len(q.strip()) < 2:
        raise HTTPException(status_code=422, detail="Escribe al menos 2 caracteres")
    return buscar(db, empresa, anio, q)


@router.get("/empresas/{empresa_id}/excel")
def excel(
    empresa_id: str,
    periodo: str | None = Query(None, description="AAAA-MM: un mes"),
    anio: int | None = Query(None, description="AAAA: el año completo"),
    libro: str | None = Query(None, pattern=LIBRO),
    usuario: Usuario = Depends(get_usuario_actual),
    db: Session = Depends(get_db),
):
    """El registro en Excel (.xlsx), con las columnas del SIRE: un mes o el año, ventas, compras o los dos."""
    if bool(periodo) == bool(anio):
        raise HTTPException(status_code=422, detail="Indica un mes o un año")
    if periodo:
        desde = hasta = _periodo(periodo)
        rango = periodo
    else:
        desde, hasta = f"{_anio(anio)}-01", f"{anio}-12"
        rango = f"año {anio}"
    empresa = obtener_empresa_visible(empresa_id, usuario, db)
    libros = (libro,) if libro else LIBROS
    contenido, filas = excel_registro(db, empresa, libros, desde, hasta, rango)
    if not filas:
        raise HTTPException(status_code=404, detail="No hay comprobantes del SIRE en ese periodo")
    parte = {"RVIE": " ventas", "RCE": " compras"}.get(libro or "", "")
    nombre = f"SIRE {empresa.ruc} {periodo or anio}{parte}.xlsx"
    return Response(
        content=contenido,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{nombre}"', "Cache-Control": "no-store"},
    )


@router.post("/empresas/{empresa_id}/leer", status_code=status.HTTP_202_ACCEPTED)
def leer_ahora(empresa_id: str, usuario: Usuario = Depends(get_usuario_actual), db: Session = Depends(get_db)):
    """
    "Leer ahora" (fase B): el SIRE del mes en curso (y del anterior hasta el dia 20) y, si
    caben, los meses mas recientes sin leer; como mucho MESES_LECTURA_AHORA. El resto del
    ano lo completa la historia de cada tarde.
    """
    empresa = obtener_empresa_visible(empresa_id, usuario, db)
    if not puede_trabajar(db, empresa, usuario):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Solo quien lleva esta empresa o un administrador puede leer el SIRE.")
    if empresa.sin_sire_en is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="La empresa está marcada como que no lleva SIRE. Vuelve a incluirla para leerlo.")
    config = _config(db, empresa.id)
    if not lee_sire(config) or not tiene_api_sire(db, empresa, config):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Primero guarda las credenciales de la API del SIRE y prueba la conexión.")
    if db.query(CredencialSol.id).filter(CredencialSol.empresa_id == empresa.id).first() is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="La empresa no tiene clave SOL guardada.")
    if clave_en_pausa(empresa):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="SUNAT no está dejando entrar con la clave SOL de esta empresa: revisa la clave antes de leer.")
    if lecturas_pendientes(db, empresa.id, datetime.now(timezone.utc)):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="Ya hay una lectura en curso para esta empresa. Espera a que termine.")
    meses = leer_sire_ahora(db, empresa, usuario.id)
    if not meses:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No hay meses para leer todavía.")
    return {"meses": meses, "maximo": MESES_LECTURA_AHORA, "minutos": len(meses) * 4}


# ---------------------------------------------------------------- Fase C: hallazgos

def _hallazgo(h: SireHallazgo, comprobantes: dict, nombres: dict) -> dict:
    return {
        "id": h.id, "tipo": h.tipo, "periodo": h.periodo, "libro": h.libro, "car": h.car_sunat,
        "gravedad": h.gravedad, "monto": h.monto, "descripcion": h.descripcion, "detalle": h.detalle or {},
        "vigente": h.vigente, "estado": h.estado, "motivo": h.motivo,
        "revisado_por": nombres.get(h.revisado_por_usuario_id), "revisado_en": h.revisado_en,
        "detectado_en": h.detectado_en, "resuelto_en": h.resuelto_en,
        "comprobante": comprobantes.get(h.car_sunat),
    }


def _comprobantes_por_car(db: Session, empresa: Empresa, cars: set[str]) -> dict:
    """{car: comprobante con sus archivos (modulo Comprobantes)} para el PDF a un clic de cada hallazgo."""
    if not cars or not empresa.clave_sol_validada_en:
        return {}
    filas = {}
    for f in db.query(LiquidacionComprobante).filter(
        LiquidacionComprobante.empresa_id == empresa.id, LiquidacionComprobante.car_sunat.in_(cars),
    ):
        filas.setdefault(f.car_sunat, f)
    encontrados = _comprobantes_de(db, empresa.ruc, list(filas.values()))
    return {car: _comprobante(encontrados.get(f.id)) for car, f in filas.items() if f.id in encontrados}


@router.get("/empresas/{empresa_id}/hallazgos")
def hallazgos(empresa_id: str, anio: int | None = None, usuario: Usuario = Depends(get_usuario_actual),
              db: Session = Depends(get_db)):
    """Los hallazgos del año, recalculados con el registro de hoy, con su revisión."""
    empresa = obtener_empresa_visible(empresa_id, usuario, db)
    anio = _anio(anio) if anio else hoy_peru().year
    recalcular(db, empresa, anio)
    filas = (
        db.query(SireHallazgo)
        .filter(SireHallazgo.empresa_id == empresa.id,
                SireHallazgo.periodo >= f"{anio}-01", SireHallazgo.periodo <= f"{anio}-12")
        .all()
    )
    orden_gravedad = {"alta": 0, "media": 1, "baja": 2}
    filas.sort(key=lambda h: (not h.vigente, orden_gravedad.get(h.gravedad, 3), h.tipo, h.periodo, -(h.monto or 0)))
    nombres = {
        u.id: _nombre(u)
        for u in db.query(Usuario).filter(Usuario.id.in_({h.revisado_por_usuario_id for h in filas if h.revisado_por_usuario_id}))
    }
    comprobantes = _comprobantes_por_car(db, empresa, {h.car_sunat for h in filas if h.car_sunat})
    return {
        "anio": anio,
        "reglas": REGLAS,
        "tipos": TIPOS,
        "padrones": estado_descargas(db),
        "puede_revisar": puede_trabajar(db, empresa, usuario),
        "archivos_visibles": bool(empresa.clave_sol_validada_en),
        "hallazgos": [_hallazgo(h, comprobantes, nombres) for h in filas],
    }


class RevisionHallazgo(BaseModel):
    estado: str = Field(pattern="^(abierto|corregido|justificado|no_aplica)$")
    motivo: str = Field(default="", max_length=500)


@router.put("/empresas/{empresa_id}/hallazgos/{hallazgo_id}")
def revisar_hallazgo(empresa_id: str, hallazgo_id: str, datos: RevisionHallazgo,
                     usuario: Usuario = Depends(get_usuario_actual), db: Session = Depends(get_db)):
    """Corregido / Justificado (con motivo) / No aplica, o volver a abrirlo. Queda quién y cuándo."""
    empresa = obtener_empresa_visible(empresa_id, usuario, db)
    if not puede_trabajar(db, empresa, usuario):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Solo quien lleva esta empresa o un administrador puede revisar sus hallazgos.")
    h = db.get(SireHallazgo, hallazgo_id)
    if h is None or h.empresa_id != empresa.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hallazgo no encontrado")
    motivo = datos.motivo.strip()
    if datos.estado == "justificado" and len(motivo) < 5:
        raise HTTPException(status_code=422, detail="Escribe por qué está justificado.")
    h.estado = datos.estado
    h.motivo = motivo if datos.estado != "abierto" else ""
    h.revisado_por_usuario_id = usuario.id if datos.estado != "abierto" else None
    h.revisado_en = datetime.now(timezone.utc) if datos.estado != "abierto" else None
    db.commit()
    return _hallazgo(h, _comprobantes_por_car(db, empresa, {h.car_sunat} if h.car_sunat else set()),
                     {usuario.id: _nombre(usuario)})


# ---------------------------------------------------------------- Fase D: propuesta vs registrado y cambios

MAX_CAMBIOS = 500


def _suma_igv(filas) -> float:
    return round(sum((f.igv or 0) + (f.descuento_igv or 0) + (f.igv_dgng or 0) for f in filas), 2)


@router.get("/empresas/{empresa_id}/versiones")
def versiones(empresa_id: str, anio: int | None = None, usuario: Usuario = Depends(get_usuario_actual),
              db: Session = Depends(get_db)):
    """
    Por libro y mes presentado: la propuesta de SUNAT contra lo registrado (cuantos excluidos,
    agregados, anotados en otro mes y con monto distinto), y el historial de cambios del año.
    El detalle de cada diferencia está en los hallazgos H2 / H3.
    """
    empresa = obtener_empresa_visible(empresa_id, usuario, db)
    anio = _anio(anio) if anio else hoy_peru().year
    meses = []
    for c in comparaciones(db, empresa.id, f"{anio}-01", f"{anio}-12"):
        meses.append({
            "libro": c["libro"], "periodo": c["periodo"], "comparable": c["comparable"],
            "propuesta_leida_en": c["propuesta_leida_en"], "propuesta_error": c["propuesta_error"],
            "registrado": c["registrado"], "propuesta": c["propuesta"],
            "excluidos": {"cantidad": len(c["excluidos"]), "igv": _suma_igv(c["excluidos"])},
            "agregados": {"cantidad": len(c["agregados"]), "igv": _suma_igv(c["agregados"])},
            "en_otro_mes": len(c["en_otro_mes"]),
            "distintos": len(c["distintos"]),
        })
    base = db.query(SireCambio).filter(
        SireCambio.empresa_id == empresa.id, SireCambio.periodo >= f"{anio}-01", SireCambio.periodo <= f"{anio}-12",
    )
    total = base.count()
    cambios = base.order_by(SireCambio.detectado_en.desc(), SireCambio.libro, SireCambio.serie, SireCambio.numero).limit(MAX_CAMBIOS).all()
    return {
        "anio": anio,
        "dias_refresco": DIAS_REFRESCO_PROPUESTA,
        "meses": meses,
        "cambios_total": total,
        "cambios": [{
            "id": c.id, "detectado_en": c.detectado_en, "libro": c.libro, "periodo": c.periodo, "fuente": c.fuente,
            "cambio": c.cambio, "tipo": c.tipo_comprobante, "serie": c.serie, "numero": c.numero,
            "doc": c.doc_contraparte, "nombre": c.nombre_contraparte, "antes": c.antes, "despues": c.despues,
        } for c in cambios],
    }


# ---------------------------------------------------------------- Empresas que no llevan SIRE

class SinSire(BaseModel):
    sin_sire: bool
    motivo: str = Field(default="", max_length=200)


@router.put("/empresas/{empresa_id}/sin-sire")
def marcar_sin_sire(empresa_id: str, datos: SinSire, usuario: Usuario = Depends(get_usuario_actual),
                    db: Session = Depends(get_db)):
    """
    Marca que la empresa no lleva SIRE (persona natural en el Nuevo RUS, sin obligacion...), con
    motivo, o la vuelve a incluir. Sale del panel del SIRE y los robots no le leen el SIRE.
    """
    empresa = obtener_empresa_visible(empresa_id, usuario, db)
    if not puede_trabajar(db, empresa, usuario):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Solo quien lleva esta empresa o un administrador puede cambiar esto.")
    motivo = datos.motivo.strip()
    if datos.sin_sire:
        if len(motivo) < 5:
            raise HTTPException(status_code=422, detail="Escribe por qué no lleva SIRE (por ejemplo: Nuevo RUS).")
        empresa.sin_sire_en, empresa.sin_sire_motivo, empresa.sin_sire_por_usuario_id = datetime.now(timezone.utc), motivo, usuario.id
    else:
        empresa.sin_sire_en = empresa.sin_sire_motivo = empresa.sin_sire_por_usuario_id = None
    db.commit()
    return {"sin_sire": _sin_sire(empresa, {usuario.id: _nombre(usuario)})}
