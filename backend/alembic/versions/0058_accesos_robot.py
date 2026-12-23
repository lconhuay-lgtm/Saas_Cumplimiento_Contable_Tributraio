"""Acceso propio del robot emisor de comprobantes

Revision ID: 0058
Revises: 0057
Create Date: 2026-12-22

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

revision = "0058"
down_revision = "0057"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Tabla nueva: el codigo que ya corre no la usa.
    op.create_table(
        "accesos_robot",
        sa.Column("id", UUID(as_uuid=False), primary_key=True),
        sa.Column("tenant_id", UUID(as_uuid=False), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("usuario_id", UUID(as_uuid=False), sa.ForeignKey("usuarios.id"), nullable=False),
        sa.Column("nombre", sa.String(60), nullable=False),
        sa.Column("codigo_hash", sa.String(64), nullable=False),
        sa.Column("sello_password", sa.String(64), nullable=False),
        sa.Column("creado_en", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ultimo_uso_en", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revocado_en", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_accesos_robot_tenant_id", "accesos_robot", ["tenant_id"])
    op.create_index("ix_accesos_robot_usuario_id", "accesos_robot", ["usuario_id"])
    op.create_index("ix_accesos_robot_codigo_hash", "accesos_robot", ["codigo_hash"], unique=True)


def downgrade() -> None:
    op.drop_table("accesos_robot")
