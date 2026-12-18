# Добавляет версию сессий пользователя для отзыва старых сессий.
# Устанавливает начальное значение версии 0.

import sqlalchemy as sa
from alembic import op

revision = "49c82d7fa206"
down_revision = "3e07b2af091c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("session_version", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("users", "session_version")
