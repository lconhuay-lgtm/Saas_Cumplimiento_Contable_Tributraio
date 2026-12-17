"use client";
import { useState } from "react";
import Link from "next/link";
import { AlertTriangle, Ban, BookOpen, CheckCircle2, KeyRound, Loader2, PlugZap, RefreshCw, Undo2 } from "lucide-react";
import { api } from "../../../lib/api";
import { BOTON, PRIMARIO } from "../../../lib/comprobantes";
import { textoPeriodo } from "../../../lib/liquidacion";
import { MESES_CORTOS, fechaHora } from "../../../lib/sire";

// Modulo SIRE, fase B (cobertura): conectar la API del SIRE de la empresa desde aqui
// (las mismas rutas de la Liquidacion, que no exigen activarla) y, ya conectada, ver
// cuantos meses del año estan leidos y pedir "Leer ahora".

const PASOS = [
  "En el Menú SOL de la empresa: Credenciales de API SUNAT › Gestión Credenciales de API SUNAT.",
  "Registra la aplicación \"Anzen Sol\" (URL https://anzensol.lckadvisors.com) y marca el servicio del SIRE.",
  "SUNAT muestra el ID (client_id) y la clave (client_secret): cópialos.",
  "Pégalos aquí y pulsa Guardar y probar.",
];

function mesCorto(periodo) {
  return MESES_CORTOS[Number(periodo.slice(5, 7)) - 1];
}

/**
 * Empresas que no llevan SIRE (persona natural en el Nuevo RUS, sin obligacion): el responsable la
 * marca con su motivo y sale del panel; los robots no le leen el SIRE. Se puede volver a incluir.
 */
export function SinSire({ resumen, onCambio }) {
  const [abierto, setAbierto] = useState(false);
  const [motivo, setMotivo] = useState(resumen.sugerir_sin_sire ? "SUNAT no le lista periodos del SIRE" : "");
  const [trabajando, setTrabajando] = useState(false);
  const [error, setError] = useState("");
  const marcada = resumen.sin_sire;

  async function cambiar(sinSire) {
    setTrabajando(true);
    setError("");
    try {
      await api.marcarSinSire(resumen.empresa_id, sinSire, motivo.trim());
      setAbierto(false);
      onCambio();
    } catch (err) {
      setError(err.message);
    } finally {
      setTrabajando(false);
    }
  }

  if (marcada) {
    return (
      <div className="mt-5 flex flex-wrap items-start gap-3 rounded-xl border border-slate-200 bg-white px-5 py-4">
        <Ban size={20} className="mt-0.5 shrink-0 text-slate-500" />
        <div className="min-w-0 flex-1 text-sm">
          <div className="font-semibold text-ink">Esta empresa no lleva SIRE</div>
          <p className="mt-0.5 text-slate-600">
            “{marcada.motivo}”{marcada.por ? ` · marcó ${marcada.por}` : ""}{marcada.en ? `, ${fechaHora(marcada.en)}` : ""}. No aparece
            en el panel del SIRE (solo con el filtro “No llevan SIRE”) y los robots no le leen el SIRE.
          </p>
          {error && <p className="mt-1 text-xs text-red-600">{error}</p>}
        </div>
        {resumen.puede_trabajar && (
          <button onClick={() => cambiar(false)} disabled={trabajando} className={BOTON}>
            {trabajando ? <Loader2 size={15} className="animate-spin" /> : <Undo2 size={15} />} Volver a incluir
          </button>
        )}
      </div>
    );
  }

  if (!resumen.puede_trabajar) return null;
  return (
    <div className={`mt-3 rounded-xl px-4 py-3 text-sm ${resumen.sugerir_sin_sire ? "bg-sky-50 ring-1 ring-sky-200" : "bg-slate-50 ring-1 ring-slate-200"}`}>
      <div className="flex flex-wrap items-center gap-2">
        <span className={resumen.sugerir_sin_sire ? "text-sky-900" : "text-slate-600"}>
          {resumen.sugerir_sin_sire
            ? "SUNAT no le lista ningún periodo del SIRE (lo consultó el robot de Cumplimiento con la clave SOL): probablemente no está obligada."
            : "¿Esta empresa no lleva SIRE? (persona natural en el Nuevo RUS, por ejemplo)"}
        </span>
        {!abierto && (
          <button onClick={() => setAbierto(true)} className="ml-auto inline-flex items-center gap-1 text-xs font-semibold text-accent hover:underline">
            <Ban size={13} /> Marcar que no lleva SIRE
          </button>
        )}
      </div>
      {abierto && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            cambiar(true);
          }}
          className="mt-2 flex flex-wrap items-center gap-2"
        >
          <input
            value={motivo}
            onChange={(e) => setMotivo(e.target.value)}
            maxLength={200}
            placeholder="Motivo (por ejemplo: Nuevo RUS)"
            className="min-w-[260px] flex-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-sm"
            autoFocus
          />
          <button type="submit" disabled={trabajando || motivo.trim().length < 5} className={PRIMARIO}>
            {trabajando ? <Loader2 size={15} className="animate-spin" /> : null} Guardar
          </button>
          <button type="button" onClick={() => setAbierto(false)} className={BOTON}>Cancelar</button>
        </form>
      )}
      {error && <p className="mt-1 text-xs text-red-600">{error}</p>}
    </div>
  );
}

/** Para las empresas cuyo SIRE no se lee: pasos, credenciales y prueba de conexión. */
export function ConectarSire({ resumen, onCambio }) {
  const [clientId, setClientId] = useState("");
  const [secreto, setSecreto] = useState("");
  const [trabajando, setTrabajando] = useState("");
  const [mensaje, setMensaje] = useState(null); // { ok, texto }

  async function probar() {
    setTrabajando("probar");
    setMensaje(null);
    try {
      const r = await api.probarApiSire(resumen.empresa_id);
      const ok = r.estado !== "api_error" && r.estado !== "sin_probar";
      setMensaje({ ok, texto: r.api_mensaje || (ok ? "Conectado." : "SUNAT no aceptó las credenciales.") });
      onCambio();
    } catch (err) {
      setMensaje({ ok: false, texto: err.message });
    } finally {
      setTrabajando("");
    }
  }

  async function guardarYProbar(e) {
    e.preventDefault();
    setTrabajando("guardar");
    setMensaje(null);
    try {
      await api.guardarApiSire(resumen.empresa_id, clientId.trim(), secreto.trim());
      setClientId("");
      setSecreto("");
    } catch (err) {
      setMensaje({ ok: false, texto: err.message });
      setTrabajando("");
      return;
    }
    await probar();
  }

  const puedeProbar = resumen.tiene_api && resumen.puede_trabajar && resumen.tiene_clave_sol;
  return (
    <div className="mt-5 rounded-xl border border-slate-200 bg-white">
      <div className="flex items-start gap-3 border-b border-slate-100 px-5 py-4">
        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-accent-light text-accent">
          <PlugZap size={20} strokeWidth={1.75} />
        </span>
        <div className="min-w-0 flex-1">
          <h2 className="font-heading text-lg font-bold text-ink">Conectar el SIRE de esta empresa</h2>
          <p className="text-sm text-slate-600">
            Con las credenciales de la API del SIRE se leen sus ventas y compras cada día y se traen los PDF de sus comprobantes.
            No hace falta activar la Liquidación en vivo. Mientras tanto se ve su estado de presentación.
          </p>
        </div>
      </div>
      <div className="grid gap-5 px-5 py-4 lg:grid-cols-2">
        <div>
          <ol className="list-decimal space-y-1.5 pl-5 text-sm text-slate-700">
            {PASOS.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ol>
          <Link href="/liquidacion/guia" target="_blank" className="mt-3 inline-flex items-center gap-1.5 text-sm font-semibold text-accent hover:underline">
            <BookOpen size={15} /> Guía completa para el cliente (para imprimir o enviar)
          </Link>
        </div>
        <div className="space-y-3">
          {!resumen.tiene_clave_sol && (
            <p className="flex items-start gap-2 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800">
              <AlertTriangle size={15} className="mt-0.5 shrink-0" />
              La empresa no tiene Clave SOL guardada: la API del SIRE la necesita junto con las credenciales.
            </p>
          )}
          {resumen.api_estado === "error" && (
            <p className="flex items-start gap-2 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">
              <AlertTriangle size={15} className="mt-0.5 shrink-0" />
              <span>
                La última prueba falló{resumen.api_probado_en ? ` (${fechaHora(resumen.api_probado_en)})` : ""}: {resumen.api_mensaje}
              </span>
            </p>
          )}
          {resumen.api_estado === "sin_probar" && resumen.tiene_api && (
            <p className="rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800">Hay credenciales guardadas que todavía no se probaron.</p>
          )}

          {resumen.puede_editar_api ? (
            <form onSubmit={guardarYProbar} className="space-y-2">
              <label className="block text-xs font-semibold text-slate-600">
                ID de la aplicación (client_id)
                <input
                  value={clientId}
                  onChange={(e) => setClientId(e.target.value)}
                  autoComplete="off"
                  className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm font-normal text-ink"
                  placeholder={resumen.tiene_api ? "Para reemplazar las guardadas" : ""}
                />
              </label>
              <label className="block text-xs font-semibold text-slate-600">
                Clave de la aplicación (client_secret)
                <input
                  type="password"
                  value={secreto}
                  onChange={(e) => setSecreto(e.target.value)}
                  autoComplete="new-password"
                  className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm font-normal text-ink"
                />
              </label>
              <div className="flex flex-wrap gap-2">
                <button
                  type="submit"
                  disabled={Boolean(trabajando) || clientId.trim().length < 8 || secreto.trim().length < 8}
                  className={PRIMARIO}
                >
                  {trabajando === "guardar" ? <Loader2 size={15} className="animate-spin" /> : <KeyRound size={15} />}
                  Guardar y probar
                </button>
                {puedeProbar && (
                  <button type="button" onClick={probar} disabled={Boolean(trabajando)} className={BOTON}>
                    {trabajando === "probar" ? <Loader2 size={15} className="animate-spin" /> : <PlugZap size={15} />}
                    Probar las guardadas
                  </button>
                )}
              </div>
            </form>
          ) : (
            <div className="space-y-2 text-sm text-slate-600">
              <p>
                {resumen.responsable_nombre ? (
                  <>Solo el responsable de la empresa (<span className="font-semibold text-ink">{resumen.responsable_nombre}</span>) puede cargar las credenciales.</>
                ) : (
                  <>
                    La empresa no tiene responsable: asígnalo en{" "}
                    <Link href={`/empresas/${resumen.empresa_id}`} className="font-semibold text-accent hover:underline">su ficha</Link> para
                    que pueda cargar las credenciales.
                  </>
                )}
              </p>
              {puedeProbar && (
                <button type="button" onClick={probar} disabled={Boolean(trabajando)} className={BOTON}>
                  {trabajando === "probar" ? <Loader2 size={15} className="animate-spin" /> : <PlugZap size={15} />}
                  Probar conexión
                </button>
              )}
            </div>
          )}
          {mensaje && (
            <p className={`flex items-start gap-2 rounded-lg px-3 py-2 text-sm ${mensaje.ok ? "bg-emerald-50 text-emerald-800" : "bg-red-50 text-red-700"}`}>
              {mensaje.ok ? <CheckCircle2 size={15} className="mt-0.5 shrink-0" /> : <AlertTriangle size={15} className="mt-0.5 shrink-0" />}
              {mensaje.texto}
            </p>
          )}
        </div>
      </div>
    </div>
  );
}

/** Para las empresas que ya se leen: cuantos meses del año faltan y "Leer ahora". */
export function LecturaSire({ resumen, onLeido }) {
  const [pidiendo, setPidiendo] = useState(false);
  const [aviso, setAviso] = useState(null); // { ok, texto }
  const { meses_leidos: leidos, meses_esperados: esperados, meses_sin_leer: faltan, en_curso: enCurso } = resumen;
  const pct = esperados ? Math.round((100 * leidos) / esperados) : 100;

  async function leer() {
    setPidiendo(true);
    setAviso(null);
    try {
      const r = await api.leerSireAhora(resumen.empresa_id);
      const lista = r.meses.map((m) => textoPeriodo(m)).join(", ");
      setAviso({ ok: true, texto: `Pedido: ${lista}. Tarda unos ${r.minutos} minutos si los robots están libres (el SIRE atiende un pedido por minuto para todo el sistema).` });
      onLeido();
    } catch (err) {
      setAviso({ ok: false, texto: err.message });
    } finally {
      setPidiendo(false);
    }
  }

  return (
    <div className="mt-4 rounded-xl border border-slate-200 bg-white px-4 py-3">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <div className="min-w-[220px] flex-1">
          <div className="flex items-center justify-between text-xs font-semibold text-slate-600">
            <span>SIRE de {resumen.anio} leído</span>
            <span className="tabular-nums">{leidos} de {esperados} meses</span>
          </div>
          <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-slate-100">
            <div className={`h-full rounded-full ${pct === 100 ? "bg-emerald-500" : "bg-amber-400"}`} style={{ width: `${pct}%` }} />
          </div>
          {faltan.length > 0 && !enCurso && (
            <p className="mt-1 text-xs text-slate-500">
              Faltan {faltan.map(mesCorto).join(", ")}: se completan solos cada tarde, de a pocos meses.
            </p>
          )}
        </div>
        {enCurso ? (
          <span className="inline-flex items-center gap-2 rounded-full bg-accent-light px-3 py-1.5 text-xs font-semibold text-accent">
            <Loader2 size={13} className="animate-spin" />
            {enCurso.estado === "pendiente" ? "En cola" : "Leyendo"} el SIRE de{" "}
            {enCurso.desde === enCurso.hasta ? textoPeriodo(enCurso.desde) : `${textoPeriodo(enCurso.desde)} a ${textoPeriodo(enCurso.hasta)}`}
          </span>
        ) : (
          resumen.puede_trabajar && (
            <button
              onClick={leer}
              disabled={pidiendo || resumen.clave_en_pausa || !resumen.tiene_clave_sol}
              className={BOTON}
              title="El mes en curso (y el anterior hasta el día 20) y hasta 3 meses que falten"
            >
              {pidiendo ? <Loader2 size={15} className="animate-spin" /> : <RefreshCw size={15} />}
              Leer ahora
            </button>
          )
        )}
      </div>
      {resumen.clave_en_pausa && (
        <p className="mt-2 text-xs text-amber-700">SUNAT rechazó hace poco la Clave SOL de esta empresa: revísala en su ficha antes de leer.</p>
      )}
      {resumen.ultimo_error && !enCurso && (
        <p className="mt-2 flex items-start gap-1.5 text-xs text-red-700">
          <AlertTriangle size={13} className="mt-0.5 shrink-0" />
          La última lectura ({fechaHora(resumen.ultimo_error.fecha)}) falló: {resumen.ultimo_error.error}
        </p>
      )}
      {aviso && <p className={`mt-2 text-xs ${aviso.ok ? "text-emerald-700" : "text-red-700"}`}>{aviso.texto}</p>}
    </div>
  );
}
