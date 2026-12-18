# Добавляет признак ручного изменения нормализованного названия
# товарной позиции.

import sqlalchemy as sa
from alembic import op

revision = "5c1e95c0ed82"
down_revision = "154bbfda838a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("receipt_items", sa.Column("normalized_name_is_manual", sa.Boolean()))


def downgrade() -> None:
    op.drop_column("receipt_items", "normalized_name_is_manual")
