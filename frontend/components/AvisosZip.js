"use client";
// Aviso abajo a la derecha cuando termina de armarse un ZIP de comprobantes
// (varios meses, un año o todas las empresas), en cualquier pantalla. Lo
// muestra TrabajosContext, que sigue esos ZIP aunque se cierre la ventana.
import { useState } from "react";
import { AlertTriangle, CheckCircle2, Download, Loader2, X } from "lucide-react";
import { api } from "../lib/api";
import { CANTIDAD, guardarComo, megas, rangoDelZip } from "../lib/comprobantes";

function AvisoZip({ aviso, onCerrar }) {
  const { zip } = aviso;
  const [bajando, setBajando] = useState(null); // null | {recibidos, total}
  const [hecho, setHecho] = useState(false);
  const [error, setError] = useState("");
  const listo = zip.estado === "listo";

  async function descargar() {
    setError("");
    setBajando({ recibidos: 0, total: zip.tamano || null });
    try {
      const pedir = aviso.tipo === "zip_masivo" ? api.zipMasivoComprobantes : (p) => api.zipAnualComprobantes(aviso.id, p);
      const r = await pedir((recibidos, total) => setBajando({ recibidos, total }));
      guardarComo(r.url, zip.nombre || "Comprobantes.zip");
      setHecho(true);
      setTimeout(onCerrar, 8000);
    } catch (err) {
      setError(err.message);
    } finally {
      setBajando(null);
    }
  }

  let icono = <CheckCircle2 size={20} className="mt-0.5 shrink-0 text-emerald-600" />;
  let titulo = hecho ? "Descarga lista" : "Tu ZIP de comprobantes está listo";
  let borde = "border-emerald-200";
  if (zip.estado === "vacio") {
    icono = <AlertTriangle size={20} className="mt-0.5 shrink-0 text-amber-500" />;
    titulo = "El ZIP no tenía archivos";
    borde = "border-amber-200";
  } else if (zip.estado === "error") {
    icono = <AlertTriangle size={20} className="mt-0.5 shrink-0 text-red-500" />;
    titulo = "No se pudo preparar el ZIP";
    borde = "border-red-200";
  }

  const porcentaje = bajando?.total ? Math.min(100, Math.floor((bajando.recibidos * 100) / bajando.total)) : null;
  return (
    <div className={`pointer-events-auto flex w-96 max-w-full items-start gap-3 rounded-xl border bg-white px-4 py-3 shadow-soft-lg animate-fade-in-up ${borde}`}>
      {icono}
      <div className="min-w-0 flex-1 text-sm">
        <p className="font-semibold text-ink">{titulo}</p>
        <p className="text-xs text-slate-500">
          {aviso.nombre} · {rangoDelZip(zip)}
          {listo && ` · ${CANTIDAD.format(zip.archivos || 0)} archivos · ${megas(zip.tamano || 0)}`}
        </p>
        {zip.estado === "vacio" && <p className="mt-1 text-xs text-slate-600">Todavía no hay archivos de ese tipo traídos de SUNAT en ese periodo.</p>}
        {zip.estado === "error" && <p className="mt-1 text-xs text-slate-600">Vuelve a pedirlo desde “Descargar”.</p>}
        {hecho && <p className="mt-1 break-all text-xs text-emerald-700">Se guardó en tu carpeta de Descargas: {zip.nombre}</p>}
        {error && <p className="mt-1 text-xs text-red-600">{error}</p>}
        {listo && !hecho && (
          <button
            onClick={descargar}
            disabled={!!bajando}
            className="mt-2 inline-flex items-center gap-1.5 rounded-lg bg-accent px-3 py-1.5 text-xs font-semibold text-white shadow-soft transition-colors hover:bg-accent-dark disabled:opacity-70"
          >
            {bajando ? <Loader2 size={13} className="animate-spin" /> : <Download size={13} strokeWidth={2} />}
            {bajando ? (porcentaje != null ? `Descargando ${porcentaje} %` : "Descargando...") : "Descargar ZIP"}
          </button>
        )}
      </div>
      <button onClick={onCerrar} className="rounded p-0.5 text-slate-400 hover:text-ink" aria-label="Cerrar aviso">
        <X size={14} />
      </button>
    </div>
  );
}

export default function AvisosZip({ avisos, onCerrar }) {
  if (!avisos.length) return null;
  return (
    <div className="pointer-events-none fixed bottom-6 right-6 z-[70] flex flex-col items-end gap-3">
      {avisos.map((a) => (
        <AvisoZip key={`${a.tipo}:${a.id}:${a.zip.creado || ""}`} aviso={a} onCerrar={() => onCerrar(a)} />
      ))}
    </div>
  );
}
