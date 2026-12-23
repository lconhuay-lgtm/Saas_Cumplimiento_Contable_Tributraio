"use client";
import { useEffect, useState } from "react";
import { Bot } from "lucide-react";
import ConfirmDialog from "../../components/ConfirmDialog";
import { api } from "../../lib/api";
import { fechaHoraPeru } from "../../lib/fechas";

const cuando = (fecha) => fechaHoraPeru(fecha, { dateStyle: "short", timeStyle: "short" });

// Robots emisores que pueden pedir la Clave SOL sin PIN (se conectan desde el
// programa del robot, con contrasena y PIN). Aqui se ven y se quitan. Si no
// hay ninguno no ocupa lugar en la pantalla.
export default function RobotsConectados({ onAviso }) {
  const [robots, setRobots] = useState([]);
  const [porQuitar, setPorQuitar] = useState(null);

  useEffect(() => {
    api.robotsConectados().then(setRobots).catch(() => {});
  }, []);

  async function quitar() {
    const robot = porQuitar;
    setPorQuitar(null);
    try {
      await api.quitarRobot(robot.id);
      setRobots((lista) => lista.filter((r) => r.id !== robot.id));
      onAviso(`Quitaste el robot «${robot.nombre}». Ya no puede pedir claves.`);
    } catch (err) {
      onAviso(err.message);
    }
  }

  if (robots.length === 0) return null;
  return (
    <>
      <h2 className="mt-10 flex items-center gap-1.5 text-xs font-bold uppercase tracking-wide text-slate-500">
        <Bot size={14} strokeWidth={1.75} />
        Robots conectados
      </h2>
      <p className="mt-1 text-sm text-slate-500">
        Pueden pedir la Clave SOL sin PIN para emitir comprobantes. Quita el que no reconozcas o ya no uses.
      </p>
      <ul className="surface-card mt-3 divide-y divide-slate-100 overflow-hidden">
        {robots.map((r) => (
          <li key={r.id} className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 px-5 py-3 text-sm">
            <div className="min-w-0">
              <p className="truncate font-semibold text-ink">{r.nombre}</p>
              <p className="text-xs text-slate-500">
                {`Lo conectó ${r.usuario} el ${cuando(r.creado_en)} · `}
                {!r.vigente ? "Ya no funciona: hay que conectarlo otra vez." : r.ultimo_uso_en ? `Último uso: ${cuando(r.ultimo_uso_en)}` : "Todavía no se ha usado."}
              </p>
            </div>
            <button
              type="button"
              onClick={() => setPorQuitar(r)}
              className="shrink-0 rounded-lg px-3 py-1.5 text-xs font-semibold text-red-600 hover:bg-red-50"
            >
              Quitar
            </button>
          </li>
        ))}
      </ul>
      {porQuitar && (
        <ConfirmDialog
          titulo={`¿Quitar el robot «${porQuitar.nombre}»?`}
          mensaje="Dejará de poder emitir en el acto. Para usarlo otra vez habrá que conectarlo con contraseña y PIN."
          textoConfirmar="Quitar robot"
          peligroso
          onConfirmar={quitar}
          onCancelar={() => setPorQuitar(null)}
        />
      )}
    </>
  );
}
