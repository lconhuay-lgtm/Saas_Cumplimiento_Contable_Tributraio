"""CCI Unico de SUNAT por empresa (ultima lectura)

Revision ID: 0045
Revises: 0044
Create Date: 2026-11-30

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "empresa_cci",
        sa.Column("empresa_id", postgresql.UUID(as_uuid=False), sa.ForeignKey("empresas.id"), primary_key=True),
        sa.Column("estado", sa.String(10), nullable=False, server_default="pendiente"),
        sa.Column("error", sa.String(500), nullable=True),
        sa.Column("cuentas", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("solicitado_en", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("leido_en", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("empresa_cci")
