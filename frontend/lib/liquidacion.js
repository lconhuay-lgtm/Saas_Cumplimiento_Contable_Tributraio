// Textos compartidos de la Liquidacion en vivo (pestana de Cumplimiento y
// pestana dentro de cada empresa). Los estados vienen del backend
// (routers/liquidacion.py::_estado), en orden de lo que falta hacer.
import { hoyPeru } from "./fechas";

export const ESTADOS_LIQUIDACION = {
  no_activada: {
    texto: "No activada",
    chip: "bg-slate-100 text-slate-500",
    siguiente: "Un administrador debe activar la Liquidación en vivo para esta empresa.",
  },
  solo_sire: {
    texto: "Solo SIRE",
    chip: "bg-emerald-50 text-emerald-700",
    siguiente:
      "La API del SIRE funciona: cada tarde se leen sus ventas y compras y se bajan sus comprobantes. La Liquidación en vivo (IGV y Renta) sigue sin activar.",
  },
  falta_responsable: {
    texto: "Falta responsable",
    chip: "bg-amber-50 text-amber-700",
    siguiente: "Asigna un responsable en la pestaña Configuración de la empresa: es quien guarda las credenciales de la API.",
  },
  falta_api: {
    texto: "Falta API del SIRE",
    chip: "bg-amber-50 text-amber-700",
    siguiente: "El responsable debe guardar el ID y la clave de la API del SIRE (ver la guía).",
  },
  sin_probar: {
    texto: "Sin probar",
    chip: "bg-sky-50 text-sky-700",
    siguiente: "Credenciales guardadas. Usa \"Probar conexión\" para confirmar que funcionan.",
  },
  api_error: {
    texto: "Error de conexión",
    chip: "bg-red-50 text-red-700",
    siguiente: "La última prueba falló. Revisa el mensaje y corrige las credenciales.",
  },
  no_afiliada: {
    texto: "No afiliada al SIRE",
    chip: "bg-red-50 text-red-700",
    siguiente: "No afiliada al SIRE: no se puede calcular la liquidación en vivo.",
  },
  lista: {
    texto: "Lista",
    chip: "bg-emerald-50 text-emerald-700",
    siguiente: "Todo configurado. Los datos de SUNAT se leen solos cada madrugada; el estimado está en Cumplimiento › Liquidación en vivo.",
  },
};

export const REGIMENES = [
  { id: "general", texto: "Régimen General" },
  { id: "mype", texto: "MYPE Tributario" },
  { id: "especial", texto: "Régimen Especial (RER)" },
  { id: "agrario", texto: "Régimen Agrario" },
  { id: "amazonia", texto: "Amazonía" },
];

export function textoRegimen(id) {
  return REGIMENES.find((r) => r.id === id)?.texto || "Sin definir";
}

export const ACCIONES_EVENTO = {
  activada: "Activó la Liquidación en vivo",
  desactivada: "Desactivó la Liquidación en vivo",
  api_guardada: "Guardó las credenciales de la API del SIRE",
  api_borrada: "Borró las credenciales de la API del SIRE",
  conexion_probada: "Probó la conexión",
  regimen_cambiado: "Cambió el régimen",
  lectura_solicitada: "Pidió leer los datos de SUNAT del periodo",
  revisado: "Marcó como revisada la liquidación de",
  datos_compartidos: "Se copiaron los datos de SUNAT que ya leía otro estudio con esta empresa",
};

// Datos por RUC (backend: app/datos_por_ruc.py): la misma empresa en otro estudio.
export const AVISO_DATOS_EN_OTRO_ESTUDIO =
  "Ya contamos con los datos de liquidación en vivo de esta empresa. Puedes activarla directamente.";

// Estado del mes de cada empresa (parametro 4.8; backend: calculo_liquidacion._estado_mes).
export const ESTADOS_MES = {
  en_curso: { texto: "En curso", chip: "bg-slate-100 text-slate-600" },
  declarado: { texto: "Declarado", chip: "bg-accent-light text-accent" },
  conciliado: { texto: "Conciliado", chip: "bg-emerald-50 text-emerald-700" },
  con_diferencias: { texto: "Con diferencias", chip: "bg-amber-50 text-amber-800" },
};

// Fuentes que lee el Bloque 1 (backend/app/jobs_liquidacion.py), en el orden en que se leen.
export const FUENTES_LECTURA = [
  { id: "declaraciones", texto: "Declaraciones 0621", detalle: "Casillas de cada 0621 presentado (historial)" },
  { id: "retenciones", texto: "Retenciones recibidas", detalle: "Comprobantes de retención del mes" },
  { id: "percepciones", texto: "Percepciones recibidas", detalle: "Comprobantes de percepción del mes" },
  { id: "liquidaciones_compra", texto: "Liquidaciones de compra", detalle: "Emitidas en el mes (la propuesta del SIRE no las trae)" },
  { id: "cuenta_control", texto: "Cuenta de control", detalle: "Retenciones y percepciones de los periodos declarados" },
  { id: "aduanas", texto: "Percepciones de importación", detalle: "Liquidaciones de cobranza de Aduanas" },
  { id: "sire", texto: "Ventas y compras (SIRE)", detalle: "Preliminar si el mes ya se presentó; si no, la propuesta" },
];

export const ESTADOS_LECTURA = {
  pendiente: { texto: "En cola", chip: "bg-slate-100 text-slate-600" },
  en_progreso: { texto: "Leyendo", chip: "bg-sky-50 text-sky-700" },
  completado: { texto: "Leído", chip: "bg-emerald-50 text-emerald-700" },
  error: { texto: "Error", chip: "bg-red-50 text-red-700" },
};

export const ETAPAS_LECTURA = {
  iniciando_sesion: "Entrando a SUNAT",
  autenticando: "Entrando con la clave SOL",
  abriendo_declaraciones: "Abriendo Mis Declaraciones",
  leyendo_declaraciones: "Leyendo los 0621",
  leyendo_retenciones: "Leyendo retenciones",
  leyendo_percepciones: "Leyendo percepciones",
  leyendo_liquidaciones_compra: "Leyendo liquidaciones de compra",
  leyendo_cuenta_control: "Leyendo la cuenta de control",
  esperando_turno_sire: "Esperando turno del SIRE",
  leyendo_ventas: "Leyendo ventas",
  leyendo_compras: "Leyendo compras",
};

const MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "setiembre", "octubre", "noviembre", "diciembre"];

/** "2026-10" -> "octubre 2026" */
export function textoPeriodo(periodo) {
  if (!periodo) return "";
  const [anio, mes] = periodo.split("-").map(Number);
  return `${MESES[mes - 1]} ${anio}`;
}

/** Los ultimos 3 periodos; siempre se abre en el mes en curso (el mes por declarar se elige en la lista). */
export function periodosElegibles() {
  const { anio, mes } = hoyPeru();
  const lista = [0, 1, 2].map((atras) => {
    const total = anio * 12 + mes - 1 - atras;
    return `${Math.floor(total / 12)}-${String((total % 12) + 1).padStart(2, "0")}`;
  });
  return { lista, porDefecto: lista[0] };
}

const FORMATO_SOLES = new Intl.NumberFormat("es-PE", { style: "currency", currency: "PEN", maximumFractionDigits: 0 });

/** Soles enteros, como el 0621: 34005 -> "S/ 34,005". */
export function textoSoles(monto) {
  return FORMATO_SOLES.format(monto || 0);
}
