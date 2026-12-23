"use client";
import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import {
  Ban,
  Briefcase,
  Building2,
  CheckCircle2,
  ChevronDown,
  Copy,
  Crown,
  Loader2,
  Mail,
  KeyRound,
  Pencil,
  RefreshCw,
  Send,
  UserMinus,
  UserPlus,
  Users,
  X,
} from "lucide-react";
import Sidebar from "../../components/Sidebar";
import ConfirmDialog from "../../components/ConfirmDialog";
import { api, getToken } from "../../lib/api";
import { fechaHoraPeru, fechaPeru } from "../../lib/fechas";
import { MOTIVOS_CLAVE_SOL } from "../../components/ClaveSolPlame";
import RobotsConectados from "./RobotsConectados";
import SelectorEmpresas from "./SelectorEmpresas";

const TEXTO_MOTIVO = Object.fromEntries(MOTIVOS_CLAVE_SOL.map((m) => [m.valor, m.texto]));
const REGISTRO_VISIBLE = 10;

function formatoFecha(fechaIso) {
  return fechaPeru(fechaIso, { day: "2-digit", month: "short", year: "numeric" });
}

function haceCuanto(fechaIso) {
  if (!fechaIso) return "Aún no ha entrado";
  const min = Math.round((Date.now() - new Date(fechaIso).getTime()) / 60000);
  if (min < 60) return `Entró hace ${Math.max(min, 1)} min`;
  if (min < 60 * 24) return `Entró hace ${Math.round(min / 60)} h`;
  const dias = Math.round(min / 1440);
  return dias === 1 ? "Entró ayer" : `Entró hace ${dias} días`;
}

function estadoInvitacion(inv) {
  if (inv.cancelado_en) return { clave: "cancelada", etiqueta: "Cancelada", color: "bg-slate-100 text-slate-500", Icon: Ban };
  if (inv.usado_en) return { clave: "aceptada", etiqueta: "Aceptada", color: "bg-emerald-50 text-emerald-700", Icon: CheckCircle2 };
  if (new Date(inv.expira_en) < new Date()) return { clave: "vencida", etiqueta: "Vencida", color: "bg-amber-50 text-amber-700", Icon: Mail };
  return { clave: "pendiente", etiqueta: "Pendiente", color: "bg-blue-50 text-blue-700", Icon: Mail };
}

const COLORES_AVATAR = [
  "from-indigo-500 to-violet-500",
  "from-sky-500 to-cyan-500",
  "from-emerald-500 to-teal-500",
  "from-amber-500 to-orange-500",
  "from-rose-500 to-pink-500",
  "from-fuchsia-500 to-purple-500",
];

function nombreDe(m) {
  const completo = [m.nombre, m.apellidos].filter(Boolean).join(" ").trim();
  return completo || m.email.split("@")[0];
}

function Avatar({ texto, grande }) {
  const base = texto || "?";
  const iniciales = base
    .split(/[\s._-]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0].toUpperCase())
    .join("");
  const color = COLORES_AVATAR[[...base].reduce((s, c) => s + c.charCodeAt(0), 0) % COLORES_AVATAR.length];
  return (
    <span
      className={`flex shrink-0 items-center justify-center rounded-full bg-gradient-to-br ${color} font-bold text-white shadow-sm ${
        grande ? "h-11 w-11 text-sm" : "h-9 w-9 text-xs"
      }`}
    >
      {iniciales || "?"}
    </span>
  );
}

function Rol({ rol }) {
  return rol === "admin" ? (
    <span className="inline-flex items-center gap-1 rounded-full bg-violet-50 px-2 py-0.5 text-[11px] font-semibold text-violet-700">
      <Crown size={11} strokeWidth={2} />
      Administrador
    </span>
  ) : (
    <span className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-600">
      Usuario
    </span>
  );
}

function SelectorRol({ valor, onCambio }) {
  return (
    <div className="inline-flex rounded-lg bg-slate-100 p-0.5">
      {[
        { clave: "miembro", texto: "Usuario", ayuda: "Ve solo las empresas de su cartera" },
        { clave: "admin", texto: "Administrador", ayuda: "Ve todas las empresas y maneja el equipo" },
      ].map((r) => (
        <button
          key={r.clave}
          type="button"
          title={r.ayuda}
          onClick={() => onCambio(r.clave)}
          className={`rounded-md px-3 py-1.5 text-xs font-semibold transition-all ${
            valor === r.clave ? "bg-white text-ink shadow-sm" : "text-slate-500 hover:text-slate-700"
          }`}
        >
          {r.texto}
        </button>
      ))}
    </div>
  );
}

function Cifra({ Icon, valor, texto, tono = "slate" }) {
  const tonos = {
    slate: "bg-white text-slate-600 ring-slate-100",
    amber: "bg-amber-50 text-amber-800 ring-amber-100",
    blue: "bg-blue-50 text-blue-800 ring-blue-100",
  };
  return (
    <div className={`flex items-center gap-3 rounded-2xl px-4 py-3 ring-1 ${tonos[tono]}`}>
      <Icon size={18} strokeWidth={1.75} className="shrink-0 opacity-70" />
      <div>
        <div className="font-heading text-xl font-bold leading-none text-ink">{valor}</div>
        <div className="mt-1 text-xs">{texto}</div>
      </div>
    </div>
  );
}

export default function EquipoPage() {
  const router = useRouter();
  const [miembros, setMiembros] = useState([]);
  const [invitaciones, setInvitaciones] = useState([]);
  const [empresas, setEmpresas] = useState([]);
  const [cargando, setCargando] = useState(true);
  const [error, setError] = useState("");
  const [aviso, setAviso] = useState("");

  const [emailNuevo, setEmailNuevo] = useState("");
  const [rolNuevo, setRolNuevo] = useState("miembro");
  const [empresaIdsNuevo, setEmpresaIdsNuevo] = useState([]);
  const [eligiendoEmpresas, setEligiendoEmpresas] = useState(false);
  const [invitando, setInvitando] = useState(false);

  const [copiadoId, setCopiadoId] = useState(null);
  const [reenviandoId, setReenviandoId] = useState(null);
  const [invitacionACancelar, setInvitacionACancelar] = useState(null);
  const [verHistorial, setVerHistorial] = useState(false);
  const [registroClave, setRegistroClave] = useState([]);
  const [verRegistroCompleto, setVerRegistroCompleto] = useState(false);

  const [editandoCartera, setEditandoCartera] = useState(null); // miembro
  const [quitando, setQuitando] = useState(null); // miembro

  useEffect(() => {
    if (!getToken()) {
      router.replace("/login");
      return;
    }
    cargar();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!aviso) return undefined;
    const t = setTimeout(() => setAviso(""), 3500);
    return () => clearTimeout(t);
  }, [aviso]);

  async function cargar() {
    setError("");
    try {
      const [datosEquipo, datosInvitaciones, datosEmpresas, datosRegistro] = await Promise.all([
        api.verEquipo(),
        api.listarInvitaciones(),
        api.listarEmpresas(),
        api.registroClaveSol().catch(() => []),
      ]);
      setMiembros(datosEquipo);
      setRegistroClave(datosRegistro);
      setInvitaciones(datosInvitaciones);
      setEmpresas(datosEmpresas);
    } catch (err) {
      setError(err.message);
    } finally {
      setCargando(false);
    }
  }

  const nombres = useMemo(() => Object.fromEntries(miembros.map((m) => [m.usuario_id, nombreDe(m)])), [miembros]);
  const porId = useMemo(() => Object.fromEntries(empresas.map((e) => [e.id, e])), [empresas]);
  const sinAsignar = empresas.filter((e) => !(e.llevan_usuario_ids || []).length).length;
  const pendientes = invitaciones.filter((i) => ["pendiente", "vencida"].includes(estadoInvitacion(i).clave));
  const historial = invitaciones.filter((i) => !["pendiente", "vencida"].includes(estadoInvitacion(i).clave));
  const admins = miembros.filter((m) => m.rol === "admin").length;

  async function invitar(e) {
    e.preventDefault();
    setInvitando(true);
    setError("");
    try {
      const nueva = await api.crearInvitacion(emailNuevo.trim(), rolNuevo, rolNuevo === "miembro" ? empresaIdsNuevo : []);
      setEmailNuevo("");
      setRolNuevo("miembro");
      setEmpresaIdsNuevo([]);
      setEligiendoEmpresas(false);
      await cargar();
      copiarLink(nueva);
      setAviso(`Invitación enviada a ${nueva.email}. También copiamos el link por si quieres mandarlo tú.`);
    } catch (err) {
      setError(err.message);
    } finally {
      setInvitando(false);
    }
  }

  async function accion(fn, textoOk) {
    setError("");
    try {
      await fn();
      await cargar();
      if (textoOk) setAviso(textoOk);
      return true;
    } catch (err) {
      setError(err.message);
      return false;
    }
  }

  function copiarLink(inv) {
    navigator.clipboard?.writeText(inv.link).then(() => {
      setCopiadoId(inv.id);
      setTimeout(() => setCopiadoId(null), 2000);
    });
  }

  async function reenviar(inv) {
    setReenviandoId(inv.id);
    await accion(() => api.reenviarInvitacion(inv.id), `Invitación reenviada a ${inv.email}, vale 7 días más.`);
    setReenviandoId(null);
  }

  return (
    <div className="flex min-h-screen bg-surface">
      <Sidebar />
      <main className="min-w-0 flex-1 px-8 pb-12 pt-24 xl:px-12">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="text-2xl font-extrabold tracking-tight text-ink">Mi equipo</h1>
            <p className="mt-1 max-w-2xl text-sm text-slate-600">
              Las personas que trabajan en este estudio y la cartera de empresas de cada una. Varias personas pueden
              llevar la misma empresa. Un usuario ve solo las suyas; un administrador ve todas y maneja el equipo.
            </p>
          </div>
        </div>

        {!cargando && (
          <div className="mt-6 grid grid-cols-2 gap-3 lg:grid-cols-4">
            <Cifra Icon={Users} valor={miembros.length} texto={miembros.length === 1 ? "persona" : "personas"} />
            <Cifra Icon={Crown} valor={admins} texto={admins === 1 ? "administrador" : "administradores"} />
            <Cifra Icon={Building2} valor={sinAsignar} texto="empresas sin asignar" tono={sinAsignar ? "amber" : "slate"} />
            <Cifra Icon={Mail} valor={pendientes.length} texto="invitaciones por aceptar" tono={pendientes.length ? "blue" : "slate"} />
          </div>
        )}

        {error && (
          <div className="mt-6 flex items-start justify-between gap-3 rounded-xl border border-red-100 bg-red-50 px-4 py-3 text-sm text-red-700">
            <span>{error}</span>
            <button onClick={() => setError("")} className="text-red-400 hover:text-red-600" aria-label="Cerrar">
              <X size={15} strokeWidth={2} />
            </button>
          </div>
        )}

        {/* Invitar */}
        <form onSubmit={invitar} className="surface-card mt-6 p-5">
          <div className="flex items-center gap-2">
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-accent-light text-accent">
              <UserPlus size={16} strokeWidth={1.75} />
            </span>
            <h2 className="font-heading text-lg font-bold text-ink">Invitar a alguien</h2>
          </div>
          <div className="mt-4 flex flex-wrap items-end gap-3">
            <div className="min-w-[260px] flex-1">
              <label className="mb-1.5 block text-xs font-medium text-slate-500">Correo</label>
              <input
                type="email"
                required
                value={emailNuevo}
                onChange={(e) => setEmailNuevo(e.target.value)}
                placeholder="companero@tuestudio.com"
                className="campo-input"
              />
            </div>
            <div>
              <label className="mb-1.5 block text-xs font-medium text-slate-500">Rol</label>
              <SelectorRol valor={rolNuevo} onCambio={setRolNuevo} />
            </div>
            <button
              type="submit"
              disabled={invitando}
              className="flex items-center gap-1.5 rounded-lg bg-accent px-4 py-2.5 text-sm font-semibold text-white shadow-soft transition-all duration-300 ease-out hover:-translate-y-0.5 hover:bg-accent-dark disabled:cursor-not-allowed disabled:opacity-60"
            >
              {invitando ? <Loader2 size={15} strokeWidth={2} className="animate-spin" /> : <Send size={15} strokeWidth={1.75} />}
              Invitar
            </button>
          </div>

          {rolNuevo === "miembro" ? (
            <div className="mt-4">
              <button
                type="button"
                onClick={() => setEligiendoEmpresas((v) => !v)}
                className="flex items-center gap-1.5 text-sm font-semibold text-accent hover:underline"
              >
                <Briefcase size={14} strokeWidth={2} />
                {empresaIdsNuevo.length
                  ? `${empresaIdsNuevo.length} empresa${empresaIdsNuevo.length === 1 ? "" : "s"} en su cartera`
                  : "Elegir las empresas que verá"}
                <ChevronDown size={14} strokeWidth={2} className={`transition-transform ${eligiendoEmpresas ? "rotate-180" : ""}`} />
              </button>
              {eligiendoEmpresas && (
                <div className="mt-3 animate-fade-in-up">
                  <SelectorEmpresas
                    empresas={empresas}
                    nombres={nombres}
                    seleccion={empresaIdsNuevo}
                    onCambio={setEmpresaIdsNuevo}
                  />
                </div>
              )}
            </div>
          ) : (
            <p className="mt-3 text-xs text-slate-500">Un administrador ve todas las empresas del estudio.</p>
          )}
          <p className="mt-4 text-xs text-slate-400">
            Si la persona ya tiene cuenta en Anzen Sol (por ejemplo, en otro estudio), entra con su contraseña de siempre
            y luego pasa de un estudio a otro desde el menú. Darle empresas no se las quita a nadie: si alguien más ya
            las lleva, las comparten.
          </p>
        </form>

        {cargando ? (
          <p className="mt-8 text-sm text-slate-500">Cargando...</p>
        ) : (
          <>
            {/* Personas */}
            <h2 className="mt-10 flex items-center gap-1.5 text-xs font-bold uppercase tracking-wide text-slate-500">
              <Users size={14} strokeWidth={1.75} />
              Personas del equipo ({miembros.length})
            </h2>
            <div className="mt-3 grid grid-cols-1 gap-4 lg:grid-cols-2">
              {miembros.map((m) => {
                const suyas = m.empresa_ids.map((id) => porId[id]).filter(Boolean);
                return (
                  <div key={m.usuario_id} className="surface-card animate-fade-in-up p-5 transition-all duration-300 hover:shadow-soft-lg">
                    <div className="flex items-start gap-3">
                      <Avatar texto={nombreDe(m)} grande />
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="truncate text-sm font-bold text-ink">{nombreDe(m)}</span>
                          {m.es_yo && (
                            <span className="rounded-full bg-accent-light px-2 py-0.5 text-[10px] font-bold text-accent">Tú</span>
                          )}
                          <Rol rol={m.rol} />
                        </div>
                        <div className="truncate text-xs text-slate-500">{m.email}</div>
                        <div className="mt-0.5 text-[11px] text-slate-400">
                          {haceCuanto(m.ultimo_login)}
                          {m.otros_estudios > 0 &&
                            ` · también trabaja en ${m.otros_estudios} estudio${m.otros_estudios === 1 ? "" : "s"} más`}
                        </div>
                      </div>
                    </div>

                    <div className="mt-4 rounded-xl bg-slate-50 px-3 py-2.5">
                      <div className="flex items-center justify-between gap-2">
                        <span className="flex items-center gap-1.5 text-xs font-semibold text-slate-600">
                          <Briefcase size={13} strokeWidth={2} />
                          {m.rol === "admin"
                            ? suyas.length
                              ? `Ve todas · lleva ${suyas.length}`
                              : "Ve todas las empresas"
                            : `${suyas.length} empresa${suyas.length === 1 ? "" : "s"} en su cartera`}
                          {suyas.length > 0 && (m.responsable_ids || []).length > 0 && (
                            <span className="font-normal text-slate-400">
                              · responsable de {m.responsable_ids.length}
                            </span>
                          )}
                        </span>
                        <button
                          type="button"
                          onClick={() => setEditandoCartera(m)}
                          className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-semibold text-accent hover:bg-white"
                        >
                          <Pencil size={12} strokeWidth={2} />
                          Cartera
                        </button>
                      </div>
                      {suyas.length > 0 && (
                        <div className="mt-2 flex flex-wrap gap-1.5">
                          {suyas.slice(0, 4).map((e) => (
                            <span key={e.id} className="max-w-[200px] truncate rounded-full bg-white px-2 py-0.5 text-[11px] text-slate-600 ring-1 ring-slate-200">
                              {e.razon_social || e.ruc}
                            </span>
                          ))}
                          {suyas.length > 4 && (
                            <span className="rounded-full px-1.5 py-0.5 text-[11px] font-semibold text-slate-400">+{suyas.length - 4}</span>
                          )}
                        </div>
                      )}
                    </div>

                    {/* Clave SOL con su PIN: un admin siempre; a un usuario se la da o quita el admin. */}
                    <label
                      className={`mt-2 flex items-center justify-between gap-2 rounded-xl bg-slate-50 px-3 py-2.5 text-xs font-semibold text-slate-600 ${
                        m.rol === "admin" ? "" : "cursor-pointer"
                      }`}
                      title="Con su PIN puede ver la Clave SOL de las empresas que ve (PLAME, otro programa de SUNAT o para compartirla). Cada vista queda en el registro de abajo."
                    >
                      <span className="flex items-center gap-1.5">
                        <KeyRound size={13} strokeWidth={2} />
                        {m.rol === "admin" ? "Ve la Clave SOL (administrador)" : "Puede ver la Clave SOL"}
                      </span>
                      <input
                        type="checkbox"
                        className="h-4 w-4 accent-accent"
                        checked={m.puede_ver_clave_sol}
                        disabled={m.rol === "admin"}
                        onChange={(e) => {
                          const puede = e.target.checked;
                          accion(
                            () => api.permisoClaveSol(m.usuario_id, puede),
                            `${nombreDe(m)} ${puede ? "ya puede" : "ya no puede"} ver la Clave SOL.`,
                          );
                        }}
                      />
                    </label>

                    <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
                      <SelectorRol
                        valor={m.rol}
                        onCambio={(rol) =>
                          rol !== m.rol &&
                          accion(
                            () => api.cambiarRolMiembro(m.usuario_id, rol),
                            `${nombreDe(m)} ahora es ${rol === "admin" ? "administrador" : "usuario"}.`,
                          )
                        }
                      />
                      {!m.es_yo && (
                        <button
                          type="button"
                          onClick={() => setQuitando(m)}
                          className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-semibold text-slate-400 hover:bg-red-50 hover:text-red-600"
                        >
                          <UserMinus size={13} strokeWidth={2} />
                          Quitar del equipo
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>

            {/* Invitaciones */}
            {invitaciones.length > 0 && (
              <>
                <div className="mt-10 flex flex-wrap items-center justify-between gap-2">
                  <h2 className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wide text-slate-500">
                    <Mail size={14} strokeWidth={1.75} />
                    Invitaciones por aceptar ({pendientes.length})
                  </h2>
                  {historial.length > 0 && (
                    <button type="button" onClick={() => setVerHistorial((v) => !v)} className="text-xs font-semibold text-slate-500 hover:text-accent">
                      {verHistorial ? "Ocultar el historial" : `Ver aceptadas y canceladas (${historial.length})`}
                    </button>
                  )}
                </div>
                <div className="surface-card mt-3 divide-y divide-slate-100 overflow-hidden">
                  {pendientes.length === 0 && !verHistorial && (
                    <p className="px-5 py-4 text-sm text-slate-400">No hay invitaciones esperando respuesta.</p>
                  )}
                  {[...pendientes, ...(verHistorial ? historial : [])].map((inv) => {
                    const est = estadoInvitacion(inv);
                    const abierta = est.clave === "pendiente" || est.clave === "vencida";
                    return (
                      <div key={inv.id} className="flex flex-wrap items-center justify-between gap-3 px-5 py-3.5">
                        <div className="flex min-w-0 items-center gap-3">
                          <Avatar texto={inv.email.split("@")[0]} />
                          <div className="min-w-0">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="truncate text-sm font-medium text-ink">{inv.email}</span>
                              <Rol rol={inv.rol} />
                              <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold ${est.color}`}>
                                <est.Icon size={11} strokeWidth={2} />
                                {est.etiqueta}
                              </span>
                            </div>
                            <p className="mt-0.5 text-xs text-slate-500">
                              {inv.invitado_por_email} · {formatoFecha(inv.creado_en)}
                              {est.clave === "pendiente" && ` · vence el ${formatoFecha(inv.expira_en)}`}
                              {inv.rol === "miembro" &&
                                ` · ${inv.empresa_ids.length} empresa${inv.empresa_ids.length === 1 ? "" : "s"}`}
                            </p>
                          </div>
                        </div>
                        {abierta && (
                          <div className="flex shrink-0 items-center gap-1">
                            <button
                              type="button"
                              onClick={() => reenviar(inv)}
                              disabled={reenviandoId === inv.id}
                              title="Vuelve a mandar el correo y renueva el plazo"
                              className="flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-600 hover:border-accent hover:text-accent disabled:opacity-60"
                            >
                              {reenviandoId === inv.id ? (
                                <Loader2 size={12} strokeWidth={2} className="animate-spin" />
                              ) : (
                                <RefreshCw size={12} strokeWidth={1.75} />
                              )}
                              Reenviar
                            </button>
                            {est.clave === "pendiente" && (
                              <button
                                type="button"
                                onClick={() => copiarLink(inv)}
                                className="flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-medium text-slate-600 hover:border-accent hover:text-accent"
                              >
                                <Copy size={12} strokeWidth={1.75} />
                                {copiadoId === inv.id ? "Copiado" : "Copiar link"}
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={() => setInvitacionACancelar(inv)}
                              className="flex items-center justify-center rounded-lg p-1.5 text-slate-400 hover:bg-red-50 hover:text-red-600"
                              aria-label="Cancelar invitación"
                            >
                              <X size={14} strokeWidth={1.75} />
                            </button>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              </>
            )}

            <RobotsConectados onAviso={setAviso} />

            {/* Registro del administrador: quien vio la Clave SOL de que empresa, cuando y para que. */}
            <div className="mt-10 flex flex-wrap items-center justify-between gap-2">
              <h2 className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wide text-slate-500">
                <KeyRound size={14} strokeWidth={1.75} />
                Registro de la Clave SOL
              </h2>
              {registroClave.length > REGISTRO_VISIBLE && (
                <button
                  type="button"
                  onClick={() => setVerRegistroCompleto((v) => !v)}
                  className="text-xs font-semibold text-slate-500 hover:text-accent"
                >
                  {verRegistroCompleto ? "Ver solo lo último" : `Ver todo (${registroClave.length})`}
                </button>
              )}
            </div>
            <div className="surface-card mt-3 overflow-hidden">
              {registroClave.length === 0 ? (
                <p className="px-5 py-4 text-sm text-slate-500">Nadie del equipo ha visto todavía una Clave SOL.</p>
              ) : (
                <ul className="divide-y divide-slate-100">
                  {(verRegistroCompleto ? registroClave : registroClave.slice(0, REGISTRO_VISIBLE)).map((v, i) => (
                    <li key={i} className="flex flex-wrap items-start justify-between gap-x-4 gap-y-0.5 px-5 py-3 text-sm">
                      <div className="min-w-0">
                        <p className="truncate">
                          <span className="font-semibold text-ink">{v.usuario}</span>
                          <span className="text-slate-500"> vio la clave de </span>
                          <span className="font-semibold text-ink" title={`RUC ${v.ruc}`}>{v.empresa || v.ruc}</span>
                        </p>
                        <p className="text-xs text-slate-500">
                          {TEXTO_MOTIVO[v.motivo] || v.motivo}
                          {v.detalle ? `: ${v.detalle}` : ""}
                        </p>
                      </div>
                      <span className="shrink-0 text-xs text-slate-400">
                        {fechaHoraPeru(v.creado_en, { dateStyle: "short", timeStyle: "short" })}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </>
        )}
      </main>

      {aviso && (
        <div className="fixed bottom-6 left-1/2 z-50 flex -translate-x-1/2 items-center gap-2 rounded-xl bg-ink px-4 py-3 text-sm text-white shadow-soft-lg animate-fade-in-up">
          <CheckCircle2 size={16} strokeWidth={2} className="text-emerald-400" />
          {aviso}
        </div>
      )}

      {editandoCartera && (
        <ModalCartera
          miembro={editandoCartera}
          empresas={empresas}
          nombres={nombres}
          onCerrar={() => setEditandoCartera(null)}
          onGuardar={async (ids) => {
            const ok = await accion(
              () => api.cambiarCarteraMiembro(editandoCartera.usuario_id, ids),
              `Cartera de ${nombreDe(editandoCartera)} actualizada: ${ids.length} empresa${ids.length === 1 ? "" : "s"}.`,
            );
            if (ok) setEditandoCartera(null);
          }}
        />
      )}

      {quitando && (
        <ModalQuitar
          miembro={quitando}
          otros={miembros.filter((m) => m.usuario_id !== quitando.usuario_id)}
          soloSuyas={
            empresas.filter((e) => {
              const llevan = e.llevan_usuario_ids || [];
              return llevan.length === 1 && llevan[0] === quitando.usuario_id;
            }).length
          }
          onCerrar={() => setQuitando(null)}
          onConfirmar={async (pasarA) => {
            const ok = await accion(
              () => api.quitarMiembro(quitando.usuario_id, pasarA),
              `${nombreDe(quitando)} ya no está en el equipo.`,
            );
            if (ok) setQuitando(null);
          }}
        />
      )}

      {invitacionACancelar && (
        <ConfirmDialog
          titulo={`¿Cancelar la invitación a ${invitacionACancelar.email}?`}
          mensaje="El link dejará de servir. Puedes volver a invitarla cuando quieras."
          textoConfirmar="Sí, cancelar"
          peligroso
          onConfirmar={() => {
            const inv = invitacionACancelar;
            setInvitacionACancelar(null);
            accion(() => api.cancelarInvitacion(inv.id), "Invitación cancelada.");
          }}
          onCancelar={() => setInvitacionACancelar(null)}
        />
      )}
    </div>
  );
}

function ModalCartera({ miembro, empresas, nombres, onCerrar, onGuardar }) {
  const [seleccion, setSeleccion] = useState(miembro.empresa_ids);
  const [guardando, setGuardando] = useState(false);
  const antes = new Set(miembro.empresa_ids);
  const ahora = new Set(seleccion);
  const nuevas = seleccion.filter((id) => !antes.has(id)).length;
  const quitadas = miembro.empresa_ids.filter((id) => !ahora.has(id)).length;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-ink/60 p-6" onClick={onCerrar}>
      <div className="flex max-h-[90vh] w-full max-w-2xl flex-col rounded-2xl bg-white shadow-soft-lg animate-fade-in-up" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center gap-3 border-b border-slate-100 px-6 py-4">
          <Avatar texto={nombreDe(miembro)} />
          <div className="min-w-0 flex-1">
            <h3 className="font-heading text-lg font-bold text-ink">Cartera de {nombreDe(miembro)}</h3>
            <p className="text-xs text-slate-500">
              {miembro.rol === "admin"
                ? "Como administrador ya ve todas; aquí eliges las que lleva. No se las quita a nadie."
                : "Solo verá las empresas que marques. Marcarlas no se las quita a quien ya las lleva."}
            </p>
          </div>
          <button onClick={onCerrar} className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100" aria-label="Cerrar">
            <X size={16} strokeWidth={2} />
          </button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-6 py-4">
          <SelectorEmpresas
            empresas={empresas}
            nombres={nombres}
            seleccion={seleccion}
            onCambio={setSeleccion}
            duenoId={miembro.usuario_id}
            alto="h-[45vh]"
          />
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 px-6 py-4">
          <span className="text-xs text-slate-500">
            {nuevas || quitadas ? (
              <>
                {nuevas > 0 && <b className="text-emerald-700">+{nuevas} nueva{nuevas === 1 ? "" : "s"}</b>}
                {nuevas > 0 && quitadas > 0 && " · "}
                {quitadas > 0 && <b className="text-red-600">−{quitadas} quitada{quitadas === 1 ? "" : "s"}</b>}
                {quitadas > 0 && " (siguen con quien más las lleve)"}
              </>
            ) : (
              "Sin cambios"
            )}
          </span>
          <div className="flex gap-2">
            <button onClick={onCerrar} className="rounded-lg px-4 py-2 text-sm font-semibold text-slate-600 hover:bg-slate-100">
              Cancelar
            </button>
            <button
              disabled={guardando || (!nuevas && !quitadas)}
              onClick={async () => {
                setGuardando(true);
                await onGuardar(seleccion);
                setGuardando(false);
              }}
              className="flex items-center gap-1.5 rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-white shadow-soft hover:bg-accent-dark disabled:cursor-not-allowed disabled:opacity-50"
            >
              {guardando && <Loader2 size={14} strokeWidth={2} className="animate-spin" />}
              Guardar cartera
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

function ModalQuitar({ miembro, otros, soloSuyas, onCerrar, onConfirmar }) {
  const [pasarA, setPasarA] = useState("");
  const [quitando, setQuitando] = useState(false);
  const n = miembro.empresa_ids.length;
  const compartidas = n - soloSuyas;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-ink/60 p-6" onClick={onCerrar}>
      <div className="w-full max-w-md rounded-2xl bg-white p-6 shadow-soft-lg animate-fade-in-up" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center gap-3">
          <Avatar texto={nombreDe(miembro)} />
          <h3 className="text-base font-bold text-ink">¿Quitar a {nombreDe(miembro)} del equipo?</h3>
        </div>
        <p className="mt-3 text-sm text-slate-600">
          Dejará de entrar a este estudio de inmediato. Su historial (tareas, decisiones) se conserva
          {miembro.otros_estudios > 0 ? " y sigue en sus otros estudios." : "."}
        </p>
        {n > 0 && (
          <div className="mt-4">
            <label className="mb-1.5 block text-xs font-medium text-slate-500">
              Sus {n} empresa{n === 1 ? "" : "s"} pasan a
            </label>
            <select value={pasarA} onChange={(e) => setPasarA(e.target.value)} className="campo-input">
              <option value="">Nadie más (siguen con quienes ya las comparten)</option>
              {otros.map((o) => (
                <option key={o.usuario_id} value={o.usuario_id}>
                  {nombreDe(o)} ({o.rol === "admin" ? "administrador" : "usuario"})
                </option>
              ))}
            </select>
            {!pasarA && compartidas > 0 && (
              <p className="mt-1.5 text-[11px] text-slate-500">
                {compartidas === 1
                  ? "1 la comparte con alguien más del equipo: se queda con esa persona."
                  : `${compartidas} las comparte con alguien más del equipo: se quedan con esas personas.`}
              </p>
            )}
            {!pasarA && soloSuyas > 0 && (
              <p className="mt-1.5 text-[11px] text-amber-700">
                {soloSuyas === 1
                  ? "1 empresa la lleva solo esta persona: quedará sin nadie (y sin responsable para la API del SIRE)."
                  : `${soloSuyas} empresas las lleva solo esta persona: quedarán sin nadie (y sin responsable para la API del SIRE).`}
              </p>
            )}
          </div>
        )}
        <div className="mt-5 flex flex-col gap-2">
          <button
            disabled={quitando}
            onClick={async () => {
              setQuitando(true);
              await onConfirmar(pasarA || null);
              setQuitando(false);
            }}
            className="flex items-center justify-center gap-1.5 rounded-lg bg-red-600 px-4 py-2.5 text-sm font-semibold text-white shadow-soft hover:bg-red-700 disabled:opacity-60"
          >
            {quitando && <Loader2 size={14} strokeWidth={2} className="animate-spin" />}
            Sí, quitar del equipo
          </button>
          <button onClick={onCerrar} className="rounded-lg px-4 py-2.5 text-sm font-semibold text-slate-600 hover:bg-slate-100">
            Cancelar
          </button>
        </div>
      </div>
    </div>
  );
}
