"""
Modulo SIRE del menu (PLAN_MODULO_SIRE.md, fase A): la consulta del Registro
de Ventas y de Compras del ano con lo que ya se lee (app/registro_sire.py).
Solo lee: no pide nada a SUNAT. El estado de presentacion sigue en
Cumplimiento > SIRE (app/routers/sire.py), aca solo se muestra.
"""
import re

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.acceso import filtrar_empresas_visibles, obtener_empresa_visible
from app.cumplimiento import filtrar_activas_en_sunat
from app.database import get_db
from app.deps import get_usuario_actual
from app.hora_peru import hoy_peru
from app.models import Empresa, LiquidacionEmpresa, Usuario
from app.registro_sire import (
    LIBROS, anios_con_datos, buscar, cifras_por_mes, excel_registro, meses_del_anio, presentacion,
    registro_del_mes, resumen_anual, situacion_lectura, ultima_lectura,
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
    responsables = {
        u.id: _nombre(u)
        for u in db.query(Usuario).filter(Usuario.id.in_({e.asignado_a_usuario_id for e in empresas if e.asignado_a_usuario_id}))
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


def _cabecera(db: Session, empresa: Empresa) -> dict:
    lectura, detalle = situacion_lectura(_config(db, empresa.id))
    return {
        "empresa_id": empresa.id, "ruc": empresa.ruc, "razon_social": empresa.razon_social,
        "lectura": lectura, "lectura_detalle": detalle,
        "ultima_lectura": ultima_lectura(db, [empresa.id]).get(empresa.id),
        "archivos_visibles": bool(empresa.clave_sol_validada_en),
    }


@router.get("/empresas/{empresa_id}/resumen")
def resumen(empresa_id: str, anio: int | None = None, usuario: Usuario = Depends(get_usuario_actual),
            db: Session = Depends(get_db)):
    """Resumen anual: ventas, compras e IGV mes a mes (con el 0621 si se leyó), principales clientes y proveedores."""
    empresa = obtener_empresa_visible(empresa_id, usuario, db)
    anios = anios_con_datos(db, [empresa.id])
    anio = _anio_elegido(anio, anios)
    return {
        **_cabecera(db, empresa),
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
