# Превращает таблицу подтверждённых правок в общий каталог товаров.
# Поддерживает позиции без магазина и поиск по исходному названию.

import sqlalchemy as sa
from alembic import op

revision = "f72a19c38d04"
down_revision = "e98cf41a7b02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Подключает общую таблицу каталога и сохраняет существующие записи."""
    op.drop_index("ix_product_name_corrections_store_alias", "product_name_corrections")
    op.rename_table("product_name_corrections", "product_catalog_entries")
    op.alter_column("product_catalog_entries", "store_key", nullable=True)
    op.execute(
        "UPDATE product_catalog_entries SET store_key = NULL WHERE store_key = ''"
    )
    op.drop_column("product_catalog_entries", "is_independent")
    op.create_index(
        "ix_product_catalog_entries_alias_store",
        "product_catalog_entries",
        ["alias_key", "store_key"],
    )


def downgrade() -> None:
    """Восстанавливает структуру таблицы правок с отключёнными голосами."""
    op.drop_index("ix_product_catalog_entries_alias_store", "product_catalog_entries")
    op.execute(
        "UPDATE product_catalog_entries SET store_key = '' WHERE store_key IS NULL"
    )
    op.alter_column("product_catalog_entries", "store_key", nullable=False)
    op.add_column(
        "product_catalog_entries",
        sa.Column(
            "is_independent", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
    )
    op.alter_column("product_catalog_entries", "is_independent", server_default=None)
    op.rename_table("product_catalog_entries", "product_name_corrections")
    op.create_index(
        "ix_product_name_corrections_store_alias",
        "product_name_corrections",
        ["store_key", "alias_key"],
    )
