"""Reintentos escalonados de los comprobantes que quedaron solo con el reporte de SUNAT

Revision ID: 0053
Revises: 0052
Create Date: 2026-12-10

"""
from alembic import op
import sqlalchemy as sa

revision = "0053"
down_revision = "0052"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("cpe_comprobantes", sa.Column("reintentar_en", sa.DateTime(timezone=True), nullable=True))
    op.add_column("cpe_comprobantes", sa.Column("reintentos_reporte", sa.Integer(), nullable=False,
                                                server_default="0"))
    # Los reportes que ya hay (10/12/2026: 1.516, 1.391 sin un solo intento por la API) se
    # vuelven a pedir desde ya, salvo los que pasan de 11 meses (la API ya no los entrega).
    op.execute(
        "UPDATE cpe_comprobantes SET reintentar_en = now() "
        "WHERE estado_consulta = 'reporte' AND fecha_emision >= current_date - 335"
    )


def downgrade() -> None:
    op.drop_column("cpe_comprobantes", "reintentos_reporte")
    op.drop_column("cpe_comprobantes", "reintentar_en")
