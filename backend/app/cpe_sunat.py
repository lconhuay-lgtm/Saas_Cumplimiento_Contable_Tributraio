"""
Cliente de la Nueva Consulta de comprobantes de pago de SUNAT (Menu SOL
11.38.1.1.1), la API interna que usa la propia pagina de SUNAT:
https://api-cpe.sunat.gob.pe/v1/contribuyente/consultacpe. Solo consultas (GET).

Permiso (verificado el 05/12/2026 con KHASP, sin Chrome, ~3 s):
  1. login del Menu SOL por j_security_check con la Clave SOL (los mismos
     campos del "Ir a SUNAT", app/ingreso_sunat.py);
  2. MenuInternet.htm?action=execute&code=11.38.1.1.1 redirige a
     e-factura.../loader/nuevaconsulta.html?token=<JWT>;
  3. ese token (1 hora) va como "Authorization: Bearer" a la API. Sin
     cabeceras de navegador SUNAT corta la conexion.
El token nunca se escribe en logs ni en la base: vive en memoria del proceso.

La API falla al azar con 500 (la misma consulta responde al rato): en las
pruebas la mayoria salio al 2.o-4.o intento y alguna al 7.o, asi que todo se
reintenta hasta INTENTOS veces. 422 es "No hay resultados" (no existe).
"""
import base64
import logging
import time
from datetime import date
from urllib.parse import parse_qs, urlparse

import requests

from app.ingreso_sunat import descubrir_login
from app.security import clave_para_sunat, usuario_para_sunat

logger = logging.getLogger("app.cpe_sunat")

API = "https://api-cpe.sunat.gob.pe/v1/contribuyente/consultacpe"
OPCION = "11.38.1.1.1"
URL_MENU = "https://e-menu.sunat.gob.pe/cl-ti-itmenu/MenuInternet.htm?action=execute&code={opcion}&s=ww1"
URL_OPCION = URL_MENU.format(opcion=OPCION)
NAVEGADOR = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/156.0.0.0 Safari/537.36"
)
INTENTOS = 8
REINTENTABLES = (0, 500, 502, 503, 504)
TIMEOUT = 60
TIMEOUT_DESCARGA = 300  # el ZIP de un pedido masivo puede pesar decenas de MB
DESCARGA_XML = "1"  # codTipDesc de un pedido masivo: 1 XML, 2 CDR, 3 Excel
PEDIDO_LISTO = "3"  # codEstPedido
# El token dura 1 hora: se renueva 5 minutos antes.
VIDA_TOKEN_SEG = 55 * 60

# codError de un 422: 112 = emision mayor a N meses (va por pedido), 113 = no hay resultados.
ERROR_ANTIGUO = "112"

# Codigo del archivo en la API.
ARCHIVOS_API = {"pdf": "01", "xml": "02", "cdr": "03"}

_dormir = time.sleep  # reemplazable en las pruebas


class ErrorCpe(Exception):
    """SUNAT no respondio bien despues de todos los intentos (o respondio algo inesperado)."""


class NoExiste(ErrorCpe):
    """SUNAT dice "No hay resultados" (422): no tiene ese comprobante o ese archivo."""


class Antiguo(ErrorCpe):
    """
    422 con codError 112: la emision es mas antigua de lo que la consulta
    individual entrega (la pagina de SUNAT crea entonces un pedido en "Descarga
    de Resultados"). No se reintenta: lo antiguo va por pedidos (Fase 4).
    """


class TokenVencido(ErrorCpe):
    """401/403: hay que pedir otro token."""


class ErrorIngreso(ErrorCpe):
    """No se pudo entrar al Menu SOL. rechazada=True si SUNAT volvio a la pantalla de login."""

    def __init__(self, mensaje: str, rechazada: bool = False):
        super().__init__(mensaje)
        self.rechazada = rechazada


def codigo_api(tipo: str, serie: str) -> str:
    """
    Tipo del SIRE (tabla 10) -> codigo de la API. Las notas tienen codigo propio
    segun lo que modifican: F7/F8 (de factura) y B7/B8 (de boleta). Las series
    de boleta empiezan con B (o EB en el portal de SUNAT).
    """
    if tipo in ("07", "08"):
        de_boleta = serie.upper().startswith(("B", "EB"))
        return ("B" if de_boleta else "F") + tipo[1]
    return tipo


def clave_comprobante(ruc_emisor: str, tipo_api: str, serie: str, numero: str, rol: str) -> str:
    """{rucEmisor}-{tipo}-{serie}-{numero}-{filtro}: filtro 1 si lo consulta el emisor, 2 si el receptor."""
    return f"{ruc_emisor}-{tipo_api}-{serie}-{numero}-{'1' if rol == 'emitido' else '2'}"


def _cookie(s: requests.Session, nombre: str) -> str | None:
    """La cookie con ese nombre en cualquier dominio de SUNAT (cookies.get falla si hay dos)."""
    return next((c.value for c in s.cookies if c.name == nombre), None)


def _continuar_sin_codigo(s: requests.Session, url: str, ruc: str):
    """
    Pantalla "Autenticacion de Seguridad" (oauth2/proceso-seguridad) que SUNAT
    muestra a algunos contribuyentes despues de la clave: ofrece un codigo por
    SMS/correo o "Continuar sin codigo" (btnWithOutCode, lo mismo que hace el
    robot en core_scraper/autenticacion.py). El boton hace, con la cookie
    SessionID y la cabecera numRuc: GET .../oauth2/valida-session/{id} y luego
    GET .../oauth2/redireccion-sin-codigo/{id}, que devuelve {"url": ...} para
    seguir al Menu SOL. Verificado con MISKY el 05/12/2026.
    """
    partes = urlparse(url)
    base = f"{partes.scheme}://{partes.netloc}{partes.path.rsplit('/oauth2/', 1)[0]}/oauth2"
    sesion_id = _cookie(s, "SessionID")
    if not sesion_id:
        raise ErrorIngreso("SUNAT pidió un paso de seguridad que no se pudo completar")
    cabeceras = {"numRuc": _cookie(s, "numRuc") or ruc, "Accept": "*/*",
                 "X-Requested-With": "XMLHttpRequest", "Referer": url}
    s.get(f"{base}/valida-session/{sesion_id}", headers=cabeceras, timeout=30)
    r = s.get(f"{base}/redireccion-sin-codigo/{sesion_id}", headers=cabeceras, timeout=30)
    try:
        destino = r.json().get("url")
    except ValueError:
        destino = None
    if r.status_code != 200 or not destino:
        raise ErrorIngreso(f"SUNAT no dejó continuar sin código de seguridad ({r.status_code})")
    return s.get(destino, timeout=30)


def sesion_sol(ruc: str, usuario: str, clave: str) -> requests.Session:
    """Sesion del Menu SOL ya ingresada con la Clave SOL (pasos 1 de arriba). Lanza ErrorIngreso."""
    info = descubrir_login("clasico")
    if not info["ok"]:
        raise ErrorIngreso(info["error"] or "SUNAT no mostró la pantalla de inicio de sesión")
    s = requests.Session()
    s.headers.update({"User-Agent": NAVEGADOR, "Accept-Language": "es-PE,es;q=0.9"})
    try:
        r = s.post(info["accion_url"], data={
            "tipo": "2", "dni": "", "custom_ruc": ruc, "j_username": usuario_para_sunat(usuario), "j_password": clave_para_sunat(clave), "captcha": "",
            "originalUrl": info["original_url"], "lang": info["lang"], "state": info["state"],
        }, timeout=30)
        if "oauth2/proceso-seguridad" in r.url:
            r = _continuar_sin_codigo(s, r.url, ruc)
    except requests.RequestException as e:
        raise ErrorIngreso(f"SUNAT no respondió al ingresar ({e.__class__.__name__})") from e
    if "oauth2/login" in r.url or "j_security_check" in r.url or 'id="btnVolver"' in r.text:
        raise ErrorIngreso("SUNAT no aceptó el usuario o la Clave SOL", rechazada=True)
    return s


def obtener_token(ruc: str, usuario: str, clave: str, opcion: str = OPCION) -> str:
    """
    Token de una opcion del Menu SOL que abre su pagina con ?token= (la Nueva
    Consulta 11.38 por defecto; la Consulta de GRE 62.1.5.1.1 da otro). Lanza ErrorIngreso.
    """
    s = sesion_sol(ruc, usuario, clave)
    try:
        r2 = s.get(URL_MENU.format(opcion=opcion), timeout=30)
    except requests.RequestException as e:
        raise ErrorIngreso(f"SUNAT no respondió al ingresar ({e.__class__.__name__})") from e
    token = parse_qs(urlparse(r2.url).query).get("token", [None])[0]
    if not token:
        raise ErrorIngreso("SUNAT no abrió la Nueva Consulta de comprobantes" if opcion == OPCION else "SUNAT no abrió la Consulta de GRE")
    return token


class ClienteCpe:
    """Llamadas a la API con un token. Una instancia por RUC y por trabajo."""

    def __init__(self, token: str, intentos: int | None = None):
        self.intentos = intentos or INTENTOS
        self.sesion = requests.Session()
        self.sesion.headers.update({
            "Authorization": "Bearer " + token, "Accept": "application/json", "User-Agent": NAVEGADOR,
            "Origin": "https://e-factura.sunat.gob.pe", "Referer": "https://e-factura.sunat.gob.pe/",
            "Accept-Language": "es-PE,es;q=0.9",
        })
        self.llamadas = 0
        self.fallas = 0

    def _get(self, ruta: str, **kw) -> dict:
        return self._llamar(self.sesion.get, ruta, **kw)

    def _llamar(self, metodo, ruta: str, timeout: int = TIMEOUT, **kw) -> dict:
        estado, texto = 0, ""
        for intento in range(self.intentos):
            if intento:
                _dormir(min(1.0 + 0.5 * intento, 4.0))
            self.llamadas += 1
            try:
                r = metodo(API + ruta, timeout=timeout, **kw)
                estado, texto = r.status_code, r.text[:300]
            except requests.RequestException as e:
                estado, texto = 0, e.__class__.__name__
            if estado == 200:
                try:
                    return r.json()
                except ValueError as e:
                    raise ErrorCpe("SUNAT respondió algo que no es JSON") from e
            if estado in (401, 403):
                raise TokenVencido(f"SUNAT rechazó el permiso ({estado})")
            if estado in (404, 422):
                cod, des = _error_422(r)
                if cod == ERROR_ANTIGUO:
                    raise Antiguo(des or "Comprobante antiguo: SUNAT lo entrega solo por pedido")
                raise NoExiste(des or "No hay resultados para la consulta realizada.")
            if estado not in REINTENTABLES:
                break
            self.fallas += 1
        raise ErrorCpe(f"SUNAT no respondió después de {self.intentos} intentos (último: {estado})")

    def comprobante(self, clave: str) -> dict:
        """Datos completos (emisor, receptor, items, totales). Lanza NoExiste si SUNAT no lo tiene."""
        cuerpo = self._get(f"/comprobantes/{clave}")
        lista = cuerpo.get("comprobantes") if isinstance(cuerpo, dict) else None
        if not lista:
            raise NoExiste("No hay resultados")
        return lista[0]

    def archivo(self, clave: str, tipo: str) -> tuple[bytes, str]:
        """(contenido, nombre) del PDF, XML o CDR tal como lo entrega SUNAT (un ZIP)."""
        cuerpo = self._get(f"/comprobantes/{clave}/{ARCHIVOS_API[tipo]}")
        valor = cuerpo.get("valArchivo") if isinstance(cuerpo, dict) else None
        if not valor:
            raise NoExiste("SUNAT no entregó el archivo")
        return base64.b64decode(valor.split("base64,")[-1]), cuerpo.get("nomArchivo") or ""

    # ------------------------------------------------ pedidos masivos ("Descarga de Resultados", 11.38.1.1.2)
    # Formato leido del codigo de la pagina de SUNAT y probado el 07/12/2026 con ZONA SPORT
    # (boletas de 11/2026, XML): SUNAT lo proceso en segundos y entrego un ZIP con un XML
    # por boleta (BOLETA{serie}-{numero}{ruc}.xml). Solo de los ultimos 6 meses.

    def crear_pedido(self, ruc: str, cod_cpe: str, desde: date, hasta: date, tipo_descarga: str = DESCARGA_XML) -> str:
        """Pide a SUNAT los comprobantes EMITIDOS por el RUC de ese tipo entre esas fechas. Devuelve el numero de pedido."""
        cuerpo = {
            "codCpe": cod_cpe, "codTipoConsulta": "2", "codFiltroCpe": "1", "numRucEmisor": "", "docIdeRecep": "",
            "numCpe2": "", "codEstado": "", "fecEmision": f"{desde:%d/%m/%Y}-{hasta:%d/%m/%Y}", "indPedido": "1",
            "codTipDesc": tipo_descarga,
        }
        try:
            respuesta = self._llamar(self.sesion.post, f"/comprobantes/{ruc}/pedidos", json=cuerpo)
        except NoExiste as e:  # 422: SUNAT no acepto el pedido (p. ej. ya hay 10 pendientes)
            raise ErrorCpe(f"SUNAT no aceptó el pedido masivo: {e}") from e
        numero = str(respuesta.get("numPedido") or "") if isinstance(respuesta, dict) else ""
        if not numero:
            raise ErrorCpe("SUNAT no devolvió el número del pedido masivo")
        return numero

    def lista_pedidos(self, ruc: str) -> list[dict]:
        """Los ultimos pedidos del RUC (codEstPedido "3" = listo para bajar)."""
        cuerpo = self._get(f"/comprobantes/{ruc}/resultado", params={
            "codEstadoPedido": "", "codTipoDescarga": "", "codCpe": "", "numPagina": 1, "numPorPagina": 20})
        return list(cuerpo.get("pedidos") or []) if isinstance(cuerpo, dict) else []

    def descarga_pedido(self, ruc: str, id_archivo: str, ind_nube: str = "0") -> bytes:
        """El ZIP de un pedido terminado."""
        cuerpo = self._get(f"/comprobantes/{ruc}/descarga", params={"idNomArcPedido": id_archivo, "indNube": ind_nube},
                           timeout=TIMEOUT_DESCARGA)
        valor = cuerpo.get("valArchivo") if isinstance(cuerpo, dict) else None
        if not valor:
            raise ErrorCpe("SUNAT no entregó el archivo del pedido")
        return base64.b64decode(valor.split("base64,")[-1])


def _error_422(r) -> tuple[str, str]:
    """(codError, desError) del primer error de una respuesta 422 de la API, si lo trae."""
    try:
        errores = r.json().get("errors") or []
        return str(errores[0].get("codError") or ""), str(errores[0].get("desError") or "")[:200]
    except (ValueError, AttributeError, IndexError, TypeError):
        return "", ""
