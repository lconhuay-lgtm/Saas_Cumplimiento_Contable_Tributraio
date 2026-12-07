"""
HTML a PDF con el Chromium que ya trae la imagen (el mismo de los robots), sin
dependencias nuevas. Se usa para el reporte de la consulta anterior de SUNAT
(cpe.rescatar), que se arma como HTML propio y se guarda en PDF para poder
imprimirlo. El HTML no carga nada de afuera (su CSP es default-src 'none').
"""
import logging
import os
import shutil
import subprocess
import tempfile

logger = logging.getLogger("app.html_pdf")

NAVEGADORES = ("chromium", "chromium-browser", "google-chrome")
TIEMPO_SEG = 60


def _navegador() -> str | None:
    return next((ruta for ruta in map(shutil.which, NAVEGADORES) if ruta), None)


def html_a_pdf(html: bytes) -> bytes | None:
    """El PDF (A4) de la pagina, o None si no hay navegador o fallo (el llamador se queda con el HTML)."""
    binario = _navegador()
    if not binario:
        logger.warning("No hay Chromium para pasar el reporte a PDF")
        return None
    with tempfile.TemporaryDirectory(prefix="html-pdf-") as carpeta:
        entrada = os.path.join(carpeta, "pagina.html")
        salida = os.path.join(carpeta, "pagina.pdf")
        with open(entrada, "wb") as f:
            f.write(html)
        orden = [
            binario, "--headless", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage", "--no-first-run",
            "--disable-extensions", "--disable-breakpad", "--no-pdf-header-footer", "--print-to-pdf-no-header",
            f"--user-data-dir={os.path.join(carpeta, 'perfil')}", f"--print-to-pdf={salida}", f"file://{entrada}",
        ]
        try:
            subprocess.run(orden, capture_output=True, timeout=TIEMPO_SEG, check=False,
                           env={**os.environ, "HOME": carpeta})
        except (subprocess.TimeoutExpired, OSError) as e:
            logger.warning(f"Chromium no pudo pasar el reporte a PDF: {e}")
            return None
        if not os.path.exists(salida):
            logger.warning("Chromium no dejo el PDF del reporte")
            return None
        with open(salida, "rb") as f:
            pdf = f.read()
    return pdf if pdf.startswith(b"%PDF") else None
