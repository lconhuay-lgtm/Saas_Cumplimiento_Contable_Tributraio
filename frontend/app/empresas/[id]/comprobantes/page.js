"use client";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import {
  AlertTriangle, ArrowLeft, Calendar, CalendarDays, CalendarRange, Check, CheckCircle2, ChevronLeft, ChevronRight, Circle, CloudDownload, Download,
  ExternalLink, FileArchive, FileCode2, FileSpreadsheet, FileText, Loader2, Lock, ShieldCheck, Upload, X,
} from "lucide-react";
import Sidebar from "../../../../components/Sidebar";
import { api, getToken } from "../../../../lib/api";
import { mayuscula, ultimosMeses } from "../../../../lib/comprobantes";
import { textoPeriodo } from "../../../../lib/liquidacion";

// Comprobantes de pago de la empresa (PLAN_COMPROBANTES_DE_PAGO.md, Fase 3).
// La lista sale del SIRE ya leido y los datos, PDF, XML y CDR se bajan de la
// consulta de comprobantes de SUNAT (backend: app/cpe.py), una sola vez por
// RUC aunque la empresa este en varios estudios. Cada estudio la ve solo si su
// Clave SOL entra bien a SUNAT.
const BOTON =
  "inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3.5 py-2 text-sm font-semibold text-slate-600 shadow-sm transition-colors hover:border-accent hover:text-accent disabled:opacity-50";
const PRIMARIO =
  "inline-flex items-center gap-1.5 rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-white shadow-soft transition-all duration-300 ease-out hover:-translate-y-0.5 hover:bg-accent-dark disabled:cursor-not-allowed disabled:opacity-60 disabled:hover:translate-y-0";
const SELECT = "rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm font-semibold text-ink";

// Tabla 10 de SUNAT (los del SIRE). SUNAT entrega 01, 03, 04, 07 y 08; los demas se sustentan con un PDF adjunto.
const TIPOS = {
  "00": "Otro documento", "01": "Factura", "02": "Recibo por honorarios", "03": "Boleta", "04": "Liquidación de compra",
  "05": "Boleto aéreo", "06": "Carta de porte aéreo", "07": "Nota de crédito", "08": "Nota de débito", "10": "Recibo de arrendamiento",
  "11": "Póliza de bolsa", "12": "Ticket", "13": "Documento bancario o de seguros", "14": "Recibo de servicios públicos",
  "15": "Boleto de transporte", "16": "Boleto de viaje", "18": "Documento de AFP", "21": "Documento de carga", "23": "Póliza de adjudicación",
  "26": "Recibo de agua de riego", "28": "Etiqueta de TUUA", "29": "Documento de remate", "30": "Documento de tarjeta de crédito",
  "34": "Documento del operador", "35": "Documento del partícipe", "37": "Documento de revisión técnica", "46": "Formulario de declaración y pago",
  "48": "Comprobante de operaciones (Ley 29215)", "50": "DAM (importación)", "52": "Despacho simplificado", "53": "Declaración de mensajería",
  "54": "Liquidación de cobranza", "87": "Nota de crédito especial", "88": "Nota de débito especial", "91": "Comprobante de no domiciliado",
  "97": "Nota de crédito de no domiciliado", "98": "Nota de débito de no domiciliado",
};
const LIBROS = [
  { id: "", texto: "Todos" },
  { id: "RVIE", texto: "Ventas" },
  { id: "RCE", texto: "Compras" },
];
const ARCHIVOS = [
  { tipo: "pdf", texto: "PDF" },
  { tipo: "xml", texto: "XML" },
  { tipo: "cdr", texto: "CDR" },
];
// Estado de cada archivo (CpeArchivo.estado): como se ve y que explica.
const ESTADO_ARCHIVO = {
  ok: { chip: "bg-emerald-50 text-emerald-700 hover:bg-emerald-100", ayuda: "Descargado: clic para abrir" },
  pendiente: { chip: "bg-slate-100 text-slate-500", ayuda: "Por bajar de SUNAT" },
  error: { chip: "bg-amber-50 text-amber-700", ayuda: "SUNAT no respondió; se vuelve a intentar" },
  a_pedido: { chip: "border border-dashed border-slate-300 text-slate-400", ayuda: "Se trae cuando lo pidas (Traer ahora de SUNAT)" },
  no_existe: { chip: "bg-slate-50 text-slate-300 line-through", ayuda: "SUNAT no lo tiene" },
  antiguo: { chip: "bg-slate-50 text-slate-400", ayuda: "Antiguo: SUNAT lo entrega solo por pedido masivo (próximamente)" },
  manual: { chip: "border border-dashed border-amber-300 text-amber-600", ayuda: "SUNAT no lo entrega: adjunta su PDF" },
  // El "PDF" es el reporte armado con la consulta anterior de SUNAT (no es el comprobante original).
  reporte: { chip: "bg-sky-50 text-sky-700 hover:bg-sky-100", ayuda: "reporte de la consulta de SUNAT (sin validez tributaria): clic para ver" },
};
const SITUACIONES = [
  { id: "todos", texto: "Todos los estados" },
  { id: "listos", texto: "Con archivos" },
  { id: "por_bajar", texto: "Por bajar" },
  { id: "a_pedido", texto: "Boletas a pedido" },
  { id: "sin_sunat", texto: "No están en SUNAT" },
  { id: "sin_sustento", texto: "Sin sustento" },
];
// Nota corta bajo los archivos cuando el comprobante no esta completo.
const NOTA = {
  por_bajar: (c) => (c.estado_consulta === "error" ? "SUNAT no respondió; se reintenta" : "Por bajar"),
  a_pedido: (c) => (c.tipo === "03" ? "Llega con el pedido masivo del mes" : "Se baja cuando la pidas"),
  sin_sunat: (c) => (c.estado_consulta === "antiguo" ? "Antiguo: por pedido masivo" : "No está en SUNAT"),
  sin_sustento: () => "Sin sustento: adjunta el PDF",
};
const ESTADO_SUNAT = {
  1: { texto: "De baja", chip: "bg-red-50 text-red-700" },
  2: { texto: "Anulado", chip: "bg-red-50 text-red-700" },
};

const MONTO = new Intl.NumberFormat("es-PE", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function monto(n) {
  return n === null || n === undefined ? "" : MONTO.format(n);
}

function dia(iso) {
  if (!iso) return "";
  const [a, m, d] = iso.slice(0, 10).split("-");
  return `${d}/${m}/${a}`;
}

function tipo(c) {
  return TIPOS[c.tipo] || `Tipo ${c.tipo}`;
}

function situacion(c) {
  if (c.estado_consulta === "manual") return tienePdf(c) ? "listos" : "sin_sustento";
  if (c.estado_consulta === "reporte") return "listos";
  if (c.estado_consulta === "a_pedido") return "a_pedido";
  if (c.estado_consulta === "no_existe" || c.estado_consulta === "antiguo") return "sin_sunat";
  if (c.estado_consulta === "ok" && c.archivos.every((a) => a.estado !== "pendiente" && a.estado !== "error")) return "listos";
  return "por_bajar";
}

function guardarComo(url, nombre, liberar = true) {
  const a = document.createElement("a");
  a.href = url;
  a.download = nombre;
  a.click();
  if (liberar) setTimeout(() => URL.revokeObjectURL(url), 10000);
}

const PARTE_LIBRO = { RVIE: " ventas", RCE: " compras" };
const CANTIDAD = new Intl.NumberFormat("es-PE");

/** Cuantos comprobantes del mes hay en cada situacion, para la barra de avance. */
function contarAvance(comprobantes) {
  const n = { total: comprobantes.length, listos: 0, por_bajar: 0, error: 0, masivo: 0, a_pedido: 0, sin_sunat: 0, sin_sustento: 0, de_masivo: 0 };
  comprobantes.forEach((c) => {
    const s = situacion(c);
    if (s === "a_pedido") n[c.tipo === "03" && c.libro === "RVIE" ? "masivo" : "a_pedido"] += 1;
    else if (s === "por_bajar") n[c.estado_consulta === "error" || c.archivos.some((a) => a.estado === "error") ? "error" : "por_bajar"] += 1;
    else n[s] += 1;
    if (c.tipo === "03" && c.estado_consulta === "ok" && c.archivos.some((a) => a.tipo === "pdf" && a.estado === "a_pedido")) n.de_masivo += 1;
  });
  return n;
}

// Tramos de la barra, en orden, con su color y su leyenda.
const TRAMOS = [
  { id: "listos", color: "bg-emerald-500", texto: "con archivos" },
  { id: "por_bajar", color: "bg-sky-400", texto: "por traer" },
  { id: "error", color: "bg-amber-400", texto: "SUNAT no respondió (se reintenta)" },
  { id: "masivo", color: "bg-sky-200", texto: "boletas por pedido masivo" },
  { id: "a_pedido", color: "bg-slate-300", texto: "a pedido" },
  { id: "sin_sunat", color: "bg-slate-400", texto: "no están en SUNAT" },
  { id: "sin_sustento", color: "bg-amber-200", texto: "sin sustento (adjuntar PDF)" },
];

function Etapa({ estado, titulo, children }) {
  const icono = {
    hecho: <CheckCircle2 size={16} strokeWidth={2} className="text-emerald-600" />,
    trabajando: <Loader2 size={16} className="animate-spin text-accent" />,
    aviso: <AlertTriangle size={16} strokeWidth={1.75} className="text-amber-500" />,
    espera: <Circle size={16} strokeWidth={1.75} className="text-slate-300" />,
  }[estado];
  return (
    <div className="flex min-w-[200px] flex-1 items-start gap-2">
      <span className="mt-0.5 shrink-0">{icono}</span>
      <div>
        <p className="text-xs font-semibold text-ink">{titulo}</p>
        <p className="text-xs text-slate-500">{children}</p>
      </div>
    </div>
  );
}

/** Barra con el avance del mes y la etapa en que va la descarga de SUNAT. */
function AvanceDelMes({ comprobantes, datos }) {
  const n = useMemo(() => contarAvance(comprobantes), [comprobantes]);
  if (!n.total) return null;
  const porcentaje = Math.floor((n.listos * 100) / n.total);
  const faltan = n.por_bajar + n.error;
  const trabajando = datos.bajando && !datos.sin_ingreso;
  let situacionGeneral;
  if (datos.sin_ingreso) situacionGeneral = { texto: "En pausa: SUNAT no dejó entrar con la Clave SOL; se reintenta en unas horas", color: "text-amber-700" };
  else if (trabajando) situacionGeneral = { texto: "Trayendo de SUNAT · se actualiza sola", color: "text-accent" };
  else if (!faltan && !n.masivo) situacionGeneral = { texto: "Todo lo que SUNAT entrega ya está", color: "text-emerald-700" };
  else situacionGeneral = { texto: "Detenido: usa “Traer de SUNAT” para completar", color: "text-slate-500" };

  let masivo;
  if (datos.masivo_estado === "preparando") masivo = ["trabajando", `SUNAT está preparando el archivo de ${CANTIDAD.format(n.masivo)} boletas`];
  else if (datos.masivo_estado === "en_cola") masivo = [trabajando ? "trabajando" : "espera", `${CANTIDAD.format(n.masivo)} boletas en cola para pedir`];
  else if (n.masivo) masivo = ["espera", `${CANTIDAD.format(n.masivo)} boletas por pedir`];

  return (
    <div className="mt-4 rounded-xl border border-slate-200 bg-white px-5 py-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="text-sm text-slate-600">
          <span className="font-bold text-ink">{porcentaje} %</span> del mes con archivos ·{" "}
          {CANTIDAD.format(n.listos)} de {CANTIDAD.format(n.total)} comprobantes
        </p>
        <p className={`text-xs font-semibold ${situacionGeneral.color}`}>{situacionGeneral.texto}</p>
      </div>
      <div className="mt-2 flex h-2.5 overflow-hidden rounded-full bg-slate-100">
        {TRAMOS.filter((t) => n[t.id]).map((t) => (
          <div key={t.id} className={`${t.color} h-full transition-all duration-500`} style={{ width: `${(n[t.id] * 100) / n.total}%` }}
            title={`${CANTIDAD.format(n[t.id])} ${t.texto}`} />
        ))}
      </div>
      <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-slate-500">
        {TRAMOS.filter((t) => n[t.id]).map((t) => (
          <span key={t.id} className="inline-flex items-center gap-1.5">
            <span className={`h-2 w-2 rounded-full ${t.color}`} />
            {CANTIDAD.format(n[t.id])} {t.texto}
          </span>
        ))}
      </div>
      <div className="mt-4 flex flex-wrap gap-x-6 gap-y-3 border-t border-slate-100 pt-3">
        <Etapa estado="hecho" titulo="1. Lista del mes (SIRE)">{CANTIDAD.format(n.total)} comprobantes</Etapa>
        <Etapa estado={!faltan ? "hecho" : trabajando ? "trabajando" : n.error && !n.por_bajar ? "aviso" : "espera"} titulo="2. Uno por uno">
          {!faltan
            ? "Completo"
            : [n.por_bajar && `${CANTIDAD.format(n.por_bajar)} por traer`, n.error && `${CANTIDAD.format(n.error)} con error (se reintenta)`]
                .filter(Boolean)
                .join(" · ")}
        </Etapa>
        {(masivo || datos.masivo || n.de_masivo > 0) && (
          <Etapa estado={masivo ? masivo[0] : "hecho"} titulo="3. Boletas de venta (pedido masivo)">
            {masivo ? masivo[1] : `Completo: ${CANTIDAD.format(n.de_masivo)} boletas llegaron con su XML`}
          </Etapa>
        )}
        <Etapa estado={n.sin_sunat || n.sin_sustento ? "aviso" : "hecho"} titulo={`${masivo || datos.masivo || n.de_masivo > 0 ? 4 : 3}. Lo que SUNAT no entrega`}>
          {n.sin_sunat || n.sin_sustento
            ? [n.sin_sunat && `${CANTIDAD.format(n.sin_sunat)} no están en SUNAT`, n.sin_sustento && `${CANTIDAD.format(n.sin_sustento)} por adjuntar`]
                .filter(Boolean)
                .join(" · ")
            : "Nada pendiente"}
        </Etapa>
      </div>
    </div>
  );
}

function Opciones({ valor, onCambiar, opciones }) {
  return (
    <div className="flex flex-wrap rounded-lg border border-slate-200 bg-white p-0.5 shadow-sm">
      {opciones.map((o) => (
        <button
          key={o.id}
          type="button"
          onClick={() => onCambiar(o.id)}
          className={`rounded-md px-3 py-1.5 text-sm font-semibold transition-colors ${
            valor === o.id ? "bg-accent text-white" : "text-slate-600 hover:text-accent"
          }`}
        >
          {o.texto}
        </button>
      ))}
    </div>
  );
}

// Ventana "Descargar": que archivos guardar en la PC, de que periodo y de que libro.
const ARCHIVOS_DESCARGA = [
  { id: "pdf", texto: "PDF", ayuda: "Para ver e imprimir", Icono: FileText },
  { id: "xml", texto: "XML", ayuda: "Importes exactos, para cruzar con tu contabilidad", Icono: FileCode2 },
  { id: "cdr", texto: "CDR", ayuda: "Constancia de que SUNAT lo aceptó", Icono: ShieldCheck },
];
const NOMBRE_LIBRO = { "": "ventas y compras", RVIE: "ventas", RCE: "compras" };

/** Mes AAAA-MM movido n meses (n puede ser negativo). */
function moverMes(periodo, n) {
  const total = Number(periodo.slice(0, 4)) * 12 + Number(periodo.slice(5, 7)) - 1 + n;
  return `${Math.floor(total / 12)}-${String((total % 12) + 1).padStart(2, "0")}`;
}

function cuentaMeses(desde, hasta) {
  return indiceMes(hasta) - indiceMes(desde) + 1;
}

function indiceMes(periodo) {
  return Number(periodo.slice(0, 4)) * 12 + Number(periodo.slice(5, 7));
}

/** Periodo de un ZIP en segundo plano, para leer: "del año 2026", "de agosto 2026 a noviembre 2026". */
function rangoDelZip(z) {
  if (!z) return "";
  const { desde, hasta } = z;
  if (!desde || !hasta) return `del año ${z.anio}`;
  const anioDesde = desde.slice(0, 4);
  if (desde.endsWith("-01") && hasta.slice(0, 4) === anioDesde && (hasta.endsWith("-12") || hasta === ultimosMeses(1)[0])) {
    return `del año ${anioDesde}`;
  }
  return desde === hasta ? `de ${textoPeriodo(desde)}` : `de ${textoPeriodo(desde)} a ${textoPeriodo(hasta)}`;
}

const MAX_MESES = 24;

function megas(bytes) {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toLocaleString("es-PE", { maximumFractionDigits: 1 })} MB`;
}

/** ["PDF", "XML", "CDR"] -> "PDF, XML y CDR" */
function listaHumana(partes) {
  return partes.length < 2 ? partes.join("") : `${partes.slice(0, -1).join(", ")} y ${partes[partes.length - 1]}`;
}

function TarjetaOpcion({ activa, onClick, Icono, titulo, detalle, casilla = false }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={activa}
      className={`flex w-full items-start gap-3 rounded-xl border p-3 text-left transition-all ${
        activa ? "border-accent bg-accent-light ring-2 ring-accent/20" : "border-slate-200 bg-white hover:border-slate-300 hover:bg-slate-50"
      }`}
    >
      <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-lg transition-colors ${activa ? "bg-accent text-white" : "bg-slate-100 text-slate-500"}`}>
        <Icono size={18} strokeWidth={1.75} />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-sm font-semibold text-ink">{titulo}</span>
        {detalle && <span className="mt-0.5 block text-xs leading-snug text-slate-500">{detalle}</span>}
      </span>
      <span
        className={`mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center border transition-colors ${casilla ? "rounded-md" : "rounded-full"} ${
          activa ? "border-accent bg-accent text-white" : "border-slate-300 bg-white"
        }`}
      >
        {activa && <Check size={13} strokeWidth={3} />}
      </span>
    </button>
  );
}

function Circulo({ color, children }) {
  return <div className={`flex h-16 w-16 items-center justify-center rounded-full animate-fade-in-up ${color}`}>{children}</div>;
}

function Dato({ children }) {
  return <span className="rounded-full bg-slate-100 px-2.5 py-1 font-semibold text-slate-600">{children}</span>;
}

function VentanaDescarga({ empresaId, ruc, periodo, libroInicial, comprobantes, onCerrar, onDescargado }) {
  const meses = useMemo(() => ultimosMeses(MAX_MESES + 1), []);
  const anios = useMemo(() => [...new Set(meses.map((m) => Number(m.slice(0, 4))))], [meses]);
  // Que periodo: un mes (cualquiera), varios meses (desde-hasta) o el año.
  const [alcance, setAlcance] = useState("mes");
  const [mes, setMes] = useState(periodo);
  const [desde, setDesde] = useState(() => (meses.includes(moverMes(periodo, -2)) ? moverMes(periodo, -2) : meses[meses.length - 1]));
  const [hasta, setHasta] = useState(periodo);
  const [anio, setAnio] = useState(Number(periodo.slice(0, 4)));
  const [libro, setLibro] = useState(libroInicial);
  const [tipos, setTipos] = useState({ pdf: true, xml: true, cdr: false });
  const [resumen, setResumen] = useState(true);
  // elegir -> bajando -> listo | error; el año pasa por "anual" mientras se prepara en el servidor.
  const [fase, setFase] = useState("elegir");
  const [avance, setAvance] = useState({ recibidos: 0, total: null });
  const [resultado, setResultado] = useState(null);
  const [error, setError] = useState("");
  const [anual, setAnual] = useState(null);
  const urlGuardada = useRef(null);

  useEffect(() => {
    const alPresionar = (e) => e.key === "Escape" && onCerrar();
    window.addEventListener("keydown", alPresionar);
    return () => window.removeEventListener("keydown", alPresionar);
  }, [onCerrar]);

  // El archivo bajado queda en memoria mientras la ventana esta abierta, por si hay que guardarlo otra vez.
  useEffect(() => () => urlGuardada.current && URL.revokeObjectURL(urlGuardada.current), []);

  useEffect(() => {
    api.estadoZipAnualComprobantes(empresaId).then(setAnual).catch(() => {});
  }, [empresaId]);

  const preparandoAnual = ["en_cola", "armando"].includes(anual?.estado);
  useEffect(() => {
    if (!preparandoAnual) return undefined;
    const t = setInterval(() => api.estadoZipAnualComprobantes(empresaId).then(setAnual).catch(() => {}), 3000);
    return () => clearInterval(t);
  }, [preparandoAnual, empresaId]);

  const elegidos = ARCHIVOS_DESCARGA.filter((a) => tipos[a.id]).map((a) => a.id);
  const soloResumen = !elegidos.length && resumen;
  const nada = !elegidos.length && !resumen;
  // Los numeros se conocen solo del mes que esta en pantalla.
  const conCuentas = alcance === "mes" && mes === periodo;
  const delLibro = comprobantes.filter((c) => !libro || c.libro === libro);
  const disponibles = (t) => delLibro.filter((c) => c.archivos.some((a) => a.tipo === t && a.estado === "ok")).length;
  const sinArchivosDelMes = conCuentas && elegidos.length > 0 && elegidos.every((t) => !disponibles(t));
  const rangoMalo = alcance === "varios" && (desde > hasta ? "El mes inicial va antes del final." : cuentaMeses(desde, hasta) > MAX_MESES ? `Elige hasta ${MAX_MESES} meses.` : "");
  const rango = alcance === "mes" ? { periodo: mes } : alcance === "varios" ? { desde, hasta } : { anio };
  const cuando =
    alcance === "mes"
      ? textoPeriodo(mes)
      : alcance === "varios"
        ? desde === hasta
          ? textoPeriodo(desde)
          : `${textoPeriodo(desde)} a ${textoPeriodo(hasta)} (${cuentaMeses(desde, hasta)} meses)`
        : `todo ${anio}`;
  const textoArchivo = alcance === "mes" ? mes : alcance === "varios" ? (desde === hasta ? desde : `${desde} a ${hasta}`) : anio;
  const parte = PARTE_LIBRO[libro] || "";
  const porcentajeAnual = anual?.total ? Math.min(100, Math.floor((anual.hechos * 100) / anual.total)) : 0;

  async function bajar(pedir, nombre) {
    setError("");
    setFase("bajando");
    setAvance({ recibidos: 0, total: null });
    try {
      const r = await pedir((recibidos, total) => setAvance({ recibidos, total }));
      if (urlGuardada.current) URL.revokeObjectURL(urlGuardada.current);
      urlGuardada.current = r.url;
      guardarComo(r.url, nombre, false);
      setResultado({ ...r, nombre });
      setFase("listo");
      onDescargado?.(nombre);
    } catch (err) {
      setError(err.message);
      setFase("error");
    }
  }

  async function descargar() {
    if (soloResumen) {
      return bajar(
        (p) => api.resumenExcelComprobantes(empresaId, rango, libro, p),
        `Resumen comprobantes ${ruc} ${textoArchivo}${parte}.csv`,
      );
    }
    if (alcance === "mes") {
      return bajar(
        (p) => api.zipComprobantes(empresaId, mes, libro, elegidos.join(","), resumen, p),
        `Comprobantes ${ruc} ${mes}${parte}.zip`,
      );
    }
    setError("");
    try {
      setAnual(await api.pedirZipAnualComprobantes(empresaId, rango, libro, elegidos.join(","), resumen));
      setFase("anual");
    } catch (err) {
      setError(err.message);
      setFase("error");
    }
    return undefined;
  }

  const descripcionAnual = anual
    ? `${listaHumana((anual.tipos || "").split(",").filter(Boolean).map((t) => t.toUpperCase()))} de ${NOMBRE_LIBRO[anual.libro || ""]} ${rangoDelZip(anual)}`
    : "";
  const etiqueta = "mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500";
  let pie;
  let cuerpo;

  if (fase === "bajando") {
    const { recibidos, total } = avance;
    cuerpo = (
      <div className="flex flex-col items-center px-8 py-12 text-center">
        <Circulo color="bg-accent-light">
          <Loader2 size={30} className="animate-spin text-accent" />
        </Circulo>
        <h3 className="mt-4 text-lg font-bold text-ink">{recibidos ? "Descargando..." : "Preparando tu descarga..."}</h3>
        <p className="mt-1 text-sm text-slate-500">
          {recibidos
            ? total
              ? `${megas(recibidos)} de ${megas(total)}`
              : `${megas(recibidos)} recibidos`
            : "Estamos juntando los archivos. Puede tardar unos segundos."}
        </p>
        <div className="mt-5 h-2 w-full max-w-sm overflow-hidden rounded-full bg-slate-100">
          {total ? (
            <div className="h-full rounded-full bg-accent transition-all duration-300" style={{ width: `${Math.min(100, (recibidos * 100) / total)}%` }} />
          ) : (
            <div className="h-full w-full animate-pulse rounded-full bg-accent/40" />
          )}
        </div>
      </div>
    );
  } else if (fase === "listo" && resultado) {
    cuerpo = (
      <div className="flex flex-col items-center px-8 py-10 text-center">
        <Circulo color="bg-emerald-50">
          <CheckCircle2 size={36} strokeWidth={1.75} className="text-emerald-600" />
        </Circulo>
        <h3 className="mt-4 text-xl font-bold text-ink">¡Descarga lista!</h3>
        <p className="mt-1 text-sm text-slate-600">
          Se guardó en tu carpeta de <span className="font-semibold">Descargas</span>:
        </p>
        <p className="mt-3 flex max-w-full items-center gap-2 break-all rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-sm font-semibold text-ink">
          {resultado.nombre.endsWith(".csv") ? <FileSpreadsheet size={16} className="shrink-0 text-emerald-600" /> : <FileArchive size={16} className="shrink-0 text-accent" />}
          {resultado.nombre}
        </p>
        <div className="mt-3 flex flex-wrap justify-center gap-2 text-xs">
          {resultado.archivos != null && <Dato>{CANTIDAD.format(resultado.archivos)} archivos</Dato>}
          <Dato>{megas(resultado.bytes)}</Dato>
        </div>
        <p className="mt-5 text-xs text-slate-500">
          ¿No aparece?{" "}
          <button onClick={() => guardarComo(resultado.url, resultado.nombre, false)} className="font-semibold text-accent hover:underline">
            Guárdalo otra vez
          </button>
        </p>
      </div>
    );
    pie = (
      <>
        <button onClick={() => setFase(anual && alcance !== "mes" ? "anual" : "elegir")} className={BOTON}>
          Descargar otra cosa
        </button>
        <button onClick={onCerrar} className={PRIMARIO}>
          <Check size={15} strokeWidth={2.25} />
          Listo
        </button>
      </>
    );
  } else if (fase === "error") {
    cuerpo = (
      <div className="flex flex-col items-center px-8 py-10 text-center">
        <Circulo color="bg-red-50">
          <AlertTriangle size={30} strokeWidth={1.75} className="text-red-600" />
        </Circulo>
        <h3 className="mt-4 text-lg font-bold text-ink">No se pudo descargar</h3>
        <p className="mt-1 max-w-md text-sm text-slate-600">{error}</p>
      </div>
    );
    pie = (
      <>
        <button onClick={onCerrar} className={BOTON}>Cerrar</button>
        <button onClick={() => setFase("elegir")} className={PRIMARIO}>
          <ArrowLeft size={15} strokeWidth={1.75} />
          Volver a las opciones
        </button>
      </>
    );
  } else if (fase === "anual" && anual) {
    const listo = anual.estado === "listo";
    cuerpo = (
      <div className="flex flex-col items-center px-8 py-10 text-center">
        {listo ? (
          <Circulo color="bg-emerald-50">
            <CheckCircle2 size={36} strokeWidth={1.75} className="text-emerald-600" />
          </Circulo>
        ) : ["vacio", "error"].includes(anual.estado) ? (
          <Circulo color="bg-amber-50">
            <AlertTriangle size={30} strokeWidth={1.75} className="text-amber-600" />
          </Circulo>
        ) : (
          <Circulo color="bg-accent-light">
            <Loader2 size={30} className="animate-spin text-accent" />
          </Circulo>
        )}
        <h3 className="mt-4 text-lg font-bold text-ink">
          {{
            en_cola: "En cola",
            armando: `Preparando el ZIP ${rangoDelZip(anual)}`,
            listo: `Tu ZIP ${rangoDelZip(anual)} está listo`,
            vacio: "No hay archivos para ese pedido",
            error: "No se pudo preparar el ZIP",
          }[anual.estado] || "ZIP de comprobantes"}
        </h3>
        <p className="mt-1 text-sm text-slate-500">{descripcionAnual}</p>
        {anual.estado === "armando" && (
          <>
            <div className="mt-5 h-2.5 w-full max-w-sm overflow-hidden rounded-full bg-slate-100">
              <div className="h-full rounded-full bg-accent transition-all duration-500" style={{ width: `${porcentajeAnual}%` }} />
            </div>
            <p className="mt-2 text-xs text-slate-500">
              {porcentajeAnual} % · {CANTIDAD.format(anual.hechos)} de {CANTIDAD.format(anual.total)} comprobantes
            </p>
          </>
        )}
        {listo && (
          <div className="mt-3 flex flex-wrap justify-center gap-2 text-xs">
            <Dato>{CANTIDAD.format(anual.archivos || 0)} archivos</Dato>
            <Dato>{megas(anual.tamano || 0)}</Dato>
          </div>
        )}
        {preparandoAnual && (
          <p className="mt-5 max-w-sm text-xs text-slate-500">
            {anual.estado === "en_cola" ? "Empieza en cuanto se libere un robot. " : ""}Puedes cerrar esta ventana: sigue preparándose y
            lo encontrarás aquí al volver a “Descargar”.
          </p>
        )}
        {anual.estado === "vacio" && <p className="mt-3 max-w-sm text-sm text-slate-600">Todavía no hay archivos de ese tipo traídos de SUNAT {rangoDelZip(anual).replace(/^del? /, "en ")}.</p>}
      </div>
    );
    pie = (
      <>
        <button onClick={() => setFase("elegir")} className={BOTON}>
          <ArrowLeft size={15} strokeWidth={1.75} />
          Otras opciones
        </button>
        {listo ? (
          <button onClick={() => bajar((p) => api.zipAnualComprobantes(empresaId, p), anual.nombre || `Comprobantes ${ruc} ${anual.anio}.zip`)} className={PRIMARIO}>
            <Download size={15} strokeWidth={1.75} />
            Descargar ZIP
          </button>
        ) : (
          <button onClick={onCerrar} className={PRIMARIO}>Cerrar</button>
        )}
      </>
    );
  } else {
    const ventas = comprobantes.filter((c) => c.libro === "RVIE").length;
    const compras = comprobantes.filter((c) => c.libro === "RCE").length;
    cuerpo = (
      <div className="space-y-5 px-6 py-5">
        {anual && ["en_cola", "armando", "listo"].includes(anual.estado) && (
          <button
            onClick={() => setFase("anual")}
            className="flex w-full items-center gap-3 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-left text-sm transition-colors hover:bg-emerald-100"
          >
            {anual.estado === "listo" ? (
              <CheckCircle2 size={18} className="shrink-0 text-emerald-600" />
            ) : (
              <Loader2 size={18} className="shrink-0 animate-spin text-emerald-600" />
            )}
            <span className="flex-1 text-emerald-800">
              ZIP {rangoDelZip(anual)}: {anual.estado === "listo" ? "listo para descargar" : `preparándose (${porcentajeAnual} %)`}
            </span>
            <span className="text-xs font-semibold text-emerald-700">Ver</span>
          </button>
        )}

        <div>
          <p className={etiqueta}>1. ¿Qué periodo?</p>
          <div className="grid gap-2 sm:grid-cols-3">
            <TarjetaOpcion
              activa={alcance === "mes"}
              onClick={() => setAlcance("mes")}
              Icono={CalendarDays}
              titulo="Un mes"
              detalle="Se descarga al momento"
            />
            <TarjetaOpcion
              activa={alcance === "varios"}
              onClick={() => setAlcance("varios")}
              Icono={CalendarRange}
              titulo="Varios meses"
              detalle="Una carpeta por mes"
            />
            <TarjetaOpcion
              activa={alcance === "anio"}
              onClick={() => setAlcance("anio")}
              Icono={Calendar}
              titulo="Todo el año"
              detalle="De enero a diciembre"
            />
          </div>
          <div className="mt-3 flex flex-wrap items-center gap-2 rounded-xl bg-slate-50 px-4 py-3 text-sm">
            {alcance === "mes" && (
              <>
                <label htmlFor="descarga-mes" className="font-semibold text-slate-600">Mes</label>
                <select id="descarga-mes" value={mes} onChange={(e) => setMes(e.target.value)} className={SELECT}>
                  {meses.map((m) => (
                    <option key={m} value={m}>{mayuscula(textoPeriodo(m))}</option>
                  ))}
                </select>
                <span className="text-xs text-slate-500">
                  {conCuentas ? `${CANTIDAD.format(comprobantes.length)} comprobantes (el mes que tienes abierto)` : "Puedes elegir cualquier mes"}
                </span>
              </>
            )}
            {alcance === "varios" && (
              <>
                <label htmlFor="descarga-desde" className="font-semibold text-slate-600">Desde</label>
                <select id="descarga-desde" value={desde} onChange={(e) => setDesde(e.target.value)} className={SELECT}>
                  {meses.map((m) => (
                    <option key={m} value={m}>{mayuscula(textoPeriodo(m))}</option>
                  ))}
                </select>
                <label htmlFor="descarga-hasta" className="font-semibold text-slate-600">hasta</label>
                <select id="descarga-hasta" value={hasta} onChange={(e) => setHasta(e.target.value)} className={SELECT}>
                  {meses.map((m) => (
                    <option key={m} value={m}>{mayuscula(textoPeriodo(m))}</option>
                  ))}
                </select>
                <span className={`text-xs ${rangoMalo ? "font-semibold text-amber-700" : "text-slate-500"}`}>
                  {rangoMalo || `${cuentaMeses(desde, hasta)} ${cuentaMeses(desde, hasta) === 1 ? "mes" : "meses"} · se prepara en segundo plano`}
                </span>
              </>
            )}
            {alcance === "anio" && (
              <>
                <label htmlFor="descarga-anio" className="font-semibold text-slate-600">Año</label>
                <select id="descarga-anio" value={anio} onChange={(e) => setAnio(Number(e.target.value))} className={SELECT}>
                  {anios.map((a) => (
                    <option key={a} value={a}>{a}</option>
                  ))}
                </select>
                <span className="text-xs text-slate-500">Se prepara en segundo plano y te avisamos aquí</span>
              </>
            )}
          </div>
        </div>

        <div>
          <p className={etiqueta}>2. ¿De qué libro?</p>
          <Opciones
            valor={libro}
            onCambiar={setLibro}
            opciones={[
              { id: "", texto: "Ventas y compras" },
              { id: "RVIE", texto: conCuentas ? `Solo ventas (${CANTIDAD.format(ventas)})` : "Solo ventas" },
              { id: "RCE", texto: conCuentas ? `Solo compras (${CANTIDAD.format(compras)})` : "Solo compras" },
            ]}
          />
        </div>

        <div>
          <p className={etiqueta}>
            3. ¿Qué archivos? <span className="font-normal normal-case tracking-normal text-slate-400">Marca uno o varios</span>
          </p>
          <div className="grid gap-2 sm:grid-cols-2">
            {ARCHIVOS_DESCARGA.map((a) => (
              <TarjetaOpcion
                key={a.id}
                casilla
                activa={tipos[a.id]}
                onClick={() => setTipos((t) => ({ ...t, [a.id]: !t[a.id] }))}
                Icono={a.Icono}
                titulo={conCuentas ? `${a.texto} · ${CANTIDAD.format(disponibles(a.id))} disponibles` : a.texto}
                detalle={a.ayuda}
              />
            ))}
            <TarjetaOpcion
              casilla
              activa={resumen}
              onClick={() => setResumen((r) => !r)}
              Icono={FileSpreadsheet}
              titulo="Resumen para Excel"
              detalle="Una fila por comprobante: fecha, número, RUC, total y qué archivos tiene"
            />
          </div>
        </div>

        <div className={`rounded-xl px-4 py-3 text-sm ${nada || sinArchivosDelMes || rangoMalo ? "bg-amber-50 text-amber-800" : "bg-slate-50 text-slate-700"}`}>
          {nada
            ? "Marca al menos una opción para descargar."
            : rangoMalo
              ? rangoMalo
            : soloResumen
              ? `Vas a descargar un archivo Excel con el resumen de ${NOMBRE_LIBRO[libro]} de ${cuando}.`
              : sinArchivosDelMes
                ? `Todavía no hay ${listaHumana(elegidos.map((t) => t.toUpperCase()))} traídos de SUNAT en ${cuando}. Usa “Traer de SUNAT” o marca otro tipo.`
                : `Vas a descargar un ZIP con los ${listaHumana(elegidos.map((t) => t.toUpperCase()))} de ${NOMBRE_LIBRO[libro]} de ${cuando}${
                    resumen ? ", más el resumen para Excel" : ""
                  }.`}
        </div>
      </div>
    );
    pie = (
      <>
        <button onClick={onCerrar} className={BOTON}>Cancelar</button>
        <button onClick={descargar} disabled={nada || sinArchivosDelMes || !!rangoMalo} className={PRIMARIO}>
          {soloResumen ? <FileSpreadsheet size={15} strokeWidth={1.75} /> : <Download size={15} strokeWidth={1.75} />}
          {soloResumen ? "Descargar Excel" : alcance === "mes" ? "Descargar ZIP" : "Preparar ZIP"}
        </button>
      </>
    );
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-ink/40 p-4" onClick={onCerrar}>
      <div className="flex max-h-full w-full max-w-2xl flex-col rounded-2xl bg-white shadow-soft-lg animate-fade-in-up" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center gap-3 border-b border-slate-100 px-6 py-4">
          <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-accent-light text-accent">
            <Download size={20} strokeWidth={1.75} />
          </span>
          <div className="flex-1">
            <h2 className="text-lg font-bold text-ink">Descargar comprobantes</h2>
            <p className="text-xs text-slate-500">Guarda en tu computadora lo que ya se trajo de SUNAT.</p>
          </div>
          <button onClick={onCerrar} className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-ink" aria-label="Cerrar">
            <X size={18} strokeWidth={1.75} />
          </button>
        </div>
        <div className="overflow-y-auto">{cuerpo}</div>
        {pie && <div className="flex justify-end gap-3 border-t border-slate-100 px-6 py-4">{pie}</div>}
      </div>
    </div>
  );
}

/** Aviso abajo a la derecha cuando termina una descarga. */
function AvisoDescarga({ nombre, onCerrar }) {
  useEffect(() => {
    const t = setTimeout(onCerrar, 7000);
    return () => clearTimeout(t);
  }, [nombre, onCerrar]);
  return (
    <div className="fixed bottom-6 right-6 z-[70] flex max-w-sm items-start gap-3 rounded-xl border border-emerald-200 bg-white px-4 py-3 shadow-soft-lg animate-fade-in-up">
      <CheckCircle2 size={20} className="mt-0.5 shrink-0 text-emerald-600" />
      <div className="min-w-0 text-sm">
        <p className="font-semibold text-ink">Descarga lista</p>
        <p className="break-all text-xs text-slate-500">{nombre} · en tu carpeta de Descargas</p>
      </div>
      <button onClick={onCerrar} className="rounded p-0.5 text-slate-400 hover:text-ink" aria-label="Cerrar aviso">
        <X size={14} />
      </button>
    </div>
  );
}

/** Baja el XML o el CDR suelto (el PDF se ve en el visor). */
async function bajarXml(empresaId, c, archivoTipo) {
  const url = await api.archivoComprobanteUrl(empresaId, c.id, archivoTipo);
  const base = `${c.ruc_emisor}-${c.tipo}-${c.serie}-${c.numero}.xml`;
  guardarComo(url, archivoTipo === "cdr" ? `R-${base}` : base);
}

function tienePdf(c) {
  return c.archivos.some((a) => a.tipo === "pdf" && a.estado === "ok");
}

function esReporte(c) {
  return c.archivos.some((a) => a.tipo === "pdf" && a.estado === "ok" && a.reporte);
}

/** Nota corta bajo los archivos de la fila. */
function nota(c) {
  if (esReporte(c)) return "Solo el reporte de SUNAT, sin XML";
  if (c.estado_consulta === "ok" && c.archivos.some((a) => a.tipo === "pdf" && a.estado === "a_pedido")) return "XML del pedido masivo; PDF a pedido";
  return NOTA[situacion(c)]?.(c) || "";
}

function ChipsArchivos({ empresaId, c, onError, onVerPdf }) {
  return (
    <div className="flex gap-1">
      {ARCHIVOS.filter(({ tipo: t }) => c.archivos.some((x) => x.tipo === t)).map(({ tipo: t, texto }) => {
        const a = c.archivos.find((x) => x.tipo === t);
        const listo = a?.estado === "ok";
        const reporte = listo && a.reporte;
        const estilo = (reporte ? ESTADO_ARCHIVO.reporte : ESTADO_ARCHIVO[a?.estado]) || ESTADO_ARCHIVO.pendiente;
        return (
          <button
            key={t}
            type="button"
            title={`${texto}: ${estilo.ayuda}`}
            disabled={!listo}
            onClick={(e) => {
              e.stopPropagation();
              if (t === "pdf") onVerPdf(c);
              else bajarXml(empresaId, c, t).catch((err) => onError(err.message));
            }}
            className={`rounded px-1.5 py-0.5 text-[11px] font-bold transition-colors disabled:cursor-default ${estilo.chip}`}
          >
            {reporte ? "Reporte" : texto}
          </button>
        );
      })}
    </div>
  );
}

export default function ComprobantesPage() {
  // useSearchParams() exige un limite de Suspense en el build.
  return (
    <Suspense fallback={null}>
      <Comprobantes />
    </Suspense>
  );
}

function Comprobantes() {
  const { id } = useParams();
  const router = useRouter();
  const buscados = useSearchParams();
  const meses = useMemo(() => ultimosMeses(13), []);
  // Por defecto el mes anterior: el que se esta declarando.
  const [periodo, setPeriodo] = useState(meses.includes(buscados.get("periodo")) ? buscados.get("periodo") : meses[1]);
  const [libro, setLibro] = useState(["RVIE", "RCE"].includes(buscados.get("libro")) ? buscados.get("libro") : "");
  const [tipoFiltro, setTipoFiltro] = useState("todos");
  const [estadoFiltro, setEstadoFiltro] = useState("todos");
  const [busqueda, setBusqueda] = useState("");
  const [empresa, setEmpresa] = useState(null);
  const [empresas, setEmpresas] = useState([]);
  const [datos, setDatos] = useState(null);
  const [error, setError] = useState("");
  const [sinClave, setSinClave] = useState("");
  const [aviso, setAviso] = useState("");
  const [pidiendo, setPidiendo] = useState(false);
  const [descarga, setDescarga] = useState(false);
  const [descargado, setDescargado] = useState("");
  const cerrarAviso = useCallback(() => setDescargado(""), []);
  const [abierto, setAbierto] = useState(null);
  const [visor, setVisor] = useState(null);

  function cargar() {
    return api
      .listarComprobantes(id, periodo)
      .then((d) => {
        setDatos(d);
        setError("");
        setSinClave("");
      })
      .catch((err) => {
        if (/Clave SOL/.test(err.message)) setSinClave(err.message);
        else setError(err.message);
      });
  }

  useEffect(() => {
    if (!getToken()) {
      router.replace("/login");
      return;
    }
    api.obtenerEmpresa(id).then(setEmpresa).catch(() => {});
    // Para cambiar de empresa sin volver al panel: las que tienen la Clave SOL validada.
    api.resumenComprobantes(periodo).then((r) => setEmpresas(r.empresas.filter((e) => e.clave_validada))).catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);

  useEffect(() => {
    if (!getToken()) return;
    setDatos(null);
    setAviso("");
    cargar();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, periodo]);

  // Mientras la cadena de descargas trabaja, la lista se actualiza sola.
  useEffect(() => {
    if (!datos?.bajando) return undefined;
    const t = setInterval(cargar, 15000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [datos?.bajando, periodo]);

  async function traerDeSunat() {
    setAviso("");
    setPidiendo(true);
    try {
      const r = await api.bajarComprobantesQueFaltan(id, periodo);
      if (r.sin_ingreso) setAviso("SUNAT no dejó entrar con la Clave SOL hace poco. Se vuelve a intentar en unas horas.");
      else if (!r.pendientes && !r.masivo) setAviso("No falta nada por traer de SUNAT en este mes.");
      await cargar();
    } catch (err) {
      setAviso(err.message);
    } finally {
      setPidiendo(false);
    }
  }

  function actualizarFila(c) {
    setDatos((d) => (d ? { ...d, comprobantes: d.comprobantes.map((x) => (x.id === c.id ? { ...c, detalle: null } : x)) } : d));
  }

  const delLibro = useMemo(() => (datos ? datos.comprobantes.filter((c) => !libro || c.libro === libro) : []), [datos, libro]);
  const cuenta = useMemo(() => {
    const n = { listos: 0, por_bajar: 0, a_pedido: 0, sin_sunat: 0, sin_sustento: 0 };
    delLibro.forEach((c) => (n[situacion(c)] += 1));
    return n;
  }, [delLibro]);
  const visibles = useMemo(() => {
    const q = busqueda.trim().toLowerCase();
    return delLibro.filter(
      (c) =>
        (tipoFiltro === "todos" || c.tipo === tipoFiltro) &&
        (estadoFiltro === "todos" || situacion(c) === estadoFiltro) &&
        (!q || `${c.nombre_contraparte} ${c.doc_contraparte} ${c.ruc_emisor} ${c.serie}-${c.numero}`.toLowerCase().includes(q)),
    );
  }, [delLibro, tipoFiltro, estadoFiltro, busqueda]);
  const columnaNombre = libro === "RVIE" ? "Cliente" : libro === "RCE" ? "Proveedor" : "Cliente o proveedor";

  return (
    <div className="flex min-h-screen bg-surface">
      <Sidebar />
      <main className="min-w-0 flex-1 px-8 pb-8 pt-24 xl:px-12">
        <nav className="flex flex-wrap items-center gap-1 text-sm text-slate-500">
          <Link href={`/comprobantes?periodo=${periodo}`} className="hover:text-accent">Comprobantes de pago</Link>
          <ChevronRight size={14} />
          <Link href={`/empresas/${id}`} className="hover:text-accent">{empresa?.razon_social || "..."}</Link>
        </nav>

        <div className="mt-4 flex flex-wrap items-start justify-between gap-3">
          <div className="max-w-3xl">
            <h1 className="font-heading text-3xl font-bold tracking-tight text-ink">Comprobantes de pago</h1>
            <p className="mt-1 text-sm text-slate-600">
              Las facturas, boletas, notas y liquidaciones de compra del SIRE, con sus ítems y su PDF, XML y CDR bajados de
              SUNAT. Se actualizan cada madrugada; en los meses con muchas boletas de venta, estas llegan con su XML por
              pedido masivo y su PDF se baja cuando lo pides.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            {empresas.length > 1 && (
              <label className="flex items-center gap-2 text-sm font-semibold text-slate-600">
                Empresa
                <select
                  value={id}
                  onChange={(e) => router.push(`/empresas/${e.target.value}/comprobantes?periodo=${periodo}${libro ? `&libro=${libro}` : ""}`)}
                  className={`${SELECT} max-w-xs`}
                >
                  {!empresas.some((e) => e.empresa_id === id) && <option value={id}>{empresa?.razon_social || "..."}</option>}
                  {empresas.map((e) => (
                    <option key={e.empresa_id} value={e.empresa_id}>{e.razon_social}</option>
                  ))}
                </select>
              </label>
            )}
            <label className="flex items-center gap-2 text-sm font-semibold text-slate-600">
              Mes
              <select value={periodo} onChange={(e) => setPeriodo(e.target.value)} className={SELECT}>
                {meses.map((p) => (
                  <option key={p} value={p}>{mayuscula(textoPeriodo(p))}</option>
                ))}
              </select>
            </label>
          </div>
        </div>

        {sinClave && (
          <div className="mt-6 flex max-w-2xl items-start gap-3 rounded-xl border border-slate-200 bg-white px-5 py-4">
            <Lock size={18} strokeWidth={1.75} className="mt-0.5 shrink-0 text-slate-400" />
            <div className="text-sm text-slate-600">
              <p>{sinClave}</p>
              <Link href={`/empresas/${id}?tab=configuracion`} className="mt-2 inline-block font-semibold text-accent hover:underline">
                Ir a la configuración de la empresa
              </Link>
            </div>
          </div>
        )}
        {error && <div className="mt-6 rounded-lg border border-red-100 bg-red-50 px-3 py-2.5 text-sm text-red-600">{error}</div>}
        {!datos && !error && !sinClave && <p className="mt-8 text-sm text-slate-500">Cargando...</p>}

        {datos && (
          <>
            <div className="mt-6 flex flex-wrap items-center gap-3">
              <div className="flex rounded-lg border border-slate-200 bg-white p-0.5 shadow-sm">
                {LIBROS.map((l) => (
                  <button
                    key={l.id}
                    onClick={() => setLibro(l.id)}
                    className={`rounded-md px-3.5 py-1.5 text-sm font-semibold transition-colors ${
                      libro === l.id ? "bg-accent text-white" : "text-slate-600 hover:text-accent"
                    }`}
                  >
                    {l.texto}
                  </button>
                ))}
              </div>
              <div className="ml-auto flex flex-wrap items-center gap-3">
                <button
                  onClick={traerDeSunat}
                  disabled={pidiendo || datos.bajando}
                  className={BOTON}
                  title="Pide a SUNAT lo que falta del mes: datos, PDF, XML y CDR (y las boletas de venta por pedido masivo)"
                >
                  {pidiendo || datos.bajando ? <Loader2 size={15} className="animate-spin" /> : <CloudDownload size={15} strokeWidth={1.5} />}
                  {datos.bajando ? "Trayendo de SUNAT..." : "Traer de SUNAT"}
                </button>
                <button
                  onClick={() => setDescarga(true)}
                  disabled={!datos.comprobantes.length}
                  className={PRIMARIO}
                  title="Guardar en tu PC los PDF, XML y CDR o el resumen para Excel, del mes o del año"
                >
                  <Download size={15} strokeWidth={1.75} />
                  Descargar
                </button>
              </div>
            </div>

            <AvanceDelMes comprobantes={datos.comprobantes} datos={datos} />
            {aviso && <div className="mt-3 rounded-lg border border-slate-200 bg-white px-3 py-2.5 text-sm text-slate-700">{aviso}</div>}

            <div className="mt-5 flex flex-wrap items-center gap-3">
              <h2 className="font-heading text-lg font-bold text-ink">
                {mayuscula(textoPeriodo(periodo))} · {visibles.length}
              </h2>
              <input
                value={busqueda}
                onChange={(e) => setBusqueda(e.target.value)}
                placeholder="Buscar nombre, RUC o número"
                className="w-64 rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm"
              />
              <select value={tipoFiltro} onChange={(e) => setTipoFiltro(e.target.value)} className={SELECT}>
                <option value="todos">Todos los tipos</option>
                {[...new Set(delLibro.map((c) => c.tipo))].sort().map((codigo) => (
                  <option key={codigo} value={codigo}>{TIPOS[codigo] || `Tipo ${codigo}`}</option>
                ))}
              </select>
              <select value={estadoFiltro} onChange={(e) => setEstadoFiltro(e.target.value)} className={SELECT}>
                {SITUACIONES.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.texto}{s.id !== "todos" ? ` (${cuenta[s.id]})` : ""}
                  </option>
                ))}
              </select>
            </div>

            <div className="mt-3 overflow-x-auto rounded-xl border border-slate-200 bg-white">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-slate-200 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
                    <th className="px-4 py-3">Fecha</th>
                    <th className="px-4 py-3">Comprobante</th>
                    <th className="px-4 py-3">{columnaNombre}</th>
                    <th className="px-4 py-3 text-right">Total</th>
                    <th className="px-4 py-3">Archivos</th>
                  </tr>
                </thead>
                <tbody>
                  {visibles.slice(0, 1000).map((c) => {
                    const anulado = ESTADO_SUNAT[c.estado_sunat];
                    return (
                      <tr key={c.id} onClick={() => setAbierto(c)} className="cursor-pointer border-b border-slate-100 last:border-0 hover:bg-slate-50">
                        <td className="whitespace-nowrap px-4 py-2.5 text-slate-600">{dia(c.fecha_emision)}</td>
                        <td className="px-4 py-2.5">
                          <div className="flex items-center gap-2 font-semibold text-ink">
                            {c.serie}-{c.numero}
                            {anulado && <span className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${anulado.chip}`}>{anulado.texto}</span>}
                          </div>
                          <div className="text-xs text-slate-500">
                            {tipo(c)}
                            {!libro && ` · ${c.libro === "RVIE" ? "Venta" : "Compra"}`}
                          </div>
                        </td>
                        <td className="px-4 py-2.5">
                          <div className="text-ink">{c.nombre_contraparte || "Sin nombre"}</div>
                          <div className="text-xs text-slate-500">{c.doc_contraparte}</div>
                        </td>
                        <td className="whitespace-nowrap px-4 py-2.5 text-right font-semibold tabular-nums text-ink">
                          {c.moneda && c.moneda !== "PEN" && <span className="mr-1 text-xs font-normal text-slate-500">{c.moneda}</span>}
                          {monto(c.total)}
                        </td>
                        <td className="px-4 py-2.5">
                          <ChipsArchivos empresaId={id} c={c} onError={setAviso} onVerPdf={setVisor} />
                          {nota(c) && <div className="mt-1 text-[11px] text-slate-400">{nota(c)}</div>}
                        </td>
                      </tr>
                    );
                  })}
                  {!visibles.length && (
                    <tr>
                      <td colSpan={5} className="px-4 py-6 text-center text-sm text-slate-500">
                        {datos.comprobantes.length
                          ? "No hay comprobantes con esos filtros."
                          : "No hay comprobantes de este mes. La lista sale del SIRE: revisa que el mes esté leído en Liquidación en vivo."}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
            <p className="mt-2 text-xs text-slate-500">
              Montos como los registra el SIRE. PDF, XML y CDR en verde ya están bajados: haz clic para abrirlos. Haz clic en un
              comprobante para ver sus ítems.
              {visibles.length > 1000 && ` Se muestran los primeros 1,000; “Descargar” trae todos (${visibles.length}).`}
            </p>
          </>
        )}

        {abierto && (
          <PanelComprobante
            empresaId={id}
            base={abierto}
            onCerrar={() => setAbierto(null)}
            onActualizado={actualizarFila}
            onVerPdf={setVisor}
          />
        )}

        {descarga && datos && (
          <VentanaDescarga
            empresaId={id}
            ruc={datos.ruc}
            periodo={periodo}
            libroInicial={libro}
            comprobantes={datos.comprobantes}
            onCerrar={() => setDescarga(false)}
            onDescargado={setDescargado}
          />
        )}
        {descargado && !descarga && (
          <AvisoDescarga nombre={descargado} onCerrar={cerrarAviso} />
        )}

        {visor && (
          <VisorPdf
            empresaId={id}
            lista={visibles.filter(tienePdf).some((c) => c.id === visor.id) ? visibles.filter(tienePdf) : [visor]}
            actual={visor}
            onCambiar={setVisor}
            onCerrar={() => setVisor(null)}
          />
        )}
      </main>
    </div>
  );
}

function PanelComprobante({ empresaId, base, onCerrar, onActualizado, onVerPdf }) {
  const [c, setC] = useState(null);
  const [error, setError] = useState("");
  const [bajando, setBajando] = useState(false);
  const [subiendo, setSubiendo] = useState(false);

  useEffect(() => {
    const alPresionar = (e) => e.key === "Escape" && onCerrar();
    window.addEventListener("keydown", alPresionar);
    return () => window.removeEventListener("keydown", alPresionar);
  }, [onCerrar]);

  useEffect(() => {
    setC(null);
    setError("");
    api.verComprobante(empresaId, base.id).then(setC).catch((err) => setError(err.message));
  }, [empresaId, base.id]);

  async function bajarAhora() {
    setError("");
    setBajando(true);
    try {
      const nuevo = await api.descargarComprobanteAhora(empresaId, base.id);
      setC(nuevo);
      onActualizado(nuevo);
    } catch (err) {
      setError(err.message);
    } finally {
      setBajando(false);
    }
  }

  async function adjuntar(archivo) {
    if (!archivo) return;
    setError("");
    setSubiendo(true);
    try {
      const nuevo = await api.adjuntarComprobante(empresaId, base.id, archivo);
      setC(nuevo);
      onActualizado(nuevo);
    } catch (err) {
      setError(err.message);
    } finally {
      setSubiendo(false);
    }
  }

  async function quitarAdjunto() {
    if (!window.confirm("¿Quitar el PDF adjuntado a este comprobante?")) return;
    setError("");
    try {
      const nuevo = await api.quitarAdjuntoComprobante(empresaId, base.id);
      setC(nuevo);
      onActualizado(nuevo);
    } catch (err) {
      setError(err.message);
    }
  }

  const actual = c || base;
  const d = c?.detalle;
  const adjunto = actual.archivos.find((a) => a.tipo === "pdf" && a.adjunto);
  const falta =
    ["a_pedido", "error", "pendiente"].includes(actual.estado_consulta) ||
    (actual.estado_consulta === "ok" && actual.archivos.some((a) => ["a_pedido", "error", "pendiente"].includes(a.estado)));
  const anulado = ESTADO_SUNAT[actual.estado_sunat];

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-ink/40" onClick={onCerrar}>
      <div className="flex h-full w-full max-w-2xl flex-col bg-white shadow-soft-lg animate-fade-in-up" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-start justify-between gap-3 border-b border-slate-100 px-6 py-5">
          <div className="min-w-0">
            <p className="text-xs font-semibold uppercase tracking-wide text-slate-400">
              {tipo(actual)} · {actual.libro === "RVIE" ? "Venta" : "Compra"}
            </p>
            <h2 className="mt-1 flex items-center gap-2 text-lg font-bold text-ink">
              {actual.serie}-{actual.numero}
              {anulado && <span className={`rounded-full px-2 py-0.5 text-xs font-semibold ${anulado.chip}`}>{anulado.texto}</span>}
            </h2>
            <p className="text-xs text-slate-500">Emitido el {dia(actual.fecha_emision)}</p>
          </div>
          <button onClick={onCerrar} className="shrink-0 rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-ink" aria-label="Cerrar">
            <X size={18} strokeWidth={1.75} />
          </button>
        </div>

        <div className="flex-1 space-y-5 overflow-y-auto px-6 py-5">
          <div className="flex flex-wrap items-center gap-3">
            <ChipsArchivos empresaId={empresaId} c={actual} onError={setError} onVerPdf={onVerPdf} />
            {c?.puede_adjuntar && (
              <label className={`${BOTON} cursor-pointer`}>
                {subiendo ? <Loader2 size={15} className="animate-spin" /> : <Upload size={15} strokeWidth={1.5} />}
                {subiendo ? "Subiendo..." : adjunto ? "Cambiar PDF" : "Adjuntar PDF"}
                <input
                  type="file"
                  accept="application/pdf,image/jpeg,image/png"
                  className="hidden"
                  disabled={subiendo}
                  onChange={(e) => {
                    adjuntar(e.target.files?.[0]);
                    e.target.value = "";
                  }}
                />
              </label>
            )}
            {adjunto && (
              <button onClick={quitarAdjunto} className="text-xs font-semibold text-slate-500 hover:text-red-600 hover:underline">
                Quitar adjunto
              </button>
            )}
            {falta && (
              <button onClick={bajarAhora} disabled={bajando} className={BOTON}>
                {bajando ? <Loader2 size={15} className="animate-spin" /> : <CloudDownload size={15} strokeWidth={1.5} />}
                {bajando ? "Trayendo de SUNAT (puede tardar un minuto)..." : "Traer ahora de SUNAT"}
              </button>
            )}
          </div>
          {error && <div className="rounded-lg border border-red-100 bg-red-50 px-3 py-2.5 text-sm text-red-600">{error}</div>}
          {actual.estado_consulta === "manual" && (
            <p className="text-sm text-slate-500">
              {adjunto
                ? "Sustento adjuntado por el estudio."
                : "SUNAT no entrega este comprobante (DAM, ticket, recibo, documento en papel o proveedor sin RUC): adjunta su PDF o una foto como sustento."}
            </p>
          )}
          {actual.estado_consulta === "reporte" && (
            <p className="text-sm text-slate-500">
              {adjunto
                ? "PDF original adjuntado por el estudio."
                : "SUNAT no entrega el PDF ni el XML de este comprobante: se armó un reporte con los datos de su consulta anterior (Menú SOL). Sirve de referencia pero no tiene validez tributaria; si tienes el PDF original, adjúntalo."}
            </p>
          )}
          {actual.estado_consulta === "no_existe" && (
            <p className="text-sm text-slate-500">SUNAT no tiene este comprobante en su consulta (puede ser de un emisor no electrónico).</p>
          )}
          {actual.estado_consulta === "antiguo" && (
            <p className="text-sm text-slate-500">Es antiguo: SUNAT lo entrega solo por pedido masivo, que llega en una próxima versión.</p>
          )}
          {!c && !error && <p className="text-sm text-slate-500">Cargando...</p>}

          {c && !d && !["no_existe", "antiguo", "manual", "reporte"].includes(actual.estado_consulta) && (
            <p className="text-sm text-slate-500">
              {actual.estado_consulta === "a_pedido"
                ? actual.tipo === "03"
                  ? "Esta boleta llega con el pedido masivo del mes (“Traer de SUNAT”), o al momento con “Traer ahora de SUNAT”."
                  : "Se baja cuando la pides: usa “Traer ahora de SUNAT”."
                : "Los datos de este comprobante todavía no se bajan de SUNAT."}
            </p>
          )}
          {d?.de_xml && (
            <p className="text-sm text-slate-500">
              Datos leídos de su XML, que llegó en el pedido masivo de SUNAT. El PDF se baja con “Traer ahora de SUNAT”.
            </p>
          )}

          {d && (
            <>
              <div className="grid grid-cols-2 gap-3">
                <div className="rounded-xl border border-slate-100 p-3">
                  <p className="text-xs font-semibold text-slate-500">Emisor</p>
                  <p className="mt-1 text-sm font-semibold text-ink">{d.emisor.nombre || actual.ruc_emisor}</p>
                  <p className="text-xs text-slate-500">RUC {d.emisor.ruc || actual.ruc_emisor}</p>
                  {d.emisor.direccion && <p className="mt-1 text-xs text-slate-500">{d.emisor.direccion}</p>}
                </div>
                <div className="rounded-xl border border-slate-100 p-3">
                  <p className="text-xs font-semibold text-slate-500">Receptor</p>
                  <p className="mt-1 text-sm font-semibold text-ink">{d.receptor.nombre || "Sin nombre"}</p>
                  {d.receptor.numero && <p className="text-xs text-slate-500">{["6", "RUC"].includes(d.receptor.tipo_doc) ? "RUC" : "Doc."} {d.receptor.numero}</p>}
                </div>
              </div>

              <div>
                <h3 className="text-sm font-bold text-ink">Ítems · {d.items.length}</h3>
                <div className="mt-2 overflow-x-auto rounded-xl border border-slate-200">
                  <table className="w-full text-sm">
                    <thead>
                      <tr className="border-b border-slate-200 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
                        <th className="px-3 py-2 text-right">Cant.</th>
                        <th className="px-3 py-2">Descripción</th>
                        <th className="px-3 py-2 text-right">V. unitario</th>
                        <th className="px-3 py-2 text-right">Importe</th>
                      </tr>
                    </thead>
                    <tbody>
                      {d.items.map((i, n) => (
                        <tr key={n} className="border-b border-slate-100 align-top last:border-0">
                          <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums">
                            {i.cantidad ?? ""}
                            {i.unidad && <div className="text-[11px] text-slate-400">{i.unidad}</div>}
                          </td>
                          <td className="px-3 py-2 text-ink">
                            {i.descripcion}
                            {i.codigo && <div className="text-[11px] text-slate-400">Código {i.codigo}</div>}
                            {i.descuento ? <div className="text-[11px] text-slate-500">Descuento {monto(i.descuento)}</div> : null}
                          </td>
                          <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums">{monto(i.valor_unitario)}</td>
                          <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums">{monto(i.importe)}</td>
                        </tr>
                      ))}
                      {!d.items.length && (
                        <tr>
                          <td colSpan={4} className="px-3 py-4 text-center text-sm text-slate-500">SUNAT no entregó el detalle de ítems.</td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>
              </div>

              <div className="ml-auto max-w-xs space-y-1 text-sm">
                {d.totales.map((t) => (
                  <div key={t.etiqueta} className="flex justify-between gap-6 text-slate-600">
                    <span>{t.etiqueta}</span>
                    <span className="tabular-nums">{monto(t.monto)}</span>
                  </div>
                ))}
                <div className="flex justify-between gap-6 border-t border-slate-200 pt-1.5 font-bold text-ink">
                  <span>Total {d.moneda || actual.moneda}</span>
                  <span className="tabular-nums">{monto(d.total ?? actual.total)}</span>
                </div>
                {d.total_letras && <p className="pt-1 text-right text-xs text-slate-500">{d.total_letras}</p>}
              </div>

              {d.relacionados.length > 0 && (
                <div>
                  <h3 className="text-sm font-bold text-ink">Documentos relacionados</h3>
                  <ul className="mt-1 space-y-0.5 text-sm text-slate-600">
                    {d.relacionados.map((r, n) => (
                      <li key={n}>
                        {r.descripcion || TIPOS[r.tipo] || `Tipo ${r.tipo}`} {r.serie}-{r.numero}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {d.observacion && (
                <div>
                  <h3 className="text-sm font-bold text-ink">Observación</h3>
                  <p className="mt-1 whitespace-pre-line text-sm text-slate-600">{d.observacion}</p>
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}

/** Ventana con el PDF del comprobante; flechas para pasar al anterior o siguiente de la lista. */
function VisorPdf({ empresaId, lista, actual, onCambiar, onCerrar }) {
  const [url, setUrl] = useState(null);
  const [error, setError] = useState("");
  // Si SUNAT no entrego el PDF, el archivo es el reporte de su consulta anterior: en PDF, o en HTML
  // (los de antes de pasarlos a PDF), que se muestra aislado.
  const pdf = actual.archivos.find((a) => a.tipo === "pdf" && a.estado === "ok");
  const reporte = Boolean(pdf?.reporte);
  const reporteHtml = reporte && /\.html?$/i.test(pdf?.nombre || "");
  const posicion = lista.findIndex((c) => c.id === actual.id);
  const anterior = posicion > 0 ? lista[posicion - 1] : null;
  const siguiente = posicion >= 0 && posicion < lista.length - 1 ? lista[posicion + 1] : null;

  useEffect(() => {
    let vigente = true;
    let creada = null;
    setUrl(null);
    setError("");
    api
      .archivoComprobanteUrl(empresaId, actual.id, "pdf")
      .then((u) => {
        creada = u;
        if (vigente) setUrl(u);
        else URL.revokeObjectURL(u);
      })
      .catch((err) => vigente && setError(err.message));
    return () => {
      vigente = false;
      if (creada) URL.revokeObjectURL(creada);
    };
  }, [empresaId, actual.id]);

  // Esc cierra solo el visor (en captura, antes que el panel de detalle); las flechas cambian de comprobante.
  useEffect(() => {
    const alPresionar = (e) => {
      if (e.key === "Escape") onCerrar();
      else if (e.key === "ArrowLeft" && anterior) onCambiar(anterior);
      else if (e.key === "ArrowRight" && siguiente) onCambiar(siguiente);
      else return;
      e.stopPropagation();
    };
    window.addEventListener("keydown", alPresionar, true);
    return () => window.removeEventListener("keydown", alPresionar, true);
  }, [anterior, siguiente, onCambiar, onCerrar]);

  const flecha = "rounded-lg p-2 text-slate-500 transition-colors hover:bg-slate-100 hover:text-ink disabled:opacity-30 disabled:hover:bg-transparent";
  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center bg-ink/60 p-4 sm:p-6" onClick={onCerrar}>
      <div className="flex h-full w-full max-w-5xl flex-col overflow-hidden rounded-xl bg-white shadow-soft-lg animate-fade-in-up" onClick={(e) => e.stopPropagation()}>
        <div className="flex flex-wrap items-center gap-3 border-b border-slate-100 px-5 py-3">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <span className="font-bold text-ink">{actual.serie}-{actual.numero}</span>
              <span className="text-xs text-slate-500">{tipo(actual)} · {dia(actual.fecha_emision)}</span>
            </div>
            <div className="truncate text-xs text-slate-500">
              {actual.nombre_contraparte || "Sin nombre"} · {actual.doc_contraparte} ·{" "}
              <span className="font-semibold text-ink">
                {actual.moneda && actual.moneda !== "PEN" ? `${actual.moneda} ` : ""}{monto(actual.total)}
              </span>
            </div>
          </div>
          {lista.length > 1 && (
            <div className="flex items-center gap-1 text-xs text-slate-500">
              <button onClick={() => onCambiar(anterior)} disabled={!anterior} className={flecha} aria-label="Anterior" title="Anterior (←)">
                <ChevronLeft size={18} />
              </button>
              <span className="tabular-nums">{posicion + 1} de {lista.length}</span>
              <button onClick={() => onCambiar(siguiente)} disabled={!siguiente} className={flecha} aria-label="Siguiente" title="Siguiente (→)">
                <ChevronRight size={18} />
              </button>
            </div>
          )}
          <button
            onClick={() =>
              url && guardarComo(url, `${actual.ruc_emisor}-${actual.tipo}-${actual.serie}-${actual.numero}${reporte ? "-reporte-sunat" : ""}${reporteHtml ? ".html" : ".pdf"}`, false)}
            disabled={!url}
            className={BOTON}
          >
            <Download size={15} strokeWidth={1.5} />
            Descargar
          </button>
          <button onClick={() => url && window.open(url, "_blank")} disabled={!url} className={BOTON}>
            <ExternalLink size={15} strokeWidth={1.5} />
            Otra pestaña
          </button>
          <button onClick={onCerrar} className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-ink" aria-label="Cerrar">
            <X size={18} strokeWidth={1.75} />
          </button>
        </div>
        <div className="flex flex-1 items-center justify-center bg-slate-100">
          {error && <div className="rounded-lg border border-red-100 bg-red-50 px-3 py-2.5 text-sm text-red-600">{error}</div>}
          {!url && !error && <Loader2 size={24} className="animate-spin text-slate-400" />}
          {url && (reporteHtml
            ? <iframe key={url} src={url} sandbox="" title={`Reporte ${actual.serie}-${actual.numero}`} className="h-full w-full border-0 bg-white" />
            : <iframe key={url} src={url} title={`PDF ${actual.serie}-${actual.numero}`} className="h-full w-full border-0" />)}
        </div>
      </div>
    </div>
  );
}
