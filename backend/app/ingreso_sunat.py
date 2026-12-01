"""
Ingreso directo a SUNAT sin abrir Chrome.

Para armar el formulario que se autoenvia en el navegador del usuario (ver
routers/empresas.py::_pagina_autoenvio_sunat) hacen falta la direccion del
login OAuth de SUNAT y sus parametros state, originalUrl y lang. Antes se
sacaban abriendo Chrome en el servidor (adapter.preparar_ingreso_directo*),
y ese Chrome ocupaba uno de los cupos de SUNAT (rate_limit.adquirir_slot_global,
3 en todo el sistema) que tambien usan los robots: con la cola llena el clic
esperaba 45 s y fallaba con "No hay cupo para consultar SUNAT".

Verificado el 01/12/2026 que las mismas paginas entregan esos datos a una
peticion web simple (2-3 s, sin cupo): la pagina de inicio de cada destino
trae en su HTML el enlace oauth2/authen, que redirige a la pantalla de login
con state y originalUrl. Solo se leen paginas publicas, como hacia Chrome; no
se envia ninguna credencial desde el servidor.
"""
import html
import logging
import re
from urllib.parse import parse_qs, urljoin, urlparse

import requests

logger = logging.getLogger("app.ingreso_sunat")

# Las mismas paginas que abria Chrome (adapter.py): Menu SOL ("Operaciones en
# linea"), "Mis Declaraciones y Pagos" (declaraSimplificadaNueva() de sol.html)
# y "DJ Anual" (e-renta).
PAGINAS_INICIO = {
    "clasico": "https://e-menu.sunat.gob.pe/cl-ti-itmenu/MenuInternet.htm",
    "declaraciones": "https://e-menu.sunat.gob.pe/cl-ti-itmenu2/MenuInternetPlataforma.htm?exe=55.1.1.1.1",
    "renta_anual": "https://e-renta.sunat.gob.pe/loader/recaudaciontributaria/declaracionpago/formularios?idFormulario=menu",
}
HOST_LOGIN = "api-seguridad.sunat.gob.pe"
_ENLACE_AUTHEN = re.compile(r"https://api-seguridad\.sunat\.gob\.pe/[^\"'\s<>]+/oauth2/authen\?[^\"'\s<>]+")
_NAVEGADOR = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)


def _es_pantalla_login(url: str) -> bool:
    partes = urlparse(url)
    return partes.hostname == HOST_LOGIN and "/oauth2/login" in partes.path


def descubrir_login(tipo: str, timeout_seg: int = 12) -> dict:
    """
    Mismo resultado que adapter.preparar_ingreso_directo* (ok, accion_url,
    state, original_url, lang, error), sin navegador ni cupo de SUNAT.
    """
    vacio = {"ok": False, "accion_url": None, "state": None, "original_url": None, "lang": None, "error": None}
    try:
        sesion = requests.Session()
        sesion.headers["User-Agent"] = _NAVEGADOR
        inicio = sesion.get(PAGINAS_INICIO[tipo], timeout=timeout_seg)
        inicio.raise_for_status()
        url_login = inicio.url if _es_pantalla_login(inicio.url) else None
        if url_login is None:
            enlace = _ENLACE_AUTHEN.search(inicio.text)
            if not enlace:
                return {**vacio, "error": "SUNAT no devolvió el enlace de inicio de sesión"}
            login = sesion.get(html.unescape(enlace.group(0)), timeout=timeout_seg)
            login.raise_for_status()
            if not _es_pantalla_login(login.url) or "j_security_check" not in login.text:
                return {**vacio, "error": "SUNAT no mostró la pantalla de inicio de sesión de siempre"}
            url_login = login.url
        consulta = parse_qs(urlparse(url_login).query)
        original_url = consulta.get("originalUrl", [None])[0]
        if not original_url:
            return {**vacio, "error": "La pantalla de inicio de sesión de SUNAT no trajo originalUrl"}
        return {
            "ok": True,
            "accion_url": urljoin(url_login, "j_security_check"),
            "state": consulta.get("state", [None])[0],
            "original_url": original_url,
            "lang": consulta.get("lang", ["es-PE"])[0],
            "error": None,
        }
    except requests.RequestException as e:
        return {**vacio, "error": f"SUNAT no respondió ({e.__class__.__name__})"}
