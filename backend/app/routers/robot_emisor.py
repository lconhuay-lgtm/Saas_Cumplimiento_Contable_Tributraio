"""
Acceso del robot emisor de comprobantes (programa de escritorio del estudio).

El robot necesita la Clave SOL de la empresa que emite. Con el PIN habia que
escribir contrasena y PIN cada dia, asi que no podia abrirse solo. En su lugar
tiene un acceso propio, que NO sirve para entrar al tablero. Solo puede pedir
esa clave y la lista (RUC y nombre) de las empresas que su usuario ve:

- Se crea una vez con la contrasena y el PIN del usuario; el codigo se
  entrega en ese momento y aqui queda solo su huella (sha256).
- Vale para un estudio y respeta lo que ese usuario puede ver hoy: mismas
  empresas (acceso.py) y mismo permiso (puede_ver_clave_sol). Si lo quitan del
  equipo o pierde el permiso, el robot tambien.
- Cada clave entregada queda en VistaClaveSol, como las que se ven con PIN.
- Deja de servir si se quita en Mi equipo, si el usuario cambia su contrasena
  o si pasa DIAS_SIN_USO sin usarse. Entrega como maximo CLAVES_POR_DIA.
"""
import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.acceso import filtrar_empresas_visibles
from app.database import get_db
from app.deps import get_usuario_actual
from app.membresias import membresia, poner_contexto, puede_ver_clave_sol
from app.models import AccesoRobot, CredencialSol, Empresa, Tenant, Usuario, VistaClaveSol
from app.routers.clave_sol import comprobar_pin
from app.schemas import AccesoRobotCreado, AccesoRobotItem, ClaveRobotRequest, ClaveSolResponse, CrearAccesoRobotRequest, EmpresaRobotItem, EstadoRobotResponse
from app.security import descifrar_clave_sol, verify_password

logger = logging.getLogger("app.routers.robot_emisor")

router = APIRouter(prefix="/robot", tags=["robot_emisor"])
bearer_robot = HTTPBearer()

PREFIJO = "robot_"
DIAS_SIN_USO = 30
CLAVES_POR_DIA = 60
ACCESOS_MAX = 5  # por usuario y estudio


def _huella(texto: str) -> str:
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()


def _con_zona(fecha: datetime) -> datetime:
    return fecha if fecha.tzinfo else fecha.replace(tzinfo=timezone.utc)  # SQLite (pruebas) la devuelve sin zona


def _nombre(usuario: Usuario) -> str:
    return " ".join(p for p in (usuario.nombre, usuario.apellidos) if p) or usuario.email


def _vigente(acceso: AccesoRobot, usuario: Usuario, ahora: datetime) -> bool:
    return (
        acceso.revocado_en is None
        and acceso.sello_password == _huella(usuario.password_hash)
        and _con_zona(acceso.ultimo_uso_en or acceso.creado_en) > ahora - timedelta(days=DIAS_SIN_USO)
    )


def get_acceso_robot(
    credenciales: HTTPAuthorizationCredentials = Depends(bearer_robot),
    db: Session = Depends(get_db),
) -> tuple[AccesoRobot, Usuario]:
    """El robot y el usuario que lo conecto, ya puesto en el estudio del acceso."""
    invalido = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="El acceso del robot ya no sirve. Conectalo otra vez con tu contrasena y tu PIN.",
    )
    fila = (
        db.query(AccesoRobot, Usuario)
        .join(Usuario, Usuario.id == AccesoRobot.usuario_id)
        .filter(AccesoRobot.codigo_hash == _huella(credenciales.credentials))
        .first()
    )
    if fila is None:
        raise invalido
    acceso, usuario = fila
    ahora = datetime.now(timezone.utc)
    m = membresia(db, usuario.id, acceso.tenant_id)
    if not _vigente(acceso, usuario, ahora) or m is None or not m.activo:
        raise invalido
    acceso.ultimo_uso_en = ahora
    db.commit()
    poner_contexto(usuario, m)
    if not puede_ver_clave_sol(db, usuario):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Tu cuenta ya no tiene permiso para usar la Clave SOL en este estudio.")
    return acceso, usuario


# ---------- Lo que hace la persona ----------

@router.post("/accesos", response_model=AccesoRobotCreado, status_code=status.HTTP_201_CREATED)
def crear_acceso(
    data: CrearAccesoRobotRequest,
    response: Response,
    usuario: Usuario = Depends(get_usuario_actual),
    db: Session = Depends(get_db),
):
    if not puede_ver_clave_sol(db, usuario):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes permiso para usar la Clave SOL. Pideselo a un administrador del estudio (Mi equipo).",
        )
    if not verify_password(data.password, usuario.password_hash):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="La contrasena de tu cuenta no es correcta.")
    comprobar_pin(db, usuario, data.pin)
    ahora = datetime.now(timezone.utc)
    suyos = db.query(AccesoRobot).filter(
        AccesoRobot.usuario_id == usuario.id, AccesoRobot.tenant_id == usuario.tenant_id, AccesoRobot.revocado_en.is_(None))
    for viejo in suyos.filter(AccesoRobot.nombre == data.nombre):
        viejo.revocado_en = ahora  # Conectar de nuevo la misma PC reemplaza su acceso anterior
    db.flush()
    if sum(_vigente(a, usuario, ahora) for a in suyos) >= ACCESOS_MAX:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Ya tienes varios robots conectados. Quita uno en Mi equipo.")
    codigo = PREFIJO + secrets.token_urlsafe(32)
    acceso = AccesoRobot(tenant_id=usuario.tenant_id, usuario_id=usuario.id, nombre=data.nombre,
                         codigo_hash=_huella(codigo), sello_password=_huella(usuario.password_hash))
    db.add(acceso)
    db.commit()
    logger.info(f"Robot emisor '{data.nombre}' conectado por {usuario.email}")
    response.headers["Cache-Control"] = "no-store"
    return AccesoRobotCreado(id=acceso.id, codigo=codigo)


def _accesos_visibles(usuario: Usuario, db: Session):
    """Cada uno ve los suyos; el administrador, los de todo el estudio."""
    filas = db.query(AccesoRobot, Usuario).join(Usuario, Usuario.id == AccesoRobot.usuario_id).filter(
        AccesoRobot.tenant_id == usuario.tenant_id, AccesoRobot.revocado_en.is_(None))
    return filas if usuario.rol == "admin" else filas.filter(AccesoRobot.usuario_id == usuario.id)


@router.get("/accesos", response_model=list[AccesoRobotItem])
def listar_accesos(usuario: Usuario = Depends(get_usuario_actual), db: Session = Depends(get_db)):
    ahora = datetime.now(timezone.utc)
    return [
        AccesoRobotItem(id=a.id, nombre=a.nombre, usuario=_nombre(u), creado_en=a.creado_en, ultimo_uso_en=a.ultimo_uso_en, vigente=_vigente(a, u, ahora))
        for a, u in _accesos_visibles(usuario, db).order_by(AccesoRobot.creado_en.desc())
    ]


@router.delete("/accesos/{acceso_id}", status_code=status.HTTP_204_NO_CONTENT)
def quitar_acceso(acceso_id: str, usuario: Usuario = Depends(get_usuario_actual), db: Session = Depends(get_db)):
    fila = _accesos_visibles(usuario, db).filter(AccesoRobot.id == acceso_id).first()
    if fila is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ese robot ya no esta conectado")
    fila[0].revocado_en = datetime.now(timezone.utc)
    db.commit()
    logger.info(f"Robot emisor '{fila[0].nombre}' quitado por {usuario.email}")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------- Lo que hace el robot ----------

@router.get("/estado", response_model=EstadoRobotResponse)
def estado_del_robot(robot: tuple[AccesoRobot, Usuario] = Depends(get_acceso_robot), db: Session = Depends(get_db)):
    """El robot lo llama al abrirse, para saber si su acceso sigue sirviendo."""
    acceso, _ = robot
    return EstadoRobotResponse(nombre=acceso.nombre, estudio=db.get(Tenant, acceso.tenant_id).nombre)


@router.get("/empresas", response_model=list[EmpresaRobotItem])
def empresas_del_robot(robot: tuple[AccesoRobot, Usuario] = Depends(get_acceso_robot), db: Session = Depends(get_db)):
    """RUC y nombre de las empresas activas que ve quien conecto el robot. Asi las nuevas aparecen solas en su chat."""
    _, usuario = robot
    empresas = filtrar_empresas_visibles(db.query(Empresa), usuario).filter(Empresa.activo.is_(True)).order_by(Empresa.razon_social).all()
    con_clave = {id_ for (id_,) in db.query(CredencialSol.empresa_id).filter(CredencialSol.empresa_id.in_([e.id for e in empresas]))}
    return [EmpresaRobotItem(ruc=e.ruc, razon_social=e.razon_social, tiene_clave=e.id in con_clave) for e in empresas]


@router.post("/clave-sol", response_model=ClaveSolResponse)
def clave_para_el_robot(
    data: ClaveRobotRequest,
    response: Response,
    robot: tuple[AccesoRobot, Usuario] = Depends(get_acceso_robot),
    db: Session = Depends(get_db),
):
    acceso, usuario = robot
    detalle = f"Robot emisor: {acceso.nombre}"
    desde = datetime.now(timezone.utc) - timedelta(days=1)
    usadas = db.query(VistaClaveSol).filter(VistaClaveSol.usuario_id == usuario.id, VistaClaveSol.tenant_id == acceso.tenant_id,
                                            VistaClaveSol.detalle == detalle, VistaClaveSol.creado_en > desde).count()
    if usadas >= CLAVES_POR_DIA:
        logger.warning(f"Robot emisor '{acceso.nombre}' de {usuario.email} llego al limite diario de claves")
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=f"El robot ya pidio {CLAVES_POR_DIA} claves en un dia. Por seguridad no se entregan mas hasta manana.")
    empresa = filtrar_empresas_visibles(db.query(Empresa), usuario).filter(Empresa.ruc == data.ruc, Empresa.activo.is_(True)).first()
    credencial = empresa and db.query(CredencialSol).filter(CredencialSol.empresa_id == empresa.id).first()
    if not credencial:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Esa empresa no esta activa en este estudio o no tiene credenciales SOL.")
    clave = descifrar_clave_sol(credencial.clave_cifrada, credencial.dek_cifrada)
    db.add(VistaClaveSol(tenant_id=acceso.tenant_id, usuario_id=usuario.id, empresa_id=empresa.id, motivo="programa", detalle=detalle))
    db.commit()
    logger.info(f"Clave SOL de {empresa.ruc} entregada al robot emisor '{acceso.nombre}' de {usuario.email}")
    response.headers["Cache-Control"] = "no-store"
    return ClaveSolResponse(ruc=empresa.ruc, razon_social=empresa.razon_social, usuario_sol=credencial.usuario_sol, clave_sol=clave, visible_seg=0)
