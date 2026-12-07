"""Guias de remision: guias, archivos y listas leidas por RUC

Revision ID: 0051
Revises: 0050
Create Date: 2026-12-07

Tablas nuevas: no toca ninguna que usen los workers, asi que se puede aplicar
con los workers en marcha.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = "0051"
down_revision = "0050"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "gre_guias",
        sa.Column("id", UUID(as_uuid=False), primary_key=True),
        sa.Column("ruc", sa.String(11), nullable=False),
        sa.Column("rol", sa.String(10), nullable=False),
        sa.Column("propia", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("ruc_emisor", sa.String(11), nullable=False),
        sa.Column("ruc_receptor", sa.String(15), nullable=False, server_default=""),
        sa.Column("tipo", sa.String(4), nullable=False),
        sa.Column("serie", sa.String(20), nullable=False),
        sa.Column("numero", sa.String(20), nullable=False),
        sa.Column("periodo", sa.String(7), nullable=False),
        sa.Column("fecha_emision", sa.Date(), nullable=True),
        sa.Column("hora_emision", sa.String(5), nullable=False, server_default=""),
        sa.Column("fecha_traslado", sa.Date(), nullable=True),
        sa.Column("nombre_contraparte", sa.String(200), nullable=False, server_default=""),
        sa.Column("motivo", sa.String(120), nullable=False, server_default=""),
        sa.Column("estado_sunat", sa.String(4), nullable=False, server_default=""),
        sa.Column("des_estado", sa.String(120), nullable=False, server_default=""),
        sa.Column("datos", sa.JSON(), nullable=False),
        sa.Column("estado_consulta", sa.String(12), nullable=False, server_default="pendiente"),
        sa.Column("intentos", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error", sa.String(500), nullable=True),
        sa.Column("creado_en", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consultado_en", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("ruc", "ruc_emisor", "tipo", "serie", "numero", name="uq_gre_guia"),
    )
    op.create_index("ix_gre_guias_ruc", "gre_guias", ["ruc"])
    op.create_index("ix_gre_guias_periodo", "gre_guias", ["periodo"])
    op.create_index("ix_gre_guias_estado_consulta", "gre_guias", ["estado_consulta"])

    op.create_table(
        "gre_archivos",
        sa.Column("id", UUID(as_uuid=False), primary_key=True),
        sa.Column("guia_id", UUID(as_uuid=False), sa.ForeignKey("gre_guias.id", ondelete="CASCADE"), nullable=False),
        sa.Column("tipo", sa.String(4), nullable=False),
        sa.Column("estado", sa.String(12), nullable=False, server_default="pendiente"),
        sa.Column("referencia", sa.String(300), nullable=True),
        sa.Column("nombre", sa.String(200), nullable=True),
        sa.Column("tamano", sa.Integer(), nullable=True),
        sa.Column("sha256", sa.String(64), nullable=True),
        sa.Column("intentos", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error", sa.String(500), nullable=True),
        sa.Column("actualizado_en", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("guia_id", "tipo", name="uq_gre_archivo"),
    )
    op.create_index("ix_gre_archivos_guia_id", "gre_archivos", ["guia_id"])
    op.create_index("ix_gre_archivos_estado", "gre_archivos", ["estado"])

    op.create_table(
        "gre_listas",
        sa.Column("id", UUID(as_uuid=False), primary_key=True),
        sa.Column("ruc", sa.String(11), nullable=False),
        sa.Column("periodo", sa.String(7), nullable=False),
        sa.Column("leida_en", sa.DateTime(timezone=True), nullable=False),
        sa.Column("guias", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("saturados", sa.Integer(), nullable=False, server_default="0"),
        sa.UniqueConstraint("ruc", "periodo", name="uq_gre_lista"),
    )
    op.create_index("ix_gre_listas_ruc", "gre_listas", ["ruc"])


def downgrade() -> None:
    op.drop_table("gre_listas")
    op.drop_table("gre_archivos")
    op.drop_table("gre_guias")
