# Добавляет в таблицу чеков JSON-поле
# для фрагментов OCR с оценками уверенности.

import sqlalchemy as sa
from alembic import op

revision = "3e07b2af091c"
down_revision = "6ed1ac09f482"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("receipts", sa.Column("ocr_fragments", sa.JSON(none_as_null=True)))


def downgrade() -> None:
    op.drop_column("receipts", "ocr_fragments")
