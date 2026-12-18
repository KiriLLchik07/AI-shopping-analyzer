# Создаёт таблицу фоновых задач генерации отчётов.
# Ограничивает число активных задач одной на пользователя.

import sqlalchemy as sa
from alembic import op

revision = "d783384d1a26"
down_revision = "5c1e95c0ed82"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "llm_report_jobs",
        sa.Column("job_id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.user_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("timezone", sa.String(100)),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column(
            "report_id",
            sa.Uuid(),
            sa.ForeignKey("llm_reports.report_id", ondelete="CASCADE"),
        ),
        sa.Column("error_code", sa.String(64)),
        sa.Column("error_message", sa.String(512)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')",
            name="llm_report_job_status",
        ),
    )
    op.create_index(
        "ix_llm_report_jobs_user_created",
        "llm_report_jobs",
        ["user_id", "created_at", "job_id"],
    )
    op.create_index(
        "ix_llm_report_jobs_status_created",
        "llm_report_jobs",
        ["status", "created_at", "job_id"],
    )
    op.create_index(
        "uq_llm_report_jobs_active_user",
        "llm_report_jobs",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )


def downgrade() -> None:
    op.drop_table("llm_report_jobs")
