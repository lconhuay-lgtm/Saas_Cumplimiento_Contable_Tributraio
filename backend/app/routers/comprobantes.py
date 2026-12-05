"""
Comprobantes de pago de una empresa (Fase 2: lista, detalle, descarga a
pedido y archivos; la pantalla es la Fase 3). Los datos son por RUC
(app/cpe.py): una empresa ve los de su RUC solo si su Clave SOL ya entro bien
a SUNAT (Empresa.clave_sol_validada_en, Fase 0).
"""
import re

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.acceso import obtener_empresa_visible
from app.almacenamiento import AlmacenamientoError, leer_documento
from app.cpe import descargar_a_pedido, sincronizar_lista
from app.cpe_sunat import ErrorIngreso
from app.database import get_db
from app.deps import get_usuario_actual
from app.models import CpeComprobante, Empresa, Usuario
from app.schemas import CpeArchivoItem, CpeComprobanteItem, CpeListaRespuesta

router = APIRouter(prefix="/empresas/{empresa_id}/comprobantes", tags=["comprobantes"])

PERIODO = re.compile(r"^\d{4}-\d{2}$")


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


def _item(c: CpeComprobante, con_datos: bool = False) -> CpeComprobanteItem:
    return CpeComprobanteItem(
        id=c.id, rol=c.rol, libro=c.libro, tipo=c.tipo, serie=c.serie, numero=c.numero, periodo=c.periodo,
        fecha_emision=c.fecha_emision, ruc_emisor=c.ruc_emisor, doc_contraparte=c.doc_contraparte,
        nombre_contraparte=c.nombre_contraparte, moneda=c.moneda, total=c.total, origen=c.origen,
        estado_sunat=c.estado_sunat, estado_consulta=c.estado_consulta, error=c.error,
        archivos=[CpeArchivoItem(tipo=a.tipo, estado=a.estado, nombre=a.nombre, tamano=a.tamano) for a in c.archivos],
        datos=c.datos if con_datos else None,
    )


@router.get("", response_model=CpeListaRespuesta)
def listar(
    empresa_id: str,
    periodo: str = Query(..., description="AAAA-MM"),
    libro: str | None = Query(None, pattern="^(RVIE|RCE)$"),
    usuario: Usuario = Depends(get_usuario_actual),
    db: Session = Depends(get_db),
):
    if not PERIODO.match(periodo):
        raise HTTPException(status_code=422, detail="El periodo va como AAAA-MM")
    empresa = _empresa(empresa_id, usuario, db)
    # La lista sale del SIRE ya leido: se completa aca por si llego algo nuevo.
    if sincronizar_lista(db, empresa.ruc, periodo):
        db.commit()
    q = db.query(CpeComprobante).filter(CpeComprobante.ruc == empresa.ruc, CpeComprobante.periodo == periodo)
    if libro:
        q = q.filter(CpeComprobante.libro == libro)
    filas = q.order_by(CpeComprobante.fecha_emision.desc(), CpeComprobante.serie, CpeComprobante.numero).all()
    return CpeListaRespuesta(ruc=empresa.ruc, periodo=periodo, comprobantes=[_item(c) for c in filas])


@router.get("/{comprobante_id}", response_model=CpeComprobanteItem)
def detalle(empresa_id: str, comprobante_id: str, usuario: Usuario = Depends(get_usuario_actual),
            db: Session = Depends(get_db)):
    empresa = _empresa(empresa_id, usuario, db)
    return _item(_comprobante(empresa, comprobante_id, db), con_datos=True)


@router.post("/{comprobante_id}/descargar", response_model=CpeComprobanteItem)
def descargar(empresa_id: str, comprobante_id: str, usuario: Usuario = Depends(get_usuario_actual),
              db: Session = Depends(get_db)):
    """Baja en el momento lo que le falte (datos, PDF, XML y CDR), tambien una boleta de venta."""
    empresa = _empresa(empresa_id, usuario, db)
    c = _comprobante(empresa, comprobante_id, db)
    try:
        c = descargar_a_pedido(db, c)
    except ErrorIngreso as e:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"No se pudo entrar a SUNAT: {e}")
    return _item(c, con_datos=True)


@router.get("/{comprobante_id}/archivos/{tipo}")
def archivo(empresa_id: str, comprobante_id: str, tipo: str, usuario: Usuario = Depends(get_usuario_actual),
            db: Session = Depends(get_db)):
    """El ZIP tal como lo entrego SUNAT."""
    empresa = _empresa(empresa_id, usuario, db)
    c = _comprobante(empresa, comprobante_id, db)
    a = next((a for a in c.archivos if a.tipo == tipo), None)
    if a is None or a.estado != "ok" or not a.referencia:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ese archivo todavía no está descargado")
    try:
        contenido = leer_documento(a.referencia)
    except AlmacenamientoError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    nombre = re.sub(r"[^\w.\-]", "_", a.nombre or f"{c.serie}-{c.numero}-{tipo}.zip")
    return Response(
        content=contenido, media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{nombre}"', "Cache-Control": "no-store"},
    )
