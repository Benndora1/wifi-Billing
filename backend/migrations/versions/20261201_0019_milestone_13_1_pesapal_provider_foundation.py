"""Milestone 13.1: Multi-provider payment foundation (MPESA_DARAJA + PESAPAL).

Revision ID: 20261201_0019
Revises: 20261128_0018
Create Date: 2026-12-01 23:05:00.000000

Changes:
- Expand `payment_gateway_accounts.provider_code` check constraint to include `PESAPAL`.
- Allow `payment_gateway_accounts.shortcode` and `shortcode_type` to be NULL for non-Daraja
  providers while enforcing via DB check constraint that `MPESA_DARAJA` still requires both.
- Add nullable JSONB `provider_config_json` on `payment_gateway_accounts` for non-secret
  provider metadata (e.g. Pesapal registered `ipn_id`, `ipn_url`, optional `branch`).
- Add nullable `payer_email` and make `payer_phone_e164` nullable on `payment_intents`, while
  enforcing via DB check constraint that `MPESA_DARAJA` requires `payer_phone_e164` and
  `PESAPAL` requires at least one of `payer_phone_e164` or `payer_email`.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261201_0019"
down_revision: str | None = "20261128_0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ------------------------------------------------------------------
    # 1. payment_gateway_accounts: multi-provider + non-secret config
    # ------------------------------------------------------------------
    op.drop_constraint(
        "ck_payment_gateway_accounts_pgw_provider_valid",
        "payment_gateway_accounts",
        type_="check",
    )
    op.create_check_constraint(
        "ck_payment_gateway_accounts_pgw_provider_valid",
        "payment_gateway_accounts",
        "provider_code IN ('MPESA_DARAJA', 'PESAPAL')",
    )

    op.alter_column(
        "payment_gateway_accounts",
        "shortcode",
        existing_type=sa.String(length=32),
        nullable=True,
    )
    op.alter_column(
        "payment_gateway_accounts",
        "shortcode_type",
        existing_type=sa.String(length=16),
        nullable=True,
        server_default=None,
    )

    op.drop_constraint(
        "ck_payment_gateway_accounts_pgw_shortcode_type_valid",
        "payment_gateway_accounts",
        type_="check",
    )
    op.create_check_constraint(
        "ck_payment_gateway_accounts_pgw_shortcode_type_valid",
        "payment_gateway_accounts",
        "shortcode_type IS NULL OR shortcode_type IN ('PAYBILL', 'TILL')",
    )
    op.create_check_constraint(
        "ck_payment_gateway_accounts_pgw_daraja_shortcode_required",
        "payment_gateway_accounts",
        "provider_code != 'MPESA_DARAJA' OR "
        "(shortcode IS NOT NULL AND length(trim(shortcode)) > 0 AND shortcode_type IS NOT NULL)",
    )

    op.add_column(
        "payment_gateway_accounts",
        sa.Column(
            "provider_config_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )

    # ------------------------------------------------------------------
    # 2. payment_intents: provider-aware payer contact validation
    # ------------------------------------------------------------------
    op.add_column(
        "payment_intents",
        sa.Column("payer_email", sa.String(length=320), nullable=True),
    )
    op.alter_column(
        "payment_intents",
        "payer_phone_e164",
        existing_type=sa.String(length=20),
        nullable=True,
    )
    op.create_check_constraint(
        "ck_payment_intents_pi_provider_valid",
        "payment_intents",
        "provider_code IN ('MPESA_DARAJA', 'PESAPAL')",
    )
    op.create_check_constraint(
        "ck_payment_intents_pi_payer_contact_valid",
        "payment_intents",
        "(provider_code = 'MPESA_DARAJA' "
        "AND payer_phone_e164 IS NOT NULL AND length(trim(payer_phone_e164)) > 0) "
        "OR "
        "(provider_code = 'PESAPAL' AND ("
        "(payer_phone_e164 IS NOT NULL AND length(trim(payer_phone_e164)) > 0) "
        "OR (payer_email IS NOT NULL AND length(trim(payer_email)) > 0)"
        "))",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_payment_intents_pi_payer_contact_valid",
        "payment_intents",
        type_="check",
    )
    op.drop_constraint(
        "ck_payment_intents_pi_provider_valid",
        "payment_intents",
        type_="check",
    )
    op.alter_column(
        "payment_intents",
        "payer_phone_e164",
        existing_type=sa.String(length=20),
        nullable=False,
    )
    op.drop_column("payment_intents", "payer_email")

    op.drop_column("payment_gateway_accounts", "provider_config_json")
    op.drop_constraint(
        "ck_payment_gateway_accounts_pgw_daraja_shortcode_required",
        "payment_gateway_accounts",
        type_="check",
    )
    op.drop_constraint(
        "ck_payment_gateway_accounts_pgw_shortcode_type_valid",
        "payment_gateway_accounts",
        type_="check",
    )
    op.create_check_constraint(
        "ck_payment_gateway_accounts_pgw_shortcode_type_valid",
        "payment_gateway_accounts",
        "shortcode_type IN ('PAYBILL', 'TILL')",
    )
    op.alter_column(
        "payment_gateway_accounts",
        "shortcode_type",
        existing_type=sa.String(length=16),
        nullable=False,
        server_default="PAYBILL",
    )
    op.alter_column(
        "payment_gateway_accounts",
        "shortcode",
        existing_type=sa.String(length=32),
        nullable=False,
    )
    op.drop_constraint(
        "ck_payment_gateway_accounts_pgw_provider_valid",
        "payment_gateway_accounts",
        type_="check",
    )
    op.create_check_constraint(
        "ck_payment_gateway_accounts_pgw_provider_valid",
        "payment_gateway_accounts",
        "provider_code IN ('MPESA_DARAJA')",
    )
