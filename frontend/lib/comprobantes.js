// Ayudas del modulo Comprobantes de pago (panel /comprobantes y pantalla por empresa).
import { hoyPeruIso } from "./fechas";
import { textoPeriodo } from "./liquidacion";

/** Los ultimos `cantidad` meses como "AAAA-MM", del actual hacia atras. */
export function ultimosMeses(cantidad) {
  const [anio, mes] = hoyPeruIso().split("-").map(Number);
  return Array.from({ length: cantidad }, (_, atras) => {
    const total = anio * 12 + mes - 1 - atras;
    return `${Math.floor(total / 12)}-${String((total % 12) + 1).padStart(2, "0")}`;
  });
}

export function mayuscula(texto) {
  return texto.charAt(0).toUpperCase() + texto.slice(1);
}

export const BOTON =
  "inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3.5 py-2 text-sm font-semibold text-slate-600 shadow-sm transition-colors hover:border-accent hover:text-accent disabled:opacity-50";
export const PRIMARIO =
  "inline-flex items-center gap-1.5 rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-white shadow-soft transition-all duration-300 ease-out hover:-translate-y-0.5 hover:bg-accent-dark disabled:cursor-not-allowed disabled:opacity-60 disabled:hover:translate-y-0";
export const SELECT = "rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm font-semibold text-ink";
export const CANTIDAD = new Intl.NumberFormat("es-PE");
export const PARTE_LIBRO = { RVIE: " ventas", RCE: " compras" };
export const MAX_MESES = 24; // el backend acepta hasta 24 meses por ZIP

/** Hace que el navegador guarde la URL (blob) con ese nombre. */
export function guardarComo(url, nombre, liberar = true) {
  const a = document.createElement("a");
  a.href = url;
  a.download = nombre;
  a.click();
  if (liberar) setTimeout(() => URL.revokeObjectURL(url), 10000);
}

function indiceMes(periodo) {
  return Number(periodo.slice(0, 4)) * 12 + Number(periodo.slice(5, 7));
}

/** Mes AAAA-MM movido n meses (n puede ser negativo). */
export function moverMes(periodo, n) {
  const total = indiceMes(periodo) - 1 + n;
  return `${Math.floor(total / 12)}-${String((total % 12) + 1).padStart(2, "0")}`;
}

export function cuentaMeses(desde, hasta) {
  return indiceMes(hasta) - indiceMes(desde) + 1;
}

/** Periodo de un ZIP armado en segundo plano, para leer: "del año 2026", "de agosto 2026 a noviembre 2026". */
export function rangoDelZip(z) {
  if (!z) return "";
  const { desde, hasta } = z;
  if (!desde || !hasta) return `del año ${z.anio}`;
  const anioDesde = desde.slice(0, 4);
  if (desde.endsWith("-01") && hasta.slice(0, 4) === anioDesde && (hasta.endsWith("-12") || hasta === ultimosMeses(1)[0])) {
    return `del año ${anioDesde}`;
  }
  return desde === hasta ? `de ${textoPeriodo(desde)}` : `de ${textoPeriodo(desde)} a ${textoPeriodo(hasta)}`;
}

export function megas(bytes) {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toLocaleString("es-PE", { maximumFractionDigits: 1 })} MB`;
}
