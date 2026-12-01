"use client";
import { useMemo, useState } from "react";
import { Check, Search, X } from "lucide-react";
import FiltroDigitoRuc, { coincideDigitoRuc } from "../cumplimiento/FiltroDigitoRuc";

// Elegir empresas para la cartera de una persona: busqueda por razon social o
// RUC (sin importar tildes ni mayusculas), ultimo digito del RUC, "sin
// asignar" y "seleccionadas", y marcar de una vez todo lo que se ve. Cada
// empresa muestra quien la tiene hoy: una empresa tiene un solo responsable,
// asi que elegirla aca la pasa a esta persona.
function normalizar(texto) {
  return String(texto || "")
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .toLowerCase();
}

const VISTAS = [
  { clave: "todas", texto: "Todas" },
  { clave: "libres", texto: "Sin asignar" },
  { clave: "elegidas", texto: "Seleccionadas" },
];

export default function SelectorEmpresas({ empresas, nombres, seleccion, onCambio, duenoId = null, alto = "max-h-72" }) {
  const [busqueda, setBusqueda] = useState("");
  const [digitos, setDigitos] = useState([]);
  const [vista, setVista] = useState("todas");
  const elegidas = useMemo(() => new Set(seleccion), [seleccion]);

  const visibles = useMemo(() => {
    const q = normalizar(busqueda.trim());
    return empresas
      .filter((e) => !q || normalizar(e.razon_social).includes(q) || String(e.ruc).includes(q))
      .filter((e) => coincideDigitoRuc(e.ruc, digitos))
      .filter((e) =>
        vista === "libres" ? !e.asignado_a_usuario_id : vista === "elegidas" ? elegidas.has(e.id) : true,
      )
      .sort((a, b) => (a.razon_social || "").localeCompare(b.razon_social || ""));
  }, [empresas, busqueda, digitos, vista, elegidas]);

  function alternar(id) {
    onCambio(elegidas.has(id) ? seleccion.filter((x) => x !== id) : [...seleccion, id]);
  }

  const todasVisiblesElegidas = visibles.length > 0 && visibles.every((e) => elegidas.has(e.id));
  function alternarVisibles() {
    const ids = new Set(visibles.map((e) => e.id));
    onCambio(todasVisiblesElegidas ? seleccion.filter((x) => !ids.has(x)) : [...new Set([...seleccion, ...ids])]);
  }

  return (
    <div className="rounded-xl border border-slate-200 bg-white">
      <div className="space-y-2.5 border-b border-slate-100 p-3">
        <div className="relative">
          <Search size={15} strokeWidth={2} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
          <input
            value={busqueda}
            onChange={(e) => setBusqueda(e.target.value)}
            placeholder="Busca por razón social o RUC"
            className="w-full rounded-lg border border-slate-200 bg-slate-50/60 py-2 pl-9 pr-8 text-sm text-ink outline-none transition-all focus:border-accent focus:bg-white focus:ring-4 focus:ring-accent-light"
          />
          {busqueda && (
            <button
              type="button"
              onClick={() => setBusqueda("")}
              className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600"
              aria-label="Borrar búsqueda"
            >
              <X size={13} strokeWidth={2} />
            </button>
          )}
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="inline-flex rounded-lg bg-slate-100 p-0.5">
            {VISTAS.map((v) => (
              <button
                key={v.clave}
                type="button"
                onClick={() => setVista(v.clave)}
                className={`rounded-md px-2.5 py-1 text-xs font-semibold transition-all ${
                  vista === v.clave ? "bg-white text-ink shadow-sm" : "text-slate-500 hover:text-slate-700"
                }`}
              >
                {v.texto}
                {v.clave === "elegidas" && seleccion.length > 0 ? ` (${seleccion.length})` : ""}
              </button>
            ))}
          </div>
          <FiltroDigitoRuc digitos={digitos} onCambio={setDigitos} />
        </div>
      </div>

      <div className="flex items-center justify-between gap-2 px-3 py-2 text-xs text-slate-500">
        <span>
          {visibles.length} de {empresas.length} · <b className="text-ink">{seleccion.length}</b> seleccionada
          {seleccion.length === 1 ? "" : "s"}
        </span>
        {visibles.length > 0 && (
          <button type="button" onClick={alternarVisibles} className="font-semibold text-accent hover:underline">
            {todasVisiblesElegidas ? "Desmarcar las que se ven" : `Marcar las ${visibles.length} que se ven`}
          </button>
        )}
      </div>

      <ul className={`${alto} overflow-y-auto border-t border-slate-100`}>
        {visibles.length === 0 && (
          <li className="px-3 py-8 text-center text-sm text-slate-400">Ninguna empresa coincide con la búsqueda.</li>
        )}
        {visibles.map((e) => {
          const ok = elegidas.has(e.id);
          const otro = e.asignado_a_usuario_id && e.asignado_a_usuario_id !== duenoId ? nombres[e.asignado_a_usuario_id] : null;
          return (
            <li key={e.id}>
              <button
                type="button"
                onClick={() => alternar(e.id)}
                className={`flex w-full items-center gap-3 px-3 py-2 text-left transition-colors ${
                  ok ? "bg-accent-light/60 hover:bg-accent-light" : "hover:bg-slate-50"
                }`}
              >
                <span
                  className={`flex h-4 w-4 shrink-0 items-center justify-center rounded border transition-colors ${
                    ok ? "border-accent bg-accent text-white" : "border-slate-300 bg-white"
                  }`}
                >
                  {ok && <Check size={11} strokeWidth={3} />}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-medium text-ink">{e.razon_social || e.ruc}</span>
                  <span className="block text-[11px] tabular-nums text-slate-400">{e.ruc}</span>
                </span>
                {otro ? (
                  <span
                    className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                      ok ? "bg-amber-100 text-amber-800" : "bg-slate-100 text-slate-500"
                    }`}
                    title={ok ? `Al guardar deja de estar con ${otro}` : `Hoy la tiene ${otro}`}
                  >
                    {ok ? `pasa de ${otro}` : `con ${otro}`}
                  </span>
                ) : (
                  !e.asignado_a_usuario_id && (
                    <span className="shrink-0 rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-semibold text-emerald-700">
                      libre
                    </span>
                  )
                )}
              </button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
