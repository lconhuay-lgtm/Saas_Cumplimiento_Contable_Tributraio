"use client";
import { Suspense, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { AlertTriangle, ArrowLeft, Download, FileSpreadsheet, Loader2, LogIn, Search, X } from "lucide-react";
import Sidebar from "../../../components/Sidebar";
import { ChipsArchivos, TIPOS, VisorPdf, dia } from "../../../components/ArchivosComprobante";
import { api, getToken } from "../../../lib/api";
import { abrirIngresoDirecto } from "../../../lib/ingresoSunat";
import { BOTON, CANTIDAD, SELECT, guardarComo, mayuscula } from "../../../lib/comprobantes";
import { textoPeriodo } from "../../../lib/liquidacion";
import { ConectarSire, LecturaSire, SinSire } from "./Conexion";
import Hallazgos from "./Hallazgos";
import EnDolares from "../../../components/EnDolares";

// Situacion de hoy de la contraparte en los padrones de SUNAT (fase E): no habido, de baja, SSCO, agentes.
const TONO_PADRON = {
  rojo: "bg-red-50 text-red-700 ring-red-200",
  ambar: "bg-amber-50 text-amber-800 ring-amber-200",
  gris: "bg-slate-50 text-slate-600 ring-slate-200",
};

function ChipsPadron({ chips }) {
  if (!chips?.length) return null;
  return (
    <div className="mt-1 flex flex-wrap gap-1">
      {chips.map((c) => (
        <span key={c.texto} className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ring-1 ${TONO_PADRON[c.tono] || TONO_PADRON.gris}`}>
          {c.texto}
        </span>
      ))}
    </div>
  );
}
import Versiones from "./Versiones";
import {
  COLOR_COMPRAS, COLOR_VENTAS, LECTURA, MESES_CORTOS, ORIGEN, PRESENTACION, compacto, fechaHora, mesActual, soles,
} from "../../../lib/sire";

// Modulo SIRE de una empresa (PLAN_MODULO_SIRE.md, fase A): el registro de un mes
// con el PDF / XML / CDR de cada comprobante (modulo Comprobantes), la busqueda en
// todo el año, el Excel y el resumen anual. Fase B (./Conexion.js): conectar la API
// del SIRE si no se lee, y si se lee, los meses del año leidos y "Leer ahora". Fase C
// (./Hallazgos.js): lo que SUNAT puede observar en el registro y su revision. Fase D
// (./Versiones.js): la propuesta de SUNAT contra lo registrado y los cambios despues de presentar.
// Backend: /sire/empresas/{id}/...

const LIBROS = [
  { id: "RVIE", texto: "Ventas (RVIE)", clave: "rvie" },
  { id: "RCE", texto: "Compras (RCE)", clave: "rce" },
];
const MAX_FILAS = 500;

function serieNumero(f) {
  return `${f.serie || "-"}-${f.numero || ""}`;
}

function tieneRegistro(mes, libro) {
  return Boolean(libro === "RVIE" ? mes?.ventas : mes?.compras);
}

export default function SireEmpresaPage() {
  return (
    <Suspense fallback={null}>
      <SireEmpresa />
    </Suspense>
  );
}

function SireEmpresa() {
  const { id } = useParams();
  const router = useRouter();
  const buscados = useSearchParams();
  const periodoInicial = /^\d{4}-\d{2}$/.test(buscados.get("periodo") || "") ? buscados.get("periodo") : null;
  const [anio, setAnio] = useState(periodoInicial ? Number(periodoInicial.slice(0, 4)) : null);
  const [periodo, setPeriodo] = useState(periodoInicial);
  const [libro, setLibro] = useState(buscados.get("libro") === "RCE" ? "RCE" : "RVIE");
  const [vista, setVista] = useState(["resumen", "hallazgos", "versiones"].includes(buscados.get("vista")) ? buscados.get("vista") : "registro");
  const [resumen, setResumen] = useState(null);
  const [error, setError] = useState("");
  const [aviso, setAviso] = useState("");
  const [busqueda, setBusqueda] = useState("");
  const [resultados, setResultados] = useState(null);
  const [buscando, setBuscando] = useState(false);
  const [excel, setExcel] = useState("");
  const [visor, setVisor] = useState(null); // { lista, actual }
  const [entrandoA, setEntrandoA] = useState(null); // "sunat" | "declaraciones"

  useEffect(() => {
    if (!getToken()) {
      router.replace("/login");
      return;
    }
    setResumen(null);
    setError("");
    api
      .resumenSire(id, anio)
      .then((r) => {
        setResumen(r);
        if (!anio) setAnio(r.anio);
        // Sin mes elegido (o de otro año): el ultimo mes con registros, o el mes en curso.
        setPeriodo((p) => {
          if (p && p.startsWith(`${r.anio}-`)) return p;
          const conDatos = r.meses.filter((m) => m.ventas || m.compras).map((m) => m.periodo);
          if (conDatos.length) return conDatos[conDatos.length - 1];
          return mesActual().startsWith(`${r.anio}-`) ? mesActual() : `${r.anio}-12`;
        });
      })
      .catch((err) => setError(err.message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, anio]);

  // Sin "Cargando...": despues de conectar la API o de pedir "Leer ahora".
  function recargar() {
    api.resumenSire(id, anio).then(setResumen).catch((err) => setAviso(err.message));
  }

  // Mientras se lee el SIRE, se vuelve a mirar cada 30 segundos (los meses aparecen al terminar).
  const leyendo = Boolean(resumen?.en_curso);
  useEffect(() => {
    if (!leyendo) return undefined;
    const t = setInterval(recargar, 30000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [leyendo, id, anio]);

  // La URL guarda el mes, el libro y la vista: se puede compartir o volver con el boton atras.
  useEffect(() => {
    if (!periodo) return;
    const q = new URLSearchParams({ periodo, libro });
    if (vista !== "registro") q.set("vista", vista);
    router.replace(`/sire/${id}?${q.toString()}`, { scroll: false });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [periodo, libro, vista]);

  async function buscar(e) {
    e.preventDefault();
    const q = busqueda.trim();
    if (q.length < 2) return;
    setBuscando(true);
    try {
      setResultados(await api.buscarSire(id, anio, q));
    } catch (err) {
      setAviso(err.message);
    } finally {
      setBuscando(false);
    }
  }

  async function bajarExcel(rango, libroExcel, clave) {
    setExcel(clave);
    try {
      const url = await api.excelSireUrl(id, rango, libroExcel);
      const parte = { RVIE: " ventas", RCE: " compras" }[libroExcel] || "";
      guardarComo(url, `SIRE ${resumen.ruc} ${rango.periodo || rango.anio}${parte}.xlsx`);
    } catch (err) {
      setAviso(err.message);
    } finally {
      setExcel("");
    }
  }

  // A pedido: entrar a SUNAT SOL o a Declaraciones y Pagos ya logueado sin salir del modulo
  // (el mismo ingreso directo de Empresas, lib/ingresoSunat.js).
  async function entrarA(destino) {
    setEntrandoA(destino);
    try {
      await abrirIngresoDirecto(id, destino);
    } catch (err) {
      setAviso(err.message);
    } finally {
      setEntrandoA(null);
    }
  }

  function verPdf(lista, c) {
    setVisor({ lista, actual: c });
  }

  const lectura = resumen ? LECTURA[resumen.lectura] || LECTURA.sin_api : null;

  return (
    <div className="flex min-h-screen bg-surface">
      <Sidebar />
      <main className="min-w-0 flex-1 px-8 pb-8 pt-24 xl:px-12">
        <Link href="/sire" className="inline-flex items-center gap-1 text-sm font-semibold text-slate-500 hover:text-accent">
          <ArrowLeft size={15} /> SIRE de todas las empresas
        </Link>
        {error && <div className="mt-6 rounded-lg border border-red-100 bg-red-50 px-3 py-2.5 text-sm text-red-600">{error}</div>}
        {!resumen && !error && <p className="mt-8 text-sm text-slate-500">Cargando...</p>}

        {resumen && (
          <>
            <div className="mt-3 flex flex-wrap items-start gap-4">
              <div className="min-w-0 flex-1">
                <h1 className="font-heading text-2xl font-bold tracking-tight text-ink">{resumen.razon_social}</h1>
                <div className="mt-1 flex flex-wrap items-center gap-2 text-sm text-slate-500">
                  <span>RUC {resumen.ruc}</span>
                  <span className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${lectura.chip}`}>{lectura.texto}</span>
                  {resumen.ultima_lectura && <span className="text-xs">Última lectura del SIRE: {fechaHora(resumen.ultima_lectura)}</span>}
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  onClick={() => entrarA("sunat")}
                  disabled={!!entrandoA}
                  title="Entra directo a SUNAT Operaciones en Línea (SOL), ya logueado, sin escribir nada."
                  className="flex items-center gap-1.5 rounded-lg bg-emerald-50 px-3.5 py-2 text-sm font-bold text-emerald-700 transition-colors hover:bg-emerald-100 disabled:cursor-not-allowed disabled:opacity-60"
                >
                  {entrandoA === "sunat" ? <Loader2 size={15} className="animate-spin" /> : <LogIn size={15} />}
                  {entrandoA === "sunat" ? "Entrando..." : "Ir a SUNAT SOL"}
                </button>
                <button
                  onClick={() => entrarA("declaraciones")}
                  disabled={!!entrandoA}
                  title="Entra directo a Mis Declaraciones y Pagos de SUNAT, ya logueado, sin escribir nada."
                  className="flex items-center gap-1.5 rounded-lg bg-sky-50 px-3.5 py-2 text-sm font-bold text-sky-700 transition-colors hover:bg-sky-100 disabled:cursor-not-allowed disabled:opacity-60"
                >
                  {entrandoA === "declaraciones" ? <Loader2 size={15} className="animate-spin" /> : <LogIn size={15} />}
                  {entrandoA === "declaraciones" ? "Entrando..." : "Declaraciones y Pagos"}
                </button>
                <select value={anio || ""} onChange={(e) => setAnio(Number(e.target.value))} className={SELECT} aria-label="Año">
                  {resumen.anios.map((a) => (
                    <option key={a} value={a}>{a}</option>
                  ))}
                </select>
                <button
                  onClick={() => bajarExcel({ anio: resumen.anio }, null, "anio")}
                  disabled={Boolean(excel)}
                  className={BOTON}
                  title="Ventas y compras de todo el año, una hoja por libro"
                >
                  {excel === "anio" ? <Loader2 size={15} className="animate-spin" /> : <FileSpreadsheet size={15} strokeWidth={1.75} />}
                  Excel del año
                </button>
              </div>
            </div>

            {resumen.sin_sire ? (
              <SinSire resumen={resumen} onCambio={recargar} />
            ) : resumen.lectura === "lee" ? (
              <LecturaSire resumen={resumen} onLeido={recargar} />
            ) : (
              <>
                <ConectarSire resumen={resumen} onCambio={recargar} />
                <SinSire resumen={resumen} onCambio={recargar} />
              </>
            )}

            <form onSubmit={buscar} className="mt-5 flex flex-wrap items-center gap-2">
              <label className="relative min-w-[280px] flex-1 sm:max-w-xl">
                <Search size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
                <input
                  value={busqueda}
                  onChange={(e) => setBusqueda(e.target.value)}
                  placeholder={`Buscar en ${resumen.anio}: RUC o nombre, serie-número (F001-123) o monto total`}
                  className="w-full rounded-lg border border-slate-200 bg-white py-2 pl-9 pr-3 text-sm"
                />
              </label>
              <button type="submit" disabled={buscando || busqueda.trim().length < 2} className={BOTON}>
                {buscando ? <Loader2 size={15} className="animate-spin" /> : <Search size={15} />}
                Buscar
              </button>
            </form>
            {aviso && (
              <div className="mt-3 flex items-start gap-2 rounded-lg border border-amber-100 bg-amber-50 px-3 py-2 text-sm text-amber-800">
                <AlertTriangle size={15} className="mt-0.5 shrink-0" />
                <span className="flex-1">{aviso}</span>
                <button onClick={() => setAviso("")} aria-label="Cerrar aviso"><X size={15} /></button>
              </div>
            )}

            {resultados ? (
              <Resultados
                empresaId={id}
                datos={resultados}
                onCerrar={() => setResultados(null)}
                onError={setAviso}
                onVerPdf={verPdf}
                onIrAlMes={(f) => {
                  setResultados(null);
                  setVista("registro");
                  setLibro(f.libro);
                  setPeriodo(f.periodo);
                }}
              />
            ) : (
              <>
                <div className="mt-5 flex gap-1 border-b border-slate-200" role="tablist">
                  {[
                    ["registro", "Registro del mes"],
                    ["resumen", `Resumen ${resumen.anio}`],
                    ["hallazgos", "Hallazgos", resumen.hallazgos],
                    ["versiones", "Propuesta vs registrado"],
                  ].map(([clave, texto, cuenta]) => (
                    <button
                      key={clave}
                      role="tab"
                      aria-selected={vista === clave}
                      onClick={() => setVista(clave)}
                      className={`-mb-px border-b-2 px-4 py-2 text-sm font-semibold transition-colors ${
                        vista === clave ? "border-accent text-accent" : "border-transparent text-slate-500 hover:text-ink"
                      }`}
                    >
                      {texto}
                      {cuenta?.abiertos > 0 && (
                        <span
                          className={`ml-1.5 rounded-full px-1.5 py-0.5 text-[11px] font-bold ${
                            cuenta.altas ? "bg-red-100 text-red-700" : "bg-amber-100 text-amber-800"
                          }`}
                        >
                          {cuenta.abiertos}
                        </span>
                      )}
                    </button>
                  ))}
                </div>
                {vista === "versiones" ? (
                  <Versiones empresaId={id} anio={resumen.anio} onError={setAviso} onVerHallazgos={() => setVista("hallazgos")} />
                ) : vista === "hallazgos" ? (
                  <Hallazgos
                    empresaId={id}
                    anio={resumen.anio}
                    onError={setAviso}
                    onVerPdf={verPdf}
                    onCambio={recargar}
                    onIrAlMes={(p, l) => {
                      setVista("registro");
                      setLibro(l);
                      setPeriodo(p);
                    }}
                  />
                ) : vista === "registro" && periodo ? (
                  <Registro
                    empresaId={id}
                    resumen={resumen}
                    periodo={periodo}
                    libro={libro}
                    onPeriodo={setPeriodo}
                    onLibro={setLibro}
                    onExcel={bajarExcel}
                    excel={excel}
                    onError={setAviso}
                    onVerPdf={verPdf}
                  />
                ) : (
                  <ResumenAnual
                    resumen={resumen}
                    onIrAlMes={(p, l) => {
                      setVista("registro");
                      setLibro(l);
                      setPeriodo(p);
                    }}
                  />
                )}
              </>
            )}
          </>
        )}

        {visor && (
          <VisorPdf
            empresaId={id}
            lista={visor.lista}
            actual={visor.actual}
            onCambiar={(c) => setVisor((v) => ({ ...v, actual: c }))}
            onCerrar={() => setVisor(null)}
          />
        )}
      </main>
    </div>
  );
}

/** Los 12 meses del año: cuantos comprobantes tiene el libro y como esta su presentacion. */
function SelectorMes({ resumen, periodo, libro, onPeriodo }) {
  const actual = mesActual();
  const clave = libro === "RVIE" ? "rvie" : "rce";
  return (
    <div className="mt-4 grid grid-cols-6 gap-1.5 sm:grid-cols-12">
      {resumen.meses.map((m, i) => {
        const cifras = libro === "RVIE" ? m.ventas : m.compras;
        const estado = m.presentacion?.[clave];
        const futuro = m.periodo > actual;
        const elegido = m.periodo === periodo;
        return (
          <button
            key={m.periodo}
            disabled={futuro}
            onClick={() => onPeriodo(m.periodo)}
            title={`${mayuscula(textoPeriodo(m.periodo))}: ${cifras ? `${cifras.cantidad} comprobantes` : "sin registros leídos"}${
              estado ? ` · ${PRESENTACION[estado].texto}` : ""}`}
            className={`rounded-lg px-2 py-1.5 text-left transition-colors disabled:opacity-40 ${
              elegido ? "bg-accent text-white" : "bg-white ring-1 ring-slate-200 hover:ring-accent"
            }`}
          >
            <div className="flex items-center justify-between gap-1 text-xs font-bold">
              {MESES_CORTOS[i]}
              {estado && <span className={`h-2 w-2 rounded-full ${PRESENTACION[estado].punto} ${elegido ? "ring-2 ring-white" : ""}`} />}
            </div>
            <div className={`text-[11px] tabular-nums ${elegido ? "text-white/80" : "text-slate-500"}`}>
              {cifras ? CANTIDAD.format(cifras.cantidad) : "—"}
            </div>
          </button>
        );
      })}
    </div>
  );
}

function Registro({ empresaId, resumen, periodo, libro, onPeriodo, onLibro, onExcel, excel, onError, onVerPdf }) {
  const [datos, setDatos] = useState(null);
  const [error, setError] = useState("");
  const [filtro, setFiltro] = useState("");
  const [todas, setTodas] = useState(false);

  useEffect(() => {
    let vigente = true;
    setDatos(null);
    setError("");
    setTodas(false);
    api
      .registroSire(empresaId, periodo, libro)
      .then((d) => vigente && setDatos(d))
      .catch((err) => vigente && setError(err.message));
    return () => {
      vigente = false;
    };
  }, [empresaId, periodo, libro]);

  const filas = useMemo(() => {
    const q = filtro.trim().toLowerCase();
    if (!datos) return [];
    if (!q) return datos.filas;
    return datos.filas.filter((f) =>
      `${f.doc_contraparte} ${f.nombre_contraparte} ${serieNumero(f)} ${f.total}`.toLowerCase().includes(q),
    );
  }, [datos, filtro]);
  const conPdf = useMemo(
    () => filas.map((f) => f.comprobante).filter((c) => c && c.archivos.some((a) => a.tipo === "pdf" && a.estado === "ok")),
    [filas],
  );

  const mes = resumen.meses.find((m) => m.periodo === periodo);
  const estado = mes?.presentacion?.[libro === "RVIE" ? "rvie" : "rce"];
  const t = datos?.totales;

  return (
    <div>
      <SelectorMes resumen={resumen} periodo={periodo} libro={libro} onPeriodo={onPeriodo} />

      <div className="mt-4 flex flex-wrap items-center gap-3">
        <div className="inline-flex rounded-lg bg-white p-0.5 ring-1 ring-slate-200" role="tablist" aria-label="Libro">
          {LIBROS.map((l) => (
            <button
              key={l.id}
              role="tab"
              aria-selected={libro === l.id}
              onClick={() => onLibro(l.id)}
              className={`rounded-md px-3 py-1.5 text-sm font-semibold transition-colors ${
                libro === l.id ? "bg-accent text-white" : "text-slate-600 hover:text-accent"
              }`}
            >
              {l.texto}
              <span className={`ml-1.5 text-xs ${libro === l.id ? "text-white/80" : "text-slate-400"}`}>
                {tieneRegistro(mes, l.id) ? CANTIDAD.format((l.id === "RVIE" ? mes.ventas : mes.compras).cantidad) : "—"}
              </span>
            </button>
          ))}
        </div>
        <h2 className="font-heading text-lg font-bold text-ink">{mayuscula(textoPeriodo(periodo))}</h2>
        {estado && <span className={`rounded-full px-2.5 py-1 text-xs font-semibold ${PRESENTACION[estado].chip}`}>{PRESENTACION[estado].texto}</span>}
        {datos && datos.totales.cantidad > 0 && (
          <span className="text-xs text-slate-500">
            {datos.fuente === "preliminar"
              ? "Lo registrado por la empresa (preliminar del SIRE)."
              : "Propuesta de SUNAT, con las liquidaciones de compra del Menú SOL."}
          </span>
        )}
        <div className="ml-auto flex items-center gap-2">
          <input
            value={filtro}
            onChange={(e) => setFiltro(e.target.value)}
            placeholder="Filtrar este mes"
            className="w-48 rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm"
          />
          <button
            onClick={() => onExcel({ periodo }, libro, "mes")}
            disabled={Boolean(excel) || !t?.cantidad}
            className={BOTON}
            title="Este libro de este mes, con las columnas del SIRE"
          >
            {excel === "mes" ? <Loader2 size={15} className="animate-spin" /> : <Download size={15} strokeWidth={1.75} />}
            Excel del mes
          </button>
        </div>
      </div>

      {error && <div className="mt-4 rounded-lg border border-red-100 bg-red-50 px-3 py-2.5 text-sm text-red-600">{error}</div>}
      {!datos && !error && <p className="mt-6 text-sm text-slate-500">Cargando el registro...</p>}

      {datos && (
        <>
          <div className="mt-4 grid gap-3 sm:grid-cols-3 lg:grid-cols-5">
            {[
              ["Comprobantes", CANTIDAD.format(t.cantidad)],
              ["Base imponible", soles(t.base)],
              [libro === "RVIE" ? "IGV" : "IGV (crédito)", soles(t.igv)],
              [libro === "RVIE" ? "No gravado y exportación" : "No gravado", soles(t.no_gravado + t.exportacion)],
              ["Total", soles(t.total)],
            ].map(([titulo, valor]) => (
              <div key={titulo} className="rounded-xl border border-slate-200 bg-white px-4 py-3">
                <div className="text-xs font-semibold text-slate-500">{titulo}</div>
                <div className="mt-0.5 font-heading text-xl font-bold tabular-nums text-ink">{valor}</div>
              </div>
            ))}
          </div>
          {!datos.archivos_visibles && t.cantidad > 0 && (
            <p className="mt-3 text-xs text-slate-500">
              Los PDF se muestran cuando la Clave SOL de esta empresa entra bien a SUNAT.
            </p>
          )}
          <TablaRegistro
            empresaId={empresaId}
            filas={todas ? filas : filas.slice(0, MAX_FILAS)}
            archivos={datos.archivos_visibles}
            libro={libro}
            vacio={
              datos.filas.length
                ? "Ningún comprobante coincide con el filtro."
                : resumen.lectura === "lee"
                  ? "No hay comprobantes leídos de este mes."
                  : "Sin registros: esta empresa todavía no tiene credenciales de la API del SIRE que funcionen."
            }
            onError={onError}
            onVerPdf={(c) => onVerPdf(conPdf, c)}
          />
          {!todas && filas.length > MAX_FILAS && (
            <button onClick={() => setTodas(true)} className={`${BOTON} mt-3`}>
              Mostrar los {CANTIDAD.format(filas.length)} comprobantes
            </button>
          )}
        </>
      )}
    </div>
  );
}

function TablaRegistro({ empresaId, filas, archivos, libro, vacio, onError, onVerPdf, conPeriodo = false, onIrAlMes }) {
  return (
    <div className="mt-3 overflow-x-auto rounded-xl border border-slate-200 bg-white">
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-slate-200 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
            {conPeriodo && <th className="px-3 py-3">Mes</th>}
            <th className="px-3 py-3">Fecha</th>
            <th className="px-3 py-3">Comprobante</th>
            <th className="px-3 py-3">{conPeriodo ? "Contraparte" : libro === "RVIE" ? "Cliente" : "Proveedor"}</th>
            <th className="px-3 py-3 text-right">Base</th>
            <th className="px-3 py-3 text-right">IGV</th>
            <th className="px-3 py-3 text-right">No gravado</th>
            <th className="px-3 py-3 text-right">Total</th>
            <th className="px-3 py-3">Archivos</th>
            <th className="px-3 py-3">Origen</th>
          </tr>
        </thead>
        <tbody>
          {filas.map((f) => {
            const origen = ORIGEN[f.fuente] || ORIGEN.propuesta;
            const negativo = f.total < 0;
            return (
              <tr key={f.id} className="border-b border-slate-100 last:border-0 hover:bg-slate-50">
                {conPeriodo && (
                  <td className="whitespace-nowrap px-3 py-2">
                    <button onClick={() => onIrAlMes(f)} className="text-xs font-semibold text-accent hover:underline" title="Abrir el registro de ese mes">
                      {mayuscula(textoPeriodo(f.periodo))} · {f.libro === "RVIE" ? "Ventas" : "Compras"}
                    </button>
                  </td>
                )}
                <td className="whitespace-nowrap px-3 py-2 tabular-nums text-slate-600">{dia(f.fecha_emision)}</td>
                <td className="whitespace-nowrap px-3 py-2">
                  <div className="font-semibold text-ink">{serieNumero(f)}</div>
                  <div className="text-xs text-slate-500">{TIPOS[f.tipo] || `Tipo ${f.tipo}`}{f.dam ? ` · DAM ${f.dam}` : ""}</div>
                </td>
                <td className="max-w-xs px-3 py-2">
                  <div className="truncate text-ink" title={f.nombre_contraparte}>{f.nombre_contraparte || "—"}</div>
                  <div className="text-xs text-slate-500">{f.doc_contraparte}</div>
                  <ChipsPadron chips={f.padron} />
                </td>
                <td className={`whitespace-nowrap px-3 py-2 text-right tabular-nums ${negativo ? "text-red-700" : ""}`}>{soles(f.base)}</td>
                <td className={`whitespace-nowrap px-3 py-2 text-right tabular-nums ${negativo ? "text-red-700" : ""}`}>{soles(f.igv)}</td>
                <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums text-slate-500">
                  {f.no_gravado + f.exportacion ? soles(f.no_gravado + f.exportacion) : "—"}
                </td>
                <td className={`whitespace-nowrap px-3 py-2 text-right font-semibold tabular-nums ${negativo ? "text-red-700" : "text-ink"}`}>
                  {soles(f.total)}
                  <EnDolares moneda={f.moneda} totalMoneda={f.total_moneda} tipoCambio={f.tipo_cambio} />
                </td>
                <td className="px-3 py-2">
                  {f.comprobante ? (
                    <ChipsArchivos empresaId={empresaId} c={f.comprobante} onError={onError} onVerPdf={onVerPdf} />
                  ) : (
                    <span className="text-xs text-slate-300" title={archivos ? "Todavía no está en Comprobantes: entra con la próxima descarga" : "Clave SOL sin validar"}>
                      —
                    </span>
                  )}
                </td>
                <td className="px-3 py-2">
                  <span className={`whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-semibold ${origen.chip}`} title={origen.ayuda}>
                    {origen.texto}
                  </span>
                </td>
              </tr>
            );
          })}
          {!filas.length && (
            <tr>
              <td colSpan={conPeriodo ? 10 : 9} className="px-4 py-6 text-center text-sm text-slate-500">{vacio}</td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}

function Resultados({ empresaId, datos, onCerrar, onError, onVerPdf, onIrAlMes }) {
  const conPdf = datos.resultados.map((f) => f.comprobante).filter((c) => c && c.archivos.some((a) => a.tipo === "pdf" && a.estado === "ok"));
  return (
    <div className="mt-5">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="font-heading text-lg font-bold text-ink">
          {CANTIDAD.format(datos.resultados.length)}{datos.mas ? "+" : ""} resultados para “{datos.texto}” en {datos.anio}
        </h2>
        <button onClick={onCerrar} className={BOTON}>
          <X size={15} /> Cerrar búsqueda
        </button>
      </div>
      {datos.mas && (
        <p className="mt-1 text-xs text-slate-500">Se muestran los {CANTIDAD.format(datos.resultados.length)} más recientes: escribe algo más preciso.</p>
      )}
      <TablaRegistro
        empresaId={empresaId}
        filas={datos.resultados}
        archivos={datos.archivos_visibles}
        conPeriodo
        vacio="Nada coincide en el registro de este año (ventas y compras)."
        onError={onError}
        onVerPdf={(c) => onVerPdf(conPdf, c)}
        onIrAlMes={onIrAlMes}
      />
    </div>
  );
}

/** Barras de ventas y compras (base imponible) por mes, con su detalle al pasar el mouse. */
function GraficoAnual({ meses }) {
  const [activo, setActivo] = useState(null);
  const ancho = 720;
  const alto = 200;
  const margen = { arriba: 12, abajo: 24, izquierda: 8, derecha: 8 };
  const valores = meses.flatMap((m) => [m.ventas?.base || 0, m.compras?.base || 0]);
  const maximo = Math.max(1, ...valores);
  const minimo = Math.min(0, ...valores);
  const y = (v) => margen.arriba + ((maximo - v) / (maximo - minimo)) * (alto - margen.arriba - margen.abajo);
  const grupo = (ancho - margen.izquierda - margen.derecha) / 12;
  const barra = Math.min(22, (grupo - 10) / 2);

  function forma(x, v) {
    // Barra con las puntas de dato redondeadas (4px) y la base recta sobre el cero.
    const y0 = y(0);
    const y1 = y(v);
    const h = Math.abs(y1 - y0);
    if (h < 0.5) return "";
    const r = Math.min(4, h, barra / 2);
    if (v >= 0) {
      return `M${x},${y0} V${y1 + r} Q${x},${y1} ${x + r},${y1} H${x + barra - r} Q${x + barra},${y1} ${x + barra},${y1 + r} V${y0} Z`;
    }
    return `M${x},${y0} V${y1 - r} Q${x},${y1} ${x + r},${y1} H${x + barra - r} Q${x + barra},${y1} ${x + barra},${y1 - r} V${y0} Z`;
  }

  const m = activo !== null ? meses[activo] : null;
  return (
    <div className="relative">
      <div className="mb-2 flex items-center gap-4 text-xs text-slate-600">
        <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-sm" style={{ background: COLOR_VENTAS }} />Ventas (base)</span>
        <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-sm" style={{ background: COLOR_COMPRAS }} />Compras (base)</span>
      </div>
      <svg viewBox={`0 0 ${ancho} ${alto}`} className="h-auto w-full" role="img" aria-label="Ventas y compras por mes">
        <line x1={margen.izquierda} x2={ancho - margen.derecha} y1={y(0)} y2={y(0)} stroke="#cbd5e1" strokeWidth="1" />
        {meses.map((mes, i) => {
          const x0 = margen.izquierda + i * grupo;
          const xv = x0 + grupo / 2 - barra - 1;
          return (
            <g key={mes.periodo}>
              {activo === i && <rect x={x0} y={margen.arriba} width={grupo} height={alto - margen.arriba - margen.abajo} fill="#f1f5f9" />}
              <path d={forma(xv, mes.ventas?.base || 0)} fill={COLOR_VENTAS} />
              <path d={forma(xv + barra + 2, mes.compras?.base || 0)} fill={COLOR_COMPRAS} />
              <text x={x0 + grupo / 2} y={alto - 6} textAnchor="middle" fontSize="11" fill="#64748b">{MESES_CORTOS[i]}</text>
              <rect
                x={x0}
                y={0}
                width={grupo}
                height={alto}
                fill="transparent"
                onMouseEnter={() => setActivo(i)}
                onMouseLeave={() => setActivo(null)}
              />
            </g>
          );
        })}
      </svg>
      {m && (
        <div
          className="pointer-events-none absolute top-8 z-10 w-56 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs shadow-soft"
          style={{ left: `${Math.min(75, Math.max(0, ((activo + 0.5) / 12) * 100 - 15))}%` }}
        >
          <div className="mb-1 font-bold text-ink">{mayuscula(textoPeriodo(m.periodo))}</div>
          <div className="flex justify-between gap-2"><span className="text-slate-500">Ventas</span><span className="tabular-nums text-ink">{m.ventas ? soles(m.ventas.base) : "—"}</span></div>
          <div className="flex justify-between gap-2"><span className="text-slate-500">Compras</span><span className="tabular-nums text-ink">{m.compras ? soles(m.compras.base) : "—"}</span></div>
          <div className="flex justify-between gap-2"><span className="text-slate-500">IGV del mes</span><span className="tabular-nums text-ink">{m.igv_resultante === null ? "—" : soles(m.igv_resultante)}</span></div>
        </div>
      )}
    </div>
  );
}

function Principales({ titulo, datos }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white">
      <div className="border-b border-slate-100 px-4 py-3">
        <h3 className="font-heading font-bold text-ink">{titulo}</h3>
        <p className="text-xs text-slate-500">
          {CANTIDAD.format(datos.contrapartes)} en el año · {soles(datos.total)} en total (importe con IGV)
        </p>
      </div>
      <table className="w-full text-sm">
        <tbody>
          {datos.lista.map((g) => (
            <tr key={g.doc || "-"} className="border-b border-slate-100 last:border-0">
              <td className="max-w-[220px] px-4 py-2">
                <div className="truncate text-ink" title={g.nombre}>{g.nombre}</div>
                <div className="text-xs text-slate-500">{g.doc || "—"} · {CANTIDAD.format(g.cantidad)} comprobantes</div>
              </td>
              <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums text-ink">{soles(g.total)}</td>
              <td className="w-28 px-4 py-2">
                <div className="flex items-center gap-2">
                  <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-slate-100">
                    <div className="h-full rounded-full bg-slate-400" style={{ width: `${Math.max(0, Math.min(100, g.porcentaje))}%` }} />
                  </div>
                  <span className="w-10 text-right text-xs tabular-nums text-slate-500" title={`${g.acumulado}% acumulado`}>{g.porcentaje}%</span>
                </div>
              </td>
            </tr>
          ))}
          {!datos.lista.length && (
            <tr>
              <td className="px-4 py-4 text-center text-xs text-slate-500">Sin comprobantes en el año.</td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}

function ResumenAnual({ resumen, onIrAlMes }) {
  const actual = mesActual();
  const meses = resumen.meses;
  const total = (campo, sub) => meses.reduce((s, m) => s + (m[campo]?.[sub] || 0), 0);
  const conDeclaracion = meses.some((m) => m.declarado);

  return (
    <div className="mt-5 space-y-6">
      <div className="rounded-xl border border-slate-200 bg-white p-4">
        <GraficoAnual meses={meses} />
      </div>

      <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-slate-200 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
              <th className="px-4 py-3">Mes</th>
              <th className="px-3 py-3 text-right">Ventas (base)</th>
              <th className="px-3 py-3 text-right">IGV ventas</th>
              <th className="px-3 py-3 text-right">Compras (base)</th>
              <th className="px-3 py-3 text-right">IGV compras</th>
              <th className="px-3 py-3 text-right">IGV del mes</th>
              {conDeclaracion && <th className="px-3 py-3 text-right" title="Casilla 140 del 0621 vigente">0621 declarado</th>}
              <th className="px-3 py-3">Presentación</th>
            </tr>
          </thead>
          <tbody>
            {meses.map((m) => {
              if (m.periodo > actual) return null;
              const diferencia = m.declarado && m.igv_resultante !== null ? m.igv_resultante - m.declarado.resultado : null;
              return (
                <tr key={m.periodo} className="border-b border-slate-100 last:border-0 hover:bg-slate-50">
                  <td className="whitespace-nowrap px-4 py-2 font-semibold text-ink">{mayuscula(textoPeriodo(m.periodo))}</td>
                  <td className="px-3 py-2 text-right tabular-nums">
                    {m.ventas ? <button onClick={() => onIrAlMes(m.periodo, "RVIE")} className="hover:text-accent hover:underline">{soles(m.ventas.base)}</button> : "—"}
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums text-slate-600">{m.ventas ? soles(m.ventas.igv) : "—"}</td>
                  <td className="px-3 py-2 text-right tabular-nums">
                    {m.compras ? <button onClick={() => onIrAlMes(m.periodo, "RCE")} className="hover:text-accent hover:underline">{soles(m.compras.base)}</button> : "—"}
                  </td>
                  <td className="px-3 py-2 text-right tabular-nums text-slate-600">{m.compras ? soles(m.compras.igv) : "—"}</td>
                  <td className={`px-3 py-2 text-right font-semibold tabular-nums ${m.igv_resultante < 0 ? "text-emerald-700" : "text-ink"}`}>
                    {m.igv_resultante === null ? "—" : soles(m.igv_resultante)}
                  </td>
                  {conDeclaracion && (
                    <td className="px-3 py-2 text-right tabular-nums text-slate-600">
                      {m.declarado ? soles(m.declarado.resultado) : "—"}
                      {diferencia !== null && Math.abs(diferencia) >= 1 && (
                        <div className="text-[11px] text-amber-700" title="IGV del registro menos lo declarado en el 0621 (saldos, percepciones y retenciones no entran)">
                          dif. {soles(diferencia)}
                        </div>
                      )}
                    </td>
                  )}
                  <td className="px-3 py-2">
                    <div className="flex flex-wrap gap-1">
                      {["rvie", "rce"].map((l) => {
                        const s = m.presentacion?.[l];
                        return s ? (
                          <span key={l} className={`whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-semibold ${PRESENTACION[s].chip}`}>
                            {l === "rvie" ? "V" : "C"}: {PRESENTACION[s].texto}
                          </span>
                        ) : null;
                      })}
                    </div>
                  </td>
                </tr>
              );
            })}
            <tr className="border-t border-slate-200 bg-slate-50 font-semibold">
              <td className="px-4 py-2 text-ink">Total {resumen.anio}</td>
              <td className="px-3 py-2 text-right tabular-nums">{soles(total("ventas", "base"))}</td>
              <td className="px-3 py-2 text-right tabular-nums">{soles(total("ventas", "igv"))}</td>
              <td className="px-3 py-2 text-right tabular-nums">{soles(total("compras", "base"))}</td>
              <td className="px-3 py-2 text-right tabular-nums">{soles(total("compras", "igv"))}</td>
              <td className="px-3 py-2 text-right tabular-nums">{soles(total("ventas", "igv") - total("compras", "igv"))}</td>
              {conDeclaracion && <td />}
              <td />
            </tr>
          </tbody>
        </table>
      </div>
      <p className="-mt-4 text-xs text-slate-500">
        IGV del mes: IGV de ventas menos IGV de compras del registro, antes de saldos a favor, percepciones y retenciones (eso lo calcula
        la Liquidación en vivo). Clic en un monto para abrir ese registro.
      </p>

      <div className="grid gap-4 lg:grid-cols-2">
        <Principales titulo="Principales clientes" datos={resumen.clientes} />
        <Principales titulo="Principales proveedores" datos={resumen.proveedores} />
      </div>

      <div className="rounded-xl border border-slate-200 bg-white">
        <div className="border-b border-slate-100 px-4 py-3">
          <h3 className="font-heading font-bold text-ink">Proveedores nuevos</h3>
          <p className="text-xs text-slate-500">Los que aparecen por primera vez en las compras guardadas de la empresa (el primer mes guardado no cuenta).</p>
        </div>
        {resumen.proveedores_nuevos.length ? (
          <div className="divide-y divide-slate-100">
            {resumen.proveedores_nuevos.map((m) => (
              <div key={m.periodo} className="px-4 py-3">
                <div className="mb-1 text-xs font-semibold text-slate-500">
                  {mayuscula(textoPeriodo(m.periodo))} · {m.proveedores.length} {m.proveedores.length === 1 ? "proveedor" : "proveedores"}
                </div>
                <div className="flex flex-wrap gap-2">
                  {m.proveedores.slice(0, 12).map((p) => (
                    <span key={p.doc} className="rounded-lg bg-slate-50 px-2.5 py-1 text-xs text-slate-700 ring-1 ring-slate-200" title={`${p.doc} · ${p.cantidad} comprobantes`}>
                      {p.nombre || p.doc} · <span className="tabular-nums">{compacto(p.total)}</span>
                    </span>
                  ))}
                  {m.proveedores.length > 12 && <span className="text-xs text-slate-500">y {m.proveedores.length - 12} más</span>}
                </div>
              </div>
            ))}
          </div>
        ) : (
          <p className="px-4 py-4 text-xs text-slate-500">Ningún proveedor nuevo en el año.</p>
        )}
      </div>
    </div>
  );
}
