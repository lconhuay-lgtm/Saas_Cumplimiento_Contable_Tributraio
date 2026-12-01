"use client";
// AVISO TEMPORAL -- BonoMYPE 2026 (D.U. 017-2026, R.M. 000381-2026-TR).
// Subsidio unico de S/ 100 por trabajador para microempresas. Las
// beneficiarias registran o verifican su CCI en SUNAT (Mis Tramites y
// Consultas > "CCI Unico") del 30/11 al 04/12/2026; el pago empieza el 23/12.
// El aviso se apaga solo despues del 04/12. Para quitarlo del todo: borrar
// este archivo y sus usos en empresas/page.js (useCciEmpresas y el aviso en
// TarjetaEmpresa) y backend/app/routers/bono_mype.py con su lista. La lectura del CCI (api /cci, lector_cci.py) NO es del bono
// y se queda: sirve para devoluciones, drawback, etc.
// Lo que marca cada usuario (registrado / no figura / ocultar) se guarda solo
// en su navegador: es un aviso de una semana, no un dato del sistema.
import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  Check,
  ChevronDown,
  Clock,
  Copy,
  ExternalLink,
  Gift,
  Landmark,
  Loader2,
  LogIn,
  RefreshCw,
  ShieldCheck,
  Undo2,
  X,
} from "lucide-react";
import { api } from "../../lib/api";

const URL_CONSULTA_MTPE = "https://portal.trabajo.gob.pe/bonomype/";
const VENCE = "2026-12-04"; // ultimo dia para registrar el CCI (hora de Lima)
const CLAVE = "bonomype2026:";

const REQUISITOS = [
  "Cuenta corriente o de ahorros en soles",
  "A nombre exclusivo de la empresa",
  "Activa y habilitada para recibir transferencias del Banco de la Nación",
  "No sirven la cuenta de detracciones ni la de CTS",
];

function hoyLima() {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "America/Lima" }).format(new Date());
}

function diasRestantes(hoy) {
  return Math.round((Date.parse(VENCE) - Date.parse(hoy)) / 86400000);
}

function leer(ruc) {
  try {
    return window.localStorage.getItem(CLAVE + ruc);
  } catch {
    return null;
  }
}

function guardar(ruc, valor) {
  try {
    if (valor) window.localStorage.setItem(CLAVE + ruc, valor);
    else window.localStorage.removeItem(CLAVE + ruc);
  } catch {
    // sin almacenamiento: el aviso igual funciona mientras la pagina este abierta
  }
}

function esValida(cuenta) {
  return (cuenta.estado || "").trim().toLowerCase().startsWith("v");
}

function horaCorta(iso) {
  if (!iso) return "";
  return new Intl.DateTimeFormat("es-PE", {
    timeZone: "America/Lima", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit",
  }).format(new Date(iso));
}

// Lectura del CCI de todas las empresas visibles (una sola llamada para toda
// la pagina) y pedido de una nueva lectura. Mientras haya alguna en curso se
// vuelve a preguntar cada 6 segundos.
export function useCciEmpresas() {
  const [porEmpresa, setPorEmpresa] = useState({});
  // Lista oficial de beneficiarias (anexo de la R.M. 000381-2026-TR) cruzada
  // con las empresas visibles. null = no se pudo cargar: el aviso vuelve al
  // flujo manual (consultar en la web del MTPE).
  const [bono, setBono] = useState(null);
  const vigente = diasRestantes(hoyLima()) >= 0;

  useEffect(() => {
    if (!vigente) return;
    api
      .bonoMype()
      .then((r) => setBono(Object.fromEntries(r.empresas.map((b) => [b.empresa_id, b]))))
      .catch(() => setBono(null));
  }, [vigente]);

  const cargar = useCallback(async () => {
    try {
      const lista = await api.listarCci();
      setPorEmpresa(Object.fromEntries(lista.map((c) => [c.empresa_id, c])));
    } catch {
      // sin datos del CCI el aviso igual se muestra
    }
  }, []);

  useEffect(() => {
    if (vigente) cargar();
  }, [vigente, cargar]);

  const hayEnCurso = Object.values(porEmpresa).some((c) => c.en_curso);
  useEffect(() => {
    if (!hayEnCurso) return undefined;
    const t = setInterval(cargar, 6000);
    return () => clearInterval(t);
  }, [hayEnCurso, cargar]);

  const revisar = useCallback(async (empresaId) => {
    const marcar = (cambios) =>
      setPorEmpresa((p) => ({ ...p, [empresaId]: { cuentas: [], ...p[empresaId], empresa_id: empresaId, ...cambios } }));
    marcar({ estado: "pendiente", en_curso: true, error: null });
    try {
      const r = await api.leerCci([empresaId]);
      setPorEmpresa((p) => ({ ...p, ...Object.fromEntries(r.map((c) => [c.empresa_id, c])) }));
    } catch (e) {
      marcar({ estado: "error", en_curso: false, error: e.message });
    }
  }, []);

  return { porEmpresa, bono, revisar };
}

// Lo que dice SUNAT del CCI de la empresa, en una linea.
function EstadoCciSunat({ cci, onRevisar }) {
  const boton = (texto) => (
    <button
      onClick={onRevisar}
      className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 font-semibold text-emerald-700 hover:bg-emerald-100"
    >
      <RefreshCw size={11} strokeWidth={2.5} />
      {texto}
    </button>
  );

  if (!cci) {
    return (
      <Linea tono="neutro" icono={<Landmark size={12} strokeWidth={2.5} />} accion={boton("Revisar ahora")}>
        CCI en SUNAT: sin revisar
      </Linea>
    );
  }
  if (cci.en_curso) {
    return (
      <Linea tono="neutro" icono={<Loader2 size={12} strokeWidth={2.5} className="animate-spin" />}>
        Revisando el CCI en SUNAT… (1 a 2 minutos)
      </Linea>
    );
  }
  if (cci.estado === "error" && !cci.leido_en) {
    return (
      <Linea tono="neutro" icono={<AlertTriangle size={12} strokeWidth={2.5} />} accion={boton("Reintentar")}>
        <span className="truncate" title={cci.error || ""}>No se pudo revisar: {cci.error}</span>
      </Linea>
    );
  }

  const validas = cci.cuentas.filter(esValida);
  const revisado = <span className="opacity-70"> · revisado {horaCorta(cci.leido_en)}</span>;
  if (validas.length > 0) {
    const c = validas[0];
    return (
      <Linea tono="ok" icono={<Check size={12} strokeWidth={3} />} accion={boton("Volver a revisar")}>
        <b>CCI válido en SUNAT</b> · {c.banco} ···{c.cci_ultimos}
        {revisado}
      </Linea>
    );
  }
  if (cci.cuentas.length > 0) {
    const c = cci.cuentas[0];
    return (
      <Linea tono="mal" icono={<AlertTriangle size={12} strokeWidth={2.5} />} accion={boton("Volver a revisar")}>
        <b>CCI {(c.estado || "sin validar").toLowerCase()}</b> · {c.banco} ···{c.cci_ultimos}
        {c.motivo_rechazo ? ` · ${c.motivo_rechazo}` : ""}
        {revisado}
      </Linea>
    );
  }
  return (
    <Linea tono="mal" icono={<AlertTriangle size={12} strokeWidth={2.5} />} accion={boton("Volver a revisar")}>
      <b>Sin CCI registrado en SUNAT</b>
      {revisado}
    </Linea>
  );
}

function Linea({ tono, icono, accion, children }) {
  const estilos = {
    ok: "bg-emerald-50 text-emerald-800 ring-emerald-200",
    mal: "bg-red-50 text-red-700 ring-red-200",
    neutro: "bg-white/80 text-slate-600 ring-slate-200",
  }[tono];
  const circulo = { ok: "bg-emerald-500 text-white", mal: "bg-red-500 text-white", neutro: "bg-slate-100 text-slate-500" }[tono];
  return (
    <div className={`flex items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-[11px] ring-1 ${estilos}`}>
      <span className="flex min-w-0 items-center gap-1.5">
        <span className={`flex h-4 w-4 shrink-0 items-center justify-center rounded-full ${circulo}`}>{icono}</span>
        <span className="min-w-0 leading-snug">{children}</span>
      </span>
      {accion && <span className="shrink-0">{accion}</span>}
    </div>
  );
}

export default function AvisoBonoMype({ empresa, entrandoSunat, onEntrarSunat, cci, onRevisarCci, oficial }) {
  const [listo, setListo] = useState(false);
  const [dias, setDias] = useState(-1);
  const [estado, setEstadoInterno] = useState(null);
  const [abierto, setAbierto] = useState(false);
  const [copiado, setCopiado] = useState(false);
  const [marcados, setMarcados] = useState([]);

  useEffect(() => {
    setDias(diasRestantes(hoyLima()));
    setEstadoInterno(leer(empresa.ruc));
    setListo(true);
  }, [empresa.ruc]);

  function setEstado(valor) {
    guardar(empresa.ruc, valor);
    setEstadoInterno(valor);
  }

  if (!listo || dias < 0) return null;
  if (/BAJA/i.test(empresa.estado_contribuyente || "")) return null;
  if (estado === "oculto") return null;
  // Con la lista oficial cargada manda la lista; sin ella, lo que marco el usuario.
  if (oficial ? !oficial.beneficiaria : estado === "no_figura") return null;

  const cciValido = !!cci && !cci.en_curso && (cci.cuentas || []).some(esValida);

  if (estado === "registrado") {
    return (
      <div className="mt-3 space-y-1.5 animate-fade-in-up">
        <div className="flex items-center justify-between gap-2 rounded-xl border border-emerald-200 bg-emerald-50/70 px-3 py-2 text-xs text-emerald-800">
          <span className="flex items-center gap-1.5 font-semibold">
            <span className="flex h-5 w-5 items-center justify-center rounded-full bg-emerald-500 text-white">
              <Check size={12} strokeWidth={3} />
            </span>
            BonoMYPE: CCI listo · el pago empieza el 23/12
          </span>
          <button
            onClick={() => setEstado("beneficiaria")}
            title="Volver a mostrar el aviso"
            className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] text-emerald-700 hover:bg-emerald-100"
          >
            <Undo2 size={11} strokeWidth={2} />
            Deshacer
          </button>
        </div>
        {!cciValido && <EstadoCciSunat cci={cci} onRevisar={onRevisarCci} />}
      </div>
    );
  }

  const esBeneficiaria = !!oficial?.beneficiaria || estado === "beneficiaria";
  const trabajadores = oficial?.trabajadores || 0;
  const urgente = dias <= 1;
  const textoPlazo = dias === 0 ? "Vence hoy" : dias === 1 ? "Vence mañana" : `Quedan ${dias} días`;

  async function consultar() {
    try {
      await navigator.clipboard.writeText(empresa.ruc);
      setCopiado(true);
      setTimeout(() => setCopiado(false), 2500);
    } catch {
      // si el navegador no deja copiar, el RUC igual se ve en la tarjeta
    }
    window.open(URL_CONSULTA_MTPE, "_blank", "noopener,noreferrer");
  }

  function alternar(i) {
    setMarcados((m) => (m.includes(i) ? m.filter((x) => x !== i) : [...m, i]));
  }

  return (
    <div className="relative mt-3 overflow-hidden rounded-2xl border border-emerald-200/80 bg-gradient-to-br from-emerald-50 via-white to-amber-50 shadow-soft animate-fade-in-up">
      <div className="pointer-events-none absolute -right-6 -top-6 h-24 w-24 rounded-full bg-emerald-200/40 blur-2xl" />
      <div className="pointer-events-none absolute -bottom-8 -left-4 h-20 w-20 rounded-full bg-amber-200/40 blur-2xl" />

      {/* Cabecera: siempre visible */}
      <button
        onClick={() => setAbierto((a) => !a)}
        className="relative flex w-full items-start gap-3 px-4 pt-3 text-left"
        aria-expanded={abierto}
      >
        <span className="relative mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-emerald-500 to-teal-500 text-white shadow-md shadow-emerald-500/30">
          <Gift size={18} strokeWidth={2} />
          {!esBeneficiaria && (
            <span className="absolute -right-1 -top-1 flex h-3 w-3">
              <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-amber-400 opacity-75" />
              <span className="relative inline-flex h-3 w-3 rounded-full bg-amber-400 ring-2 ring-white" />
            </span>
          )}
        </span>
        <span className="min-w-0 flex-1">
          <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <span className="font-heading text-[15px] font-bold tracking-tight text-emerald-900">BonoMYPE</span>
            <span className="rounded-full bg-emerald-600 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-white">
              {oficial ? `Le tocan S/ ${oficial.monto}` : "S/ 100 por trabajador"}
            </span>
            <span
              className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-bold ${
                urgente ? "bg-red-100 text-red-700" : "bg-amber-100 text-amber-800"
              }`}
            >
              <Clock size={10} strokeWidth={2.5} />
              {textoPlazo}
            </span>
          </span>
          <span className="mt-1 block text-xs leading-relaxed text-slate-600">
            {oficial ? (
              <>
                <b>Figura en la lista oficial</b> ({trabajadores} trabajador{trabajadores === 1 ? "" : "es"}). Su{" "}
                <b>CCI</b> debe estar en SUNAT hasta el <b>viernes 04/12</b>.
              </>
            ) : esBeneficiaria ? (
              <>Esta empresa es beneficiaria: registra su <b>CCI</b> en SUNAT hasta el <b>viernes 04/12</b>.</>
            ) : (
              <>Si esta empresa es beneficiaria, registra su <b>CCI</b> en SUNAT hasta el <b>viernes 04/12</b>.</>
            )}
          </span>
        </span>
        <ChevronDown
          size={18}
          strokeWidth={2}
          className={`mt-1 shrink-0 text-emerald-700 transition-transform duration-300 ${abierto ? "rotate-180" : ""}`}
        />
      </button>

      {/* Lo que dice SUNAT: tambien visible con el aviso cerrado */}
      <div className="relative px-4 pb-3 pt-2">
        <EstadoCciSunat cci={cci} onRevisar={onRevisarCci} />
      </div>

      {abierto && (
        <div className="relative space-y-3 px-4 pb-4 animate-fade-in-up">
          {/* Paso 1 */}
          <Paso numero={1} hecho={esBeneficiaria} titulo={oficial ? "Es beneficiaria" : "¿Es beneficiaria?"}>
            {oficial ? (
              <p className="text-xs text-slate-600">
                Figura en la lista oficial del Ministerio de Trabajo (R.M. 000381-2026-TR) con{" "}
                <b>
                  {trabajadores} trabajador{trabajadores === 1 ? "" : "es"}
                </b>
                : recibe <b>S/ {oficial.monto}</b> en un solo depósito.
              </p>
            ) : (
              <p className="text-xs text-slate-600">
                Consulta con el RUC en la web del Ministerio de Trabajo. Ahí también ves cuánto le corresponde.
              </p>
            )}
            <div className="mt-2 flex flex-wrap items-center gap-1.5">
              <button
                onClick={consultar}
                className="inline-flex items-center gap-1.5 rounded-lg bg-white px-2.5 py-1.5 text-xs font-bold text-emerald-700 shadow-sm ring-1 ring-emerald-200 transition-all duration-300 hover:-translate-y-0.5 hover:ring-emerald-400"
              >
                {copiado ? <Check size={13} strokeWidth={2.5} /> : <Copy size={13} strokeWidth={2} />}
                {copiado ? "RUC copiado" : oficial ? "Ver en la web del MTPE" : "Copiar RUC y consultar"}
                <ExternalLink size={11} strokeWidth={2} className="opacity-60" />
              </button>
              {!esBeneficiaria && (
                <>
                  <button
                    onClick={() => setEstado("beneficiaria")}
                    className="rounded-lg bg-emerald-600 px-2.5 py-1.5 text-xs font-bold text-white transition-all duration-300 hover:-translate-y-0.5 hover:bg-emerald-700"
                  >
                    Sí figura
                  </button>
                  <button
                    onClick={() => setEstado("no_figura")}
                    className="rounded-lg px-2.5 py-1.5 text-xs font-semibold text-slate-500 hover:bg-slate-100"
                  >
                    No figura
                  </button>
                </>
              )}
            </div>
          </Paso>

          {/* Paso 2 */}
          <Paso numero={2} hecho={esBeneficiaria && cciValido} titulo="Registra el CCI en SUNAT" apagado={!esBeneficiaria}>
            <p className="text-xs text-slate-600">
              Operaciones en Línea → <b>Mis Trámites y Consultas</b> → <b>CCI Único</b>. Si ya tiene un CCI, revisa que
              cumpla todo lo de abajo; si no, reemplázalo.
            </p>
            {cci && !cci.en_curso && cci.cuentas?.length > 1 && (
              <ul className="mt-1.5 space-y-0.5 text-[11px] text-slate-500">
                {cci.cuentas.map((c, i) => (
                  <li key={i}>
                    {c.banco} ···{c.cci_ultimos} · {c.estado || "sin estado"} · {c.fuente} · desde {c.fecha_registro}
                  </li>
                ))}
              </ul>
            )}
            <button
              onClick={onEntrarSunat}
              disabled={entrandoSunat || !esBeneficiaria}
              className="mt-2 inline-flex items-center gap-1.5 rounded-lg bg-gradient-to-r from-emerald-600 to-teal-600 px-3 py-1.5 text-xs font-bold text-white shadow-md shadow-emerald-600/20 transition-all duration-300 hover:-translate-y-0.5 disabled:cursor-not-allowed disabled:opacity-50 disabled:hover:translate-y-0"
            >
              {entrandoSunat ? <Loader2 size={13} strokeWidth={2} className="animate-spin" /> : <LogIn size={13} strokeWidth={2} />}
              {entrandoSunat ? "Entrando..." : "Ir a SUNAT ya logueado"}
            </button>
            <p className="mt-1 text-[11px] text-slate-400">Después de registrarlo, pulsa “Volver a revisar” para confirmarlo aquí.</p>
          </Paso>

          {/* Paso 3 */}
          <Paso numero={3} titulo="La cuenta debe cumplir" apagado={!esBeneficiaria}>
            <ul className="space-y-1">
              {REQUISITOS.map((r, i) => {
                const ok = marcados.includes(i);
                return (
                  <li key={r}>
                    <button
                      onClick={() => alternar(i)}
                      disabled={!esBeneficiaria}
                      className="flex w-full items-start gap-2 rounded-md px-1 py-0.5 text-left text-xs text-slate-600 hover:bg-white/70 disabled:cursor-not-allowed"
                    >
                      <span
                        className={`mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded border transition-colors duration-200 ${
                          ok ? "border-emerald-500 bg-emerald-500 text-white" : "border-slate-300 bg-white"
                        }`}
                      >
                        {ok && <Check size={11} strokeWidth={3} />}
                      </span>
                      <span className={ok ? "text-slate-400 line-through" : ""}>{r}</span>
                    </button>
                  </li>
                );
              })}
            </ul>
          </Paso>

          {esBeneficiaria && (
            <button
              onClick={() => setEstado("registrado")}
              className={`flex w-full items-center justify-center gap-2 rounded-xl py-2 text-sm font-bold transition-all duration-300 hover:-translate-y-0.5 ${
                marcados.length === REQUISITOS.length && cciValido
                  ? "bg-emerald-600 text-white shadow-md shadow-emerald-600/25 hover:bg-emerald-700"
                  : "bg-white text-emerald-700 ring-1 ring-emerald-300 hover:ring-emerald-500"
              }`}
            >
              <Check size={15} strokeWidth={2.5} />
              CCI listo para el bono
            </button>
          )}

          <div className="flex items-start gap-2 rounded-xl bg-white/70 px-3 py-2 text-[11px] leading-relaxed text-slate-500">
            <ShieldCheck size={14} strokeWidth={2} className="mt-0.5 shrink-0 text-emerald-600" />
            <span>
              El pago empieza el <b>23/12</b>. Si el CCI no se valida, el Banco de la Nación abre una cuenta a nombre de
              la empresa. Es gratis: nadie debe pedir la Clave SOL para gestionarlo. Consultas: 0800-16872.
            </span>
          </div>

          <div className="flex items-center justify-between">
            <span className="inline-flex items-center gap-1 text-[10px] text-slate-400">
              <Landmark size={11} strokeWidth={2} />
              D.U. 017-2026 · R.M. 000381-2026-TR
            </span>
            <button
              onClick={() => setEstado("oculto")}
              className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] text-slate-400 hover:bg-slate-100 hover:text-slate-600"
            >
              <X size={11} strokeWidth={2} />
              Ocultar aviso
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

function Paso({ numero, titulo, hecho, apagado, children }) {
  return (
    <div className={`flex gap-3 transition-opacity duration-300 ${apagado ? "opacity-45" : ""}`}>
      <span
        className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-[11px] font-bold transition-colors duration-300 ${
          hecho ? "bg-emerald-500 text-white" : "bg-white text-emerald-700 ring-1 ring-emerald-300"
        }`}
      >
        {hecho ? <Check size={12} strokeWidth={3} /> : numero}
      </span>
      <div className="min-w-0 flex-1">
        <p className="text-xs font-bold text-ink">{titulo}</p>
        <div className="mt-0.5">{children}</div>
      </div>
    </div>
  );
}
