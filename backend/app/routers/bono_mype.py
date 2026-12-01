"""
TEMPORAL -- BonoMYPE 2026 (D.U. 017-2026). Dice que empresas del usuario
figuran en la lista oficial de beneficiarias y cuanto les toca.

La lista es el anexo de la R.M. 000381-2026-TR ("Listado de las microempresas
elegibles beneficiarias y el monto del subsidio extraordinario", gob.pe,
30/11/2026): 94,035 RUC, sin saltos en la numeracion, monto = S/ 100 por
trabajador. Se guardo comprimida en app/datos/bonomype_2026_beneficiarias.csv.gz
(ruc, trabajadores, monto). La consulta web del MTPE tiene reCAPTCHA, por eso se
usa el anexo publicado y no esa consulta.

Despues del bono (pago desde el 23/12/2026) se borran este archivo, el .csv.gz
y su include_router en main.py; el aviso de Empresas deja de pedirlo solo.
"""
import csv
import gzip
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.acceso import filtrar_empresas_visibles
from app.database import get_db
from app.deps import get_usuario_actual
from app.models import Empresa, Usuario

router = APIRouter(tags=["bono-mype"])

ARCHIVO_LISTA = Path(__file__).resolve().parent.parent / "datos" / "bonomype_2026_beneficiarias.csv.gz"
NORMA = "R.M. 000381-2026-TR"


@lru_cache(maxsize=1)
def lista_beneficiarias() -> dict[str, tuple[int, int]]:
    with gzip.open(ARCHIVO_LISTA, "rt", encoding="utf-8", newline="") as f:
        return {r["ruc"]: (int(r["trabajadores"]), int(r["monto"])) for r in csv.DictReader(f)}


class BonoEmpresa(BaseModel):
    empresa_id: str
    beneficiaria: bool
    trabajadores: int
    monto: int


class BonoMypeResponse(BaseModel):
    norma: str
    empresas: list[BonoEmpresa]


@router.get("/bono-mype", response_model=BonoMypeResponse)
def bono_mype(usuario: Usuario = Depends(get_usuario_actual), db: Session = Depends(get_db)):
    lista = lista_beneficiarias()
    empresas = []
    for e in filtrar_empresas_visibles(db.query(Empresa), usuario).all():
        trabajadores, monto = lista.get(e.ruc, (0, 0))
        empresas.append(BonoEmpresa(empresa_id=e.id, beneficiaria=e.ruc in lista, trabajadores=trabajadores, monto=monto))
    return BonoMypeResponse(norma=NORMA, empresas=empresas)
