"""
CCI Unico de SUNAT: las cuentas interbancarias que la empresa tiene inscritas
en SUNAT para devoluciones, drawback, detracciones (SPOT) y pagos del Estado
como el BonoMYPE.

Menu SOL 77.1.1.1.1 "CCI Unico > Inscripcion CCI Unico > Registro CCI Unico"
(verificado el 30/11/2026 con BASCAT y KALLPA WARMY). La pantalla
(ww1.sunat.gob.pe/cl-ti-itcciunico/consultaIndividual.htm) carga su tabla con
un POST a ?action=obtenerCCI que devuelve {"beanErr": ..., "resultado": [...]}.

SOLO LECTURA: la misma pantalla tiene registrarCCI, darBajaCCI y
asignarOficioCci; aca solo se pide obtenerCCI.
"""
import json
import logging
import time

import config
from adapter import _abrir_opcion_menu_sol, error_inicio_sesion
from selenium.webdriver.common.by import By
from web_navigation import SunatWebNavigator

logger = logging.getLogger("core_scraper.lector_cci")

CODIGO_MENU = "77.1.1.1.1"
IDS_MENU = ("nivel1_77", "nivel2_77_1", "nivel3_77_1_1", "nivel4_77_1_1_1_1")

_JS_OBTENER_CCI = """
var done = arguments[arguments.length - 1];
fetch('consultaIndividual.htm?action=obtenerCCI', {method: 'POST', credentials: 'include',
    headers: {'Content-Type': 'application/json; charset=utf-8', 'X-Requested-With': 'XMLHttpRequest'}})
  .then(function (r) { return r.text().then(function (t) { done([r.status, t]); }); })
  .catch(function (e) { done([0, String(e)]); });
"""


def _texto(valor) -> str:
    texto = " ".join(str(valor or "").split())
    return "" if texto == "-" else texto


def normalizar_cuenta(crudo: dict) -> dict:
    """Una fila de "resultado". estado: "Válido", o el que muestre SUNAT (rechazado, en validacion...)."""
    return {
        "banco": _texto(crudo.get("banco")),
        "cci": "".join(ch for ch in str(crudo.get("codigoCCI") or "") if ch.isdigit()),
        "fuente": _texto(crudo.get("fuente")),
        "estado": _texto(crudo.get("estadoActual")),
        "motivo_rechazo": _texto(crudo.get("motivoRechazo")),
        "fecha_registro": _texto(crudo.get("fechaRegistro")),
        "convenio_cce": _texto(crudo.get("convenioCCE")),
        "devolucion_de_oficio": bool(crudo.get("indicadorCciOficio")),
    }


def es_valida(cuenta: dict) -> bool:
    return cuenta.get("estado", "").strip().lower().startswith("v")


def _entrar_marco_cci(driver, segundos: int = 40) -> bool:
    for _ in range(segundos):
        driver.switch_to.default_content()
        for marco in driver.find_elements(By.TAG_NAME, "iframe"):
            try:
                driver.switch_to.frame(marco)
                if "itcciunico" in driver.execute_script("return location.href"):
                    return True
            except Exception:
                pass
            driver.switch_to.default_content()
        time.sleep(1)
    return False


def leer_cci_unico(
    ruc: str,
    usuario_sol: str,
    clave_sol: str,
    razon_social: str = "",
    headless: bool = True,
    on_progreso=None,
) -> dict:
    """
    Returns:
        {"ok": bool, "error": str | None, "credenciales_rechazadas": bool, "cuentas": [normalizar_cuenta]}
    """
    def _reportar(etapa):
        if on_progreso:
            try:
                on_progreso(etapa)
            except Exception as e:
                logger.warning(f"El callback de progreso fallo: {e}")

    vacio = {"ok": False, "error": None, "credenciales_rechazadas": False, "cuentas": []}
    empresa = {"ruc": ruc, "usuario": usuario_sol, "clave": clave_sol, "razon_social": razon_social}
    navegador = SunatWebNavigator(empresa=empresa, headless=headless)
    try:
        if not navegador.initialize_browser():
            return {**vacio, "error": "No se pudo iniciar el navegador"}
        _reportar("autenticando")
        navegador.driver.get(config.URL_SUNAT)
        time.sleep(3)
        if not navegador._hacer_clicks_sunat(empresa):
            return {**vacio, "error": error_inicio_sesion(navegador),
                    "credenciales_rechazadas": navegador.credenciales_rechazadas}
        driver = navegador.driver
        driver.switch_to.default_content()
        navegador._cerrar_alerta_si_aparece()

        _reportar("leyendo_cci")
        error_menu = _abrir_opcion_menu_sol(navegador, IDS_MENU, CODIGO_MENU, "el Registro CCI Unico")
        if error_menu:
            return {**vacio, "error": error_menu}
        if not _entrar_marco_cci(driver):
            navegador._guardar_captura_error("cci_unico_sin_pantalla")
            return {**vacio, "error": "No termino de cargar la pantalla del CCI Unico"}

        driver.set_script_timeout(60)
        status, texto = driver.execute_async_script(_JS_OBTENER_CCI)
        try:
            respuesta = json.loads(texto) if status == 200 else None
        except ValueError:
            respuesta = None
        if not isinstance(respuesta, dict) or not isinstance(respuesta.get("resultado", []), list):
            logger.warning(f"CCI {ruc}: respuesta inesperada (HTTP {status}): {str(texto)[:200]}")
            return {**vacio, "error": f"SUNAT no devolvio los CCI (HTTP {status})"}
        if respuesta.get("beanErr"):
            return {**vacio, "error": f"SUNAT: {str(respuesta['beanErr'])[:200]}"}
        cuentas = [normalizar_cuenta(c) for c in respuesta.get("resultado") or []]
        return {"ok": True, "error": None, "credenciales_rechazadas": False, "cuentas": cuentas}
    except Exception as e:
        logger.error(f"Error leyendo el CCI Unico de {ruc}: {e}")
        return {**vacio, "error": str(e)[:300]}
    finally:
        navegador.close_browser()
