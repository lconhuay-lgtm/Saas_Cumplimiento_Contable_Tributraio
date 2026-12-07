"""Clave SOL rechazada: los robots programados no la vuelven a probar por unos dias

Revision ID: 0050
Revises: 0049
Create Date: 2026-12-07

"""
from alembic import op
import sqlalchemy as sa

revision = "0050"
down_revision = "0049"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("empresas", sa.Column("clave_sol_rechazada_en", sa.DateTime(timezone=True), nullable=True))
    # Las que hoy no tienen la clave validada y cuya ultima consulta del buzon fue
    # rechazada por SUNAT (usuario o clave) quedan en pausa desde esa consulta.
    op.execute(
        "UPDATE empresas e SET clave_sol_rechazada_en = u.finalizado_en "
        "FROM (SELECT DISTINCT ON (empresa_id) empresa_id, estado, error, finalizado_en "
        "      FROM consultas_jobs WHERE compartida = false AND finalizado_en IS NOT NULL "
        "      ORDER BY empresa_id, finalizado_en DESC) u "
        "WHERE u.empresa_id = e.id AND e.clave_sol_validada_en IS NULL AND u.estado = 'error' "
        "AND u.error ILIKE '%rechazo el usuario o la clave%'"
    )


def downgrade() -> None:
    op.drop_column("empresas", "clave_sol_rechazada_en")
