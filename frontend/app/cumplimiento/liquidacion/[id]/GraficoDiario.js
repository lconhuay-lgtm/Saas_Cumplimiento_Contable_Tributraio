"use client";
import { useEffect, useId, useState } from "react";
import { textoSoles } from "../../../../lib/liquidacion";

// "Como va el mes, dia a dia" del boceto, con dos vistas:
// - "Ventas y compras": ventas y compras netas (sin IGV) acumuladas de cada
//   dia del periodo, con la diferencia entre ambas.
// - "IGV": IGV de ventas, credito fiscal e IGV a pagar acumulados.
// Datos del backend (serie_diaria). En el mes en curso, la proyeccion al
// cierre va en punteado (Fase 6); la referencia es lo declarado el mismo mes
// del ano anterior. SVG a mano: para pocas lineas no hace falta una libreria.
const ANCHO = 1000;
const ALTO = 300;
const IZQ = 56;
const DER = 16;
const ARRIBA = 28;
const ABAJO = 28;

export const VISTAS = {
  totales: {
    texto: "Ventas y compras",
    series: [
      { clave: "ventas_netas", texto: "Ventas", color: "#4f46e5", area: true },
      { clave: "compras_netas", texto: "Compras", color: "#f59e0b", area: true },
    ],
    nota: "Montos sin IGV, con las notas de crédito restadas.",
  },
  igv: {
    texto: "IGV",
    series: [
      { clave: "ventas", texto: "IGV de ventas", color: "#4f46e5" },
      { clave: "credito", texto: "Crédito fiscal", color: "#f59e0b" },
      { clave: "por_pagar", texto: "IGV a pagar", color: "#0f766e", area: true },
    ],
    nota: "IGV acumulado de lo emitido hasta cada día.",
  },
};
export const COLOR_REFERENCIA = "#e11d48";
const CLAVE_VISTA = "liquidacion:grafico:vista";

// Tope "redondo" del eje para 4 lineas guia (1, 2, 2.5 o 5 por 10^n cada una).
function topeDelEje(valor) {
  if (valor <= 0) return 1000;
  const paso = valor / 4;
  const potencia = 10 ** Math.floor(Math.log10(paso));
  return [1, 2, 2.5, 5, 10].find((m) => m * potencia >= paso) * potencia * 4;
}

function textoEje(v) {
  if (v >= 1e6) return `${+(v / 1e6).toFixed(1)}M`;
  return v >= 1000 ? `${+(v / 1000).toFixed(1)}k` : String(v);
}

// Curva suave que no se pasa de los puntos (interpolacion monotona de
// Fritsch-Carlson): un acumulado que sube no "rebota" hacia abajo.
function curva(pts) {
  if (pts.length < 2) return pts.length ? `M${pts[0][0]},${pts[0][1]}` : "";
  const n = pts.length;
  const d = [];
  const m = [];
  for (let i = 0; i < n - 1; i++) d.push((pts[i + 1][1] - pts[i][1]) / (pts[i + 1][0] - pts[i][0] || 1));
  m[0] = d[0];
  m[n - 1] = d[n - 2];
  for (let i = 1; i < n - 1; i++) m[i] = d[i - 1] * d[i] <= 0 ? 0 : (d[i - 1] + d[i]) / 2;
  for (let i = 0; i < n - 1; i++) {
    if (d[i] === 0) {
      m[i] = 0;
      m[i + 1] = 0;
      continue;
    }
    const a = m[i] / d[i];
    const b = m[i + 1] / d[i];
    const s = a * a + b * b;
    if (s > 9) {
      const t = 3 / Math.sqrt(s);
      m[i] = t * a * d[i];
      m[i + 1] = t * b * d[i];
    }
  }
  let ruta = `M${pts[0][0]},${pts[0][1]}`;
  for (let i = 0; i < n - 1; i++) {
    const h = (pts[i + 1][0] - pts[i][0]) / 3;
    ruta += ` C${pts[i][0] + h},${pts[i][1] + m[i] * h} ${pts[i + 1][0] - h},${pts[i + 1][1] - m[i + 1] * h} ${pts[i + 1][0]},${pts[i + 1][1]}`;
  }
  return ruta;
}

function leerVista() {
  try {
    const v = window.localStorage.getItem(CLAVE_VISTA);
    return v in VISTAS ? v : null;
  } catch {
    return null;
  }
}

function guardarVista(v) {
  try {
    window.localStorage.setItem(CLAVE_VISTA, v);
  } catch {
    // sin almacenamiento: la vista vale solo mientras la pagina este abierta
  }
}

function Cifra({ color, texto, monto, sutil }) {
  return (
    <div className={`rounded-xl px-3 py-2 ${sutil ? "bg-slate-50" : "bg-white ring-1 ring-slate-100"}`}>
      <div className="flex items-center gap-1.5 text-[11px] font-medium text-slate-500">
        {color && <span className="h-2 w-2 rounded-full" style={{ backgroundColor: color }} />}
        {texto}
      </div>
      <div className="mt-0.5 font-heading text-lg font-bold tabular-nums text-ink">{textoSoles(monto)}</div>
    </div>
  );
}

export default function GraficoDiario({ puntos, diasDelMes, hoy, proyeccion, referenciaIgv, referenciaVentas }) {
  const idBase = useId().replace(/:/g, "");
  const [vista, setVista] = useState("totales");
  const [activo, setActivo] = useState(null);

  useEffect(() => {
    const guardada = leerVista();
    if (guardada) setVista(guardada);
  }, []);

  function elegir(v) {
    setVista(v);
    guardarVista(v);
  }

  const conf = VISTAS[vista];
  const series = conf.series;
  const ultimo = puntos.at(-1);
  const enTotales = vista === "totales";

  // Proyeccion al cierre (punteado): en "Ventas y compras" solo hay de ventas.
  const proyectado = !proyeccion
    ? null
    : enTotales
      ? proyeccion.ventas_netas != null ? { ventas_netas: proyeccion.ventas_netas } : null
      : { ventas: proyeccion.ventas, credito: proyeccion.credito, por_pagar: proyeccion.por_pagar };
  const referencia = enTotales ? referenciaVentas : referenciaIgv;

  const cabecera = (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="inline-flex rounded-xl bg-slate-100 p-1" role="tablist" aria-label="Qué mostrar en el gráfico">
        {Object.entries(VISTAS).map(([clave, v]) => (
          <button
            key={clave}
            role="tab"
            aria-selected={vista === clave}
            onClick={() => elegir(clave)}
            className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition-all duration-200 ${
              vista === clave ? "bg-white text-ink shadow-sm" : "text-slate-500 hover:text-slate-700"
            }`}
          >
            {v.texto}
          </button>
        ))}
      </div>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-600">
        {series.map((s) => (
          <span key={s.clave} className="flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full" style={{ backgroundColor: s.color }} />
            {s.texto}
          </span>
        ))}
        {referencia && (
          <span className="flex items-center gap-1.5">
            <span className="w-4 border-t-2 border-dashed" style={{ borderColor: COLOR_REFERENCIA }} />
            {referencia.texto}
          </span>
        )}
        {proyectado && (
          <span className="flex items-center gap-1.5">
            <span className="w-4 border-t-2 border-dashed border-slate-400" />
            Proyección
          </span>
        )}
      </div>
    </div>
  );

  if (!puntos.length) {
    return (
      <div className="mt-3">
        {cabecera}
        <p className="mt-6 text-sm text-slate-500">Falta leer el SIRE de este periodo para armar el gráfico.</p>
      </div>
    );
  }

  const valores = puntos.flatMap((p) => series.map((s) => p[s.clave] ?? 0));
  if (proyectado) valores.push(...Object.values(proyectado));
  const tope = topeDelEje(Math.max(...valores, referencia?.monto || 0));
  const x = (dia) => IZQ + ((dia - 1) / Math.max(diasDelMes - 1, 1)) * (ANCHO - IZQ - DER);
  const y = (v) => ARRIBA + (1 - Math.max(v || 0, 0) / tope) * (ALTO - ARRIBA - ABAJO);
  const dia = (p) => Number(p.fecha.slice(8, 10));
  const piso = ALTO - ABAJO;
  const marcas = [1, 5, 10, 15, 20, 25, diasDelMes].filter((d, i, a) => d <= diasDelMes && a.indexOf(d) === i);
  const punto = activo === null ? null : puntos[activo];
  const anchoDia = (ANCHO - IZQ - DER) / diasDelMes;

  const resumen = enTotales ? (
    <div className="mt-4 grid grid-cols-1 gap-2 sm:grid-cols-3">
      <Cifra color={series[0].color} texto="Ventas del mes" monto={ultimo.ventas_netas ?? 0} />
      <Cifra color={series[1].color} texto="Compras del mes" monto={ultimo.compras_netas ?? 0} />
      <Cifra texto="Ventas menos compras" monto={(ultimo.ventas_netas ?? 0) - (ultimo.compras_netas ?? 0)} sutil />
    </div>
  ) : (
    <div className="mt-4 grid grid-cols-1 gap-2 sm:grid-cols-3">
      {series.map((s) => (
        <Cifra key={s.clave} color={s.color} texto={s.texto} monto={ultimo[s.clave]} sutil={s.clave === "por_pagar"} />
      ))}
    </div>
  );

  return (
    <div className="mt-3">
      {cabecera}
      {resumen}
      <div className="relative mt-3">
        <svg viewBox={`0 0 ${ANCHO} ${ALTO}`} className="w-full" role="img" aria-label={`${conf.texto} del mes día a día`}>
          <defs>
            {series.map((s) => (
              <linearGradient key={s.clave} id={`${idBase}-${s.clave}`} x1="0" x2="0" y1="0" y2="1">
                <stop offset="0%" stopColor={s.color} stopOpacity="0.22" />
                <stop offset="100%" stopColor={s.color} stopOpacity="0" />
              </linearGradient>
            ))}
          </defs>

          {[0, 1, 2, 3, 4].map((i) => {
            const v = (tope / 4) * i;
            return (
              <g key={i}>
                <line x1={IZQ} x2={ANCHO - DER} y1={y(v)} y2={y(v)} stroke="#eef2f7" strokeWidth="1" />
                <text x={IZQ - 10} y={y(v) + 4} textAnchor="end" fontSize="12" fill="#94a3b8">{textoEje(v)}</text>
              </g>
            );
          })}
          {marcas.map((d) => (
            <text key={d} x={x(d)} y={ALTO - 8} textAnchor="middle" fontSize="12" fill="#94a3b8">{d}</text>
          ))}

          {referencia && (
            <g>
              <line x1={IZQ} x2={ANCHO - DER} y1={y(referencia.monto)} y2={y(referencia.monto)}
                stroke={COLOR_REFERENCIA} strokeWidth="1.25" strokeDasharray="4 5" opacity="0.7" />
              {/* A la izquierda: a la derecha va la cifra de la proyeccion. */}
              <text x={IZQ + 8} y={y(referencia.monto) - 7} textAnchor="start" fontSize="12" fill={COLOR_REFERENCIA}
                stroke="white" strokeWidth="4" paintOrder="stroke" strokeLinejoin="round">
                {referencia.texto}: {textoSoles(referencia.monto)}
              </text>
            </g>
          )}

          {hoy && hoy <= diasDelMes && (
            <g>
              <line x1={x(hoy)} x2={x(hoy)} y1={ARRIBA - 8} y2={piso} stroke="#cbd5e1" strokeWidth="1" strokeDasharray="2 3" />
              <text x={x(hoy)} y={ARRIBA - 12} textAnchor="middle" fontSize="12" fontWeight="600" fill="#475569">Hoy</text>
            </g>
          )}

          {series.map((s) => {
            const pts = puntos.map((p) => [x(dia(p)), y(p[s.clave])]);
            const linea = curva(pts);
            return (
              <g key={s.clave}>
                {s.area && (
                  <path d={`${linea} L${pts.at(-1)[0]},${piso} L${pts[0][0]},${piso} Z`} fill={`url(#${idBase}-${s.clave})`} />
                )}
                <path d={linea} fill="none" stroke={s.color} strokeWidth="2.75" strokeLinejoin="round" strokeLinecap="round" />
              </g>
            );
          })}

          {proyectado && dia(ultimo) < diasDelMes && (
            <g>
              {Object.entries(proyectado).map(([clave, valor]) => {
                const s = series.find((z) => z.clave === clave);
                return (
                  <line key={clave} x1={x(dia(ultimo))} y1={y(ultimo[clave])} x2={x(diasDelMes)} y2={y(valor)}
                    stroke={s.color} strokeWidth="2" strokeDasharray="6 6" opacity="0.55" strokeLinecap="round" />
                );
              })}
              {(() => {
                const clave = enTotales ? "ventas_netas" : "por_pagar";
                return (
                  <text x={x(diasDelMes)} y={y(proyectado[clave]) - 9} textAnchor="end" fontSize="12" fontWeight="700"
                    fill="#334155" stroke="white" strokeWidth="4" paintOrder="stroke">
                    {textoSoles(proyectado[clave])}
                  </text>
                );
              })()}
            </g>
          )}

          {/* Punto final de cada serie, para ubicar "donde va hoy". */}
          {!punto && series.map((s) => (
            <circle key={s.clave} cx={x(dia(ultimo))} cy={y(ultimo[s.clave])} r="4" fill={s.color} stroke="white" strokeWidth="2" />
          ))}

          {punto && (
            <g>
              <line x1={x(dia(punto))} x2={x(dia(punto))} y1={ARRIBA} y2={piso} stroke="#cbd5e1" strokeWidth="1" />
              {series.map((s) => (
                <circle key={s.clave} cx={x(dia(punto))} cy={y(punto[s.clave])} r="5" fill="white" stroke={s.color} strokeWidth="2.5" />
              ))}
            </g>
          )}

          {puntos.map((p, i) => (
            <rect key={p.fecha} x={x(dia(p)) - anchoDia / 2} y={ARRIBA} width={anchoDia} height={piso - ARRIBA}
              fill="transparent" onMouseEnter={() => setActivo(i)} onMouseLeave={() => setActivo(null)} />
          ))}
        </svg>

        {punto && (
          <div
            className="pointer-events-none absolute top-2 z-10 min-w-[190px] -translate-x-1/2 rounded-xl border border-slate-100 bg-white/95 px-3 py-2.5 text-xs shadow-soft-lg backdrop-blur"
            style={{ left: `${Math.min(Math.max((x(dia(punto)) / ANCHO) * 100, 14), 86)}%` }}
          >
            <div className="mb-1 font-semibold text-ink">Al {punto.fecha.slice(8, 10)}/{punto.fecha.slice(5, 7)}</div>
            {series.map((s) => (
              <div key={s.clave} className="mt-1 flex items-center justify-between gap-4">
                <span className="flex items-center gap-1.5 text-slate-600">
                  <span className="h-2 w-2 rounded-full" style={{ backgroundColor: s.color }} />
                  {s.texto}
                </span>
                <span className="font-semibold tabular-nums text-ink">{textoSoles(punto[s.clave] ?? 0)}</span>
              </div>
            ))}
            {enTotales && (
              <div className="mt-1.5 flex items-center justify-between gap-4 border-t border-slate-100 pt-1.5 text-slate-500">
                <span>Ventas menos compras</span>
                <span className="font-semibold tabular-nums text-slate-700">
                  {textoSoles((punto.ventas_netas ?? 0) - (punto.compras_netas ?? 0))}
                </span>
              </div>
            )}
          </div>
        )}
      </div>
      <p className="mt-2 text-xs text-slate-500">
        {conf.nota} Cada día se rehace con la fecha de emisión de los comprobantes de la propuesta del SIRE.
        {proyectado ? " En punteado, la proyección al cierre." : ""}
      </p>
    </div>
  );
}
