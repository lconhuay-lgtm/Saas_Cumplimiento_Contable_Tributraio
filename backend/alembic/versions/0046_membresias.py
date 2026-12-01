"""Membresias: una persona en varios estudios, con su rol en cada uno

Revision ID: 0046
Revises: 0045
Create Date: 2026-12-01

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None


def _uuid(nombre, *args, **kw):
    return sa.Column(nombre, postgresql.UUID(as_uuid=False), *args, **kw)


def upgrade() -> None:
    op.create_table(
        "membresias",
        _uuid("id", primary_key=True),
        _uuid("usuario_id", sa.ForeignKey("usuarios.id"), nullable=False, index=True),
        _uuid("tenant_id", sa.ForeignKey("tenants.id"), nullable=False, index=True),
        sa.Column("rol", sa.String(20), nullable=False, server_default="miembro"),
        sa.Column("activo", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("creado_en", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("desactivado_en", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("usuario_id", "tenant_id", name="uq_membresia_usuario_tenant"),
    )
    # Cada usuario de hoy queda como miembro activo de su estudio, con su rol de siempre.
    op.execute(
        "INSERT INTO membresias (id, usuario_id, tenant_id, rol, activo, creado_en) "
        "SELECT gen_random_uuid(), id, tenant_id, rol, true, creado_en FROM usuarios"
    )


def downgrade() -> None:
    op.drop_table("membresias")
