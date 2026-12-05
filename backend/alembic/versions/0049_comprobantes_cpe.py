"""Comprobantes de pago: comprobantes y archivos por RUC

Revision ID: 0049
Revises: 0048
Create Date: 2026-12-05

Tablas nuevas: no toca ninguna que usen los workers, asi que se puede aplicar
con los workers en marcha.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = "0049"
down_revision = "0048"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "cpe_comprobantes",
        sa.Column("id", UUID(as_uuid=False), primary_key=True),
        sa.Column("ruc", sa.String(11), nullable=False),
        sa.Column("rol", sa.String(10), nullable=False),
        sa.Column("libro", sa.String(4), nullable=False),
        sa.Column("ruc_emisor", sa.String(11), nullable=False),
        sa.Column("tipo", sa.String(4), nullable=False),
        sa.Column("serie", sa.String(20), nullable=False),
        sa.Column("numero", sa.String(20), nullable=False),
        sa.Column("periodo", sa.String(7), nullable=False),
        sa.Column("fecha_emision", sa.Date(), nullable=True),
        sa.Column("doc_contraparte", sa.String(15), nullable=False, server_default=""),
        sa.Column("nombre_contraparte", sa.String(200), nullable=False, server_default=""),
        sa.Column("moneda", sa.String(3), nullable=False, server_default="PEN"),
        sa.Column("total", sa.Float(), nullable=False, server_default="0"),
        sa.Column("origen", sa.String(12), nullable=False, server_default="sire"),
        sa.Column("estado_sunat", sa.String(4), nullable=False, server_default=""),
        sa.Column("procedencia", sa.String(4), nullable=False, server_default=""),
        sa.Column("datos", sa.JSON(), nullable=False),
        sa.Column("estado_consulta", sa.String(12), nullable=False, server_default="pendiente"),
        sa.Column("intentos", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error", sa.String(500), nullable=True),
        sa.Column("creado_en", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consultado_en", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("ruc", "ruc_emisor", "tipo", "serie", "numero", name="uq_cpe_comprobante"),
    )
    op.create_index("ix_cpe_comprobantes_ruc", "cpe_comprobantes", ["ruc"])
    op.create_index("ix_cpe_comprobantes_periodo", "cpe_comprobantes", ["periodo"])
    op.create_index("ix_cpe_comprobantes_estado_consulta", "cpe_comprobantes", ["estado_consulta"])

    op.create_table(
        "cpe_archivos",
        sa.Column("id", UUID(as_uuid=False), primary_key=True),
        sa.Column(
            "comprobante_id", UUID(as_uuid=False),
            sa.ForeignKey("cpe_comprobantes.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("tipo", sa.String(4), nullable=False),
        sa.Column("estado", sa.String(12), nullable=False, server_default="pendiente"),
        sa.Column("referencia", sa.String(300), nullable=True),
        sa.Column("nombre", sa.String(200), nullable=True),
        sa.Column("tamano", sa.Integer(), nullable=True),
        sa.Column("sha256", sa.String(64), nullable=True),
        sa.Column("intentos", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error", sa.String(500), nullable=True),
        sa.Column("actualizado_en", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("comprobante_id", "tipo", name="uq_cpe_archivo"),
    )
    op.create_index("ix_cpe_archivos_comprobante_id", "cpe_archivos", ["comprobante_id"])
    op.create_index("ix_cpe_archivos_estado", "cpe_archivos", ["estado"])


def downgrade() -> None:
    op.drop_table("cpe_archivos")
    op.drop_table("cpe_comprobantes")
