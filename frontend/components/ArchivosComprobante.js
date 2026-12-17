"use client";
import { useEffect, useState } from "react";
import { ChevronLeft, ChevronRight, Download, ExternalLink, Loader2, X } from "lucide-react";
import { api } from "../lib/api";
import { BOTON, guardarComo } from "../lib/comprobantes";

// Archivos de un comprobante (PDF, XML y CDR traidos de SUNAT, backend app/cpe.py):
// chips para abrirlos y visor del PDF. Los usan el modulo Comprobantes
// (/empresas/{id}/comprobantes) y el modulo SIRE (/sire/{id}). El comprobante `c`
// necesita: id, ruc_emisor, tipo, serie, numero, fecha_emision, doc_contraparte,
// nombre_contraparte, moneda, total y archivos [{tipo, estado, reporte, nombre}].

// Tabla 10 de SUNAT (los del SIRE). SUNAT entrega 01, 03, 04, 07 y 08; los demas se sustentan con un PDF adjunto.
export const TIPOS = {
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

export const ARCHIVOS = [
  { tipo: "pdf", texto: "PDF" },
  { tipo: "xml", texto: "XML" },
  { tipo: "cdr", texto: "CDR" },
];

// Estado de cada archivo (CpeArchivo.estado): como se ve y que explica.
export const ESTADO_ARCHIVO = {
  ok: { chip: "bg-emerald-50 text-emerald-700 hover:bg-emerald-100", ayuda: "Descargado: clic para abrir" },
  pendiente: { chip: "bg-slate-100 text-slate-500", ayuda: "Por bajar de SUNAT" },
  error: { chip: "bg-amber-50 text-amber-700", ayuda: "SUNAT no respondió; se vuelve a intentar" },
  a_pedido: { chip: "border border-dashed border-slate-300 text-slate-400", ayuda: "Se trae cuando lo pidas (Traer ahora de SUNAT)" },
  no_existe: { chip: "bg-slate-50 text-slate-300 line-through", ayuda: "SUNAT no lo tiene" },
  antiguo: { chip: "bg-slate-50 text-slate-400", ayuda: "Antiguo: SUNAT lo entrega solo por pedido masivo (próximamente)" },
  manual: { chip: "border border-dashed border-amber-300 text-amber-600", ayuda: "SUNAT no lo entrega: adjunta su PDF" },
  anulado: { chip: "bg-red-50 text-red-300 line-through", ayuda: "De baja o anulado en SUNAT: no se baja para no confundir el análisis" },
  // El "PDF" es el reporte armado con la consulta anterior de SUNAT (no es el comprobante original).
  reporte: { chip: "bg-sky-50 text-sky-700 hover:bg-sky-100", ayuda: "reporte de la consulta de SUNAT (sin validez tributaria): clic para ver" },
};

export const MONTO = new Intl.NumberFormat("es-PE", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

export function monto(n) {
  return n === null || n === undefined ? "" : MONTO.format(n);
}

export function dia(iso) {
  if (!iso) return "";
  const [a, m, d] = iso.slice(0, 10).split("-");
  return `${d}/${m}/${a}`;
}

export function tipo(c) {
  return TIPOS[c.tipo] || `Tipo ${c.tipo}`;
}

/** Baja el XML o el CDR suelto (el PDF se ve en el visor). */
export async function bajarXml(empresaId, c, archivoTipo) {
  const url = await api.archivoComprobanteUrl(empresaId, c.id, archivoTipo);
  const base = `${c.ruc_emisor}-${c.tipo}-${c.serie}-${c.numero}.xml`;
  guardarComo(url, archivoTipo === "cdr" ? `R-${base}` : base);
}

export function ChipsArchivos({ empresaId, c, onError, onVerPdf }) {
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

/** Ventana con el PDF del comprobante; flechas para pasar al anterior o siguiente de la lista. */
export function VisorPdf({ empresaId, lista, actual, onCambiar, onCerrar }) {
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
                {/* Del SIRE el total esta en soles: el importe en dolares va aparte (total_moneda). */}
                {actual.origen === "lc" && actual.moneda && actual.moneda !== "PEN" ? `${actual.moneda} ` : ""}{monto(actual.total)}
                {actual.total_moneda != null && ` (${actual.moneda === "USD" ? "US$" : actual.moneda} ${monto(actual.total_moneda)})`}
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
