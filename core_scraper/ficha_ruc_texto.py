"""
Datos que se sacan del texto de la Ficha RUC del Menu SOL (el iframe que
abre deteccion_estado._leer_estado_contribuyente). Sin dependencias, para
probarlo sin navegador.

En la ficha SUNAT pone cada etiqueta y su valor en celdas separadas, asi que
el valor puede venir en la misma linea o en la siguiente, con o sin ":".
Ejemplo real (Ficha RUC en PDF, 26/09/2026):
  "Fecha de Inscripción 19/01/2021 Fecha de Inicio de Actividades 01/01/2021"
"""
import re

_FECHA = re.compile(r"(\d{2})/(\d{2})/(\d{4})")
_ETIQUETA_INICIO = re.compile(r"FECHA\s+DE\s+INICIO\s+DE\s+ACTIVIDADES", re.I)


def fecha_inicio_actividades(texto: str | None) -> str | None:
    """La "Fecha de Inicio de Actividades" como "dd/mm/aaaa", o None si no esta."""
    if not texto:
        return None
    m = _ETIQUETA_INICIO.search(texto)
    if not m:
        return None
    # La primera fecha justo despues de la etiqueta (no mas alla de unos
    # caracteres: si la celda vino vacia, no se toma la de otra etiqueta).
    f = _FECHA.search(texto[m.end():m.end() + 40])
    if not f:
        return None
    dia, mes, anio = (int(x) for x in f.groups())
    if not (1 <= dia <= 31 and 1 <= mes <= 12 and 1900 <= anio <= 2100):
        return None
    return f.group(0)
