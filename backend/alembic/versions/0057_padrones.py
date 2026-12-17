"""Modulo SIRE fase E: padrones publicos de SUNAT (padron reducido, agentes, SSCO) y tipo de cambio

Revision ID: 0057
Revises: 0056
Create Date: 2026-12-17

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = "0057"
down_revision = "0056"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Solo tablas nuevas sin claves a otras tablas: se pueden crear con los robots trabajando.
    op.create_table(
        "padron_contribuyentes",
        sa.Column("ruc", sa.String(11), primary_key=True),
        sa.Column("nombre", sa.String(200), nullable=False, server_default=""),
        sa.Column("estado", sa.String(40), nullable=False, server_default=""),
        sa.Column("condicion", sa.String(40), nullable=False, server_default=""),
        sa.Column("desde", sa.Date(), nullable=False),
        sa.Column("primera_vez", sa.Date(), nullable=False),
        sa.Column("visto_en", sa.Date(), nullable=False),
    )
    op.create_table(
        "padron_cambios",
        sa.Column("id", UUID(as_uuid=False), primary_key=True),
        sa.Column("ruc", sa.String(11), nullable=False),
        sa.Column("fecha", sa.Date(), nullable=False),
        sa.Column("estado_antes", sa.String(40), nullable=False, server_default=""),
        sa.Column("condicion_antes", sa.String(40), nullable=False, server_default=""),
        sa.Column("estado", sa.String(40), nullable=False, server_default=""),
        sa.Column("condicion", sa.String(40), nullable=False, server_default=""),
    )
    op.create_index("ix_padron_cambios_ruc", "padron_cambios", ["ruc"])
    op.create_table(
        "padron_listas",
        sa.Column("lista", sa.String(24), primary_key=True),
        sa.Column("ruc", sa.String(11), primary_key=True),
        sa.Column("nombre", sa.String(200), nullable=False, server_default=""),
        sa.Column("desde", sa.Date(), nullable=True),
        sa.Column("firme", sa.Date(), nullable=True),
        sa.Column("resolucion", sa.String(200), nullable=False, server_default=""),
        sa.Column("visto_en", sa.Date(), nullable=False),
        sa.Column("retirado_en", sa.Date(), nullable=True),
    )
    op.create_table(
        "tipos_cambio",
        sa.Column("fecha", sa.Date(), primary_key=True),
        sa.Column("compra", sa.Float(), nullable=True),
        sa.Column("venta", sa.Float(), nullable=False),
        sa.Column("fuente", sa.String(10), nullable=False),
        sa.Column("votos", sa.Integer(), nullable=True),
        sa.Column("leido_en", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "padron_descargas",
        sa.Column("fuente", sa.String(24), primary_key=True),
        sa.Column("leido_en", sa.DateTime(timezone=True), nullable=True),
        sa.Column("filas", sa.Integer(), nullable=True),
        sa.Column("intento_en", sa.DateTime(timezone=True), nullable=False),
        sa.Column("error", sa.String(300), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("padron_descargas")
    op.drop_table("tipos_cambio")
    op.drop_table("padron_listas")
    op.drop_index("ix_padron_cambios_ruc", table_name="padron_cambios")
    op.drop_table("padron_cambios")
    op.drop_table("padron_contribuyentes")
