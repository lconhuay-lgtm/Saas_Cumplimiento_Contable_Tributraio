"use client";
import { useEffect, useRef, useState } from "react";
import { Building2, Check, ChevronsUpDown, Loader2 } from "lucide-react";
import { api, setToken } from "../lib/api";

// Estudio en el que se esta trabajando. Una misma cuenta puede pertenecer a
// varios estudios (Mi equipo > invitar a alguien que ya tiene cuenta): con
// mas de uno, aqui se cambia. Con uno solo, solo se muestra su nombre.
export default function SelectorEstudio() {
  const [estudios, setEstudios] = useState([]);
  const [abierto, setAbierto] = useState(false);
  const [cambiando, setCambiando] = useState(null);
  const caja = useRef(null);

  useEffect(() => {
    api.misEstudios().then(setEstudios).catch(() => {});
  }, []);

  useEffect(() => {
    if (!abierto) return undefined;
    const cerrar = (e) => {
      if (caja.current && !caja.current.contains(e.target)) setAbierto(false);
    };
    const conEscape = (e) => e.key === "Escape" && setAbierto(false);
    document.addEventListener("mousedown", cerrar);
    document.addEventListener("keydown", conEscape);
    return () => {
      document.removeEventListener("mousedown", cerrar);
      document.removeEventListener("keydown", conEscape);
    };
  }, [abierto]);

  const actual = estudios.find((e) => e.actual);
  if (!actual) return null;
  const varios = estudios.length > 1;

  async function elegir(estudio) {
    if (estudio.actual) {
      setAbierto(false);
      return;
    }
    setCambiando(estudio.tenant_id);
    try {
      const { access_token } = await api.cambiarEstudio(estudio.tenant_id);
      setToken(access_token);
      // Recarga completa: cada pantalla vuelve a pedir sus datos ya en el otro estudio.
      window.location.href = "/dashboard";
    } catch (err) {
      setCambiando(null);
      alert(err.message);
    }
  }

  return (
    <div ref={caja} className="relative px-3 pb-3">
      <button
        type="button"
        onClick={() => varios && setAbierto((a) => !a)}
        className={`flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left transition-colors ${
          varios ? "bg-white/5 hover:bg-white/10" : "cursor-default"
        }`}
        title={varios ? "Cambiar de estudio" : actual.nombre}
      >
        <Building2 size={14} strokeWidth={1.75} className="shrink-0 text-slate-400" />
        <span className="min-w-0 flex-1">
          <span className="block text-[10px] font-semibold uppercase tracking-wide text-slate-500">Estudio</span>
          <span className="block truncate text-xs font-semibold text-slate-200">{actual.nombre}</span>
        </span>
        {varios && <ChevronsUpDown size={13} strokeWidth={2} className="shrink-0 text-slate-400" />}
      </button>

      {abierto && (
        <div className="absolute left-3 right-3 top-full z-50 mt-1 overflow-hidden rounded-xl border border-slate-200 bg-white py-1 shadow-soft-lg animate-fade-in-up">
          <p className="px-3 pb-1 pt-2 text-[10px] font-semibold uppercase tracking-wide text-slate-400">Tus estudios</p>
          {estudios.map((e) => (
            <button
              key={e.tenant_id}
              type="button"
              onClick={() => elegir(e)}
              disabled={!!cambiando}
              className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs hover:bg-slate-50 disabled:cursor-wait"
            >
              <span className="min-w-0 flex-1">
                <span className={`block truncate font-semibold ${e.actual ? "text-accent" : "text-ink"}`}>{e.nombre}</span>
                <span className="block text-[11px] text-slate-400">{e.rol === "admin" ? "Administrador" : "Usuario"}</span>
              </span>
              {cambiando === e.tenant_id ? (
                <Loader2 size={13} strokeWidth={2} className="animate-spin text-slate-400" />
              ) : (
                e.actual && <Check size={14} strokeWidth={2.5} className="text-accent" />
              )}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
