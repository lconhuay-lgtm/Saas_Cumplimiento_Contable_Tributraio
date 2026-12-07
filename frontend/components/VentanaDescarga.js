"use client";
// Ventana "Descargar" de comprobantes: que archivos guardar en la PC, de que
// periodo (un mes, varios meses o un año) y de que libro. Sirve para una
// empresa (su pantalla) o para todas las del panel (masivo).
import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle, ArrowLeft, Calendar, CalendarDays, CalendarRange, Check, CheckCircle2, Download, FileArchive, FileCode2,
  FileSpreadsheet, FileText, Loader2, ShieldCheck, X,
} from "lucide-react";
import { api } from "../lib/api";
import {
  BOTON, CANTIDAD, MAX_MESES, PARTE_LIBRO, PRIMARIO, SELECT, cuentaMeses, guardarComo, mayuscula, megas, moverMes, rangoDelZip,
  ultimosMeses,
} from "../lib/comprobantes";
import { textoPeriodo } from "../lib/liquidacion";
import { useTrabajos } from "../contexts/TrabajosContext";

function Opciones({ valor, onCambiar, opciones }) {
  return (
    <div className="flex flex-wrap rounded-lg border border-slate-200 bg-white p-0.5 shadow-sm">
      {opciones.map((o) => (
        <button
          key={o.id}
          type="button"
          onClick={() => onCambiar(o.id)}
          className={`rounded-md px-3 py-1.5 text-sm font-semibold transition-colors ${
            valor === o.id ? "bg-accent text-white" : "text-slate-600 hover:text-accent"
          }`}
        >
          {o.texto}
        </button>
      ))}
    </div>
  );
}

const ARCHIVOS_DESCARGA = [
  { id: "pdf", texto: "PDF", ayuda: "Para ver e imprimir", Icono: FileText },
  { id: "xml", texto: "XML", ayuda: "Importes exactos, para cruzar con tu contabilidad", Icono: FileCode2 },
  { id: "cdr", texto: "CDR", ayuda: "Constancia de que SUNAT lo aceptó", Icono: ShieldCheck },
];
const NOMBRE_LIBRO = { "": "ventas y compras", RVIE: "ventas", RCE: "compras" };

/** ["PDF", "XML", "CDR"] -> "PDF, XML y CDR" */
function listaHumana(partes) {
  return partes.length < 2 ? partes.join("") : `${partes.slice(0, -1).join(", ")} y ${partes[partes.length - 1]}`;
}

function TarjetaOpcion({ activa, onClick, Icono, titulo, detalle, casilla = false }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={activa}
      className={`flex w-full items-start gap-3 rounded-xl border p-3 text-left transition-all ${
        activa ? "border-accent bg-accent-light ring-2 ring-accent/20" : "border-slate-200 bg-white hover:border-slate-300 hover:bg-slate-50"
      }`}
    >
      <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-lg transition-colors ${activa ? "bg-accent text-white" : "bg-slate-100 text-slate-500"}`}>
        <Icono size={18} strokeWidth={1.75} />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-sm font-semibold text-ink">{titulo}</span>
        {detalle && <span className="mt-0.5 block text-xs leading-snug text-slate-500">{detalle}</span>}
      </span>
      <span
        className={`mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center border transition-colors ${casilla ? "rounded-md" : "rounded-full"} ${
          activa ? "border-accent bg-accent text-white" : "border-slate-300 bg-white"
        }`}
      >
        {activa && <Check size={13} strokeWidth={3} />}
      </span>
    </button>
  );
}

function Circulo({ color, children }) {
  return <div className={`flex h-16 w-16 items-center justify-center rounded-full animate-fade-in-up ${color}`}>{children}</div>;
}

function Dato({ children }) {
  return <span className="rounded-full bg-slate-100 px-2.5 py-1 font-semibold text-slate-600">{children}</span>;
}

/**
 * masivo: todas las empresas del panel (empresas = cuantas), siempre en segundo
 * plano y con una carpeta por empresa. Si no, una empresa (empresaId, ruc).
 */
export function VentanaDescarga({
  empresaId, ruc, empresaNombre, periodo, libroInicial = "", comprobantes = [], onCerrar, onDescargado, masivo = false, empresas = 0,
}) {
  const { seguirZip } = useTrabajos();
  const meses = useMemo(() => ultimosMeses(MAX_MESES + 1), []);
  const anios = useMemo(() => [...new Set(meses.map((m) => Number(m.slice(0, 4))))], [meses]);
  // Que periodo: un mes (cualquiera), varios meses (desde-hasta) o el año.
  const [alcance, setAlcance] = useState("mes");
  const [mes, setMes] = useState(periodo);
  const [desde, setDesde] = useState(() => (meses.includes(moverMes(periodo, -2)) ? moverMes(periodo, -2) : meses[meses.length - 1]));
  const [hasta, setHasta] = useState(periodo);
  const [anio, setAnio] = useState(Number(periodo.slice(0, 4)));
  const [libro, setLibro] = useState(libroInicial);
  const [tipos, setTipos] = useState({ pdf: true, xml: true, cdr: false });
  const [resumen, setResumen] = useState(true);
  // elegir -> bajando -> listo | error; el año pasa por "anual" mientras se prepara en el servidor.
  const [fase, setFase] = useState("elegir");
  const [avance, setAvance] = useState({ recibidos: 0, total: null });
  const [resultado, setResultado] = useState(null);
  const [error, setError] = useState("");
  const [anual, setAnual] = useState(null);
  const urlGuardada = useRef(null);

  useEffect(() => {
    const alPresionar = (e) => e.key === "Escape" && onCerrar();
    window.addEventListener("keydown", alPresionar);
    return () => window.removeEventListener("keydown", alPresionar);
  }, [onCerrar]);

  // El archivo bajado queda en memoria mientras la ventana esta abierta, por si hay que guardarlo otra vez.
  useEffect(() => () => urlGuardada.current && URL.revokeObjectURL(urlGuardada.current), []);

  const consultarZip = () => (masivo ? api.estadoZipMasivoComprobantes() : api.estadoZipAnualComprobantes(empresaId));
  // El aviso de "ZIP listo" sale abajo a la derecha aunque se cierre la ventana o se cambie de pantalla.
  const seguir = () =>
    seguirZip(masivo ? { tipo: "zip_masivo", id: "todas", nombre: "Todas las empresas" } : { tipo: "zip", id: empresaId, nombre: empresaNombre || `RUC ${ruc}` });

  useEffect(() => {
    consultarZip()
      .then((z) => {
        setAnual(z);
        if (["en_cola", "armando"].includes(z?.estado)) seguir();
      })
      .catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [empresaId, masivo]);

  const preparandoAnual = ["en_cola", "armando"].includes(anual?.estado);
  useEffect(() => {
    if (!preparandoAnual) return undefined;
    const t = setInterval(() => consultarZip().then(setAnual).catch(() => {}), 3000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [preparandoAnual, empresaId, masivo]);

  const elegidos = ARCHIVOS_DESCARGA.filter((a) => tipos[a.id]).map((a) => a.id);
  // En el masivo el resumen va dentro de cada carpeta: hace falta al menos un tipo de archivo.
  const soloResumen = !masivo && !elegidos.length && resumen;
  const nada = !elegidos.length && (!resumen || masivo);
  // Los numeros se conocen solo del mes que esta en pantalla.
  const conCuentas = !masivo && alcance === "mes" && mes === periodo;
  const alMomento = !masivo && alcance === "mes";
  const delLibro = comprobantes.filter((c) => !libro || c.libro === libro);
  // Los de baja o anulados en SUNAT no van al ZIP.
  const disponibles = (t) =>
    delLibro.filter((c) => c.estado_sunat !== "1" && c.estado_sunat !== "2" && c.archivos.some((a) => a.tipo === t && a.estado === "ok")).length;
  const sinArchivosDelMes = conCuentas && elegidos.length > 0 && elegidos.every((t) => !disponibles(t));
  const rangoMalo = alcance === "varios" && (desde > hasta ? "El mes inicial va antes del final." : cuentaMeses(desde, hasta) > MAX_MESES ? `Elige hasta ${MAX_MESES} meses.` : "");
  const rango = alcance === "mes" ? { periodo: mes } : alcance === "varios" ? { desde, hasta } : { anio };
  const cuando =
    alcance === "mes"
      ? textoPeriodo(mes)
      : alcance === "varios"
        ? desde === hasta
          ? textoPeriodo(desde)
          : `${textoPeriodo(desde)} a ${textoPeriodo(hasta)} (${cuentaMeses(desde, hasta)} meses)`
        : `todo ${anio}`;
  const textoArchivo = alcance === "mes" ? mes : alcance === "varios" ? (desde === hasta ? desde : `${desde} a ${hasta}`) : anio;
  const parte = PARTE_LIBRO[libro] || "";
  const porcentajeAnual = anual?.total ? Math.min(100, Math.floor((anual.hechos * 100) / anual.total)) : 0;

  async function bajar(pedir, nombre) {
    setError("");
    setFase("bajando");
    setAvance({ recibidos: 0, total: null });
    try {
      const r = await pedir((recibidos, total) => setAvance({ recibidos, total }));
      if (urlGuardada.current) URL.revokeObjectURL(urlGuardada.current);
      urlGuardada.current = r.url;
      guardarComo(r.url, nombre, false);
      setResultado({ ...r, nombre });
      setFase("listo");
      onDescargado?.(nombre);
    } catch (err) {
      setError(err.message);
      setFase("error");
    }
  }

  async function descargar() {
    if (soloResumen) {
      return bajar(
        (p) => api.resumenExcelComprobantes(empresaId, rango, libro, p),
        `Resumen comprobantes ${ruc} ${textoArchivo}${parte}.csv`,
      );
    }
    if (alMomento) {
      return bajar(
        (p) => api.zipComprobantes(empresaId, mes, libro, elegidos.join(","), resumen, p),
        `Comprobantes ${ruc} ${mes}${parte}.zip`,
      );
    }
    setError("");
    try {
      const pedido = masivo
        ? api.pedirZipMasivoComprobantes(rango, libro, elegidos.join(","), resumen)
        : api.pedirZipAnualComprobantes(empresaId, rango, libro, elegidos.join(","), resumen);
      setAnual(await pedido);
      seguir();
      setFase("anual");
    } catch (err) {
      setError(err.message);
      setFase("error");
    }
    return undefined;
  }

  const descripcionAnual = anual
    ? `${listaHumana((anual.tipos || "").split(",").filter(Boolean).map((t) => t.toUpperCase()))} de ${NOMBRE_LIBRO[anual.libro || ""]} ${rangoDelZip(anual)}${
        masivo && anual.empresas ? ` · ${CANTIDAD.format(anual.empresas)} empresas` : ""
      }`
    : "";
  const etiqueta = "mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500";
  let pie;
  let cuerpo;

  if (fase === "bajando") {
    const { recibidos, total } = avance;
    cuerpo = (
      <div className="flex flex-col items-center px-8 py-12 text-center">
        <Circulo color="bg-accent-light">
          <Loader2 size={30} className="animate-spin text-accent" />
        </Circulo>
        <h3 className="mt-4 text-lg font-bold text-ink">{recibidos ? "Descargando..." : "Preparando tu descarga..."}</h3>
        <p className="mt-1 text-sm text-slate-500">
          {recibidos
            ? total
              ? `${megas(recibidos)} de ${megas(total)}`
              : `${megas(recibidos)} recibidos`
            : "Estamos juntando los archivos. Puede tardar unos segundos."}
        </p>
        <div className="mt-5 h-2 w-full max-w-sm overflow-hidden rounded-full bg-slate-100">
          {total ? (
            <div className="h-full rounded-full bg-accent transition-all duration-300" style={{ width: `${Math.min(100, (recibidos * 100) / total)}%` }} />
          ) : (
            <div className="h-full w-full animate-pulse rounded-full bg-accent/40" />
          )}
        </div>
      </div>
    );
  } else if (fase === "listo" && resultado) {
    cuerpo = (
      <div className="flex flex-col items-center px-8 py-10 text-center">
        <Circulo color="bg-emerald-50">
          <CheckCircle2 size={36} strokeWidth={1.75} className="text-emerald-600" />
        </Circulo>
        <h3 className="mt-4 text-xl font-bold text-ink">¡Descarga lista!</h3>
        <p className="mt-1 text-sm text-slate-600">
          Se guardó en tu carpeta de <span className="font-semibold">Descargas</span>:
        </p>
        <p className="mt-3 flex max-w-full items-center gap-2 break-all rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-sm font-semibold text-ink">
          {resultado.nombre.endsWith(".csv") ? <FileSpreadsheet size={16} className="shrink-0 text-emerald-600" /> : <FileArchive size={16} className="shrink-0 text-accent" />}
          {resultado.nombre}
        </p>
        <div className="mt-3 flex flex-wrap justify-center gap-2 text-xs">
          {resultado.archivos != null && <Dato>{CANTIDAD.format(resultado.archivos)} archivos</Dato>}
          <Dato>{megas(resultado.bytes)}</Dato>
        </div>
        <p className="mt-5 text-xs text-slate-500">
          ¿No aparece?{" "}
          <button onClick={() => guardarComo(resultado.url, resultado.nombre, false)} className="font-semibold text-accent hover:underline">
            Guárdalo otra vez
          </button>
        </p>
      </div>
    );
    pie = (
      <>
        <button onClick={() => setFase(anual && !alMomento ? "anual" : "elegir")} className={BOTON}>
          Descargar otra cosa
        </button>
        <button onClick={onCerrar} className={PRIMARIO}>
          <Check size={15} strokeWidth={2.25} />
          Listo
        </button>
      </>
    );
  } else if (fase === "error") {
    cuerpo = (
      <div className="flex flex-col items-center px-8 py-10 text-center">
        <Circulo color="bg-red-50">
          <AlertTriangle size={30} strokeWidth={1.75} className="text-red-600" />
        </Circulo>
        <h3 className="mt-4 text-lg font-bold text-ink">No se pudo descargar</h3>
        <p className="mt-1 max-w-md text-sm text-slate-600">{error}</p>
      </div>
    );
    pie = (
      <>
        <button onClick={onCerrar} className={BOTON}>Cerrar</button>
        <button onClick={() => setFase("elegir")} className={PRIMARIO}>
          <ArrowLeft size={15} strokeWidth={1.75} />
          Volver a las opciones
        </button>
      </>
    );
  } else if (fase === "anual" && anual) {
    const listo = anual.estado === "listo";
    cuerpo = (
      <div className="flex flex-col items-center px-8 py-10 text-center">
        {listo ? (
          <Circulo color="bg-emerald-50">
            <CheckCircle2 size={36} strokeWidth={1.75} className="text-emerald-600" />
          </Circulo>
        ) : ["vacio", "error"].includes(anual.estado) ? (
          <Circulo color="bg-amber-50">
            <AlertTriangle size={30} strokeWidth={1.75} className="text-amber-600" />
          </Circulo>
        ) : (
          <Circulo color="bg-accent-light">
            <Loader2 size={30} className="animate-spin text-accent" />
          </Circulo>
        )}
        <h3 className="mt-4 text-lg font-bold text-ink">
          {{
            en_cola: "En cola",
            armando: `Preparando el ZIP ${rangoDelZip(anual)}`,
            listo: `Tu ZIP ${rangoDelZip(anual)} está listo`,
            vacio: "No hay archivos para ese pedido",
            error: "No se pudo preparar el ZIP",
          }[anual.estado] || "ZIP de comprobantes"}
        </h3>
        <p className="mt-1 text-sm text-slate-500">{descripcionAnual}</p>
        {anual.estado === "armando" && (
          <>
            <div className="mt-5 h-2.5 w-full max-w-sm overflow-hidden rounded-full bg-slate-100">
              <div className="h-full rounded-full bg-accent transition-all duration-500" style={{ width: `${porcentajeAnual}%` }} />
            </div>
            <p className="mt-2 text-xs text-slate-500">
              {porcentajeAnual} % · {CANTIDAD.format(anual.hechos)} de {CANTIDAD.format(anual.total)} comprobantes
              {masivo && anual.empresas ? ` · empresa ${Math.min(anual.empresas, (anual.empresas_hechas || 0) + 1)} de ${anual.empresas}` : ""}
            </p>
          </>
        )}
        {listo && (
          <div className="mt-3 flex flex-wrap justify-center gap-2 text-xs">
            <Dato>{CANTIDAD.format(anual.archivos || 0)} archivos</Dato>
            <Dato>{megas(anual.tamano || 0)}</Dato>
          </div>
        )}
        {preparandoAnual && (
          <p className="mt-5 max-w-sm text-xs text-slate-500">
            {anual.estado === "en_cola" ? "Empieza en cuanto se libere un robot. " : ""}Puedes cerrar esta ventana o ir a otra pantalla:
            sigue preparándose y te avisamos abajo a la derecha cuando esté listo.
          </p>
        )}
        {anual.estado === "vacio" && <p className="mt-3 max-w-sm text-sm text-slate-600">Todavía no hay archivos de ese tipo traídos de SUNAT {rangoDelZip(anual).replace(/^del? /, "en ")}.</p>}
      </div>
    );
    pie = (
      <>
        <button onClick={() => setFase("elegir")} className={BOTON}>
          <ArrowLeft size={15} strokeWidth={1.75} />
          Otras opciones
        </button>
        {listo ? (
          <button
            onClick={() =>
              bajar(
                (p) => (masivo ? api.zipMasivoComprobantes(p) : api.zipAnualComprobantes(empresaId, p)),
                anual.nombre || (masivo ? "Comprobantes de todas las empresas.zip" : `Comprobantes ${ruc} ${anual.anio}.zip`),
              )
            }
            className={PRIMARIO}
          >
            <Download size={15} strokeWidth={1.75} />
            Descargar ZIP
          </button>
        ) : (
          <button onClick={onCerrar} className={PRIMARIO}>Cerrar</button>
        )}
      </>
    );
  } else {
    const ventas = comprobantes.filter((c) => c.libro === "RVIE").length;
    const compras = comprobantes.filter((c) => c.libro === "RCE").length;
    cuerpo = (
      <div className="space-y-5 px-6 py-5">
        {anual && ["en_cola", "armando", "listo"].includes(anual.estado) && (
          <button
            onClick={() => setFase("anual")}
            className="flex w-full items-center gap-3 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-left text-sm transition-colors hover:bg-emerald-100"
          >
            {anual.estado === "listo" ? (
              <CheckCircle2 size={18} className="shrink-0 text-emerald-600" />
            ) : (
              <Loader2 size={18} className="shrink-0 animate-spin text-emerald-600" />
            )}
            <span className="flex-1 text-emerald-800">
              ZIP {rangoDelZip(anual)}: {anual.estado === "listo" ? "listo para descargar" : `preparándose (${porcentajeAnual} %)`}
            </span>
            <span className="text-xs font-semibold text-emerald-700">Ver</span>
          </button>
        )}

        <div>
          <p className={etiqueta}>1. ¿Qué periodo?</p>
          <div className="grid gap-2 sm:grid-cols-3">
            <TarjetaOpcion
              activa={alcance === "mes"}
              onClick={() => setAlcance("mes")}
              Icono={CalendarDays}
              titulo="Un mes"
              detalle={masivo ? "Una carpeta por empresa" : "Se descarga al momento"}
            />
            <TarjetaOpcion
              activa={alcance === "varios"}
              onClick={() => setAlcance("varios")}
              Icono={CalendarRange}
              titulo="Varios meses"
              detalle="Una carpeta por mes"
            />
            <TarjetaOpcion
              activa={alcance === "anio"}
              onClick={() => setAlcance("anio")}
              Icono={Calendar}
              titulo="Todo el año"
              detalle="De enero a diciembre"
            />
          </div>
          <div className="mt-3 flex flex-wrap items-center gap-2 rounded-xl bg-slate-50 px-4 py-3 text-sm">
            {alcance === "mes" && (
              <>
                <label htmlFor="descarga-mes" className="font-semibold text-slate-600">Mes</label>
                <select id="descarga-mes" value={mes} onChange={(e) => setMes(e.target.value)} className={SELECT}>
                  {meses.map((m) => (
                    <option key={m} value={m}>{mayuscula(textoPeriodo(m))}</option>
                  ))}
                </select>
                <span className="text-xs text-slate-500">
                  {conCuentas
                    ? `${CANTIDAD.format(comprobantes.length)} comprobantes (el mes que tienes abierto)`
                    : masivo
                      ? "Se prepara en segundo plano y te avisamos"
                      : "Puedes elegir cualquier mes"}
                </span>
              </>
            )}
            {alcance === "varios" && (
              <>
                <label htmlFor="descarga-desde" className="font-semibold text-slate-600">Desde</label>
                <select id="descarga-desde" value={desde} onChange={(e) => setDesde(e.target.value)} className={SELECT}>
                  {meses.map((m) => (
                    <option key={m} value={m}>{mayuscula(textoPeriodo(m))}</option>
                  ))}
                </select>
                <label htmlFor="descarga-hasta" className="font-semibold text-slate-600">hasta</label>
                <select id="descarga-hasta" value={hasta} onChange={(e) => setHasta(e.target.value)} className={SELECT}>
                  {meses.map((m) => (
                    <option key={m} value={m}>{mayuscula(textoPeriodo(m))}</option>
                  ))}
                </select>
                <span className={`text-xs ${rangoMalo ? "font-semibold text-amber-700" : "text-slate-500"}`}>
                  {rangoMalo || `${cuentaMeses(desde, hasta)} ${cuentaMeses(desde, hasta) === 1 ? "mes" : "meses"} · se prepara en segundo plano`}
                </span>
              </>
            )}
            {alcance === "anio" && (
              <>
                <label htmlFor="descarga-anio" className="font-semibold text-slate-600">Año</label>
                <select id="descarga-anio" value={anio} onChange={(e) => setAnio(Number(e.target.value))} className={SELECT}>
                  {anios.map((a) => (
                    <option key={a} value={a}>{a}</option>
                  ))}
                </select>
                <span className="text-xs text-slate-500">Se prepara en segundo plano y te avisamos aquí</span>
              </>
            )}
          </div>
        </div>

        <div>
          <p className={etiqueta}>2. ¿De qué libro?</p>
          <Opciones
            valor={libro}
            onCambiar={setLibro}
            opciones={[
              { id: "", texto: "Ventas y compras" },
              { id: "RVIE", texto: conCuentas ? `Solo ventas (${CANTIDAD.format(ventas)})` : "Solo ventas" },
              { id: "RCE", texto: conCuentas ? `Solo compras (${CANTIDAD.format(compras)})` : "Solo compras" },
            ]}
          />
        </div>

        <div>
          <p className={etiqueta}>
            3. ¿Qué archivos? <span className="font-normal normal-case tracking-normal text-slate-400">Marca uno o varios</span>
          </p>
          <div className="grid gap-2 sm:grid-cols-2">
            {ARCHIVOS_DESCARGA.map((a) => (
              <TarjetaOpcion
                key={a.id}
                casilla
                activa={tipos[a.id]}
                onClick={() => setTipos((t) => ({ ...t, [a.id]: !t[a.id] }))}
                Icono={a.Icono}
                titulo={conCuentas ? `${a.texto} · ${CANTIDAD.format(disponibles(a.id))} disponibles` : a.texto}
                detalle={a.ayuda}
              />
            ))}
            <TarjetaOpcion
              casilla
              activa={resumen}
              onClick={() => setResumen((r) => !r)}
              Icono={FileSpreadsheet}
              titulo="Resumen para Excel"
              detalle={
                masivo
                  ? "Uno por empresa, dentro de su carpeta: fecha, número, RUC, total y qué archivos tiene"
                  : "Una fila por comprobante: fecha, número, RUC, total y qué archivos tiene"
              }
            />
          </div>
        </div>

        <div className={`rounded-xl px-4 py-3 text-sm ${nada || sinArchivosDelMes || rangoMalo ? "bg-amber-50 text-amber-800" : "bg-slate-50 text-slate-700"}`}>
          {nada
            ? masivo
              ? "Marca al menos un tipo de archivo: PDF, XML o CDR."
              : "Marca al menos una opción para descargar."
            : rangoMalo
              ? rangoMalo
            : soloResumen
              ? `Vas a descargar un archivo Excel con el resumen de ${NOMBRE_LIBRO[libro]} de ${cuando}.`
              : sinArchivosDelMes
                ? `Todavía no hay ${listaHumana(elegidos.map((t) => t.toUpperCase()))} traídos de SUNAT en ${cuando}. Usa “Traer de SUNAT” o marca otro tipo.`
                : masivo
                  ? `Vas a descargar un ZIP con los ${listaHumana(elegidos.map((t) => t.toUpperCase()))} de ${NOMBRE_LIBRO[libro]} de ${cuando} de ${CANTIDAD.format(
                      empresas,
                    )} empresas, una carpeta por empresa${resumen ? " con su resumen para Excel" : ""}. Solo entra lo que ya se trajo de SUNAT.`
                  : `Vas a descargar un ZIP con los ${listaHumana(elegidos.map((t) => t.toUpperCase()))} de ${NOMBRE_LIBRO[libro]} de ${cuando}${
                      resumen ? ", más el resumen para Excel" : ""
                    }.`}
        </div>
      </div>
    );
    pie = (
      <>
        <button onClick={onCerrar} className={BOTON}>Cancelar</button>
        <button onClick={descargar} disabled={nada || sinArchivosDelMes || !!rangoMalo} className={PRIMARIO}>
          {soloResumen ? <FileSpreadsheet size={15} strokeWidth={1.75} /> : <Download size={15} strokeWidth={1.75} />}
          {soloResumen ? "Descargar Excel" : alMomento ? "Descargar ZIP" : "Preparar ZIP"}
        </button>
      </>
    );
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-ink/40 p-4" onClick={onCerrar}>
      <div className="flex max-h-full w-full max-w-2xl flex-col rounded-2xl bg-white shadow-soft-lg animate-fade-in-up" onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center gap-3 border-b border-slate-100 px-6 py-4">
          <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-accent-light text-accent">
            <Download size={20} strokeWidth={1.75} />
          </span>
          <div className="flex-1">
            <h2 className="text-lg font-bold text-ink">{masivo ? "Descargar ZIP de todas las empresas" : "Descargar comprobantes"}</h2>
            <p className="text-xs text-slate-500">
              {masivo
                ? `Todas las empresas del panel con Clave SOL validada (${CANTIDAD.format(empresas)}): lo que ya se trajo de SUNAT.`
                : "Guarda en tu computadora lo que ya se trajo de SUNAT."}
            </p>
          </div>
          <button onClick={onCerrar} className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-ink" aria-label="Cerrar">
            <X size={18} strokeWidth={1.75} />
          </button>
        </div>
        <div className="overflow-y-auto">{cuerpo}</div>
        {pie && <div className="flex justify-end gap-3 border-t border-slate-100 px-6 py-4">{pie}</div>}
      </div>
    </div>
  );
}

/** Aviso abajo a la derecha cuando termina una descarga. */
export function AvisoDescarga({ nombre, onCerrar }) {
  useEffect(() => {
    const t = setTimeout(onCerrar, 7000);
    return () => clearTimeout(t);
  }, [nombre, onCerrar]);
  return (
    <div className="fixed bottom-6 right-6 z-[70] flex max-w-sm items-start gap-3 rounded-xl border border-emerald-200 bg-white px-4 py-3 shadow-soft-lg animate-fade-in-up">
      <CheckCircle2 size={20} className="mt-0.5 shrink-0 text-emerald-600" />
      <div className="min-w-0 text-sm">
        <p className="font-semibold text-ink">Descarga lista</p>
        <p className="break-all text-xs text-slate-500">{nombre} · en tu carpeta de Descargas</p>
      </div>
      <button onClick={onCerrar} className="rounded p-0.5 text-slate-400 hover:text-ink" aria-label="Cerrar aviso">
        <X size={14} />
      </button>
    </div>
  );
}

