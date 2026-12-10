"""
Mi equipo: las personas del estudio, su rol y su cartera de empresas.

- Una persona puede estar en varios estudios (models.Membresia): aqui solo se
  ve y se cambia lo de ESTE estudio.
- Cartera compartida (app/cartera.py): varias personas pueden llevar la misma
  empresa; darle una empresa a alguien no se la quita a nadie. Cada empresa
  tiene ademas un responsable (uno solo).
- Quitar a alguien del equipo desactiva su membresia (se conserva el
  historial); sus empresas pasan a otra persona o siguen con quienes ya las
  compartian.
- Siempre queda al menos un administrador.
"""
import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.cartera import cartera_de, fijar_cartera, pasar_cartera
from app.database import get_db
from app.deps import get_admin_actual
from app.membresias import admins_activos, desactivar, es_miembro_activo, membresia, miembros_activos
from app.models import Empresa, Membresia, Usuario
from app.schemas import (
    CambiarRolMiembroRequest, CarteraMiembroRequest, MiembroEquipoResponse, PermisoClaveSolRequest, QuitarMiembroRequest,
)

logger = logging.getLogger("app.routers.equipo")

router = APIRouter(prefix="/equipo", tags=["equipo"])

ROLES = ("admin", "miembro")


def _miembro(db: Session, usuario: Usuario, u: Usuario, m: Membresia) -> MiembroEquipoResponse:
    suyas = cartera_de(db, usuario.tenant_id, u.id)
    otros = (
        db.query(Membresia)
        .filter(Membresia.usuario_id == u.id, Membresia.activo.is_(True), Membresia.tenant_id != usuario.tenant_id)
        .count()
    )
    return MiembroEquipoResponse(
        usuario_id=u.id, email=u.email, nombre=u.nombre, apellidos=u.apellidos, rol=m.rol, es_yo=u.id == usuario.id,
        ultimo_login=u.ultimo_login, miembro_desde=m.creado_en, otros_estudios=otros,
        empresa_ids=[e.id for e in suyas],
        responsable_ids=[e.id for e in suyas if e.asignado_a_usuario_id == u.id],
        puede_ver_clave_sol=m.rol == "admin" or bool(m.puede_ver_clave_sol),
    )


def _membresia_activa(db: Session, usuario: Usuario, usuario_id: str) -> tuple[Usuario, Membresia]:
    m = membresia(db, usuario_id, usuario.tenant_id)
    u = db.get(Usuario, usuario_id)
    if m is None or not m.activo or u is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Esa persona no esta en tu equipo")
    return u, m


@router.get("", response_model=list[MiembroEquipoResponse])
def ver_equipo(usuario: Usuario = Depends(get_admin_actual), db: Session = Depends(get_db)):
    return [_miembro(db, usuario, u, m) for u, m in miembros_activos(db, usuario.tenant_id)]


@router.patch("/miembros/{usuario_id}", response_model=MiembroEquipoResponse)
def cambiar_rol(
    usuario_id: str,
    data: CambiarRolMiembroRequest,
    usuario: Usuario = Depends(get_admin_actual),
    db: Session = Depends(get_db),
):
    if data.rol not in ROLES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Rol invalido -- debe ser 'admin' o 'miembro'")
    u, m = _membresia_activa(db, usuario, usuario_id)
    if m.rol == "admin" and data.rol != "admin" and admins_activos(db, usuario.tenant_id) <= 1:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Debe quedar al menos un administrador en el equipo")
    m.rol = data.rol
    # Si este es su ultimo estudio usado, que al volver a entrar tenga el rol nuevo.
    if u.id != usuario.id:
        db.query(Usuario).filter(Usuario.id == u.id, Usuario.tenant_id == usuario.tenant_id).update(
            {Usuario.rol: data.rol}, synchronize_session=False
        )
    db.commit()
    return _miembro(db, usuario, u, m)


@router.put("/miembros/{usuario_id}/clave-sol", response_model=MiembroEquipoResponse)
def cambiar_permiso_clave_sol(
    usuario_id: str,
    data: PermisoClaveSolRequest,
    usuario: Usuario = Depends(get_admin_actual),
    db: Session = Depends(get_db),
):
    """Da o quita a un miembro el permiso de ver la Clave SOL con su PIN (un admin siempre puede)."""
    u, m = _membresia_activa(db, usuario, usuario_id)
    m.puede_ver_clave_sol = data.puede
    db.commit()
    logger.info(f"Clave SOL: {usuario.email} {'dio' if data.puede else 'quito'} el permiso a {u.email}")
    return _miembro(db, usuario, u, m)


@router.put("/miembros/{usuario_id}/empresas", response_model=MiembroEquipoResponse)
def cambiar_cartera(
    usuario_id: str,
    data: CarteraMiembroRequest,
    usuario: Usuario = Depends(get_admin_actual),
    db: Session = Depends(get_db),
):
    """
    Deja a la persona llevando exactamente estas empresas. No le quita
    ninguna a nadie mas (cartera compartida); en las que no tenian
    responsable queda como responsable.
    """
    u, m = _membresia_activa(db, usuario, usuario_id)
    pedidas = set(data.empresa_ids)
    validas = {
        fila[0]
        for fila in db.query(Empresa.id).filter(Empresa.tenant_id == usuario.tenant_id, Empresa.id.in_(pedidas)).all()
    } if pedidas else set()
    if validas != pedidas:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Una o mas empresas no son de este estudio")
    fijar_cartera(db, usuario.tenant_id, u.id, pedidas)
    db.commit()
    return _miembro(db, usuario, u, m)


@router.post("/miembros/{usuario_id}/quitar", status_code=status.HTTP_204_NO_CONTENT)
def quitar_del_equipo(
    usuario_id: str,
    data: QuitarMiembroRequest,
    usuario: Usuario = Depends(get_admin_actual),
    db: Session = Depends(get_db),
):
    if usuario_id == usuario.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No puedes quitarte a ti mismo del equipo")
    u, m = _membresia_activa(db, usuario, usuario_id)
    if m.rol == "admin" and admins_activos(db, usuario.tenant_id) <= 1:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Debe quedar al menos un administrador en el equipo")
    destino = data.pasar_a_usuario_id
    if destino is not None and (destino == u.id or not es_miembro_activo(db, destino, usuario.tenant_id)):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="La persona que recibe las empresas no esta en tu equipo")
    pasar_cartera(db, usuario.tenant_id, u.id, destino)
    desactivar(m)
    db.commit()
