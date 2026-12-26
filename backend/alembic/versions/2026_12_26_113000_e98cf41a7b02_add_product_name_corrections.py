# Добавляет хранилище подтверждённых правок названий по магазинам.
# Индексирует поиск по магазину и распознанной строке товара.

import sqlalchemy as sa
from alembic import op

revision = "e98cf41a7b02"
down_revision = "d783384d1a26"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Создаёт таблицу подтверждённых правок и индекс поиска."""
    op.create_table(
        "product_name_corrections",
        sa.Column(
            "receipt_item_id",
            sa.Uuid(),
            sa.ForeignKey("receipt_items.receipt_item_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("store_key", sa.String(256), nullable=False),
        sa.Column("alias_key", sa.String(256), nullable=False),
        sa.Column("name_key", sa.String(256), nullable=False),
        sa.Column("is_independent", sa.Boolean(), nullable=False),
    )
    op.create_index(
        "ix_product_name_corrections_store_alias",
        "product_name_corrections",
        ["store_key", "alias_key"],
    )


def downgrade() -> None:
    """Удаляет хранилище подтверждённых правок."""
    op.drop_table("product_name_corrections")
