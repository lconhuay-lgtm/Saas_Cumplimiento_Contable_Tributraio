// Ayudas del modulo SIRE (PLAN_MODULO_SIRE.md, fase A): panel /sire y pantalla por empresa /sire/{id}.
import { hoyPeruIso } from "./fechas";

export const MESES_CORTOS = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Set", "Oct", "Nov", "Dic"];

// Colores de las series del grafico (paleta categorica validada: slot 1 azul, slot 2 naranja).
export const COLOR_VENTAS = "#257de0";
export const COLOR_COMPRAS = "#f47230";

const SOLES = new Intl.NumberFormat("es-PE", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const COMPACTO = new Intl.NumberFormat("es-PE", { notation: "compact", maximumFractionDigits: 1 });

export function soles(n) {
  return n === null || n === undefined ? "" : SOLES.format(n);
}

/** 1234567 -> "1,2 M": para las celdas del panel, el monto exacto va en el title. */
export function compacto(n) {
  if (n === null || n === undefined) return "";
  return Math.abs(n) < 1000 ? SOLES.format(Math.round(n)).replace(/\.00$/, "") : COMPACTO.format(n);
}

export function mesesDelAnio(anio) {
  return Array.from({ length: 12 }, (_, i) => `${anio}-${String(i + 1).padStart(2, "0")}`);
}

export function mesActual() {
  return hoyPeruIso().slice(0, 7);
}

// Estado de presentacion de un libro (backend: registro_sire.presentacion). Siempre con su texto, no solo el color.
export const PRESENTACION = {
  presentado: { texto: "Presentado", punto: "bg-emerald-500", chip: "bg-emerald-50 text-emerald-700" },
  pendiente: { texto: "Pendiente, aún no vence", punto: "bg-amber-400", chip: "bg-amber-50 text-amber-700" },
  vencido: { texto: "Vencido sin presentar", punto: "bg-red-500", chip: "bg-red-50 text-red-700" },
};
const PESO = { vencido: 3, pendiente: 2, presentado: 1 };

/** El peor estado de los libros pedidos ("rvie", "rce"), o null si SUNAT no lista el mes. */
export function peorPresentacion(presentacion, libros) {
  if (!presentacion) return null;
  return libros.map((l) => presentacion[l]).filter(Boolean).reduce((peor, s) => (!peor || PESO[s] > PESO[peor] ? s : peor), null);
}

// Por que una empresa no tiene registros (backend: registro_sire.situacion_lectura).
export const LECTURA = {
  lee: { texto: "Se lee cada día", chip: "bg-emerald-50 text-emerald-700" },
  sin_api: {
    texto: "Sin credenciales de la API del SIRE",
    chip: "bg-slate-100 text-slate-600",
    ayuda: "El responsable las carga en la ficha de la empresa (Liquidación en vivo › API del SIRE) y pulsa Probar conexión.",
  },
  sin_probar: {
    texto: "Credenciales sin probar",
    chip: "bg-amber-50 text-amber-700",
    ayuda: "Falta pulsar Probar conexión en la ficha de la empresa.",
  },
  api_error: {
    texto: "Credenciales con error",
    chip: "bg-red-50 text-red-700",
    ayuda: "SUNAT rechazó las credenciales: revisar y volver a probar en la ficha de la empresa.",
  },
};

// Origen de cada fila del registro (backend: LiquidacionComprobante.fuente).
export const ORIGEN = {
  propuesta: { texto: "Propuesta", chip: "bg-slate-100 text-slate-600", ayuda: "Propuesta de SUNAT" },
  preliminar: { texto: "Registrado", chip: "bg-sky-50 text-sky-700", ayuda: "Registrado por la empresa al reemplazar la propuesta" },
  lc: { texto: "Liq. compra", chip: "bg-violet-50 text-violet-700", ayuda: "Liquidación de compra leída del Menú SOL (la propuesta no la trae)" },
};

export function fechaHora(iso) {
  if (!iso) return "";
  return new Date(iso).toLocaleString("es-PE", {
    timeZone: "America/Lima", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit",
  });
}
