"use client";
import { Suspense, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { AlertTriangle, CheckCircle2, ChevronLeft, ChevronRight, Clock, CloudDownload, Download, Loader2, Lock, Moon, Search, X } from "lucide-react";
import Sidebar from "../../components/Sidebar";
import { VentanaDescarga } from "../../components/VentanaDescarga";
import { api, getToken } from "../../lib/api";
import { BOTON, CANTIDAD, PRIMARIO, SELECT, mayuscula, ultimosMeses } from "../../lib/comprobantes";
import { textoPeriodo } from "../../lib/liquidacion";

// Modulo Comprobantes de pago (menu): las empresas que ve el usuario con la
// situacion de sus comprobantes del mes y lo que el robot esta haciendo con
// cada una ahora (actividad). Clic en una empresa: su pantalla
// (/empresas/{id}/comprobantes). Backend: GET /comprobantes/resumen.

/** En que esta cada empresa, para el chip de la columna "Ahora" y los filtros. */
function estadoAhora(e) {
  if (!e.clave_validada) return { grupo: "sin_clave", texto: "Clave SOL sin validar", tono: "bg-slate-100 text-slate-600", Icono: Lock };
  if (e.actividad === "pausa" || e.sin_ingreso) {
    return { grupo: "pendientes", texto: "SUNAT no dejó entrar", tono: "bg-amber-50 text-amber-700", Icono: AlertTriangle };
  }
  if (e.actividad === "trabajando") return { grupo: "trabajando", texto: "Trayendo de SUNAT", tono: "bg-accent-light text-accent", Icono: Loader2, gira: true };
  if (e.masivo_estado === "preparando") {
    return { grupo: "trabajando", texto: "SUNAT prepara sus boletas", tono: "bg-accent-light text-accent", Icono: Loader2, gira: true };
  }
  if (e.actividad === "en_cola") return { grupo: "en_cola", texto: "En cola", tono: "bg-sky-50 text-sky-700", Icono: Clock };
  if (!e.total) return { grupo: "al_dia", texto: "Sin comprobantes del mes", tono: "bg-slate-50 text-slate-500", Icono: Moon };
  if (e.por_bajar > 0) {
    return { grupo: "pendientes", texto: `${CANTIDAD.format(e.por_bajar)} por traer`, tono: "bg-amber-50 text-amber-700", Icono: Clock };
  }
  if (e.sin_sustento > 0) return { grupo: "pendientes", texto: "Falta adjuntar sustento", tono: "bg-amber-50 text-amber-700", Icono: AlertTriangle };
  return { grupo: "al_dia", texto: "Al día", tono: "bg-emerald-50 text-emerald-700", Icono: CheckCircle2 };
}

const FILTROS = [
  { id: "todas", texto: "Todas" },
  { id: "trabajando", texto: "Trabajando ahora" },
  { id: "en_cola", texto: "En cola" },
  { id: "pendientes", texto: "Con pendientes" },
  { id: "al_dia", texto: "Al día" },
  { id: "sin_clave", texto: "Sin Clave SOL" },
];

/** "Traer de SUNAT" de todas las empresas: desde que mes, y confirmacion de que el robot empezo. */
function VentanaTraer({ periodo, meses, empresas, onCerrar, onPedido }) {
  const [desde, setDesde] = useState(periodo);
  const [fase, setFase] = useState("elegir"); // elegir -> enviando -> listo | error
  const [error, setError] = useState("");

  useEffect(() => {
    const alPresionar = (e) => e.key === "Escape" && onCerrar();
    window.addEventListener("keydown", alPresionar);
    return () => window.removeEventListener("keydown", alPresionar);
  }, [onCerrar]);

  async function traer() {
    setFase("enviando");
    setError("");
    try {
      await api.traerDeSunatTodas(desde);
      setFase("listo");
      onPedido();
    } catch (err) {
      setError(err.message);
      setFase("error");
    }
  }

  const actual = meses[0];
  const tramo = desde === actual ? mayuscula(textoPeriodo(actual)) : `de ${textoPeriodo(desde)} a ${textoPeriodo(actual)}`;
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-ink/40 p-4" onClick={onCerrar}>
      <div className="flex max-h-full w-full max-w-lg flex-col rounded-2xl bg-white shadow-soft-lg animate-fade-in-up" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center gap-3 border-b border-slate-100 px-6 py-4">
          <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-accent-light text-accent">
            <CloudDownload size={20} strokeWidth={1.75} />
          </span>
          <div className="flex-1">
            <h2 className="text-lg font-bold text-ink">Traer de SUNAT · todas las empresas</h2>
            <p className="text-xs text-slate-500">{CANTIDAD.format(empresas)} empresas con Clave SOL validada</p>
          </div>
          <button onClick={onCerrar} className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-ink" aria-label="Cerrar">
            <X size={18} strokeWidth={1.75} />
          </button>
        </div>
        {fase === "listo" ? (
          <div className="flex flex-col items-center px-8 py-8 text-center">
            <div className="flex h-16 w-16 items-center justify-center rounded-full bg-emerald-50 animate-fade-in-up">
              <CheckCircle2 size={36} strokeWidth={1.75} className="text-emerald-600" />
            </div>
            <h3 className="mt-4 text-lg font-bold text-ink">¡Listo, el robot empezó!</h3>
            <p className="mt-1 max-w-sm text-sm text-slate-600">
              Trae lo que falta de {CANTIDAD.format(empresas)} empresas ({tramo}). Trabaja en segundo plano: puedes cerrar esta ventana y
              seguir el avance en la columna “Ahora”.
            </p>
          </div>
        ) : (
          <div className="space-y-4 px-6 py-5 text-sm text-slate-700">
            <label className="flex flex-wrap items-center gap-2">
              <span className="font-semibold text-slate-600">Desde</span>
              <select value={desde} onChange={(e) => setDesde(e.target.value)} className={SELECT} disabled={fase === "enviando"}>
                {meses.map((m) => (
                  <option key={m} value={m}>{mayuscula(textoPeriodo(m))}</option>
                ))}
              </select>
              <span className="text-slate-500">hasta {textoPeriodo(actual)}</span>
            </label>
            <ul className="list-disc space-y-1 rounded-xl bg-slate-50 py-3 pl-8 pr-4 text-xs text-slate-600">
              <li>Trae de SUNAT lo que falta de cada comprobante: sus datos, PDF, XML y CDR.</li>
              <li>Vuelve a intentar lo que quedó con error.</li>
              <li>Pide en masivo las boletas de venta (SUNAT las da solo de los últimos 6 meses).</li>
              <li>Entran los comprobantes del SIRE ya leído en la Liquidación en vivo.</li>
            </ul>
            <p className="text-xs text-slate-500">
              El robot trabaja en segundo plano, una empresa a la vez. Con muchos meses o muchas empresas puede tardar varias horas.
            </p>
            {fase === "error" && <p className="rounded-lg bg-red-50 px-3 py-2 text-xs text-red-600">{error}</p>}
          </div>
        )}
        <div className="flex justify-end gap-3 border-t border-slate-100 px-6 py-4">
          {fase === "listo" ? (
            <button onClick={onCerrar} className={PRIMARIO}>Listo</button>
          ) : (
            <>
              <button onClick={onCerrar} className={BOTON}>Cancelar</button>
              <button onClick={traer} disabled={fase === "enviando"} className={PRIMARIO}>
                {fase === "enviando" ? <Loader2 size={15} className="animate-spin" /> : <CloudDownload size={15} strokeWidth={1.75} />}
                Traer de SUNAT
              </button>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

function horaCorta(fecha) {
  return fecha.toLocaleTimeString("es-PE", { hour: "2-digit", minute: "2-digit" });
}

export default function PanelComprobantesPage() {
  // useSearchParams() exige un limite de Suspense en el build.
  return (
    <Suspense fallback={null}>
      <PanelComprobantes />
    </Suspense>
  );
}

function PanelComprobantes() {
  const router = useRouter();
  const buscados = useSearchParams();
  const meses = useMemo(() => ultimosMeses(13), []);
  // Por defecto el mes anterior: el que se esta declarando.
  const [periodo, setPeriodo] = useState(meses.includes(buscados.get("periodo")) ? buscados.get("periodo") : meses[1]);
  const [datos, setDatos] = useState(null);
  const [error, setError] = useState("");
  const [busqueda, setBusqueda] = useState("");
  const [filtro, setFiltro] = useState("todas");
  const [actualizado, setActualizado] = useState(null);
  const [masiva, setMasiva] = useState(false);
  const [traer, setTraer] = useState(false);

  function cargar() {
    return api
      .resumenComprobantes(periodo)
      .then((d) => {
        setDatos(d);
        setError("");
        setActualizado(new Date());
      })
      .catch((err) => setError(err.message));
  }

  useEffect(() => {
    if (!getToken()) {
      router.replace("/login");
      return;
    }
    setDatos(null);
    cargar();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [periodo]);

  const filas = useMemo(() => (datos?.empresas || []).map((e) => ({ ...e, ahora: estadoAhora(e) })), [datos]);
  const enMarcha = filas.find((e) => e.ahora.grupo === "trabajando");
  const hayMovimiento = Boolean(datos?.bajando || datos?.preparando || enMarcha);

  // Se actualiza solo: cada 15 s mientras el robot trabaja, cada minuto si no.
  useEffect(() => {
    if (!datos) return undefined;
    const t = setInterval(cargar, hayMovimiento ? 15000 : 60000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hayMovimiento, periodo, Boolean(datos)]);

  const cuentas = useMemo(() => {
    const c = { todas: filas.length };
    filas.forEach((e) => {
      c[e.ahora.grupo] = (c[e.ahora.grupo] || 0) + 1;
    });
    return c;
  }, [filas]);

  const visibles = useMemo(() => {
    const q = busqueda.trim().toLowerCase();
    return filas.filter(
      (e) => (filtro === "todas" || e.ahora.grupo === filtro) && (!q || `${e.razon_social} ${e.ruc}`.toLowerCase().includes(q)),
    );
  }, [filas, busqueda, filtro]);

  const totales = useMemo(() => {
    const t = { conComprobantes: 0, total: 0, listos: 0, porBajar: 0, sinSustento: 0, validadas: 0 };
    filas.forEach((e) => {
      if (e.clave_validada) t.validadas += 1;
      if (e.total) t.conComprobantes += 1;
      t.total += e.total;
      t.listos += e.listos;
      t.porBajar += e.por_bajar;
      t.sinSustento += e.sin_sustento || 0;
    });
    return t;
  }, [filas]);

  const cifras = [
    ["Empresas con comprobantes", totales.conComprobantes, "text-ink", `de ${filas.length} empresas`],
    ["Comprobantes del mes", totales.total, "text-ink", "facturas, boletas, notas y liquidaciones"],
    ["Completos", totales.listos, "text-emerald-700", "con PDF, XML y CDR traídos"],
    ["Por traer", totales.porBajar, "text-amber-700", hayMovimiento ? "se están trayendo ahora" : "se traen cada madrugada"],
    ["Sin sustento", totales.sinSustento, "text-amber-700", "SUNAT no los entrega: adjuntar PDF"],
  ];

  const indice = meses.indexOf(periodo);
  const mesAnterior = meses[indice + 1];
  const mesSiguiente = meses[indice - 1];

  return (
    <div className="flex min-h-screen bg-surface">
      <Sidebar />
      <main className="min-w-0 flex-1 px-8 pb-8 pt-24 xl:px-12">
        <div className="max-w-3xl">
          <h1 className="font-heading text-3xl font-bold tracking-tight text-ink">Comprobantes de pago</h1>
          <p className="mt-1 text-sm text-slate-600">
            Las facturas, boletas, notas y liquidaciones de compra de cada empresa con la Liquidación en vivo activada, con su PDF,
            XML y CDR traídos de SUNAT. La lista se actualiza sola y muestra con qué empresa está trabajando el robot.
          </p>
        </div>

        {/* Barra fija: el mes y lo que hace el robot se siguen viendo al bajar por la lista. */}
        <div className="sticky top-16 z-20 -mx-8 mt-5 border-b border-slate-200 bg-surface/95 px-8 py-3 backdrop-blur xl:-mx-12 xl:px-12">
          <div className="flex flex-wrap items-center gap-3">
            <div className="flex items-center gap-1">
              <button
                onClick={() => mesAnterior && setPeriodo(mesAnterior)}
                disabled={!mesAnterior}
                className="rounded-lg p-2 text-slate-500 hover:bg-white hover:text-accent disabled:opacity-30"
                aria-label="Mes anterior"
              >
                <ChevronLeft size={18} />
              </button>
              <select value={periodo} onChange={(e) => setPeriodo(e.target.value)} className={`${SELECT} min-w-[170px]`} aria-label="Mes">
                {meses.map((p) => (
                  <option key={p} value={p}>{mayuscula(textoPeriodo(p))}</option>
                ))}
              </select>
              <button
                onClick={() => mesSiguiente && setPeriodo(mesSiguiente)}
                disabled={!mesSiguiente}
                className="rounded-lg p-2 text-slate-500 hover:bg-white hover:text-accent disabled:opacity-30"
                aria-label="Mes siguiente"
              >
                <ChevronRight size={18} />
              </button>
            </div>

            {datos &&
              (enMarcha ? (
                <span className="inline-flex max-w-md items-center gap-2 truncate rounded-full bg-accent-light px-3 py-1.5 text-xs font-semibold text-accent">
                  <Loader2 size={13} className="shrink-0 animate-spin" />
                  <span className="truncate">Trayendo de SUNAT ahora: {enMarcha.razon_social}</span>
                </span>
              ) : datos.preparando ? (
                <span className="inline-flex items-center gap-2 rounded-full bg-accent-light px-3 py-1.5 text-xs font-semibold text-accent">
                  <Loader2 size={13} className="animate-spin" />
                  Preparando la lista para traer de SUNAT
                </span>
              ) : datos.bajando ? (
                <span className="inline-flex items-center gap-2 rounded-full bg-accent-light px-3 py-1.5 text-xs font-semibold text-accent">
                  <Loader2 size={13} className="animate-spin" />
                  Trayendo de SUNAT
                </span>
              ) : (
                <span className="inline-flex items-center gap-2 rounded-full bg-white px-3 py-1.5 text-xs font-semibold text-slate-500 ring-1 ring-slate-200">
                  <Moon size={13} />
                  Robot en reposo · trae lo nuevo cada madrugada
                </span>
              ))}
            {actualizado && <span className="text-[11px] text-slate-400">Actualizado {horaCorta(actualizado)}</span>}

            <div className="ml-auto flex flex-wrap items-center gap-2">
              <label className="relative">
                <Search size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
                <input
                  value={busqueda}
                  onChange={(e) => setBusqueda(e.target.value)}
                  placeholder="Buscar empresa o RUC"
                  className="w-60 rounded-lg border border-slate-200 bg-white py-2 pl-9 pr-3 text-sm"
                />
              </label>
              <button onClick={() => setMasiva(true)} disabled={!totales.validadas} className={BOTON} title="Guardar en la PC lo ya traído de todas las empresas">
                <Download size={15} strokeWidth={1.75} />
                Descargar ZIP
              </button>
              <button onClick={() => setTraer(true)} disabled={!totales.validadas} className={PRIMARIO} title="Pedir a SUNAT lo que falta de todas las empresas">
                <CloudDownload size={15} strokeWidth={1.75} />
                Traer de SUNAT
              </button>
            </div>
          </div>
        </div>

        {error && <div className="mt-6 rounded-lg border border-red-100 bg-red-50 px-3 py-2.5 text-sm text-red-600">{error}</div>}
        {!datos && !error && <p className="mt-8 text-sm text-slate-500">Cargando...</p>}

        {datos && (
          <>
            <div className="mt-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
              {cifras.map(([titulo, valor, tono, nota]) => (
                <div key={titulo} className="rounded-xl border border-slate-200 bg-white px-4 py-3">
                  <div className="text-xs font-semibold text-slate-500">{titulo}</div>
                  <div className={`mt-0.5 font-heading text-2xl font-bold tabular-nums ${tono}`}>{CANTIDAD.format(valor)}</div>
                  <div className="text-xs text-slate-500">{nota}</div>
                </div>
              ))}
            </div>

            <div className="mt-6 flex flex-wrap items-center gap-2">
              <h2 className="mr-2 font-heading text-lg font-bold text-ink">
                {mayuscula(textoPeriodo(periodo))} · {visibles.length} {visibles.length === 1 ? "empresa" : "empresas"}
              </h2>
              {FILTROS.filter((f) => f.id === "todas" || cuentas[f.id]).map((f) => (
                <button
                  key={f.id}
                  onClick={() => setFiltro(f.id)}
                  className={`rounded-full px-3 py-1 text-xs font-semibold transition-colors ${
                    filtro === f.id ? "bg-accent text-white" : "bg-white text-slate-600 ring-1 ring-slate-200 hover:text-accent"
                  }`}
                >
                  {f.texto} · {cuentas[f.id] || 0}
                </button>
              ))}
            </div>

            <div className="mt-3 overflow-x-auto rounded-xl border border-slate-200 bg-white">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-slate-200 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
                    <th className="px-4 py-3">Empresa</th>
                    <th className="px-4 py-3">Ahora</th>
                    <th className="px-4 py-3">Avance del mes</th>
                    <th className="px-4 py-3 text-right">Por traer</th>
                    <th className="px-4 py-3 text-right">Sin sustento</th>
                    <th className="px-4 py-3">Otros</th>
                    <th className="px-4 py-3" />
                  </tr>
                </thead>
                <tbody>
                  {visibles.map((e) => {
                    const { Icono } = e.ahora;
                    const base = Math.max(1, e.total - e.a_pedido - e.sin_sunat - (e.anulados || 0));
                    const pct = e.total ? Math.min(100, Math.round((100 * e.listos) / base)) : 0;
                    const trabajando = e.ahora.grupo === "trabajando";
                    return (
                      <tr
                        key={e.empresa_id}
                        onClick={() => router.push(`/empresas/${e.empresa_id}/comprobantes?periodo=${periodo}`)}
                        className={`cursor-pointer border-b border-slate-100 last:border-0 hover:bg-slate-50 ${
                          trabajando ? "bg-accent-light/40" : ""
                        }`}
                      >
                        <td className={`px-4 py-2.5 ${trabajando ? "border-l-4 border-accent" : "border-l-4 border-transparent"}`}>
                          <div className={`font-semibold ${e.clave_validada ? "text-ink" : "text-slate-500"}`}>{e.razon_social}</div>
                          <div className="text-xs text-slate-500">RUC {e.ruc}</div>
                        </td>
                        <td className="px-4 py-2.5">
                          <span className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-1 text-xs font-semibold ${e.ahora.tono}`}>
                            <Icono size={12} strokeWidth={2} className={e.ahora.gira ? "animate-spin" : ""} />
                            {e.ahora.texto}
                          </span>
                        </td>
                        {!e.clave_validada || !e.total ? (
                          <td colSpan={4} className="px-4 py-2.5 text-xs text-slate-500">
                            {!e.clave_validada
                              ? "Sin la Clave SOL validada no se muestran sus comprobantes."
                              : "Todavía sin comprobantes de este mes: se preparan al abrir la empresa o en la descarga de la madrugada."}
                          </td>
                        ) : (
                          <>
                            <td className="px-4 py-2.5">
                              <div className="flex items-center gap-2">
                                <div className={`h-1.5 w-28 overflow-hidden rounded-full bg-slate-100 ${trabajando ? "animate-pulse" : ""}`}>
                                  <div className="h-full rounded-full bg-emerald-500 transition-all duration-500" style={{ width: `${pct}%` }} />
                                </div>
                                <span className="whitespace-nowrap text-xs tabular-nums text-slate-600">
                                  {CANTIDAD.format(e.listos)} de {CANTIDAD.format(e.total)}
                                </span>
                              </div>
                            </td>
                            <td className={`px-4 py-2.5 text-right tabular-nums ${e.por_bajar ? "font-semibold text-amber-700" : "text-slate-400"}`}>
                              {CANTIDAD.format(e.por_bajar)}
                            </td>
                            <td className={`px-4 py-2.5 text-right tabular-nums ${e.sin_sustento ? "font-semibold text-amber-700" : "text-slate-400"}`}>
                              {CANTIDAD.format(e.sin_sustento)}
                            </td>
                            <td className="px-4 py-2.5 text-xs text-slate-500">
                              {[
                                e.a_pedido && `${CANTIDAD.format(e.a_pedido)} boletas a pedido`,
                                e.sin_sunat && `${CANTIDAD.format(e.sin_sunat)} no están en SUNAT`,
                                e.anulados && `${CANTIDAD.format(e.anulados)} de baja o anulados`,
                              ]
                                .filter(Boolean)
                                .join(" · ") || "—"}
                            </td>
                          </>
                        )}
                        <td className="px-4 py-2.5 text-right">
                          <ChevronRight size={16} className="inline text-slate-400" />
                        </td>
                      </tr>
                    );
                  })}
                  {!visibles.length && (
                    <tr>
                      <td colSpan={7} className="px-4 py-6 text-center text-sm text-slate-500">
                        {filas.length
                          ? "Ninguna empresa en ese filtro."
                          : "No hay empresas para mostrar. Solo aparecen las que tienen la Liquidación en vivo activada (Cumplimiento)."}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
            <p className="mt-2 text-xs text-slate-500">
              Cada estudio ve los comprobantes de una empresa cuando su propia Clave SOL entra bien a SUNAT. Cada madrugada el robot
              trae lo nuevo de los últimos 2 meses; para meses anteriores usa “Traer de SUNAT”.{" "}
              <Link href="/empresas" className="font-semibold text-accent hover:underline">Ir a Empresas</Link>
            </p>
          </>
        )}

        {traer && (
          <VentanaTraer periodo={periodo} meses={meses} empresas={totales.validadas} onCerrar={() => setTraer(false)} onPedido={cargar} />
        )}
        {masiva && (
          <VentanaDescarga masivo empresas={totales.validadas} periodo={periodo} onCerrar={() => setMasiva(false)} />
        )}
      </main>
    </div>
  );
}
