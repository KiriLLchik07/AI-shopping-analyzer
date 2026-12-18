# Увеличивает максимальную длину адреса электронной почты
# пользователя с 50 до 254 символов.

import sqlalchemy as sa
from alembic import op

revision = "154bbfda838a"
down_revision = "49c82d7fa206"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "users", "user_mail", existing_type=sa.String(50), type_=sa.String(254)
    )


def downgrade() -> None:
    op.alter_column(
        "users", "user_mail", existing_type=sa.String(254), type_=sa.String(50)
    )
