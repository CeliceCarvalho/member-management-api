"""Make member tax_id optional without removing existing values."""

from alembic import op
import sqlalchemy as sa


revision = 'c71a2d9e5b40'
down_revision = '6b65e5872460'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column('members', 'tax_id', existing_type=sa.String(30), nullable=True)


def downgrade() -> None:
    op.alter_column('members', 'tax_id', existing_type=sa.String(30), nullable=False)
