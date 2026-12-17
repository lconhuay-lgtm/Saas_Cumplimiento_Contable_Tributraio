"use client";
import { useEffect, useMemo, useState } from "react";
import { AlertOctagon, AlertTriangle, CheckCircle2, Info, Loader2, RotateCcw, ShieldCheck } from "lucide-react";
import { ChipsArchivos } from "../../../components/ArchivosComprobante";
import { api } from "../../../lib/api";
import { BOTON, CANTIDAD, SELECT } from "../../../lib/comprobantes";
import { textoPeriodo } from "../../../lib/liquidacion";
import { fechaHora, soles } from "../../../lib/sire";

// Modulo SIRE, fase C (PLAN_MODULO_SIRE.md, 4.1 y 4.3): lo que SUNAT puede observar en el
// registro de la empresa, calculado con los datos que ya tenemos (app/hallazgos_sire.py).
// El responsable marca cada uno Corregido, Justificado (con motivo) o No aplica; si deja de
// cumplirse (se corrigio en SUNAT), queda "resuelto solo".

export const GRAVEDAD = {
  alta: { texto: "Alta", chip: "bg-red-50 text-red-700 ring-1 ring-red-200", Icono: AlertOctagon },
  media: { texto: "Media", chip: "bg-amber-50 text-amber-800 ring-1 ring-amber-200", Icono: AlertTriangle },
  baja: { texto: "Baja", chip: "bg-slate-100 text-slate-600 ring-1 ring-slate-200", Icono: Info },
};

const ESTADO = {
  corregido: { texto: "Corregido", chip: "bg-emerald-50 text-emerald-700" },
  justificado: { texto: "Justificado", chip: "bg-sky-50 text-sky-700" },
  no_aplica: { texto: "No aplica", chip: "bg-slate-100 text-slate-600" },
};

// Primero lo que afecta el credito fiscal; la bancarizacion (recordatorio) al final.
// H2 / H3 (fase D): propuesta de SUNAT vs registrado y credito por anotar.
// Fase E: P1-P5 (padrones publicos de SUNAT) y H6 (tipo de cambio), entre los de la misma gravedad tipica.
const ORDEN_TIPOS = ["H1", "P5", "P1", "H8", "H2", "H3", "H6", "H9", "H10", "H4", "H7", "P2", "P3", "H5", "P4"];

const FILTROS = [
  { id: "abiertos", texto: "Por revisar" },
  { id: "revisados", texto: "Revisados" },
  { id: "resueltos", texto: "Resueltos solos" },
  { id: "todos", texto: "Todos" },
];

function grupoEstado(h) {
  if (!h.vigente) return "resueltos";
  return h.estado === "abierto" ? "abiertos" : "revisados";
}

function textoPadrones(padrones) {
  const reducido = padrones?.reducido;
  if (!reducido?.leido_en) {
    return "Los padrones de SUNAT (no habidos, agentes, SSCO) aún no se han leído: se leen cada madrugada.";
  }
  const fallas = Object.entries(padrones).filter(([, p]) => p.error).length;
  const texto = `Padrones de SUNAT leídos el ${fechaHora(reducido.leido_en)}${fallas ? ` (${fallas} no se pudieron leer la última vez)` : ""}`;
  return texto.endsWith(".") ? texto : `${texto}.`;
}

export default function Hallazgos({ empresaId, anio, onIrAlMes, onError, onVerPdf, onCambio }) {
  const [datos, setDatos] = useState(null);
  const [error, setError] = useState("");
  const [filtro, setFiltro] = useState("abiertos");
  const [mes, setMes] = useState("");

  useEffect(() => {
    setDatos(null);
    setError("");
    api
      .hallazgosSire(empresaId, anio)
      .then((d) => {
        setDatos(d);
        onCambio(); // recien recalculados: el numero de la pestana se pone al dia
      })
      .catch((err) => setError(err.message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [empresaId, anio]);

  const lista = datos?.hallazgos || [];
  const cuentas = useMemo(() => {
    const c = { abiertos: 0, revisados: 0, resueltos: 0, todos: lista.length, monto: 0, altas: 0 };
    lista.forEach((h) => {
      c[grupoEstado(h)] += 1;
      if (grupoEstado(h) === "abiertos") {
        if (h.gravedad !== "baja") c.monto += h.monto;
        if (h.gravedad === "alta") c.altas += 1;
      }
    });
    return c;
  }, [lista]);
  const meses = useMemo(() => [...new Set(lista.map((h) => h.periodo))].sort(), [lista]);
  const visibles = lista.filter((h) => (filtro === "todos" || grupoEstado(h) === filtro) && (!mes || h.periodo === mes));
  const grupos = ORDEN_TIPOS.map((t) => ({ tipo: t, filas: visibles.filter((h) => h.tipo === t) })).filter((g) => g.filas.length);
  const conPdf = lista
    .map((h) => h.comprobante)
    .filter((c) => c && c.archivos.some((a) => a.tipo === "pdf" && a.estado === "ok"));

  function actualizar(nuevo) {
    setDatos((d) => ({ ...d, hallazgos: d.hallazgos.map((h) => (h.id === nuevo.id ? nuevo : h)) }));
    onCambio();
  }

  if (error) return <div className="mt-5 rounded-lg border border-red-100 bg-red-50 px-3 py-2.5 text-sm text-red-600">{error}</div>;
  if (!datos) return <p className="mt-6 text-sm text-slate-500">Revisando el registro...</p>;

  const r = datos.reglas;
  return (
    <div className="mt-5">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {[
          ["Por revisar", CANTIDAD.format(cuentas.abiertos), cuentas.abiertos ? "text-ink" : "text-emerald-700", `hallazgos de ${datos.anio}`],
          ["Gravedad alta", CANTIDAD.format(cuentas.altas), cuentas.altas ? "text-red-700" : "text-ink", "afectan el crédito fiscal"],
          ["Monto en riesgo", `S/ ${soles(cuentas.monto)}`, "text-ink", "IGV o importe, sin los de gravedad baja"],
          ["Revisados", CANTIDAD.format(cuentas.revisados + cuentas.resueltos), "text-ink", `${CANTIDAD.format(cuentas.resueltos)} resueltos solos`],
        ].map(([titulo, valor, tono, nota]) => (
          <div key={titulo} className="rounded-xl border border-slate-200 bg-white px-4 py-3">
            <div className="text-xs font-semibold text-slate-500">{titulo}</div>
            <div className={`mt-0.5 font-heading text-2xl font-bold tabular-nums ${tono}`}>{valor}</div>
            <div className="text-xs text-slate-500">{nota}</div>
          </div>
        ))}
      </div>

      <p className="mt-3 flex items-start gap-2 rounded-lg bg-slate-50 px-3 py-2 text-xs text-slate-600 ring-1 ring-slate-200">
        <Info size={14} className="mt-0.5 shrink-0" />
        <span>
          Reglas por validar con el contador: boletas desde S/ {CANTIDAD.format(r.boleta_identificar_desde)}, bancarización desde
          S/ {CANTIDAD.format(r.bancarizacion_soles)} o US$ {CANTIDAD.format(r.bancarizacion_dolares)}, diferencias con el 0621
          desde S/ {CANTIDAD.format(r.tolerancia_declarado)}, crédito fiscal anotable hasta {r.plazo_credito_meses} meses
          después de la emisión (gravedad alta con {r.aviso_credito_meses} o menos por delante), diferencias con la propuesta
          desde S/ {CANTIDAD.format(r.tolerancia_propuesta)}, retención del {CANTIDAD.format((r.tasa_retencion || 0) * 100)} %
          en compras de más de S/ {CANTIDAD.format(r.retencion_desde)}, tipo de cambio con diferencias desde{" "}
          {r.tolerancia_tipo_cambio}. {textoPadrones(datos.padrones)}{" "}
          El estado en SUNAT de cada comprobante sale del módulo Comprobantes
          {datos.archivos_visibles ? "." : " y necesita la Clave SOL validada: sin ella no se revisan los anulados."}
        </span>
      </p>

      <div className="mt-4 flex flex-wrap items-center gap-2">
        {FILTROS.map((f) => (
          <button
            key={f.id}
            onClick={() => setFiltro(f.id)}
            className={`rounded-full px-3 py-1 text-xs font-semibold transition-colors ${
              filtro === f.id ? "bg-accent text-white" : "bg-white text-slate-600 ring-1 ring-slate-200 hover:text-accent"
            }`}
          >
            {f.texto} · {cuentas[f.id]}
          </button>
        ))}
        <select value={mes} onChange={(e) => setMes(e.target.value)} className={`ml-auto ${SELECT}`} aria-label="Mes">
          <option value="">Todos los meses</option>
          {meses.map((p) => (
            <option key={p} value={p}>{textoPeriodo(p)}</option>
          ))}
        </select>
      </div>

      {!grupos.length && (
        <div className="mt-6 flex items-center gap-3 rounded-xl border border-slate-200 bg-white px-5 py-6 text-sm text-slate-600">
          <ShieldCheck size={22} className="text-emerald-600" />
          {filtro === "abiertos" ? "No hay hallazgos por revisar con estos filtros." : "No hay hallazgos con estos filtros."}
        </div>
      )}

      {grupos.map(({ tipo, filas }) => (
        <section key={tipo} className="mt-5 overflow-hidden rounded-xl border border-slate-200 bg-white">
          <div className="border-b border-slate-100 px-4 py-3">
            <h3 className="font-heading text-base font-bold text-ink">
              {datos.tipos[tipo]?.titulo} <span className="ml-1 text-sm font-semibold text-slate-400">{filas.length}</span>
            </h3>
            <p className="mt-0.5 max-w-4xl text-xs text-slate-500">{datos.tipos[tipo]?.explicacion}</p>
          </div>
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-slate-100 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
                <th className="w-24 px-4 py-2">Gravedad</th>
                <th className="w-24 px-2 py-2">Mes</th>
                <th className="px-2 py-2">Detalle</th>
                <th className="w-28 px-2 py-2 text-right">En riesgo</th>
                <th className="w-32 px-2 py-2">Archivos</th>
                <th className="w-[300px] px-4 py-2">Revisión</th>
              </tr>
            </thead>
            <tbody>
              {filas.map((h) => (
                <Fila
                  key={h.id}
                  empresaId={empresaId}
                  h={h}
                  puedeRevisar={datos.puede_revisar}
                  onIrAlMes={onIrAlMes}
                  onError={onError}
                  onVerPdf={(c) => onVerPdf(conPdf, c)}
                  onRevisado={actualizar}
                />
              ))}
            </tbody>
          </table>
        </section>
      ))}
    </div>
  );
}

function Fila({ empresaId, h, puedeRevisar, onIrAlMes, onError, onVerPdf, onRevisado }) {
  const [justificando, setJustificando] = useState(false);
  const [motivo, setMotivo] = useState("");
  const [guardando, setGuardando] = useState("");
  const g = GRAVEDAD[h.gravedad] || GRAVEDAD.baja;

  async function revisar(estado, texto = "") {
    setGuardando(estado);
    try {
      onRevisado(await api.revisarHallazgoSire(empresaId, h.id, estado, texto));
      setJustificando(false);
      setMotivo("");
    } catch (err) {
      onError(err.message);
    } finally {
      setGuardando("");
    }
  }

  const estado = ESTADO[h.estado];
  return (
    <tr className={`border-b border-slate-100 align-top last:border-0 ${h.vigente ? "" : "opacity-70"}`}>
      <td className="px-4 py-2.5">
        <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold ${g.chip}`}>
          <g.Icono size={11} /> {g.texto}
        </span>
      </td>
      <td className="px-2 py-2.5">
        {h.libro && h.car ? (
          <button onClick={() => onIrAlMes(h.periodo, h.libro)} className="text-xs font-semibold text-accent hover:underline">
            {textoPeriodo(h.periodo)}
          </button>
        ) : (
          <span className="text-xs text-slate-600">{textoPeriodo(h.periodo)}</span>
        )}
      </td>
      <td className="px-2 py-2.5 text-ink">
        {h.descripcion}
        {h.tipo === "H10" && (
          <table className="mt-1.5 text-xs text-slate-600">
            <tbody>
              {(h.detalle.diferencias || []).map((d) => (
                <tr key={d.concepto}>
                  <td className="pr-3">{d.concepto}</td>
                  <td className="pr-3 text-right tabular-nums">SIRE {soles(d.registrado)}</td>
                  <td className="pr-3 text-right tabular-nums">0621 {soles(d.declarado)}</td>
                  <td className={`text-right font-semibold tabular-nums ${d.diferencia < 0 ? "text-red-700" : "text-ink"}`}>
                    {d.diferencia > 0 ? "+" : ""}{soles(d.diferencia)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </td>
      <td className="whitespace-nowrap px-2 py-2.5 text-right tabular-nums text-ink">{h.monto ? soles(h.monto) : "—"}</td>
      <td className="px-2 py-2.5">
        {h.comprobante ? (
          <ChipsArchivos empresaId={empresaId} c={h.comprobante} onError={onError} onVerPdf={onVerPdf} />
        ) : (
          <span className="text-xs text-slate-300">—</span>
        )}
      </td>
      <td className="px-4 py-2.5 text-xs">
        {!h.vigente && (
          <div className="mb-1 inline-flex items-center gap-1 font-semibold text-emerald-700">
            <CheckCircle2 size={13} /> Resuelto solo{h.resuelto_en ? ` el ${fechaHora(h.resuelto_en)}` : ""}
          </div>
        )}
        {estado ? (
          <div>
            <span className={`rounded-full px-2 py-0.5 font-semibold ${estado.chip}`}>{estado.texto}</span>
            <span className="ml-1.5 text-slate-500">
              {h.revisado_por}{h.revisado_en ? `, ${fechaHora(h.revisado_en)}` : ""}
            </span>
            {h.motivo && <p className="mt-1 text-slate-600">“{h.motivo}”</p>}
            {puedeRevisar && (
              <button onClick={() => revisar("abierto")} disabled={Boolean(guardando)} className="mt-1 inline-flex items-center gap-1 font-semibold text-slate-500 hover:text-accent">
                <RotateCcw size={12} /> Volver a revisar
              </button>
            )}
          </div>
        ) : (
          h.vigente && puedeRevisar && (
            justificando ? (
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  revisar("justificado", motivo);
                }}
                className="space-y-1.5"
              >
                <textarea
                  value={motivo}
                  onChange={(e) => setMotivo(e.target.value)}
                  rows={2}
                  maxLength={500}
                  autoFocus
                  placeholder="Por qué está bien (queda registrado)"
                  className="w-full rounded-lg border border-slate-200 px-2 py-1.5 text-xs text-ink"
                />
                <div className="flex gap-1.5">
                  <button type="submit" disabled={motivo.trim().length < 5 || Boolean(guardando)} className={`${BOTON} !px-2.5 !py-1 text-xs`}>
                    {guardando === "justificado" && <Loader2 size={12} className="animate-spin" />} Guardar
                  </button>
                  <button type="button" onClick={() => setJustificando(false)} className="px-2 font-semibold text-slate-500 hover:text-ink">
                    Cancelar
                  </button>
                </div>
              </form>
            ) : (
              <div className="flex flex-wrap gap-1.5">
                <button onClick={() => revisar("corregido")} disabled={Boolean(guardando)} className={`${BOTON} !px-2.5 !py-1 text-xs`}>
                  {guardando === "corregido" && <Loader2 size={12} className="animate-spin" />} Corregido
                </button>
                <button onClick={() => setJustificando(true)} disabled={Boolean(guardando)} className={`${BOTON} !px-2.5 !py-1 text-xs`}>
                  Justificar
                </button>
                <button onClick={() => revisar("no_aplica")} disabled={Boolean(guardando)} className={`${BOTON} !px-2.5 !py-1 text-xs`}>
                  {guardando === "no_aplica" && <Loader2 size={12} className="animate-spin" />} No aplica
                </button>
              </div>
            )
          )
        )}
      </td>
    </tr>
  );
}
