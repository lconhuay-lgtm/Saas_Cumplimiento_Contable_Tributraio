"""
Modelos SQLAlchemy -- las 6 tablas del esquema aprobado en Fase 0.
Coinciden con el diagrama ERD revisado: TENANTS, USUARIOS, EMPRESAS,
CREDENCIALES_SOL, MENSAJES_BUZON, CONSULTAS_JOBS.
"""
import uuid
from datetime import date, datetime, timezone

from sqlalchemy import (
    String, Boolean, Date, DateTime, ForeignKey, UniqueConstraint, Integer, JSON, LargeBinary, Float, Text, false as sa_false
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Tenant(Base):
    """Un estudio contable / cuenta que usa la plataforma."""
    __tablename__ = "tenants"

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    nombre: Mapped[str] = mapped_column(String(200), nullable=False)
    activo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    # Liquidacion en vivo: empresas incluidas en el fee fijo del plan; las que
    # pasen de este numero se cobran aparte (solo se muestra, no se bloquea).
    liquidacion_incluidas: Mapped[int] = mapped_column(Integer, default=15, nullable=False)

    usuarios: Mapped[list["Usuario"]] = relationship(back_populates="tenant", cascade="all, delete-orphan")
    empresas: Mapped[list["Empresa"]] = relationship(back_populates="tenant", cascade="all, delete-orphan")


class Usuario(Base):
    """Persona que inicia sesion en el tablero, pertenece a un tenant."""
    __tablename__ = "usuarios"

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("tenants.id"), nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    rol: Mapped[str] = mapped_column(String(20), default="admin", nullable=False)  # admin | miembro
    # Staff de LA PLATAFORMA (nuestro equipo), NO un rol dentro del tenant del
    # cliente -- separado a proposito de `rol` de arriba. Antes de esto,
    # /admin/chequeo-nocturno, /admin/enviar-resumenes, /admin/canario/ejecutar
    # y /admin/reclasificar-mensajes solo exigian estar logueado, sin importar
    # el tenant: cualquier estudio contable registrado podia disparar el
    # chequeo nocturno de TODOS los tenants o forzar la reclasificacion de
    # todos los mensajes de la base (fix Fase R2). Default False -- se marca
    # a mano en la base para las cuentas del equipo operador, nunca desde un
    # endpoint publico.
    es_staff_plataforma: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    ultimo_login: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Fase 5: verificacion de email por link de activacion (punto 10 del
    # plan). NO bloquea el login ni el uso del tablero -- /auth/registro
    # sigue devolviendo el token de acceso igual que siempre, esto solo
    # habilita un aviso + boton "reenviar" en el tablero mientras el usuario
    # no confirme. Los usuarios que ya existian antes de esta migracion
    # quedan marcados como verificados de entrada (ver alembic 0024) para no
    # aparecer de golpe como "sin verificar" sin haber hecho nada distinto.
    email_verificado: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Token de un solo uso del link de verificacion -- se regenera cada vez
    # que se reenvia (ver /auth/reenviar-verificacion), asi que un link
    # viejo deja de servir apenas se pide uno nuevo. None una vez verificado.
    token_verificacion: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    token_verificacion_expira: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Punto 2 (menu de cuenta): como le llega el resumen/aviso a ESTE usuario
    # -- "correo" (de siempre, sin cambios) o "whatsapp". celular/pais_celular
    # solo se piden si forma_notificacion="whatsapp" (mismo formulario del
    # tablero, ver /auth/perfil). El envio real por WhatsApp queda para mas
    # adelante -- por ahora estos campos solo se guardan, ningun job los usa todavia.
    forma_notificacion: Mapped[str] = mapped_column(String(20), default="correo", nullable=False)
    celular: Mapped[str | None] = mapped_column(String(20), nullable=True)
    pais_celular: Mapped[str | None] = mapped_column(String(5), default="+51", nullable=True)
    # Datos de perfil (pestana "Perfil" del menu de cuenta) -- nunca fueron
    # obligatorios para operar el tablero (el login siempre uso solo email),
    # asi que quedan nullable a proposito: los usuarios existentes los tienen
    # en blanco hasta que entren y los completen.
    nombre: Mapped[str | None] = mapped_column(String(100), nullable=True)
    apellidos: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # Clave SOL para la PLAME (ver app/routers/clave_sol.py): PIN de 4
    # digitos propio de ESTE usuario, guardado con bcrypt como la contrasena.
    # Tras varios PIN errados seguidos queda bloqueado unos minutos.
    pin_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    pin_intentos_fallidos: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    pin_bloqueado_hasta: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    tenant: Mapped["Tenant"] = relationship(back_populates="usuarios")

    @property
    def tiene_pin(self) -> bool:
        return bool(self.pin_hash)


class Empresa(Base):
    """Un RUC (cliente) que el tenant quiere monitorear."""
    __tablename__ = "empresas"
    __table_args__ = (UniqueConstraint("tenant_id", "ruc", name="uq_empresa_tenant_ruc"),)

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("tenants.id"), nullable=False, index=True)
    ruc: Mapped[str] = mapped_column(String(11), nullable=False, index=True)
    razon_social: Mapped[str] = mapped_column(String(255), nullable=False)
    activo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    ultima_consulta_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # "Habido" | "No Habido" | "No Hallado" -- leido del navbar del Menu SOL
    # (span.spanEstadoDomicilio) en cada consulta exitosa, igual que la razon
    # social. None hasta la primera consulta que logre leerlo.
    condicion_domicilio: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # Valor anterior + cuando cambio -- solo se llenan cuando el valor
    # detectado difiere del que ya estaba guardado (no en la primera
    # deteccion), para poder avisar en el Dashboard de cambios reales sin
    # que la primera consulta de cada empresa cuente como "cambio".
    condicion_domicilio_anterior: Mapped[str | None] = mapped_column(String(20), nullable=True)
    condicion_domicilio_actualizada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # "Activo" | "Baja de Oficio" | etc. -- a diferencia de condicion_domicilio,
    # esto NO vive en el navbar normal del Menu SOL, solo dentro de la Ficha
    # RUC (confirmado con un diagnostico real) -- se lee en cada consulta
    # con web_navigation.SunatWebNavigator._leer_estado_contribuyente().
    # Mismo patron de "anterior" + fecha que condicion_domicilio, para el
    # aviso de cambios en el Dashboard.
    estado_contribuyente: Mapped[str | None] = mapped_column(String(30), nullable=True)
    estado_contribuyente_anterior: Mapped[str | None] = mapped_column(String(30), nullable=True)
    estado_contribuyente_actualizado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Cuando se INTENTO leer el estado del contribuyente por ultima vez (haya
    # cambiado o no el valor) -- a diferencia de estado_contribuyente_actualizado_en
    # (que solo se toca si el valor cambio), este campo se actualiza en TODA
    # lectura exitosa, y es lo que usa jobs.py para saltarse el paso de la
    # Ficha RUC (~8-10s extra, ver deteccion_estado._leer_estado_contribuyente)
    # en consultas repetidas dentro de la misma ventana de ~20h -- se vuelve
    # a leer solo una vez por dia en vez de en cada consulta individual.
    estado_contribuyente_verificado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # "Fecha de Inicio de Actividades" de la Ficha RUC, leida en la misma pasada
    # que el estado. Las lecturas no piden a SUNAT meses anteriores (app/inicio_actividades.py).
    fecha_inicio_actividades: Mapped[date | None] = mapped_column(Date, nullable=True)
    # Referencia (formato identico a MensajeBuzon.documento_ref, mismo
    # modulo de almacenamiento) al PDF de la Ficha RUC generado mas
    # recientemente -- se sobreescribe cada vez que se vuelve a generar,
    # a diferencia de los documentos de mensajes que se conservan todos.
    ficha_ruc_pdf_ref: Mapped[str | None] = mapped_column(String(500), nullable=True)
    ficha_ruc_generada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # "Reporte de Ficha RUC" firmado con codigo QR de verificacion -- un
    # documento DISTINTO al de arriba (SUNAT lo genera por una pantalla
    # separada, "Descargar Ficha RUC"), asi que se guarda aparte en vez de
    # pisar ficha_ruc_pdf_ref. SUNAT limita este a 3 generaciones por dia
    # POR EMPRESA (a partir de la 4ta, devuelve la ultima ya generada sin
    # avisar) -- el conteo diario se calcula sobre FichaRucJob.con_qr, no
    # hace falta duplicarlo aca.
    ficha_ruc_qr_pdf_ref: Mapped[str | None] = mapped_column(String(500), nullable=True)
    ficha_ruc_qr_generada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Fase 3 (confiabilidad/observabilidad): si es True, esta empresa se usa
    # como "cuenta controlada" para el chequeo canario periodico (ver
    # scheduler_job.ejecutar_chequeo_canario) -- una consulta de prueba
    # separada de las consultas normales, solo para medir si el login a
    # SUNAT sigue funcionando. Normalmente una sola empresa del sistema
    # tiene esto en True.
    es_canario: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Modulo de cronograma SUNAT: si es True, esta empresa usa la columna
    # "BUENOS CONTRIBUYENTES y UESP" del cronograma oficial (fecha de
    # vencimiento extendida) en vez de la que le tocaria por su ultimo
    # digito de RUC -- ver app.cronograma_sunat.grupo_para_empresa(). Por
    # defecto False (la gran mayoria de contribuyentes usa el cronograma
    # general).
    es_buen_contribuyente: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Datos por RUC (app/datos_por_ruc.py): ultima vez que la clave SOL de esta empresa entro
    # bien a SUNAT. Se borra si SUNAT la rechaza o si se cambia la clave. Solo con esto se
    # comparte lo leido con la misma empresa (mismo RUC) en otros estudios.
    clave_sol_validada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Modulo SIRE: el estudio la marco como que no lleva SIRE (persona natural en el Nuevo RUS,
    # por ejemplo). Sale del panel del SIRE y no se le lee el SIRE. Es decision de cada estudio.
    sin_sire_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sin_sire_motivo: Mapped[str | None] = mapped_column(String(200), nullable=True)
    sin_sire_por_usuario_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=True)
    # Ultima vez que SUNAT rechazo el usuario o la Clave SOL (None si entro bien despues o si
    # se cambio la clave). Mientras sea reciente, los robots programados no la prueban de nuevo
    # (datos_por_ruc.clave_en_pausa): reintentar una clave mala puede bloquear la cuenta SOL.
    clave_sol_rechazada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Responsable: la persona que responde por la empresa (una sola; None =
    # sin responsable). Es la unica que guarda las credenciales de la API
    # del SIRE. Quienes ademas la llevan en su cartera (varias personas)
    # estan en EmpresaAcceso; ver app/cartera.py.
    asignado_a_usuario_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=True, index=True
    )

    tenant: Mapped["Tenant"] = relationship(back_populates="empresas")
    asignado_a: Mapped["Usuario | None"] = relationship(foreign_keys=[asignado_a_usuario_id])
    credencial: Mapped["CredencialSol | None"] = relationship(
        back_populates="empresa", uselist=False, cascade="all, delete-orphan"
    )
    mensajes: Mapped[list["MensajeBuzon"]] = relationship(back_populates="empresa", cascade="all, delete-orphan")
    jobs: Mapped[list["ConsultaJob"]] = relationship(back_populates="empresa", cascade="all, delete-orphan")
    ficha_ruc_jobs: Mapped[list["FichaRucJob"]] = relationship(back_populates="empresa", cascade="all, delete-orphan")
    reporte_tributario_jobs: Mapped[list["ReporteTributarioJob"]] = relationship(back_populates="empresa", cascade="all, delete-orphan")
    consulta_sire_jobs: Mapped[list["ConsultaSireJob"]] = relationship(back_populates="empresa", cascade="all, delete-orphan")
    sire_estados: Mapped[list["SireEstadoPeriodo"]] = relationship(back_populates="empresa", cascade="all, delete-orphan")
    consulta_deudas_jobs: Mapped[list["ConsultaDeudasJob"]] = relationship(back_populates="empresa", cascade="all, delete-orphan")
    valores_deuda: Mapped[list["ValorDeuda"]] = relationship(back_populates="empresa", cascade="all, delete-orphan")
    consulta_declaraciones_jobs: Mapped[list["ConsultaDeclaracionesJob"]] = relationship(back_populates="empresa", cascade="all, delete-orphan")
    consulta_rxh_jobs: Mapped[list["ConsultaRxhJob"]] = relationship(cascade="all, delete-orphan")
    recibos_honorarios: Mapped[list["ReciboHonorario"]] = relationship(cascade="all, delete-orphan")
    embargos: Mapped[list["EmbargoNotificado"]] = relationship(back_populates="empresa", cascade="all, delete-orphan")
    recs: Mapped[list["RecCoactiva"]] = relationship(back_populates="empresa", cascade="all, delete-orphan")
    accesos: Mapped[list["EmpresaAcceso"]] = relationship(cascade="all, delete-orphan")
    declaraciones: Mapped[list["DeclaracionSunat"]] = relationship(back_populates="empresa", cascade="all, delete-orphan")
    consulta_detracciones_jobs: Mapped[list["ConsultaDetraccionesJob"]] = relationship(back_populates="empresa", cascade="all, delete-orphan")
    detracciones: Mapped[list["DetraccionPago"]] = relationship(back_populates="empresa", cascade="all, delete-orphan")
    canario_checks: Mapped[list["CanarioCheck"]] = relationship(back_populates="empresa", cascade="all, delete-orphan")
    obligaciones: Mapped[list["EmpresaObligacion"]] = relationship(back_populates="empresa", cascade="all, delete-orphan")
    tareas: Mapped[list["TareaObligacion"]] = relationship(back_populates="empresa", cascade="all, delete-orphan")
    # Liquidacion en vivo: sin estas relaciones, eliminar una empresa que ya
    # tenia configuracion o datos de liquidacion fallaba por la llave foranea.
    liquidacion: Mapped["LiquidacionEmpresa | None"] = relationship(cascade="all, delete-orphan", uselist=False)
    liquidacion_eventos: Mapped[list["LiquidacionEvento"]] = relationship(cascade="all, delete-orphan")
    liquidacion_lecturas: Mapped[list["LiquidacionLectura"]] = relationship(cascade="all, delete-orphan")
    liquidacion_declaraciones: Mapped[list["LiquidacionDeclaracion"]] = relationship(cascade="all, delete-orphan")
    liquidacion_comprobantes: Mapped[list["LiquidacionComprobante"]] = relationship(cascade="all, delete-orphan")
    liquidacion_retenciones_percepciones: Mapped[list["LiquidacionRetencionPercepcion"]] = relationship(cascade="all, delete-orphan")
    liquidacion_cuenta_control: Mapped[list["LiquidacionCuentaControl"]] = relationship(cascade="all, delete-orphan")
    liquidacion_calculos: Mapped[list["LiquidacionCalculo"]] = relationship(cascade="all, delete-orphan")
    liquidacion_conciliaciones: Mapped[list["LiquidacionConciliacion"]] = relationship(cascade="all, delete-orphan")
    liquidacion_compras_decisiones: Mapped[list["LiquidacionCompraDecision"]] = relationship(cascade="all, delete-orphan")
    liquidacion_reglas_proveedor: Mapped[list["LiquidacionReglaProveedor"]] = relationship(cascade="all, delete-orphan")
    vistas_clave_sol: Mapped[list["VistaClaveSol"]] = relationship(cascade="all, delete-orphan")


class CredencialSol(Base):
    """
    Credenciales SOL de una empresa, en tabla aparte a proposito (aislamiento
    de seguridad). clave_cifrada/dek_cifrada son placeholders de Fase 0 --
    Fase 1 semana 5 reemplaza esto por cifrado real via KMS.
    """
    __tablename__ = "credenciales_sol"

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, unique=True
    )
    usuario_sol: Mapped[str] = mapped_column(String(100), nullable=False)
    clave_cifrada: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    dek_cifrada: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    actualizado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)

    empresa: Mapped["Empresa"] = relationship(back_populates="credencial")


class VistaClaveSol(Base):
    """Cada vez que un usuario vio la Clave SOL de una empresa con su PIN, con el motivo que dio."""
    __tablename__ = "vistas_clave_sol"

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("tenants.id"), nullable=False, index=True)
    usuario_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=False, index=True)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    # plame | programa (otro programa de SUNAT) | compartir (con una persona) | otro
    motivo: Mapped[str] = mapped_column(String(20), default="plame", nullable=False)
    detalle: Mapped[str | None] = mapped_column(String(200), nullable=True)  # con quien o para que
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)


class AccesoRobot(Base):
    """
    Acceso del robot emisor de comprobantes a la Clave SOL de las empresas de
    un estudio, a nombre de quien lo conecto (app/routers/robot_emisor.py).
    Se guarda solo la huella del codigo. sello_password: huella del hash de la
    contrasena al conectarlo; si la contrasena cambia, el acceso deja de servir.
    """
    __tablename__ = "accesos_robot"

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("tenants.id"), nullable=False, index=True)
    usuario_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=False, index=True)
    nombre: Mapped[str] = mapped_column(String(60), nullable=False)  # la PC donde corre
    codigo_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    sello_password: Mapped[str] = mapped_column(String(64), nullable=False)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    ultimo_uso_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revocado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MensajeBuzon(Base):
    """
    Historial de mensajes leidos del buzon SOL. La restriccion unica sobre
    (empresa_id, mensaje_externo_id) es la que evita el bug de duplicados
    que arreglamos en la automatizacion original -- aqui queda resuelto a
    nivel de base de datos.

    origen: de que bandeja de SUNAT viene -- "notificaciones" (Buzon
      Notificaciones, la bandeja original -- trae PDF adjunto casi
      siempre, documento_ref apunta a ese archivo) o "mensajes" (Buzon
      Mensajes, bandeja separada dentro del mismo Buzon Electronico -- en
      general NO trae PDF, el contenido completo esta en el cuerpo del
      mensaje, guardado en contenido_texto). Ver core_scraper/adapter.py
      (_leer_mensajes_buzon_mensajes) y el diagnostico en vivo del
      25/09/2026 que confirmo la estructura real de esta bandeja.
    contenido_texto: texto completo del mensaje, solo para origen=
      "mensajes" (Buzon Notificaciones no lo necesita, ya tiene su PDF).
    """
    __tablename__ = "mensajes_buzon"
    __table_args__ = (
        UniqueConstraint("empresa_id", "mensaje_externo_id", name="uq_mensaje_empresa_externo"),
    )

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    mensaje_externo_id: Mapped[str] = mapped_column(String(500), nullable=False)
    fecha_publicacion: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    asunto: Mapped[str] = mapped_column(String(500), nullable=False)
    tipo: Mapped[str | None] = mapped_column(String(100), nullable=True)
    leido: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    descubierto_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    documento_ref: Mapped[str | None] = mapped_column(String(500), nullable=True)
    origen: Mapped[str] = mapped_column(String(20), default="notificaciones", nullable=False)
    contenido_texto: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Distinto de "leido" (el usuario abrio este mensaje en el buzon): esto
    # marca si ya se mostro en la ventana emergente de "mensajes nuevos" al
    # entrar a la app (ver routers/notificaciones.py). Nace en True cuando
    # el mensaje viene de la consulta de ALTA INICIAL de una empresa (es
    # backlog historico, no una novedad real -- ver jobs.py), en False para
    # cualquier consulta posterior.
    notificado_popup: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    empresa: Mapped["Empresa"] = relationship(back_populates="mensajes")


class ConsultaJob(Base):
    """
    Cola/bitacora de consultas al buzon. Sirve dos propositos: (1) estado del
    job para la cola de trabajos de Fase 1, y (2) auditoria de quien pidio
    entrar a la cuenta SOL de cada empresa y cuando.
    """
    __tablename__ = "consultas_jobs"

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    solicitado_por: Mapped[str | None] = mapped_column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=True)
    estado: Mapped[str] = mapped_column(String(20), default="pendiente", nullable=False, index=True)
    # "individual" (boton Consultar de una empresa, o la auto-consulta al
    # crear una empresa sola) vs "masiva" (Consulta masiva, import de Excel,
    # chequeo automatico 11am/7:30pm) -- GET /consultas/estado solo agrega
    # los "masiva" para decidir el progreso/resumen de esa tanda, asi una
    # consulta individual no dispara el dialogo de "Consulta masiva
    # terminada" (reportado en produccion, 26/09).
    origen: Mapped[str] = mapped_column(String(20), default="individual", nullable=False)
    # Etapa dentro de "en_progreso" -- iniciando_sesion / autenticando /
    # leyendo_estado / abriendo_buzon / leyendo_mensajes /
    # descargando_documentos -- mismo patron que FichaRucJob.etapa, para
    # que el boton "Consultar" de cada empresa muestre una barra de
    # progreso real en vez de un spinner sin perspectiva de tiempo. None
    # antes de arrancar o una vez que el job ya termino.
    etapa: Mapped[str | None] = mapped_column(String(30), nullable=True)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    iniciado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finalizado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    mensajes_nuevos: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    # Datos por RUC (app/datos_por_ruc.py): True si no la hizo un robot propio, sino que se
    # copio la lectura de la misma empresa (mismo RUC) en otro estudio.
    compartida: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    notificado: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # True solo en la consulta automatica que se dispara al crear una
    # empresa (individual o por import de Excel) -- ver
    # _encolar_consulta_automatica en routers/empresas.py. Sirve para que
    # jobs.py sepa que los mensajes de ESTA corrida son backlog historico
    # (no deben disparar la notificacion de "mensajes nuevos", ver
    # notificado_popup en MensajeBuzon) y no una novedad real.
    es_alta_inicial: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    empresa: Mapped["Empresa"] = relationship(back_populates="jobs")


class FichaRucJob(Base):
    """
    Cola/bitacora de generacion de PDF de Ficha RUC -- tabla aparte de
    ConsultaJob a proposito: es una operacion distinta (no lee el Buzon,
    no cuenta mensajes nuevos) y mezclar los dos conceptos en una sola
    tabla con un campo "tipo" hubiera obligado a tocar toda la logica ya
    probada de ConsultaJob. Estructura deliberadamente identica en espiritu
    (mismo patron encolar -> pollear -> resultado) para que sea familiar.
    """
    __tablename__ = "ficha_ruc_jobs"

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    solicitado_por: Mapped[str | None] = mapped_column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=True)
    estado: Mapped[str] = mapped_column(String(20), default="pendiente", nullable=False, index=True)
    # Si se pidio el "Reporte de Ficha RUC" firmado con QR (limitado por
    # SUNAT a 3 por dia por empresa) en vez del documento normal (CIR, sin
    # limite conocido) -- ver Empresa.ficha_ruc_qr_pdf_ref. Tambien sirve
    # para calcular cuantos van generados hoy y avisarle al usuario ANTES
    # de que choque con el limite silencioso de SUNAT.
    con_qr: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Etapa dentro de "en_progreso" -- iniciando_sesion / autenticando /
    # abriendo_ficha / generando_pdf / guardando -- solo para darle al
    # usuario una barra de progreso con perspectiva real del tiempo que
    # falta (ver adapter.generar_ficha_ruc_pdf(on_progreso=...)). None
    # antes de arrancar o una vez que el job ya termino (estado ya lo dice).
    etapa: Mapped[str | None] = mapped_column(String(30), nullable=True)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    iniciado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finalizado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str | None] = mapped_column(String(1000), nullable=True)

    empresa: Mapped["Empresa"] = relationship(back_populates="ficha_ruc_jobs")


class ReporteTributarioJob(Base):
    """
    Cola/bitacora de solicitudes del "Reporte Tributario para Terceros"
    (informacion RESERVADA segun el Art. 85 del Codigo Tributario, a
    diferencia de la Ficha RUC que es publica) -- SUNAT lo genera y lo
    manda por su cuenta al correo indicado, no hay ningun PDF que este
    sistema descargue ni guarde: el trabajo del job es solo entrar,
    aceptar el aviso legal, escribir el correo y confirmar el envio.
    SUNAT limita esto a 3 solicitudes por dia por empresa (igual que la
    Ficha RUC con QR) -- a partir de la 4ta, reenvia la ultima ya
    generada sin avisar.
    """
    __tablename__ = "reporte_tributario_jobs"

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    solicitado_por: Mapped[str | None] = mapped_column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=True)
    estado: Mapped[str] = mapped_column(String(20), default="pendiente", nullable=False, index=True)
    correo_destino: Mapped[str] = mapped_column(String(255), nullable=False)
    etapa: Mapped[str | None] = mapped_column(String(30), nullable=True)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    iniciado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finalizado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str | None] = mapped_column(String(1000), nullable=True)

    empresa: Mapped["Empresa"] = relationship(back_populates="reporte_tributario_jobs")


class ConsultaSireJob(Base):
    """Cola/bitacora de lecturas del estado de presentacion de los registros SIRE de una empresa."""
    __tablename__ = "consulta_sire_jobs"

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    solicitado_por: Mapped[str | None] = mapped_column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=True)
    estado: Mapped[str] = mapped_column(String(20), default="pendiente", nullable=False, index=True)
    etapa: Mapped[str | None] = mapped_column(String(30), nullable=True)
    periodos_actualizados: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    iniciado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finalizado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    # Datos por RUC (app/datos_por_ruc.py): True si no la hizo un robot propio, sino que se
    # copio la lectura de la misma empresa (mismo RUC) en otro estudio.
    compartida: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    empresa: Mapped["Empresa"] = relationship(back_populates="consulta_sire_jobs")


class SireEstadoPeriodo(Base):
    """
    Estado de presentacion de un registro electronico SIRE (RVIE = Registro de
    Ventas e Ingresos, RCE = Registro de Compras) para un periodo, tal como lo
    devuelve SUNAT en Gestion de Ventas/Compras. SUNAT solo lista los periodos
    en los que la empresa esta obligada: un periodo ausente = sin obligacion.
    cod_estado se guarda crudo ("01"/"02" presentado, "03"/"04" no presentado,
    confirmado contra 4 empresas reales) por si SUNAT agrega matices.
    """
    __tablename__ = "sire_estados_periodo"
    __table_args__ = (
        UniqueConstraint("empresa_id", "libro", "periodo", name="uq_sire_estado_empresa_libro_periodo"),
    )

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    libro: Mapped[str] = mapped_column(String(10), nullable=False)  # "RVIE" | "RCE"
    periodo: Mapped[str] = mapped_column(String(7), nullable=False)  # "YYYY-MM"
    cod_estado: Mapped[str] = mapped_column(String(5), nullable=False)
    des_estado: Mapped[str] = mapped_column(String(60), nullable=False)
    presentado: Mapped[bool] = mapped_column(Boolean, nullable=False)
    actualizado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)

    empresa: Mapped["Empresa"] = relationship(back_populates="sire_estados")


class SireHallazgo(Base):
    """
    Hallazgo del modulo SIRE (PLAN_MODULO_SIRE.md, fase C; app/hallazgos_sire.py):
    algo del registro que SUNAT puede observar (comprobante de baja anotado,
    duplicado, boleta sin DNI, registrado distinto de lo declarado...). Se
    recalcula con cada lectura; `clave` lo identifica entre calculos (tipo +
    periodo + comprobante). Si deja de cumplirse queda vigente=False (resuelto
    solo) con su revision. La revision es de cada estudio (por empresa): manda
    la ultima, con quien y cuando.

    gravedad: "alta" | "media" | "baja". monto: lo que esta en riesgo (IGV del
    credito, total de la boleta, diferencia con el 0621), en soles.
    estado: "abierto" | "corregido" | "justificado" | "no_aplica".
    """
    __tablename__ = "sire_hallazgos"
    __table_args__ = (
        UniqueConstraint("empresa_id", "clave", name="uq_sire_hallazgo_empresa_clave"),
    )

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    clave: Mapped[str] = mapped_column(String(160), nullable=False)
    tipo: Mapped[str] = mapped_column(String(4), nullable=False)  # "H1" ... "H10"
    periodo: Mapped[str] = mapped_column(String(7), nullable=False, index=True)
    libro: Mapped[str] = mapped_column(String(4), nullable=False, default="")
    car_sunat: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    gravedad: Mapped[str] = mapped_column(String(6), nullable=False)
    monto: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    descripcion: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    detalle: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    vigente: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    detectado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    actualizado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    resuelto_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    estado: Mapped[str] = mapped_column(String(12), nullable=False, default="abierto")
    motivo: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    revisado_por_usuario_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=True)
    revisado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SireVersion(Base):
    """
    Ultima lectura de una version del registro de un libro y periodo
    (PLAN_MODULO_SIRE.md, fase D; app/versiones_sire.py): fuente "propuesta"
    (lo que arma SUNAT) o "preliminar" (lo que registro la empresa). Sirve para
    saber si ya se leyo la propuesta de un mes presentado aunque haya venido
    vacia o SUNAT no la haya dado (error), y para mostrar de cuando es cada una.
    Es de lo leido de SUNAT: pasa a la misma empresa en otros estudios.
    """
    __tablename__ = "sire_versiones"
    __table_args__ = (
        UniqueConstraint("empresa_id", "libro", "periodo", "fuente", name="uq_sire_version_empresa_libro_periodo_fuente"),
    )

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    libro: Mapped[str] = mapped_column(String(4), nullable=False)
    periodo: Mapped[str] = mapped_column(String(7), nullable=False)
    fuente: Mapped[str] = mapped_column(String(12), nullable=False)
    leido_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    comprobantes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)


class SireCambio(Base):
    """
    Un cambio del registro del SIRE entre dos lecturas (PLAN_MODULO_SIRE.md,
    fase D, historial de cambios): comprobante agregado, quitado o con montos
    distintos. Solo se anota lo que cambia despues de presentado (el
    preliminar, y la propuesta de un mes ya presentado): mientras el mes esta
    abierto la propuesta cambia todos los dias. antes / despues: base, igv,
    total y periodo del comprobante. cambio "masivo": demasiados cambios de una
    vez (SUNAT cambio el formato, por ejemplo), solo con los conteos.
    """
    __tablename__ = "sire_cambios"

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    libro: Mapped[str] = mapped_column(String(4), nullable=False)
    periodo: Mapped[str] = mapped_column(String(7), nullable=False, index=True)
    fuente: Mapped[str] = mapped_column(String(12), nullable=False)
    cambio: Mapped[str] = mapped_column(String(12), nullable=False)  # agregado | quitado | modificado | masivo
    detectado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    car_sunat: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    tipo_comprobante: Mapped[str] = mapped_column(String(4), nullable=False, default="")
    serie: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    numero: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    doc_contraparte: Mapped[str] = mapped_column(String(15), nullable=False, default="")
    nombre_contraparte: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    antes: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    despues: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class PadronContribuyente(Base):
    """
    Estado y condicion de domicilio de un RUC en el padron reducido de SUNAT
    (PLAN_MODULO_SIRE.md, fase E; app/padrones.py). Se guardan solo los RUC que
    aparecen en los registros del SIRE (contrapartes) y las propias empresas.
    El padron es una foto del dia: `desde` es el primer dia en que lo vimos en su
    estado y condicion actuales y `primera_vez` el primer dia que lo leimos;
    antes de esa fecha no sabemos como estaba (los cambios quedan en
    PadronCambio desde entonces).
    """
    __tablename__ = "padron_contribuyentes"

    ruc: Mapped[str] = mapped_column(String(11), primary_key=True)
    nombre: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    estado: Mapped[str] = mapped_column(String(40), nullable=False, default="")  # ACTIVO, BAJA DE OFICIO...
    condicion: Mapped[str] = mapped_column(String(40), nullable=False, default="")  # HABIDO, NO HABIDO, NO HALLADO...
    desde: Mapped[date] = mapped_column(Date, nullable=False)
    primera_vez: Mapped[date] = mapped_column(Date, nullable=False)
    visto_en: Mapped[date] = mapped_column(Date, nullable=False)


class PadronCambio(Base):
    """Un cambio de estado o condicion de un RUC entre dos lecturas del padron reducido."""
    __tablename__ = "padron_cambios"

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    ruc: Mapped[str] = mapped_column(String(11), nullable=False, index=True)
    fecha: Mapped[date] = mapped_column(Date, nullable=False)
    estado_antes: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    condicion_antes: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    estado: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    condicion: Mapped[str] = mapped_column(String(40), nullable=False, default="")


class PadronLista(Base):
    """
    Un RUC en un padron publico de SUNAT (app/padrones.py::LISTAS): agentes de
    retencion, de percepcion, buenos contribuyentes, sujetos sin capacidad
    operativa (SSCO) y sus vinculados. desde: "A partir del" del padron (o la
    resolucion en SSCO); firme: SSCO, fecha en que la resolucion quedo firme.
    retirado_en: el dia que ya no aparecio en el padron.
    """
    __tablename__ = "padron_listas"

    lista: Mapped[str] = mapped_column(String(24), primary_key=True)
    ruc: Mapped[str] = mapped_column(String(11), primary_key=True)
    nombre: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    desde: Mapped[date | None] = mapped_column(Date, nullable=True)
    firme: Mapped[date | None] = mapped_column(Date, nullable=True)
    resolucion: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    visto_en: Mapped[date] = mapped_column(Date, nullable=False)
    retirado_en: Mapped[date | None] = mapped_column(Date, nullable=True)


class TipoCambio(Base):
    """
    Tipo de cambio del dolar por fecha (app/padrones.py). fuente "sunat": el que
    SUNAT publica cada dia (www.sunat.gob.pe/a/txt/tipoCambio.txt, solo el del
    dia: se guarda desde que existe la fase E). fuente "registros": para fechas
    anteriores, el que repiten los registros del SIRE de varias empresas y
    emisores (votos) para esa fecha; nunca reemplaza al de SUNAT.
    """
    __tablename__ = "tipos_cambio"

    fecha: Mapped[date] = mapped_column(Date, primary_key=True)
    compra: Mapped[float | None] = mapped_column(Float, nullable=True)
    venta: Mapped[float] = mapped_column(Float, nullable=False)
    fuente: Mapped[str] = mapped_column(String(10), nullable=False)  # sunat | registros
    votos: Mapped[int | None] = mapped_column(Integer, nullable=True)
    leido_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)


class PadronDescarga(Base):
    """La ultima lectura de cada padron (app/padrones.py): para mostrar "padrones al ..." y sus errores."""
    __tablename__ = "padron_descargas"

    fuente: Mapped[str] = mapped_column(String(24), primary_key=True)
    leido_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    filas: Mapped[int | None] = mapped_column(Integer, nullable=True)
    intento_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    error: Mapped[str | None] = mapped_column(String(300), nullable=True)


class ConsultaDeudasJob(Base):
    """Cola/bitacora de lecturas de "Valores pendientes de pago" de una empresa."""
    __tablename__ = "consulta_deudas_jobs"

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    solicitado_por: Mapped[str | None] = mapped_column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=True)
    estado: Mapped[str] = mapped_column(String(20), default="pendiente", nullable=False, index=True)
    etapa: Mapped[str | None] = mapped_column(String(30), nullable=True)
    valores_vigentes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    valores_nuevos: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # Si esta lectura tambien leyo los embargos notificados: la primera que lo
    # hace es la linea base de embargos (no se avisa lo que ya existia).
    embargos_leidos: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    iniciado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finalizado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    # Datos por RUC (app/datos_por_ruc.py): True si no la hizo un robot propio, sino que se
    # copio la lectura de la misma empresa (mismo RUC) en otro estudio.
    compartida: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    empresa: Mapped["Empresa"] = relationship(back_populates="consulta_deudas_jobs")


class ValorDeuda(Base):
    """
    Un valor (Orden de Pago, Resolucion de Multa/Determinacion...) tal como
    lo lista SUNAT en Revision de mis deudas > Consulta valores pendientes de
    pago. Nunca se borra: cuando deja de aparecer en la consulta (pagado,
    fraccionado, anulado...) queda vigente=False con la fecha en
    ya_no_aparece_desde, para que la empresa tenga su historial de deudas.

    historial: lista de eventos [{"fecha", "evento", "detalle"}] -- "nuevo",
    "cambio_etapa", "cambio_saldo", "ya_no_aparece", "reaparecio".
    """
    __tablename__ = "valores_deuda"
    __table_args__ = (
        UniqueConstraint("empresa_id", "num_valor", name="uq_valor_deuda_empresa_numero"),
    )

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    num_valor: Mapped[str] = mapped_column(String(20), nullable=False)
    tipo: Mapped[str] = mapped_column(String(10), nullable=False, default="")  # OP, RM, RD...
    tipo_descripcion: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    periodo: Mapped[str] = mapped_column(String(7), nullable=False, default="")  # "YYYY-MM"
    cod_tributo: Mapped[str] = mapped_column(String(10), nullable=False, default="")
    tributo: Mapped[str] = mapped_column(String(150), nullable=False, default="")
    fecha_emision: Mapped[date | None] = mapped_column(Date, nullable=True)
    fecha_notificacion: Mapped[date | None] = mapped_column(Date, nullable=True)
    estado: Mapped[str] = mapped_column(String(60), nullable=False, default="")
    etapa_cod: Mapped[str] = mapped_column(String(5), nullable=False, default="")
    etapa: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    etapa_alterna: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    en_cobranza_coactiva: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    num_expediente_coactivo: Mapped[str | None] = mapped_column(String(25), nullable=True)
    monto_tributo: Mapped[float] = mapped_column(Float, nullable=False, default=0)  # importe original
    tributo_pendiente: Mapped[float] = mapped_column(Float, nullable=False, default=0)  # sin intereses
    interes: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    saldo_total: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    saldo_exigible: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    vigente: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    detectado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    visto_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    ya_no_aparece_desde: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    historial: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    # False = todavia hay que mostrarlo en la ventana de "valores nuevos" al
    # entrar a la app (mismo patron que MensajeBuzon.notificado_popup). Los
    # de la primera lectura de cada empresa nacen en True: son la linea base,
    # no deudas nuevas.
    notificado_popup: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    empresa: Mapped["Empresa"] = relationship(back_populates="valores_deuda")


class EmbargoNotificado(Base):
    """
    Embargo (en forma de retencion a un tercero: banco, cliente...) tal como
    lo lista SUNAT en Consultas de Cobranza > Consulta de Embargos
    Notificados. Se lee junto con los valores pendientes. Nunca se borra;
    "activo" = estado distinto de Levantado.
    """
    __tablename__ = "embargos_notificados"
    __table_args__ = (UniqueConstraint("empresa_id", "rc_embargo", name="uq_embargo_empresa_rc"),)

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    rc_embargo: Mapped[str] = mapped_column(String(25), nullable=False)
    ruc_tercero: Mapped[str] = mapped_column(String(15), nullable=False, default="")
    nombre_tercero: Mapped[str] = mapped_column(String(150), nullable=False, default="")
    fecha_registro: Mapped[date | None] = mapped_column(Date, nullable=True)
    fecha_notificacion: Mapped[date | None] = mapped_column(Date, nullable=True)
    estado: Mapped[str] = mapped_column(String(60), nullable=False, default="")
    monto_embargado: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    monto_entregado: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    monto_pendiente: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    rc_levantamiento: Mapped[str | None] = mapped_column(String(25), nullable=True)
    fecha_levantamiento: Mapped[date | None] = mapped_column(Date, nullable=True)
    imposibilidad: Mapped[str] = mapped_column(String(150), nullable=False, default="")
    detectado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    visto_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)

    empresa: Mapped["Empresa"] = relationship(back_populates="embargos")


class RecCoactiva(Base):
    """
    Resolucion de Ejecucion Coactiva (REC) tal como la lista SUNAT en
    Revision de mis deudas > Valores > Consulta de REC. num_rec es el mismo
    numero que ValorDeuda.num_expediente_coactivo, asi se cruza con la deuda.
    """
    __tablename__ = "recs_coactiva"
    __table_args__ = (UniqueConstraint("empresa_id", "num_rec", name="uq_rec_empresa_numero"),)

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    num_rec: Mapped[str] = mapped_column(String(25), nullable=False)
    dependencia: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    estado: Mapped[str] = mapped_column(String(60), nullable=False, default="")
    fecha_emision: Mapped[date | None] = mapped_column(Date, nullable=True)
    fecha_notificacion: Mapped[date | None] = mapped_column(Date, nullable=True)
    actualizado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)

    empresa: Mapped["Empresa"] = relationship(back_populates="recs")


class ConsultaDeclaracionesJob(Base):
    """Cola/bitacora de lecturas de la Consulta general de declaraciones y pagos de una empresa."""
    __tablename__ = "consulta_declaraciones_jobs"

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    solicitado_por: Mapped[str | None] = mapped_column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=True)
    estado: Mapped[str] = mapped_column(String(20), default="pendiente", nullable=False, index=True)
    etapa: Mapped[str | None] = mapped_column(String(30), nullable=True)
    formularios_leidos: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    iniciado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finalizado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    # Datos por RUC (app/datos_por_ruc.py): True si no la hizo un robot propio, sino que se
    # copio la lectura de la misma empresa (mismo RUC) en otro estudio.
    compartida: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    empresa: Mapped["Empresa"] = relationship(back_populates="consulta_declaraciones_jobs")


class ConsultaRxhJob(Base):
    """Cola/bitacora de lecturas de los recibos por honorarios RECIBIDOS por una empresa en un periodo (obligacion PLAME)."""
    __tablename__ = "consulta_rxh_jobs"

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    solicitado_por: Mapped[str | None] = mapped_column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=True)
    periodo: Mapped[str] = mapped_column(String(7), nullable=False)  # "YYYY-MM"
    estado: Mapped[str] = mapped_column(String(20), default="pendiente", nullable=False, index=True)
    etapa: Mapped[str | None] = mapped_column(String(30), nullable=True)
    recibos_leidos: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    iniciado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finalizado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    # Datos por RUC (app/datos_por_ruc.py): True si no la hizo un robot propio, sino que se
    # copio la lectura de la misma empresa (mismo RUC) en otro estudio.
    compartida: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class ReciboHonorario(Base):
    """
    Recibo por honorarios (o nota de credito / otro ingreso de 4ta) que la
    empresa RECIBIO, leido de SUNAT (Menu SOL > Consulta Receptor). periodo =
    mes de la fecha de emision. Un RH vigente obliga a presentar la PLAME.
    """
    __tablename__ = "recibos_honorarios"
    __table_args__ = (UniqueConstraint("empresa_id", "doc_emisor", "tipo", "numero", name="uq_recibo_honorario"),)

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    periodo: Mapped[str] = mapped_column(String(7), nullable=False, index=True)
    fecha_emision: Mapped[date | None] = mapped_column(Date, nullable=True)
    tipo: Mapped[str] = mapped_column(String(10), nullable=False)  # RH | NC | otros
    numero: Mapped[str] = mapped_column(String(30), nullable=False)
    estado: Mapped[str] = mapped_column(String(30), nullable=False)  # NO ANULADO | ANULADO | REVERTIDO
    doc_emisor: Mapped[str] = mapped_column(String(15), nullable=False)
    nombre_emisor: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    moneda: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    renta_bruta: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    retencion: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    renta_neta: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    pendiente_pago: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    actualizado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)


class DeclaracionSunat(Base):
    """
    Un formulario presentado ante SUNAT tal como lo lista "Consulta general de
    declaraciones y pagos" por periodo tributario: declaraciones (0621
    IGV-Renta, 0601 PLAME...) y pagos (boletas 1662, 1661...). Alimenta la
    pestana "Declaracion mensual" de Cumplimiento.
    """
    __tablename__ = "declaraciones_sunat"
    __table_args__ = (
        UniqueConstraint("empresa_id", "formulario", "num_orden", "cod_tributo", name="uq_declaracion_empresa_form_orden"),
    )

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    periodo: Mapped[str] = mapped_column(String(7), nullable=False, index=True)  # "YYYY-MM"
    formulario: Mapped[str] = mapped_column(String(6), nullable=False)  # "0621", "0601", "1662"...
    num_orden: Mapped[str] = mapped_column(String(20), nullable=False)
    descripcion: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    fecha_presentacion: Mapped[date | None] = mapped_column(Date, nullable=True)
    banco: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    cod_tributo: Mapped[str] = mapped_column(String(10), nullable=False, default="")
    importe_pagado: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    actualizado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)

    empresa: Mapped["Empresa"] = relationship(back_populates="declaraciones")


class ConsultaDetraccionesJob(Base):
    """
    Busqueda en "Consulta de Pago de Detracciones" con los criterios que eligio
    el usuario (fechas de pago o periodo, tipo de cuenta, tipo de pago).
    """
    __tablename__ = "consulta_detracciones_jobs"

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    solicitado_por: Mapped[str | None] = mapped_column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=True)
    estado: Mapped[str] = mapped_column(String(20), default="pendiente", nullable=False, index=True)
    etapa: Mapped[str | None] = mapped_column(String(30), nullable=True)
    fecha_desde: Mapped[date | None] = mapped_column(Date, nullable=True)
    fecha_hasta: Mapped[date | None] = mapped_column(Date, nullable=True)
    periodo: Mapped[str | None] = mapped_column(String(7), nullable=True)  # "YYYY-MM"
    tipos_cuenta: Mapped[str] = mapped_column(String(20), nullable=False, default="1")  # "1,2,3"
    tipos_pago: Mapped[str] = mapped_column(String(80), nullable=False, default="pagosIndividuales")
    # "manual" (boton Buscar en SUNAT), "carga_inicial" (historial desde 2022) o
    # "semanal" (lo nuevo desde la marca de avance). Las dos automaticas mueven
    # la DetraccionCobertura de la empresa.
    modo: Mapped[str] = mapped_column(String(20), nullable=False, default="manual")
    depositos_leidos: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    iniciado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finalizado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    # Datos por RUC (app/datos_por_ruc.py): True si no la hizo un robot propio, sino que se
    # copio la lectura de la misma empresa (mismo RUC) en otro estudio.
    compartida: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    empresa: Mapped["Empresa"] = relationship(back_populates="consulta_detracciones_jobs")


class DetraccionCobertura(Base):
    """
    Marca de avance del historial de detracciones de una empresa: todos los
    depositos con fecha de pago entre `desde` y `hasta` ya estan guardados
    (todas las cuentas, pagos individuales y masivos). Se busca por fecha de
    pago, no por periodo, para no perder los pagados tarde (p. ej. hoy un
    deposito del periodo 05/2025).
    """
    __tablename__ = "detracciones_cobertura"

    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), primary_key=True)
    desde: Mapped[date] = mapped_column(Date, nullable=False)
    hasta: Mapped[date] = mapped_column(Date, nullable=False)
    carga_completa: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    actualizado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)


class DetraccionPago(Base):
    """
    Un deposito de detraccion (SPOT) tal como lo lista SUNAT: los que la
    empresa recibio en su cuenta del Banco de la Nacion (es el proveedor) y
    los que hizo a sus proveedores (es el adquiriente). Se acumula: cada
    busqueda agrega o actualiza, nunca borra.
    """
    __tablename__ = "detracciones_pagos"
    __table_args__ = (
        UniqueConstraint("empresa_id", "num_constancia", "tipo_cuenta", name="uq_detraccion_empresa_constancia"),
    )

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    num_constancia: Mapped[str] = mapped_column(String(40), nullable=False)
    tipo_cuenta: Mapped[str] = mapped_column(String(2), nullable=False, default="1")
    num_cuenta: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    fecha_pago: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    periodo: Mapped[str] = mapped_column(String(7), nullable=False, default="", index=True)
    tipo_comprobante: Mapped[str] = mapped_column(String(4), nullable=False, default="")
    serie: Mapped[str] = mapped_column(String(10), nullable=False, default="")
    numero: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    ruc_proveedor: Mapped[str] = mapped_column(String(15), nullable=False, default="")
    proveedor: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    tipo_doc_adquiriente: Mapped[str] = mapped_column(String(4), nullable=False, default="")
    doc_adquiriente: Mapped[str] = mapped_column(String(15), nullable=False, default="")
    adquiriente: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    tipo_operacion: Mapped[str] = mapped_column(String(4), nullable=False, default="")
    tipo_bien: Mapped[str] = mapped_column(String(4), nullable=False, default="")
    monto: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    num_pago: Mapped[str] = mapped_column(String(30), nullable=False, default="")
    num_presentacion: Mapped[str] = mapped_column(String(30), nullable=False, default="")
    origen: Mapped[str] = mapped_column(String(60), nullable=False, default="")
    tipo_pago: Mapped[str] = mapped_column(String(30), nullable=False, default="pagosIndividuales")
    actualizado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)

    empresa: Mapped["Empresa"] = relationship(back_populates="detracciones")


class CanarioCheck(Base):
    """
    Fase 3 (confiabilidad/observabilidad): bitacora de cada chequeo
    "canario" -- un login de prueba contra una cuenta controlada
    (Empresa.es_canario=True), disparado periodicamente por el scheduler
    (ver app.scheduler_job.ejecutar_chequeo_canario), SEPARADO de las
    consultas normales de los tenants. El objetivo es medir la salud del
    login a SUNAT de forma proactiva -- que el equipo se entere de un
    cambio en el portal de SUNAT por este chequeo, no por el reclamo de un
    cliente (como paso una vez con la automatizacion original).
    """
    __tablename__ = "canario_checks"

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    ejecutado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False, index=True)
    exito: Mapped[bool] = mapped_column(Boolean, nullable=False, index=True)
    duracion_seg: Mapped[float | None] = mapped_column(Float, nullable=True)
    # "flujo1" | "flujo2" | "sin_flujo" -- que pantalla post-login mostro
    # SUNAT esta vez (ver web_navigation._click_condicional). Cambios en la
    # distribucion de estos valores a lo largo del tiempo son una señal
    # temprana de que SUNAT esta modificando su portal, incluso antes de
    # que algo se rompa del todo.
    flujo_detectado: Mapped[str | None] = mapped_column(String(20), nullable=True)
    error: Mapped[str | None] = mapped_column(String(1000), nullable=True)

    empresa: Mapped["Empresa"] = relationship(back_populates="canario_checks")


class CronogramaVencimiento(Base):
    """
    Cronogramas oficiales de SUNAT por ultimo digito de RUC (RS 281-2022,
    vigente de forma permanente desde 2023 -- SUNAT solo republica la tabla
    cada ejercicio en una URL predecible, no cambia la regla). Una fila por
    (periodo_tributario, grupo, tipo): el "grupo" es la columna de la tabla
    oficial segun el ultimo digito del RUC -- "0", "1", "2_3", "4_5", "6_7",
    "8_9" -- o "buenos_contribuyentes" para la columna "BUENOS
    CONTRIBUYENTES y UESP".

    tipo:
      - "mensual" (default): cronograma de Obligaciones Mensuales (Anexo I)
        -- cubre tanto la declaracion de IGV-Renta (PDT/F.621) como PLAME
        (F.601), no hay cronogramas separados para esas dos. Se llena via
        app.cronograma_sunat.sincronizar_cronograma().
      - "sire": cronograma de Atraso de los Registros Electronicos (Anexo
        II) -- fecha maxima para registrar Compras y Ventas e Ingresos
        Electronicos del periodo, SIEMPRE unas semanas despues que la
        fecha "mensual" del mismo periodo+grupo (son dos obligaciones
        distintas, dos filas distintas). Se llena via
        app.cronograma_sire.sincronizar_cronograma_sire().
    """
    __tablename__ = "cronograma_vencimientos"
    __table_args__ = (
        UniqueConstraint("periodo_tributario", "grupo", "tipo", name="uq_cronograma_periodo_grupo_tipo"),
    )

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    # Periodo tributario que se declara, formato "YYYY-MM" (ej "2026-01" =
    # Ene-2026). NO es la fecha de vencimiento -- esa es fecha_vencimiento.
    periodo_tributario: Mapped[str] = mapped_column(String(7), nullable=False, index=True)
    grupo: Mapped[str] = mapped_column(String(30), nullable=False)
    tipo: Mapped[str] = mapped_column(String(20), default="mensual", nullable=False)
    fecha_vencimiento: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    actualizado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)


class EmpresaObligacion(Base):
    """
    Modulo de Tareas/Agenda: que obligaciones RECURRENTES tiene una empresa
    ademas del cronograma general de IGV-Renta/PLAME (que aplica solo con
    estar activa, automatico -- ver cronograma_sunat.py). No todas las
    empresas tienen trabajadores en planilla, ni todas son empleadoras
    afiliadas a AFP, ni todas reportan a la SBS -- aca es donde se marca
    cuales le corresponden a cada una, y con que regla se calcula su
    vencimiento.

    regla_vencimiento:
      - "cronograma_sunat": Planilla, AFP e IGV-Renta comparten EXACTAMENTE
        el mismo cronograma por ultimo digito de RUC que ya usa
        cronograma_sunat.py (Planilla/AFP porque se declaran juntas dentro
        de la PLAME -- confirmado: incluye remuneraciones + aportes AFP/
        ONP/EsSalud/renta 5ta en un solo envio -- e IGV-Renta porque ES ese
        mismo cronograma general) -- no hace falta guardar una fecha
        aparte, se reusa esa tabla.
      - "cronograma_sire": mismo esquema que "cronograma_sunat" (por
        ultimo digito de RUC) pero contra la tabla del cronograma de
        Atraso de Registros Electronicos (CronogramaVencimiento.tipo=
        "sire") -- fecha maxima para registrar Compras/Ventas e Ingresos
        Electronicos, siempre distinta (mas tardia) que la fecha de
        declaracion mensual del mismo periodo. Ver app.cronograma_sire.
      - "dia_fijo_mes": vence un dia fijo de cada mes (columna dia_fijo).
      - "dia_fijo_anual": vence un dia y mes fijo de cada anio (columnas
        dia_fijo + mes_fijo) -- para obligaciones que se repiten una vez
        al anio, no todos los meses (ej. una declaracion jurada anual con
        vencimiento fijo el 15/02).
      - "manual": sin regla automatica -- para reportes SBS, cuyo plazo
        varia mucho segun el tipo de reporte (desde horas hasta dias
        habiles, confirmado investigando) y no sigue ningun cronograma
        fijo. El usuario carga la fecha de vencimiento a mano cada vez.

    meses_activos: filtro OPCIONAL de meses (texto, numeros de mes 1-12
      separados por coma, ej. "5,11") que restringe EN QUE MESES del anio
      se genera la tarea -- se usa junto con "cronograma_sunat" o
      "dia_fijo_mes" (esas dos reglas ya calculan bien la fecha; este
      filtro solo decide en que meses corresponde generarla). None/vacio
      = todos los meses (default, compatible con lo que ya existia antes
      de este campo). Cubre cualquier periodicidad -- bimestral,
      trimestral, semestral, personalizada -- sin necesitar una regla
      nueva por cada caso:
        - CTS (deposito semestral, 15 de mayo y 15 de noviembre):
          regla_vencimiento="dia_fijo_mes", dia_fijo=15,
          meses_activos="5,11".
        - ITAN pagado en 9 cuotas (abril a diciembre, mismo cronograma
          por RUC que IGV-Renta/PLAME): regla_vencimiento="cronograma_sunat",
          meses_activos="4,5,6,7,8,9,10,11,12".
      No se usa junto con "dia_fijo_anual" (esa regla ya trae su propio
      mes fijo via mes_fijo) ni con "manual" (no calcula fecha).
    """
    __tablename__ = "empresa_obligaciones"
    __table_args__ = (
        UniqueConstraint("empresa_id", "tipo", "nombre", name="uq_empresa_obligacion_tipo_nombre"),
    )

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    # "igv_renta" | "planilla" | "afp" | "sbs" | "cts" | "itan" | "sire" | "otro"
    tipo: Mapped[str] = mapped_column(String(30), nullable=False)
    nombre: Mapped[str] = mapped_column(String(200), nullable=False)
    activa: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    regla_vencimiento: Mapped[str] = mapped_column(String(30), nullable=False, default="manual")
    dia_fijo: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Solo para regla_vencimiento="dia_fijo_anual" -- mes (1-12) en el que
    # cae el vencimiento cada anio. None para las demas reglas.
    mes_fijo: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Filtro opcional de meses (ver docstring de la clase) -- "5,11" para
    # CTS, "4,5,...,12" para ITAN en 9 cuotas, etc. None = todos los meses.
    meses_activos: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # Prioridad por defecto de las tareas que genere esta obligacion --
    # baja|media|alta|urgente, mismo vocabulario que TareaObligacion.prioridad
    # (ver esa clase). Se copia a cada TareaObligacion en el momento de
    # generarla (app.tareas.generar_tareas_mes); cambiarla despues no
    # reescribe las tareas ya generadas, solo aplica a las nuevas.
    prioridad: Mapped[str] = mapped_column(String(20), default="media", nullable=False)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)

    empresa: Mapped["Empresa"] = relationship(back_populates="obligaciones")
    tareas: Mapped[list["TareaObligacion"]] = relationship(back_populates="obligacion", cascade="all, delete-orphan")


class TareaObligacion(Base):
    """
    Modulo de Tareas/Agenda: una tarea concreta con fecha limite -- generada
    automaticamente a partir de una EmpresaObligacion (planilla/AFP via el
    cronograma SUNAT, o una regla de dia fijo), o creada suelta a mano
    (empresa_obligacion_id=None) para pendientes puntuales tipo "responder
    esquela de SUNAT" o un reporte SBS con su fecha cargada a mano.
    """
    __tablename__ = "tarea_obligaciones"
    __table_args__ = (
        UniqueConstraint("empresa_obligacion_id", "periodo", name="uq_tarea_obligacion_periodo"),
    )

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    empresa_obligacion_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False), ForeignKey("empresa_obligaciones.id"), nullable=True, index=True
    )
    # De que notificacion del buzon nacio esta tarea, si nacio de una (el
    # usuario decide crearla desde el detalle de un mensaje puntual, con la
    # fecha real que diga el documento -- el sistema nunca inventa un plazo
    # legal). Unique: una notificacion genera como maximo una tarea, para
    # que el boton "Crear tarea" del mensaje se pueda convertir en "Ver
    # tarea" sin duplicar si se aprieta mas de una vez.
    mensaje_buzon_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False), ForeignKey("mensajes_buzon.id"), nullable=True, unique=True
    )
    titulo: Mapped[str] = mapped_column(String(300), nullable=False)
    tipo: Mapped[str] = mapped_column(String(30), nullable=False)  # planilla|afp|sbs|otro|manual|notificacion
    periodo: Mapped[str | None] = mapped_column(String(7), nullable=True)  # "2026-08", None si no aplica
    fecha_vencimiento: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    # Fecha de vencimiento tal como se creo la tarea (calculada por el
    # cronograma, o la que se cargo a mano la primera vez) -- se setea UNA
    # SOLA VEZ al crear y nunca se vuelve a tocar, para poder detectar que
    # una tarea fue "aplazada" comparandola contra fecha_vencimiento (que
    # si cambia cuando se edita). None en tareas de regla "manual" sin
    # fecha inicial.
    fecha_vencimiento_original: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    estado: Mapped[str] = mapped_column(String(20), default="pendiente", nullable=False, index=True)  # pendiente|completado|no_aplica
    prioridad: Mapped[str] = mapped_column(String(20), default="media", nullable=False)  # baja|media|alta|urgente
    proceso: Mapped[str] = mapped_column(String(20), default="manual", nullable=False)  # automatica|manual
    fecha_completado: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Cuando la tarea se dio por completada sola porque SUNAT ya registra la
    # declaracion (0621/0601) o el SIRE presentado -- ver
    # app.tareas.sincronizar_tareas_con_sunat. Si despues alguien la reabre a
    # mano, no se vuelve a completar sola.
    verificado_sunat_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Tareas creadas solas por una deuda o un embargo nuevo en SUNAT:
    # "valor:<num_valor>" / "embargo:<rc_embargo>" -- sirve para completarlas
    # solas cuando el valor deja de figurar o el embargo se levanta.
    referencia_sunat: Mapped[str | None] = mapped_column(String(60), nullable=True, index=True)
    observaciones: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    # Cuando se le mando el correo de "vence pronto" -- None todavia no se
    # envio. Evita reenviar el mismo aviso cada dia mientras siga pendiente
    # dentro de la ventana de recordatorio (ver
    # scheduler_job.enviar_recordatorios_vencimiento).
    recordatorio_enviado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)

    empresa: Mapped["Empresa"] = relationship(back_populates="tareas")
    obligacion: Mapped["EmpresaObligacion | None"] = relationship(back_populates="tareas")
    mensaje: Mapped["MensajeBuzon | None"] = relationship()


class InvitacionUsuario(Base):
    """
    Invitacion para sumar un usuario adicional al MISMO tenant -- a
    diferencia de /auth/registro (siempre crea un tenant nuevo), esto es
    la puerta de entrada para que un cliente con varios usuarios (ej. un
    estudio contable con un socio + un asistente) los conecte a la misma
    cuenta en vez de terminar con un tenant por persona.

    No hay una restriccion UNIQUE de (tenant_id, email) a proposito: una
    invitacion cancelada o expirada no debe bloquear una nueva invitacion
    al mismo email despues -- eso se valida en el router, revisando si ya
    hay una invitacion pendiente (usado_en/cancelado_en ambos None y
    todavia no expiro) antes de crear una nueva.
    """
    __tablename__ = "invitaciones_usuario"

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    tenant_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("tenants.id"), nullable=False, index=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    token: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    invitado_por_usuario_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=False)
    # Rol con el que se creara el Usuario final al aceptar (ver
    # aceptar_invitacion en routers/invitaciones.py) -- antes quedaba
    # hardcodeado a "miembro", el admin que invita ahora lo elige.
    rol: Mapped[str] = mapped_column(String(20), default="miembro", nullable=False)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    expira_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    usado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    tenant: Mapped["Tenant"] = relationship()
    empresas_asignadas: Mapped[list["InvitacionUsuarioEmpresa"]] = relationship(
        cascade="all, delete-orphan"
    )


class InvitacionUsuarioEmpresa(Base):
    """
    Empresas que el admin elige para la cartera del invitado (solo aplica
    si la invitacion es de rol "miembro" -- un "admin" ve todas las
    empresas del tenant igual, ver acceso.py, asi que no hace falta
    guardar nada aca para ese caso). Se aplican de una sola vez sobre
    Empresa.asignado_a_usuario_id recien se acepta la invitacion (ver
    aceptar_invitacion) -- hasta entonces son solo una intencion pendiente.
    """
    __tablename__ = "invitaciones_usuario_empresas"

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    invitacion_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("invitaciones_usuario.id", ondelete="CASCADE"), nullable=False, index=True
    )
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False)


class ConfiguracionSistema(Base):
    """
    Fase 5: "panel maestro" -- ajustes operativos GLOBALES (no por tenant,
    todos comparten el mismo scraper/worker), editables desde el tablero
    por el equipo de la plataforma (ver deps.get_staff_actual) sin necesitar
    redeploy para cambiar un numero. Antes de esto, limite_mensajes/
    espaciado/concurrencia_maxima solo se podian tocar editando variables
    de entorno y reiniciando los contenedores.

    Fila unica (id fijo "global") -- no hace falta una tabla clave/valor
    generica para 4 numeros. Ver app.rate_limit para como se leen estos
    valores en tiempo real (con fallback a las variables de entorno de
    siempre si esta fila todavia no existe) y donde se usa cada uno:
      - limite_mensajes_por_consulta: cuantos mensajes del Buzon de
        Notificaciones lee como maximo cada consulta (adapter.consultar_buzon).
      - espaciado_seg_entre_consultas: segundos entre cada empresa de una
        tanda (chequeo nocturno, "Consultar todas", importacion masiva).
      - concurrencia_maxima: cuantas sesiones de Selenium contra SUNAT
        pueden correr en paralelo en todo el sistema.
      - segundos_entre_consultas_mismo_ruc: minimo entre dos consultas de
        LA MISMA empresa (rate_limit.verificar_limite_ruc).

    Punto 6 (horario de chequeo automatico, hora UTC): chequeo1_hora/minuto
    y chequeo2_hora/minuto reemplazan a las variables de entorno
    CHEQUEO1_HORA_UTC/CHEQUEO2_HORA_UTC como fuente de verdad -- ver
    app.rate_limit.horarios_chequeo() y scheduler_entry.py, que relee esta
    fila cada pocos minutos y reprograma el cron job en caliente sin
    reiniciar el contenedor. Los defaults de abajo son los mismos horarios
    que ya estaban hardcodeados (16:00 y 00:30 UTC = 11:00 y 19:30 Peru).
    """
    __tablename__ = "configuracion_sistema"

    id: Mapped[str] = mapped_column(String(20), primary_key=True, default=lambda: "global")
    limite_mensajes_por_consulta: Mapped[int] = mapped_column(Integer, default=20, nullable=False)
    espaciado_seg_entre_consultas: Mapped[int] = mapped_column(Integer, default=45, nullable=False)
    concurrencia_maxima: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    segundos_entre_consultas_mismo_ruc: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    chequeo1_hora: Mapped[int] = mapped_column(Integer, default=16, nullable=False)
    chequeo1_minuto: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    chequeo2_hora: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    chequeo2_minuto: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    actualizado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)
    actualizado_por_usuario_id: Mapped[str | None] = mapped_column(
        UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=True
    )


class LiquidacionEmpresa(Base):
    """
    Liquidacion en vivo (Etapa 1): una fila por empresa que un admin activo
    alguna vez. Guarda si esta activa, su regimen tributario y las
    credenciales de la API del SIRE (client_id + client_secret cifrado con
    el mismo esquema que la clave SOL; el usuario y la clave SOL salen de
    CredencialSol). Solo el responsable asignado cambia las credenciales.

    regimen: "general" | "mype" | "especial" | "agrario" | "amazonia" | None.
    regimen_origen: "pagos" (sugerido por el codigo de tributo de sus pagos
    de Renta) | "manual".
    api_estado: "sin_configurar" | "sin_probar" | "ok" | "error".
    """
    __tablename__ = "liquidacion_empresas"

    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), primary_key=True)
    activa: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    activada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    activada_por_usuario_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=True)
    regimen: Mapped[str | None] = mapped_column(String(20), nullable=True)
    regimen_origen: Mapped[str | None] = mapped_column(String(10), nullable=True)
    api_client_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    api_secret_cifrado: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    api_dek_cifrada: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    api_estado: Mapped[str] = mapped_column(String(20), default="sin_configurar", nullable=False)
    api_mensaje: Mapped[str | None] = mapped_column(String(500), nullable=True)
    api_probado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sire_periodos: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actualizado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)


class LiquidacionEvento(Base):
    """Registro de cambios de la Liquidacion en vivo: quien hizo que y cuando."""
    __tablename__ = "liquidacion_eventos"

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    usuario_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=True)
    accion: Mapped[str] = mapped_column(String(40), nullable=False)
    detalle: Mapped[str | None] = mapped_column(String(500), nullable=True)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)


# --- Liquidacion en vivo: piloto de octubre 2026 (PLAN_LIQUIDACION_EN_VIVO.md, Bloque 0) ---
# Todo se lee de SUNAT en solo lectura. Montos en soles con decimales tal como
# vienen; el redondeo a soles enteros (parametro 4.3) se hace al calcular.


class LiquidacionLectura(Base):
    """
    Bitacora de cada lectura de una fuente para la Liquidacion en vivo, mismo
    patron que las demas consultas (estado / etapa / error).

    fuente: "declaraciones" (0621 por los servicios de Mis Declaraciones y
    Pagos) | "sire" (propuesta por la API oficial) | "retenciones" |
    "percepciones" (comprobantes recibidos, Menu SOL) | "aduanas"
    (Liquidaciones de Cobranza, consulta publica) | "cuenta_control".
    """
    __tablename__ = "liquidacion_lecturas"

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    solicitado_por: Mapped[str | None] = mapped_column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=True)
    fuente: Mapped[str] = mapped_column(String(20), nullable=False)
    periodo_desde: Mapped[str | None] = mapped_column(String(7), nullable=True)  # "YYYY-MM"
    periodo_hasta: Mapped[str | None] = mapped_column(String(7), nullable=True)
    estado: Mapped[str] = mapped_column(String(20), default="pendiente", nullable=False, index=True)
    etapa: Mapped[str | None] = mapped_column(String(30), nullable=True)
    registros_leidos: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    iniciado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finalizado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    # Datos por RUC (app/datos_por_ruc.py): True si no la hizo un robot propio, sino que se
    # copio la lectura de la misma empresa (mismo RUC) en otro estudio.
    compartida: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class LiquidacionDeclaracion(Base):
    """
    Un 0621 presentado, con todas sus casillas tal como las devuelve
    factoriaDetalleFormulario ({"100": 1186202.0, "184": 55213.0, ...}).
    Una fila por numero de orden: la original y cada rectificatoria. Para un
    periodo manda la ultima presentada (vigente=True, parametro CA7).
    """
    __tablename__ = "liquidacion_declaraciones"
    __table_args__ = (
        UniqueConstraint("empresa_id", "num_orden", name="uq_liq_declaracion_empresa_orden"),
    )

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    periodo: Mapped[str] = mapped_column(String(7), nullable=False, index=True)  # "YYYY-MM"
    num_orden: Mapped[str] = mapped_column(String(20), nullable=False)
    rectificatoria: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    fecha_presentacion: Mapped[date | None] = mapped_column(Date, nullable=True)
    casillas: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    vigente: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    leido_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)


class LiquidacionComprobante(Base):
    """
    Un comprobante del Registro de Ventas (RVIE) o de Compras (RCE) del SIRE,
    leido por la API oficial. car_sunat es la clave unica que SUNAT le da a
    cada comprobante en el registro. fuente: "propuesta" | "preliminar" |
    "presentado" (parametro 3.3: manda el presentado, luego el preliminar,
    luego la propuesta).

    Ventas: base_gravada / igv son "BI Gravada" / "IGV / IPM" y
    descuento_base / descuento_igv los "Dscto". Compras: base_gravada / igv
    son los "DG" (destinados a ventas gravadas) y los destinados a gravadas y
    no gravadas van en base_dgng / igv_dgng. La fila completa queda en datos
    por si una columna hace falta despues.
    """
    __tablename__ = "liquidacion_comprobantes"
    __table_args__ = (
        UniqueConstraint("empresa_id", "libro", "fuente", "car_sunat", name="uq_liq_comprobante_empresa_libro_fuente_car"),
    )

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    periodo: Mapped[str] = mapped_column(String(7), nullable=False, index=True)
    libro: Mapped[str] = mapped_column(String(4), nullable=False)  # "RVIE" | "RCE"
    fuente: Mapped[str] = mapped_column(String(12), nullable=False)
    car_sunat: Mapped[str] = mapped_column(String(40), nullable=False)
    fecha_emision: Mapped[date | None] = mapped_column(Date, nullable=True)
    tipo_comprobante: Mapped[str] = mapped_column(String(4), nullable=False, default="")
    serie: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    numero: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    doc_contraparte: Mapped[str] = mapped_column(String(15), nullable=False, default="")
    nombre_contraparte: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    base_gravada: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    igv: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    descuento_base: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    descuento_igv: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    base_dgng: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    igv_dgng: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    no_gravado: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    exportacion: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    total: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    moneda: Mapped[str] = mapped_column(String(3), nullable=False, default="PEN")
    detraccion: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    dam: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    datos: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    leido_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)


class LiquidacionRetencionPercepcion(Base):
    """
    Una retencion o percepcion de IGV que le hicieron a la empresa.

    origen: "comprobante" (comprobante electronico recibido, Menu SOL
    11.5.8.1.2 / 11.5.7.1.2) | "aduanas" (Liquidacion de Cobranza tipo 0038,
    consulta publica). documento: serie-numero del comprobante o numero de la
    LC. periodo: mes en que cuenta (parametros 3.5 y 3.6: emision del
    comprobante; en aduanas, fecha de liquidacion). Los revertidos y las LC
    pendientes no cuentan (3.5, 3.7) pero se guardan.
    """
    __tablename__ = "liquidacion_retenciones_percepciones"
    __table_args__ = (
        UniqueConstraint("empresa_id", "tipo", "origen", "ruc_agente", "documento", name="uq_liq_retper_empresa_documento"),
    )

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    tipo: Mapped[str] = mapped_column(String(10), nullable=False)  # "retencion" | "percepcion"
    origen: Mapped[str] = mapped_column(String(12), nullable=False)  # "comprobante" | "aduanas"
    ruc_agente: Mapped[str] = mapped_column(String(15), nullable=False, default="")
    documento: Mapped[str] = mapped_column(String(40), nullable=False)
    periodo: Mapped[str] = mapped_column(String(7), nullable=False, index=True)
    fecha_emision: Mapped[date | None] = mapped_column(Date, nullable=True)  # en aduanas: fecha de liquidacion
    fecha_pago: Mapped[date | None] = mapped_column(Date, nullable=True)  # solo aduanas
    monto: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    cuenta: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)  # False: revertido o LC pendiente
    referencia: Mapped[str] = mapped_column(String(40), nullable=False, default="")  # DUA en aduanas
    leido_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)


class LiquidacionCuentaControl(Base):
    """
    "Consulto mis Retenciones y Percepciones IGV - Sujeto" (Menu SOL
    12.8.2.1.2) por periodo declarado. Para las percepciones de importacion
    SUNAT pide el RUC de Aduanas (20131312955) como agente.
    """
    __tablename__ = "liquidacion_cuenta_control"
    __table_args__ = (
        UniqueConstraint("empresa_id", "periodo", "tipo", "ruc_agente", name="uq_liq_cuenta_control"),
    )

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    periodo: Mapped[str] = mapped_column(String(7), nullable=False)
    tipo: Mapped[str] = mapped_column(String(10), nullable=False)  # "retencion" | "percepcion"
    ruc_agente: Mapped[str] = mapped_column(String(15), nullable=False, default="")  # "" = todos los agentes
    monto_base: Mapped[float] = mapped_column(Float, nullable=False, default=0)  # pagado / cobrado / valor de la DAM
    monto: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    leido_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)


class LiquidacionCalculo(Base):
    """
    Foto del calculo de un periodo en un dia (parametro 3.12): las casillas
    estimadas con el mismo numero que el 0621 ({"131": 211707, "184": ...},
    en soles enteros) y, por componente, de donde salio cada dato y de cuando
    es (fuentes). Recalcular el mismo dia reemplaza la foto de ese dia.
    """
    __tablename__ = "liquidacion_calculos"
    __table_args__ = (
        UniqueConstraint("empresa_id", "periodo", "fecha", name="uq_liq_calculo_empresa_periodo_fecha"),
    )

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    periodo: Mapped[str] = mapped_column(String(7), nullable=False, index=True)
    fecha: Mapped[date] = mapped_column(Date, nullable=False)  # dia de Lima
    casillas: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    fuentes: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)


class LiquidacionConciliacion(Base):
    """
    Diferencia entre lo estimado y lo declarado en una casilla de un 0621
    (parametros CO1-CO4): se avisa desde S/ 10; el responsable la marca como
    explicada con un comentario y el supervisor la ve.
    """
    __tablename__ = "liquidacion_conciliaciones"
    __table_args__ = (
        UniqueConstraint("empresa_id", "num_orden", "casilla", name="uq_liq_conciliacion_orden_casilla"),
    )

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    periodo: Mapped[str] = mapped_column(String(7), nullable=False, index=True)
    num_orden: Mapped[str] = mapped_column(String(20), nullable=False)
    casilla: Mapped[str] = mapped_column(String(5), nullable=False)
    estimado: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    declarado: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    explicada: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    comentario: Mapped[str | None] = mapped_column(String(500), nullable=True)
    explicada_por_usuario_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=True)
    explicada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)


class LiquidacionCompraDecision(Base):
    """
    Decision del responsable sobre una compra del SIRE (Fase 5, parametro 5.9):
    si lleva detraccion y si su IGV entra al credito. Cada cambio es una fila
    nueva (queda quien, cuando y el motivo); manda la ultima. No modifica el
    registro en SUNAT.
    """
    __tablename__ = "liquidacion_compras_decisiones"

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    car_sunat: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    periodo: Mapped[str] = mapped_column(String(7), nullable=False)
    lleva: Mapped[str] = mapped_column(String(10), nullable=False, default="auto")  # auto | si | no
    credito: Mapped[str] = mapped_column(String(10), nullable=False, default="auto")  # auto | incluir | excluir
    motivo: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    comentario: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    constancia: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    usuario_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=True)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)


class LiquidacionReglaProveedor(Base):
    """
    Regla del responsable para un proveedor (5.10): "lleva_detraccion" (siempre
    factura con detraccion) o "excluir" (sus compras no van al credito). Rige
    desde `desde_periodo`; al quitarla queda inactiva con quien y cuando.
    """
    __tablename__ = "liquidacion_reglas_proveedor"

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), nullable=False, index=True)
    ruc_proveedor: Mapped[str] = mapped_column(String(15), nullable=False)
    nombre_proveedor: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    regla: Mapped[str] = mapped_column(String(20), nullable=False)
    desde_periodo: Mapped[str] = mapped_column(String(7), nullable=False)
    motivo: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    activa: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    usuario_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=True)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    quitada_por_usuario_id: Mapped[str | None] = mapped_column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=True)
    quitada_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class EmpresaCci(Base):
    """
    Ultima lectura del CCI Unico de SUNAT de una empresa (Menu SOL 77.1.1.1.1,
    core_scraper/lector_cci.py). Una fila por empresa; cuentas es la lista tal
    como la muestra SUNAT (banco, cci, fuente, estado, motivo_rechazo,
    fecha_registro, convenio_cce, devolucion_de_oficio). Sirve para el aviso
    del BonoMYPE y para cualquier otro uso del CCI (devoluciones, drawback).

    estado: "pendiente" | "leyendo" | "ok" | "error".
    """
    __tablename__ = "empresa_cci"

    empresa_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("empresas.id"), primary_key=True)
    estado: Mapped[str] = mapped_column(String(10), nullable=False, default="pendiente")
    error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    cuentas: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    solicitado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    leido_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Membresia(Base):
    """
    Pertenencia de una persona (Usuario) a un estudio (Tenant), con su rol en
    ESE estudio. Una misma cuenta puede estar en varios estudios y elige en
    cual trabaja (POST /auth/cambiar-estudio); cada sesion (token) lleva su
    estudio. Usuario.tenant_id y Usuario.rol guardan el ultimo estudio usado
    (al iniciar sesion se entra ahi) y, durante cada pedido, get_usuario_actual
    los pone con el estudio del token sin guardarlos, asi el resto del codigo
    sigue leyendo usuario.tenant_id y usuario.rol como siempre.

    rol: "admin" | "miembro". activo=False: lo quitaron del equipo (se
    conserva la fila por el historial: decisiones, tareas, eventos).
    """
    __tablename__ = "membresias"
    __table_args__ = (UniqueConstraint("usuario_id", "tenant_id", name="uq_membresia_usuario_tenant"),)

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    usuario_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=False, index=True)
    tenant_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("tenants.id"), nullable=False, index=True)
    rol: Mapped[str] = mapped_column(String(20), nullable=False, default="miembro")
    activo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # Ver la Clave SOL de sus empresas con su PIN (app/routers/clave_sol.py). Un admin siempre puede;
    # a un miembro se lo da o quita el admin en Mi equipo.
    puede_ver_clave_sol: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa_false())
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    desactivado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class EmpresaAcceso(Base):
    """
    Cartera compartida: una fila por persona que lleva la empresa. Varias
    personas pueden llevar la misma; el responsable (uno solo) esta en
    Empresa.asignado_a_usuario_id y tiene tambien su fila aca. Un usuario con
    rol "miembro" ve las empresas de su cartera; un admin ve todas. Las
    reglas viven en app/cartera.py.
    """
    __tablename__ = "empresa_accesos"
    __table_args__ = (UniqueConstraint("empresa_id", "usuario_id", name="uq_empresa_acceso"),)

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    empresa_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("empresas.id", ondelete="CASCADE"), nullable=False, index=True
    )
    usuario_id: Mapped[str] = mapped_column(UUID(as_uuid=False), ForeignKey("usuarios.id"), nullable=False, index=True)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)


class CpeComprobante(Base):
    """
    Un comprobante electronico (factura, boleta, nota, liquidacion de compra)
    de un RUC, con sus datos completos de la Nueva Consulta de comprobantes
    de pago de SUNAT (11.38, app/cpe_sunat.py). Se guarda UNA vez por RUC, no
    por empresa: si la misma empresa esta en dos estudios, los dos ven la
    misma fila (Fase 0, datos por RUC). La lista sale del SIRE y de las
    liquidaciones de compra ya leidas (app/cpe.py::sincronizar_lista).

    rol: "emitido" (ruc_emisor == ruc) | "recibido". libro: "RVIE" (ventas) |
    "RCE" (compras): una liquidacion de compra la emite la propia empresa pero
    va en compras. numero sin ceros a la izquierda. estado_consulta: de los
    datos (pendiente | ok | no_existe | antiguo | error | a_pedido); "antiguo": SUNAT lo
    entrega solo por pedido en "Descarga de Resultados" (codError 112).
    """
    __tablename__ = "cpe_comprobantes"
    __table_args__ = (
        UniqueConstraint("ruc", "ruc_emisor", "tipo", "serie", "numero", name="uq_cpe_comprobante"),
    )

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    ruc: Mapped[str] = mapped_column(String(11), nullable=False, index=True)
    rol: Mapped[str] = mapped_column(String(10), nullable=False)
    libro: Mapped[str] = mapped_column(String(4), nullable=False)
    ruc_emisor: Mapped[str] = mapped_column(String(11), nullable=False)
    tipo: Mapped[str] = mapped_column(String(4), nullable=False)
    serie: Mapped[str] = mapped_column(String(20), nullable=False)
    numero: Mapped[str] = mapped_column(String(20), nullable=False)
    periodo: Mapped[str] = mapped_column(String(7), nullable=False, index=True)
    fecha_emision: Mapped[date | None] = mapped_column(Date, nullable=True)
    doc_contraparte: Mapped[str] = mapped_column(String(15), nullable=False, default="")
    nombre_contraparte: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    moneda: Mapped[str] = mapped_column(String(3), nullable=False, default="PEN")
    # total: en soles si viene del SIRE (aunque sea en dolares); tipo_cambio: el del SIRE, para
    # mostrar el importe en dolares (app/moneda.py). None en soles o si el SIRE no lo trae.
    total: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    tipo_cambio: Mapped[float | None] = mapped_column(Float, nullable=True)
    origen: Mapped[str] = mapped_column(String(12), nullable=False, default="sire")  # sire | lc
    estado_sunat: Mapped[str] = mapped_column(String(4), nullable=False, default="")  # 0 activo, 1 baja, 2 anulado
    procedencia: Mapped[str] = mapped_column(String(4), nullable=False, default="")  # 1 portal, 3 OSE...
    datos: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    estado_consulta: Mapped[str] = mapped_column(String(12), nullable=False, default="pendiente", index=True)
    intentos: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    consultado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Solo con el reporte de SUNAT (estado_consulta "reporte"): cuando se vuelve a pedir a la API
    # (app/cpe.py::reintentar_reporte). None: no se reintenta mas (definitivo o ya resuelto).
    reintentar_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reintentos_reporte: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    archivos: Mapped[list["CpeArchivo"]] = relationship(
        back_populates="comprobante", cascade="all, delete-orphan", order_by="CpeArchivo.tipo"
    )


class CpeArchivo(Base):
    """
    Un archivo de un CpeComprobante: "pdf", "xml" (el ZIP de SUNAT con el XML
    firmado y, casi siempre, el CDR) o "cdr". referencia: donde quedo en el
    almacenamiento (app/almacenamiento.py, local o S3/R2), tal como lo
    entrego SUNAT (ZIP). estado: pendiente | ok | no_existe (SUNAT no lo tiene,
    p. ej. el CDR de lo emitido en su portal) | error | a_pedido (boletas de
    venta: solo se bajan cuando alguien las pide).
    """
    __tablename__ = "cpe_archivos"
    __table_args__ = (UniqueConstraint("comprobante_id", "tipo", name="uq_cpe_archivo"),)

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    comprobante_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("cpe_comprobantes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    tipo: Mapped[str] = mapped_column(String(4), nullable=False)
    estado: Mapped[str] = mapped_column(String(12), nullable=False, default="pendiente", index=True)
    referencia: Mapped[str | None] = mapped_column(String(300), nullable=True)
    nombre: Mapped[str | None] = mapped_column(String(200), nullable=True)
    tamano: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    intentos: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    actualizado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)

    comprobante: Mapped[CpeComprobante] = relationship(back_populates="archivos")


class GreGuia(Base):
    """
    Una guia de remision electronica (GRE) de un RUC, con sus datos completos
    de la Consulta de GRE de SUNAT (Menu SOL 62.1.5.1.1, app/gre_sunat.py).
    Como los comprobantes, se guarda UNA vez por RUC. La lista sale de la
    busqueda masiva de SUNAT por periodo (app/gre.py::leer_lista_mes): las
    guias no estan en el SIRE.

    rol: "emitida" (ruc_emisor == ruc: remitente 09 o transportista 31) |
    "recibida" (la empresa es la destinataria). Las propias (emisor =
    receptor, traslados entre locales) salen en las dos busquedas y quedan
    una vez como "emitida" con propia=True. tipo: "09" remitente | "31"
    transportista. estado_sunat: codEstado de SUNAT ("01" emitido, "02" baja,
    "03" no conformidad). estado_consulta: de los datos (pendiente | ok |
    no_existe | error).
    """
    __tablename__ = "gre_guias"
    __table_args__ = (
        UniqueConstraint("ruc", "ruc_emisor", "tipo", "serie", "numero", name="uq_gre_guia"),
    )

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    ruc: Mapped[str] = mapped_column(String(11), nullable=False, index=True)
    rol: Mapped[str] = mapped_column(String(10), nullable=False)
    propia: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    ruc_emisor: Mapped[str] = mapped_column(String(11), nullable=False)
    ruc_receptor: Mapped[str] = mapped_column(String(15), nullable=False, default="")
    tipo: Mapped[str] = mapped_column(String(4), nullable=False)
    serie: Mapped[str] = mapped_column(String(20), nullable=False)
    numero: Mapped[str] = mapped_column(String(20), nullable=False)
    periodo: Mapped[str] = mapped_column(String(7), nullable=False, index=True)
    fecha_emision: Mapped[date | None] = mapped_column(Date, nullable=True)
    hora_emision: Mapped[str] = mapped_column(String(5), nullable=False, default="")
    fecha_traslado: Mapped[date | None] = mapped_column(Date, nullable=True)
    nombre_contraparte: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    motivo: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    estado_sunat: Mapped[str] = mapped_column(String(4), nullable=False, default="")
    des_estado: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    datos: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    estado_consulta: Mapped[str] = mapped_column(String(12), nullable=False, default="pendiente", index=True)
    intentos: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    creado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    consultado_en: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    archivos: Mapped[list["GreArchivo"]] = relationship(
        back_populates="guia", cascade="all, delete-orphan", order_by="GreArchivo.tipo"
    )


class GreArchivo(Base):
    """
    Un archivo de una GreGuia: "pdf" o "xml", tal como lo entrega SUNAT (ya
    sin el base64). SUNAT no entrega el CDR de las guias. estado: pendiente |
    ok | no_existe | error | anulado (guia de baja: no se baja).
    """
    __tablename__ = "gre_archivos"
    __table_args__ = (UniqueConstraint("guia_id", "tipo", name="uq_gre_archivo"),)

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    guia_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False), ForeignKey("gre_guias.id", ondelete="CASCADE"), nullable=False, index=True
    )
    tipo: Mapped[str] = mapped_column(String(4), nullable=False)
    estado: Mapped[str] = mapped_column(String(12), nullable=False, default="pendiente", index=True)
    referencia: Mapped[str | None] = mapped_column(String(300), nullable=True)
    nombre: Mapped[str | None] = mapped_column(String(200), nullable=True)
    tamano: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    intentos: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    actualizado_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)

    guia: Mapped[GreGuia] = relationship(back_populates="archivos")


class GreLista(Base):
    """
    Cuando se leyo por ultima vez la lista de guias de un RUC y mes en SUNAT
    (app/gre.py): los meses viejos se leen una vez; los 2 ultimos, cada noche.
    saturados: tramos de 4 horas con mas de 100 guias que se completaron por
    barrido de numeros.
    """
    __tablename__ = "gre_listas"
    __table_args__ = (UniqueConstraint("ruc", "periodo", name="uq_gre_lista"),)

    id: Mapped[str] = mapped_column(UUID(as_uuid=False), primary_key=True, default=_uuid)
    ruc: Mapped[str] = mapped_column(String(11), nullable=False, index=True)
    periodo: Mapped[str] = mapped_column(String(7), nullable=False)
    leida_en: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    guias: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    saturados: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
