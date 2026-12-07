"use client";
import { Suspense, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { ChevronRight, Lock } from "lucide-react";
import Sidebar from "../../components/Sidebar";
import { api, getToken } from "../../lib/api";
import { mayuscula, ultimosMeses } from "../../lib/comprobantes";
import { textoPeriodo } from "../../lib/liquidacion";

// Modulo Comprobantes de pago (menu): las empresas que ve el usuario con la
// situacion de sus comprobantes del mes. Clic en una empresa: su pantalla
// (/empresas/{id}/comprobantes). Backend: GET /comprobantes/resumen.
const SELECT = "rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm font-semibold text-ink";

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
  const [soloPendientes, setSoloPendientes] = useState(false);

  function cargar() {
    return api
      .resumenComprobantes(periodo)
      .then((d) => {
        setDatos(d);
        setError("");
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

  // Mientras se bajan comprobantes de SUNAT, el panel se actualiza solo.
  useEffect(() => {
    if (!datos?.bajando) return undefined;
    const t = setInterval(cargar, 60000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [datos?.bajando, periodo]);

  const visibles = useMemo(() => {
    if (!datos) return [];
    const q = busqueda.trim().toLowerCase();
    return datos.empresas.filter(
      (e) => (!soloPendientes || e.por_bajar > 0 || e.sin_sustento > 0) && (!q || `${e.razon_social} ${e.ruc}`.toLowerCase().includes(q)),
    );
  }, [datos, busqueda, soloPendientes]);

  const totales = useMemo(() => {
    const t = { conComprobantes: 0, total: 0, listos: 0, porBajar: 0, sinSustento: 0, sinClave: 0 };
    (datos?.empresas || []).forEach((e) => {
      if (!e.clave_validada) t.sinClave += 1;
      if (e.total) t.conComprobantes += 1;
      t.total += e.total;
      t.listos += e.listos;
      t.porBajar += e.por_bajar;
      t.sinSustento += e.sin_sustento || 0;
    });
    return t;
  }, [datos]);

  const cifras = [
    ["Empresas con comprobantes", String(totales.conComprobantes), "text-ink", `de ${datos?.empresas.length ?? 0} empresas`],
    ["Comprobantes del mes", String(totales.total), "text-ink", "facturas, boletas, notas y liquidaciones"],
    ["Completos", String(totales.listos), "text-emerald-700", "con PDF, XML y CDR bajados"],
    ["Por bajar", String(totales.porBajar), "text-amber-700", datos?.bajando ? "se están bajando ahora" : "se bajan cada madrugada"],
    ["Sin sustento", String(totales.sinSustento), "text-amber-700", "SUNAT no los entrega: adjuntar PDF"],
    ["Sin Clave SOL validada", String(totales.sinClave), "text-slate-700", "no muestran sus comprobantes"],
  ];

  return (
    <div className="flex min-h-screen bg-surface">
      <Sidebar />
      <main className="min-w-0 flex-1 px-8 pb-8 pt-24 xl:px-12">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="max-w-3xl">
            <h1 className="font-heading text-3xl font-bold tracking-tight text-ink">Comprobantes de pago</h1>
            <p className="mt-1 text-sm text-slate-600">
              Las facturas, boletas, notas y liquidaciones de compra de cada empresa, con su PDF, XML y CDR bajados de SUNAT.
              Aparecen las empresas con la Liquidación en vivo activada. Elige una para ver sus comprobantes, sus ítems y descargarlos (del mes o del año).
            </p>
          </div>
          <label className="flex items-center gap-2 text-sm font-semibold text-slate-600">
            Mes
            <select value={periodo} onChange={(e) => setPeriodo(e.target.value)} className={SELECT}>
              {meses.map((p) => (
                <option key={p} value={p}>{mayuscula(textoPeriodo(p))}</option>
              ))}
            </select>
          </label>
        </div>

        {error && <div className="mt-6 rounded-lg border border-red-100 bg-red-50 px-3 py-2.5 text-sm text-red-600">{error}</div>}
        {!datos && !error && <p className="mt-8 text-sm text-slate-500">Cargando...</p>}

        {datos && (
          <>
            <div className="mt-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-6">
              {cifras.map(([titulo, valor, tono, nota]) => (
                <div key={titulo} className="rounded-xl border border-slate-200 bg-white p-4">
                  <div className="text-xs font-semibold text-slate-500">{titulo}</div>
                  <div className={`mt-1 font-heading text-2xl font-bold tabular-nums ${tono}`}>{valor}</div>
                  <div className="text-xs text-slate-500">{nota}</div>
                </div>
              ))}
            </div>

            <div className="mt-6 flex flex-wrap items-center gap-3">
              <h2 className="font-heading text-lg font-bold text-ink">Empresas · {visibles.length}</h2>
              <input
                value={busqueda}
                onChange={(e) => setBusqueda(e.target.value)}
                placeholder="Buscar empresa o RUC"
                className="w-64 rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm"
              />
              <label className="flex items-center gap-2 text-sm text-slate-600">
                <input type="checkbox" checked={soloPendientes} onChange={(e) => setSoloPendientes(e.target.checked)} />
                Solo con algo pendiente
              </label>
            </div>

            <div className="mt-3 overflow-x-auto rounded-xl border border-slate-200 bg-white">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-slate-200 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
                    <th className="px-4 py-3">Empresa</th>
                    <th className="px-4 py-3 text-right">Comprobantes</th>
                    <th className="px-4 py-3">Completos</th>
                    <th className="px-4 py-3 text-right">Por bajar</th>
                    <th className="px-4 py-3 text-right">Boletas a pedido</th>
                    <th className="px-4 py-3 text-right">No están en SUNAT</th>
                    <th className="px-4 py-3 text-right">Sin sustento</th>
                    <th className="px-4 py-3" />
                  </tr>
                </thead>
                <tbody>
                  {visibles.map((e) => {
                    const pct = e.total ? Math.round((100 * e.listos) / Math.max(1, e.total - e.a_pedido - e.sin_sunat)) : 0;
                    return (
                      <tr
                        key={e.empresa_id}
                        onClick={() => router.push(`/empresas/${e.empresa_id}/comprobantes?periodo=${periodo}`)}
                        className="cursor-pointer border-b border-slate-100 last:border-0 hover:bg-slate-50"
                      >
                        <td className="px-4 py-2.5">
                          <div className={`font-semibold ${e.clave_validada ? "text-ink" : "text-slate-500"}`}>{e.razon_social}</div>
                          <div className="text-xs text-slate-500">RUC {e.ruc}</div>
                        </td>
                        {!e.clave_validada ? (
                          <td colSpan={6} className="px-4 py-2.5">
                            <span className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-semibold text-slate-600">
                              <Lock size={11} strokeWidth={2} />
                              Clave SOL sin validar
                            </span>
                          </td>
                        ) : !e.total ? (
                          <td colSpan={6} className="px-4 py-2.5 text-xs text-slate-500">
                            Sin comprobantes de este mes todavía: se preparan al abrir la empresa o en la descarga de la madrugada.
                          </td>
                        ) : (
                          <>
                            <td className="px-4 py-2.5 text-right font-semibold tabular-nums text-ink">{e.total}</td>
                            <td className="px-4 py-2.5">
                              <div className="flex items-center gap-2">
                                <div className="h-1.5 w-24 overflow-hidden rounded-full bg-slate-100">
                                  <div className="h-full rounded-full bg-emerald-500" style={{ width: `${Math.min(100, pct)}%` }} />
                                </div>
                                <span className="tabular-nums text-slate-600">{e.listos}</span>
                              </div>
                            </td>
                            <td className={`px-4 py-2.5 text-right tabular-nums ${e.por_bajar ? "font-semibold text-amber-700" : "text-slate-400"}`}>
                              {e.por_bajar}
                            </td>
                            <td className="px-4 py-2.5 text-right tabular-nums text-slate-600">{e.a_pedido}</td>
                            <td className="px-4 py-2.5 text-right tabular-nums text-slate-600">{e.sin_sunat}</td>
                            <td className={`px-4 py-2.5 text-right tabular-nums ${e.sin_sustento ? "font-semibold text-amber-700" : "text-slate-400"}`}>
                              {e.sin_sustento}
                            </td>
                          </>
                        )}
                        <td className="px-4 py-2.5 text-right">
                          {e.sin_ingreso && <span className="mr-2 text-xs font-semibold text-amber-700">SUNAT no dejó entrar</span>}
                          <ChevronRight size={16} className="inline text-slate-400" />
                        </td>
                      </tr>
                    );
                  })}
                  {!visibles.length && (
                    <tr>
                      <td colSpan={8} className="px-4 py-6 text-center text-sm text-slate-500">No hay empresas para mostrar. Solo aparecen las que tienen la Liquidación en vivo activada (Cumplimiento).</td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
            <p className="mt-2 text-xs text-slate-500">
              Cada estudio ve los comprobantes de una empresa cuando su propia Clave SOL entra bien a SUNAT. Las boletas de venta se
              bajan una por una desde la empresa.{" "}
              <Link href="/empresas" className="font-semibold text-accent hover:underline">Ir a Empresas</Link>
            </p>
          </>
        )}
      </main>
    </div>
  );
}
