"use client";
import { useEffect, useMemo, useRef, useState } from "react";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import Link from "next/link";
import {
  ArrowLeft,
  CheckCheck,
  Mail,
  MailOpen,
  FileText,
  Loader2,
  Inbox,
  Filter,
  X,
  RadioTower,
  Award,
  ListChecks,
  Plus,
  Trash2,
  UserCog,
  ClipboardPlus,
  ClipboardCheck,
  KeyRound,
  MessageSquare,
  Settings,
  ShieldAlert,
  Star,
  ChevronLeft,
  ChevronRight,
  LogIn,
  Calculator,
} from "lucide-react";
import SeccionLiquidacion from "./SeccionLiquidacion";
import Sidebar from "../../../components/Sidebar";
import ConfirmDialog from "../../../components/ConfirmDialog";
import VentanaClaveSol, { MOTIVOS_CLAVE_SOL } from "../../../components/ClaveSolPlame";
import { api, getToken } from "../../../lib/api";
import { colorPuntoTipo } from "../../../lib/tiposMensaje";
import { fechaHoraPeru, fechaPeru, inicioDeHoyPeruMs } from "../../../lib/fechas";
import { abrirIngresoDirecto } from "../../../lib/ingresoSunat";

const ETIQUETAS_FILTRO_ESPECIAL = {
  pendientes: "mensajes pendientes",
  hoy: "novedades de hoy",
};

// Pestanas de nivel de pagina -- separan la configuracion de la empresa
// (credenciales, cartera, canario, eliminar) y las obligaciones del buzon
// en si, que antes vivian todas apiladas en una sola pantalla larga. A
// pedido: "de talla mundial" -- se usa un tab bar con subrayado (patron de
// Linear/GitHub/Stripe para navegacion de nivel de pagina), distinto del
// estilo "pastilla" que ya usan los filtros por tipo mas abajo, para que
// la jerarquia quede clara de un vistazo.
const TABS_PAGINA = [
  { id: "buzon", label: "Buzon", Icon: Inbox },
  { id: "obligaciones", label: "Obligaciones", Icon: ListChecks },
  { id: "liquidacion", label: "Liquidación en vivo", Icon: Calculator },
  { id: "configuracion", label: "Configuracion", Icon: Settings },
];

export default function DetalleEmpresaPage() {
  const { id } = useParams();
  const router = useRouter();
  const searchParams = useSearchParams();
  const [empresa, setEmpresa] = useState(null);
  const [mensajes, setMensajes] = useState([]);
  const [cargando, setCargando] = useState(true);
  const [error, setError] = useState("");
  // ?tab=liquidacion llega desde la pestana Liquidacion en vivo de Cumplimiento.
  const [tabActiva, setTabActiva] = useState(() =>
    TABS_PAGINA.some((t) => t.id === searchParams.get("tab")) ? searchParams.get("tab") : "buzon"
  );
  // Buzon de Notificaciones (con PDF, con categorias) vs Buzon Mensajes
  // (bandeja separada dentro de SUNAT, sin PDF, sin categorias) -- antes
  // se mostraban mezclados en una sola lista, lo que restaba visibilidad.
  const [origenActivo, setOrigenActivo] = useState("notificaciones");
  const [filtroTipo, setFiltroTipo] = useState("Todos");
  // Llega desde las tarjetas/dashboard con ?filtro=pendientes|hoy para entrar
  // directo con ese recorte aplicado, ademas de las pestanas por tipo.
  const [filtroEspecial, setFiltroEspecial] = useState(searchParams.get("filtro"));
  const [pagina, setPagina] = useState(1);
  const [seleccionado, setSeleccionado] = useState(null); // mensaje completo
  const [pdfUrl, setPdfUrl] = useState(null);
  const pdfPedido = useRef(null); // el ultimo mensaje abierto: un PDF que llega tarde de otro se descarta
  const [cargandoPdf, setCargandoPdf] = useState(false);
  const [errorPdf, setErrorPdf] = useState("");
  // Cartera: usuarios del tenant, para el selector "Asignado a" (editable
  // solo por un admin -- un miembro solo la ve como dato, ver acceso.py).
  const [usuarios, setUsuarios] = useState([]);
  const [usuarioActual, setUsuarioActual] = useState(null);
  // Notificacion -> tarea: mensaje_id -> tarea, para saber cuales ya tienen
  // una creada (boton "Crear tarea" se vuelve "Ver tarea").
  const [tareasPorMensaje, setTareasPorMensaje] = useState({});
  const [mensajeParaTarea, setMensajeParaTarea] = useState(null); // mensaje completo | null
  const [mostrarEditarCredenciales, setMostrarEditarCredenciales] = useState(false);
  const [mostrarConfirmarEliminar, setMostrarConfirmarEliminar] = useState(false);
  const [entrandoA, setEntrandoA] = useState(null); // "sunat" | "declaraciones" | null
  const [verClave, setVerClave] = useState(false);
  const [historialClave, setHistorialClave] = useState(false);

  useEffect(() => {
    if (!getToken()) {
      router.replace("/login");
      return;
    }
    cargar();
    api.me().then(setUsuarioActual).catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  // Limpiar la blob URL anterior cada vez que se selecciona un mensaje
  // distinto o se sale de la pagina, para no acumular memoria.
  useEffect(() => {
    return () => {
      if (pdfUrl) URL.revokeObjectURL(pdfUrl);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pdfUrl]);

  async function cargar() {
    setCargando(true);
    setError("");
    try {
      const [datosEmpresa, datosMensajes, datosUsuarios, datosTareas] = await Promise.all([
        api.obtenerEmpresa(id),
        api.listarMensajes(id),
        api.listarUsuarios().catch(() => []),
        api.listarTareas({ empresaId: id }).catch(() => []),
      ]);
      setEmpresa(datosEmpresa);
      setMensajes(datosMensajes);
      setUsuarios(datosUsuarios);
      const porMensaje = {};
      for (const t of datosTareas) {
        if (t.mensaje_buzon_id) porMensaje[t.mensaje_buzon_id] = t;
      }
      setTareasPorMensaje(porMensaje);
    } catch (err) {
      setError(err.message);
    } finally {
      setCargando(false);
    }
  }

  async function cambiarAsignado(usuarioId) {
    try {
      await api.actualizarEmpresa(id, { activo: empresa.activo, asignado_a_usuario_id: usuarioId || null });
      cargar();
    } catch (err) {
      alert(err.message);
    }
  }

  async function cambiarPersonas(usuarioIds) {
    try {
      await api.cambiarPersonasEmpresa(id, usuarioIds);
      cargar();
    } catch (err) {
      alert(err.message);
    }
  }

  async function toggleLeido(mensaje) {
    try {
      await api.marcarLeido(id, mensaje.id, !mensaje.leido);
      cargar();
    } catch (err) {
      alert(err.message);
    }
  }

  async function marcarTodos() {
    try {
      const resultado = await api.marcarTodosLeidos(id);
      if (resultado.actualizados === 0) {
        alert("No habia mensajes pendientes.");
      }
      cargar();
    } catch (err) {
      alert(err.message);
    }
  }

  // Fase 3 (confiabilidad/observabilidad): marca/desmarca esta empresa como
  // la "cuenta controlada" que usa el chequeo canario (ver Salud del
  // sistema) -- un login de prueba periodico, separado de las consultas
  // normales, para enterarse de un cambio en el portal de SUNAT antes de
  // que un cliente lo reporte.
  async function toggleCanario() {
    try {
      await api.actualizarEmpresa(id, { activo: empresa.activo, es_canario: !empresa.es_canario });
      cargar();
    } catch (err) {
      alert(err.message);
    }
  }

  // Modulo de cronograma SUNAT: si esta empresa usa la fecha extendida de
  // "Buenos Contribuyentes y UESP" en vez del cronograma general por
  // ultimo digito de RUC (ver backend/app/cronograma_sunat.py).
  async function toggleBuenContribuyente() {
    try {
      await api.actualizarEmpresa(id, {
        activo: empresa.activo,
        es_buen_contribuyente: !empresa.es_buen_contribuyente,
      });
      cargar();
    } catch (err) {
      alert(err.message);
    }
  }

  async function confirmarEliminarEmpresa() {
    setMostrarConfirmarEliminar(false);
    try {
      await api.eliminarEmpresa(id);
      router.push("/empresas");
    } catch (err) {
      alert(err.message);
    }
  }

  // Ver (abrir el PDF o el contenido de texto) es lo que cuenta como
  // "leido" -- antes solo el boton manual lo marcaba, y el usuario podia
  // leer un mensaje entero sin que nunca se marcara como tal. Se hace en
  // segundo plano (no bloquea el visor) y en silencio: un fallo de red al
  // marcar no debe interrumpir la lectura.
  async function marcarLeidoAlAbrir(mensaje) {
    if (mensaje.leido) return;
    try {
      await api.marcarLeido(id, mensaje.id, true);
      setMensajes((prev) => prev.map((m) => (m.id === mensaje.id ? { ...m, leido: true } : m)));
      setSeleccionado((prev) => (prev && prev.id === mensaje.id ? { ...prev, leido: true } : prev));
    } catch {
      // silencioso -- no interrumpir la lectura por esto
    }
  }

  async function verPdf(mensaje) {
    pdfPedido.current = mensaje.id;
    setSeleccionado(mensaje);
    setErrorPdf("");
    setPdfUrl(null);
    setCargandoPdf(true);
    try {
      const url = await api.obtenerDocumentoUrl(id, mensaje.id);
      // Si mientras tanto se abrio otro mensaje, este PDF ya no va: no debe
      // aparecer debajo del asunto del otro.
      if (pdfPedido.current !== mensaje.id) {
        URL.revokeObjectURL(url);
        return;
      }
      setPdfUrl(url);
    } catch (err) {
      if (pdfPedido.current === mensaje.id) setErrorPdf(err.message);
    } finally {
      if (pdfPedido.current === mensaje.id) setCargandoPdf(false);
    }
    marcarLeidoAlAbrir(mensaje);
  }

  // Buzón Mensajes (origen="mensajes"): no tiene PDF, el contenido
  // completo ya viene incluido en la respuesta del mensaje (ver
  // MensajeBuzonResponse.contenido_texto) -- no hace falta ningun fetch
  // aparte, solo mostrarlo en el panel derecho en vez del visor de PDF.
  function verMensaje(mensaje) {
    pdfPedido.current = mensaje.id;
    setSeleccionado(mensaje);
    setErrorPdf("");
    setPdfUrl(null);
    setCargandoPdf(false);
    marcarLeidoAlAbrir(mensaje);
  }

  const hayPendientes = mensajes.some((m) => !m.leido);

  // Buzon de Notificaciones vs Buzon Mensajes -- ver comentario de
  // origenActivo arriba. origen="notificaciones" es el default del
  // backend (mensajes antiguos, de antes de que existiera Buzon Mensajes,
  // tambien caen aca).
  const mensajesNotificaciones = useMemo(
    () => mensajes.filter((m) => m.origen !== "mensajes"),
    [mensajes]
  );
  const mensajesBandeja = useMemo(() => mensajes.filter((m) => m.origen === "mensajes"), [mensajes]);

  // Pestanas por categoria -- SOLO tienen sentido para Notificaciones (la
  // clasificacion de tipo, ver lib/tiposMensaje.js, se pensó para esa
  // bandeja). Buzon Mensajes queda como lista simple, sin categorias, a
  // pedido.
  const pestanasTipo = useMemo(() => {
    const conteo = {};
    for (const m of mensajesNotificaciones) {
      const tipo = m.tipo || "Otros";
      conteo[tipo] = (conteo[tipo] || 0) + 1;
    }
    const ordenadas = Object.entries(conteo).sort((a, b) => b[1] - a[1]);
    return [["Todos", mensajesNotificaciones.length], ...ordenadas];
  }, [mensajesNotificaciones]);

  const inicioDeHoy = useMemo(() => new Date(inicioDeHoyPeruMs()), []);

  const listaBase = origenActivo === "notificaciones" ? mensajesNotificaciones : mensajesBandeja;

  const mensajesFiltrados = listaBase
    .filter((m) => origenActivo !== "notificaciones" || filtroTipo === "Todos" || (m.tipo || "Otros") === filtroTipo)
    .filter((m) => {
      if (filtroEspecial === "pendientes") return !m.leido;
      if (filtroEspecial === "hoy") return new Date(m.descubierto_en) >= inicioDeHoy;
      return true;
    });

  // Paginacion del lado del cliente -- a pedido: con muchos mensajes el
  // scroll no debe irse "hasta abajo", se corta en paginas de 20. Se
  // pagina sobre la lista ya filtrada (busqueda/pestanas se aplican
  // primero, la pagina es sobre el resultado).
  const POR_PAGINA = 10;
  const totalPaginas = Math.max(1, Math.ceil(mensajesFiltrados.length / POR_PAGINA));
  const paginaSegura = Math.min(pagina, totalPaginas);
  const mensajesPagina = mensajesFiltrados.slice(
    (paginaSegura - 1) * POR_PAGINA,
    paginaSegura * POR_PAGINA
  );

  useEffect(() => {
    setPagina(1);
  }, [origenActivo, filtroTipo, filtroEspecial]);

  // Al entrar al buzon, abrir directo el primer mensaje con PDF/contenido
  // en vez de dejar el visor en "Selecciona un mensaje..." -- el usuario
  // tenia que hacer un clic de mas cada vez que entraba. Solo dispara una
  // vez por carga (se detiene en cuanto hay algo seleccionado).
  useEffect(() => {
    if (cargando || seleccionado) return;
    const primero = mensajesFiltrados.find((m) => m.tiene_documento || m.contenido_texto);
    if (!primero) return;
    if (primero.tiene_documento) verPdf(primero);
    else verMensaje(primero);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cargando, mensajesFiltrados, seleccionado]);

  // A pedido: entrar a SUNAT o a Declaraciones y Pagos desde el mismo buzon,
  // sin volver a la lista de empresas.
  async function entrarA(destino) {
    setEntrandoA(destino);
    try {
      await abrirIngresoDirecto(id, destino);
    } catch (err) {
      alert(err.message);
    } finally {
      setEntrandoA(null);
    }
  }

  return (
    <div className="flex min-h-screen bg-surface">
      <Sidebar />
      <main className="min-w-0 flex-1 px-8 pb-8 pt-24 xl:px-12">
        <Link
          href="/empresas"
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3.5 py-2 text-sm font-semibold text-slate-600 shadow-sm transition-all duration-300 ease-out hover:-translate-y-0.5 hover:border-accent hover:text-accent"
        >
          <ArrowLeft size={15} strokeWidth={1.5} />
          Volver a empresas
        </Link>

        <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-2xl font-extrabold tracking-tight text-ink">
              {empresa ? empresa.razon_social : "Mensajes del buzon"}
            </h1>
            {empresa && (
              <div className="mt-1 flex flex-wrap items-center gap-2 text-sm text-slate-500">
                <span>RUC {empresa.ruc}</span>
                {empresa.fecha_inicio_actividades && (
                  <span title="De la Ficha RUC. Ninguna lectura pide a SUNAT meses anteriores a esta fecha.">
                    · Inicio de actividades {empresa.fecha_inicio_actividades.split("-").reverse().join("/")}
                  </span>
                )}
                {empresa.es_canario && (
                  <span className="flex items-center gap-1 rounded-full bg-accent-light px-2 py-0.5 text-[11px] font-semibold text-accent">
                    <RadioTower size={11} strokeWidth={1.75} />
                    Canario
                  </span>
                )}
                {empresa.es_buen_contribuyente && (
                  <span className="flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-emerald-700">
                    <Award size={11} strokeWidth={1.75} />
                    Buen Contribuyente
                  </span>
                )}
              </div>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={() => entrarA("sunat")}
            disabled={!!entrandoA}
            title="Entra directo a Operaciones en Linea de SUNAT, ya logueado, sin escribir nada."
            className="flex items-center gap-1.5 rounded-lg bg-emerald-50 px-4 py-2 text-sm font-bold text-emerald-700 transition-all duration-300 ease-out hover:-translate-y-0.5 disabled:cursor-not-allowed disabled:opacity-60 disabled:hover:translate-y-0"
          >
            {entrandoA === "sunat" ? <Loader2 size={15} strokeWidth={2} className="animate-spin" /> : <LogIn size={15} strokeWidth={2} />}
            {entrandoA === "sunat" ? "Entrando..." : "Ir a SUNAT"}
          </button>
          <button
            onClick={() => entrarA("declaraciones")}
            disabled={!!entrandoA}
            title="Entra directo a Mis Declaraciones y Pagos de SUNAT, ya logueado, sin escribir nada."
            className="flex items-center gap-1.5 rounded-lg bg-sky-50 px-4 py-2 text-sm font-bold text-sky-700 transition-all duration-300 ease-out hover:-translate-y-0.5 disabled:cursor-not-allowed disabled:opacity-60 disabled:hover:translate-y-0"
          >
            {entrandoA === "declaraciones" ? <Loader2 size={15} strokeWidth={2} className="animate-spin" /> : <LogIn size={15} strokeWidth={2} />}
            {entrandoA === "declaraciones" ? "Entrando..." : "Ir a Declaraciones y Pagos"}
          </button>
          {usuarioActual?.puede_ver_clave_sol && empresa && (
            <button
              onClick={() => setVerClave(true)}
              title="Con tu PIN ves el RUC, el usuario y la Clave SOL para copiarlos (PLAME, otro programa de SUNAT o para compartirla). Queda registrado."
              className="flex items-center gap-1.5 rounded-lg bg-accent-light px-4 py-2 text-sm font-bold text-accent transition-all duration-300 ease-out hover:-translate-y-0.5"
            >
              <KeyRound size={15} strokeWidth={2} />
              Ver Clave SOL
            </button>
          )}
          {usuarioActual?.rol === "admin" && empresa && (
            <button
              onClick={() => setHistorialClave(true)}
              title="Quién vio la Clave SOL de esta empresa, cuándo y para qué."
              className="flex items-center gap-1.5 rounded-lg border border-slate-200 px-3 py-2 text-sm font-medium text-slate-700 transition-all duration-300 ease-out hover:border-accent hover:text-accent"
            >
              <ShieldAlert size={15} strokeWidth={1.5} />
              Historial de la clave
            </button>
          )}
          <Link
            href={`/empresas/${id}/comprobantes`}
            title="Facturas, boletas y notas del SIRE con su PDF, XML y CDR bajados de SUNAT."
            className="flex items-center gap-1.5 rounded-lg border border-slate-200 px-4 py-2 text-sm font-medium text-slate-700 transition-all duration-300 ease-out hover:border-accent hover:text-accent"
          >
            <FileText size={15} strokeWidth={1.5} />
            Comprobantes de pago
          </Link>
          <button
            onClick={marcarTodos}
            disabled={!hayPendientes}
            className="flex items-center gap-1.5 rounded-lg border border-slate-200 px-4 py-2 text-sm font-medium text-slate-700 transition-all duration-300 ease-out hover:border-accent hover:text-accent disabled:cursor-not-allowed disabled:opacity-40"
          >
            <CheckCheck size={15} strokeWidth={1.5} />
            Marcar todos como leidos
          </button>
          </div>
        </div>

        {error && (
          <div className="mt-6 rounded-lg border border-red-100 bg-red-50 px-3 py-2.5 text-sm text-red-600">{error}</div>
        )}

        <div className="mt-5 flex gap-1 border-b border-slate-200">
          {TABS_PAGINA.map(({ id, label, Icon }) => (
            <button
              key={id}
              onClick={() => setTabActiva(id)}
              className={`flex items-center gap-1.5 border-b-2 px-4 py-2.5 text-sm font-semibold transition-colors duration-300 ease-out ${
                tabActiva === id
                  ? "border-accent text-accent"
                  : "border-transparent text-slate-500 hover:text-ink"
              }`}
            >
              <Icon size={15} strokeWidth={1.75} />
              {label}
              {id === "buzon" && hayPendientes && <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-accent" />}
            </button>
          ))}
        </div>

        {tabActiva === "obligaciones" && empresa && <SeccionObligaciones empresaId={id} />}

        {tabActiva === "liquidacion" && empresa && <SeccionLiquidacion empresaId={id} />}

        {tabActiva === "configuracion" && empresa && (
          <SeccionConfiguracion
            empresa={empresa}
            usuarios={usuarios}
            usuarioActual={usuarioActual}
            onCambiarAsignado={cambiarAsignado}
            onCambiarPersonas={cambiarPersonas}
            onToggleCanario={toggleCanario}
            onToggleBuenContribuyente={toggleBuenContribuyente}
            onEditarCredenciales={() => setMostrarEditarCredenciales(true)}
            onEliminar={() => setMostrarConfirmarEliminar(true)}
          />
        )}

        {tabActiva === "buzon" && (cargando ? (
          <p className="mt-8 text-sm text-slate-500">Cargando...</p>
        ) : mensajes.length === 0 ? (
          <p className="mt-8 text-sm text-slate-500">
            Todavia no hay mensajes guardados para esta empresa. Usa &quot;Consultar en vivo&quot; desde la lista de
            empresas.
          </p>
        ) : (
          <div className="mt-6 flex flex-col gap-6 xl:flex-row xl:items-start">
            {/* Panel izquierdo: Notificaciones/Mensajes + (solo Notificaciones) pestanas por tipo + lista */}
            <div className="min-w-0 xl:w-[34%] xl:shrink-0">
              <div className="flex gap-1.5">
                {[
                  ["notificaciones", "Notificaciones", mensajesNotificaciones.length],
                  ["mensajes", "Mensajes", mensajesBandeja.length],
                ].map(([id, label, cantidad]) => (
                  <button
                    key={id}
                    onClick={() => setOrigenActivo(id)}
                    className={`flex flex-1 items-center justify-center gap-1.5 rounded-lg px-3 py-2 text-xs font-semibold transition-colors duration-300 ease-out ${
                      origenActivo === id
                        ? "bg-ink text-white"
                        : "bg-slate-100 text-slate-600 hover:bg-slate-200"
                    }`}
                  >
                    {label}
                    <span
                      className={`rounded-full px-1.5 text-[11px] ${
                        origenActivo === id ? "bg-white/20" : "bg-white text-slate-500"
                      }`}
                    >
                      {cantidad}
                    </span>
                  </button>
                ))}
              </div>

              <button
                onClick={() => setFiltroEspecial(filtroEspecial === "pendientes" ? null : "pendientes")}
                className={`mt-2 flex w-full items-center justify-center gap-1.5 rounded-lg px-3 py-2 text-xs font-semibold transition-colors duration-300 ease-out ${
                  filtroEspecial === "pendientes"
                    ? "bg-accent text-white"
                    : "bg-slate-100 text-slate-600 hover:bg-slate-200"
                }`}
              >
                <Filter size={12} strokeWidth={1.5} />
                Solo no leidos
                <span
                  className={`rounded-full px-1.5 text-[11px] ${
                    filtroEspecial === "pendientes" ? "bg-white/20" : "bg-white text-slate-500"
                  }`}
                >
                  {listaBase.filter((m) => !m.leido).length}
                </span>
              </button>

              {filtroEspecial && filtroEspecial !== "pendientes" && ETIQUETAS_FILTRO_ESPECIAL[filtroEspecial] && (
                <div className="mt-3 flex items-center gap-2 rounded-lg bg-accent-light px-3 py-2 text-xs font-medium text-accent">
                  <Filter size={12} strokeWidth={1.5} />
                  Mostrando solo: {ETIQUETAS_FILTRO_ESPECIAL[filtroEspecial]}
                  <button
                    onClick={() => setFiltroEspecial(null)}
                    className="ml-auto flex items-center gap-1 rounded-full px-1.5 py-0.5 hover:bg-white/50"
                  >
                    <X size={12} strokeWidth={1.5} />
                    Quitar
                  </button>
                </div>
              )}

              {origenActivo === "notificaciones" && (
                <div className="mt-3 flex flex-wrap gap-1.5 border-b border-slate-100 pb-3">
                  {pestanasTipo.map(([tipo, cantidad]) => (
                    <button
                      key={tipo}
                      onClick={() => setFiltroTipo(tipo)}
                      className={`flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-medium transition-colors duration-300 ease-out ${
                        filtroTipo === tipo
                          ? "bg-accent text-white"
                          : "bg-slate-100 text-slate-600 hover:bg-slate-200"
                      }`}
                    >
                      {tipo !== "Todos" && (
                        <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${colorPuntoTipo(tipo)}`} />
                      )}
                      {tipo}
                      <span
                        className={`rounded-full px-1.5 text-[11px] ${
                          filtroTipo === tipo ? "bg-white/20" : "bg-white text-slate-500"
                        }`}
                      >
                        {cantidad}
                      </span>
                    </button>
                  ))}
                </div>
              )}

              <div className="surface-card mt-4 max-h-[80vh] divide-y divide-slate-100 overflow-y-auto">
                {mensajesFiltrados.length === 0 ? (
                  <p className="p-5 text-sm text-slate-500">
                    {origenActivo === "notificaciones"
                      ? "No hay notificaciones en esta categoria/filtro."
                      : "No hay mensajes en este filtro."}
                  </p>
                ) : (
                  mensajesPagina.map((m) => {
                    const esClickeable = m.tiene_documento || !!m.contenido_texto;
                    return (
                    <div
                      key={m.id}
                      onClick={() => {
                        // Sin PDF (con o sin contenido_texto) tambien se selecciona: el
                        // visor muestra el texto o el aviso de que no hay documento, y
                        // el mensaje queda leido. Antes, sin PDF ni texto solo se
                        // marcaba leido y el visor seguia con el PDF del mensaje
                        // anterior, como si fuera de este.
                        if (m.tiene_documento) verPdf(m);
                        else verMensaje(m);
                      }}
                      title={!esClickeable ? "SUNAT no generó documento para este mensaje" : undefined}
                      className={`cursor-pointer px-4 py-3.5 transition-colors duration-300 ease-out ${
                        seleccionado?.id === m.id ? "bg-accent-light" : m.leido ? "" : "bg-accent-light/30"
                      } hover:bg-accent-light/60`}
                    >
                      <div className="flex items-start gap-2.5">
                        <span
                          className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${m.leido ? "bg-slate-200" : "bg-accent"}`}
                        />
                        <div className="min-w-0 flex-1">
                          <div className={`text-sm ${m.leido ? "text-slate-600" : "font-semibold text-ink"}`}>
                            {m.asunto}
                          </div>
                          <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-slate-400">
                            <span>{fechaPeru(m.fecha_publicacion)}</span>
                            {m.tiene_documento && (
                              <span className="flex items-center gap-1 rounded-full bg-slate-100 px-2 py-0.5 font-medium text-slate-500">
                                <FileText size={11} strokeWidth={1.5} />
                                PDF
                              </span>
                            )}
                            {/* Antes solo se mostraba para origen="mensajes" -- pero
                                Buzón Notificaciones tambien tiene mensajes sin PDF
                                (ver jobs.py/adapter.py, respaldo de contenido_texto),
                                y sin este chip quedaban en la lista sin ninguna
                                indicacion de por que no se podian abrir. */}
                            {!m.tiene_documento && (
                              <span className="flex items-center gap-1 rounded-full bg-cyan-50 px-2 py-0.5 font-medium text-cyan-700">
                                <MessageSquare size={11} strokeWidth={1.5} />
                                {m.contenido_texto ? "Mensaje" : "Sin documento disponible"}
                              </span>
                            )}
                          </div>
                        </div>
                        {tareasPorMensaje[m.id] ? (
                          <Link
                            href="/tareas"
                            onClick={(e) => e.stopPropagation()}
                            title={`Ya tiene una tarea creada (${tareasPorMensaje[m.id].estado})`}
                            className="shrink-0 rounded-lg p-1.5 text-emerald-500 transition-colors duration-300 ease-out hover:bg-emerald-50"
                          >
                            <ClipboardCheck size={14} strokeWidth={1.5} />
                          </Link>
                        ) : (
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              setMensajeParaTarea(m);
                            }}
                            className="shrink-0 rounded-lg p-1.5 text-slate-400 transition-colors duration-300 ease-out hover:bg-slate-100 hover:text-accent"
                            title="Crear tarea a partir de esta notificacion"
                            aria-label="Crear tarea"
                          >
                            <ClipboardPlus size={14} strokeWidth={1.5} />
                          </button>
                        )}
                        <button
                          onClick={(e) => {
                            e.stopPropagation();
                            toggleLeido(m);
                          }}
                          className="shrink-0 rounded-lg p-1.5 text-slate-400 transition-colors duration-300 ease-out hover:bg-slate-100 hover:text-accent"
                          title={m.leido ? "Marcar no leido" : "Marcar leido"}
                          aria-label={m.leido ? "Marcar no leido" : "Marcar leido"}
                        >
                          {m.leido ? <Mail size={14} strokeWidth={1.5} /> : <MailOpen size={14} strokeWidth={1.5} />}
                        </button>
                      </div>
                    </div>
                    );
                  })
                )}
              </div>

              {totalPaginas > 1 && (
                <div className="mt-3 flex items-center justify-between gap-2 text-xs text-slate-500">
                  <button
                    onClick={() => setPagina((p) => Math.max(1, p - 1))}
                    disabled={paginaSegura <= 1}
                    className="flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1.5 font-medium text-slate-600 hover:border-accent hover:text-accent disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    <ChevronLeft size={13} strokeWidth={1.5} />
                    Anterior
                  </button>
                  <span>
                    Pagina {paginaSegura} de {totalPaginas} ({mensajesFiltrados.length} en total)
                  </span>
                  <button
                    onClick={() => setPagina((p) => Math.min(totalPaginas, p + 1))}
                    disabled={paginaSegura >= totalPaginas}
                    className="flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1.5 font-medium text-slate-600 hover:border-accent hover:text-accent disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    Siguiente
                    <ChevronRight size={13} strokeWidth={1.5} />
                  </button>
                </div>
              )}
            </div>

            {/* Panel derecho: visor de PDF o de contenido de texto (Buzón
                Mensajes), grande y fijo mientras se hace scroll a la lista */}
            <div className="min-w-0 flex-1 xl:sticky xl:top-6">
              <div className="surface-card flex h-[80vh] flex-col overflow-hidden xl:h-[calc(100vh-140px)]">
                {!seleccionado ? (
                  <div className="flex h-full flex-col items-center justify-center gap-2 p-8 text-center text-slate-400">
                    <FileText size={32} strokeWidth={1.2} />
                    <p className="text-sm">Selecciona un mensaje con PDF o contenido para verlo aqui</p>
                  </div>
                ) : (
                  <>
                    <div className="flex items-center justify-between border-b border-slate-100 px-5 py-3">
                      <span className="truncate text-sm font-semibold text-ink" title={seleccionado.asunto}>
                        {seleccionado.asunto}
                      </span>
                    </div>
                    {/* Antes esto miraba origen === "mensajes" para decidir texto vs
                        PDF -- pero Buzón Notificaciones tambien puede tener mensajes
                        sin PDF con contenido de respaldo (ver badge "Sin documento
                        disponible" en la lista), asi que lo que de verdad importa es
                        si HAY contenido_texto para mostrar, sin importar el origen. */}
                    {!seleccionado.tiene_documento && seleccionado.contenido_texto ? (
                      <div className="flex-1 overflow-y-auto p-5">
                        <p className="whitespace-pre-wrap text-sm leading-relaxed text-ink">
                          {seleccionado.contenido_texto}
                        </p>
                      </div>
                    ) : !seleccionado.tiene_documento ? (
                      <div className="flex h-full flex-col items-center justify-center gap-2 p-8 text-center">
                        <FileText size={32} strokeWidth={1.2} className="text-slate-300" />
                        <p className="font-semibold text-ink">Este mensaje no tiene PDF ni archivo adjunto</p>
                        <p className="max-w-md text-sm text-slate-500">
                          SUNAT no generó un documento para esta notificación o no se pudo descargar. Si necesitas el
                          detalle, revísalo directo en SUNAT con «Ir a SUNAT».
                        </p>
                      </div>
                    ) : cargandoPdf ? (
                      <div className="flex h-full flex-col items-center justify-center gap-2 text-slate-400">
                        <Loader2 size={24} strokeWidth={1.5} className="animate-spin" />
                        <p className="text-sm">Cargando documento...</p>
                      </div>
                    ) : errorPdf ? (
                      <div className="flex h-full flex-col items-center justify-center gap-2 p-8 text-center">
                        <Inbox size={28} strokeWidth={1.2} className="text-slate-300" />
                        <p className="text-sm text-red-600">{errorPdf}</p>
                      </div>
                    ) : (
                      <iframe src={pdfUrl} title={seleccionado.asunto} className="flex-1 border-0" />
                    )}
                  </>
                )}
              </div>
            </div>
          </div>
        ))}

        {mensajeParaTarea && (
          <ModalCrearTarea
            empresaId={id}
            mensaje={mensajeParaTarea}
            onCerrar={() => setMensajeParaTarea(null)}
            onCreada={() => {
              setMensajeParaTarea(null);
              cargar();
            }}
          />
        )}

        {mostrarEditarCredenciales && (
          <ModalEditarCredenciales
            empresaId={id}
            onCerrar={() => setMostrarEditarCredenciales(false)}
            onGuardado={() => {
              setMostrarEditarCredenciales(false);
              cargar();
            }}
          />
        )}

        {mostrarConfirmarEliminar && empresa && (
          <ConfirmDialog
            titulo={`Eliminar "${empresa.razon_social}"?`}
            mensaje="Se borra tambien su historial de mensajes, tareas y credenciales guardadas. Esto no se puede deshacer."
            textoConfirmar="Si, eliminar"
            peligroso
            onConfirmar={confirmarEliminarEmpresa}
            onCancelar={() => setMostrarConfirmarEliminar(false)}
          />
        )}

        {verClave && empresa && (
          <VentanaClaveSol
            empresa={{ empresa_id: empresa.id, ruc: empresa.ruc, razon_social: empresa.razon_social }}
            tienePin={usuarioActual?.tiene_pin}
            motivo={null}
            onPinCreado={() => setUsuarioActual((u) => ({ ...u, tiene_pin: true }))}
            onCerrar={() => setVerClave(false)}
          />
        )}
        {historialClave && empresa && (
          <VentanaHistorialClave empresa={empresa} onCerrar={() => setHistorialClave(false)} />
        )}
      </main>
    </div>
  );
}

const TEXTO_MOTIVO = Object.fromEntries(MOTIVOS_CLAVE_SOL.map((m) => [m.valor, m.texto]));

// Solo admin: quien vio la Clave SOL de la empresa, cuando y para que (backend/app/routers/clave_sol.py).
function VentanaHistorialClave({ empresa, onCerrar }) {
  const [vistas, setVistas] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api.historialClaveSol(empresa.id).then(setVistas).catch((e) => setError(e.message));
  }, [empresa.id]);

  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center bg-ink/60 p-6" onClick={onCerrar}>
      <div className="w-full max-w-lg rounded-2xl bg-white shadow-soft-lg" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-start justify-between gap-3 border-b border-slate-100 px-6 py-5">
          <div className="min-w-0">
            <h3 className="text-base font-bold text-ink">Historial de la Clave SOL</h3>
            <p className="truncate text-xs text-slate-500">
              {empresa.razon_social} · RUC {empresa.ruc}
            </p>
          </div>
          <button
            onClick={onCerrar}
            className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-slate-400 hover:bg-slate-100 hover:text-slate-600"
            aria-label="Cerrar"
          >
            <X size={15} strokeWidth={1.75} />
          </button>
        </div>
        <div className="max-h-[60vh] overflow-y-auto px-6 py-4">
          {error && <p className="rounded-lg bg-red-50 px-3 py-2 text-xs text-red-600">{error}</p>}
          {!vistas && !error && <p className="text-sm text-slate-500">Cargando...</p>}
          {vistas && vistas.length === 0 && <p className="text-sm text-slate-500">Nadie del estudio ha visto todavía la Clave SOL de esta empresa.</p>}
          {vistas && vistas.length > 0 && (
            <ul className="divide-y divide-slate-100">
              {vistas.map((v, i) => (
                <li key={i} className="py-2.5 text-sm">
                  <div className="flex items-center justify-between gap-3">
                    <span className="font-semibold text-ink">{v.usuario}</span>
                    <span className="shrink-0 text-xs text-slate-400">{fechaHoraPeru(v.creado_en, { dateStyle: "short", timeStyle: "short" })}</span>
                  </div>
                  <p className="text-xs text-slate-500">
                    {TEXTO_MOTIVO[v.motivo] || v.motivo}
                    {v.detalle ? `: ${v.detalle}` : ""}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}

// Todo lo que antes estaba apilado como botones sueltos en el encabezado
// (cartera, canario, buen contribuyente, credenciales, eliminar) -- a
// pedido: separarlo en su propia pestana para que el encabezado y el
// buzon no queden saturados. Zona de peligro (Eliminar) queda visualmente
// aparte del resto, ultima y en rojo, patron estandar de "danger zone".
function SeccionConfiguracion({
  empresa,
  usuarios,
  usuarioActual,
  onCambiarAsignado,
  onCambiarPersonas,
  onToggleCanario,
  onToggleBuenContribuyente,
  onEditarCredenciales,
  onEliminar,
}) {
  const esAdmin = usuarioActual?.rol === "admin";
  const porId = Object.fromEntries(usuarios.map((u) => [u.id, u]));
  const nombre = (uid) => {
    const u = porId[uid];
    return u ? u.nombre || u.email.split("@")[0] : "Alguien que ya no está";
  };
  const llevan = empresa.llevan_usuario_ids || [];
  const responsable = empresa.asignado_a_usuario_id;
  const libres = usuarios.filter((u) => !llevan.includes(u.id));

  return (
    <div className="mt-6 max-w-2xl space-y-4">
      <div className="surface-card divide-y divide-slate-100 p-1">
        <div className="p-4">
          <div className="flex items-center gap-2.5">
            <UserCog size={16} strokeWidth={1.5} className="shrink-0 text-slate-400" />
            <div>
              <p className="text-sm font-semibold text-ink">Quién la lleva</p>
              <p className="text-xs text-slate-500">
                Varias personas pueden llevarla y todas la ven. El responsable es quien responde por ella y guarda la
                API del SIRE.
              </p>
            </div>
          </div>
          <div className="mt-3 flex flex-wrap items-center gap-1.5 sm:pl-[26px]">
            {llevan.length === 0 && <span className="text-sm text-slate-400">Nadie la lleva todavía.</span>}
            {llevan.map((uid) => {
              const esResp = uid === responsable;
              return (
                <span
                  key={uid}
                  title={porId[uid]?.email}
                  className={`group inline-flex items-center gap-1.5 rounded-full py-1 pl-2.5 text-xs font-medium ring-1 ${
                    esAdmin ? "pr-1" : "pr-2.5"
                  } ${esResp ? "bg-accent-light/70 text-accent ring-accent/20" : "bg-white text-slate-600 ring-slate-200"}`}
                >
                  {esResp && <Star size={11} strokeWidth={2.25} className="fill-current" />}
                  {nombre(uid)}
                  {esResp && <span className="text-[10px] font-semibold opacity-75">· responsable</span>}
                  {esAdmin && !esResp && (
                    <button
                      type="button"
                      onClick={() => onCambiarAsignado(uid)}
                      title={`Hacer responsable a ${nombre(uid)}`}
                      className="rounded-full p-0.5 text-slate-300 hover:bg-amber-50 hover:text-amber-500"
                    >
                      <Star size={11} strokeWidth={2.25} />
                    </button>
                  )}
                  {esAdmin && (
                    <button
                      type="button"
                      onClick={() => onCambiarPersonas(llevan.filter((x) => x !== uid))}
                      title={`Quitársela a ${nombre(uid)}`}
                      className={`rounded-full p-0.5 ${esResp ? "text-accent/50 hover:bg-white hover:text-red-500" : "text-slate-300 hover:bg-red-50 hover:text-red-500"}`}
                    >
                      <X size={11} strokeWidth={2.5} />
                    </button>
                  )}
                </span>
              );
            })}
            {esAdmin && libres.length > 0 && (
              <select
                value=""
                onChange={(e) => e.target.value && onCambiarPersonas([...llevan, e.target.value])}
                className="rounded-full border border-dashed border-slate-300 bg-transparent px-2.5 py-1 text-xs font-medium text-slate-500 outline-none hover:border-accent hover:text-accent"
              >
                <option value="">+ Agregar persona</option>
                {libres.map((u) => (
                  <option key={u.id} value={u.id}>
                    {u.nombre || u.email}
                  </option>
                ))}
              </select>
            )}
          </div>
          {llevan.length > 0 && !responsable && (
            <p className="mt-2 text-[11px] text-amber-700 sm:pl-[26px]">
              Sin responsable: marca la estrella de quien responde por ella.
            </p>
          )}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 p-4">
          <div className="flex items-center gap-2.5">
            <RadioTower size={16} strokeWidth={1.5} className="shrink-0 text-slate-400" />
            <div>
              <p className="text-sm font-semibold text-ink">Cuenta canario</p>
              <p className="text-xs text-slate-500">
                Usar esta empresa como cuenta de prueba para el monitoreo automatico del login a SUNAT (ver Salud
                del sistema).
              </p>
            </div>
          </div>
          <button
            onClick={onToggleCanario}
            className={`shrink-0 rounded-lg border px-3.5 py-1.5 text-xs font-semibold transition-all duration-300 ease-out ${
              empresa.es_canario
                ? "border-accent bg-accent-light text-accent"
                : "border-slate-200 text-slate-500 hover:border-accent hover:text-accent"
            }`}
          >
            {empresa.es_canario ? "Activa" : "Activar"}
          </button>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 p-4">
          <div className="flex items-center gap-2.5">
            <Award size={16} strokeWidth={1.5} className="shrink-0 text-slate-400" />
            <div>
              <p className="text-sm font-semibold text-ink">Buen Contribuyente</p>
              <p className="text-xs text-slate-500">
                Usar la fecha de vencimiento extendida de &quot;Buenos Contribuyentes y UESP&quot; en vez del
                cronograma general por ultimo digito de RUC.
              </p>
            </div>
          </div>
          <button
            onClick={onToggleBuenContribuyente}
            className={`shrink-0 rounded-lg border px-3.5 py-1.5 text-xs font-semibold transition-all duration-300 ease-out ${
              empresa.es_buen_contribuyente
                ? "border-accent bg-accent-light text-accent"
                : "border-slate-200 text-slate-500 hover:border-accent hover:text-accent"
            }`}
          >
            {empresa.es_buen_contribuyente ? "Activo" : "Activar"}
          </button>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 p-4">
          <div className="flex items-center gap-2.5">
            <KeyRound size={16} strokeWidth={1.5} className="shrink-0 text-slate-400" />
            <div>
              <p className="text-sm font-semibold text-ink">Credenciales SOL</p>
              <p className="text-xs text-slate-500">Usuario y clave guardados para consultar el buzon de SUNAT.</p>
            </div>
          </div>
          <button
            onClick={onEditarCredenciales}
            className="shrink-0 rounded-lg border border-slate-200 px-3.5 py-1.5 text-xs font-semibold text-slate-600 transition-all duration-300 ease-out hover:border-accent hover:text-accent"
          >
            Cambiar
          </button>
        </div>
      </div>

      {esAdmin && (
        <div className="surface-card border-red-100 p-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <ShieldAlert size={16} strokeWidth={1.5} className="shrink-0 text-red-400" />
              <div>
                <p className="text-sm font-semibold text-red-700">Eliminar empresa</p>
                <p className="text-xs text-slate-500">
                  Borra tambien su historial de mensajes, tareas y credenciales guardadas. No se puede deshacer.
                </p>
              </div>
            </div>
            <button
              onClick={onEliminar}
              className="flex shrink-0 items-center gap-1.5 rounded-lg border border-red-200 px-3.5 py-1.5 text-xs font-semibold text-red-600 transition-all duration-300 ease-out hover:bg-red-50"
            >
              <Trash2 size={13} strokeWidth={1.5} />
              Eliminar
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

function ModalEditarCredenciales({ empresaId, onCerrar, onGuardado }) {
  const [usuarioSol, setUsuarioSol] = useState("");
  const [claveSol, setClaveSol] = useState("");
  const [claveSolRepetir, setClaveSolRepetir] = useState("");
  const [error, setError] = useState("");
  const [guardando, setGuardando] = useState(false);

  async function onSubmit(e) {
    e.preventDefault();
    setError("");
    if (claveSol !== claveSolRepetir) {
      setError("La clave SOL y su repeticion no coinciden.");
      return;
    }
    setGuardando(true);
    try {
      await api.actualizarCredencialesEmpresa(empresaId, usuarioSol, claveSol);
      onGuardado();
    } catch (err) {
      setError(err.message);
    } finally {
      setGuardando(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 px-4">
      <div className="surface-card w-full max-w-sm p-6">
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-bold text-ink">Cambiar usuario/clave SOL</h3>
          <button onClick={onCerrar} className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-ink" aria-label="Cerrar">
            <X size={16} strokeWidth={1.5} />
          </button>
        </div>
        <p className="mt-1 text-xs text-slate-500">
          Reemplaza por completo lo guardado -- usalo cuando el cliente cambio su clave en SUNAT.
        </p>

        {error && (
          <div className="mt-3 rounded-lg border border-red-100 bg-red-50 px-3 py-2 text-xs text-red-600">{error}</div>
        )}

        <form onSubmit={onSubmit} className="mt-4 space-y-3">
          <div>
            <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500">Usuario SOL</label>
            <input value={usuarioSol} onChange={(e) => setUsuarioSol(e.target.value)} required className="campo-input" />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500">Clave SOL</label>
            <input type="password" value={claveSol} onChange={(e) => setClaveSol(e.target.value)} required className="campo-input" />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500">Repetir clave SOL</label>
            <input type="password" value={claveSolRepetir} onChange={(e) => setClaveSolRepetir(e.target.value)} required className="campo-input" />
          </div>
          <button
            type="submit"
            disabled={guardando}
            className="flex w-full items-center justify-center gap-1.5 rounded-lg bg-accent py-2.5 text-sm font-semibold text-white shadow-soft transition-all duration-300 ease-out hover:-translate-y-0.5 hover:bg-accent-dark disabled:cursor-not-allowed disabled:opacity-60"
          >
            {guardando && <Loader2 size={15} strokeWidth={2} className="animate-spin" />}
            {guardando ? "Guardando..." : "Guardar credenciales"}
          </button>
        </form>
      </div>
    </div>
  );
}

// Notificacion -> tarea: se le pide al usuario la fecha real (si el
// documento la trae), en vez de que el sistema invente un plazo legal --
// ver la decision tomada para esta funcionalidad en el analisis del
// producto. La tarea queda vinculada al mensaje via mensaje_buzon_id y
// alimenta tanto /tareas como el calendario de /cronograma.
function ModalCrearTarea({ empresaId, mensaje, onCerrar, onCreada }) {
  const [titulo, setTitulo] = useState(mensaje.asunto);
  const [fechaVencimiento, setFechaVencimiento] = useState("");
  const [prioridad, setPrioridad] = useState("media");
  const [observaciones, setObservaciones] = useState("");
  const [error, setError] = useState("");
  const [guardando, setGuardando] = useState(false);

  async function onSubmit(e) {
    e.preventDefault();
    setError("");
    setGuardando(true);
    try {
      await api.crearTareaManual({
        empresa_id: empresaId,
        mensaje_buzon_id: mensaje.id,
        titulo,
        tipo: "notificacion",
        fecha_vencimiento: fechaVencimiento ? new Date(fechaVencimiento).toISOString() : null,
        prioridad,
        observaciones: observaciones || null,
      });
      onCreada();
    } catch (err) {
      setError(err.message);
    } finally {
      setGuardando(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 px-4">
      <div className="surface-card w-full max-w-md p-6">
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-bold text-ink">Crear tarea desde esta notificacion</h3>
          <button
            onClick={onCerrar}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-ink"
            aria-label="Cerrar"
          >
            <X size={16} strokeWidth={1.5} />
          </button>
        </div>

        {error && (
          <div className="mt-3 rounded-lg border border-red-100 bg-red-50 px-3 py-2 text-xs text-red-600">{error}</div>
        )}

        <form onSubmit={onSubmit} className="mt-4 space-y-3">
          <div>
            <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500">Titulo</label>
            <input value={titulo} onChange={(e) => setTitulo(e.target.value)} required className="campo-input" />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500">
                Fecha de vencimiento
              </label>
              <input
                type="date"
                value={fechaVencimiento}
                onChange={(e) => setFechaVencimiento(e.target.value)}
                className="campo-input"
              />
              <p className="mt-1 text-[11px] text-slate-400">
                Opcional -- solo si el documento trae un plazo explicito.
              </p>
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500">Prioridad</label>
              <select value={prioridad} onChange={(e) => setPrioridad(e.target.value)} className="campo-input">
                <option value="baja">Baja</option>
                <option value="media">Media</option>
                <option value="alta">Alta</option>
                <option value="urgente">Urgente</option>
              </select>
            </div>
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500">
              Observaciones
            </label>
            <textarea
              value={observaciones}
              onChange={(e) => setObservaciones(e.target.value)}
              rows={3}
              className="campo-input"
            />
          </div>
          <button
            type="submit"
            disabled={guardando}
            className="flex w-full items-center justify-center gap-1.5 rounded-lg bg-accent py-2.5 text-sm font-semibold text-white shadow-soft transition-all duration-300 ease-out hover:-translate-y-0.5 hover:bg-accent-dark disabled:cursor-not-allowed disabled:opacity-60"
          >
            {guardando && <Loader2 size={15} strokeWidth={2} className="animate-spin" />}
            {guardando ? "Creando..." : "Crear tarea"}
          </button>
        </form>
      </div>
    </div>
  );
}

const ETIQUETAS_TIPO_OBLIGACION = {
  igv_renta: "IGV-Renta",
  planilla: "Planilla",
  afp: "AFP",
  sbs: "Reporte SBS",
  cts: "CTS",
  itan: "ITAN",
  sire: "SIRE",
  otro: "Otro",
};

const ETIQUETAS_REGLA = {
  cronograma_sunat: "Sigue el cronograma SUNAT (misma fecha que IGV-Renta/PLAME)",
  cronograma_sire: "Sigue el cronograma SIRE (Atraso de Registros Electronicos)",
  dia_fijo_mes: "Vence un dia fijo cada mes",
  dia_fijo_anual: "Vence un dia y mes fijo cada anio",
  manual: "Sin regla automatica -- se carga la fecha a mano cada vez",
};

// Mismos colores que usa el modulo Tareas para pintar la prioridad -- la
// obligacion solo define el default que hereda cada tarea que genera (ver
// EmpresaObligacion.prioridad en el backend), asi que conviene que se lea
// igual en los dos lugares.
const COLOR_PRIORIDAD = {
  baja: "bg-slate-100 text-slate-600",
  media: "bg-blue-50 text-blue-700",
  alta: "bg-amber-100 text-amber-800",
  urgente: "bg-red-100 text-red-700",
};

const MESES = [
  "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio",
  "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre",
];

function formatearMesesActivos(mesesActivos) {
  if (!mesesActivos) return "";
  const meses = mesesActivos
    .split(",")
    .map((m) => parseInt(m, 10))
    .filter((m) => m >= 1 && m <= 12)
    .sort((a, b) => a - b)
    .map((m) => MESES[m - 1]);
  return meses.join(", ");
}

// Modulo de Tareas/Agenda: que obligaciones RECURRENTES tiene esta empresa
// ademas del cronograma general (que aplica solo con estar activa). No
// todas las empresas tienen planilla, ni todas son AFP, ni todas reportan
// a la SBS -- esta seccion es donde se configura cual le toca a cada una.
function SeccionObligaciones({ empresaId }) {
  const [obligaciones, setObligaciones] = useState([]);
  const [cargando, setCargando] = useState(true);
  const [mostrarForm, setMostrarForm] = useState(false);
  const [obligacionAEliminar, setObligacionAEliminar] = useState(null);

  useEffect(() => {
    cargar();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [empresaId]);

  async function cargar() {
    setCargando(true);
    try {
      const data = await api.listarObligaciones(empresaId);
      setObligaciones(data);
    } catch (err) {
      // silencioso -- no es critico para el resto de la pagina
    } finally {
      setCargando(false);
    }
  }

  async function toggleActiva(ob) {
    try {
      await api.actualizarObligacion(ob.id, { activa: !ob.activa });
      cargar();
    } catch (err) {
      alert(err.message);
    }
  }

  async function eliminar(ob) {
    setObligacionAEliminar(null);
    try {
      await api.eliminarObligacion(ob.id);
      cargar();
    } catch (err) {
      alert(err.message);
    }
  }

  return (
    <div className="surface-card mt-6 p-5">
      <div className="flex items-center justify-between">
        <h2 className="flex items-center gap-1.5 text-sm font-bold uppercase tracking-wide text-slate-500">
          <ListChecks size={14} strokeWidth={1.75} className="text-slate-400" />
          Obligaciones de esta empresa
        </h2>
        <button
          onClick={() => setMostrarForm((v) => !v)}
          className="flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-600 transition-all duration-300 ease-out hover:border-accent hover:text-accent"
        >
          {mostrarForm ? <X size={13} strokeWidth={1.5} /> : <Plus size={13} strokeWidth={1.5} />}
          {mostrarForm ? "Cancelar" : "Agregar"}
        </button>
      </div>

      {cargando ? (
        <p className="mt-3 text-sm text-slate-500">Cargando...</p>
      ) : obligaciones.length === 0 && !mostrarForm ? (
        <p className="mt-3 text-sm text-slate-500">
          Sin obligaciones extra configuradas -- solo el cronograma general (IGV-Renta/PLAME).
        </p>
      ) : (
        <div className="mt-3 space-y-2">
          {obligaciones.map((ob) => (
            <div
              key={ob.id}
              className={`flex items-center justify-between gap-3 rounded-lg border px-3.5 py-2.5 ${
                ob.activa ? "border-slate-200" : "border-slate-100 bg-slate-50/60 opacity-60"
              }`}
            >
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="rounded-full bg-accent-light px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-accent">
                    {ETIQUETAS_TIPO_OBLIGACION[ob.tipo] || ob.tipo}
                  </span>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide ${
                      COLOR_PRIORIDAD[ob.prioridad] || COLOR_PRIORIDAD.media
                    }`}
                  >
                    {ob.prioridad}
                  </span>
                  <span className="text-sm font-medium text-ink">{ob.nombre}</span>
                </div>
                <p className="mt-0.5 text-xs text-slate-500">
                  {ETIQUETAS_REGLA[ob.regla_vencimiento]}
                  {ob.regla_vencimiento === "dia_fijo_mes" && ob.dia_fijo ? ` (dia ${ob.dia_fijo})` : ""}
                  {ob.regla_vencimiento === "dia_fijo_anual" && ob.dia_fijo && ob.mes_fijo
                    ? ` (${ob.dia_fijo} de ${MESES[ob.mes_fijo - 1]})`
                    : ""}
                  {(ob.regla_vencimiento === "dia_fijo_mes" || ob.regla_vencimiento === "cronograma_sunat") &&
                  ob.meses_activos
                    ? ` -- solo en: ${formatearMesesActivos(ob.meses_activos)}`
                    : ""}
                </p>
              </div>
              <div className="flex shrink-0 items-center gap-1">
                <button
                  onClick={() => toggleActiva(ob)}
                  className="rounded-lg px-2 py-1 text-[11px] font-semibold text-slate-500 hover:bg-slate-100"
                >
                  {ob.activa ? "Desactivar" : "Activar"}
                </button>
                <button
                  onClick={() => setObligacionAEliminar(ob)}
                  className="flex items-center justify-center rounded-lg p-1.5 text-slate-400 hover:bg-red-50 hover:text-red-600"
                  aria-label="Eliminar"
                >
                  <Trash2 size={14} strokeWidth={1.5} />
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {mostrarForm && (
        <FormularioObligacion
          empresaId={empresaId}
          onCreada={() => {
            setMostrarForm(false);
            cargar();
          }}
        />
      )}

      {obligacionAEliminar && (
        <ConfirmDialog
          titulo={`Eliminar la obligacion "${obligacionAEliminar.nombre}"?`}
          mensaje="Las tareas ya generadas no se borran."
          textoConfirmar="Si, eliminar"
          peligroso
          onConfirmar={() => eliminar(obligacionAEliminar)}
          onCancelar={() => setObligacionAEliminar(null)}
        />
      )}
    </div>
  );
}

const PRESETS_MESES_ACTIVOS = [
  { etiqueta: "CTS (May y Nov)", meses: [5, 11] },
  { etiqueta: "Bimestral", meses: [1, 3, 5, 7, 9, 11] },
  { etiqueta: "Trimestral", meses: [1, 4, 7, 10] },
  { etiqueta: "ITAN 9 cuotas (Abr-Dic)", meses: [4, 5, 6, 7, 8, 9, 10, 11, 12] },
];

function FormularioObligacion({ empresaId, onCreada }) {
  const [tipo, setTipo] = useState("planilla");
  const [nombre, setNombre] = useState("Planilla mensual");
  const [reglaVencimiento, setReglaVencimiento] = useState("cronograma_sunat");
  const [diaFijo, setDiaFijo] = useState(5);
  const [mesFijo, setMesFijo] = useState(2);
  const [mesesEspecificos, setMesesEspecificos] = useState(false);
  const [mesesActivos, setMesesActivos] = useState([]);
  const [prioridad, setPrioridad] = useState("media");
  const [error, setError] = useState("");
  const [guardando, setGuardando] = useState(false);

  const permiteMesesActivos = reglaVencimiento === "cronograma_sunat" || reglaVencimiento === "dia_fijo_mes";

  function toggleMes(mes) {
    setMesesActivos((prev) => (prev.includes(mes) ? prev.filter((m) => m !== mes) : [...prev, mes].sort((a, b) => a - b)));
  }

  async function onSubmit(e) {
    e.preventDefault();
    setError("");
    if (permiteMesesActivos && mesesEspecificos && mesesActivos.length === 0) {
      setError("Elige al menos un mes, o desmarca \"meses especificos\".");
      return;
    }
    setGuardando(true);
    try {
      await api.crearObligacion(empresaId, {
        tipo,
        nombre,
        regla_vencimiento: reglaVencimiento,
        dia_fijo: reglaVencimiento === "dia_fijo_mes" || reglaVencimiento === "dia_fijo_anual" ? Number(diaFijo) : null,
        mes_fijo: reglaVencimiento === "dia_fijo_anual" ? Number(mesFijo) : null,
        meses_activos: permiteMesesActivos && mesesEspecificos ? mesesActivos.join(",") : null,
        prioridad,
      });
      onCreada();
    } catch (err) {
      setError(err.message);
    } finally {
      setGuardando(false);
    }
  }

  return (
    <form onSubmit={onSubmit} className="mt-4 rounded-lg border border-dashed border-slate-300 p-4">
      {error && (
        <div className="mb-3 rounded-lg border border-red-100 bg-red-50 px-3 py-2 text-xs text-red-600">{error}</div>
      )}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500">Tipo</label>
          <select value={tipo} onChange={(e) => setTipo(e.target.value)} className="campo-input">
            <option value="igv_renta">IGV-Renta</option>
            <option value="planilla">Planilla</option>
            <option value="afp">AFP</option>
            <option value="sbs">Reporte SBS</option>
            <option value="cts">CTS</option>
            <option value="itan">ITAN</option>
            <option value="sire">SIRE</option>
            <option value="otro">Otro</option>
          </select>
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500">Nombre</label>
          <input value={nombre} onChange={(e) => setNombre(e.target.value)} required className="campo-input" />
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500">Prioridad</label>
          <select value={prioridad} onChange={(e) => setPrioridad(e.target.value)} className="campo-input">
            <option value="baja">Baja</option>
            <option value="media">Media</option>
            <option value="alta">Alta</option>
            <option value="urgente">Urgente</option>
          </select>
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500">Regla de vencimiento</label>
          <select value={reglaVencimiento} onChange={(e) => setReglaVencimiento(e.target.value)} className="campo-input">
            <option value="cronograma_sunat">Cronograma SUNAT (IGV-Renta/Planilla/AFP via PLAME)</option>
            <option value="cronograma_sire">Cronograma SIRE (Atraso de Registros Electronicos)</option>
            <option value="dia_fijo_mes">Dia fijo del mes</option>
            <option value="dia_fijo_anual">Dia y mes fijo cada anio</option>
            <option value="manual">Manual (SBS, sin regla fija)</option>
          </select>
        </div>
        {(reglaVencimiento === "dia_fijo_mes" || reglaVencimiento === "dia_fijo_anual") && (
          <div>
            <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500">Dia del mes</label>
            <input
              type="number"
              min={1}
              max={31}
              value={diaFijo}
              onChange={(e) => setDiaFijo(e.target.value)}
              className="campo-input"
            />
          </div>
        )}
        {reglaVencimiento === "dia_fijo_anual" && (
          <div>
            <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500">Mes</label>
            <select value={mesFijo} onChange={(e) => setMesFijo(e.target.value)} className="campo-input">
              {MESES.map((nombreMes, idx) => (
                <option key={idx + 1} value={idx + 1}>{nombreMes}</option>
              ))}
            </select>
          </div>
        )}
      </div>

      {permiteMesesActivos && (
        <div className="mt-3 rounded-lg border border-slate-100 bg-slate-50/60 p-3">
          <label className="flex items-center gap-2 text-xs font-medium text-slate-600">
            <input
              type="checkbox"
              checked={mesesEspecificos}
              onChange={(e) => setMesesEspecificos(e.target.checked)}
              className="h-3.5 w-3.5 rounded border-slate-300"
            />
            Repetir solo en meses especificos (en vez de todos los meses) -- para CTS, ITAN en cuotas, bimestral,
            trimestral, etc.
          </label>
          {mesesEspecificos && (
            <div className="mt-2.5">
              <div className="mb-2 flex flex-wrap gap-1.5">
                {PRESETS_MESES_ACTIVOS.map((preset) => (
                  <button
                    key={preset.etiqueta}
                    type="button"
                    onClick={() => setMesesActivos(preset.meses)}
                    className="rounded-full border border-slate-200 bg-white px-2 py-0.5 text-[11px] text-slate-500 hover:border-accent hover:text-accent"
                  >
                    {preset.etiqueta}
                  </button>
                ))}
              </div>
              <div className="flex flex-wrap gap-1.5">
                {MESES.map((nombreMes, idx) => {
                  const mes = idx + 1;
                  const activo = mesesActivos.includes(mes);
                  return (
                    <button
                      key={mes}
                      type="button"
                      onClick={() => toggleMes(mes)}
                      className={`rounded-lg border px-2 py-1 text-[11px] font-medium transition-colors ${
                        activo
                          ? "border-accent bg-accent-light text-accent"
                          : "border-slate-200 bg-white text-slate-500 hover:bg-slate-50"
                      }`}
                    >
                      {nombreMes.slice(0, 3)}
                    </button>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      )}

      <button
        type="submit"
        disabled={guardando}
        className="mt-3 flex items-center gap-1.5 rounded-lg bg-accent px-3.5 py-2 text-xs font-semibold text-white shadow-soft transition-all duration-300 ease-out hover:-translate-y-0.5 hover:bg-accent-dark disabled:cursor-not-allowed disabled:opacity-60"
      >
        {guardando && <Loader2 size={13} strokeWidth={1.5} className="animate-spin" />}
        {guardando ? "Guardando..." : "Agregar obligacion"}
      </button>
    </form>
  );
}
