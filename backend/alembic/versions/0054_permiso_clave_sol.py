"""Clave SOL para cualquier uso: permiso por miembro y motivo de cada vista

Revision ID: 0054
Revises: 0053
Create Date: 2026-12-10

"""
from alembic import op
import sqlalchemy as sa

revision = "0054"
down_revision = "0053"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("membresias", sa.Column("puede_ver_clave_sol", sa.Boolean(), nullable=False,
                                          server_default=sa.false()))
    op.add_column("vistas_clave_sol", sa.Column("detalle", sa.String(200), nullable=True))
    # Nadie pierde de golpe lo que ya usaba: los miembros que ya crearon su PIN (para la PLAME)
    # conservan el permiso; el admin se lo puede quitar en Mi equipo. Los admin siempre pueden.
    op.execute(
        "UPDATE membresias SET puede_ver_clave_sol = true "
        "WHERE rol = 'miembro' AND activo AND usuario_id IN (SELECT id FROM usuarios WHERE pin_hash IS NOT NULL)"
    )


def downgrade() -> None:
    op.drop_column("vistas_clave_sol", "detalle")
    op.drop_column("membresias", "puede_ver_clave_sol")
