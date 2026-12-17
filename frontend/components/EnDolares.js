// Importe en la moneda del comprobante (pedido del 17-dic): los montos del SIRE vienen en soles y
// el backend manda total_moneda (total en soles / tipo de cambio, app/moneda.py). Va como segunda
// linea debajo del importe en soles: "US$ 1,000.00 · TC 3.700".
const SIMBOLO = { USD: "US$", EUR: "€" };
const IMPORTE = new Intl.NumberFormat("es-PE", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

export function extranjera(moneda) {
  return !!moneda && moneda !== "PEN";
}

export default function EnDolares({ moneda, totalMoneda, tipoCambio, className = "text-[11px] font-normal text-slate-500" }) {
  if (!extranjera(moneda)) return null;
  const tc = tipoCambio ? ` · TC ${Number(tipoCambio).toFixed(3)}` : "";
  if (totalMoneda === null || totalMoneda === undefined) {
    return <div className={className} title="El SIRE no trae el tipo de cambio de este comprobante">En {moneda}{tc}</div>;
  }
  return (
    <div className={className} title={`Importe en ${moneda}: el total en soles entre el tipo de cambio del SIRE`}>
      {SIMBOLO[moneda] || moneda} {IMPORTE.format(totalMoneda)}{tc}
    </div>
  );
}
