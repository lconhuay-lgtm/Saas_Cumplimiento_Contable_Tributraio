// Ayudas del modulo Comprobantes de pago (panel /comprobantes y pantalla por empresa).
import { hoyPeruIso } from "./fechas";

/** Los ultimos `cantidad` meses como "AAAA-MM", del actual hacia atras. */
export function ultimosMeses(cantidad) {
  const [anio, mes] = hoyPeruIso().split("-").map(Number);
  return Array.from({ length: cantidad }, (_, atras) => {
    const total = anio * 12 + mes - 1 - atras;
    return `${Math.floor(total / 12)}-${String((total % 12) + 1).padStart(2, "0")}`;
  });
}

export function mayuscula(texto) {
  return texto.charAt(0).toUpperCase() + texto.slice(1);
}
