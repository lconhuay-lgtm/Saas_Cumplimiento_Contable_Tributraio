"""
Cliente de la Consulta de GRE de SUNAT (Menu SOL 62.1.5.1.1), la API interna
que usa la propia pagina de SUNAT: https://api-cpe.sunat.gob.pe/v1/contribuyente/gre/comprobantes.
Solo consultas (GET). Verificado el 07/12/2026 con MISKY, CARTER y otras 48
empresas (Fase 0 de PLAN_GUIAS_DE_REMISION.md).

Permiso: igual que la Nueva Consulta de comprobantes (app/cpe_sunat.py), pero
con la opcion 62.1.5.1.1: su token es otro (el de la 11.38 da 401 aca).

Lo que hay que saber:
- Lista (busqueda masiva): fechas aaaa-mm-dd, **maximo 30 dias** (422 cod 2026)
  y **maximo 100 guias** por consulta (422 cod 2021): hay que acotar por
  dias, por rango de horas (rangoHoras 1..6, bloques de 4 horas, parametro
  1047) o por serie.
- PDF y XML: {"pdf": base64} / {"xml": base64}. Sin las cabeceras
  sec-fetch-* del navegador SUNAT corta la conexion. No hay CDR (404).
- Falla al azar con 500 como la otra API: se reintenta.
- Una guia o un archivo que no existe da 422 (cod 2047 / 2048), no 404.
El token nunca se escribe en logs ni en la base.
"""
import base64
import logging
import time

import requests

from app.cpe_sunat import (
    INTENTOS, NAVEGADOR, REINTENTABLES, TIMEOUT, ErrorCpe, NoExiste, TokenVencido, obtener_token,
)

logger = logging.getLogger("app.gre_sunat")

API = "https://api-cpe.sunat.gob.pe/v1/contribuyente/gre/comprobantes"
OPCION = "62.1.5.1.1"
POR_PAGINA = 100
RANGOS_HORAS = ("1", "2", "3", "4", "5", "6")  # 00-03, 04-07, 08-11, 12-15, 16-19, 20-23 h (parametro 1047)
ERROR_SATURADO = "2021"  # mas de 100 guias en la consulta
# 422 con estos codigos = no existe (SUNAT no usa 404): 2047 "Comprobante no existe", 2048 "Documento xml no existe"
ERRORES_NO_EXISTE = {"2047", "2048"}

_dormir = time.sleep  # reemplazable en las pruebas


class Saturado(ErrorCpe):
    """La consulta de la lista tiene mas de 100 guias: hay que acotarla."""


def obtener_token_gre(ruc: str, usuario: str, clave: str) -> str:
    """Token de la Consulta de GRE para ese RUC. Lanza ErrorIngreso."""
    return obtener_token(ruc, usuario, clave, OPCION)


def _errores(r) -> list[dict]:
    try:
        cuerpo = r.json()
        return list(cuerpo.get("errors") or []) if isinstance(cuerpo, dict) else []
    except ValueError:
        return []


class ClienteGre:
    """Llamadas a la API de guias con un token. Una instancia por RUC y por trabajo."""

    def __init__(self, token: str, intentos: int | None = None):
        self.intentos = intentos or INTENTOS
        self.sesion = requests.Session()
        self.sesion.headers.update({
            "Authorization": "Bearer " + token, "Accept": "application/json, text/plain, */*",
            "User-Agent": NAVEGADOR, "Origin": "https://e-factura.sunat.gob.pe",
            "Referer": "https://e-factura.sunat.gob.pe/", "Accept-Language": "es-PE,es;q=0.9",
            "sec-fetch-mode": "cors", "sec-fetch-site": "same-site", "sec-fetch-dest": "empty",
        })
        self.llamadas = 0
        self.fallas = 0

    def _get(self, ruta: str, **kw) -> dict | list:
        estado, texto = 0, ""
        for intento in range(self.intentos):
            if intento:
                _dormir(min(1.0 + 0.5 * intento, 4.0))
            self.llamadas += 1
            try:
                r = self.sesion.get(API + ruta, timeout=TIMEOUT, **kw)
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
            if estado == 404:
                raise NoExiste("SUNAT no tiene esa guía")
            if estado == 422:
                errores = _errores(r)
                codigos = {str(e.get("cod") or e.get("codError") or "") for e in errores}
                mensaje = "; ".join(str(e.get("msg") or e.get("desError") or "") for e in errores)[:300]
                if ERROR_SATURADO in codigos:
                    raise Saturado(mensaje or "Más de 100 guías en la consulta")
                if codigos & ERRORES_NO_EXISTE:
                    raise NoExiste(mensaje or "SUNAT no tiene esa guía")
                raise ErrorCpe(f"SUNAT rechazó la consulta: {mensaje or texto}")
            if estado not in REINTENTABLES:
                break
            self.fallas += 1
        raise ErrorCpe(f"SUNAT no respondió después de {self.intentos} intentos (último: {estado})")

    def lista(self, desde: str, hasta: str, tipo: str, emisor: str = "", receptor: str = "", serie: str = "",
              rango_horas: str = "") -> list[dict]:
        """
        Guias de un tramo (fechas aaaa-mm-dd, hasta 30 dias). Lanza Saturado si
        hay mas de 100. Recorre las paginas por si SUNAT pagina.
        """
        items: list[dict] = []
        pagina = 1
        while True:
            cuerpo = self._get("", params={
                "numRucEmisor": emisor, "numRucReceptor": receptor, "codCpe": tipo, "numSerie": serie, "numCpe": "",
                "fecEmisionIni": desde, "fecEmisionFin": hasta, "codEstado": "", "codSubEstado": "",
                "rangoHoras": rango_horas, "page": str(pagina), "per_page": str(POR_PAGINA), "tipBusqueda": "2",
            })
            lote = list(cuerpo.get("items") or []) if isinstance(cuerpo, dict) else []
            items += lote
            total = int(((cuerpo.get("paginacion") or {}).get("totalRegistros") or 0)) if isinstance(cuerpo, dict) else 0
            if not lote or len(items) >= total:
                return items
            pagina += 1

    def guia(self, identificador: str) -> dict:
        """Datos completos de una guia ({ruc}-{tipo}-{serie}-{numero}). Lanza NoExiste."""
        cuerpo = self._get(f"/{identificador}")
        if not isinstance(cuerpo, dict) or not cuerpo.get("numSerie"):
            raise NoExiste("SUNAT no tiene esa guía")
        return cuerpo

    def archivo(self, identificador: str, tipo: str) -> bytes:
        """El PDF o el XML de la guia, ya sin el base64."""
        cuerpo = self._get(f"/{identificador}/descarga/{tipo}")
        valor = cuerpo.get(tipo) if isinstance(cuerpo, dict) else None
        if not valor:
            raise NoExiste("SUNAT no entregó el archivo")
        return base64.b64decode(valor.split("base64,")[-1])

    def pdf_por_qr(self, url: str) -> bytes:
        """Respaldo del PDF: el enlace del QR de la guia (emision.desQr), que no pide permiso."""
        if not url.startswith("https://e-factura.sunat.gob.pe/"):
            raise ErrorCpe("Enlace del QR inesperado")
        try:
            r = requests.get(url, headers={"User-Agent": NAVEGADOR}, timeout=TIMEOUT)
        except requests.RequestException as e:
            raise ErrorCpe(f"SUNAT no respondió al PDF del QR ({e.__class__.__name__})") from e
        if r.status_code != 200 or not r.content.startswith(b"%PDF"):
            raise ErrorCpe(f"SUNAT no entregó el PDF del QR ({r.status_code})")
        return r.content
