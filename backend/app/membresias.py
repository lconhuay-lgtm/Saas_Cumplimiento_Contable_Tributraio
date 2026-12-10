"""
Una persona en varios estudios (ver models.Membresia). Aca vive la regla de
"en que estudio esta esta sesion" y las consultas de "quienes son del equipo".
"""
from datetime import datetime, timezone

from sqlalchemy import event, or_
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import set_committed_value

from app.cartera import personas_por_empresa
from app.models import Empresa, Membresia, Tenant, Usuario


def _ahora() -> datetime:
    return datetime.now(timezone.utc)


def membresia(db: Session, usuario_id: str, tenant_id: str) -> Membresia | None:
    return (
        db.query(Membresia)
        .filter(Membresia.usuario_id == usuario_id, Membresia.tenant_id == tenant_id)
        .first()
    )


def asegurar_membresia_propia(db: Session, usuario: Usuario) -> None:
    """
    Cuentas creadas antes de las membresias (o directo en la base, como en
    las pruebas): si no tienen ninguna, se les crea la de su estudio con su
    rol. La migracion 0046 ya las crea para todos; esto es la red de
    seguridad.
    """
    tiene = db.query(Membresia.id).filter(Membresia.usuario_id == usuario.id).first()
    if not tiene:
        db.add(Membresia(usuario_id=usuario.id, tenant_id=usuario.tenant_id, rol=usuario.rol, activo=True))
        db.commit()


def estudios_activos(db: Session, usuario_id: str) -> list[tuple[Membresia, Tenant]]:
    return (
        db.query(Membresia, Tenant)
        .join(Tenant, Tenant.id == Membresia.tenant_id)
        .filter(Membresia.usuario_id == usuario_id, Membresia.activo.is_(True))
        .order_by(Tenant.nombre.asc())
        .all()
    )


def poner_contexto(usuario: Usuario, m: Membresia) -> None:
    """Estudio y rol de esta sesion, sin marcarlos como cambios a guardar (no se escriben al hacer commit)."""
    usuario._estudio_sesion = (m.tenant_id, m.rol)
    set_committed_value(usuario, "tenant_id", m.tenant_id)
    set_committed_value(usuario, "rol", m.rol)


@event.listens_for(Usuario, "refresh")
def _reaplicar_contexto(usuario, _context, _attrs) -> None:
    # Tras un commit la sesion vuelve a leer al usuario de la base (expire_on_commit):
    # sin esto, en medio de un pedido volveria al "ultimo estudio" guardado.
    ctx = getattr(usuario, "_estudio_sesion", None)
    if ctx:
        set_committed_value(usuario, "tenant_id", ctx[0])
        set_committed_value(usuario, "rol", ctx[1])


def elegir_estudio_al_entrar(db: Session, usuario: Usuario) -> Membresia | None:
    """Al iniciar sesion: el ultimo estudio usado si sigue activo; si no, el primero activo."""
    asegurar_membresia_propia(db, usuario)
    # El guardado en la base, no el del objeto en memoria (que puede traer el estudio de otra sesion).
    ultimo_guardado = db.query(Usuario.tenant_id).filter(Usuario.id == usuario.id).scalar()
    ultimo = membresia(db, usuario.id, ultimo_guardado)
    if ultimo and ultimo.activo:
        return ultimo
    activos = estudios_activos(db, usuario.id)
    return activos[0][0] if activos else None


def recordar_estudio(db: Session, usuario: Usuario, m: Membresia) -> None:
    """Guarda el estudio elegido como el ultimo usado (al volver a entrar se entra ahi)."""
    db.query(Usuario).filter(Usuario.id == usuario.id).update(
        {Usuario.tenant_id: m.tenant_id, Usuario.rol: m.rol}, synchronize_session=False
    )
    db.commit()
    poner_contexto(usuario, m)


def _curar_sin_membresia(db: Session, tenant_id: str) -> None:
    """Usuarios del estudio sin ninguna membresia (creados directo en la base): se les crea la suya."""
    sueltos = (
        db.query(Usuario)
        .filter(Usuario.tenant_id == tenant_id, ~db.query(Membresia.id).filter(Membresia.usuario_id == Usuario.id).exists())
        .all()
    )
    for u in sueltos:
        db.add(Membresia(usuario_id=u.id, tenant_id=u.tenant_id, rol=u.rol, activo=True))
    if sueltos:
        db.commit()


def miembros_activos(db: Session, tenant_id: str) -> list[tuple[Usuario, Membresia]]:
    _curar_sin_membresia(db, tenant_id)
    return (
        db.query(Usuario, Membresia)
        .join(Membresia, Membresia.usuario_id == Usuario.id)
        .filter(Membresia.tenant_id == tenant_id, Membresia.activo.is_(True))
        .order_by(Usuario.email.asc())
        .all()
    )


def es_miembro_activo(db: Session, usuario_id: str, tenant_id: str) -> bool:
    _curar_sin_membresia(db, tenant_id)
    m = membresia(db, usuario_id, tenant_id)
    return bool(m and m.activo)


def destinatarios_de_empresa(db: Session, empresa: Empresa) -> list[Usuario]:
    """
    Quienes reciben correos de una empresa: los administradores de su estudio
    y todas las personas que la llevan (cartera compartida, app/cartera.py),
    que tengan el aviso por correo. Por membresia: una persona que esta en
    dos estudios recibe los de ambos.
    """
    _curar_sin_membresia(db, empresa.tenant_id)
    la_llevan = personas_por_empresa(db, [empresa]).get(empresa.id, [])
    condicion = Membresia.rol == "admin"
    if la_llevan:
        condicion = or_(condicion, Usuario.id.in_(la_llevan))
    return (
        db.query(Usuario)
        .join(Membresia, Membresia.usuario_id == Usuario.id)
        .filter(Membresia.tenant_id == empresa.tenant_id, Membresia.activo.is_(True))
        .filter(Usuario.forma_notificacion == "correo")
        .filter(condicion)
        .all()
    )


def usuarios_del_estudio(db: Session, tenant_id: str) -> list[Usuario]:
    return [u for u, _ in miembros_activos(db, tenant_id)]


def admins_activos(db: Session, tenant_id: str) -> int:
    return (
        db.query(Membresia)
        .filter(Membresia.tenant_id == tenant_id, Membresia.activo.is_(True), Membresia.rol == "admin")
        .count()
    )


def desactivar(m: Membresia) -> None:
    m.activo, m.desactivado_en = False, _ahora()


def puede_ver_clave_sol(db: Session, usuario: Usuario) -> bool:
    """Admin del estudio de la sesion: siempre. Miembro: si un admin le dio el permiso (Mi equipo)."""
    if usuario.rol == "admin":
        return True
    m = membresia(db, usuario.id, usuario.tenant_id)
    return bool(m and m.activo and m.puede_ver_clave_sol)
