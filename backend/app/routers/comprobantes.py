"""
Comprobantes de pago de una empresa: lista del mes, detalle con items,
descarga a pedido, archivos sueltos y el ZIP del mes (Fases 2 y 3). Los datos
son por RUC (app/cpe.py): una empresa ve los de su RUC solo si su Clave SOL ya
entro bien a SUNAT (Empresa.clave_sol_validada_en, Fase 0), aunque los haya
bajado la clave de otro estudio.
"""
import io
import mimetypes
import os
import re
import tempfile
import zipfile

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from app.acceso import filtrar_empresas_visibles, obtener_empresa_visible
from app.moneda import importe_en_moneda
from app.almacenamiento import AlmacenamientoError, leer_documento
from app.cpe import (
    SIN_ARCHIVO_ANULADO, emisor_sin_archivos, estado_a_mostrar,
    CLAVE_CADENA, MAX_ADJUNTO, AdjuntoInvalido, archivo_suelto, avance_del_mes, descargar_a_pedido,
    detalle_de, es_adjunto, es_reporte, estado_zip_anual, guardar_adjunto, pedir_lo_que_falta, pedir_zip_periodos,
    periodos_entre, texto_rango, actividad_por_ruc, estado_zip_masivo, pedir_zip_masivo, pedir_traer_de_sunat,
    CLAVE_TRAER_TODAS, MAX_MESES_TRAER, puede_adjuntar, quitar_adjunto, resumen_csv, resumen_por_ruc, sincronizar_lista, zip_del_mes, tipos_de_archivo,
)
from app.cpe_sunat import ErrorIngreso
from app.database import get_db
from app.deps import get_usuario_actual
from app.hora_peru import hoy_peru
from app.lectura_sire import condicion_lee_sire
from app.models import CpeComprobante, Empresa, LiquidacionEmpresa, Usuario
from app.schemas import (
    CpeArchivoItem, CpeAvance, CpeComprobanteItem, CpeListaRespuesta, CpePanelEmpresa, CpePanelRespuesta, CpeZipAnual,
    CpeTraerTodas, CpeZipMasivo,
)

router = APIRouter(prefix="/empresas/{empresa_id}/comprobantes", tags=["comprobantes"])

PERIODO = re.compile(r"^\d{4}-\d{2}$")


def _periodo(periodo: str) -> str:
    if not PERIODO.match(periodo):
        raise HTTPException(status_code=422, detail="El periodo va como AAAA-MM")
    return periodo


def _empresa(empresa_id: str, usuario: Usuario, db: Session) -> Empresa:
    empresa = obtener_empresa_visible(empresa_id, usuario, db)
    if not empresa.clave_sol_validada_en:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Los comprobantes se muestran cuando la Clave SOL de esta empresa entra bien a SUNAT. "
                   "Revisa la clave o espera la próxima consulta del buzón.",
        )
    return empresa


def _comprobante(empresa: Empresa, comprobante_id: str, db: Session) -> CpeComprobante:
    c = db.query(CpeComprobante).filter(CpeComprobante.id == comprobante_id, CpeComprobante.ruc == empresa.ruc).first()
    if not c:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Comprobante no encontrado")
    return c


def _item(c: CpeComprobante, con_detalle: bool = False) -> CpeComprobanteItem:
    return CpeComprobanteItem(
        id=c.id, rol=c.rol, libro=c.libro, tipo=c.tipo, serie=c.serie, numero=c.numero, periodo=c.periodo,
        fecha_emision=c.fecha_emision, ruc_emisor=c.ruc_emisor, doc_contraparte=c.doc_contraparte,
        nombre_contraparte=c.nombre_contraparte, moneda=c.moneda, total=c.total, origen=c.origen,
        tipo_cambio=c.tipo_cambio, total_moneda=importe_en_moneda(c.moneda, c.total, c.tipo_cambio),
        estado_sunat=c.estado_sunat, estado_consulta=c.estado_consulta, error=c.error,
        archivos=[CpeArchivoItem(tipo=a.tipo, estado=estado_a_mostrar(c, a), nombre=a.nombre, tamano=a.tamano, adjunto=es_adjunto(a), reporte=es_reporte(a))
                  for a in c.archivos],
        detalle=detalle_de(c.datos) if con_detalle else None,
        puede_adjuntar=puede_adjuntar(c),
        reintentar_en=c.reintentar_en if c.estado_consulta == "reporte" else None,
        emisor_sin_archivos=con_detalle and c.estado_consulta == "reporte" and emisor_sin_archivos(c.ruc_emisor),
    )


@router.get("", response_model=CpeListaRespuesta)
def listar(
    empresa_id: str,
    periodo: str = Query(..., description="AAAA-MM"),
    libro: str | None = Query(None, pattern="^(RVIE|RCE)$"),
    usuario: Usuario = Depends(get_usuario_actual),
    db: Session = Depends(get_db),
):
    _periodo(periodo)
    empresa = _empresa(empresa_id, usuario, db)
    # La lista sale del SIRE ya leido: se completa aca por si llego algo nuevo (y se
    # reparten sus boletas entre la descarga de la noche y el pedido masivo).
    sincronizar_lista(db, empresa.ruc, periodo)
    db.commit()
    q = db.query(CpeComprobante).filter(CpeComprobante.ruc == empresa.ruc, CpeComprobante.periodo == periodo)
    if libro:
        q = q.filter(CpeComprobante.libro == libro)
    filas = q.order_by(CpeComprobante.fecha_emision.desc(), CpeComprobante.serie, CpeComprobante.numero).all()
    return CpeListaRespuesta(ruc=empresa.ruc, periodo=periodo, comprobantes=[_item(c) for c in filas],
                             **avance_del_mes(db, empresa.ruc, periodo))


@router.post("/bajar", response_model=CpeAvance)
def bajar_lo_que_falta(empresa_id: str, periodo: str = Query(..., description="AAAA-MM"),
                       usuario: Usuario = Depends(get_usuario_actual), db: Session = Depends(get_db)):
    """Pone a bajar en segundo plano lo que falte del mes (y reintenta lo que fallo)."""
    _periodo(periodo)
    empresa = _empresa(empresa_id, usuario, db)
    return CpeAvance(**pedir_lo_que_falta(db, empresa.ruc, periodo))


LIBRO = "^(RVIE|RCE)$"


def _tipos(archivos: str) -> tuple[str, ...]:
    try:
        return tipos_de_archivo(archivos)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


def _rango(periodo: str | None, anio: int | None, desde: str | None, hasta: str | None) -> tuple[str, str]:
    """Un mes (periodo), un año (anio) o un rango (desde y hasta): (desde, hasta) en AAAA-MM."""
    if sum(bool(x) for x in (periodo, anio, desde or hasta)) != 1 or bool(desde) != bool(hasta):
        raise HTTPException(status_code=422, detail="Indica un mes, un año o un rango de meses (desde y hasta)")
    if periodo:
        return _periodo(periodo), periodo
    if anio:
        _anio(anio)
        return f"{anio}-01", f"{anio}-12"
    return _periodo(desde), _periodo(hasta)


def _meses(desde: str, hasta: str) -> list[str]:
    try:
        return periodos_entre(desde, hasta)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


def _anio(anio: int) -> int:
    if not 2000 <= anio <= hoy_peru().year:
        raise HTTPException(status_code=422, detail="Año fuera de rango")
    return anio


@router.get("/resumen")
def resumen_para_excel(
    empresa_id: str,
    periodo: str | None = Query(None, description="AAAA-MM"),
    anio: int | None = Query(None, description="AAAA: el año completo"),
    desde: str | None = Query(None, description="AAAA-MM: primer mes de un rango"),
    hasta: str | None = Query(None, description="AAAA-MM: ultimo mes de un rango"),
    libro: str | None = Query(None, pattern=LIBRO),
    usuario: Usuario = Depends(get_usuario_actual),
    db: Session = Depends(get_db),
):
    """Solo el resumen (CSV para Excel) de un mes, un año o un rango de meses, sin archivos."""
    desde, hasta = _rango(periodo, anio, desde, hasta)
    periodos = _meses(desde, hasta)
    empresa = _empresa(empresa_id, usuario, db)
    contenido, filas = resumen_csv(db, empresa.ruc, periodos, libro)
    if not filas:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No hay comprobantes en ese periodo")
    parte = {"RVIE": " ventas", "RCE": " compras"}.get(libro or "", "")
    nombre = f"Resumen comprobantes {empresa.ruc} {texto_rango(desde, periodos[-1])}{parte}.csv"
    return Response(content=contenido, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{nombre}"', "Cache-Control": "no-store"})


@router.post("/zip-anual", response_model=CpeZipAnual)
def pedir_zip_del_anio(
    empresa_id: str,
    anio: int | None = Query(None, description="AAAA: el año completo"),
    desde: str | None = Query(None, description="AAAA-MM: primer mes de un rango"),
    hasta: str | None = Query(None, description="AAAA-MM: ultimo mes de un rango"),
    libro: str | None = Query(None, pattern=LIBRO),
    archivos: str = Query("pdf,xml", description="pdf, xml y/o cdr separados por coma"),
    resumen: bool = Query(True, description="con el resumen.csv para Excel"),
    usuario: Usuario = Depends(get_usuario_actual),
    db: Session = Depends(get_db),
):
    """
    El ZIP de varios meses o del año se arma en segundo plano (pueden ser miles
    de archivos); la pantalla consulta su estado.
    """
    desde, hasta = _rango(None, anio, desde, hasta)
    _meses(desde, hasta)
    tipos = _tipos(archivos)
    empresa = _empresa(empresa_id, usuario, db)
    return CpeZipAnual(**pedir_zip_periodos(db, empresa.id, empresa.ruc, desde, hasta, libro, tipos, resumen))


@router.get("/zip-anual", response_model=CpeZipAnual | None)
def estado_del_zip_del_anio(empresa_id: str, usuario: Usuario = Depends(get_usuario_actual),
                            db: Session = Depends(get_db)):
    empresa = _empresa(empresa_id, usuario, db)
    estado = estado_zip_anual(empresa.id)
    return CpeZipAnual(**estado) if estado else None


@router.get("/zip-anual/archivo")
def bajar_zip_del_anio(empresa_id: str, usuario: Usuario = Depends(get_usuario_actual), db: Session = Depends(get_db)):
    empresa = _empresa(empresa_id, usuario, db)
    estado = estado_zip_anual(empresa.id) or {}
    ruta = estado.get("ruta") or ""
    if estado.get("estado") != "listo" or not os.path.exists(ruta):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="El ZIP ya no está disponible: vuelve a pedirlo")
    return FileResponse(ruta, media_type="application/zip", filename=estado.get("nombre") or os.path.basename(ruta),
                        headers={"Cache-Control": "no-store"})


@router.get("/zip")
def zip_del_periodo(
    empresa_id: str,
    periodo: str = Query(..., description="AAAA-MM"),
    libro: str | None = Query(None, pattern=LIBRO),
    archivos: str = Query("pdf,xml,cdr", description="pdf, xml y/o cdr separados por coma"),
    resumen: bool = Query(True, description="con el resumen.csv para Excel"),
    usuario: Usuario = Depends(get_usuario_actual),
    db: Session = Depends(get_db),
):
    """Un ZIP con lo ya bajado del mes (PDF, XML y/o CDR), en Ventas/ y Compras/, y un resumen.csv."""
    _periodo(periodo)
    tipos = _tipos(archivos)
    empresa = _empresa(empresa_id, usuario, db)
    tmp = tempfile.NamedTemporaryFile(prefix="cpe-", suffix=".zip", delete=False)
    try:
        with tmp:
            puestos = zip_del_mes(db, empresa.ruc, periodo, libro, tmp, tipos, resumen)
    except Exception:
        os.remove(tmp.name)
        raise
    if not puestos:
        os.remove(tmp.name)
        nombres = " ni ".join(t.upper() for t in tipos)
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail=f"Todavía no hay {nombres} traídos de SUNAT en este mes con esas opciones")
    parte = {"RVIE": " ventas", "RCE": " compras"}.get(libro or "", "")
    return FileResponse(
        tmp.name, media_type="application/zip", filename=f"Comprobantes {empresa.ruc} {periodo}{parte}.zip",
        headers={"Cache-Control": "no-store", "X-Archivos": str(puestos)}, background=BackgroundTask(os.remove, tmp.name),
    )


@router.get("/{comprobante_id}", response_model=CpeComprobanteItem)
def detalle(empresa_id: str, comprobante_id: str, usuario: Usuario = Depends(get_usuario_actual),
            db: Session = Depends(get_db)):
    empresa = _empresa(empresa_id, usuario, db)
    return _item(_comprobante(empresa, comprobante_id, db), con_detalle=True)


@router.post("/{comprobante_id}/descargar", response_model=CpeComprobanteItem)
def descargar(empresa_id: str, comprobante_id: str, usuario: Usuario = Depends(get_usuario_actual),
              db: Session = Depends(get_db)):
    """Baja en el momento lo que le falte (datos, PDF, XML y CDR), tambien una boleta de venta."""
    empresa = _empresa(empresa_id, usuario, db)
    c = _comprobante(empresa, comprobante_id, db)
    if c.estado_consulta == "manual":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Este comprobante no se baja de SUNAT: adjunta su PDF.")
    try:
        c = descargar_a_pedido(db, c)
    except ErrorIngreso as e:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"No se pudo entrar a SUNAT: {e}")
    return _item(c, con_detalle=True)


@router.get("/{comprobante_id}/archivos/{tipo}")
def archivo(empresa_id: str, comprobante_id: str, tipo: str, suelto: bool = False,
            usuario: Usuario = Depends(get_usuario_actual), db: Session = Depends(get_db)):
    """El ZIP tal como lo entrego SUNAT, o con suelto=true solo el PDF o el XML de adentro."""
    empresa = _empresa(empresa_id, usuario, db)
    c = _comprobante(empresa, comprobante_id, db)
    a = next((a for a in c.archivos if a.tipo == tipo), None)
    if a is not None and estado_a_mostrar(c, a) == "anulado":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=SIN_ARCHIVO_ANULADO)
    if a is None or a.estado != "ok" or not a.referencia:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ese archivo todavía no está descargado")
    try:
        contenido = leer_documento(a.referencia)
    except AlmacenamientoError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    if not zipfile.is_zipfile(io.BytesIO(contenido)):  # adjuntado por el estudio: PDF o imagen tal cual
        nombre = re.sub(r"[^\w.\-]", "_", a.nombre or f"{c.serie}-{c.numero}.pdf")
        tipo_mime = mimetypes.guess_type(nombre)[0] or "application/octet-stream"
        cabeceras = {"Content-Disposition": f'inline; filename="{nombre}"', "Cache-Control": "no-store"}
        if tipo_mime == "text/html":  # reporte de la consulta anterior: sin scripts aunque se abra suelto
            cabeceras["Content-Security-Policy"] = "sandbox"
        return Response(content=contenido, media_type=tipo_mime, headers=cabeceras)
    adentro = archivo_suelto(contenido, tipo) if suelto else None
    if adentro:
        nombre = re.sub(r"[^\w.\-]", "_", adentro[1])
        pdf = nombre.lower().endswith(".pdf")
        return Response(
            content=adentro[0], media_type="application/pdf" if pdf else "application/xml",
            headers={"Content-Disposition": f'{"inline" if pdf else "attachment"}; filename="{nombre}"',
                     "Cache-Control": "no-store"},
        )
    nombre = re.sub(r"[^\w.\-]", "_", a.nombre or f"{c.serie}-{c.numero}-{tipo}.zip")
    return Response(
        content=contenido, media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{nombre}"', "Cache-Control": "no-store"},
    )


@router.post("/{comprobante_id}/adjunto", response_model=CpeComprobanteItem)
def adjuntar(empresa_id: str, comprobante_id: str, archivo: UploadFile = File(...),
             usuario: Usuario = Depends(get_usuario_actual), db: Session = Depends(get_db)):
    """Sustento manual: el PDF (o JPG/PNG) de un comprobante que SUNAT no entrega (DAM, tickets, papel...)."""
    empresa = _empresa(empresa_id, usuario, db)
    c = _comprobante(empresa, comprobante_id, db)
    contenido = archivo.file.read(MAX_ADJUNTO + 1)
    try:
        guardar_adjunto(db, c, contenido)
    except AdjuntoInvalido as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    db.refresh(c)
    return _item(c, con_detalle=True)


@router.delete("/{comprobante_id}/adjunto", response_model=CpeComprobanteItem)
def quitar(empresa_id: str, comprobante_id: str, usuario: Usuario = Depends(get_usuario_actual),
           db: Session = Depends(get_db)):
    empresa = _empresa(empresa_id, usuario, db)
    c = _comprobante(empresa, comprobante_id, db)
    try:
        quitar_adjunto(db, c)
    except AdjuntoInvalido as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    db.refresh(c)
    return _item(c, con_detalle=True)

# ---------------------------------------------------------------- modulo Comprobantes (menu)

panel = APIRouter(prefix="/comprobantes", tags=["comprobantes"])


def _empresas_del_panel(db: Session, usuario: Usuario) -> list[Empresa]:
    """Las que ve el usuario y leen el SIRE: la Liquidacion en vivo activada o solo SIRE (app/lectura_sire.py)."""
    return (
        filtrar_empresas_visibles(db.query(Empresa), usuario)
        .join(LiquidacionEmpresa, LiquidacionEmpresa.empresa_id == Empresa.id)
        .filter(Empresa.activo.is_(True), condicion_lee_sire())
        .order_by(Empresa.razon_social)
        .all()
    )


@panel.get("/resumen", response_model=CpePanelRespuesta)
def resumen_del_mes(periodo: str = Query(..., description="AAAA-MM"), usuario: Usuario = Depends(get_usuario_actual),
                    db: Session = Depends(get_db)):
    """Las empresas que ve el usuario con la situacion de sus comprobantes del mes y que esta haciendo
    el robot con cada una ahora (actividad). Solo lee."""
    from app.queue_conn import redis_conn

    _periodo(periodo)
    empresas = _empresas_del_panel(db, usuario)
    validadas = [e for e in empresas if e.clave_sol_validada_en]
    rucs = sorted({e.ruc for e in validadas})
    cifras = resumen_por_ruc(db, rucs, periodo)
    actividad = actividad_por_ruc(db, rucs, periodo)
    pausados = {r for r, a in actividad.items() if a["actividad"] == "pausa"}
    return CpePanelRespuesta(
        periodo=periodo,
        bajando=bool(redis_conn.exists(CLAVE_CADENA)),
        preparando=bool(redis_conn.exists(CLAVE_TRAER_TODAS)),
        empresas=[
            CpePanelEmpresa(
                empresa_id=e.id, ruc=e.ruc, razon_social=e.razon_social, clave_validada=bool(e.clave_sol_validada_en),
                sin_ingreso=e.ruc in pausados,
                **({**cifras.get(e.ruc, {}), **actividad.get(e.ruc, {})} if e.clave_sol_validada_en else {}),
            )
            for e in empresas
        ],
    )


@panel.post("/traer", response_model=CpeTraerTodas)
def traer_todas_de_sunat(desde: str = Query(..., description="AAAA-MM: desde ese mes hasta hoy"),
                         usuario: Usuario = Depends(get_usuario_actual), db: Session = Depends(get_db)):
    """
    "Traer de SUNAT" de todas las empresas del panel con Clave SOL validada:
    lo que falta (datos, PDF, XML y CDR) desde ese mes hasta hoy. El robot lo
    trae en segundo plano; el panel muestra con cual esta trabajando.
    """
    _periodo(desde)
    hoy = hoy_peru()
    meses_atras = (hoy.year - int(desde[:4])) * 12 + hoy.month - int(desde[5:7])
    if meses_atras < 0:
        raise HTTPException(status_code=422, detail="Ese mes todavía no empieza")
    if meses_atras >= MAX_MESES_TRAER:
        raise HTTPException(status_code=422, detail=f"Elige un mes de los últimos {MAX_MESES_TRAER}")
    rucs = [e.ruc for e in _empresas_del_panel(db, usuario) if e.clave_sol_validada_en]
    if not rucs:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No hay empresas con Clave SOL validada")
    return CpeTraerTodas(**pedir_traer_de_sunat(rucs, desde))


@panel.post("/zip-masivo", response_model=CpeZipMasivo)
def pedir_zip_de_todas(
    anio: int | None = Query(None, description="AAAA: el año completo"),
    periodo: str | None = Query(None, description="AAAA-MM: un mes"),
    desde: str | None = Query(None, description="AAAA-MM: primer mes de un rango"),
    hasta: str | None = Query(None, description="AAAA-MM: ultimo mes de un rango"),
    libro: str | None = Query(None, pattern=LIBRO),
    archivos: str = Query("pdf,xml", description="pdf, xml y/o cdr separados por coma"),
    resumen: bool = Query(True, description="con un resumen.csv por empresa"),
    usuario: Usuario = Depends(get_usuario_actual),
    db: Session = Depends(get_db),
):
    """Un ZIP con lo ya bajado de todas las empresas del panel (una carpeta por empresa), armado en segundo plano."""
    desde, hasta = _rango(periodo, anio, desde, hasta)
    _meses(desde, hasta)
    tipos = _tipos(archivos)
    empresas = [(e.ruc, e.razon_social) for e in _empresas_del_panel(db, usuario) if e.clave_sol_validada_en]
    if not empresas:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No hay empresas con comprobantes para descargar")
    return CpeZipMasivo(**pedir_zip_masivo(db, usuario.id, empresas, desde, hasta, libro, tipos, resumen))


@panel.get("/zip-masivo", response_model=CpeZipMasivo | None)
def estado_zip_de_todas(usuario: Usuario = Depends(get_usuario_actual)):
    estado = estado_zip_masivo(usuario.id)
    return CpeZipMasivo(**estado) if estado else None


@panel.get("/zip-masivo/archivo")
def bajar_zip_de_todas(usuario: Usuario = Depends(get_usuario_actual)):
    estado = estado_zip_masivo(usuario.id) or {}
    ruta = estado.get("ruta") or ""
    if estado.get("estado") != "listo" or not os.path.exists(ruta):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="El ZIP ya no está disponible: vuelve a pedirlo")
    return FileResponse(ruta, media_type="application/zip", filename=estado.get("nombre") or os.path.basename(ruta),
                        headers={"Cache-Control": "no-store"})
