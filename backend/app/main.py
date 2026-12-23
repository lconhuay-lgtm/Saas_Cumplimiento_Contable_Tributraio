"""Punto de entrada de la API -- Fase 0 + Fase 1."""
import logging
import os

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.security import token_renovado
from app.routers import auth, empresas, consultas, admin, dashboard, ficha_ruc, reporte_tributario, cronograma, tareas, usuarios, invitaciones, notificaciones, sire, deudas, declaraciones, detracciones, liquidacion, clave_sol, cci, bono_mype, equipo, comprobantes, guias, registro_sire, robot_emisor

app = FastAPI(
    title="Anzen Sol multi-RUC -- API",
    description="Auth, tenants, CRUD de empresas, y consultas en vivo al buzon SOL via cola de trabajos.",
    version="0.1.0",
)

# Fix Fase R3: antes era allow_origins=["*"] con allow_credentials=True --
# cualquier sitio podia intentar llamar a la API en nombre de un usuario con
# el token en localStorage. ALLOWED_ORIGINS es una lista separada por comas
# (ver .env.example); el default de abajo solo cubre desarrollo local.
_ALLOWED_ORIGINS = [
    origen.strip()
    for origen in os.environ.get("ALLOWED_ORIGINS", "http://localhost:3000").split(",")
    if origen.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    # La pantalla de comprobantes muestra cuantos archivos trae el ZIP que se descargo.
    # X-Token-Nuevo: la sesion renovada (renovar_sesion, abajo).
    expose_headers=["X-Archivos", "X-Token-Nuevo"],
)


@app.middleware("http")
async def renovar_sesion(request: Request, call_next):
    """
    Sesion que se renueva mientras se usa (app/security.py::token_renovado): a una respuesta
    correcta con token de sesion le agrega X-Token-Nuevo cada media hora; el frontend lo guarda.
    Sin uso, el token vence solo (12 horas); con uso, como mucho 7 dias desde el login.
    """
    respuesta = await call_next(request)
    autorizacion = request.headers.get("authorization") or ""
    if respuesta.status_code < 400 and autorizacion.lower().startswith("bearer "):
        nuevo = token_renovado(autorizacion[7:].strip())
        if nuevo:
            respuesta.headers["X-Token-Nuevo"] = nuevo
    return respuesta

app.include_router(auth.router)
app.include_router(empresas.router)
app.include_router(consultas.router)
app.include_router(admin.router)
app.include_router(dashboard.router)
app.include_router(ficha_ruc.router)
app.include_router(reporte_tributario.router)
app.include_router(cronograma.router)
app.include_router(tareas.router)
app.include_router(usuarios.router)
app.include_router(invitaciones.router)
app.include_router(notificaciones.router)
app.include_router(sire.router)
app.include_router(deudas.router)
app.include_router(declaraciones.router)
app.include_router(detracciones.router)
app.include_router(liquidacion.router)
app.include_router(clave_sol.router)
app.include_router(robot_emisor.router)
app.include_router(cci.router)
app.include_router(equipo.router)
app.include_router(comprobantes.router)
app.include_router(comprobantes.panel)
app.include_router(guias.router)
app.include_router(registro_sire.router)
app.include_router(bono_mype.router)  # TEMPORAL: BonoMYPE 2026, borrar despues del 23/12/2026


@app.on_event("startup")
def _sincronizar_cronograma_al_arrancar():
    # Modulo de cronograma SUNAT: se asegura de que el ejercicio actual (y
    # el siguiente si ya es diciembre) este cargado apenas arranca el
    # backend -- idempotente (no vuelve a descargar si ya esta completo),
    # asi que no le agrega demora real a los arranques normales despues del
    # primero. Si falla (SUNAT caida, sin red, etc.) solo deja un warning en
    # el log -- nunca debe impedir que el backend arranque.
    from app.database import SessionLocal
    from app.cronograma_sunat import asegurar_cronograma_vigente
    from app.cronograma_sire import asegurar_cronograma_sire_vigente

    db = SessionLocal()
    try:
        resultado = asegurar_cronograma_vigente(db)
        if resultado["anios_sincronizados"]:
            logging.getLogger("app.main").info(f"Cronograma SUNAT sincronizado al arrancar: {resultado}")
    except Exception:
        logging.getLogger("app.main").exception("No se pudo asegurar el cronograma SUNAT al arrancar (no es critico)")
    try:
        resultado_sire = asegurar_cronograma_sire_vigente(db)
        if resultado_sire["anios_sincronizados"]:
            logging.getLogger("app.main").info(f"Cronograma SIRE sincronizado al arrancar: {resultado_sire}")
    except Exception:
        logging.getLogger("app.main").exception("No se pudo asegurar el cronograma SIRE al arrancar (no es critico)")
    finally:
        db.close()


@app.get("/health", tags=["infra"])
def health():
    return {"status": "ok"}
