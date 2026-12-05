import { AlertTriangle } from "lucide-react";
import { textoPeriodo, textoSoles } from "../../../../../lib/liquidacion";

// Liquidaciones de compra emitidas (Menu SOL, aceptadas) en meses ya
// presentados que no estan en el preliminar del SIRE: el calculo no las cuenta
// (backend: app/comprobantes_vigentes.lc_fuera_del_preliminar).
function dia(iso) {
  if (!iso) return "";
  const [a, m, d] = iso.slice(0, 10).split("-");
  return `${d}/${m}/${a}`;
}

export default function AlertaLcFuera({ lcs, conMes = false }) {
  if (!lcs?.length) return null;
  const una = lcs.length === 1;
  return (
    <div className="mt-4 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
      <div className="flex items-center gap-2 font-semibold">
        <AlertTriangle size={16} strokeWidth={1.75} />
        {una
          ? "1 liquidación de compra emitida no está en el preliminar del SIRE"
          : `${lcs.length} liquidaciones de compra emitidas no están en el preliminar del SIRE`}
      </div>
      <p className="mt-1 text-amber-800">
        {una ? "Figura" : "Figuran"} como {una ? "aceptada" : "aceptadas"} en el Menú SOL, pero la empresa no {una ? "la" : "las"} anotó
        en el registro de compras del mes, así que el cálculo no {una ? "la" : "las"} cuenta. Revisa si falta anotar{una ? "la" : "las"} o
        si se {una ? "reemplazó" : "reemplazaron"} por otra.
      </p>
      <ul className="mt-2 space-y-1">
        {lcs.map((l) => (
          <li key={l.car} className="flex flex-wrap gap-x-2 tabular-nums">
            <span className="font-semibold">{l.serie}-{l.numero}</span>
            <span>· {dia(l.fecha_emision)}{conMes ? ` (${textoPeriodo(l.periodo)})` : ""}</span>
            <span>· {l.vendedor || "Sin nombre"} ({l.doc_vendedor})</span>
            <span>· {l.moneda && l.moneda !== "PEN" ? `${l.moneda} ${l.total.toFixed(2)}` : textoSoles(l.total)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
