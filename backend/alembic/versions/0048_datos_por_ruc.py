"""Datos por RUC: clave SOL validada y lecturas compartidas entre estudios

Revision ID: 0048
Revises: 0047
Create Date: 2026-12-05

"""
from alembic import op
import sqlalchemy as sa

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None

# Tablas de lecturas de SUNAT que pueden venir copiadas de la misma empresa en otro estudio.
TABLAS_LECTURAS = (
    "consultas_jobs", "consulta_sire_jobs", "consulta_deudas_jobs", "consulta_declaraciones_jobs",
    "consulta_detracciones_jobs", "consulta_rxh_jobs", "liquidacion_lecturas",
)


def upgrade() -> None:
    op.add_column("empresas", sa.Column("clave_sol_validada_en", sa.DateTime(timezone=True), nullable=True))
    for tabla in TABLAS_LECTURAS:
        op.add_column(tabla, sa.Column("compartida", sa.Boolean(), nullable=False, server_default=sa.false()))
    # La clave cuenta como validada si una consulta del buzon termino bien despues
    # de guardarla o cambiarla por ultima vez (credenciales_sol.actualizado_en).
    op.execute(
        "UPDATE empresas e SET clave_sol_validada_en = ("
        " SELECT max(j.finalizado_en) FROM consultas_jobs j JOIN credenciales_sol c ON c.empresa_id = j.empresa_id"
        " WHERE j.empresa_id = e.id AND j.estado = 'completado' AND j.finalizado_en >= c.actualizado_en)"
    )


def downgrade() -> None:
    for tabla in TABLAS_LECTURAS:
        op.drop_column(tabla, "compartida")
    op.drop_column("empresas", "clave_sol_validada_en")
