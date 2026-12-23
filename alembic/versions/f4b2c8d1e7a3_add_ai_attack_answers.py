"""Add ai_attack_answers table (AI attack readiness check)

Revision ID: f4b2c8d1e7a3
Revises: d7e4b1f2a9c3
Create Date: 2026-12-23 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f4b2c8d1e7a3"
down_revision: Union[str, Sequence[str], None] = "d7e4b1f2a9c3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ai_attack_answers",
        sa.Column("id", sa.CHAR(length=36), nullable=False),
        sa.Column("org_id", sa.CHAR(length=36), nullable=False),
        sa.Column("control_id", sa.String(length=40), nullable=False),
        sa.Column("value", sa.String(length=10), nullable=False),
        sa.Column("answered_by", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("(CURRENT_TIMESTAMP)"), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("org_id", "control_id", name="uq_ai_attack_answers_org_control"),
    )
    with op.batch_alter_table("ai_attack_answers", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_ai_attack_answers_org_id"), ["org_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("ai_attack_answers", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_ai_attack_answers_org_id"))
    op.drop_table("ai_attack_answers")
