"""
Antes: cache de un "ticket" de ingreso directo pre-calentado con Chrome
(un trabajo en la cola de SUNAT cada vez que alguien abria la lista de
empresas o usaba un ticket). Desde el 01/12/2026 el ingreso directo lee la
pantalla de login de SUNAT al momento y sin Chrome (app/ingreso_sunat.py),
asi que el pre-calentado ya no hace falta.

Se conserva solo la funcion del trabajo, vacia, para que los trabajos que
quedaron encolados con la version anterior terminen al instante sin abrir
Chrome ni ocupar un cupo de SUNAT.
"""
import logging

logger = logging.getLogger("app.ingreso_directo_cache")


def prewarm_ingreso_directo_job(tipo: str = "clasico") -> None:
    logger.info(f"Pre-calentado de ingreso directo ({tipo}) omitido: ya no hace falta (ver app/ingreso_sunat.py).")
