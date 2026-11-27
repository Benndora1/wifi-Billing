"""Milestone 11.5 hardening: monotonic DB-level health_poll_epoch fencing token on network.routers.

Revision ID: 20261127_0014
Revises: 20261127_0013
Create Date: 2026-11-27 16:12:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261127_0014"
down_revision: str | None = "20261127_0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "routers",
        sa.Column(
            "health_poll_epoch",
            sa.BigInteger(),
            nullable=False,
            server_default="0",
        ),
        schema="network",
    )


def downgrade() -> None:
    op.drop_column("routers", "health_poll_epoch", schema="network")
