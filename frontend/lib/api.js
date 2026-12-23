/**
 * Cliente unico de la API del backend. Guarda el JWT en localStorage (esto
 * es un tablero SPA, no hay sesiones de servidor en Next.js) y lo agrega
 * como header Authorization en cada request. Si el backend responde 401
 * (token vencido o invalido), limpia la sesion y manda al usuario de vuelta
 * al login -- asi ninguna pagina necesita repetir esa logica.
 */
export const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export function getToken() {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem("buzon_token");
}

export function setToken(token) {
  window.localStorage.setItem("buzon_token", token);
}

export function clearToken() {
  window.localStorage.removeItem("buzon_token");
}

// La sesion se renueva sola mientras se usa: el backend manda el token nuevo en X-Token-Nuevo
// (cada media hora de uso; sin usarla vence a las 12 horas, y como mucho a los 7 dias del login).
function guardarTokenNuevo(res) {
  const nuevo = res.headers.get("X-Token-Nuevo");
  if (nuevo && typeof window !== "undefined") setToken(nuevo);
}

async function apiFetch(path, options = {}) {
  const token = getToken();
  const esFormData = typeof FormData !== "undefined" && options.body instanceof FormData;
  const headers = {
    // Con FormData (subir archivos) el navegador arma su propio
    // Content-Type con el boundary correcto -- si lo fijamos nosotros a
    // mano el request sale mal formado.
    ...(esFormData ? {} : { "Content-Type": "application/json" }),
    ...(options.headers || {}),
  };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }

  const res = await fetch(`${API_URL}${path}`, { ...options, headers });
  guardarTokenNuevo(res);

  if (res.status === 401) {
    clearToken();
    if (typeof window !== "undefined") {
      window.location.href = "/login";
    }
    throw new Error("Sesion expirada, inicia sesion de nuevo.");
  }

  if (!res.ok) {
    let detalle = `Error ${res.status}`;
    try {
      const data = await res.json();
      detalle = data.detail || JSON.stringify(data);
    } catch (e) {
      // el cuerpo no era JSON, se usa el detalle generico
    }
    throw new Error(detalle);
  }

  if (res.status === 204) return null;
  return res.json();
}

/** GET de un archivo con el token (un <a> o una pestana nueva no lo mandan) -> blob URL local. */
async function blobUrl(path, mensaje) {
  const token = getToken();
  const res = await fetch(`${API_URL}${path}`, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  guardarTokenNuevo(res);
  if (res.status === 401) {
    clearToken();
    if (typeof window !== "undefined") window.location.href = "/login";
    throw new Error("Sesion expirada, inicia sesion de nuevo.");
  }
  if (!res.ok) {
    let detalle = `${mensaje} (${res.status})`;
    try {
      const data = await res.json();
      detalle = data.detail || detalle;
    } catch (e) {
      // sin cuerpo JSON, se usa el detalle generico
    }
    throw new Error(detalle);
  }
  return URL.createObjectURL(await res.blob());
}

/**
 * Como blobUrl, pero avisa el avance de la descarga: onProgreso(recibidos, total o null).
 * Devuelve { url, bytes, archivos } (archivos: cuantos trae el ZIP, si el backend lo dice).
 */
/** Periodo de una descarga: un mes, un año o un rango de meses (desde y hasta). */
function paramsPeriodo({ periodo, anio, desde, hasta }) {
  if (periodo) return `periodo=${periodo}`;
  if (desde && hasta) return `desde=${desde}&hasta=${hasta}`;
  return `anio=${anio}`;
}

async function blobConAvance(path, mensaje, onProgreso) {
  const token = getToken();
  const res = await fetch(`${API_URL}${path}`, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  guardarTokenNuevo(res);
  if (res.status === 401) {
    clearToken();
    if (typeof window !== "undefined") window.location.href = "/login";
    throw new Error("Sesion expirada, inicia sesion de nuevo.");
  }
  if (!res.ok) {
    let detalle = `${mensaje} (${res.status})`;
    try {
      const data = await res.json();
      detalle = data.detail || detalle;
    } catch (e) {
      // sin cuerpo JSON, se usa el detalle generico
    }
    throw new Error(detalle);
  }
  const total = Number(res.headers.get("Content-Length")) || null;
  const archivos = res.headers.get("X-Archivos");
  let blob;
  if (res.body && onProgreso) {
    const lector = res.body.getReader();
    const partes = [];
    let recibidos = 0;
    for (;;) {
      const { done, value } = await lector.read();
      if (done) break;
      partes.push(value);
      recibidos += value.length;
      onProgreso(recibidos, total);
    }
    blob = new Blob(partes, { type: res.headers.get("Content-Type") || "application/octet-stream" });
  } else {
    blob = await res.blob();
  }
  return { url: URL.createObjectURL(blob), bytes: blob.size, archivos: archivos === null ? null : Number(archivos) };
}

export const api = {
  // CCI Unico de SUNAT por empresa (ultima lectura) y pedir una nueva.
  listarCci: () => apiFetch("/cci"),
  leerCci: (empresaIds) =>
    apiFetch("/cci/leer", { method: "POST", body: JSON.stringify({ empresa_ids: empresaIds }) }),

  // TEMPORAL: BonoMYPE 2026, empresas visibles que figuran en la lista oficial.
  bonoMype: () => apiFetch("/bono-mype"),

  login: (email, password) =>
    apiFetch("/auth/login", { method: "POST", body: JSON.stringify({ email, password }) }),

  registro: (nombreTenant, email, password) =>
    apiFetch("/auth/registro", {
      method: "POST",
      body: JSON.stringify({ nombre_tenant: nombreTenant, email, password }),
    }),

  // Invitar un usuario adicional al MISMO tenant (equipo).
  listarInvitaciones: () => apiFetch("/invitaciones"),

  crearInvitacion: (email, rol, empresaIds) =>
    apiFetch("/invitaciones", { method: "POST", body: JSON.stringify({ email, rol, empresa_ids: empresaIds }) }),

  cancelarInvitacion: (id) => apiFetch(`/invitaciones/${id}`, { method: "DELETE" }),

  /** Vuelve a mandar el correo y renueva el plazo (sirve para una invitacion vencida). */
  reenviarInvitacion: (id) => apiFetch(`/invitaciones/${id}/reenviar`, { method: "POST" }),

  // Mi equipo: personas del estudio, su rol y su cartera de empresas (solo admin).
  verEquipo: () => apiFetch("/equipo"),
  cambiarRolMiembro: (usuarioId, rol) =>
    apiFetch(`/equipo/miembros/${usuarioId}`, { method: "PATCH", body: JSON.stringify({ rol }) }),
  cambiarCarteraMiembro: (usuarioId, empresaIds) =>
    apiFetch(`/equipo/miembros/${usuarioId}/empresas`, { method: "PUT", body: JSON.stringify({ empresa_ids: empresaIds }) }),
  quitarMiembro: (usuarioId, pasarAUsuarioId) =>
    apiFetch(`/equipo/miembros/${usuarioId}/quitar`, {
      method: "POST",
      body: JSON.stringify({ pasar_a_usuario_id: pasarAUsuarioId || null }),
    }),

  // Una persona puede estar en varios estudios: lista y cambio de estudio (devuelve una sesion nueva).
  misEstudios: () => apiFetch("/auth/estudios"),
  cambiarEstudio: (tenantId) =>
    apiFetch("/auth/cambiar-estudio", { method: "POST", body: JSON.stringify({ tenant_id: tenantId }) }),

  // Publicos (sin token) -- para quien recibe el link de invitacion.
  infoInvitacion: (token) => apiFetch(`/invitaciones/${token}/info`),

  aceptarInvitacion: (token, password) =>
    apiFetch(`/invitaciones/${token}/aceptar`, { method: "POST", body: JSON.stringify({ password }) }),

  me: () => apiFetch("/auth/me"),

  // Punto 2: menu de cuenta (dropdown arriba a la derecha) -- cada usuario
  // edita su propia preferencia de notificacion y contrasena.
  actualizarPerfil: (data) => apiFetch("/auth/perfil", { method: "PUT", body: JSON.stringify(data) }),

  cambiarPassword: (data) =>
    apiFetch("/auth/cambiar-password", { method: "POST", body: JSON.stringify(data) }),

  // Clave SOL para la PLAME: PIN de 4 digitos propio (ver backend/app/routers/clave_sol.py).
  estadoPin: () => apiFetch("/auth/pin"),
  guardarPin: (pin, password) => apiFetch("/auth/pin", { method: "POST", body: JSON.stringify({ pin, password }) }),
  verClaveSol: (empresaId, pin, motivo = "plame", detalle = null) =>
    apiFetch(`/empresas/${empresaId}/clave-sol/ver`, { method: "POST", body: JSON.stringify({ pin, motivo, detalle }) }),
  registroClaveSol: () => apiFetch("/equipo/clave-sol/vistas"),
  robotsConectados: () => apiFetch("/robot/accesos"),
  quitarRobot: (accesoId) => apiFetch(`/robot/accesos/${accesoId}`, { method: "DELETE" }),
  permisoClaveSol: (usuarioId, puede) =>
    apiFetch(`/equipo/miembros/${usuarioId}/clave-sol`, { method: "PUT", body: JSON.stringify({ puede }) }),
  // Recibos por honorarios recibidos (obligacion PLAME, ver backend/app/plame.py).
  consultarRxh: (empresaId, periodo) =>
    apiFetch(`/empresas/${empresaId}/rxh/consultar`, { method: "POST", body: JSON.stringify({ periodo }) }),
  listarRxh: (empresaId, periodo) => apiFetch(`/empresas/${empresaId}/rxh?periodo=${periodo}`),
  consultarRxhTodas: () => apiFetch("/cumplimiento/rxh/consultar-todas", { method: "POST" }),

  // Fase 5: verificacion de email (link de activacion, no bloquea el login).
  reenviarVerificacion: () => apiFetch("/auth/reenviar-verificacion", { method: "POST" }),

  // Publico (sin token) -- para quien hace clic en el link del correo.
  verificarEmail: (token) => apiFetch(`/auth/verificar-email/${token}`, { method: "POST" }),

  // Cartera: usuarios del propio tenant, para el selector de "asignar a".
  listarUsuarios: () => apiFetch("/usuarios"),

  listarEmpresas: () => apiFetch("/empresas"),

  obtenerEmpresa: (id) => apiFetch(`/empresas/${id}`),

  crearEmpresa: (data) => apiFetch("/empresas", { method: "POST", body: JSON.stringify(data) }),

  // Cartera compartida: quienes llevan la empresa (solo admin). Reemplaza la lista entera.
  cambiarPersonasEmpresa: (id, usuarioIds) =>
    apiFetch(`/empresas/${id}/personas`, { method: "PUT", body: JSON.stringify({ usuario_ids: usuarioIds }) }),

  actualizarEmpresa: (id, data) =>
    apiFetch(`/empresas/${id}`, { method: "PATCH", body: JSON.stringify(data) }),

  actualizarCredencialesEmpresa: (id, usuarioSol, claveSol) =>
    apiFetch(`/empresas/${id}/credenciales`, {
      method: "PATCH",
      body: JSON.stringify({ usuario_sol: usuarioSol, clave_sol: claveSol }),
    }),

  eliminarEmpresa: (id) => apiFetch(`/empresas/${id}`, { method: "DELETE" }),

  consultarEmpresa: (id) => apiFetch(`/empresas/${id}/consultar`, { method: "POST" }),

  consultarTodas: () => apiFetch("/empresas/consultar-todas", { method: "POST" }),

  estadoConsultas: () => apiFetch("/consultas/estado"),

  obtenerJob: (jobId) => apiFetch(`/jobs/${jobId}`),

  listarJobsDeEmpresa: (empresaId) => apiFetch(`/empresas/${empresaId}/jobs`),

  listarMensajes: (empresaId) => apiFetch(`/empresas/${empresaId}/mensajes`),

  marcarLeido: (empresaId, mensajeId, leido) =>
    apiFetch(`/empresas/${empresaId}/mensajes/${mensajeId}`, {
      method: "PATCH",
      body: JSON.stringify({ leido }),
    }),

  marcarTodosLeidos: (empresaId) =>
    apiFetch(`/empresas/${empresaId}/mensajes/marcar-leidos`, { method: "POST" }),

  /**
   * Version global de marcarTodosLeidos -- marca como leidos TODOS los
   * mensajes pendientes de TODAS las empresas del tenant de una sola vez.
   */
  marcarTodosLeidosGlobal: () => apiFetch("/empresas/marcar-todos-leidos", { method: "POST" }),

  // Ventana emergente de "mensajes nuevos" al entrar a la app -- distinto
  // de listarMensajes/marcarLeido de arriba (esos son el buzon de una
  // empresa puntual, esto es un aviso global agrupado por empresa).
  listarNotificacionesNuevas: () => apiFetch("/notificaciones/nuevas"),
  marcarNotificacionesVistas: (mensajeIds) =>
    apiFetch("/notificaciones/marcar-vistas", {
      method: "POST",
      body: JSON.stringify({ mensaje_ids: mensajeIds }),
    }),

  dashboardResumen: () => apiFetch("/dashboard/resumen"),
  // (sin cambios -- el endpoint ya devuelve cambios_domicilio_recientes)

  // Fase 3 (confiabilidad/observabilidad): panel de salud del sistema.
  obtenerSalud: (horasAtras = 24 * 7) => apiFetch(`/admin/salud?horas_atras=${horasAtras}`),

  obtenerErroresRecientes: (limite = 20) => apiFetch(`/admin/errores-recientes?limite=${limite}`),

  // Ultimos N documentos (PDFs) descargados, de cualquier empresa del
  // tenant -- revision rapida de que la descarga de documentos funciona.
  obtenerDocumentosRecientes: (limite = 10) => apiFetch(`/admin/documentos-recientes?limite=${limite}`),

  ejecutarCanario: () => apiFetch("/admin/canario/ejecutar", { method: "POST" }),

  // Fase 5: "panel maestro" -- ajustes operativos globales, solo staff de la plataforma.
  obtenerConfiguracionSistema: () => apiFetch("/admin/configuracion"),

  actualizarConfiguracionSistema: (data) =>
    apiFetch("/admin/configuracion", { method: "PUT", body: JSON.stringify(data) }),

  /**
   * "Ingreso directo": pide un token de un solo uso (dura 2 minutos) para
   * abrir una pestaña ya logueada en Operaciones en Linea de SUNAT, sin
   * escribir nada. Quien llama a esto debe abrir la pestaña con
   * `${API_URL}/empresas/{id}/ingreso-directo?token=...` -- esa segunda
   * llamada es una navegacion comun del navegador (no pasa por apiFetch,
   * no lleva el header Authorization, por eso el token va en la URL).
   */
  obtenerTokenIngresoDirecto: (empresaId) =>
    apiFetch(`/empresas/${empresaId}/ingreso-directo/token`, { method: "POST" }),

  /** Igual que obtenerTokenIngresoDirecto, pero para "Ir a Declaraciones y Pagos" (destino distinto, mismo mecanismo). */
  obtenerTokenIngresoDirectoDeclaraciones: (empresaId) =>
    apiFetch(`/empresas/${empresaId}/ingreso-directo-declaraciones/token`, { method: "POST" }),

  /** Igual que obtenerTokenIngresoDirecto, pero para "DJ Anual" (Declaracion Jurada Anual de Renta -- e-renta.sunat.gob.pe, destino distinto, mismo mecanismo). */
  obtenerTokenIngresoDirectoRentaAnual: (empresaId) =>
    apiFetch(`/empresas/${empresaId}/ingreso-directo-renta-anual/token`, { method: "POST" }),

  /** Igual que obtenerTokenIngresoDirecto, pero para el REMYPE del MTPE (ahi se imprime la acreditacion). */
  obtenerTokenIngresoDirectoRemype: (empresaId) =>
    apiFetch(`/empresas/${empresaId}/ingreso-directo-remype/token`, { method: "POST" }),


  generarFichaRuc: (empresaId, conQr = false) =>
    apiFetch(`/empresas/${empresaId}/ficha-ruc?con_qr=${conQr}`, { method: "POST" }),

  obtenerJobFichaRuc: (empresaId, jobId) =>
    apiFetch(`/empresas/${empresaId}/ficha-ruc/jobs/${jobId}`),

  obtenerLimiteQrFichaRuc: (empresaId) => apiFetch(`/empresas/${empresaId}/ficha-ruc/limite-qr`),

  /**
   * Igual que obtenerDocumentoUrl: hay que pasar por fetch() con el header
   * Authorization porque un <iframe>/<a> no lo manda solo. Quien use esto
   * debe llamar URL.revokeObjectURL(url) cuando termine.
   */
  obtenerFichaRucPdfUrl: async (empresaId, conQr = false) => {
    const token = getToken();
    const res = await fetch(`${API_URL}/empresas/${empresaId}/ficha-ruc/pdf?con_qr=${conQr}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (!res.ok) {
      let detalle = `No se pudo cargar la Ficha RUC (${res.status})`;
      try {
        const data = await res.json();
        detalle = data.detail || detalle;
      } catch (e) {
        // sin cuerpo JSON, se usa el detalle generico
      }
      throw new Error(detalle);
    }
    const blob = await res.blob();
    return URL.createObjectURL(blob);
  },

  generarReporteTributario: (empresaId, correoDestino) =>
    apiFetch(`/empresas/${empresaId}/reporte-tributario`, {
      method: "POST",
      body: JSON.stringify({ correo_destino: correoDestino }),
    }),

  obtenerJobReporteTributario: (empresaId, jobId) =>
    apiFetch(`/empresas/${empresaId}/reporte-tributario/jobs/${jobId}`),

  obtenerLimiteReporteTributario: (empresaId) => apiFetch(`/empresas/${empresaId}/reporte-tributario/limite`),

  // Modulo Cumplimiento > SIRE: estado de presentacion del RVIE (ventas) y
  // RCE (compras) de todas las empresas, mes por mes.
  obtenerCumplimientoSire: (anio) => apiFetch(`/cumplimiento/sire${anio ? `?anio=${anio}` : ""}`),
  consultarSireTodas: () => apiFetch(`/cumplimiento/sire/consultar-todas`, { method: "POST" }),
  consultarSire: (empresaId) => apiFetch(`/empresas/${empresaId}/sire/consultar`, { method: "POST" }),
  obtenerCumplimientoDeudas: () => apiFetch(`/cumplimiento/deudas`),
  consultarDeudasTodas: () => apiFetch(`/cumplimiento/deudas/consultar-todas`, { method: "POST" }),
  consultarDeudas: (empresaId) => apiFetch(`/empresas/${empresaId}/deudas/consultar`, { method: "POST" }),
  obtenerCumplimientoDeclaraciones: (anio) => apiFetch(`/cumplimiento/declaraciones${anio ? `?anio=${anio}` : ""}`),
  consultarDeclaracionesTodas: () => apiFetch(`/cumplimiento/declaraciones/consultar-todas`, { method: "POST" }),
  consultarDeclaraciones: (empresaId) => apiFetch(`/empresas/${empresaId}/declaraciones/consultar`, { method: "POST" }),
  // "No esta obligada" (controlar=false) / "Volver a controlar" un formulario (0621 o 0601) de una empresa.
  controlarFormularioDeclaracion: (empresaId, formulario, controlar) =>
    apiFetch(`/empresas/${empresaId}/declaraciones/control`, {
      method: "POST",
      body: JSON.stringify({ formulario, controlar }),
    }),
  // Cumplimiento > Detracciones: busqueda en SUNAT con los criterios elegidos y lo ya guardado.
  consultarDetracciones: (empresaId, criterios) =>
    apiFetch(`/empresas/${empresaId}/detracciones/consultar`, { method: "POST", body: JSON.stringify(criterios) }),
  obtenerDetracciones: (empresaId, filtros = {}) => {
    const qs = new URLSearchParams(Object.entries(filtros).filter(([, v]) => v)).toString();
    return apiFetch(`/empresas/${empresaId}/detracciones${qs ? `?${qs}` : ""}`);
  },
  // Ventana emergente de valores (deudas) nuevos -- mismo patron que las notificaciones del buzon.
  listarValoresNuevos: () => apiFetch(`/deudas/valores-nuevos`),
  marcarValoresVistos: (valorIds) =>
    apiFetch(`/deudas/valores-nuevos/marcar-vistos`, {
      method: "POST",
      body: JSON.stringify({ valor_ids: valorIds }),
    }),

  // Modulo de cronograma SUNAT: sincronizar a mano (por si SUNAT publica
  // una modificacion a mitad de ano), agenda por mes (calendario), y
  // proximos vencimientos (aviso del Dashboard).
  sincronizarCronograma: (anio) =>
    apiFetch(`/cronograma/sincronizar${anio ? `?anio=${anio}` : ""}`, { method: "POST" }),

  // Fase 4: mismo cronograma, version "Atraso de Registros Electronicos"
  // (SIRE) -- ver backend/app/cronograma_sire.py.
  sincronizarCronogramaSire: (anio) =>
    apiFetch(`/cronograma/sincronizar-sire${anio ? `?anio=${anio}` : ""}`, { method: "POST" }),

  obtenerAgendaMes: (anio, mes, tipo = "mensual") =>
    apiFetch(`/cronograma/agenda?anio=${anio}&mes=${mes}&tipo=${tipo}`),

  obtenerProximosVencimientos: (diasAdelante = 15, tipo = "mensual") =>
    apiFetch(`/cronograma/proximos?dias_adelante=${diasAdelante}&tipo=${tipo}`),

  // Modulo de Tareas/Agenda: obligaciones configurables por empresa
  // (Planilla/AFP/SBS/otro -- no todas las empresas tienen todas) + las
  // tareas concretas generadas a partir de esas reglas, mas tareas sueltas
  // creadas a mano.
  listarObligaciones: (empresaId) => apiFetch(`/empresas/${empresaId}/obligaciones`),

  crearObligacion: (empresaId, data) =>
    apiFetch(`/empresas/${empresaId}/obligaciones`, { method: "POST", body: JSON.stringify(data) }),

  actualizarObligacion: (obligacionId, data) =>
    apiFetch(`/obligaciones/${obligacionId}`, { method: "PATCH", body: JSON.stringify(data) }),

  eliminarObligacion: (obligacionId) => apiFetch(`/obligaciones/${obligacionId}`, { method: "DELETE" }),

  listarTareas: (filtros = {}) => {
    const params = new URLSearchParams();
    if (filtros.estado) params.set("estado", filtros.estado);
    if (filtros.empresaId) params.set("empresa_id", filtros.empresaId);
    if (filtros.periodo) params.set("periodo", filtros.periodo);
    if (filtros.asignadoAUsuarioId) params.set("asignado_a_usuario_id", filtros.asignadoAUsuarioId);
    if (filtros.fechaDesde) params.set("fecha_desde", filtros.fechaDesde);
    if (filtros.fechaHasta) params.set("fecha_hasta", filtros.fechaHasta);
    if (filtros.mensajeBuzonId) params.set("mensaje_buzon_id", filtros.mensajeBuzonId);
    const qs = params.toString();
    return apiFetch(`/tareas${qs ? `?${qs}` : ""}`);
  },

  crearTareaManual: (data) => apiFetch("/tareas", { method: "POST", body: JSON.stringify(data) }),

  actualizarTarea: (tareaId, data) =>
    apiFetch(`/tareas/${tareaId}`, { method: "PATCH", body: JSON.stringify(data) }),

  eliminarTarea: (tareaId) => apiFetch(`/tareas/${tareaId}`, { method: "DELETE" }),

  generarTareas: (anio, mes) => apiFetch(`/tareas/generar?anio=${anio}&mes=${mes}`, { method: "POST" }),

  // periodo en null/undefined (sin query param) deja que el backend elija
  // el mas relevante -- ver el fallback en routers/tareas.py::avance_cumplimiento.
  obtenerAvanceCumplimiento: (periodo) =>
    apiFetch(`/tareas/avance-cumplimiento${periodo ? `?periodo=${periodo}` : ""}`),

  // Liquidacion en vivo (Etapa 1: configuracion y acceso).
  listarLiquidacion: () => apiFetch("/liquidacion/empresas"),
  activarLiquidacion: (empresaId, activa) =>
    apiFetch(`/liquidacion/empresas/${empresaId}/activar`, { method: "POST", body: JSON.stringify({ activa }) }),
  activarTodasLiquidacion: () => apiFetch("/liquidacion/empresas/activar-todas", { method: "POST" }),
  obtenerLiquidacionEmpresa: (empresaId) => apiFetch(`/empresas/${empresaId}/liquidacion`),
  guardarApiSire: (empresaId, clientId, clientSecret) =>
    apiFetch(`/empresas/${empresaId}/liquidacion/api`, {
      method: "PUT",
      body: JSON.stringify({ client_id: clientId, client_secret: clientSecret }),
    }),
  borrarApiSire: (empresaId) => apiFetch(`/empresas/${empresaId}/liquidacion/api`, { method: "DELETE" }),
  probarApiSire: (empresaId) => apiFetch(`/empresas/${empresaId}/liquidacion/probar`, { method: "POST" }),
  cambiarRegimenLiquidacion: (empresaId, regimen) =>
    apiFetch(`/empresas/${empresaId}/liquidacion/regimen`, { method: "PUT", body: JSON.stringify({ regimen }) }),
  // Bloque 1: lecturas de SUNAT de un periodo ("AAAA-MM").
  verLecturasLiquidacion: (empresaId, periodo) =>
    apiFetch(`/empresas/${empresaId}/liquidacion/lecturas?periodo=${periodo}`),
  pedirLecturasLiquidacion: (empresaId, periodo) =>
    apiFetch(`/empresas/${empresaId}/liquidacion/lecturas`, { method: "POST", body: JSON.stringify({ periodo }) }),
  verCalculoLiquidacion: (empresaId, periodo) =>
    apiFetch(`/empresas/${empresaId}/liquidacion/calculo?periodo=${periodo}`),
  verPanelLiquidacion: (periodo) => apiFetch(`/liquidacion/panel?periodo=${periodo}`),
  verSerieLiquidacion: (empresaId, periodo) =>
    apiFetch(`/empresas/${empresaId}/liquidacion/serie?periodo=${periodo}`),
  escribirVentasProyectadas: (empresaId, periodo, monto) =>
    apiFetch(`/empresas/${empresaId}/liquidacion/ventas-proyectadas`, { method: "PUT", body: JSON.stringify({ periodo, monto }) }),
  marcarRevisadoLiquidacion: (empresaId, periodo) =>
    apiFetch(`/empresas/${empresaId}/liquidacion/revisado`, { method: "POST", body: JSON.stringify({ periodo }) }),
  actualizarPanelLiquidacion: (periodo) =>
    apiFetch("/liquidacion/panel/actualizar", { method: "POST", body: JSON.stringify({ periodo }) }),
  // Fase 5: revision de compras y credito fiscal.
  verComprasLiquidacion: (empresaId, periodo) =>
    apiFetch(`/empresas/${empresaId}/liquidacion/compras?periodo=${periodo}`),
  decidirCompraLiquidacion: (empresaId, car, decision) =>
    apiFetch(`/empresas/${empresaId}/liquidacion/compras/${encodeURIComponent(car)}`, { method: "PUT", body: JSON.stringify(decision) }),
  quitarReglaProveedor: (empresaId, reglaId, periodo) =>
    apiFetch(`/empresas/${empresaId}/liquidacion/reglas-proveedor/${reglaId}?periodo=${periodo}`, { method: "DELETE" }),
  // Compras de todo el ano (vista preliminar del modulo Comprobantes de pago).
  verComprasDelAnio: (empresaId, anio) =>
    apiFetch(`/empresas/${empresaId}/liquidacion/compras/anual?anio=${anio}`),
  leerComprasDelAnio: (empresaId, anio) =>
    apiFetch(`/empresas/${empresaId}/liquidacion/compras/anual/leer`, { method: "POST", body: JSON.stringify({ anio }) }),
  leerHistorialCompras: (empresaId) =>
    apiFetch(`/empresas/${empresaId}/liquidacion/compras/historial`, { method: "POST" }),

  // Modulo SIRE (PLAN_MODULO_SIRE.md, fase A): el registro del año con lo ya leído; no pide nada a SUNAT.
  panelSire: (anio) => apiFetch(`/sire/panel${anio ? `?anio=${anio}` : ""}`),
  resumenSire: (empresaId, anio) => apiFetch(`/sire/empresas/${empresaId}/resumen${anio ? `?anio=${anio}` : ""}`),
  registroSire: (empresaId, periodo, libro) =>
    apiFetch(`/sire/empresas/${empresaId}/registro?periodo=${periodo}&libro=${libro}`),
  /** "Leer ahora" (fase B): lo reciente y hasta 3 meses sin leer; el resto lo completa la tarde. */
  leerSireAhora: (empresaId) => apiFetch(`/sire/empresas/${empresaId}/leer`, { method: "POST" }),
  /** Fase C: hallazgos del registro del año (se recalculan al pedirlos) y su revisión. */
  hallazgosSire: (empresaId, anio) =>
    apiFetch(`/sire/empresas/${empresaId}/hallazgos${anio ? `?anio=${anio}` : ""}`),
  marcarSinSire: (empresaId, sinSire, motivo = "") =>
    apiFetch(`/sire/empresas/${empresaId}/sin-sire`, {
      method: "PUT",
      body: JSON.stringify({ sin_sire: sinSire, motivo }),
    }),
  versionesSire: (empresaId, anio) =>
    apiFetch(`/sire/empresas/${empresaId}/versiones${anio ? `?anio=${anio}` : ""}`),
  revisarHallazgoSire: (empresaId, hallazgoId, estado, motivo = "") =>
    apiFetch(`/sire/empresas/${empresaId}/hallazgos/${hallazgoId}`, {
      method: "PUT",
      body: JSON.stringify({ estado, motivo }),
    }),
  buscarSire: (empresaId, anio, q) =>
    apiFetch(`/sire/empresas/${empresaId}/buscar?anio=${anio}&q=${encodeURIComponent(q)}`),
  /** El registro en Excel: { periodo } o { anio }, libro opcional (RVIE o RCE). */
  excelSireUrl: (empresaId, { periodo, anio }, libro) =>
    blobUrl(
      `/sire/empresas/${empresaId}/excel?${periodo ? `periodo=${periodo}` : `anio=${anio}`}${libro ? `&libro=${libro}` : ""}`,
      "No se pudo armar el Excel",
    ),
  // Comprobantes de pago (PLAN_COMPROBANTES_DE_PAGO.md, Fase 3): datos por RUC.
  resumenComprobantes: (periodo) => apiFetch(`/comprobantes/resumen?periodo=${periodo}`),
  listarComprobantes: (empresaId, periodo) =>
    apiFetch(`/empresas/${empresaId}/comprobantes?periodo=${periodo}`),
  verComprobante: (empresaId, comprobanteId) =>
    apiFetch(`/empresas/${empresaId}/comprobantes/${comprobanteId}`),
  descargarComprobanteAhora: (empresaId, comprobanteId) =>
    apiFetch(`/empresas/${empresaId}/comprobantes/${comprobanteId}/descargar`, { method: "POST" }),
  /** Sustento manual (DAM, tickets, papel...): PDF, JPG o PNG de hasta 10 MB. */
  adjuntarComprobante: (empresaId, comprobanteId, archivo) => {
    const formData = new FormData();
    formData.append("archivo", archivo);
    return apiFetch(`/empresas/${empresaId}/comprobantes/${comprobanteId}/adjunto`, { method: "POST", body: formData });
  },
  quitarAdjuntoComprobante: (empresaId, comprobanteId) =>
    apiFetch(`/empresas/${empresaId}/comprobantes/${comprobanteId}/adjunto`, { method: "DELETE" }),
  bajarComprobantesQueFaltan: (empresaId, periodo) =>
    apiFetch(`/empresas/${empresaId}/comprobantes/bajar?periodo=${periodo}`, { method: "POST" }),
  /** Blob URL del PDF, XML o CDR suelto (sacado del ZIP de SUNAT). Llamar URL.revokeObjectURL al terminar. */
  archivoComprobanteUrl: (empresaId, comprobanteId, tipo) =>
    blobUrl(`/empresas/${empresaId}/comprobantes/${comprobanteId}/archivos/${tipo}?suelto=true`, "No se pudo bajar el archivo"),
  /**
   * ZIP del mes con avance: { url, bytes, archivos }. libro: RVIE, RCE o vacio para los dos;
   * archivos: "pdf,xml,cdr" o una parte; resumen: con el resumen.csv para Excel.
   */
  zipComprobantes: (empresaId, periodo, libro, archivos, resumen, onProgreso) =>
    blobConAvance(
      `/empresas/${empresaId}/comprobantes/zip?periodo=${periodo}&archivos=${archivos}&resumen=${resumen}${libro ? `&libro=${libro}` : ""}`,
      "No se pudo armar el ZIP",
      onProgreso,
    ),
  /** Solo el resumen para Excel (CSV): de un mes {periodo}, un año {anio} o un rango {desde, hasta}, con avance. */
  resumenExcelComprobantes: (empresaId, rango, libro, onProgreso) =>
    blobConAvance(
      `/empresas/${empresaId}/comprobantes/resumen?${paramsPeriodo(rango)}${libro ? `&libro=${libro}` : ""}`,
      "No se pudo armar el resumen",
      onProgreso,
    ),
  /** El ZIP de varios meses o del año ({anio} o {desde, hasta}) se arma en segundo plano: se pide, se consulta su estado y se baja cuando esta listo. */
  pedirZipAnualComprobantes: (empresaId, rango, libro, archivos, resumen) =>
    apiFetch(
      `/empresas/${empresaId}/comprobantes/zip-anual?${paramsPeriodo(rango)}&archivos=${archivos}&resumen=${resumen}${libro ? `&libro=${libro}` : ""}`,
      { method: "POST" },
    ),
  estadoZipAnualComprobantes: (empresaId) => apiFetch(`/empresas/${empresaId}/comprobantes/zip-anual`),
  /** "Traer de SUNAT" de todas las empresas del panel, desde ese mes (AAAA-MM) hasta hoy. */
  traerDeSunatTodas: (desde) => apiFetch(`/comprobantes/traer?desde=${desde}`, { method: "POST" }),
  /** ZIP de todas las empresas del panel (una carpeta por empresa), armado en segundo plano. */
  pedirZipMasivoComprobantes: (rango, libro, archivos, resumen) =>
    apiFetch(`/comprobantes/zip-masivo?${paramsPeriodo(rango)}&archivos=${archivos}&resumen=${resumen}${libro ? `&libro=${libro}` : ""}`, {
      method: "POST",
    }),
  estadoZipMasivoComprobantes: () => apiFetch("/comprobantes/zip-masivo"),
  zipMasivoComprobantes: (onProgreso) => blobConAvance("/comprobantes/zip-masivo/archivo", "No se pudo bajar el ZIP", onProgreso),
  zipAnualComprobantes: (empresaId, onProgreso) =>
    blobConAvance(`/empresas/${empresaId}/comprobantes/zip-anual/archivo`, "No se pudo bajar el ZIP", onProgreso),

  importarEmpresas: (archivo) => {
    const formData = new FormData();
    formData.append("archivo", archivo);
    return apiFetch("/empresas/importar", { method: "POST", body: formData });
  },

  /**
   * Devuelve una blob URL local con el PDF, lista para usar en un <iframe
   * src="...">. No se puede apuntar el iframe directo al endpoint del
   * backend porque un iframe no manda el header Authorization -- por eso
   * se pide el archivo con fetch() (que si lo manda) y se arma la URL a
   * partir de la respuesta. Quien use esto debe llamar
   * URL.revokeObjectURL(url) cuando ya no la necesite, para no acumular
   * memoria en sesiones largas.
   */
  obtenerDocumentoUrl: async (empresaId, mensajeId) => {
    const token = getToken();
    const res = await fetch(`${API_URL}/empresas/${empresaId}/mensajes/${mensajeId}/documento`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (!res.ok) {
      let detalle = `No se pudo cargar el documento (${res.status})`;
      try {
        const data = await res.json();
        detalle = data.detail || detalle;
      } catch (e) {
        // sin cuerpo JSON, se usa el detalle generico
      }
      throw new Error(detalle);
    }
    const blob = await res.blob();
    return URL.createObjectURL(blob);
  },
};
