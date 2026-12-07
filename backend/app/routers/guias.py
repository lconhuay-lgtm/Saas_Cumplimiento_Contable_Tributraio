"""
Guias de remision de una empresa (app/gre.py, PLAN_GUIAS_DE_REMISION.md):
lista del mes, "Traer de SUNAT" y el PDF o el XML de cada guia. Como en
Comprobantes, solo con la Clave SOL validada.
"""
import re

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.almacenamiento import AlmacenamientoError, leer_documento
from app.database import get_db
from app.deps import get_usuario_actual
from app.gre import SIN_ARCHIVO_BAJA, avance_del_mes, es_baja, pedir_traer
from app.models import GreGuia, Usuario
from app.routers.comprobantes import _empresa, _periodo
from app.schemas import GreArchivoItem, GreAvance, GreGuiaItem, GreListaRespuesta

router = APIRouter(prefix="/empresas/{empresa_id}/guias", tags=["guias"])

# Pestañas: emitidas como remitente, recibidas y emitidas como transportista.
PESTANAS = {"emitidas", "recibidas", "transportista"}


def _item(g: GreGuia) -> GreGuiaItem:
    return GreGuiaItem(
        id=g.id, rol=g.rol, propia=g.propia, tipo=g.tipo, serie=g.serie, numero=g.numero, periodo=g.periodo,
        fecha_emision=g.fecha_emision, hora_emision=g.hora_emision, fecha_traslado=g.fecha_traslado,
        ruc_emisor=g.ruc_emisor, ruc_receptor=g.ruc_receptor, nombre_contraparte=g.nombre_contraparte, motivo=g.motivo,
        estado_sunat=g.estado_sunat, des_estado=g.des_estado, estado_consulta=g.estado_consulta, error=g.error,
        archivos=[GreArchivoItem(tipo=a.tipo, estado=a.estado if not es_baja(g) or a.estado != "ok" else "anulado",
                                 nombre=a.nombre, tamano=a.tamano) for a in g.archivos],
    )


@router.get("", response_model=GreListaRespuesta)
def listar(empresa_id: str, periodo: str = Query(..., description="AAAA-MM"),
           pestana: str | None = Query(None, description="emitidas | recibidas | transportista"),
           usuario: Usuario = Depends(get_usuario_actual), db: Session = Depends(get_db)):
    _periodo(periodo)
    if pestana and pestana not in PESTANAS:
        raise HTTPException(status_code=422, detail="La pestaña va como emitidas, recibidas o transportista")
    empresa = _empresa(empresa_id, usuario, db)
    q = db.query(GreGuia).filter(GreGuia.ruc == empresa.ruc, GreGuia.periodo == periodo)
    if pestana == "emitidas":
        q = q.filter(GreGuia.rol == "emitida", GreGuia.tipo == "09")
    elif pestana == "transportista":
        q = q.filter(GreGuia.rol == "emitida", GreGuia.tipo == "31")
    elif pestana == "recibidas":
        q = q.filter(GreGuia.rol == "recibida")
    filas = q.order_by(GreGuia.fecha_emision.desc(), GreGuia.hora_emision.desc(), GreGuia.serie, GreGuia.numero).all()
    return GreListaRespuesta(ruc=empresa.ruc, periodo=periodo, guias=[_item(g) for g in filas],
                             **avance_del_mes(db, empresa.ruc, periodo))


@router.post("/traer", response_model=GreAvance)
def traer_de_sunat(empresa_id: str, periodo: str = Query(..., description="AAAA-MM"),
                   usuario: Usuario = Depends(get_usuario_actual), db: Session = Depends(get_db)):
    """Vuelve a leer en SUNAT la lista del mes y pone a bajar lo que falte (en segundo plano)."""
    _periodo(periodo)
    empresa = _empresa(empresa_id, usuario, db)
    return GreAvance(**pedir_traer(db, empresa.ruc, periodo))


@router.get("/{guia_id}/archivos/{tipo}")
def archivo(empresa_id: str, guia_id: str, tipo: str, usuario: Usuario = Depends(get_usuario_actual),
            db: Session = Depends(get_db)):
    """El PDF (para verlo) o el XML (para bajarlo) de la guia."""
    empresa = _empresa(empresa_id, usuario, db)
    g = db.query(GreGuia).filter(GreGuia.id == guia_id, GreGuia.ruc == empresa.ruc).first()
    if not g:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Guía no encontrada")
    if es_baja(g):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=SIN_ARCHIVO_BAJA)
    a = next((a for a in g.archivos if a.tipo == tipo), None)
    if a is None or a.estado != "ok" or not a.referencia:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ese archivo todavía no está descargado")
    try:
        contenido = leer_documento(a.referencia)
    except AlmacenamientoError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    nombre = re.sub(r"[^\w.\-]", "_", a.nombre or f"{g.serie}-{g.numero}.{tipo}")
    pdf = tipo == "pdf"
    return Response(content=contenido, media_type="application/pdf" if pdf else "application/xml",
                    headers={"Content-Disposition": f'{"inline" if pdf else "attachment"}; filename="{nombre}"',
                             "Cache-Control": "no-store"})
