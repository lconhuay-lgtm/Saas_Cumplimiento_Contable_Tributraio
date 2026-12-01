"""
Lectura del CCI Unico de SUNAT (core_scraper/lector_cci.py) en el worker.
Guarda la ultima lectura de cada empresa en EmpresaCci. Cada empresa es un
trabajo aparte en la cola de siempre y respeta el cupo global de sesiones de
SUNAT.
"""
import logging
from datetime import datetime, timedelta, timezone

from app.database import SessionLocal
from app.models import CredencialSol, Empresa, EmpresaCci
from app.rate_limit import adquirir_slot_global, liberar_slot_global
from app.security import descifrar_clave_sol

logger = logging.getLogger("app.jobs_cci")

ESPERA_MAXIMA_CUPO_SEG = 20 * 60
# Una lectura "pendiente" o "leyendo" mas vieja que esto se da por perdida
# (worker reiniciado a mitad) y se puede volver a pedir.
VIGENCIA_EN_CURSO = timedelta(minutes=40)


def _ahora() -> datetime:
    return datetime.now(timezone.utc)


def en_curso(fila: EmpresaCci | None, ahora: datetime | None = None) -> bool:
    if fila is None or fila.estado not in ("pendiente", "leyendo"):
        return False
    solicitado = fila.solicitado_en
    if solicitado.tzinfo is None:
        solicitado = solicitado.replace(tzinfo=timezone.utc)
    return (ahora or _ahora()) - solicitado < VIGENCIA_EN_CURSO


def pedir_lectura_cci(db, empresa_ids: list[str]) -> list[str]:
    """Marca como pendientes y encola las que no tengan ya una lectura en curso. Devuelve las encoladas."""
    from app.queue_conn import cola_consultas

    ahora = _ahora()
    encoladas = []
    for empresa_id in empresa_ids:
        fila = db.get(EmpresaCci, empresa_id)
        if en_curso(fila, ahora):
            continue
        if fila is None:
            fila = EmpresaCci(empresa_id=empresa_id, cuentas=[])
            db.add(fila)
        fila.estado, fila.error, fila.solicitado_en = "pendiente", None, ahora
        encoladas.append(empresa_id)
    db.commit()
    for empresa_id in encoladas:
        cola_consultas.enqueue(ejecutar_lectura_cci, empresa_id, job_timeout="30m")
    return encoladas


def ejecutar_lectura_cci(empresa_id: str) -> None:
    db = SessionLocal()
    try:
        fila = db.get(EmpresaCci, empresa_id)
        empresa = db.get(Empresa, empresa_id)
        if fila is None or empresa is None:
            return

        def _fallar(motivo: str) -> None:
            fila.estado, fila.error = "error", (motivo or "Error desconocido")[:500]
            db.commit()

        credencial = db.query(CredencialSol).filter(CredencialSol.empresa_id == empresa_id).first()
        if credencial is None:
            _fallar("La empresa no tiene clave SOL guardada.")
            return
        fila.estado = "leyendo"
        db.commit()
        try:
            from lector_cci import leer_cci_unico

            clave = descifrar_clave_sol(credencial.clave_cifrada, credencial.dek_cifrada)
            token_slot = adquirir_slot_global(espera_maxima_seg=ESPERA_MAXIMA_CUPO_SEG)
            try:
                r = leer_cci_unico(
                    ruc=empresa.ruc, usuario_sol=credencial.usuario_sol, clave_sol=clave,
                    razon_social=empresa.razon_social, headless=False,
                )
            finally:
                liberar_slot_global(token_slot)
        except Exception as e:
            logger.exception(f"Lectura del CCI de {empresa.ruc}")
            _fallar(str(e))
            return
        if not r["ok"]:
            _fallar(r["error"])
            return
        fila.estado, fila.error, fila.cuentas, fila.leido_en = "ok", None, r["cuentas"], _ahora()
        db.commit()
    finally:
        db.close()
