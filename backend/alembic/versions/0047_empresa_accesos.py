"""Cartera compartida: varias personas pueden llevar la misma empresa

Revision ID: 0047
Revises: 0046
Create Date: 2026-12-01

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None


def _uuid(nombre, *args, **kw):
    return sa.Column(nombre, postgresql.UUID(as_uuid=False), *args, **kw)


def upgrade() -> None:
    op.create_table(
        "empresa_accesos",
        _uuid("id", primary_key=True),
        _uuid("empresa_id", sa.ForeignKey("empresas.id", ondelete="CASCADE"), nullable=False, index=True),
        _uuid("usuario_id", sa.ForeignKey("usuarios.id"), nullable=False, index=True),
        sa.Column("creado_en", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("empresa_id", "usuario_id", name="uq_empresa_acceso"),
    )
    # Cada responsable de hoy queda con la empresa en su cartera: nadie gana ni pierde acceso.
    op.execute(
        "INSERT INTO empresa_accesos (id, empresa_id, usuario_id, creado_en) "
        "SELECT gen_random_uuid(), id, asignado_a_usuario_id, now() FROM empresas "
        "WHERE asignado_a_usuario_id IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_table("empresa_accesos")
