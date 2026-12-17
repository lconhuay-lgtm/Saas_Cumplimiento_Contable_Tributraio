"use client";
import { Suspense, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { AlertOctagon, AlertTriangle, Ban, BookOpen, Loader2, LogIn, Search } from "lucide-react";
import Sidebar from "../../components/Sidebar";
import FiltroDigitoRuc, { coincideDigitoRuc } from "../cumplimiento/FiltroDigitoRuc";
import { api, getToken } from "../../lib/api";
import { abrirIngresoDirecto } from "../../lib/ingresoSunat";
import { CANTIDAD, SELECT } from "../../lib/comprobantes";
import { textoPeriodo } from "../../lib/liquidacion";
import { LECTURA, MESES_CORTOS, PRESENTACION, compacto, fechaHora, mesActual, mesesDelAnio, peorPresentacion, soles } from "../../lib/sire";

// Modulo SIRE (PLAN_MODULO_SIRE.md, fase A): el registro de ventas y compras de
// cada empresa, mes por mes del año, con su estado de presentación. Solo muestra
// lo ya leído con la API del SIRE; clic en un mes abre el registro de la empresa.
// Backend: GET /sire/panel.

const VISTAS = [
  { id: "ventas", texto: "Ventas", libros: ["rvie"], libro: "RVIE", ayuda: "base imponible de ventas (sin IGV)" },
  { id: "compras", texto: "Compras", libros: ["rce"], libro: "RCE", ayuda: "base imponible de compras (sin IGV)" },
  { id: "igv", texto: "IGV del mes", libros: ["rvie", "rce"], libro: "RVIE", ayuda: "IGV de ventas menos IGV de compras" },
];

const FILTROS = [
  { id: "todas", texto: "Todas" },
  { id: "con_datos", texto: "Leyendo el SIRE" },
  { id: "incompletas", texto: "Año incompleto" },
  { id: "vencidos", texto: "Con meses vencidos" },
  { id: "hallazgos", texto: "Con hallazgos" },
  { id: "sin_lectura", texto: "Sin credenciales" },
  { id: "sugerir", texto: "SUNAT no las lista en el SIRE" },
  { id: "sin_sire", texto: "No llevan SIRE" },
];

/** La cifra de un mes segun la vista: null si no hay registro de ese mes. */
function cifra(mes, vista) {
  if (!mes) return null;
  if (vista === "ventas") return mes.rvie ? mes.rvie.base : null;
  if (vista === "compras") return mes.rce ? mes.rce.base : null;
  if (!mes.rvie && !mes.rce) return null;
  return (mes.rvie?.igv || 0) - (mes.rce?.igv || 0);
}

function detalleMes(mes, periodo) {
  const partes = [textoPeriodo(periodo)];
  if (mes?.rvie) partes.push(`Ventas: base ${soles(mes.rvie.base)} · IGV ${soles(mes.rvie.igv)} · ${mes.rvie.cantidad} comprobantes`);
  if (mes?.rce) partes.push(`Compras: base ${soles(mes.rce.base)} · IGV ${soles(mes.rce.igv)} · ${mes.rce.cantidad} comprobantes`);
  if (!mes?.rvie && !mes?.rce) partes.push("Sin registros leídos");
  const p = mes?.presentacion;
  if (p) {
    partes.push(`Ventas: ${PRESENTACION[p.rvie]?.texto || "—"} · Compras: ${PRESENTACION[p.rce]?.texto || "—"}`);
    if (p.vence_el) partes.push(`Vence: ${p.vence_el.slice(8, 10)}/${p.vence_el.slice(5, 7)}/${p.vence_el.slice(0, 4)}`);
  }
  return partes.join("\n");
}

function tieneDatos(e) {
  return Object.values(e.meses).some((m) => m.rvie || m.rce);
}

function mesesVencidos(e) {
  return Object.values(e.meses).filter((m) => m.presentacion && (m.presentacion.rvie === "vencido" || m.presentacion.rce === "vencido")).length;
}

// Si el SIRE de la empresa se lee (con credenciales que funcionan) o no; sin credenciales
// igual se ve su estado de presentacion, que se lee con la Clave SOL.
function grupo(e) {
  return e.lectura === "lee" || tieneDatos(e) ? "con_datos" : "sin_lectura";
}

/** Se lee, pero todavia faltan meses del año: los completa la lectura de cada tarde o "Leer ahora". */
function incompleta(e) {
  return grupo(e) === "con_datos" && e.meses_leidos < e.meses_esperados;
}

function filtrar(e, filtro) {
  if (filtro === "todas") return true;
  if (filtro === "vencidos") return mesesVencidos(e) > 0;
  if (filtro === "incompletas") return incompleta(e);
  if (filtro === "hallazgos") return (e.hallazgos?.abiertos || 0) > 0;
  if (filtro === "sugerir") return !!e.sugerir_sin_sire;
  return grupo(e) === filtro;
}

export default function PanelSirePage() {
  return (
    <Suspense fallback={null}>
      <PanelSire />
    </Suspense>
  );
}

function PanelSire() {
  const router = useRouter();
  const buscados = useSearchParams();
  const [anio, setAnio] = useState(Number(buscados.get("anio")) || null);
  const [datos, setDatos] = useState(null);
  const [error, setError] = useState("");
  const [vista, setVista] = useState("ventas");
  const [busqueda, setBusqueda] = useState("");
  const [responsable, setResponsable] = useState("");
  const [digitos, setDigitos] = useState([]);
  const [filtro, setFiltro] = useState("todas");
  const [entrando, setEntrando] = useState(null); // `${empresa_id}:${destino}`

  useEffect(() => {
    if (!getToken()) {
      router.replace("/login");
      return;
    }
    setDatos(null);
    setError("");
    api
      .panelSire(anio)
      .then((d) => {
        setDatos(d);
        if (!anio) setAnio(d.anio);
      })
      .catch((err) => setError(err.message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [anio]);

  const meses = useMemo(() => (datos ? mesesDelAnio(datos.anio) : []), [datos]);
  const actual = mesActual();
  const config = VISTAS.find((v) => v.id === vista);

  const filtradas = useMemo(() => {
    const q = busqueda.trim().toLowerCase();
    return (datos?.empresas || []).filter(
      (e) =>
        coincideDigitoRuc(e.ruc, digitos) &&
        (!responsable || (responsable === "-" ? !e.responsable_id : e.responsable_id === responsable)) &&
        (!q || `${e.razon_social} ${e.ruc}`.toLowerCase().includes(q)),
    );
  }, [datos, busqueda, responsable, digitos]);
  // Las que el estudio marco como que no llevan SIRE no cuentan en nada: solo se ven con su filtro.
  const base = useMemo(() => filtradas.filter((e) => !e.sin_sire), [filtradas]);
  const sinSire = useMemo(() => filtradas.filter((e) => e.sin_sire), [filtradas]);

  const cuentas = useMemo(() => {
    const c = { todas: base.length, con_datos: 0, incompletas: 0, vencidos: 0, hallazgos: 0, sin_lectura: 0, sugerir: 0, sin_sire: sinSire.length };
    base.forEach((e) => {
      c[grupo(e)] += 1;
      if (incompleta(e)) c.incompletas += 1;
      if (mesesVencidos(e)) c.vencidos += 1;
      if (e.hallazgos?.abiertos) c.hallazgos += 1;
      if (e.sugerir_sin_sire) c.sugerir += 1;
    });
    return c;
  }, [base, sinSire]);

  const visibles = useMemo(
    () => (filtro === "sin_sire" ? sinSire : base.filter((e) => filtrar(e, filtro))),
    [base, sinSire, filtro],
  );

  const totales = useMemo(() => {
    const t = { ventas: 0, compras: 0, igv: 0, vencidos: 0, hallazgos: 0, riesgo: 0 };
    base.forEach((e) => {
      Object.values(e.meses).forEach((m) => {
        t.ventas += m.rvie?.base || 0;
        t.compras += m.rce?.base || 0;
        t.igv += (m.rvie?.igv || 0) - (m.rce?.igv || 0);
      });
      t.vencidos += mesesVencidos(e);
      t.hallazgos += e.hallazgos?.abiertos || 0;
      t.riesgo += e.hallazgos?.monto || 0;
    });
    return t;
  }, [base]);

  // A pedido: entrar a SUNAT SOL o a Declaraciones y Pagos sin pasar por Empresas.
  async function entrarA(e, destino) {
    setEntrando(`${e.empresa_id}:${destino}`);
    try {
      await abrirIngresoDirecto(e.empresa_id, destino);
    } catch (err) {
      alert(err.message); // como en Empresas: el aviso no reemplaza la tabla
    } finally {
      setEntrando(null);
    }
  }

  function abrir(e, periodo) {
    const destino = periodo || datos.ultimo_periodo || `${datos.anio}-01`;
    router.push(`/sire/${e.empresa_id}?periodo=${destino}&libro=${config.libro}`);
  }

  return (
    <div className="flex min-h-screen bg-surface">
      <Sidebar />
      <main className="min-w-0 flex-1 px-8 pb-8 pt-24 xl:px-12">
        <div className="max-w-3xl">
          <h1 className="font-heading text-3xl font-bold tracking-tight text-ink">SIRE</h1>
          <p className="mt-1 text-sm text-slate-600">
            El Registro de Ventas (RVIE) y de Compras (RCE) de cada empresa, mes por mes, tal como está en el SIRE: lo registrado
            por la empresa si el mes está presentado y, si no, la propuesta de SUNAT. Clic en un mes para ver el registro con sus PDF.
          </p>
        </div>

        <div className="sticky top-16 z-20 -mx-8 mt-5 border-b border-slate-200 bg-surface/95 px-8 py-3 backdrop-blur xl:-mx-12 xl:px-12">
          <div className="flex flex-wrap items-center gap-3">
            <select value={anio || ""} onChange={(e) => setAnio(Number(e.target.value))} className={SELECT} aria-label="Año">
              {(datos?.anios || (anio ? [anio] : [])).map((a) => (
                <option key={a} value={a}>{a}</option>
              ))}
            </select>
            <div className="inline-flex rounded-lg bg-white p-0.5 ring-1 ring-slate-200" role="tablist" aria-label="Qué cifra mostrar">
              {VISTAS.map((v) => (
                <button
                  key={v.id}
                  role="tab"
                  aria-selected={vista === v.id}
                  onClick={() => setVista(v.id)}
                  className={`rounded-md px-3 py-1.5 text-sm font-semibold transition-colors ${
                    vista === v.id ? "bg-accent text-white" : "text-slate-600 hover:text-accent"
                  }`}
                >
                  {v.texto}
                </button>
              ))}
            </div>
            <div className="ml-auto flex flex-wrap items-center gap-2">
              {datos?.responsables?.length > 1 && (
                <select value={responsable} onChange={(e) => setResponsable(e.target.value)} className={SELECT} aria-label="Responsable">
                  <option value="">Todos los responsables</option>
                  {datos.responsables.map((r) => (
                    <option key={r.id} value={r.id}>{r.nombre}</option>
                  ))}
                  <option value="-">Sin responsable</option>
                </select>
              )}
              <label className="relative">
                <Search size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
                <input
                  value={busqueda}
                  onChange={(e) => setBusqueda(e.target.value)}
                  placeholder="Buscar empresa o RUC"
                  className="w-60 rounded-lg border border-slate-200 bg-white py-2 pl-9 pr-3 text-sm"
                />
              </label>
            </div>
          </div>
          <div className="mt-2">
            <FiltroDigitoRuc digitos={digitos} onCambio={setDigitos} />
          </div>
        </div>

        {error && <div className="mt-6 rounded-lg border border-red-100 bg-red-50 px-3 py-2.5 text-sm text-red-600">{error}</div>}
        {!datos && !error && <p className="mt-8 text-sm text-slate-500">Cargando...</p>}

        {datos && (
          <>
            <div className="mt-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
              {[
                ["Leyendo el SIRE", `${CANTIDAD.format(cuentas.con_datos)} de ${CANTIDAD.format(base.length)}`, "text-ink",
                  cuentas.sin_lectura ? `${CANTIDAD.format(cuentas.sin_lectura)} sin credenciales de la API` : "todas con credenciales"],
                [`Ventas ${datos.anio}`, soles(totales.ventas), "text-ink", "base imponible, todas las empresas"],
                [`Compras ${datos.anio}`, soles(totales.compras), "text-ink", "base imponible, todas las empresas"],
                ["Meses vencidos sin presentar", CANTIDAD.format(totales.vencidos), totales.vencidos ? "text-red-700" : "text-ink", "ventas o compras, según SUNAT"],
                ["Hallazgos por revisar", CANTIDAD.format(totales.hallazgos), totales.hallazgos ? "text-amber-700" : "text-ink",
                  totales.riesgo ? `S/ ${soles(totales.riesgo)} en riesgo` : "lo que SUNAT puede observar"],
              ].map(([titulo, valor, tono, nota]) => (
                <div key={titulo} className="rounded-xl border border-slate-200 bg-white px-4 py-3">
                  <div className="text-xs font-semibold text-slate-500">{titulo}</div>
                  <div className={`mt-0.5 font-heading text-2xl font-bold tabular-nums ${tono}`}>{valor}</div>
                  <div className="text-xs text-slate-500">{nota}</div>
                </div>
              ))}
            </div>

            {cuentas.sin_lectura > 0 && (
              <div className="mt-4 flex flex-wrap items-center gap-3 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
                <AlertTriangle size={16} className="shrink-0" />
                <span className="min-w-0 flex-1">
                  {cuentas.sin_lectura === 1 ? "1 empresa no tiene" : `${CANTIDAD.format(cuentas.sin_lectura)} empresas no tienen`} credenciales de la
                  API del SIRE que funcionen: de ellas solo se ve el estado de presentación. El responsable de cada una las carga desde su
                  pantalla de SIRE; si alguna no lleva SIRE (Nuevo RUS, por ejemplo), la marca ahí mismo y sale de esta lista.
                </span>
                <Link href="/liquidacion/guia" target="_blank" className="inline-flex items-center gap-1 font-semibold text-amber-900 underline">
                  <BookOpen size={14} /> Guía para generarlas (imprimible)
                </Link>
                <button onClick={() => setFiltro("sin_lectura")} className="font-semibold underline">Ver cuáles</button>
              </div>
            )}

            <div className="mt-6 flex flex-wrap items-center gap-2">
              <h2 className="mr-2 font-heading text-lg font-bold text-ink">
                {datos.anio} · {visibles.length} {visibles.length === 1 ? "empresa" : "empresas"}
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
              <span className="ml-auto flex flex-wrap items-center gap-3 text-xs text-slate-500">
                <span>Cifras: {config.ayuda}</span>
                {Object.entries(PRESENTACION).map(([id, p]) => (
                  <span key={id} className="inline-flex items-center gap-1">
                    <span className={`h-2 w-2 rounded-full ${p.punto}`} />
                    {p.texto}
                  </span>
                ))}
              </span>
            </div>

            <div className="mt-3 overflow-x-auto rounded-xl border border-slate-200 bg-white">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-slate-200 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
                    <th className="sticky left-0 z-10 min-w-[220px] max-w-[260px] bg-white px-4 py-3">Empresa</th>
                    {meses.map((p, i) => (
                      <th key={p} className={`px-1.5 py-3 text-right ${p === actual ? "text-accent" : ""}`}>{MESES_CORTOS[i]}</th>
                    ))}
                    <th className="px-3 py-3 text-right">Año</th>
                  </tr>
                </thead>
                <tbody>
                  {visibles.map((e) => {
                    const sinLectura = grupo(e) === "sin_lectura";
                    const estilo = LECTURA[e.lectura] || LECTURA.sin_api;
                    const totalAnio = meses.reduce((s, p) => s + (cifra(e.meses[p], vista) || 0), 0);
                    return (
                      <tr key={e.empresa_id} className="group border-b border-slate-100 last:border-0 hover:bg-slate-50">
                        <td className="sticky left-0 z-10 max-w-[260px] bg-white px-4 py-2.5 group-hover:bg-slate-50">
                          <button onClick={() => abrir(e)} className="text-left">
                            <div className={`font-semibold hover:text-accent ${sinLectura ? "text-slate-500" : "text-ink"}`}>{e.razon_social}</div>
                            <div className="text-xs text-slate-500">
                              RUC {e.ruc}
                              {e.responsable_nombre ? ` · ${e.responsable_nombre}` : " · sin responsable"}
                            </div>
                          </button>
                          <div className="mt-0.5 flex gap-1">
                            {[
                              ["sunat", "SOL", "Ir a SUNAT SOL ya logueado", "bg-emerald-50 text-emerald-700 hover:bg-emerald-100"],
                              ["declaraciones", "Declaraciones", "Ir a Mis Declaraciones y Pagos ya logueado", "bg-sky-50 text-sky-700 hover:bg-sky-100"],
                            ].map(([destino, texto, ayuda, tono]) => (
                              <button
                                key={destino}
                                onClick={() => entrarA(e, destino)}
                                disabled={!!entrando}
                                title={ayuda}
                                className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] font-bold transition-colors disabled:opacity-60 ${tono}`}
                              >
                                {entrando === `${e.empresa_id}:${destino}` ? <Loader2 size={10} className="animate-spin" /> : <LogIn size={10} />}
                                {texto}
                              </button>
                            ))}
                          </div>
                          {e.en_curso ? (
                            <div className="mt-0.5 inline-flex items-center gap-1 rounded-full bg-accent-light px-2 py-0.5 text-[11px] font-semibold text-accent">
                              <Loader2 size={11} className="animate-spin" /> Leyendo ahora
                            </div>
                          ) : (
                            !sinLectura && (
                              <div className="text-[11px] text-slate-400">
                                {e.ultima_lectura ? `Leído ${fechaHora(e.ultima_lectura)}` : "Todavía sin leer"}
                                {e.meses_esperados > 0 && (
                                  <span className={e.meses_leidos < e.meses_esperados ? "text-amber-600" : ""}>
                                    {" "}· {e.meses_leidos} de {e.meses_esperados} meses
                                  </span>
                                )}
                              </div>
                            )
                          )}
                          {e.sin_sire ? (
                            <div
                              className="mt-0.5 inline-flex items-center gap-1 rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-600"
                              title={`${e.sin_sire.motivo}${e.sin_sire.por ? ` · marcó ${e.sin_sire.por}` : ""}`}
                            >
                              <Ban size={11} /> No lleva SIRE: {e.sin_sire.motivo}
                            </div>
                          ) : e.sugerir_sin_sire ? (
                            <div
                              className="mr-1 mt-0.5 inline-flex items-center gap-1 rounded-full bg-sky-50 px-2 py-0.5 text-[11px] font-semibold text-sky-700"
                              title="El robot de Cumplimiento › SIRE consultó con la clave SOL y SUNAT no le lista ningún periodo. Ábrela para marcar que no lleva SIRE."
                            >
                              SUNAT no la lista en el SIRE
                            </div>
                          ) : null}
                          {!e.sin_sire && e.lectura !== "lee" && (
                            <div
                              className={`mt-0.5 inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold ${estilo.chip}`}
                              title={[estilo.ayuda, e.lectura_detalle].filter(Boolean).join(" ")}
                            >
                              {e.lectura === "api_error" && <AlertTriangle size={11} />}
                              {estilo.texto}
                            </div>
                          )}
                          {e.hallazgos?.abiertos > 0 && (
                            <button
                              onClick={() => router.push(`/sire/${e.empresa_id}?vista=hallazgos`)}
                              title={`${e.hallazgos.abiertos} hallazgos por revisar${e.hallazgos.monto ? `, S/ ${soles(e.hallazgos.monto)} en riesgo` : ""}`}
                              className={`ml-1 mt-0.5 inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                                e.hallazgos.altas ? "bg-red-50 text-red-700 ring-1 ring-red-200" : "bg-amber-50 text-amber-800 ring-1 ring-amber-200"
                              }`}
                            >
                              {e.hallazgos.altas ? <AlertOctagon size={11} /> : <AlertTriangle size={11} />}
                              {e.hallazgos.abiertos} {e.hallazgos.abiertos === 1 ? "hallazgo" : "hallazgos"}
                              {e.hallazgos.monto ? ` · ${compacto(e.hallazgos.monto)}` : ""}
                            </button>
                          )}
                        </td>
                          <>
                            {meses.map((p) => {
                              const mes = e.meses[p];
                              const valor = cifra(mes, vista);
                              const estado = peorPresentacion(mes?.presentacion, config.libros);
                              const futuro = p > actual;
                              return (
                                <td key={p} className="px-0.5 py-1.5 text-right">
                                  {futuro ? null : (
                                    <button
                                      onClick={() => abrir(e, p)}
                                      title={detalleMes(mes, p)}
                                      className={`flex w-full items-center justify-end gap-1 rounded-md px-1 py-1 tabular-nums transition-colors hover:bg-accent-light ${
                                        valor === null ? "text-slate-300" : valor < 0 ? "text-red-700" : "text-ink"
                                      }`}
                                    >
                                      <span className="whitespace-nowrap text-xs">{valor === null ? "—" : compacto(valor)}</span>
                                      <span className={`h-2 w-2 shrink-0 rounded-full ${estado ? PRESENTACION[estado].punto : "bg-transparent"}`} />
                                    </button>
                                  )}
                                </td>
                              );
                            })}
                            <td className="whitespace-nowrap px-3 py-2.5 text-right text-xs font-semibold tabular-nums text-ink" title={soles(totalAnio)}>
                              {sinLectura ? <span className="text-slate-300">—</span> : compacto(totalAnio)}
                            </td>
                          </>
                      </tr>
                    );
                  })}
                  {!visibles.length && (
                    <tr>
                      <td colSpan={14} className="px-4 py-6 text-center text-sm text-slate-500">
                        {filtradas.length ? "Ninguna empresa en ese filtro." : "No hay empresas para mostrar."}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
            <p className="mt-2 text-xs text-slate-500">
              El SIRE se lee con las credenciales de la API de cada empresa: lo reciente cada día y los meses que faltan del año, de a
              pocos, cada tarde. Pasa el mouse por un mes para ver el detalle; el estado de presentación (el punto) sale de Cumplimiento ›
              SIRE y se ve aunque la empresa no tenga credenciales.
            </p>
          </>
        )}
      </main>
    </div>
  );
}
