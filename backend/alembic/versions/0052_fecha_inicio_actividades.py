"""Fecha de inicio de actividades de la empresa (Ficha RUC)

Revision ID: 0052
Revises: 0051
Create Date: 2026-12-10

"""
from alembic import op
import sqlalchemy as sa

revision = "0052"
down_revision = "0051"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Solo una columna nueva, vacia: la llena el robot del buzon al leer la Ficha RUC.
    op.add_column("empresas", sa.Column("fecha_inicio_actividades", sa.Date(), nullable=True))


def downgrade() -> None:
    op.drop_column("empresas", "fecha_inicio_actividades")
