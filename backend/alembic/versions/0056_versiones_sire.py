"""Modulo SIRE fase D: versiones leidas (propuesta / preliminar), cambios del registro, "no lleva SIRE"
y el tipo de cambio de cada comprobante (importe en dolares)

Revision ID: 0056
Revises: 0055
Create Date: 2026-12-17

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = "0056"
down_revision = "0055"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Tablas nuevas: el codigo que ya corre no las usa, se pueden crear con los robots trabajando.
    op.create_table(
        "sire_versiones",
        sa.Column("id", UUID(as_uuid=False), primary_key=True),
        sa.Column("empresa_id", UUID(as_uuid=False), sa.ForeignKey("empresas.id"), nullable=False),
        sa.Column("libro", sa.String(4), nullable=False),
        sa.Column("periodo", sa.String(7), nullable=False),
        sa.Column("fuente", sa.String(12), nullable=False),
        sa.Column("leido_en", sa.DateTime(timezone=True), nullable=False),
        sa.Column("comprobantes", sa.Integer(), nullable=True),
        sa.Column("error", sa.String(300), nullable=True),
        sa.UniqueConstraint("empresa_id", "libro", "periodo", "fuente", name="uq_sire_version_empresa_libro_periodo_fuente"),
    )
    op.create_index("ix_sire_versiones_empresa_id", "sire_versiones", ["empresa_id"])
    op.create_table(
        "sire_cambios",
        sa.Column("id", UUID(as_uuid=False), primary_key=True),
        sa.Column("empresa_id", UUID(as_uuid=False), sa.ForeignKey("empresas.id"), nullable=False),
        sa.Column("libro", sa.String(4), nullable=False),
        sa.Column("periodo", sa.String(7), nullable=False),
        sa.Column("fuente", sa.String(12), nullable=False),
        sa.Column("cambio", sa.String(12), nullable=False),
        sa.Column("detectado_en", sa.DateTime(timezone=True), nullable=False),
        sa.Column("car_sunat", sa.String(40), nullable=False, server_default=""),
        sa.Column("tipo_comprobante", sa.String(4), nullable=False, server_default=""),
        sa.Column("serie", sa.String(20), nullable=False, server_default=""),
        sa.Column("numero", sa.String(20), nullable=False, server_default=""),
        sa.Column("doc_contraparte", sa.String(15), nullable=False, server_default=""),
        sa.Column("nombre_contraparte", sa.String(200), nullable=False, server_default=""),
        sa.Column("antes", sa.JSON(), nullable=True),
        sa.Column("despues", sa.JSON(), nullable=True),
    )
    op.create_index("ix_sire_cambios_empresa_id", "sire_cambios", ["empresa_id"])
    op.create_index("ix_sire_cambios_periodo", "sire_cambios", ["periodo"])
    # Columnas nuevas, sin valor por defecto: en Postgres es solo un cambio de catalogo (instantaneo
    # una vez que toma el lock); correr con lock_timeout para no hacer esperar a los robots.
    op.add_column("empresas", sa.Column("sin_sire_en", sa.DateTime(timezone=True), nullable=True))
    op.add_column("empresas", sa.Column("sin_sire_motivo", sa.String(200), nullable=True))
    op.add_column("empresas", sa.Column("sin_sire_por_usuario_id", UUID(as_uuid=False), sa.ForeignKey("usuarios.id"), nullable=True))
    # Se llena de a pocos: al crear cada comprobante y en la sincronizacion diaria (cpe.sincronizar_lista).
    op.add_column("cpe_comprobantes", sa.Column("tipo_cambio", sa.Float(), nullable=True))


def downgrade() -> None:
    op.drop_column("cpe_comprobantes", "tipo_cambio")
    op.drop_column("empresas", "sin_sire_por_usuario_id")
    op.drop_column("empresas", "sin_sire_motivo")
    op.drop_column("empresas", "sin_sire_en")
    op.drop_index("ix_sire_cambios_periodo", table_name="sire_cambios")
    op.drop_index("ix_sire_cambios_empresa_id", table_name="sire_cambios")
    op.drop_table("sire_cambios")
    op.drop_index("ix_sire_versiones_empresa_id", table_name="sire_versiones")
    op.drop_table("sire_versiones")
