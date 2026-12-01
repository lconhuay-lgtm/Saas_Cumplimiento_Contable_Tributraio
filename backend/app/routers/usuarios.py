"""
Listado de usuarios del propio estudio -- hace falta para el selector de
"asignar a" en el detalle de cada empresa (ver Empresa.asignado_a_usuario_id
en models.py). Por membresia: incluye a quien trabaja ademas en otros
estudios, con su rol EN ESTE estudio. No expone nada de otros estudios.
"""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.membresias import miembros_activos
from app.models import Usuario
from app.deps import get_usuario_actual
from app.schemas import UsuarioResponse

router = APIRouter(prefix="/usuarios", tags=["usuarios"])


@router.get("", response_model=list[UsuarioResponse])
def listar_usuarios(
    usuario: Usuario = Depends(get_usuario_actual),
    db: Session = Depends(get_db),
):
    return [
        UsuarioResponse(
            id=u.id, email=u.email, rol=m.rol, tenant_id=usuario.tenant_id, nombre=u.nombre, apellidos=u.apellidos,
        )
        for u, m in miembros_activos(db, usuario.tenant_id)
    ]
