"use client";
import { Suspense, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { AlertTriangle, ArrowLeft, ChevronRight, Download, Loader2, RefreshCw } from "lucide-react";
import Sidebar from "../../../../../../components/Sidebar";
import EnDolares from "../../../../../../components/EnDolares";
import { api, getToken } from "../../../../../../lib/api";
import { hoyPeruIso } from "../../../../../../lib/fechas";
import { textoPeriodo } from "../../../../../../lib/liquidacion";
import AlertaLcFuera from "../AlertaLcFuera";

// Compras de todo el ano, mes a mes (vista preliminar del modulo Comprobantes
// de pago, PLAN_COMPROBANTES_DE_PAGO.md). Misma regla que el calculo
// (backend: app/comprobantes_vigentes.py): el preliminar en los meses
// presentados, que trae las liquidaciones de compra, y la propuesta del SIRE
// con las LC leidas del Menu SOL en los demas.
const PANEL = "/cumplimiento?tab=liquidacion";
const BOTON =
  "inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3.5 py-2 text-sm font-semibold text-slate-600 shadow-sm transition-colors hover:border-accent hover:text-accent disabled:opacity-50";

const TIPOS = { "01": "Factura", "02": "Recibo por honorarios", "03": "Boleta", "04": "Liquidación de compra", "07": "Nota de crédito",
  "08": "Nota de débito", "12": "Ticket", "14": "Recibo de servicios públicos", "50": "DAM" };
const ORIGEN = {
  preliminar: { texto: "Preliminar", chip: "bg-emerald-50 text-emerald-700", ayuda: "Lo que la empresa registró al presentar" },
  propuesta: { texto: "Propuesta", chip: "bg-sky-50 text-sky-700", ayuda: "Propuesta de SUNAT, aún sin presentar" },
};

const SOLES = new Intl.NumberFormat("es-PE", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function soles(monto) {
  return SOLES.format(monto || 0);
}

function dia(iso) {
  if (!iso) return "";
  const [a, m, d] = iso.slice(0, 10).split("-");
  return `${d}/${m}/${a}`;
}

function mesCorto(periodo) {
  const texto = textoPeriodo(periodo).split(" ")[0];
  return texto.charAt(0).toUpperCase() + texto.slice(1);
}

function tipo(f) {
  return TIPOS[f.tipo_comprobante] || `Tipo ${f.tipo_comprobante}`;
}

/** CSV con ; (Excel en espanol) y BOM para las tildes. */
function descargarCsv(nombre, filas) {
  const cab = ["Periodo", "Fecha", "Tipo", "Serie", "Número", "RUC/DNI", "Proveedor", "Base gravada", "IGV", "No gravado", "Total", "Moneda", "Fuente"];
  const celda = (v) => {
    const t = String(v ?? "");
    return /[;"\n]/.test(t) ? `"${t.replace(/"/g, '""')}"` : t;
  };
  const num = (n) => (n || 0).toFixed(2).replace(".", ",");
  const lineas = [cab.join(";")].concat(
    filas.map((f) =>
      [f.periodo, dia(f.fecha_emision), tipo(f), f.serie, f.numero, f.ruc, f.proveedor, num(f.base_gravada), num(f.igv),
        num(f.no_gravado), num(f.total), f.moneda, f.fuente === "lc" ? "Menú SOL" : f.fuente].map(celda).join(";"),
    ),
  );
  const blob = new Blob(["﻿" + lineas.join("\r\n")], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = nombre;
  a.click();
  URL.revokeObjectURL(url);
}

export default function ComprasDelAnioPage() {
  // useSearchParams() exige un limite de Suspense en el build (como compras/page.js).
  return (
    <Suspense fallback={null}>
      <ComprasDelAnio />
    </Suspense>
  );
}

function ComprasDelAnio() {
  const { id } = useParams();
  const router = useRouter();
  const buscados = useSearchParams();
  const anioActual = Number(hoyPeruIso().slice(0, 4));
  const [anio, setAnio] = useState(Number(buscados.get("anio")) || anioActual);
  const [datos, setDatos] = useState(null);
  const [error, setError] = useState("");
  const [aviso, setAviso] = useState("");
  const [mes, setMes] = useState("todos");
  const [busqueda, setBusqueda] = useState("");
  const [soloLc, setSoloLc] = useState(false);
  const [leyendo, setLeyendo] = useState(false);

  function cargar() {
    setError("");
    return api.verComprasDelAnio(id, anio).then(setDatos).catch((err) => setError(err.message));
  }

  useEffect(() => {
    if (!getToken()) {
      router.replace("/login");
      return;
    }
    setDatos(null);
    setMes("todos");
    cargar();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, anio]);

  // Mientras hay una lectura en curso, se vuelve a consultar cada minuto.
  useEffect(() => {
    if (!datos?.en_curso) return undefined;
    const t = setInterval(cargar, 60000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [datos?.en_curso]);

  async function leerAnio() {
    setAviso("");
    setLeyendo(true);
    try {
      const r = await api.leerComprasDelAnio(id, anio);
      setAviso(
        r.meses
          ? `Se están leyendo del SIRE ${r.meses} mes(es), de ${textoPeriodo(r.desde)} a ${textoPeriodo(r.hasta)} (unos 2 minutos por mes). Esta página se actualiza sola.`
          : "Todos los meses del año ya tienen su preliminar leído.",
      );
      await cargar();
    } catch (err) {
      setAviso(err.message);
    } finally {
      setLeyendo(false);
    }
  }

  const visibles = useMemo(() => {
    if (!datos) return [];
    const q = busqueda.trim().toLowerCase();
    return datos.filas.filter(
      (f) =>
        (mes === "todos" || f.periodo === mes) &&
        (!soloLc || f.tipo_comprobante === "04") &&
        (!q || `${f.proveedor} ${f.ruc} ${f.serie}-${f.numero}`.toLowerCase().includes(q)),
    );
  }, [datos, mes, busqueda, soloLc]);

  const suma = useMemo(
    () => visibles.reduce((s, f) => ({ base: s.base + f.base_gravada, igv: s.igv + f.igv, ng: s.ng + f.no_gravado, total: s.total + f.total }),
      { base: 0, igv: 0, ng: 0, total: 0 }),
    [visibles],
  );
  const sinLeer = datos ? datos.meses.filter((m) => !m.leido).length : 0;
  const anios = Array.from({ length: anioActual - 2023 + 1 }, (_, i) => anioActual - i);

  return (
    <div className="flex min-h-screen bg-surface">
      <Sidebar />
      <main className="min-w-0 flex-1 px-8 pb-8 pt-24 xl:px-12">
        <nav className="flex flex-wrap items-center gap-1 text-sm text-slate-500">
          <Link href={PANEL} className="hover:text-accent">Liquidación en vivo</Link>
          <ChevronRight size={14} />
          <Link href={`/cumplimiento/liquidacion/${id}`} className="hover:text-accent">{datos?.razon_social || "..."}</Link>
          <ChevronRight size={14} />
          <span className="font-semibold text-ink">Compras del año {anio}</span>
        </nav>

        <div className="mt-4 flex flex-wrap items-start justify-between gap-3">
          <div className="max-w-3xl">
            <h1 className="font-heading text-3xl font-bold tracking-tight text-ink">Compras del año</h1>
            <p className="mt-1 text-sm text-slate-600">
              Todas las compras del registro del SIRE, mes a mes. En los meses ya presentados se muestra el preliminar (lo que la
              empresa registró, con sus liquidaciones de compra); en los demás, la propuesta de SUNAT más las liquidaciones de
              compra emitidas que se leen del Menú SOL.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <label className="flex items-center gap-2 text-sm font-semibold text-slate-600">
              Año
              <select
                value={anio}
                onChange={(e) => setAnio(Number(e.target.value))}
                className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm font-semibold text-ink"
              >
                {anios.map((a) => (
                  <option key={a} value={a}>{a}</option>
                ))}
              </select>
            </label>
            <Link href={`/cumplimiento/liquidacion/${id}/compras`} className={BOTON}>
              <ArrowLeft size={15} strokeWidth={1.5} />
              Revisión del mes
            </Link>
          </div>
        </div>

        {error && <div className="mt-6 rounded-lg border border-red-100 bg-red-50 px-3 py-2.5 text-sm text-red-600">{error}</div>}
        {!datos && !error && <p className="mt-8 text-sm text-slate-500">Cargando...</p>}

        {datos && (
          <>
            <div className="mt-6 flex flex-wrap items-center gap-3">
              {datos.puede_leer && datos.tiene_api && (
                <button onClick={leerAnio} disabled={leyendo || datos.en_curso} className={BOTON}>
                  {leyendo || datos.en_curso ? <Loader2 size={15} className="animate-spin" /> : <RefreshCw size={15} strokeWidth={1.5} />}
                  {datos.en_curso ? "Leyendo de SUNAT..." : "Leer los meses que faltan"}
                </button>
              )}
              {!datos.tiene_api && (
                <span className="text-sm text-slate-500">Falta configurar la API del SIRE de esta empresa para leer sus compras.</span>
              )}
              {sinLeer > 0 && <span className="text-sm text-amber-700">{sinLeer} mes(es) sin leer del SIRE.</span>}
              <button
                onClick={() => descargarCsv(`compras_${anio}${mes !== "todos" ? `_${mes}` : ""}.csv`, visibles)}
                disabled={!visibles.length}
                className={BOTON}
              >
                <Download size={15} strokeWidth={1.5} />
                Descargar CSV
              </button>
            </div>
            {aviso && <div className="mt-3 rounded-lg border border-slate-200 bg-white px-3 py-2.5 text-sm text-slate-700">{aviso}</div>}
            <AlertaLcFuera lcs={datos.lc_fuera_del_preliminar} conMes />

            <div className="mt-5 overflow-x-auto rounded-xl border border-slate-200 bg-white">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-slate-200 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
                    <th className="px-4 py-3">Mes</th>
                    <th className="px-4 py-3">Fuente</th>
                    <th className="px-4 py-3 text-right">Compras</th>
                    <th className="px-4 py-3 text-right">Liq. de compra</th>
                    <th className="px-4 py-3 text-right">Base gravada</th>
                    <th className="px-4 py-3 text-right">IGV</th>
                    <th className="px-4 py-3 text-right">No gravado</th>
                    <th className="px-4 py-3 text-right">Total</th>
                  </tr>
                </thead>
                <tbody>
                  {datos.meses.map((m) => {
                    const origen = ORIGEN[m.fuente];
                    const activo = mes === m.periodo;
                    return (
                      <tr
                        key={m.periodo}
                        onClick={() => setMes(activo ? "todos" : m.periodo)}
                        className={`cursor-pointer border-b border-slate-100 ${activo ? "bg-accent-light" : "hover:bg-slate-50"}`}
                      >
                        <td className="px-4 py-2.5 font-semibold text-ink">{mesCorto(m.periodo)}</td>
                        <td className="px-4 py-2.5">
                          {origen ? (
                            <span title={origen.ayuda} className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${origen.chip}`}>{origen.texto}</span>
                          ) : (
                            <span className="text-xs text-slate-400">Sin leer</span>
                          )}
                        </td>
                        <td className="px-4 py-2.5 text-right tabular-nums">{m.leido ? m.cantidad : "—"}</td>
                        <td className="px-4 py-2.5 text-right tabular-nums">
                          {m.lc_fuera_del_preliminar > 0 && (
                            <span
                              title={`${m.lc_fuera_del_preliminar} emitida(s) en el Menú SOL que no están en el preliminar`}
                              className="mr-1.5 inline-flex items-center gap-0.5 text-xs font-semibold text-amber-700"
                            >
                              <AlertTriangle size={12} strokeWidth={2} />+{m.lc_fuera_del_preliminar}
                            </span>
                          )}
                          {m.leido ? m.liquidaciones_compra : "—"}
                        </td>
                        <td className="px-4 py-2.5 text-right tabular-nums">{m.leido ? soles(m.base_gravada) : ""}</td>
                        <td className="px-4 py-2.5 text-right tabular-nums">{m.leido ? soles(m.igv) : ""}</td>
                        <td className="px-4 py-2.5 text-right tabular-nums">{m.leido ? soles(m.no_gravado) : ""}</td>
                        <td className="px-4 py-2.5 text-right font-semibold tabular-nums text-ink">{m.leido ? soles(m.total) : ""}</td>
                      </tr>
                    );
                  })}
                  <tr className="bg-slate-50 font-semibold text-ink">
                    <td className="px-4 py-3" colSpan={2}>Total {anio}</td>
                    <td className="px-4 py-3 text-right tabular-nums">{datos.totales.cantidad}</td>
                    <td className="px-4 py-3 text-right tabular-nums">{datos.totales.liquidaciones_compra}</td>
                    <td className="px-4 py-3 text-right tabular-nums">{soles(datos.totales.base_gravada)}</td>
                    <td className="px-4 py-3 text-right tabular-nums">{soles(datos.totales.igv)}</td>
                    <td className="px-4 py-3 text-right tabular-nums">{soles(datos.totales.no_gravado)}</td>
                    <td className="px-4 py-3 text-right tabular-nums">{soles(datos.totales.total)}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p className="mt-2 text-xs text-slate-500">Montos en soles, como los registra el SIRE. Haz clic en un mes para ver solo sus compras.</p>

            <div className="mt-6 flex flex-wrap items-center gap-3">
              <h2 className="font-heading text-lg font-bold text-ink">
                {mes === "todos" ? `Comprobantes de ${anio}` : `Comprobantes de ${textoPeriodo(mes)}`} · {visibles.length}
              </h2>
              <input
                value={busqueda}
                onChange={(e) => setBusqueda(e.target.value)}
                placeholder="Buscar proveedor, RUC o número"
                className="w-64 rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm"
              />
              <label className="flex items-center gap-2 text-sm text-slate-600">
                <input type="checkbox" checked={soloLc} onChange={(e) => setSoloLc(e.target.checked)} />
                Solo liquidaciones de compra
              </label>
              {mes !== "todos" && (
                <button onClick={() => setMes("todos")} className="text-sm font-semibold text-accent hover:underline">Ver todo el año</button>
              )}
            </div>

            <div className="mt-3 overflow-x-auto rounded-xl border border-slate-200 bg-white">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-slate-200 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
                    <th className="px-4 py-3">Mes</th>
                    <th className="px-4 py-3">Comprobante</th>
                    <th className="px-4 py-3">Proveedor</th>
                    <th className="px-4 py-3 text-right">Base gravada</th>
                    <th className="px-4 py-3 text-right">IGV</th>
                    <th className="px-4 py-3 text-right">No gravado</th>
                    <th className="px-4 py-3 text-right">Total</th>
                  </tr>
                </thead>
                <tbody>
                  {visibles.slice(0, 1000).map((f) => (
                    <tr key={`${f.fuente}-${f.car}`} className="border-b border-slate-100 last:border-0 hover:bg-slate-50">
                      <td className="whitespace-nowrap px-4 py-2.5 text-slate-600">{mesCorto(f.periodo)}</td>
                      <td className="px-4 py-2.5">
                        <div className="font-semibold text-ink">{f.serie}-{f.numero}</div>
                        <div className="text-xs text-slate-500">
                          {tipo(f)} · {dia(f.fecha_emision)}
                          {f.fuente === "lc" && " · Menú SOL"}
                          {f.moneda && f.moneda !== "PEN" && ` · ${f.moneda}`}
                        </div>
                      </td>
                      <td className="px-4 py-2.5">
                        <div className="text-ink">{f.proveedor || "Sin nombre"}</div>
                        <div className="text-xs text-slate-500">{f.ruc}</div>
                      </td>
                      <td className="whitespace-nowrap px-4 py-2.5 text-right tabular-nums">{soles(f.base_gravada)}</td>
                      <td className="whitespace-nowrap px-4 py-2.5 text-right tabular-nums">{soles(f.igv)}</td>
                      <td className="whitespace-nowrap px-4 py-2.5 text-right tabular-nums">{soles(f.no_gravado)}</td>
                      <td className="whitespace-nowrap px-4 py-2.5 text-right font-semibold tabular-nums text-ink">
                        {soles(f.total)}
                        <EnDolares moneda={f.fuente === "lc" ? "PEN" : f.moneda} totalMoneda={f.total_moneda} tipoCambio={f.tipo_cambio} />
                      </td>
                    </tr>
                  ))}
                  {!visibles.length && (
                    <tr>
                      <td colSpan={7} className="px-4 py-6 text-center text-sm text-slate-500">No hay compras para mostrar.</td>
                    </tr>
                  )}
                </tbody>
                {visibles.length > 0 && (
                  <tfoot>
                    <tr className="border-t border-slate-200 bg-slate-50 font-semibold text-ink">
                      <td className="px-4 py-3" colSpan={3}>Suma de lo mostrado</td>
                      <td className="px-4 py-3 text-right tabular-nums">{soles(suma.base)}</td>
                      <td className="px-4 py-3 text-right tabular-nums">{soles(suma.igv)}</td>
                      <td className="px-4 py-3 text-right tabular-nums">{soles(suma.ng)}</td>
                      <td className="px-4 py-3 text-right tabular-nums">{soles(suma.total)}</td>
                    </tr>
                  </tfoot>
                )}
              </table>
            </div>
            {visibles.length > 1000 && (
              <p className="mt-2 text-xs text-slate-500">Se muestran las primeras 1,000; el CSV trae todas ({visibles.length}).</p>
            )}
          </>
        )}
      </main>
    </div>
  );
}
