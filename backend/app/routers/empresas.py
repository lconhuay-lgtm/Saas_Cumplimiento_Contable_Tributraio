"""CRUD de empresas (RUC monitoreados) dentro del tenant del usuario autenticado."""
import io
import os
import html
import logging
from datetime import datetime, timedelta, timezone

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, status
from fastapi.responses import HTMLResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Empresa, CredencialSol, MensajeBuzon, ConsultaJob, Usuario, EmpresaObligacion
from app.schemas import (
    EmpresaCreate,
    EmpresaResponse,
    EmpresaUpdate,
    EmpresaPersonasRequest,
    EmpresaCredencialesUpdate,
    ImportarEmpresasResponse,
    EmpresaImportadaItem,
    UltimoMensajeResumen,
)
from app.security import cifrar_clave_sol, descifrar_clave_sol, crear_token_ingreso_directo, decodificar_token
from app.clasificacion import tipo_mas_severo, TIPO_OTROS
from app.rate_limit import (
    adquirir_slot_global,
    liberar_slot_global,
    verificar_limite_ruc,
    espaciado_consultas_seg,
    LimiteExcedido,
)
from app.queue_conn import cola_consultas
from app.jobs import ejecutar_consulta_buzon
from app.deps import get_usuario_actual, get_admin_actual
from app.acceso import filtrar_empresas_visibles, obtener_empresa_visible, es_admin
from app.cartera import dar, fijar_personas, personas_por_empresa, poner_responsable
from app import tareas as tareas_logic
from app.hora_peru import hoy_peru, inicio_de_hoy_peru
from app.plame import plame_desde

logger = logging.getLogger("app.routers.empresas")

router = APIRouter(prefix="/empresas", tags=["empresas"])


def _con_estadisticas(empresas: list[Empresa], db: Session) -> list[EmpresaResponse]:
    if not empresas:
        return []
    ids = [e.id for e in empresas]

    filas_pendientes = (
        db.query(MensajeBuzon.empresa_id, func.count(MensajeBuzon.id))
        .filter(MensajeBuzon.empresa_id.in_(ids), MensajeBuzon.leido.is_(False))
        .group_by(MensajeBuzon.empresa_id)
        .all()
    )
    pendientes_por_empresa = {empresa_id: total for empresa_id, total in filas_pendientes}

    # Severidad del peor pendiente por empresa -- misma idea que el conteo
    # de arriba, pero trayendo el `tipo` en vez de solo contar, para poder
    # reducirlo con tipo_mas_severo() en Python (ver el analisis de la
    # tarjeta de empresa: "Orden de Pago" sin leer no deberia verse igual
    # que un mensaje informativo sin leer).
    filas_tipo_pendientes = (
        db.query(MensajeBuzon.empresa_id, MensajeBuzon.tipo)
        .filter(MensajeBuzon.empresa_id.in_(ids), MensajeBuzon.leido.is_(False))
        .all()
    )
    tipos_pendientes_por_empresa: dict[str, list[str]] = {}
    for empresa_id, tipo in filas_tipo_pendientes:
        tipos_pendientes_por_empresa.setdefault(empresa_id, []).append(tipo or TIPO_OTROS)
    tipo_pendiente_mas_severo_por_empresa = {
        eid: tipo_mas_severo(tipos) for eid, tipos in tipos_pendientes_por_empresa.items()
    }

    filas_mensajes = (
        db.query(MensajeBuzon.empresa_id, func.count(MensajeBuzon.id))
        .filter(MensajeBuzon.empresa_id.in_(ids))
        .group_by(MensajeBuzon.empresa_id)
        .all()
    )
    mensajes_por_empresa = {empresa_id: total for empresa_id, total in filas_mensajes}

    filas_consultas = (
        db.query(ConsultaJob.empresa_id, func.count(ConsultaJob.id))
        .filter(ConsultaJob.empresa_id.in_(ids))
        .group_by(ConsultaJob.empresa_id)
        .all()
    )
    consultas_por_empresa = {empresa_id: total for empresa_id, total in filas_consultas}

    inicio_de_hoy = inicio_de_hoy_peru()
    filas_hoy = (
        db.query(MensajeBuzon.empresa_id, func.count(MensajeBuzon.id))
        .filter(MensajeBuzon.empresa_id.in_(ids), MensajeBuzon.descubierto_en >= inicio_de_hoy)
        .group_by(MensajeBuzon.empresa_id)
        .all()
    )
    mensajes_hoy_por_empresa = {empresa_id: total for empresa_id, total in filas_hoy}

    filas_tipo_hoy = (
        db.query(MensajeBuzon.empresa_id, MensajeBuzon.tipo)
        .filter(MensajeBuzon.empresa_id.in_(ids), MensajeBuzon.descubierto_en >= inicio_de_hoy)
        .all()
    )
    tipos_hoy_por_empresa: dict[str, list[str]] = {}
    for empresa_id, tipo in filas_tipo_hoy:
        tipos_hoy_por_empresa.setdefault(empresa_id, []).append(tipo or TIPO_OTROS)
    tipo_hoy_mas_severo_por_empresa = {
        eid: tipo_mas_severo(tipos) for eid, tipos in tipos_hoy_por_empresa.items()
    }

    mensajes_ordenados = (
        db.query(MensajeBuzon)
        .filter(MensajeBuzon.empresa_id.in_(ids))
        .order_by(MensajeBuzon.empresa_id, MensajeBuzon.fecha_publicacion.desc())
        .all()
    )
    ultimo_mensaje_por_empresa: dict[str, MensajeBuzon] = {}
    for m in mensajes_ordenados:
        if m.empresa_id not in ultimo_mensaje_por_empresa:
            ultimo_mensaje_por_empresa[m.empresa_id] = m

    desde_plame = plame_desde(db, ids)
    llevan = personas_por_empresa(db, empresas)

    resultado = []
    for e in empresas:
        r = EmpresaResponse.model_validate(e)
        r.llevan_usuario_ids = llevan.get(e.id, [])
        r.obligada_plame = desde_plame.get(e.id) is not None
        r.pendientes = pendientes_por_empresa.get(e.id, 0)
        r.total_mensajes = mensajes_por_empresa.get(e.id, 0)
        r.total_consultas = consultas_por_empresa.get(e.id, 0)
        r.mensajes_hoy = mensajes_hoy_por_empresa.get(e.id, 0)
        r.tipo_pendiente_mas_severo = tipo_pendiente_mas_severo_por_empresa.get(e.id)
        r.tipo_hoy_mas_severo = tipo_hoy_mas_severo_por_empresa.get(e.id)
        ultimo = ultimo_mensaje_por_empresa.get(e.id)
        if ultimo:
            r.ultimo_mensaje = UltimoMensajeResumen(
                id=ultimo.id,
                asunto=ultimo.asunto,
                tipo=ultimo.tipo,
                tiene_documento=ultimo.documento_ref is not None,
                fecha_publicacion=ultimo.fecha_publicacion,
            )
        resultado.append(r)
    return resultado


@router.get("", response_model=list[EmpresaResponse])
def listar_empresas(
    usuario: Usuario = Depends(get_usuario_actual),
    db: Session = Depends(get_db),
):
    empresas = (
        filtrar_empresas_visibles(db.query(Empresa), usuario)
        .order_by(Empresa.creado_en.desc())
        .all()
    )
    return _con_estadisticas(empresas, db)


@router.get("/{empresa_id}", response_model=EmpresaResponse)
def obtener_empresa(
    empresa_id: str,
    usuario: Usuario = Depends(get_usuario_actual),
    db: Session = Depends(get_db),
):
    empresa = obtener_empresa_visible(empresa_id, usuario, db)
    return _con_estadisticas([empresa], db)[0]


@router.post("", response_model=EmpresaResponse, status_code=status.HTTP_201_CREATED)
def crear_empresa(
    data: EmpresaCreate,
    usuario: Usuario = Depends(get_usuario_actual),
    db: Session = Depends(get_db),
):
    existente = (
        db.query(Empresa)
        .filter(Empresa.tenant_id == usuario.tenant_id, Empresa.ruc == data.ruc)
        .first()
    )
    if existente:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Ese RUC ya esta registrado en tu cuenta")

    empresa = Empresa(
        tenant_id=usuario.tenant_id,
        ruc=data.ruc,
        razon_social=data.razon_social,
    )
    db.add(empresa)
    db.flush()
    # Un miembro (no admin) que crea una empresa la lleva y queda de
    # responsable -- si no, el mismo que la acaba de crear no podria volver
    # a verla (un miembro solo ve las de su cartera).
    if not es_admin(usuario):
        dar(db, empresa, usuario.id)

    clave_cifrada, dek_cifrada = cifrar_clave_sol(data.clave_sol)
    credencial = CredencialSol(
        empresa_id=empresa.id,
        usuario_sol=data.usuario_sol,
        clave_cifrada=clave_cifrada,
        dek_cifrada=dek_cifrada,
    )
    db.add(credencial)
    db.commit()
    db.refresh(empresa)

    _crear_obligaciones_por_defecto(
        db, empresa,
        igv_renta=data.obligacion_igv_renta,
        plame=data.obligacion_plame,
        sbs=data.obligacion_sbs,
        cts=data.obligacion_cts,
        itan=data.obligacion_itan,
        sire=data.obligacion_sire,
    )
    _encolar_consulta_automatica(empresa, usuario, db)

    return empresa


def _crear_obligaciones_por_defecto(
    db: Session, empresa: Empresa, igv_renta: bool, plame: bool, sbs: bool,
    cts: bool = False, itan: bool = False, sire: bool = False,
) -> None:
    """
    A pedido: en vez de que el usuario tenga que entrar a la empresa recien
    creada y configurar sus obligaciones a mano en una pantalla aparte,
    esto las deja listas desde el registro (manual o Excel) -- asi
    IGV-Renta y PLAME empiezan a generar tareas automaticamente el primer
    mes sin ningun paso extra (ver app.tareas.generar_tareas_mes, que ya
    sabe calcular la fecha con regla_vencimiento="cronograma_sunat" para
    cualquier tipo, no solo planilla/afp).

    Planilla y AFP se declaran juntas en la PLAME (mismo cronograma,
    mismo motivo que documenta EmpresaObligacion.regla_vencimiento) -- un
    solo checkbox "PLAME" en el formulario crea las DOS filas.

    SBS se crea con regla "manual" (su plazo no sigue un cronograma fijo,
    ver el docstring de EmpresaObligacion) -- queda activa como
    recordatorio mensual, pero sin fecha automatica hasta que el usuario
    la revise a mano cada vez.

    CTS e ITAN (Fase 2, recurrencia flexible via EmpresaObligacion.
    meses_activos -- ver su docstring): CTS vence el 15 de mayo y el 15 de
    noviembre de cada anio (deposito semestral obligatorio por ley), asi
    que se crea con dia_fijo=15 + meses_activos="5,11". ITAN se crea como
    recordatorio anual el 30 de abril (fecha aproximada del primer pago/
    pago unico, que es lo mas comun) -- si el contador de esta empresa en
    particular lo paga en las 9 cuotas mensuales (abril-diciembre) en vez
    de al contado, puede editar esta obligacion despues desde el detalle
    de la empresa y cambiarla a regla "cronograma_sunat" con
    meses_activos="4,5,6,7,8,9,10,11,12".

    SIRE (Fase 4): fecha maxima de atraso para el Registro de Compras y el
    Registro de Ventas e Ingresos Electronicos, MISMA agrupacion por RUC
    que el cronograma mensual pero fechas distintas (ver
    app.cronograma_sire) -- se crea con regla "cronograma_sire".

    Nunca debe tumbar la creacion de la empresa -- si algo falla aca (muy
    improbable, son inserts simples) se loguea y se sigue, la empresa
    igual queda creada y el usuario puede agregar las obligaciones a mano
    despues desde la pantalla de siempre.
    """
    try:
        if igv_renta:
            db.add(EmpresaObligacion(
                empresa_id=empresa.id, tipo="igv_renta", nombre="IGV-Renta mensual",
                regla_vencimiento="cronograma_sunat", activa=True,
            ))
        if plame:
            db.add(EmpresaObligacion(
                empresa_id=empresa.id, tipo="planilla", nombre="PLAME -- Planilla",
                regla_vencimiento="cronograma_sunat", activa=True,
            ))
            db.add(EmpresaObligacion(
                empresa_id=empresa.id, tipo="afp", nombre="PLAME -- AFP",
                regla_vencimiento="cronograma_sunat", activa=True,
            ))
        if sbs:
            db.add(EmpresaObligacion(
                empresa_id=empresa.id, tipo="sbs", nombre="Reporte de Operaciones SBS",
                regla_vencimiento="manual", activa=True,
            ))
        if cts:
            db.add(EmpresaObligacion(
                empresa_id=empresa.id, tipo="cts", nombre="Deposito de CTS",
                regla_vencimiento="dia_fijo_mes", dia_fijo=15, meses_activos="5,11", activa=True,
            ))
        if itan:
            db.add(EmpresaObligacion(
                empresa_id=empresa.id, tipo="itan", nombre="ITAN",
                regla_vencimiento="dia_fijo_anual", dia_fijo=30, mes_fijo=4, activa=True,
            ))
        if sire:
            db.add(EmpresaObligacion(
                empresa_id=empresa.id, tipo="sire", nombre="SIRE -- Registro de Compras/Ventas",
                regla_vencimiento="cronograma_sire", activa=True,
            ))
        db.commit()
    except Exception as e:
        db.rollback()
        logger.warning(f"No se pudieron crear las obligaciones por defecto de {empresa.ruc}: {e}")
        return

    # A pedido: que la tarea del mes actual aparezca de una en Tareas/
    # Calendario sin que el usuario tenga que acordarse de apretar
    # "Generar tareas del mes" aparte -- ver mismo patron/motivo en
    # routers.tareas._generar_mes_actual_silencioso. Nunca debe tumbar el
    # alta de la empresa si esto falla.
    try:
        hoy = hoy_peru()
        tareas_logic.generar_tareas_mes(db, empresa.tenant_id, hoy.year, hoy.month)
    except Exception:
        logger.warning(f"No se pudieron generar las tareas del mes actual para {empresa.ruc} recien creada", exc_info=True)


def _encolar_consulta_automatica(empresa: Empresa, usuario: Usuario, db: Session) -> None:
    """
    A pedido: al agregar una empresa nueva, consultarla en vivo enseguida
    en vez de dejarla "vacia" hasta que alguien se acuerde de apretar
    "Consultar" a mano -- asi el usuario ya tiene mensajes reales para
    mapear la empresa desde el primer momento. Una consulta normal ya trae
    hasta 20 mensajes (el limite de siempre, ver adapter.consultar_buzon),
    mas que suficiente para eso -- no hace falta un modo especial de
    "primera consulta".

    Nunca debe tumbar la creacion de la empresa en si: si el RUC choca con
    el limite por-RUC (caso extremadamente raro para un RUC recien creado,
    solo pasaria si se borro y se volvio a crear el mismo RUC segundos
    antes) simplemente no se encola nada, la empresa queda creada igual.
    """
    try:
        verificar_limite_ruc(empresa.ruc)
    except LimiteExcedido:
        logger.info(f"Consulta automatica omitida para {empresa.ruc} (limite por RUC, caso raro para una empresa nueva)")
        return

    job = ConsultaJob(empresa_id=empresa.id, solicitado_por=usuario.id, estado="pendiente", es_alta_inicial=True)
    db.add(job)
    db.commit()
    db.refresh(job)
    # at_front=True: ver el comentario en routers/consultas.py -- el
    # usuario esta mirando la pantalla esperando los primeros datos de la
    # empresa que recien creo, no deberia hacer cola detras de una
    # Consulta masiva en curso.
    cola_consultas.enqueue(ejecutar_consulta_buzon, job.id, job_timeout="10m", at_front=True)


def _limpiar_ruc(valor) -> str:
    if pd.isna(valor):
        return ""
    if isinstance(valor, float):
        return str(int(valor))
    return str(valor).strip()


def _detectar_columnas(df: pd.DataFrame) -> dict:
    columnas = {}
    for col in df.columns:
        if not isinstance(col, str):
            continue
        cl = col.lower()
        if "ruc" in cl and "ruc" not in columnas:
            columnas["ruc"] = col
        elif ("usuario" in cl or "user" in cl) and "usuario" not in columnas:
            columnas["usuario"] = col
        elif ("clave" in cl or "password" in cl or "contraseña" in cl or "contrasena" in cl) and "clave" not in columnas:
            columnas["clave"] = col
        elif ("contribuyente" in cl or "razon" in cl) and "razon_social" not in columnas:
            columnas["razon_social"] = col
        # Columnas de obligaciones -- OPCIONALES a proposito (a diferencia
        # de ruc/usuario/clave): un Excel que no las trae sigue funcionando
        # igual que antes, solo usa los mismos valores por defecto que el
        # formulario manual (ver _valor_obligacion_excel).
        elif "igv" in cl and "igv_renta" not in columnas:
            columnas["igv_renta"] = col
        elif "plame" in cl and "plame" not in columnas:
            columnas["plame"] = col
        elif "sbs" in cl and "sbs" not in columnas:
            columnas["sbs"] = col
        elif "cts" in cl and "cts" not in columnas:
            columnas["cts"] = col
        elif "itan" in cl and "itan" not in columnas:
            columnas["itan"] = col
        elif "sire" in cl and "sire" not in columnas:
            columnas["sire"] = col
    faltantes = [c for c in ("ruc", "usuario", "clave") if c not in columnas]
    if faltantes:
        raise ValueError(
            f"No se pudieron identificar las columnas {faltantes} en el Excel. "
            "Se esperan columnas con 'RUC', 'usuario', y 'clave'/'contraseña' en el nombre."
        )
    return columnas


def _valor_obligacion_excel(fila, columnas: dict, clave: str, default: bool) -> bool:
    """
    Lee una columna opcional de obligacion (IGV-Renta/PLAME/SBS) de una
    fila del Excel -- si la columna no existe en este archivo, o la celda
    esta vacia, usa el mismo default que el formulario manual (IGV-Renta
    activado, PLAME/SBS no). Acepta Si/No, X, 1/0, TRUE/FALSE con
    mayusculas/tildes indistintas -- los formatos mas comunes en que un
    contador tipea esto a mano en Excel.
    """
    if clave not in columnas:
        return default
    valor = fila[columnas[clave]]
    if pd.isna(valor):
        return default
    texto = str(valor).strip().lower()
    if texto in ("si", "sí", "x", "1", "true", "verdadero", "activo", "yes"):
        return True
    if texto in ("no", "0", "false", "falso", "inactivo"):
        return False
    return default


@router.post("/importar", response_model=ImportarEmpresasResponse)
async def importar_empresas(
    archivo: UploadFile = File(...),
    usuario: Usuario = Depends(get_usuario_actual),
    db: Session = Depends(get_db),
):
    contenido = await archivo.read()
    try:
        df = pd.read_excel(io.BytesIO(contenido), sheet_name=0)
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"No se pudo leer el archivo: {e}")

    try:
        columnas = _detectar_columnas(df)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    detalle: list[EmpresaImportadaItem] = []
    creadas = ya_existian = con_error = 0
    # Mismo espaciado que "Consultar todas" (ver routers/consultas.py) --
    # se resuelve una sola vez ANTES del loop (no en cada fila) para no
    # golpear la base de datos una vez por empresa importada.
    espaciado_seg = espaciado_consultas_seg()

    for _, fila in df.iterrows():
        try:
            ruc = _limpiar_ruc(fila[columnas["ruc"]])
            if not ruc:
                continue
            if not (ruc.isdigit() and len(ruc) == 11):
                raise ValueError(f"'{ruc}' no es un RUC valido (deben ser 11 digitos)")

            razon_social = (
                str(fila[columnas["razon_social"]]).strip() if "razon_social" in columnas else ruc
            )
            usuario_sol = str(fila[columnas["usuario"]]).strip()
            clave_sol = str(fila[columnas["clave"]]).strip()
            if not usuario_sol or not clave_sol:
                raise ValueError("Usuario o clave SOL vacios")

            existente = (
                db.query(Empresa)
                .filter(Empresa.tenant_id == usuario.tenant_id, Empresa.ruc == ruc)
                .first()
            )
            if existente:
                ya_existian += 1
                detalle.append(EmpresaImportadaItem(ruc=ruc, razon_social=razon_social, resultado="ya_existia"))
                continue

            empresa = Empresa(
                tenant_id=usuario.tenant_id,
                ruc=ruc,
                razon_social=razon_social,
            )
            db.add(empresa)
            db.flush()
            # Mismo motivo que en crear_empresa(): un miembro que importa
            # lleva cada fila, si no quedarian invisibles para el mismo
            # apenas terminada la importacion.
            if not es_admin(usuario):
                dar(db, empresa, usuario.id)

            clave_cifrada, dek_cifrada = cifrar_clave_sol(clave_sol)
            db.add(CredencialSol(
                empresa_id=empresa.id,
                usuario_sol=usuario_sol,
                clave_cifrada=clave_cifrada,
                dek_cifrada=dek_cifrada,
            ))
            db.commit()

            _crear_obligaciones_por_defecto(
                db, empresa,
                igv_renta=_valor_obligacion_excel(fila, columnas, "igv_renta", default=True),
                plame=_valor_obligacion_excel(fila, columnas, "plame", default=False),
                sbs=_valor_obligacion_excel(fila, columnas, "sbs", default=False),
                cts=_valor_obligacion_excel(fila, columnas, "cts", default=False),
                itan=_valor_obligacion_excel(fila, columnas, "itan", default=False),
                sire=_valor_obligacion_excel(fila, columnas, "sire", default=False),
            )

            # A pedido: igual que crear_empresa() de a una, pero espaciadas
            # (mismo patron que "Consultar todas") para no mandarle a SUNAT
            # una rafaga de decenas de logins de golpe. Un fallo encolando
            # NUNCA debe marcar la fila como error -- la empresa ya quedo
            # creada bien, el usuario siempre puede apretar "Consultar" a
            # mano despues si esto no llegara a dispararse.
            try:
                job = ConsultaJob(
                    empresa_id=empresa.id,
                    solicitado_por=usuario.id,
                    estado="pendiente",
                    origen="masiva",
                    es_alta_inicial=True,
                )
                db.add(job)
                db.commit()
                db.refresh(job)
                cola_consultas.enqueue_in(
                    timedelta(seconds=creadas * espaciado_seg),
                    ejecutar_consulta_buzon,
                    job.id,
                    job_timeout="10m",
                )
            except Exception as e:
                logger.warning(f"No se pudo encolar la consulta automatica para {ruc} recien importado: {e}")

            creadas += 1
            detalle.append(EmpresaImportadaItem(ruc=ruc, razon_social=razon_social, resultado="creada"))

        except Exception as e:
            db.rollback()
            con_error += 1
            ruc_mostrado = str(fila.get(columnas.get("ruc"), "?")).strip()
            logger.warning(f"Error importando fila (RUC {ruc_mostrado}): {e}")
            detalle.append(EmpresaImportadaItem(ruc=ruc_mostrado, razon_social="", resultado="error", detalle=str(e)))

    return ImportarEmpresasResponse(creadas=creadas, ya_existian=ya_existian, con_error=con_error, detalle=detalle)


@router.patch("/{empresa_id}", response_model=EmpresaResponse)
def actualizar_empresa(
    empresa_id: str,
    data: EmpresaUpdate,
    usuario: Usuario = Depends(get_usuario_actual),
    db: Session = Depends(get_db),
):
    empresa = obtener_empresa_visible(empresa_id, usuario, db)
    empresa.activo = data.activo
    if data.es_canario is not None:
        empresa.es_canario = data.es_canario
    if data.es_buen_contribuyente is not None:
        empresa.es_buen_contribuyente = data.es_buen_contribuyente
    # Responsable: a diferencia de los campos de arriba, None es un valor VALIDO
    # aca ("sin responsable"), asi que "no vino en el request" y "vino como null"
    # tienen que distinguirse con model_fields_set en vez del chequeo
    # `is not None` que ya usan es_canario/es_buen_contribuyente. Reasignar
    # es admin-only -- un miembro no debe poder darse a si mismo (u otro)
    # acceso a una empresa tocando este campo.
    if "asignado_a_usuario_id" in data.model_fields_set:
        if not es_admin(usuario):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Solo un admin puede reasignar la cartera de una empresa",
            )
        nuevo_asignado_id = data.asignado_a_usuario_id
        if nuevo_asignado_id is not None:
            from app.membresias import es_miembro_activo

            # Por membresia: puede ser alguien de este equipo que trabaja ademas en otro estudio.
            if not es_miembro_activo(db, nuevo_asignado_id, usuario.tenant_id):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="El usuario a asignar no existe o no pertenece a este tenant",
                )
        # Cartera compartida: quien era responsable sigue llevando la empresa.
        poner_responsable(db, empresa, nuevo_asignado_id)
    db.commit()
    db.refresh(empresa)
    return _con_estadisticas([empresa], db)[0]


@router.put("/{empresa_id}/personas", response_model=EmpresaResponse)
def cambiar_personas_empresa(
    empresa_id: str,
    data: EmpresaPersonasRequest,
    usuario: Usuario = Depends(get_admin_actual),
    db: Session = Depends(get_db),
):
    """
    Quienes llevan la empresa (cartera compartida, app/cartera.py). Deja
    exactamente estas personas; si el responsable sale de la lista, pasa a
    otra de la lista (o queda sin responsable).
    """
    from app.membresias import es_miembro_activo

    empresa = obtener_empresa_visible(empresa_id, usuario, db)
    pedidas = list(dict.fromkeys(data.usuario_ids))
    for uid in pedidas:
        if not es_miembro_activo(db, uid, usuario.tenant_id):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Una de esas personas no esta en tu equipo")
    fijar_personas(db, empresa, pedidas)
    db.commit()
    db.refresh(empresa)
    return _con_estadisticas([empresa], db)[0]


@router.patch("/{empresa_id}/credenciales", response_model=EmpresaResponse)
def actualizar_credenciales_empresa(
    empresa_id: str,
    data: EmpresaCredencialesUpdate,
    usuario: Usuario = Depends(get_usuario_actual),
    db: Session = Depends(get_db),
):
    """
    Cambiar el usuario/clave SOL guardados -- por ejemplo cuando el cliente
    cambio su clave en SUNAT y las consultas empiezan a fallar por
    credenciales invalidas. Re-cifra de cero (nueva DEK, igual que al crear
    la empresa) en vez de reusar la DEK vieja -- mas simple y sigue el
    mismo patron de "una DEK al azar por operacion de cifrado".
    """
    empresa = obtener_empresa_visible(empresa_id, usuario, db)

    credencial = db.query(CredencialSol).filter(CredencialSol.empresa_id == empresa.id).first()
    if not credencial:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Esta empresa no tiene credenciales SOL guardadas")

    clave_cifrada, dek_cifrada = cifrar_clave_sol(data.clave_sol)
    credencial.usuario_sol = data.usuario_sol
    credencial.clave_cifrada = clave_cifrada
    credencial.dek_cifrada = dek_cifrada
    db.commit()
    db.refresh(empresa)
    return _con_estadisticas([empresa], db)[0]


@router.delete("/{empresa_id}", status_code=status.HTTP_204_NO_CONTENT)
def eliminar_empresa(
    empresa_id: str,
    # Eliminar una empresa borra en cascada su historial de mensajes,
    # tareas y credenciales SOL -- solo el admin del tenant puede hacerlo,
    # nunca un miembro con cartera asignada.
    usuario: Usuario = Depends(get_admin_actual),
    db: Session = Depends(get_db),
):
    empresa = obtener_empresa_visible(empresa_id, usuario, db)
    db.delete(empresa)
    db.commit()


@router.post("/ingreso-directo/prewarm", status_code=status.HTTP_202_ACCEPTED)
def prewarm_ingreso_directo(usuario: Usuario = Depends(get_usuario_actual)):
    """
    Dispara EN SEGUNDO PLANO un descubrimiento de ingreso directo para
    dejarlo listo en el cache (ver app/ingreso_directo_cache.py) -- el
    frontend llama esto apenas se abre la lista de empresas, asi que para
    cuando el usuario haga clic en "Ir a SUNAT" (segundos o minutos
    despues) haya buenas chances de que ya exista un ticket fresco
    esperando y el clic sea casi instantaneo, en vez de tener que esperar
    los 10-20 segundos que tarda abrir Chrome y llegar a la pantalla de
    login. No requiere que el llamador espere nada (fire and forget) -- si
    el prewarm falla o no llega a tiempo, GET /{empresa_id}/ingreso-directo
    simplemente hace el descubrimiento en vivo, como si este endpoint no
    existiera.

    Fix (analisis 16/10): calienta TAMBIEN el ticket de "Declaraciones y
    Pagos" (antes solo el clasico) -- son dos descubrimientos
    independientes (ver app/ingreso_directo_cache.py), asi que se encolan
    los dos jobs por separado.
    """
    from app.ingreso_directo_cache import prewarm_ingreso_directo_job

    cola_consultas.enqueue(prewarm_ingreso_directo_job, "clasico", job_timeout="2m")
    cola_consultas.enqueue(prewarm_ingreso_directo_job, "declaraciones", job_timeout="2m")
    cola_consultas.enqueue(prewarm_ingreso_directo_job, "renta_anual", job_timeout="2m")
    return {"encolado": True}


@router.post("/{empresa_id}/ingreso-directo/token")
def crear_token_para_ingreso_directo(
    empresa_id: str,
    usuario: Usuario = Depends(get_usuario_actual),
    db: Session = Depends(get_db),
):
    """
    Paso 1 del "ingreso directo a SUNAT" (abrir una pestaña ya logueada en
    Operaciones en Linea, sin escribir nada -- ver GET
    /{empresa_id}/ingreso-directo mas abajo para el detalle completo del
    mecanismo). El frontend llama esto autenticado como cualquier otro
    endpoint, y con el token que devuelve abre la pestaña nueva -- una
    navegacion comun del navegador no manda el header Authorization, por
    eso hace falta este paso intermedio.
    """
    empresa = obtener_empresa_visible(empresa_id, usuario, db)

    tiene_credencial = db.query(CredencialSol.id).filter(CredencialSol.empresa_id == empresa.id).first()
    if not tiene_credencial:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Esta empresa no tiene credenciales SOL guardadas")

    token = crear_token_ingreso_directo(usuario.id, usuario.tenant_id, empresa.id)
    return {"token": token}


@router.post("/{empresa_id}/ingreso-directo-declaraciones/token")
def crear_token_para_ingreso_directo_declaraciones(
    empresa_id: str,
    usuario: Usuario = Depends(get_usuario_actual),
    db: Session = Depends(get_db),
):
    """
    Igual que crear_token_para_ingreso_directo, pero para el boton "Ir a
    Declaraciones y Pagos" -- scope propio (ingreso_directo_declaraciones)
    para que este token no sirva para entrar al Menu SOL clasico ni
    viceversa. Ver GET /{empresa_id}/ingreso-directo-declaraciones.
    """
    empresa = obtener_empresa_visible(empresa_id, usuario, db)

    tiene_credencial = db.query(CredencialSol.id).filter(CredencialSol.empresa_id == empresa.id).first()
    if not tiene_credencial:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Esta empresa no tiene credenciales SOL guardadas")

    token = crear_token_ingreso_directo(usuario.id, usuario.tenant_id, empresa.id, scope="ingreso_directo_declaraciones")
    return {"token": token}


@router.post("/{empresa_id}/ingreso-directo-renta-anual/token")
def crear_token_para_ingreso_directo_renta_anual(
    empresa_id: str,
    usuario: Usuario = Depends(get_usuario_actual),
    db: Session = Depends(get_db),
):
    """
    Igual que crear_token_para_ingreso_directo, pero para el boton "DJ
    Anual" -- scope propio (ingreso_directo_renta_anual). Ver GET
    /{empresa_id}/ingreso-directo-renta-anual.
    """
    empresa = obtener_empresa_visible(empresa_id, usuario, db)

    tiene_credencial = db.query(CredencialSol.id).filter(CredencialSol.empresa_id == empresa.id).first()
    if not tiene_credencial:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Esta empresa no tiene credenciales SOL guardadas")

    token = crear_token_ingreso_directo(usuario.id, usuario.tenant_id, empresa.id, scope="ingreso_directo_renta_anual")
    return {"token": token}


@router.get("/{empresa_id}/ingreso-directo", response_class=HTMLResponse)
def ingreso_directo(empresa_id: str, token: str, db: Session = Depends(get_db)):
    """
    Paso 2 (y el que hace el trabajo real): se abre navegando derecho a
    esta URL (con el token del paso 1 como query param) en una pestaña
    nueva.

    Como funciona: corre un login de prueba con Selenium SOLO para llegar
    hasta la pantalla de login de SUNAT SIN identificarse (ver
    adapter.preparar_ingreso_directo / web_navigation.obtener_url_login)
    -- de ahi se sacan la URL real de destino del login (j_security_check)
    y el parametro `state` que SUNAT genera de nuevo en cada sesion.

    Con esos datos se devuelve una pagina HTML con un formulario oculto,
    ya lleno con el RUC/usuario/clave de esta empresa (los mismos nombres
    de campo del login real: tipo/custom_ruc/j_username/j_password/state/
    originalUrl/lang, confirmados leyendo el codigo fuente de la pantalla
    real de SUNAT), que se autoenvia apenas carga. Clave: es el NAVEGADOR
    DEL USUARIO el que manda ese POST a SUNAT -- no este servidor -- asi
    que la sesion que se abre es una sesion real y propia del usuario en
    el dominio de SUNAT, con sus propias cookies. La clave SOL viaja del
    backend al navegador una sola vez, dentro de esta respuesta, nunca
    hacia SUNAT desde aca.
    """
    payload = decodificar_token(token)
    if not payload or payload.get("scope") != "ingreso_directo" or payload.get("empresa_id") != empresa_id:
        return HTMLResponse(
            _pagina_error_ingreso_directo(
                "Este enlace no es valido o ya vencio (dura solo 2 minutos). "
                "Volve al tablero e intenta de nuevo."
            ),
            status_code=400,
        )

    empresa = (
        db.query(Empresa)
        .filter(Empresa.id == empresa_id, Empresa.tenant_id == payload.get("tenant_id"))
        .first()
    )
    if not empresa:
        return HTMLResponse(_pagina_error_ingreso_directo("Empresa no encontrada."), status_code=404)

    credencial = db.query(CredencialSol).filter(CredencialSol.empresa_id == empresa.id).first()
    if not credencial:
        return HTMLResponse(
            _pagina_error_ingreso_directo("Esta empresa no tiene credenciales SOL guardadas."),
            status_code=400,
        )

    clave_en_claro = descifrar_clave_sol(credencial.clave_cifrada, credencial.dek_cifrada)

    # Primero se revisa si ya hay un ticket "pre-calentado" fresco en cache
    # (ver app/ingreso_directo_cache.py) -- el descubrimiento no depende de
    # que empresa lo use, asi que si el frontend ya disparo un prewarm hace
    # poco (al abrir la lista de empresas), esto evita abrir Chrome de
    # nuevo y responde casi al instante. Si no hay nada fresco cacheado, se
    # cae exactamente al mismo camino de siempre (descubrimiento en vivo).
    from app.ingreso_directo_cache import obtener_ticket_fresco
    resultado = obtener_ticket_fresco()

    if resultado is not None:
        logger.info(f"Ingreso directo para {empresa.ruc}: usando ticket pre-calentado (sin abrir Selenium).")
        # Fix (analisis de "Ir a SUNAT" lento): el ticket es de un solo uso
        # y compartido entre CUALQUIER empresa -- sin esto, el primer clic
        # de la sesion es rapido pero el SIGUIENTE siempre cae al camino
        # lento de abajo, porque nadie vuelve a pedir un prewarm hasta que
        # se recarga la lista de empresas entera. Se encola en segundo
        # plano (no se espera) para que la respuesta de ESTE clic no se
        # demore por esto.
        from app.ingreso_directo_cache import prewarm_ingreso_directo_job
        cola_consultas.enqueue(prewarm_ingreso_directo_job, job_timeout="2m")
    else:
        # Mismo motivo que en el chequeo canario (Fase 3, bug real encontrado
        # el 18/09): esta funcion abre una sesion real de Selenium con
        # headless=False -- necesita una pantalla virtual (Xvfb), y a
        # diferencia del worker, el backend no arranca una por su cuenta.
        display = None
        if not os.environ.get("DISPLAY"):
            from pyvirtualdisplay import Display
            display = Display(visible=False, size=(1600, 1000))
            display.start()

        try:
            # Fix (analisis de "Ir a SUNAT" lento): timeout de espera de
            # cupo mas corto que el default (240s) -- este endpoint
            # responde a un usuario mirando una pestana en blanco en ese
            # momento, no a un job de fondo. Mejor fallar rapido con un
            # mensaje claro (y sugerir el boton manual) que dejarlo
            # colgado hasta 4 minutos.
            token_slot = adquirir_slot_global(espera_maxima_seg=45)
        except LimiteExcedido as e:
            if display is not None:
                display.stop()
            return HTMLResponse(
                _pagina_error_ingreso_directo(
                    f"{e} Entra a SUNAT de la forma normal (boton 'Ir -- Op. en Linea') mientras tanto."
                ),
                status_code=503,
            )
        try:
            from adapter import preparar_ingreso_directo
            resultado = preparar_ingreso_directo(ruc=empresa.ruc)
        finally:
            liberar_slot_global(token_slot)
            if display is not None:
                display.stop()

        if not resultado["ok"]:
            logger.error(f"Ingreso directo fallo para {empresa.ruc}: {resultado['error']}")
            return HTMLResponse(
                _pagina_error_ingreso_directo(
                    f"No se pudo preparar el ingreso directo: {resultado['error']}. "
                    "Intenta de nuevo, o entra a SUNAT de la forma normal (boton 'Ir -- Op. en Linea')."
                ),
                status_code=502,
            )

    html_respuesta = _pagina_autoenvio_sunat(
        accion_url=resultado["accion_url"],
        ruc=empresa.ruc,
        usuario_sol=credencial.usuario_sol,
        clave_sol=clave_en_claro,
        state=resultado.get("state"),
        original_url=resultado.get("original_url"),
        lang=resultado.get("lang") or "es-PE",
    )
    return HTMLResponse(html_respuesta)


@router.get("/{empresa_id}/ingreso-directo-declaraciones", response_class=HTMLResponse)
def ingreso_directo_declaraciones(empresa_id: str, token: str, db: Session = Depends(get_db)):
    """
    Igual mecanismo que GET /{empresa_id}/ingreso-directo (ver el
    docstring de esa funcion para el detalle completo de por que es
    seguro -- la clave SOL nunca pasa por este servidor hacia SUNAT, solo
    viaja una vez hacia el navegador del usuario), pero aterriza en "Mis
    Declaraciones y Pagos" en vez del Menu SOL clasico -- usa
    preparar_ingreso_directo_declaraciones() en vez de
    preparar_ingreso_directo().

    Fix (analisis 16/10, reportado como "Declaraciones y Pagos tarda mucho
    mas que Ir a SUNAT"): antes este endpoint NO usaba el cache
    "pre-calentado" a proposito ("es un boton bastante menos usado"), asi
    que pagaba el costo completo de abrir Chrome (15-30s) en el 100% de
    los clics, mientras que el clasico podia ser casi instantaneo. Ahora
    usa el mismo mecanismo (app/ingreso_directo_cache.py, con su propia
    clave de cache -- son tickets distintos, no intercambiables).
    """
    payload = decodificar_token(token)
    if not payload or payload.get("scope") != "ingreso_directo_declaraciones" or payload.get("empresa_id") != empresa_id:
        return HTMLResponse(
            _pagina_error_ingreso_directo(
                "Este enlace no es valido o ya vencio (dura solo 2 minutos). "
                "Volve al tablero e intenta de nuevo."
            ),
            status_code=400,
        )

    empresa = (
        db.query(Empresa)
        .filter(Empresa.id == empresa_id, Empresa.tenant_id == payload.get("tenant_id"))
        .first()
    )
    if not empresa:
        return HTMLResponse(_pagina_error_ingreso_directo("Empresa no encontrada."), status_code=404)

    credencial = db.query(CredencialSol).filter(CredencialSol.empresa_id == empresa.id).first()
    if not credencial:
        return HTMLResponse(
            _pagina_error_ingreso_directo("Esta empresa no tiene credenciales SOL guardadas."),
            status_code=400,
        )

    clave_en_claro = descifrar_clave_sol(credencial.clave_cifrada, credencial.dek_cifrada)

    from app.ingreso_directo_cache import obtener_ticket_fresco
    resultado = obtener_ticket_fresco(tipo="declaraciones")

    if resultado is not None:
        logger.info(f"Ingreso a Declaraciones y Pagos para {empresa.ruc}: usando ticket pre-calentado (sin abrir Selenium).")
        from app.ingreso_directo_cache import prewarm_ingreso_directo_job
        cola_consultas.enqueue(prewarm_ingreso_directo_job, "declaraciones", job_timeout="2m")
    else:
        display = None
        if not os.environ.get("DISPLAY"):
            from pyvirtualdisplay import Display
            display = Display(visible=False, size=(1600, 1000))
            display.start()

        try:
            token_slot = adquirir_slot_global(espera_maxima_seg=45)
        except LimiteExcedido as e:
            if display is not None:
                display.stop()
            return HTMLResponse(
                _pagina_error_ingreso_directo(
                    f"{e} Entra a SUNAT de la forma normal mientras tanto."
                ),
                status_code=503,
            )
        try:
            from adapter import preparar_ingreso_directo_declaraciones
            resultado = preparar_ingreso_directo_declaraciones(ruc=empresa.ruc)
        finally:
            liberar_slot_global(token_slot)
            if display is not None:
                display.stop()

        if not resultado["ok"]:
            logger.error(f"Ingreso directo a Declaraciones y Pagos fallo para {empresa.ruc}: {resultado['error']}")
            return HTMLResponse(
                _pagina_error_ingreso_directo(
                    f"No se pudo preparar el ingreso a Declaraciones y Pagos: {resultado['error']}. "
                    "Intenta de nuevo, o entra a SUNAT de la forma normal."
                ),
                status_code=502,
            )

    html_respuesta = _pagina_autoenvio_sunat(
        accion_url=resultado["accion_url"],
        ruc=empresa.ruc,
        usuario_sol=credencial.usuario_sol,
        clave_sol=clave_en_claro,
        state=resultado.get("state"),
        original_url=resultado.get("original_url"),
        lang=resultado.get("lang") or "es-PE",
    )
    return HTMLResponse(html_respuesta)


@router.get("/{empresa_id}/ingreso-directo-renta-anual", response_class=HTMLResponse)
def ingreso_directo_renta_anual(empresa_id: str, token: str, db: Session = Depends(get_db)):
    """
    Igual mecanismo que GET /{empresa_id}/ingreso-directo (ver docstring
    de esa funcion), pero aterriza en "DJ Anual" -- Declaracion Jurada
    Anual de Renta (e-renta.sunat.gob.pe, Formulario 710/709) en vez del
    Menu SOL clasico -- usa preparar_ingreso_directo_renta_anual().

    Confirmado con un diagnostico real (17/10/2026) que es el mismo
    mecanismo de login (oauth2/j_security_check) que "Ir a SUNAT" y
    "Declaraciones y Pagos", solo que apunta a un dominio y originalUrl
    distintos.
    """
    payload = decodificar_token(token)
    if not payload or payload.get("scope") != "ingreso_directo_renta_anual" or payload.get("empresa_id") != empresa_id:
        return HTMLResponse(
            _pagina_error_ingreso_directo(
                "Este enlace no es valido o ya vencio (dura solo 2 minutos). "
                "Volve al tablero e intenta de nuevo."
            ),
            status_code=400,
        )

    empresa = (
        db.query(Empresa)
        .filter(Empresa.id == empresa_id, Empresa.tenant_id == payload.get("tenant_id"))
        .first()
    )
    if not empresa:
        return HTMLResponse(_pagina_error_ingreso_directo("Empresa no encontrada."), status_code=404)

    credencial = db.query(CredencialSol).filter(CredencialSol.empresa_id == empresa.id).first()
    if not credencial:
        return HTMLResponse(
            _pagina_error_ingreso_directo("Esta empresa no tiene credenciales SOL guardadas."),
            status_code=400,
        )

    clave_en_claro = descifrar_clave_sol(credencial.clave_cifrada, credencial.dek_cifrada)

    from app.ingreso_directo_cache import obtener_ticket_fresco
    resultado = obtener_ticket_fresco(tipo="renta_anual")

    if resultado is not None:
        logger.info(f"Ingreso a DJ Anual para {empresa.ruc}: usando ticket pre-calentado (sin abrir Selenium).")
        from app.ingreso_directo_cache import prewarm_ingreso_directo_job
        cola_consultas.enqueue(prewarm_ingreso_directo_job, "renta_anual", job_timeout="2m")
    else:
        display = None
        if not os.environ.get("DISPLAY"):
            from pyvirtualdisplay import Display
            display = Display(visible=False, size=(1600, 1000))
            display.start()

        try:
            token_slot = adquirir_slot_global(espera_maxima_seg=45)
        except LimiteExcedido as e:
            if display is not None:
                display.stop()
            return HTMLResponse(
                _pagina_error_ingreso_directo(
                    f"{e} Entra a SUNAT de la forma normal mientras tanto."
                ),
                status_code=503,
            )
        try:
            from adapter import preparar_ingreso_directo_renta_anual
            resultado = preparar_ingreso_directo_renta_anual(ruc=empresa.ruc)
        finally:
            liberar_slot_global(token_slot)
            if display is not None:
                display.stop()

        if not resultado["ok"]:
            logger.error(f"Ingreso directo a DJ Anual fallo para {empresa.ruc}: {resultado['error']}")
            return HTMLResponse(
                _pagina_error_ingreso_directo(
                    f"No se pudo preparar el ingreso a DJ Anual: {resultado['error']}. "
                    "Intenta de nuevo, o entra a SUNAT de la forma normal."
                ),
                status_code=502,
            )

    html_respuesta = _pagina_autoenvio_sunat(
        accion_url=resultado["accion_url"],
        ruc=empresa.ruc,
        usuario_sol=credencial.usuario_sol,
        clave_sol=clave_en_claro,
        state=resultado.get("state"),
        original_url=resultado.get("original_url"),
        lang=resultado.get("lang") or "es-PE",
    )
    return HTMLResponse(html_respuesta)


# REMYPE (Registro Nacional de la Micro y Pequena Empresa, MTPE). Entra con la
# Clave SOL por el login OAuth de SUNAT con el client id del MTPE; client id,
# originalUrl y state son fijos (los del enlace "Ingresar con Clave SOL" del
# REMYPE), asi que no hace falta abrir Chrome para descubrirlos. Verificado el
# 01/12/2026: mismo formulario j_security_check y mismos campos. El autoenvio
# corre en el navegador del usuario: el MTPE no responde a conexiones desde el
# servidor (fuera del Peru), pero si al navegador del usuario.
ACCION_LOGIN_REMYPE = (
    "https://api-seguridad.sunat.gob.pe/v1/clientessol/7a486091-6d67-4b47-a215-40f9a9490139/oauth2/j_security_check"
)
ORIGINAL_URL_REMYPE = "https://apps.trabajo.gob.pe/si.remype/index.jsp"
STATE_REMYPE = "m1ntr4"


@router.post("/{empresa_id}/ingreso-directo-remype/token")
def crear_token_para_ingreso_directo_remype(
    empresa_id: str,
    usuario: Usuario = Depends(get_usuario_actual),
    db: Session = Depends(get_db),
):
    """Igual que crear_token_para_ingreso_directo, para el boton "REMYPE" (scope ingreso_directo_remype)."""
    empresa = obtener_empresa_visible(empresa_id, usuario, db)

    tiene_credencial = db.query(CredencialSol.id).filter(CredencialSol.empresa_id == empresa.id).first()
    if not tiene_credencial:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Esta empresa no tiene credenciales SOL guardadas")

    token = crear_token_ingreso_directo(usuario.id, usuario.tenant_id, empresa.id, scope="ingreso_directo_remype")
    return {"token": token}


@router.get("/{empresa_id}/ingreso-directo-remype", response_class=HTMLResponse)
def ingreso_directo_remype(empresa_id: str, token: str, db: Session = Depends(get_db)):
    """
    Abre el REMYPE ya logueado con la Clave SOL de la empresa (ahi esta
    "Imprimir Acreditacion"). Mismo autoenvio que los demas ingresos directos,
    pero sin Selenium: los datos del login del REMYPE son fijos.
    """
    payload = decodificar_token(token)
    if not payload or payload.get("scope") != "ingreso_directo_remype" or payload.get("empresa_id") != empresa_id:
        return HTMLResponse(
            _pagina_error_ingreso_directo(
                "Este enlace no es valido o ya vencio (dura solo 2 minutos). "
                "Volve al tablero e intenta de nuevo."
            ),
            status_code=400,
        )

    empresa = (
        db.query(Empresa)
        .filter(Empresa.id == empresa_id, Empresa.tenant_id == payload.get("tenant_id"))
        .first()
    )
    if not empresa:
        return HTMLResponse(_pagina_error_ingreso_directo("Empresa no encontrada."), status_code=404)

    credencial = db.query(CredencialSol).filter(CredencialSol.empresa_id == empresa.id).first()
    if not credencial:
        return HTMLResponse(
            _pagina_error_ingreso_directo("Esta empresa no tiene credenciales SOL guardadas."),
            status_code=400,
        )

    return HTMLResponse(
        _pagina_autoenvio_sunat(
            accion_url=ACCION_LOGIN_REMYPE,
            ruc=empresa.ruc,
            usuario_sol=credencial.usuario_sol,
            clave_sol=descifrar_clave_sol(credencial.clave_cifrada, credencial.dek_cifrada),
            state=STATE_REMYPE,
            original_url=ORIGINAL_URL_REMYPE,
            lang="es-PE",
            mensaje="Entrando al REMYPE...",
        )
    )


def _pagina_autoenvio_sunat(
    accion_url: str, ruc: str, usuario_sol: str, clave_sol: str, state, original_url, lang: str,
    mensaje: str = "Entrando a SUNAT...",
) -> str:
    """
    Arma el HTML minimo con el formulario oculto que replica exactamente
    lo que hace el boton "Iniciar sesion" del login real de SUNAT --
    mismos nombres de campo (tipo, custom_ruc, j_username, j_password,
    state, originalUrl, lang), confirmados leyendo el codigo fuente real
    de esa pantalla. Se autoenvia con un <script> apenas carga, asi que el
    usuario no ve ni toca nada -- todos los valores se escapan con
    html.escape() antes de insertarlos, para que ningun caracter especial
    en la clave (comillas, < , etc.) pueda romper el HTML.
    """

    def esc(valor) -> str:
        return html.escape(valor or "", quote=True)

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<title>{esc(mensaje)}</title>
<style>
  body {{ font-family: sans-serif; display: flex; align-items: center; justify-content: center;
          height: 100vh; margin: 0; background: #f4f7f6; color: #1e293b; }}
</style>
</head>
<body>
  <p>{esc(mensaje)}</p>
  <form id="loginDirecto" action="{esc(accion_url)}" method="POST">
    <input type="hidden" name="tipo" value="2">
    <input type="hidden" name="dni" value="">
    <input type="hidden" name="custom_ruc" value="{esc(ruc)}">
    <input type="hidden" name="j_username" value="{esc(usuario_sol)}">
    <input type="hidden" name="j_password" value="{esc(clave_sol)}">
    <input type="hidden" name="captcha" value="">
    <input type="hidden" name="originalUrl" value="{esc(original_url)}">
    <input type="hidden" name="lang" value="{esc(lang)}">
    <input type="hidden" name="state" value="{esc(state)}">
  </form>
  <script>document.getElementById("loginDirecto").submit();</script>
</body>
</html>"""


def _pagina_error_ingreso_directo(mensaje: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="es">
<head><meta charset="utf-8"><title>No se pudo entrar a SUNAT</title>
<style>
  body {{ font-family: sans-serif; display: flex; align-items: center; justify-content: center;
          height: 100vh; margin: 0; background: #fef2f2; color: #7f1d1d; }}
  .msg {{ max-width: 420px; text-align: center; padding: 24px; }}
</style>
</head>
<body>
  <div class="msg">
    <h2>No se pudo entrar a SUNAT</h2>
    <p>{html.escape(mensaje)}</p>
  </div>
</body>
</html>"""
