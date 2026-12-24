"""Schemas Pydantic -- validacion de entrada/salida de la API."""
from datetime import date, datetime
from pydantic import BaseModel, EmailStr, Field, field_validator


class RegistroRequest(BaseModel):
    nombre_tenant: str = Field(..., min_length=2, max_length=200)
    email: EmailStr
    password: str = Field(..., min_length=8)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UsuarioResponse(BaseModel):
    id: str
    email: EmailStr
    rol: str
    tenant_id: str
    email_verificado: bool = True
    es_staff_plataforma: bool = False
    forma_notificacion: str = "correo"
    celular: str | None = None
    pais_celular: str | None = None
    nombre: str | None = None
    apellidos: str | None = None
    tiene_pin: bool = False
    puede_ver_clave_sol: bool = False  # admin, o miembro con el permiso (Mi equipo)

    class Config:
        from_attributes = True


class EstudioResponse(BaseModel):
    """Un estudio (equipo) al que pertenece la cuenta, para el selector del menu."""
    tenant_id: str
    nombre: str
    rol: str
    actual: bool


class CambiarEstudioRequest(BaseModel):
    tenant_id: str


class MiembroEquipoResponse(BaseModel):
    usuario_id: str
    email: str
    nombre: str | None = None
    apellidos: str | None = None
    rol: str
    es_yo: bool
    ultimo_login: datetime | None = None
    miembro_desde: datetime
    empresa_ids: list[str] = []
    otros_estudios: int = 0  # en cuantos estudios mas trabaja esta persona
    responsable_ids: list[str] = []  # de su cartera, las que tiene como responsable
    puede_ver_clave_sol: bool = False  # admin siempre; miembro si se lo dio un admin


class CambiarRolMiembroRequest(BaseModel):
    rol: str


class PermisoClaveSolRequest(BaseModel):
    puede: bool


class CarteraMiembroRequest(BaseModel):
    empresa_ids: list[str] = Field(default_factory=list, max_length=2000)


class QuitarMiembroRequest(BaseModel):
    # A quien pasan las empresas que tenia asignadas; None = quedan sin asignar.
    pasar_a_usuario_id: str | None = None


class ActualizarPerfilRequest(BaseModel):
    """
    Punto 2 (menu de cuenta): cada usuario edita su PROPIO perfil, nunca el
    de otro. Todos los campos opcionales (actualizacion parcial, mismo
    patron que ConfiguracionSistemaUpdate en /admin/configuracion) porque
    las pestanas Perfil y Notificaciones del modal mandan cada una solo SUS
    campos -- sin esto, guardar la preferencia de notificacion pisaria el
    nombre/apellidos con lo que tuviera cargado ese formulario en ese momento.
    """

    nombre: str | None = Field(None, max_length=100)
    apellidos: str | None = Field(None, max_length=100)
    forma_notificacion: str | None = Field(None, pattern=r"^(correo|whatsapp)$")
    celular: str | None = Field(None, max_length=20)
    pais_celular: str | None = Field(None, max_length=5)


class CambiarPasswordRequest(BaseModel):
    password_actual: str
    password_nuevo: str = Field(..., min_length=8)


class CambiarPasswordResponse(BaseModel):
    actualizado: bool = True


class EmpresaCreate(BaseModel):
    ruc: str = Field(..., min_length=11, max_length=11, pattern=r"^\d{11}$")
    razon_social: str = Field(..., min_length=1, max_length=255)
    usuario_sol: str = Field(..., min_length=1, max_length=100)
    clave_sol: str = Field(..., min_length=1, max_length=200)
    # A pedido: elegir de entrada que obligaciones recurrentes le
    # corresponden a esta empresa, en vez de tener que configurarlas
    # despues a mano en una pantalla aparte -- ver
    # app.routers.empresas._crear_obligaciones_por_defecto. IGV-Renta
    # viene marcado por defecto (le corresponde a casi todas las
    # empresas activas); PLAME y SBS no (no todas tienen trabajadores en
    # planilla o reportan a la SBS).
    obligacion_igv_renta: bool = True
    obligacion_plame: bool = False
    obligacion_sbs: bool = False
    # Fase 2: dos obligaciones mas con periodicidad no-mensual, a modo de
    # ejemplo concreto de "recurrencia flexible" (ver
    # app.routers.empresas._crear_obligaciones_por_defecto). No todas las
    # empresas las tienen, asi que ambas vienen sin marcar por defecto.
    obligacion_cts: bool = False
    obligacion_itan: bool = False
    # Fase 4: cronograma de Atraso de Registros Electronicos (SIRE, ver
    # app.cronograma_sire) -- no todas las empresas estan obligadas
    # todavia (SUNAT lo viene incorporando por tandas), asi que viene sin
    # marcar por defecto igual que PLAME/SBS/CTS/ITAN.
    obligacion_sire: bool = False


class UltimoMensajeResumen(BaseModel):
    id: str
    asunto: str
    tipo: str | None
    tiene_documento: bool
    fecha_publicacion: datetime


class EmpresaResponse(BaseModel):
    id: str
    ruc: str
    razon_social: str
    activo: bool
    creado_en: datetime
    ultima_consulta_en: datetime | None
    pendientes: int = 0
    total_mensajes: int = 0
    total_consultas: int = 0
    mensajes_hoy: int = 0
    # Severidad del PEOR mensaje sin leer / llegado hoy (ver
    # clasificacion.tipo_mas_severo) -- None si no hay nada pendiente/hoy.
    # Permite que la tarjeta de la lista de empresas coloree el contador de
    # "pendientes"/"hoy" segun si lo que falta leer es, por ejemplo, una
    # Orden de Pago (critico) o solo un mensaje informativo ("Otros"), sin
    # tener que entrar al detalle de la empresa para saberlo.
    tipo_pendiente_mas_severo: str | None = None
    tipo_hoy_mas_severo: str | None = None
    ultimo_mensaje: UltimoMensajeResumen | None = None
    condicion_domicilio: str | None = None
    estado_contribuyente: str | None = None
    fecha_inicio_actividades: date | None = None
    ficha_ruc_generada_en: datetime | None = None
    ficha_ruc_qr_generada_en: datetime | None = None
    # Fase 3: si esta empresa es la "cuenta controlada" usada por el
    # chequeo canario (ver app.scheduler_job.ejecutar_chequeo_canario).
    es_canario: bool = False
    # Modulo de cronograma SUNAT: si usa la fecha extendida de "Buenos
    # Contribuyentes y UESP" en vez del cronograma general por ultimo
    # digito de RUC (ver app.cronograma_sunat.grupo_para_empresa).
    es_buen_contribuyente: bool = False
    # Responsable de la empresa (None = sin responsable) y todas las personas
    # que la llevan en su cartera, responsable primero (ver app/cartera.py).
    asignado_a_usuario_id: str | None = None
    llevan_usuario_ids: list[str] = []
    # Debe presentar la PLAME (ver app/plame.py): muestra el boton para copiar su clave SOL.
    obligada_plame: bool = False

    class Config:
        from_attributes = True


class EmpresaPersonasRequest(BaseModel):
    """Quienes llevan la empresa (cartera compartida); reemplaza la lista entera."""
    usuario_ids: list[str] = Field(default_factory=list, max_length=200)


class EmpresaUpdate(BaseModel):
    activo: bool
    # Opcionales -- si no se mandan, no se tocan (permite que el toggle de
    # "activo" siga funcionando exactamente igual que antes).
    es_canario: bool | None = None
    es_buen_contribuyente: bool | None = None
    # Responsable. None es un valor VALIDO aca ("sin responsable") -- el
    # handler en routers/empresas.py distingue "no vino en el request" de
    # "vino como null" via model_fields_set, no con este default. Quien era
    # responsable sigue llevando la empresa.
    asignado_a_usuario_id: str | None = None


class EmpresaCredencialesUpdate(BaseModel):
    """Cambiar el usuario/clave SOL guardados de una empresa -- endpoint
    separado de EmpresaUpdate a proposito, mismo criterio que credenciales_sol
    es su propia tabla (aislamiento de lo sensible)."""
    usuario_sol: str = Field(..., min_length=1, max_length=100)
    clave_sol: str = Field(..., min_length=1, max_length=200)


class JobResponse(BaseModel):
    id: str
    empresa_id: str
    estado: str
    etapa: str | None = None
    creado_en: datetime
    iniciado_en: datetime | None
    finalizado_en: datetime | None
    mensajes_nuevos: int
    error: str | None

    class Config:
        from_attributes = True


class FichaRucJobResponse(BaseModel):
    id: str
    empresa_id: str
    estado: str
    etapa: str | None = None
    con_qr: bool
    creado_en: datetime
    iniciado_en: datetime | None
    finalizado_en: datetime | None
    error: str | None

    class Config:
        from_attributes = True


class LimiteDiarioResponse(BaseModel):
    usados_hoy: int
    limite: int


class ReporteTributarioCreate(BaseModel):
    correo_destino: EmailStr


class ConsultaSireJobResponse(BaseModel):
    id: str
    empresa_id: str
    estado: str
    etapa: str | None = None
    periodos_actualizados: int
    creado_en: datetime
    iniciado_en: datetime | None
    finalizado_en: datetime | None
    error: str | None

    class Config:
        from_attributes = True


class SireEstadoLibro(BaseModel):
    cod_estado: str
    des_estado: str
    presentado: bool


class SirePeriodoItem(BaseModel):
    periodo: str
    rvie: SireEstadoLibro | None = None
    rce: SireEstadoLibro | None = None
    # Fecha maxima del cronograma de Atraso de Registros Electronicos para el
    # grupo de esta empresa -- separa "pendiente (en plazo)" de "vencido".
    vence_el: datetime | None = None


class CumplimientoSireFila(BaseModel):
    empresa_id: str
    ruc: str
    razon_social: str
    periodos: list[SirePeriodoItem]
    actualizado_en: datetime | None
    consulta_en_curso: bool
    ultimo_error: str | None = None


class CumplimientoSireResponse(BaseModel):
    anio: int
    anios_disponibles: list[int]
    filas: list[CumplimientoSireFila]


class ConsultaDeudasJobResponse(BaseModel):
    id: str
    empresa_id: str
    estado: str
    etapa: str | None = None
    valores_vigentes: int
    valores_nuevos: int
    creado_en: datetime
    iniciado_en: datetime | None
    finalizado_en: datetime | None
    error: str | None

    class Config:
        from_attributes = True


class EventoValorDeuda(BaseModel):
    fecha: datetime
    evento: str  # nuevo | cambio_etapa | cambio_saldo | ya_no_aparece | reaparecio
    detalle: str = ""


class ValorDeudaItem(BaseModel):
    num_valor: str
    tipo: str
    tipo_descripcion: str
    periodo: str
    cod_tributo: str
    tributo: str
    fecha_emision: date | None
    fecha_notificacion: date | None
    estado: str
    etapa: str
    etapa_alterna: str
    en_cobranza_coactiva: bool
    num_expediente_coactivo: str | None
    monto_tributo: float
    tributo_pendiente: float
    interes: float
    saldo_total: float
    saldo_exigible: float
    vigente: bool
    detectado_en: datetime
    visto_en: datetime
    ya_no_aparece_desde: datetime | None
    historial: list[EventoValorDeuda]
    # Estado de la REC de su expediente coactivo, si SUNAT la lista (Activo, Suspension temporal...).
    rec_estado: str | None = None

    class Config:
        from_attributes = True


class EmbargoItem(BaseModel):
    rc_embargo: str
    ruc_tercero: str
    nombre_tercero: str
    fecha_registro: date | None
    fecha_notificacion: date | None
    estado: str
    monto_embargado: float
    monto_entregado: float
    monto_pendiente: float
    rc_levantamiento: str | None
    fecha_levantamiento: date | None
    imposibilidad: str
    detectado_en: datetime

    class Config:
        from_attributes = True


class RecItem(BaseModel):
    num_rec: str
    dependencia: str
    estado: str
    fecha_emision: date | None
    fecha_notificacion: date | None

    class Config:
        from_attributes = True


class CumplimientoDeudasFila(BaseModel):
    empresa_id: str
    ruc: str
    razon_social: str
    valores: list[ValorDeudaItem]
    embargos: list[EmbargoItem] = []
    recs: list[RecItem] = []
    actualizado_en: datetime | None  # ultima lectura completa a SUNAT
    consulta_en_curso: bool
    ultimo_error: str | None = None


class CumplimientoDeudasResponse(BaseModel):
    filas: list[CumplimientoDeudasFila]


class RxhResumenPeriodo(BaseModel):
    cantidad: int
    renta_bruta: float
    retencion: float


class ReciboHonorarioItem(BaseModel):
    periodo: str
    fecha_emision: date | None
    tipo: str
    numero: str
    estado: str
    doc_emisor: str
    nombre_emisor: str
    moneda: str
    renta_bruta: float
    retencion: float
    renta_neta: float
    pendiente_pago: float

    class Config:
        from_attributes = True


class ConsultaRxhRequest(BaseModel):
    periodo: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}$")


class ConsultaRxhJobResponse(BaseModel):
    id: str
    empresa_id: str
    periodo: str
    estado: str
    etapa: str | None = None
    recibos_leidos: int
    creado_en: datetime
    finalizado_en: datetime | None
    error: str | None

    class Config:
        from_attributes = True


class ConsultaDeclaracionesJobResponse(BaseModel):
    id: str
    empresa_id: str
    estado: str
    etapa: str | None = None
    formularios_leidos: int
    creado_en: datetime
    iniciado_en: datetime | None
    finalizado_en: datetime | None
    error: str | None

    class Config:
        from_attributes = True


class ConsultaDetraccionesRequest(BaseModel):
    # O un rango de fechas de pago, o un periodo tributario ("YYYY-MM").
    fecha_desde: date | None = None
    fecha_hasta: date | None = None
    periodo: str | None = None
    tipos_cuenta: list[str] = ["1"]
    tipos_pago: list[str] = ["pagosIndividuales"]


class ConsultaDetraccionesJobResponse(BaseModel):
    id: str
    empresa_id: str
    estado: str
    etapa: str | None = None
    fecha_desde: date | None
    fecha_hasta: date | None
    periodo: str | None
    tipos_cuenta: str
    tipos_pago: str
    modo: str = "manual"
    depositos_leidos: int
    creado_en: datetime
    iniciado_en: datetime | None
    finalizado_en: datetime | None
    error: str | None

    class Config:
        from_attributes = True


class DetraccionItem(BaseModel):
    num_constancia: str
    tipo_cuenta: str
    num_cuenta: str
    fecha_pago: date | None
    periodo: str
    tipo_comprobante: str
    serie: str
    numero: str
    ruc_proveedor: str
    proveedor: str
    tipo_doc_adquiriente: str
    doc_adquiriente: str
    adquiriente: str
    tipo_operacion: str
    tipo_bien: str
    monto: float
    num_pago: str
    origen: str
    tipo_pago: str

    class Config:
        from_attributes = True


class DetraccionCoberturaItem(BaseModel):
    desde: date
    hasta: date
    carga_completa: bool

    class Config:
        from_attributes = True


class DetraccionesEmpresaResponse(BaseModel):
    empresa_id: str
    ruc: str
    razon_social: str
    depositos: list[DetraccionItem]
    # Hasta donde esta completo el historial guardado (None: todavia no empieza la carga).
    cobertura: DetraccionCoberturaItem | None = None
    # La busqueda en curso (pendiente/en progreso) o, si no hay, la ultima terminada.
    busqueda: ConsultaDetraccionesJobResponse | None


class DeclaracionItem(BaseModel):
    formulario: str
    num_orden: str
    descripcion: str
    fecha_presentacion: date | None
    banco: str
    cod_tributo: str
    importe_pagado: float

    class Config:
        from_attributes = True


class DeclaracionPeriodoItem(BaseModel):
    periodo: str
    # Vencimiento del cronograma mensual para el grupo de la empresa (solo
    # hay cronograma cargado del anio en curso): separa "pendiente" de "omiso".
    vence_el: datetime | None = None
    formularios: list[DeclaracionItem]


class CumplimientoDeclaracionesFila(BaseModel):
    empresa_id: str
    ruc: str
    razon_social: str
    periodos: list[DeclaracionPeriodoItem]
    # Por formulario controlado ("0621", "0601"): desde que periodo se espera
    # que lo presente ("YYYY-MM"), "0000-00" si se espera siempre (obligacion
    # activa sin historial), o None si no le aplica.
    obligado_desde: dict[str, str | None]
    # Formularios que el usuario marco como "no esta obligada" (obligacion
    # apagada a mano): no se controlan aunque SUNAT tenga historial.
    formularios_no_controlados: list[str] = []
    actualizado_en: datetime | None
    consulta_en_curso: bool
    # Recibos por honorarios vigentes que la empresa recibio, por periodo del
    # anio (obligan a la PLAME, ver app/plame.py).
    rxh: dict[str, RxhResumenPeriodo] = {}
    ultimo_error: str | None = None


class ControlFormularioRequest(BaseModel):
    formulario: str
    controlar: bool


class CumplimientoDeclaracionesResponse(BaseModel):
    anio: int
    anios_disponibles: list[int]
    ultimo_periodo_consultable: str  # "YYYY-MM": los meses posteriores todavia no se pueden declarar
    filas: list[CumplimientoDeclaracionesFila]


class ValorNuevoItem(BaseModel):
    """Lo que muestra la ventana emergente de "valores nuevos" por cada deuda."""
    id: str
    num_valor: str
    tipo_descripcion: str
    periodo: str
    tributo: str
    fecha_notificacion: date | None
    etapa: str
    en_cobranza_coactiva: bool
    saldo_total: float
    detectado_en: datetime
    reaparecio: bool = False

    class Config:
        from_attributes = True


class ValoresNuevosGrupo(BaseModel):
    empresa_id: str
    ruc: str
    razon_social: str
    valores: list[ValorNuevoItem]


class MarcarValoresVistosRequest(BaseModel):
    valor_ids: list[str] = Field(..., min_length=1)


class ReporteTributarioJobResponse(BaseModel):
    id: str
    empresa_id: str
    estado: str
    etapa: str | None = None
    correo_destino: str
    creado_en: datetime
    iniciado_en: datetime | None
    finalizado_en: datetime | None
    error: str | None

    class Config:
        from_attributes = True


class MensajeBuzonResponse(BaseModel):
    id: str
    fecha_publicacion: datetime
    asunto: str
    tipo: str | None
    leido: bool
    descubierto_en: datetime
    tiene_documento: bool = False
    # "notificaciones" (Buzon Notificaciones, con PDF via tiene_documento) o
    # "mensajes" (Buzon Mensajes, sin PDF -- el contenido completo esta en
    # contenido_texto). Ver docstring de MensajeBuzon en models.py.
    origen: str = "notificaciones"
    contenido_texto: str | None = None

    class Config:
        from_attributes = True


class MensajeUpdate(BaseModel):
    leido: bool


class MarcarLeidosResponse(BaseModel):
    actualizados: int


class MensajeNotificacionItem(BaseModel):
    id: str
    asunto: str
    fecha_publicacion: datetime
    # Para que el popup pueda distinguir visualmente una Orden de Pago de
    # un mensaje informativo (ver lib/tiposMensaje.js) -- antes se perdia
    # esta distincion justo en el unico lugar que se llama "Notificaciones".
    tipo: str | None = None


class NotificacionEmpresaGrupo(BaseModel):
    empresa_id: str
    ruc: str
    razon_social: str
    mensajes: list[MensajeNotificacionItem]


class MarcarVistasRequest(BaseModel):
    mensaje_ids: list[str] = Field(..., min_length=1)


class MarcarVistasResponse(BaseModel):
    actualizados: int


class EmpresaPendienteResumen(BaseModel):
    id: str
    ruc: str
    razon_social: str
    pendientes: int


class ActividadRecienteItem(BaseModel):
    empresa_id: str
    empresa_ruc: str
    empresa_razon_social: str
    estado: str
    mensajes_nuevos: int
    finalizado_en: datetime | None
    error: str | None
    compartida: bool = False  # copiada de la misma empresa en otro estudio (app/datos_por_ruc.py)


class CambioDomicilioItem(BaseModel):
    empresa_id: str
    empresa_ruc: str
    empresa_razon_social: str
    condicion_anterior: str | None
    condicion_actual: str
    actualizada_en: datetime


class CambioEstadoContribuyenteItem(BaseModel):
    empresa_id: str
    empresa_ruc: str
    empresa_razon_social: str
    estado_anterior: str | None
    estado_actual: str
    actualizada_en: datetime


class VencimientoAgendaItem(BaseModel):
    """Un vencimiento de declaracion mensual (IGV-Renta/PLAME) que le toca a
    una empresa, segun el cronograma oficial de SUNAT y su ultimo digito de
    RUC (o su fecha extendida si es Buen Contribuyente/UESP)."""
    empresa_id: str
    empresa_ruc: str
    empresa_razon_social: str
    periodo_tributario: str
    grupo: str
    fecha_vencimiento: datetime


class ProximoVencimientoItem(VencimientoAgendaItem):
    dias_restantes: int


class DashboardResumen(BaseModel):
    empresas_activas: int
    empresas_totales: int
    pendientes_totales: int
    mensajes_hoy_totales: int = 0
    empresas_con_novedades_hoy: int = 0
    empresas_con_pendientes: list[EmpresaPendienteResumen]
    actividad_reciente: list[ActividadRecienteItem]
    cambios_domicilio_recientes: list[CambioDomicilioItem] = []
    cambios_estado_contribuyente_recientes: list[CambioEstadoContribuyenteItem] = []
    # Modulo de cronograma SUNAT: proximos vencimientos de declaracion
    # mensual (IGV-Renta/PLAME) dentro de los proximos dias -- ver
    # app.cronograma_sunat.proximos_vencimientos_por_tenant.
    proximos_vencimientos: list[ProximoVencimientoItem] = []
    # Modulo de Tareas/Agenda: tareas pendientes cuya fecha de vencimiento
    # ya paso, de CUALQUIER periodo (no solo el mes actual) -- ver
    # routers.dashboard.resumen.
    tareas_vencidas: int = 0


class EmpresaEnProgresoItem(BaseModel):
    """A pedido: que empresa(s) puntual(es) esta consultando el worker AHORA MISMO, no solo el conteo agregado."""
    empresa_id: str
    empresa_ruc: str
    empresa_razon_social: str
    etapa: str | None = None


class EmpresaConErrorItem(BaseModel):
    """A pedido: el boton "Consultar todas" solo mostraba el CONTEO de errores
    mientras la tanda estaba en curso, y ese detalle desaparecia por completo
    al terminar -- sin decir nunca cual empresa fallo ni por que."""
    empresa_id: str
    empresa_ruc: str
    empresa_razon_social: str
    error: str | None = None


class EstadoConsultasResponse(BaseModel):
    en_curso: bool
    total: int = 0
    completados: int = 0
    en_progreso: int = 0
    pendientes: int = 0
    con_error: int = 0
    # Suma de mensajes_nuevos de los jobs completados de esta tanda -- para
    # el resumen final ("se encontraron N mensajes nuevos en total").
    mensajes_nuevos_total: int = 0
    iniciado_en: datetime | None = None
    empresas_en_progreso: list[EmpresaEnProgresoItem] = []
    empresas_con_error: list[EmpresaConErrorItem] = []


class EmpresaImportadaItem(BaseModel):
    ruc: str
    razon_social: str
    resultado: str
    detalle: str | None = None


class ImportarEmpresasResponse(BaseModel):
    creadas: int
    ya_existian: int
    con_error: int
    detalle: list[EmpresaImportadaItem]


class SaludCanarioPorFlujo(BaseModel):
    """Fase 3: tasa de exito y duracion promedio del canario, desglosada
    por el tipo de pantalla post-login que mostro SUNAT (ver
    web_navigation._click_condicional) -- un cambio en esta distribucion a
    lo largo del tiempo es una senal temprana de que SUNAT esta
    modificando su portal."""
    flujo: str
    total: int
    exitosos: int
    tasa_exito: float
    duracion_prom_seg: float | None = None


class SaludCanarioResumen(BaseModel):
    tiene_empresa_canario: bool
    en_alerta: bool
    total_checks: int
    ultimo_check_en: datetime | None = None
    ultimo_resultado: bool | None = None
    por_flujo: list[SaludCanarioPorFlujo] = []


class SaludConsultasResumen(BaseModel):
    total: int
    exitosas: int
    fallidas: int
    tasa_exito: float | None = None
    duracion_prom_seg: float | None = None


class SaludResponse(BaseModel):
    """Fase 3 (semana 9): panel simple de salud -- pensado para enterarse
    de un cambio en el portal de SUNAT por este panel, no por el reclamo
    de un cliente."""
    periodo_horas: int
    canario: SaludCanarioResumen
    consultas: SaludConsultasResumen


class ErrorRecienteItem(BaseModel):
    tipo: str  # "canario" | "consulta"
    empresa_ruc: str | None = None
    empresa_razon_social: str | None = None
    ocurrido_en: datetime | None = None
    error: str | None = None


class CronogramaSincronizarResponse(BaseModel):
    anio: int
    periodos_procesados: int
    filas_guardadas: int


class AgendaMesResponse(BaseModel):
    anio: int
    mes: int
    vencimientos: list[VencimientoAgendaItem]


_PATRON_MESES_ACTIVOS = r"^(1[0-2]|[1-9])(,(1[0-2]|[1-9]))*$"


_PATRON_PRIORIDAD = r"^(baja|media|alta|urgente)$"


_PATRON_TIPO_OBLIGACION = r"^(igv_renta|planilla|afp|sbs|cts|itan|sire|otro)$"
_PATRON_REGLA_VENCIMIENTO = r"^(cronograma_sunat|cronograma_sire|dia_fijo_mes|dia_fijo_anual|manual)$"


class EmpresaObligacionCreate(BaseModel):
    tipo: str = Field(..., pattern=_PATRON_TIPO_OBLIGACION)
    nombre: str = Field(..., min_length=1, max_length=200)
    activa: bool = True
    regla_vencimiento: str = Field("manual", pattern=_PATRON_REGLA_VENCIMIENTO)
    dia_fijo: int | None = Field(None, ge=1, le=31)
    mes_fijo: int | None = Field(None, ge=1, le=12)
    meses_activos: str | None = Field(None, pattern=_PATRON_MESES_ACTIVOS)
    prioridad: str = Field("media", pattern=_PATRON_PRIORIDAD)


class EmpresaObligacionUpdate(BaseModel):
    nombre: str | None = Field(None, min_length=1, max_length=200)
    activa: bool | None = None
    regla_vencimiento: str | None = Field(None, pattern=_PATRON_REGLA_VENCIMIENTO)
    dia_fijo: int | None = Field(None, ge=1, le=31)
    mes_fijo: int | None = Field(None, ge=1, le=12)
    meses_activos: str | None = Field(None, pattern=_PATRON_MESES_ACTIVOS)
    prioridad: str | None = Field(None, pattern=_PATRON_PRIORIDAD)


class EmpresaObligacionResponse(BaseModel):
    id: str
    empresa_id: str
    tipo: str
    nombre: str
    activa: bool
    regla_vencimiento: str
    dia_fijo: int | None
    mes_fijo: int | None
    meses_activos: str | None
    prioridad: str
    creado_en: datetime

    class Config:
        from_attributes = True


class TareaObligacionResponse(BaseModel):
    id: str
    empresa_id: str
    empresa_ruc: str
    empresa_razon_social: str
    empresa_obligacion_id: str | None
    # De que mensaje del buzon nacio esta tarea, si nacio de una (None para
    # las del cronograma/obligaciones recurrentes o las sueltas a mano).
    mensaje_buzon_id: str | None = None
    # Cartera: quien sigue la empresa dueña de esta tarea -- se hereda de
    # Empresa.asignado_a_usuario_id, no se guarda por separado en la tarea
    # (asi que reasignar la empresa reasigna automaticamente sus tareas,
    # sin tener que tocarlas una por una).
    empresa_asignado_a_usuario_id: str | None = None
    titulo: str
    tipo: str
    periodo: str | None
    fecha_vencimiento: datetime | None
    fecha_vencimiento_original: datetime | None = None
    aplazada: bool = False
    estado: str
    prioridad: str
    proceso: str
    fecha_completado: datetime | None
    # Se completo sola porque SUNAT ya registra lo presentado (ver app.tareas.sincronizar_tareas_con_sunat).
    verificado_sunat_en: datetime | None = None
    observaciones: str | None
    creado_en: datetime


class TareaObligacionUpdate(BaseModel):
    estado: str | None = Field(None, pattern=r"^(pendiente|completado|no_aplica)$")
    prioridad: str | None = Field(None, pattern=r"^(baja|media|alta|urgente)$")
    fecha_vencimiento: datetime | None = None
    observaciones: str | None = Field(None, max_length=2000)


class TareaObligacionCreate(BaseModel):
    empresa_id: str
    titulo: str = Field(..., min_length=1, max_length=300)
    tipo: str = Field("otro", max_length=30)
    fecha_vencimiento: datetime | None = None
    prioridad: str = Field("media", pattern=r"^(baja|media|alta|urgente)$")
    observaciones: str | None = Field(None, max_length=2000)
    # Si se manda, la tarea queda vinculada a esa notificacion del buzon (ver
    # POST /empresas/{empresa_id}/mensajes/{mensaje_id}/... en el frontend --
    # el mensaje debe pertenecer a la MISMA empresa, se valida en el router).
    mensaje_buzon_id: str | None = None


class GenerarTareasResponse(BaseModel):
    periodo: str
    tareas_creadas: int
    obligaciones_sin_regla: int


class AvancePorTipo(BaseModel):
    """Un renglon del panel 'Avance de Cumplimiento' del Dashboard -- cuantas
    tareas de este tipo hay para el periodo pedido, cuantas ya se
    completaron y cuantas estan vencidas (pendientes con fecha ya
    pasada)."""
    tipo: str
    total: int
    completados: int
    vencidas: int = 0
    avance: float  # 0.0 a 100.0


class AvanceCumplimientoResponse(BaseModel):
    periodo: str
    por_tipo: list[AvancePorTipo]
    total: AvancePorTipo
    # True cuando el llamador no pidio un periodo especifico y el mes
    # calendario actual todavia no tenia tareas (ej. recien empieza
    # octubre y las tareas de IGV-Renta "periodo 2026-10" todavia no se
    # generan ni vencen hasta noviembre) -- en ese caso se muestra el
    # periodo mas reciente que SI tiene tareas en vez de un 0% enganoso.
    periodo_ajustado_automaticamente: bool = False


class DocumentoRecienteItem(BaseModel):
    """Fase 3.5: para la vista de "Documentos recientes" de Salud del
    sistema -- un vistazo rapido a los ultimos PDFs que el scraper bajo,
    de cualquier empresa del tenant, para verificar de un vistazo que la
    descarga de documentos sigue funcionando."""
    mensaje_id: str
    empresa_id: str
    empresa_ruc: str
    empresa_razon_social: str
    asunto: str
    tipo: str | None = None
    fecha_publicacion: datetime
    descubierto_en: datetime


class InvitacionCreate(BaseModel):
    email: EmailStr
    # "admin" ve todas las empresas del tenant; "miembro" ve solo las de
    # empresa_ids (ver acceso.py). Se valida en el router (no aca) contra
    # el set exacto {"admin", "miembro"} y contra las empresas reales del
    # tenant, mismo patron que el resto del proyecto (ver empresas.py).
    rol: str = "miembro"
    empresa_ids: list[str] = []


class InvitacionResponse(BaseModel):
    id: str
    email: str
    invitado_por_email: str
    rol: str
    empresa_ids: list[str] = []
    link: str
    creado_en: datetime
    expira_en: datetime
    usado_en: datetime | None
    cancelado_en: datetime | None


class InvitacionAceptarRequest(BaseModel):
    # Cuenta nueva: la contrasena que crea (minimo 8, se valida en el router).
    # Cuenta existente: su contrasena de siempre.
    password: str = Field(..., min_length=1, max_length=200)


class InvitacionInfoPublica(BaseModel):
    """Lo que ve la pantalla publica /invitacion/{token} ANTES de aceptar --
    a proposito no expone nada mas del tenant que su nombre."""
    valido: bool
    motivo_invalido: str | None = None
    tenant_nombre: str | None = None
    email: str | None = None
    # La persona ya tiene cuenta (en otro estudio): acepta con su contrasena de siempre.
    cuenta_existente: bool = False


# ---- Fase 5: verificacion de email + panel maestro ----


class VerificacionEmailResponse(BaseModel):
    """Respuesta de POST /auth/verificar-email/{token} -- pantalla publica, sin auth."""
    verificado: bool
    mensaje: str


class ReenviarVerificacionResponse(BaseModel):
    enviado: bool


class ConfiguracionSistemaResponse(BaseModel):
    limite_mensajes_por_consulta: int
    espaciado_seg_entre_consultas: int
    concurrencia_maxima: int
    segundos_entre_consultas_mismo_ruc: int
    chequeo1_hora: int
    chequeo1_minuto: int
    chequeo2_hora: int
    chequeo2_minuto: int
    actualizado_en: datetime

    class Config:
        from_attributes = True


class ConfiguracionSistemaUpdate(BaseModel):
    """Todos opcionales -- el panel maestro solo manda los campos que el usuario cambio."""
    limite_mensajes_por_consulta: int | None = Field(default=None, ge=1, le=200)
    espaciado_seg_entre_consultas: int | None = Field(default=None, ge=5, le=600)
    concurrencia_maxima: int | None = Field(default=None, ge=1, le=20)
    segundos_entre_consultas_mismo_ruc: int | None = Field(default=None, ge=5, le=3600)
    chequeo1_hora: int | None = Field(default=None, ge=0, le=23)
    chequeo1_minuto: int | None = Field(default=None, ge=0, le=59)
    chequeo2_hora: int | None = Field(default=None, ge=0, le=23)
    chequeo2_minuto: int | None = Field(default=None, ge=0, le=59)


# --- Liquidacion en vivo (Etapa 1: configuracion y acceso) ---

REGIMENES_LIQUIDACION = ("general", "mype", "especial", "agrario", "amazonia")


class LiquidacionEmpresaItem(BaseModel):
    empresa_id: str
    ruc: str
    razon_social: str
    responsable_id: str | None
    responsable_nombre: str | None
    activa: bool
    activa_en_sunat: bool = True  # False: de baja o suspendida en SUNAT ("Activar todas" la salta)
    estado: str  # no_activada | solo_sire | falta_responsable | falta_api | sin_probar | api_error | no_afiliada | lista
    # Datos por RUC (app/datos_por_ruc.py): otro estudio ya tiene la Liquidacion en vivo de esta
    # empresa (se puede activar directamente) / su SIRE se lee con la API de ese otro estudio.
    datos_en_otro_estudio: bool = False
    api_compartida: bool = False
    api_estado: str
    api_mensaje: str | None
    api_probado_en: datetime | None
    regimen: str | None
    regimen_origen: str | None
    regimen_sugerido: str | None
    sire_periodos: int | None


class LiquidacionListaResponse(BaseModel):
    incluidas: int
    activas: int
    es_admin: bool
    empresas: list[LiquidacionEmpresaItem]


class LiquidacionEventoItem(BaseModel):
    accion: str
    detalle: str | None
    usuario_nombre: str | None
    creado_en: datetime


class LiquidacionDetalleResponse(LiquidacionEmpresaItem):
    api_client_id: str | None  # enmascarado: solo los ultimos 4 caracteres
    puede_editar_api: bool
    puede_trabajar: bool = False  # admin o quien lleva la empresa (cartera compartida)
    es_admin: bool
    eventos: list[LiquidacionEventoItem]


class LiquidacionActivarRequest(BaseModel):
    activa: bool


class LiquidacionActivarTodasResponse(BaseModel):
    activadas: int
    ya_activas: int
    saltadas: int  # dadas de baja o suspendidas en SUNAT


class LiquidacionApiRequest(BaseModel):
    client_id: str = Field(min_length=8, max_length=100)
    client_secret: str = Field(min_length=8, max_length=200)


class LiquidacionRegimenRequest(BaseModel):
    regimen: str


# --- Liquidacion en vivo (Bloque 1: lecturas de SUNAT) ---

class LiquidacionLecturaRequest(BaseModel):
    periodo: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    fuentes: list[str] | None = None  # None: todas (el SIRE solo si hay credenciales de la API)


class LiquidacionPeriodoRequest(BaseModel):
    """Marcar "Revisado" (4.9) o "Actualizar todas" del panel."""
    periodo: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")


class LiquidacionVentasRequest(BaseModel):
    """Ventas netas del mes en curso que escribe el responsable para la proyeccion; None vuelve a la calculada."""
    periodo: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    monto: int | None = Field(default=None, ge=0, le=100_000_000_000)


class LiquidacionRevisadoItem(BaseModel):
    usuario_nombre: str | None
    fecha: datetime


class LiquidacionActualizarResponse(BaseModel):
    encoladas: int
    saltadas: int  # sin clave SOL o con una lectura en curso
    minutos: int  # cuanto tarda, aprox., en leerse la ultima


class LiquidacionLecturaItem(BaseModel):
    fuente: str
    estado: str  # pendiente | en_progreso | completado | error
    etapa: str | None
    periodo_desde: str | None
    periodo_hasta: str | None
    registros_leidos: int
    creado_en: datetime
    finalizado_en: datetime | None
    error: str | None
    compartida: bool = False  # copiada de la misma empresa en otro estudio (app/datos_por_ruc.py)

    class Config:
        from_attributes = True


class LiquidacionLecturasResponse(BaseModel):
    periodo: str
    en_curso: bool
    puede_leer: bool
    lecturas: list[LiquidacionLecturaItem]  # la ultima de cada fuente
    resumen: dict  # lo guardado para el periodo, por fuente


# --- Liquidacion en vivo (Bloque 2: calculo del IGV y la Renta) ---

class LiquidacionLineaItem(BaseModel):
    casilla: str | None  # numero de casilla del 0621
    concepto: str
    monto: int | None  # soles enteros
    tipo: str  # dato | subtotal | total | arrastre
    fuente: str | None
    declarado: int | None  # la casilla del 0621 presentado, si ya hay
    signo: int  # -1: se resta


class LiquidacionMontoItem(BaseModel):
    """Una linea de "Como se llega al monto" en lenguaje simple (boceto)."""
    concepto: str
    monto: int
    signo: int  # -1: se resta
    tipo: str  # dato | subtotal | total
    fuente: str | None
    nota: str | None


class LiquidacionComparacionItem(BaseModel):
    concepto: str
    periodo: str | None
    igv: int | None  # 681 del 0621 presentado; None si no hay


class LiquidacionVentasEscritasItem(BaseModel):
    monto: int
    usuario_nombre: str | None
    fecha: datetime


class LiquidacionProyeccionItem(BaseModel):
    """Proyeccion al cierre del mes en curso (Fase 6)."""
    igv: int  # IGV por pagar al cierre (despues de los pagos ya hechos)
    saldo_a_favor: int
    ventas: int  # 131 al cierre
    credito: int  # 178 al cierre
    por_pagar: int  # 681 al cierre, para el grafico
    minimo: int  # rango (6.7)
    maximo: int
    solo_historial: bool  # hasta el dia 8: "basado en el historial"
    sin_base: bool  # sin historial ni datos del mes: no se puede proyectar
    peso_del_mes: float  # cuanto pesa lo que va del mes frente al historial (0 a 1)
    # Ventas netas al cierre: el dato que mueve la proyeccion (la escrita por el responsable, si hay).
    ventas_netas: int = 0
    ventas_calculadas: int = 0  # las que proyecta el sistema
    ventas_al_dia: int = 0  # lo emitido en lo que va del mes
    ventas_mismo_mes: int | None = None  # declaradas el mismo mes del ano anterior
    ventas_escritas: LiquidacionVentasEscritasItem | None = None
    renta: int | None = None  # pago a cuenta de Renta por pagar al cierre


class LiquidacionDeclaradoItem(BaseModel):
    num_orden: str
    fecha_presentacion: date | None


class LiquidacionComprasResumenItem(BaseModel):
    """Las tarjetas de la revision de compras (Fase 5), en soles enteros de IGV."""
    credito_cuenta: int  # credito que cuenta en el mes (sin lo que esta en riesgo)
    credito_viene: int  # parte que viene de meses anteriores (detraccion depositada tarde)
    en_riesgo: int  # compras del mes con la detraccion aun en plazo y sin depositar
    en_riesgo_cantidad: int
    en_riesgo_plazo: date | None
    suspendido: int  # detraccion vencida sin depositar (de este mes o anteriores)
    suspendido_cantidad: int
    por_verificar: int  # cantidad
    excluido: int
    registro: int  # IGV de compras del registro (propuesta) del mes
    detracciones_al: date | None  # hasta donde se leyeron los depositos de detraccion


class LiquidacionCalculoResponse(BaseModel):
    periodo: str
    regimen: str | None
    vence: date | None
    estado_mes: str  # en_curso | declarado | conciliado | con_diferencias (4.8)
    atencion: list[str]  # motivos de "Requiere atencion" (4.6)
    proyeccion: LiquidacionProyeccionItem | None  # solo el mes en curso sin 0621
    revisado: LiquidacionRevisadoItem | None = None  # ultima marca "Revisado" del periodo (4.9)
    puede_revisar: bool = False
    hay_datos: bool  # False: falta leer el SIRE del periodo
    datos_al: datetime | None  # la lectura mas antigua de las que se usaron
    fechas: dict[str, datetime | None]  # ultima lectura de cada fuente
    igv_por_pagar: int
    saldo_a_favor: int
    renta_porcentaje: float | None
    renta_regla: str
    renta_por_pagar: int | None
    casillas: dict[str, int]
    lineas_monto: list[LiquidacionMontoItem]
    comparacion: list[LiquidacionComparacionItem]
    lineas_igv: list[LiquidacionLineaItem]
    lineas_siguiente: list[LiquidacionLineaItem]
    lineas_renta: list[LiquidacionLineaItem]
    avisos: list[str]
    declarado: LiquidacionDeclaradoItem | None
    compras: LiquidacionComprasResumenItem | None = None


class LiquidacionDepositoItem(BaseModel):
    constancia: str
    fecha: date | None
    monto: float


class LiquidacionCompraDecisionItem(BaseModel):
    lleva: str  # auto | si | no
    credito: str  # auto | incluir | excluir
    motivo: str
    comentario: str
    constancia: str
    usuario_nombre: str
    fecha: datetime


class LiquidacionReglaItem(BaseModel):
    id: str
    regla: str  # lleva_detraccion | excluir
    desde_periodo: str
    usuario_nombre: str


class LiquidacionCompraItem(BaseModel):
    """Una compra del registro cruzada con sus depositos de detraccion (pantalla 3 del boceto)."""
    car: str
    periodo: str
    fuente: str = "propuesta"  # preliminar | propuesta | lc (liquidacion de compra leida del Menu SOL)
    fecha_emision: date | None
    tipo_comprobante: str
    serie: str
    numero: str
    ruc: str
    proveedor: str
    total: float
    igv: float
    marca_sire: bool
    plazo: date
    codigo: str | None
    descripcion_codigo: str
    tasa: float | None
    esperado: int | None  # detraccion esperada en soles enteros
    depositado: float | None
    depositos: list[LiquidacionDepositoItem]
    estado: str  # pagada | por_depositar | vencida | verificar | no_sujeta
    grupo: str  # el filtro donde aparece (incluye "excluido")
    lleva: str  # si | no | verificar
    detraccion_texto: str
    detraccion_nota: str
    credito: str  # cuenta | pasa | por_confirmar | en_riesgo | suspendido | excluido
    credito_texto: str
    credito_nota: str
    credito_automatico: str
    credito_periodo: str | None
    decision: LiquidacionCompraDecisionItem | None
    regla: LiquidacionReglaItem | None


class LiquidacionGrupoItem(BaseModel):
    clave: str
    nombre: str
    cantidad: int


class LiquidacionReglaProveedorItem(BaseModel):
    id: str
    ruc_proveedor: str
    nombre_proveedor: str
    regla: str
    desde_periodo: str
    motivo: str
    usuario_nombre: str
    creado_en: datetime


class LiquidacionCompraAnualItem(BaseModel):
    """Una compra del registro en la vista del ano (montos en soles, con centimos)."""
    car: str
    periodo: str
    fuente: str  # preliminar | propuesta | lc
    fecha_emision: date | None
    tipo_comprobante: str
    serie: str
    numero: str
    ruc: str
    proveedor: str
    base_gravada: float
    igv: float
    no_gravado: float
    total: float
    moneda: str


class LiquidacionCompraMesItem(BaseModel):
    periodo: str
    leido: bool  # False: el SIRE de ese mes aun no se leyo
    fuente: str | None  # preliminar | propuesta | None (sin leer)
    cantidad: int
    liquidaciones_compra: int  # tipo 04 del mes (del preliminar o del Menu SOL)
    lc_fuera_del_preliminar: int = 0  # LC emitidas del mes que no estan en el preliminar
    base_gravada: float
    igv: float
    no_gravado: float
    total: float


class LiquidacionLcFueraItem(BaseModel):
    """
    Liquidacion de compra emitida (Menu SOL) en un mes con preliminar que no
    esta en ningun preliminar de la empresa: el calculo no la cuenta
    (app/comprobantes_vigentes.lc_fuera_del_preliminar).
    """
    car: str
    periodo: str
    fecha_emision: date | None
    serie: str
    numero: str
    doc_vendedor: str
    vendedor: str
    total: float
    moneda: str


class LiquidacionComprasAnualResponse(BaseModel):
    anio: int
    razon_social: str
    puede_leer: bool
    tiene_api: bool
    en_curso: bool  # hay una lectura de SUNAT en curso para la empresa
    meses: list[LiquidacionCompraMesItem]
    totales: LiquidacionCompraMesItem  # periodo = "AAAA"
    filas: list[LiquidacionCompraAnualItem]
    lc_fuera_del_preliminar: list[LiquidacionLcFueraItem] = []


class LiquidacionComprasAnualLeerRequest(BaseModel):
    anio: int = Field(ge=2023, le=2100)


class LiquidacionComprasResponse(BaseModel):
    periodo: str
    razon_social: str
    hay_compras: bool  # False: falta leer el SIRE del periodo
    fuente: str = "propuesta"  # preliminar (mes presentado) | propuesta (mas las LC del Menu SOL)
    liquidaciones_compra: int = 0  # LC del Menu SOL sumadas a la propuesta
    lc_fuera_del_preliminar: list[LiquidacionLcFueraItem] = []  # alerta: emitidas y no anotadas
    resumen: LiquidacionComprasResumenItem
    grupos: list[LiquidacionGrupoItem]
    filas: list[LiquidacionCompraItem]
    reglas: list[LiquidacionReglaProveedorItem]
    motivos: list[str]
    puede_decidir: bool


class LiquidacionCompraDecisionRequest(BaseModel):
    periodo: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    lleva: str = Field(pattern=r"^(auto|si|no|siempre)$")  # siempre: crea la regla del proveedor
    credito: str = Field(pattern=r"^(auto|incluir|excluir|excluir_siempre)$")  # excluir_siempre: regla del proveedor
    motivo: str = Field(default="", max_length=100)
    comentario: str = Field(default="", max_length=500)
    constancia: str = Field(default="", max_length=40)


class LiquidacionPuntoItem(BaseModel):
    fecha: date
    ventas: int  # 131
    credito: int  # 178
    por_pagar: int  # 681
    ventas_netas: int = 0  # ventas sin IGV, notas de credito restadas
    compras_netas: int = 0  # compras sin IGV (gravadas y no gravadas), notas de credito restadas


class LiquidacionSerieResponse(BaseModel):
    periodo: str
    puntos: list[LiquidacionPuntoItem]


class LiquidacionPanelItem(BaseModel):
    empresa_id: str
    ruc: str
    razon_social: str
    regimen: str | None
    responsable_nombre: str | None
    vence: date | None
    hay_datos: bool
    datos_al: datetime | None
    lectura_sire: datetime | None
    igv_por_pagar: int
    saldo_a_favor: int
    igv_681: int  # IGV a pagar antes de los pagos ya hechos, para comparar con otros 0621
    igv_anio_anterior: int | None  # 681 del 0621 del mismo mes del ano anterior
    proyeccion: LiquidacionProyeccionItem | None
    renta_por_pagar: int | None
    avisos: int
    declarado: bool
    igv_declarado: int | None  # 681 del 0621 presentado
    renta_declarada: int | None  # 312
    estado_config: str  # lista | falta_api | api_error | ... (ver _estado)
    estado_mes: str
    atencion: list[str]
    revisado: LiquidacionRevisadoItem | None


class LiquidacionPanelResponse(BaseModel):
    periodo: str
    empresas: list[LiquidacionPanelItem]


# --- Clave SOL para la PLAME (app/routers/clave_sol.py) ---
PIN_DEMASIADO_FACIL = {"0123", "1234", "2345", "3456", "4567", "5678", "6789", "9876", "8765", "7654", "6543", "5432", "4321", "3210"}


class GuardarPinRequest(BaseModel):
    pin: str = Field(pattern=r"^\d{4}$")
    password: str = Field(min_length=1)

    @field_validator("pin")
    @classmethod
    def _pin_no_obvio(cls, valor: str) -> str:
        if len(set(valor)) == 1 or valor in PIN_DEMASIADO_FACIL:
            raise ValueError("Elige un PIN menos obvio (no 1111, 1234, 4321...).")
        return valor


class EstadoPinResponse(BaseModel):
    tiene_pin: bool
    bloqueado_hasta: datetime | None = None
    puede_ver_clave_sol: bool = False


class VerClaveSolRequest(BaseModel):
    pin: str = Field(pattern=r"^\d{4}$")
    # plame | programa (otro programa de SUNAT) | compartir (con una persona) | otro
    motivo: str = Field(default="plame", pattern=r"^(plame|programa|compartir|otro)$")
    detalle: str | None = Field(default=None, max_length=200)

    @field_validator("detalle")
    @classmethod
    def _sin_espacios(cls, valor: str | None) -> str | None:
        return (valor or "").strip() or None


class VistaClaveSolItem(BaseModel):
    creado_en: datetime
    usuario: str  # nombre y apellidos, o el correo
    motivo: str
    detalle: str | None = None
    empresa: str = ""  # razon social
    ruc: str = ""


class ClaveSolResponse(BaseModel):
    ruc: str
    razon_social: str
    usuario_sol: str
    clave_sol: str
    visible_seg: int


class CrearAccesoRobotRequest(BaseModel):
    password: str = Field(min_length=1)
    pin: str = Field(pattern=r"^\d{4}$")
    nombre: str = Field(min_length=1, max_length=60)  # la PC donde corre el robot


class AccesoRobotCreado(BaseModel):
    id: str
    codigo: str  # se entrega solo aqui; en la base queda su huella


class AccesoRobotItem(BaseModel):
    id: str
    nombre: str
    usuario: str
    creado_en: datetime
    ultimo_uso_en: datetime | None = None
    vigente: bool


class EstadoRobotResponse(BaseModel):
    nombre: str
    estudio: str


class EmpresaRobotItem(BaseModel):
    ruc: str
    razon_social: str
    tiene_clave: bool  # si ya tiene credenciales SOL; la clave nunca va aqui


class ClaveRobotRequest(BaseModel):
    ruc: str = Field(pattern=r"^\d{11}$")


class CpeArchivoItem(BaseModel):
    """Un archivo de un comprobante (app/cpe.py): pdf | xml | cdr y su estado."""
    tipo: str
    estado: str  # pendiente | ok | no_existe | antiguo | error | a_pedido | manual | anulado (de baja o anulado en SUNAT)
    nombre: str | None = None
    tamano: int | None = None
    adjunto: bool = False  # lo subio el estudio (sustento manual), no vino de SUNAT
    reporte: bool = False  # reporte armado con la consulta anterior de SUNAT (no es el PDF original)


class CpeComprobanteItem(BaseModel):
    """Un comprobante de pago guardado por RUC (CpeComprobante)."""
    id: str
    rol: str  # emitido | recibido
    libro: str  # RVIE | RCE
    tipo: str
    serie: str
    numero: str
    periodo: str
    fecha_emision: date | None
    ruc_emisor: str
    doc_contraparte: str
    nombre_contraparte: str
    moneda: str
    total: float  # en soles si viene del SIRE
    tipo_cambio: float | None = None
    total_moneda: float | None = None  # en la moneda del comprobante (dolares), app/moneda.py
    origen: str  # sire | lc
    estado_sunat: str  # 0 activo, 1 baja, 2 anulado o revertido
    estado_consulta: str
    error: str | None = None
    archivos: list[CpeArchivoItem]
    detalle: dict | None = None  # solo en el detalle: cpe.detalle_de (emisor, items, totales...)
    puede_adjuntar: bool = False  # SUNAT no da su PDF: el estudio puede adjuntar el sustento
    # Solo con el reporte de SUNAT: cuando se vuelve a pedir a la API (None: ya no) y si su emisor
    # quedo "sin archivos" (se prueba uno por semana; app/cpe.py::reintentar_reporte).
    reintentar_en: datetime | None = None
    emisor_sin_archivos: bool = False


class CpeListaRespuesta(BaseModel):
    ruc: str
    periodo: str
    comprobantes: list[CpeComprobanteItem]
    pendientes: int = 0  # del mes, por bajar (sin las boletas a pedido)
    bajando: bool = False  # la cadena de descargas esta trabajando
    sin_ingreso: bool = False  # SUNAT no dejo entrar hace poco: se reintenta en unas horas
    masivo: bool = False  # sus boletas de venta esperan el pedido masivo de SUNAT
    masivo_estado: str | None = None  # en_cola | preparando (SUNAT ya tiene el pedido) | None


class CpeAvance(BaseModel):
    pendientes: int
    bajando: bool
    sin_ingreso: bool
    masivo: bool = False
    masivo_estado: str | None = None


class CpeZipAnual(BaseModel):
    """Estado del ZIP de varios meses o del año que se arma en segundo plano (cpe.armar_zip_periodos)."""
    anio: int | None = None
    desde: str = ""  # AAAA-MM
    hasta: str = ""
    libro: str = ""
    tipos: str = ""  # pdf,xml,cdr
    resumen: bool = True
    estado: str  # en_cola | armando | listo | vacio | error
    hechos: int = 0
    total: int = 0
    archivos: int | None = None
    tamano: int | None = None
    nombre: str | None = None
    error: str | None = None


class CpeZipMasivo(CpeZipAnual):
    """Estado del ZIP de todas las empresas del panel (cpe.armar_zip_masivo)."""
    empresas: int = 0
    empresas_hechas: int = 0
    empresas_con_archivos: int | None = None


class CpePanelEmpresa(BaseModel):
    """Una empresa en el panel del modulo Comprobantes (cpe.resumen_por_ruc)."""
    empresa_id: str
    ruc: str
    razon_social: str
    clave_validada: bool  # sin clave validada no se muestran sus comprobantes
    total: int = 0
    listos: int = 0
    por_bajar: int = 0
    a_pedido: int = 0
    sin_sunat: int = 0
    sin_sustento: int = 0  # manuales (DAM, tickets, papel...) sin PDF adjunto
    anulados: int = 0  # de baja o anulados en SUNAT: sus archivos no se bajan
    sin_ingreso: bool = False
    actividad: str | None = None  # trabajando | en_cola | pausa (cpe.actividad_por_ruc)
    masivo_estado: str | None = None  # pedido masivo de boletas del mes: en_cola | preparando


class CpePanelRespuesta(BaseModel):
    periodo: str
    bajando: bool  # la cadena de descargas esta trabajando
    preparando: bool = False  # "Traer de SUNAT" del panel esta armando la lista
    empresas: list[CpePanelEmpresa]


class CpeTraerTodas(BaseModel):
    """Respuesta de "Traer de SUNAT" del panel (cpe.pedir_traer_de_sunat)."""
    empresas: int
    desde: str


# ---------------------------------------------------------------- Guias de remision (app/gre.py)

class GreArchivoItem(BaseModel):
    """Un archivo de una guia: pdf | xml (SUNAT no entrega el CDR de las guias)."""
    tipo: str
    estado: str  # pendiente | ok | no_existe | error | anulado (guia de baja: no se baja)
    nombre: str | None = None
    tamano: int | None = None


class GreGuiaItem(BaseModel):
    """Una guia de remision guardada por RUC (GreGuia)."""
    id: str
    rol: str  # emitida | recibida
    propia: bool  # emisor = receptor (traslado entre locales)
    tipo: str  # 09 remitente | 31 transportista
    serie: str
    numero: str
    periodo: str
    fecha_emision: date | None
    hora_emision: str
    fecha_traslado: date | None
    ruc_emisor: str
    ruc_receptor: str
    nombre_contraparte: str
    motivo: str
    estado_sunat: str  # 01 emitida, 02 baja, 03 no conformidad
    des_estado: str
    estado_consulta: str  # pendiente | ok | no_existe | error
    error: str | None = None
    archivos: list[GreArchivoItem]


class GreAvance(BaseModel):
    pendientes: int
    leyendo_lista: bool  # la lista del mes esta por (re)leerse en SUNAT
    lista_leida_en: datetime | None = None
    bajando: bool
    sin_ingreso: bool


class GreListaRespuesta(GreAvance):
    ruc: str
    periodo: str
    guias: list[GreGuiaItem]
