"use client";
import { useEffect, useMemo, useState } from "react";
import { ArrowRight, Info, Minus, Pencil, Plus } from "lucide-react";
import { api } from "../../../lib/api";
import { CANTIDAD, SELECT } from "../../../lib/comprobantes";
import { textoPeriodo } from "../../../lib/liquidacion";
import { fechaHora, soles } from "../../../lib/sire";

// Modulo SIRE, fase D (PLAN_MODULO_SIRE.md): por cada mes presentado, lo que SUNAT propuso contra lo
// que la empresa registro (app/versiones_sire.py), y el historial de cambios del registro despues de
// presentado. El detalle de cada diferencia se revisa en Hallazgos (H2 y H3).

const LIBRO = { RVIE: "Ventas", RCE: "Compras" };
const VERSION = { preliminar: "Registrado", propuesta: "Propuesta" };
const CAMBIO = {
  agregado: { texto: "Agregado", chip: "bg-emerald-50 text-emerald-700", Icono: Plus },
  quitado: { texto: "Quitado", chip: "bg-red-50 text-red-700", Icono: Minus },
  modificado: { texto: "Monto cambiado", chip: "bg-amber-50 text-amber-800", Icono: Pencil },
  masivo: { texto: "Muchos a la vez", chip: "bg-slate-100 text-slate-600", Icono: Info },
};
const FILTROS = [
  { id: "", texto: "Todos" },
  { id: "agregado", texto: "Agregados" },
  { id: "quitado", texto: "Quitados" },
  { id: "modificado", texto: "Montos cambiados" },
];

function Cantidad({ c, tono = "text-ink" }) {
  if (!c?.cantidad) return <span className="text-slate-300">—</span>;
  return (
    <span className={tono}>
      <span className="font-semibold tabular-nums">{CANTIDAD.format(c.cantidad)}</span>
      {c.igv ? <span className="ml-1 text-xs tabular-nums text-slate-500">IGV {soles(c.igv)}</span> : null}
    </span>
  );
}

function Montos({ m, conMes }) {
  if (!m) return <span className="text-slate-300">—</span>;
  return (
    <span className="tabular-nums">
      IGV {soles(m.igv)} · Total {soles(m.total)}
      {conMes && m.periodo ? <span className="text-slate-500"> · {textoPeriodo(m.periodo)}</span> : null}
    </span>
  );
}

export default function Versiones({ empresaId, anio, onError, onVerHallazgos }) {
  const [datos, setDatos] = useState(null);
  const [error, setError] = useState("");
  const [cambio, setCambio] = useState("");
  const [libro, setLibro] = useState("");

  useEffect(() => {
    setDatos(null);
    setError("");
    api
      .versionesSire(empresaId, anio)
      .then(setDatos)
      .catch((err) => setError(err.message));
  }, [empresaId, anio]);

  const cambios = useMemo(
    () => (datos?.cambios || []).filter((c) => (!cambio || c.cambio === cambio) && (!libro || c.libro === libro)),
    [datos, cambio, libro]
  );

  if (error) return <div className="mt-5 rounded-lg border border-red-100 bg-red-50 px-3 py-2.5 text-sm text-red-600">{error}</div>;
  if (!datos) return <p className="mt-6 text-sm text-slate-500">Comparando la propuesta con el registro...</p>;

  const comparables = datos.meses.filter((m) => m.comparable);
  const diferencias = comparables.reduce((s, m) => s + m.excluidos.cantidad + m.agregados.cantidad + m.distintos, 0);

  return (
    <div className="mt-5">
      <p className="flex items-start gap-2 rounded-lg bg-slate-50 px-3 py-2 text-xs text-slate-600 ring-1 ring-slate-200">
        <Info size={14} className="mt-0.5 shrink-0" />
        <span>
          Lo que SUNAT propuso contra lo que la empresa registró al presentar cada mes. La propuesta es lo que SUNAT ya sabe
          de la empresa: de ahí salen sus esquelas y cartas inductivas. La de un mes presentado se vuelve a leer cada{" "}
          {datos.dias_refresco} días. Cada diferencia se revisa en Hallazgos.
        </span>
      </p>

      {datos.meses.length === 0 ? (
        <p className="mt-6 rounded-xl border border-dashed border-slate-300 bg-white px-4 py-6 text-center text-sm text-slate-500">
          No hay meses presentados con el registro leído en {datos.anio}.
        </p>
      ) : (
        <>
          <div className="mt-4 flex flex-wrap items-center gap-3">
            <h3 className="font-heading text-base font-bold text-ink">Propuesta vs registrado</h3>
            <span className="text-xs text-slate-500">
              {CANTIDAD.format(comparables.length)} de {CANTIDAD.format(datos.meses.length)} libros-mes comparados ·{" "}
              {CANTIDAD.format(diferencias)} diferencia{diferencias === 1 ? "" : "s"}
            </span>
            {diferencias > 0 && (
              <button onClick={onVerHallazgos} className="ml-auto inline-flex items-center gap-1 text-xs font-semibold text-accent hover:underline">
                Revisar en Hallazgos <ArrowRight size={13} />
              </button>
            )}
          </div>
          <div className="mt-2 overflow-x-auto rounded-xl border border-slate-200 bg-white">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-slate-200 bg-slate-50 text-left text-xs font-semibold text-slate-500">
                  <th className="px-4 py-2">Mes</th>
                  <th className="px-2 py-2">Libro</th>
                  <th className="px-2 py-2 text-right">Propuesta SUNAT</th>
                  <th className="px-2 py-2 text-right">Registrado</th>
                  <th className="px-2 py-2" title="De la propuesta, no registrados en ningún mes">Excluidos</th>
                  <th className="px-2 py-2" title="Registrados, no están en ninguna propuesta">Agregados</th>
                  <th className="px-2 py-2 text-right" title="Mismo comprobante con otro IGV o total">Monto distinto</th>
                  <th className="px-2 py-2 text-right" title="De la propuesta de este mes, registrados en otro">En otro mes</th>
                  <th className="px-4 py-2">Propuesta leída</th>
                </tr>
              </thead>
              <tbody>
                {datos.meses.map((m) => (
                  <tr key={`${m.periodo}-${m.libro}`} className="border-b border-slate-100 last:border-0">
                    <td className="whitespace-nowrap px-4 py-2 font-semibold text-ink">{textoPeriodo(m.periodo)}</td>
                    <td className="px-2 py-2 text-slate-600">{LIBRO[m.libro]}</td>
                    {m.comparable ? (
                      <>
                        <td className="whitespace-nowrap px-2 py-2 text-right tabular-nums">
                          {CANTIDAD.format(m.propuesta.cantidad)}
                          <div className="text-xs text-slate-500">IGV {soles(m.propuesta.igv)}</div>
                        </td>
                        <td className="whitespace-nowrap px-2 py-2 text-right tabular-nums">
                          {CANTIDAD.format(m.registrado.cantidad)}
                          <div className={`text-xs ${Math.abs(m.registrado.igv - m.propuesta.igv) > 1 ? "font-semibold text-amber-800" : "text-slate-500"}`}>
                            IGV {soles(m.registrado.igv)}
                          </div>
                        </td>
                        <td className="whitespace-nowrap px-2 py-2">
                          <Cantidad c={m.excluidos} tono={m.libro === "RVIE" ? "text-red-700" : "text-ink"} />
                        </td>
                        <td className="whitespace-nowrap px-2 py-2"><Cantidad c={m.agregados} /></td>
                        <td className="px-2 py-2 text-right tabular-nums">{m.distintos ? CANTIDAD.format(m.distintos) : <span className="text-slate-300">—</span>}</td>
                        <td className="px-2 py-2 text-right tabular-nums text-slate-600">{m.en_otro_mes ? CANTIDAD.format(m.en_otro_mes) : <span className="text-slate-300">—</span>}</td>
                        <td className="whitespace-nowrap px-4 py-2 text-xs text-slate-500">{m.propuesta_leida_en ? fechaHora(m.propuesta_leida_en) : "—"}</td>
                      </>
                    ) : (
                      <td colSpan={7} className="px-2 py-2 text-xs text-slate-500">
                        <span className="tabular-nums">Registrado: {CANTIDAD.format(m.registrado.cantidad)} · IGV {soles(m.registrado.igv)}.</span>{" "}
                        {m.propuesta_error
                          ? `SUNAT no dio la propuesta (${m.propuesta_error}); se vuelve a intentar en ${datos.dias_refresco} días.`
                          : "La propuesta de este mes todavía no se lee: la trae la lectura de la tarde."}
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}

      <div className="mt-6 flex flex-wrap items-center gap-2">
        <h3 className="mr-2 font-heading text-base font-bold text-ink">Cambios después de presentar</h3>
        {FILTROS.map((f) => (
          <button
            key={f.id || "todos"}
            onClick={() => setCambio(f.id)}
            className={`rounded-full px-3 py-1 text-xs font-semibold transition-colors ${
              cambio === f.id ? "bg-accent text-white" : "bg-white text-slate-600 ring-1 ring-slate-200 hover:text-accent"
            }`}
          >
            {f.texto}
          </button>
        ))}
        <select value={libro} onChange={(e) => setLibro(e.target.value)} className={`ml-auto ${SELECT}`} aria-label="Libro">
          <option value="">Ventas y compras</option>
          <option value="RVIE">Ventas</option>
          <option value="RCE">Compras</option>
        </select>
      </div>
      {datos.cambios_total > datos.cambios.length && (
        <p className="mt-1 text-xs text-slate-500">
          Se muestran los {CANTIDAD.format(datos.cambios.length)} más recientes de {CANTIDAD.format(datos.cambios_total)}.
        </p>
      )}
      {cambios.length === 0 ? (
        <p className="mt-3 rounded-xl border border-dashed border-slate-300 bg-white px-4 py-6 text-center text-sm text-slate-500">
          {datos.cambios_total
            ? "Ningún cambio con este filtro."
            : "Sin cambios todavía. Se anotan cada vez que se vuelve a leer un mes ya presentado y algo cambió (rectificaciones, comprobantes que llegan tarde)."}
        </p>
      ) : (
        <div className="mt-2 overflow-x-auto rounded-xl border border-slate-200 bg-white">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-slate-200 bg-slate-50 text-left text-xs font-semibold text-slate-500">
                <th className="px-4 py-2">Detectado</th>
                <th className="px-2 py-2">Mes</th>
                <th className="px-2 py-2">Versión</th>
                <th className="px-2 py-2">Cambio</th>
                <th className="px-2 py-2">Comprobante</th>
                <th className="px-2 py-2">Antes</th>
                <th className="px-4 py-2">Después</th>
              </tr>
            </thead>
            <tbody>
              {cambios.map((c) => {
                const t = CAMBIO[c.cambio] || CAMBIO.masivo;
                return (
                  <tr key={c.id} className="border-b border-slate-100 align-top last:border-0">
                    <td className="whitespace-nowrap px-4 py-2 text-xs text-slate-500">{fechaHora(c.detectado_en)}</td>
                    <td className="whitespace-nowrap px-2 py-2 text-xs">
                      <span className="font-semibold text-ink">{textoPeriodo(c.periodo)}</span>
                      <div className="text-slate-500">{LIBRO[c.libro]}</div>
                    </td>
                    <td className="px-2 py-2 text-xs text-slate-600">{VERSION[c.fuente] || c.fuente}</td>
                    <td className="px-2 py-2">
                      <span className={`inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-semibold ${t.chip}`}>
                        <t.Icono size={11} /> {t.texto}
                      </span>
                    </td>
                    {c.cambio === "masivo" ? (
                      <td colSpan={3} className="px-2 py-2 text-xs text-slate-600">
                        {Object.entries(c.despues || {})
                          .map(([k, n]) => `${CANTIDAD.format(n)} ${k}${n === 1 ? "" : "s"}`)
                          .join(", ")}{" "}
                        de una sola vez: probablemente SUNAT cambió el formato del archivo. Revisa el mes en el registro.
                      </td>
                    ) : (
                      <>
                        <td className="px-2 py-2">
                          <div className="whitespace-nowrap font-semibold text-ink">
                            {c.tipo ? `${c.tipo} · ` : ""}{c.serie}-{c.numero}
                          </div>
                          <div className="max-w-[16rem] truncate text-xs text-slate-500" title={c.nombre}>{c.nombre || c.doc}</div>
                        </td>
                        <td className="whitespace-nowrap px-2 py-2 text-xs text-slate-600">
                          <Montos m={c.antes} conMes={c.antes && c.despues && c.antes.periodo !== c.despues.periodo} />
                        </td>
                        <td className="whitespace-nowrap px-4 py-2 text-xs text-ink">
                          <Montos m={c.despues} conMes={c.antes && c.despues && c.antes.periodo !== c.despues.periodo} />
                        </td>
                      </>
                    )}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
