"""
Cartera compartida: quien lleva cada empresa.

- Responsable (Empresa.asignado_a_usuario_id): una sola persona. Responde por
  la empresa y es la unica que guarda las credenciales de la API del SIRE.
- Cartera (EmpresaAcceso): todas las personas que llevan la empresa, varias
  si hace falta. El responsable esta siempre en ella.
- Un usuario "miembro" ve las empresas de su cartera; un admin ve todas.
- Quien recibe una empresa sin responsable queda como responsable. Si el
  responsable deja de llevarla, pasa a otra persona que la lleve (o a nadie).

Antes habia un solo campo (el responsable) y asignar una empresa a alguien
se la quitaba a quien la tenia; la migracion 0047 le dio a cada responsable
su fila en la cartera.
"""
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import Empresa, EmpresaAcceso, Membresia, Usuario


def condicion_en_cartera(usuario_id: str):
    """Para una consulta que ya tiene Empresa en el FROM: solo las empresas que lleva esta persona."""
    return or_(
        Empresa.asignado_a_usuario_id == usuario_id,
        select(EmpresaAcceso.id)
        .where(EmpresaAcceso.empresa_id == Empresa.id, EmpresaAcceso.usuario_id == usuario_id)
        .exists(),
    )


def lleva_la_empresa(db: Session, empresa: Empresa, usuario_id: str) -> bool:
    if empresa.asignado_a_usuario_id == usuario_id:
        return True
    return (
        db.query(EmpresaAcceso.id)
        .filter(EmpresaAcceso.empresa_id == empresa.id, EmpresaAcceso.usuario_id == usuario_id)
        .first()
        is not None
    )


def puede_trabajar(db: Session, empresa: Empresa, usuario: Usuario) -> bool:
    """Un admin o quien lleva la empresa: hace el trabajo del dia (leer de SUNAT, revisar, decidir compras)."""
    return usuario.rol == "admin" or lleva_la_empresa(db, empresa, usuario.id)


def personas_por_empresa(db: Session, empresas: list[Empresa]) -> dict[str, list[str]]:
    """Quienes llevan cada empresa: el responsable primero y luego los demas en el orden en que llegaron."""
    if not empresas:
        return {}
    resultado: dict[str, list[str]] = {}
    for e in empresas:
        if e.asignado_a_usuario_id:
            resultado.setdefault(e.id, []).append(e.asignado_a_usuario_id)
    filas = (
        db.query(EmpresaAcceso.empresa_id, EmpresaAcceso.usuario_id)
        .filter(EmpresaAcceso.empresa_id.in_([e.id for e in empresas]))
        .order_by(EmpresaAcceso.creado_en.asc(), EmpresaAcceso.id.asc())
        .all()
    )
    for empresa_id, usuario_id in filas:
        lista = resultado.setdefault(empresa_id, [])
        if usuario_id not in lista:
            lista.append(usuario_id)
    return resultado


def cartera_de(db: Session, tenant_id: str, usuario_id: str) -> list[Empresa]:
    return db.query(Empresa).filter(Empresa.tenant_id == tenant_id, condicion_en_cartera(usuario_id)).all()


def dar(db: Session, empresa: Empresa, usuario_id: str) -> None:
    """Suma a la persona a la empresa. Si la empresa no tenia responsable, queda como responsable."""
    ya = (
        db.query(EmpresaAcceso.id)
        .filter(EmpresaAcceso.empresa_id == empresa.id, EmpresaAcceso.usuario_id == usuario_id)
        .first()
    )
    if ya is None:
        db.add(EmpresaAcceso(empresa_id=empresa.id, usuario_id=usuario_id))
        db.flush()
    if empresa.asignado_a_usuario_id is None:
        empresa.asignado_a_usuario_id = usuario_id


def quitar(db: Session, empresa: Empresa, usuario_id: str) -> None:
    """Saca a la persona de la empresa. Si era la responsable, pasa a otra que la lleve (o queda sin responsable)."""
    db.query(EmpresaAcceso).filter(
        EmpresaAcceso.empresa_id == empresa.id, EmpresaAcceso.usuario_id == usuario_id
    ).delete(synchronize_session=False)
    if empresa.asignado_a_usuario_id != usuario_id:
        return
    siguiente = (
        db.query(EmpresaAcceso.usuario_id)
        .join(
            Membresia,
            (Membresia.usuario_id == EmpresaAcceso.usuario_id) & (Membresia.tenant_id == empresa.tenant_id),
        )
        .filter(EmpresaAcceso.empresa_id == empresa.id, Membresia.activo.is_(True))
        .order_by(EmpresaAcceso.creado_en.asc(), EmpresaAcceso.id.asc())
        .first()
    )
    empresa.asignado_a_usuario_id = siguiente[0] if siguiente else None


def poner_responsable(db: Session, empresa: Empresa, usuario_id: str | None) -> None:
    """Cambia el responsable. El anterior sigue llevando la empresa (se le quita aparte si hace falta)."""
    empresa.asignado_a_usuario_id = usuario_id
    if usuario_id:
        dar(db, empresa, usuario_id)


def fijar_cartera(db: Session, tenant_id: str, usuario_id: str, empresa_ids: set[str]) -> None:
    """Deja a la persona llevando exactamente estas empresas. No le quita ninguna a nadie mas."""
    pedidas = (
        db.query(Empresa).filter(Empresa.tenant_id == tenant_id, Empresa.id.in_(empresa_ids)).all()
        if empresa_ids
        else []
    )
    for e in pedidas:
        dar(db, e, usuario_id)
    for e in cartera_de(db, tenant_id, usuario_id):
        if e.id not in empresa_ids:
            quitar(db, e, usuario_id)


def fijar_personas(db: Session, empresa: Empresa, usuario_ids: list[str]) -> None:
    """Deja la empresa llevada exactamente por estas personas."""
    antes = personas_por_empresa(db, [empresa]).get(empresa.id, [])
    for uid in usuario_ids:
        dar(db, empresa, uid)
    for uid in antes:
        if uid not in usuario_ids:
            quitar(db, empresa, uid)


def pasar_cartera(db: Session, tenant_id: str, de_usuario_id: str, a_usuario_id: str | None) -> None:
    """
    Al quitar a alguien del equipo. Con a_usuario_id, esa persona recibe todas
    sus empresas (y queda de responsable donde lo era quien se va). Sin el,
    cada empresa sigue con quienes ya la compartian.
    """
    for e in cartera_de(db, tenant_id, de_usuario_id):
        if a_usuario_id:
            era_responsable = e.asignado_a_usuario_id == de_usuario_id
            dar(db, e, a_usuario_id)
            if era_responsable:
                e.asignado_a_usuario_id = a_usuario_id
        quitar(db, e, de_usuario_id)
