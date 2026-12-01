"""
CCI Unico de SUNAT por empresa: ver la ultima lectura y pedir una nueva
(app/jobs_cci.py). Lo usa el aviso del BonoMYPE en Empresas; el CCI completo
queda guardado para otros usos, aqui solo se devuelven sus ultimos 4 digitos.
"""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.acceso import filtrar_empresas_visibles
from app.database import get_db
from app.deps import get_usuario_actual
from app.jobs_cci import en_curso, pedir_lectura_cci
from app.models import Empresa, EmpresaCci, Usuario

router = APIRouter(tags=["cci"])


class CuentaCci(BaseModel):
    banco: str
    cci_ultimos: str
    fuente: str
    estado: str
    motivo_rechazo: str
    fecha_registro: str
    convenio_cce: str


class CciEmpresa(BaseModel):
    empresa_id: str
    estado: str  # "pendiente" | "leyendo" | "ok" | "error"
    en_curso: bool
    error: str | None
    leido_en: datetime | None
    cuentas: list[CuentaCci]


class PedirLecturaCci(BaseModel):
    empresa_ids: list[str] = Field(min_length=1, max_length=200)


def _respuesta(fila: EmpresaCci) -> CciEmpresa:
    return CciEmpresa(
        empresa_id=fila.empresa_id,
        estado=fila.estado,
        en_curso=en_curso(fila),
        error=fila.error,
        leido_en=fila.leido_en,
        cuentas=[
            CuentaCci(
                banco=c.get("banco", ""), cci_ultimos=str(c.get("cci", ""))[-4:], fuente=c.get("fuente", ""),
                estado=c.get("estado", ""), motivo_rechazo=c.get("motivo_rechazo", ""),
                fecha_registro=c.get("fecha_registro", ""), convenio_cce=c.get("convenio_cce", ""),
            )
            for c in (fila.cuentas or [])
        ],
    )


@router.get("/cci", response_model=list[CciEmpresa])
def listar_cci(usuario: Usuario = Depends(get_usuario_actual), db: Session = Depends(get_db)):
    filas = filtrar_empresas_visibles(db.query(EmpresaCci).join(Empresa, Empresa.id == EmpresaCci.empresa_id), usuario).all()
    return [_respuesta(f) for f in filas]


@router.post("/cci/leer", response_model=list[CciEmpresa], status_code=status.HTTP_202_ACCEPTED)
def leer_cci(datos: PedirLecturaCci, usuario: Usuario = Depends(get_usuario_actual), db: Session = Depends(get_db)):
    ids = set(datos.empresa_ids)
    visibles = [e.id for e in filtrar_empresas_visibles(db.query(Empresa), usuario).filter(Empresa.id.in_(ids)).all()]
    if len(visibles) != len(ids):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Empresa no encontrada")
    pedir_lectura_cci(db, visibles)
    return [_respuesta(db.get(EmpresaCci, i)) for i in visibles]
