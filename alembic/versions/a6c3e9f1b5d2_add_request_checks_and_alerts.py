"""Add request_checks, alert_devices and alert_states tables

Revision ID: a6c3e9f1b5d2
Revises: f4b2c8d1e7a3
Create Date: 2026-12-27 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a6c3e9f1b5d2"
down_revision: Union[str, Sequence[str], None] = "f4b2c8d1e7a3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NOW = sa.text("(CURRENT_TIMESTAMP)")


def upgrade() -> None:
    op.create_table(
        "request_checks",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("channel", sa.String(length=20), nullable=False),
        sa.Column("asked_for", sa.String(length=20), nullable=False),
        sa.Column("called_back", sa.Boolean(), nullable=False),
        sa.Column("code_word", sa.String(length=20), nullable=False),
        sa.Column("decision", sa.String(length=20), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_request_checks_org_id", "request_checks", ["org_id"], unique=False)
    op.create_table(
        "alert_devices",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("user_uid", sa.String(length=128), nullable=False),
        sa.Column("token", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_alert_devices_org_id", "alert_devices", ["org_id"], unique=False)
    op.create_table(
        "alert_states",
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("verdict", sa.String(length=20), nullable=False),
        sa.Column("reporting", sa.Text(), nullable=False),
        sa.Column("audits_sent", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=NOW, nullable=True),
        sa.PrimaryKeyConstraint("org_id"),
    )


def downgrade() -> None:
    op.drop_table("alert_states")
    op.drop_index("ix_alert_devices_org_id", table_name="alert_devices")
    op.drop_table("alert_devices")
    op.drop_index("ix_request_checks_org_id", table_name="request_checks")
    op.drop_table("request_checks")
