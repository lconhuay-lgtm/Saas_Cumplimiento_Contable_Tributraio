"""Modulo SIRE fase C: hallazgos del registro y su revision

Revision ID: 0055
Revises: 0054
Create Date: 2026-12-17

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = "0055"
down_revision = "0054"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Tabla nueva: el codigo que ya corre no la usa, se puede crear con los robots trabajando.
    op.create_table(
        "sire_hallazgos",
        sa.Column("id", UUID(as_uuid=False), primary_key=True),
        sa.Column("empresa_id", UUID(as_uuid=False), sa.ForeignKey("empresas.id"), nullable=False),
        sa.Column("clave", sa.String(160), nullable=False),
        sa.Column("tipo", sa.String(4), nullable=False),
        sa.Column("periodo", sa.String(7), nullable=False),
        sa.Column("libro", sa.String(4), nullable=False, server_default=""),
        sa.Column("car_sunat", sa.String(40), nullable=False, server_default=""),
        sa.Column("gravedad", sa.String(6), nullable=False),
        sa.Column("monto", sa.Float(), nullable=False, server_default="0"),
        sa.Column("descripcion", sa.String(300), nullable=False, server_default=""),
        sa.Column("detalle", sa.JSON(), nullable=False),
        sa.Column("vigente", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("detectado_en", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actualizado_en", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resuelto_en", sa.DateTime(timezone=True), nullable=True),
        sa.Column("estado", sa.String(12), nullable=False, server_default="abierto"),
        sa.Column("motivo", sa.String(500), nullable=False, server_default=""),
        sa.Column("revisado_por_usuario_id", UUID(as_uuid=False), sa.ForeignKey("usuarios.id"), nullable=True),
        sa.Column("revisado_en", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("empresa_id", "clave", name="uq_sire_hallazgo_empresa_clave"),
    )
    op.create_index("ix_sire_hallazgos_empresa_id", "sire_hallazgos", ["empresa_id"])
    op.create_index("ix_sire_hallazgos_periodo", "sire_hallazgos", ["periodo"])


def downgrade() -> None:
    op.drop_index("ix_sire_hallazgos_periodo", table_name="sire_hallazgos")
    op.drop_index("ix_sire_hallazgos_empresa_id", table_name="sire_hallazgos")
    op.drop_table("sire_hallazgos")
