"""plans_pricing_coupons

Revision ID: 81265018ea71
Revises: 61e1657b53ec
Create Date: 2026-11-29 12:02:19.460510

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = '81265018ea71'
down_revision = '61e1657b53ec'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # plans<->plan_versions and coupons<->coupon_versions reference each other, so each
    # parent is created without its current_version_id FK and the FK is added at the end.
    op.create_table('coupons',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('code', sa.String(length=64), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('current_version_id', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('code', name='uq_coupons_code')
    )
    op.create_table('coupon_versions',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('coupon_id', sa.Integer(), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('discount_type', sa.String(length=16), nullable=False),
    sa.Column('percent_off', sa.Integer(), nullable=True),
    sa.Column('amount_off', sa.Integer(), nullable=True),
    sa.Column('currency', sa.String(length=8), nullable=True),
    sa.Column('duration', sa.String(length=16), nullable=False),
    sa.Column('duration_months', sa.Integer(), nullable=True),
    sa.Column('applies_to_plan_ids_json', sa.JSON(), nullable=False),
    sa.Column('max_redemptions', sa.Integer(), nullable=True),
    sa.Column('redemptions_count', sa.Integer(), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('provider', sa.String(length=16), nullable=False),
    sa.Column('provider_coupon_id', sa.String(length=255), nullable=True),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['coupon_id'], ['coupons.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('coupon_id', 'version', name='uq_coupon_version')
    )
    op.create_index('ix_coupon_versions_coupon', 'coupon_versions', ['coupon_id'], unique=False)
    op.create_table('plans',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('code', sa.String(length=32), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('audience', sa.String(length=16), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('current_version_id', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('code', name='uq_plans_code')
    )
    op.create_table('plan_versions',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('plan_id', sa.Integer(), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('limits_json', sa.JSON(), nullable=False),
    sa.Column('features_json', sa.JSON(), nullable=False),
    sa.Column('trial_days', sa.Integer(), nullable=False),
    sa.Column('effective_from', sa.DateTime(timezone=True), nullable=True),
    sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('published_by', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['plan_id'], ['plans.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['published_by'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('plan_id', 'version', name='uq_plan_version')
    )
    op.create_index('ix_plan_versions_plan', 'plan_versions', ['plan_id'], unique=False)
    op.create_index('ix_plan_versions_status', 'plan_versions', ['status'], unique=False)
    op.create_table('plan_prices',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('plan_version_id', sa.Integer(), nullable=False),
    sa.Column('provider', sa.String(length=16), nullable=False),
    sa.Column('currency', sa.String(length=8), nullable=False),
    sa.Column('interval', sa.String(length=8), nullable=False),
    sa.Column('unit_amount', sa.Integer(), nullable=False),
    sa.Column('provider_price_id', sa.String(length=255), nullable=True),
    sa.Column('active', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['plan_version_id'], ['plan_versions.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('plan_version_id', 'provider', 'currency', 'interval', name='uq_plan_price')
    )
    op.create_index('ix_plan_prices_version', 'plan_prices', ['plan_version_id'], unique=False)
    op.create_table('pricing_publications',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('snapshot_json', sa.JSON(), nullable=False),
    sa.Column('hash', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('published_by', sa.Integer(), nullable=True),
    sa.Column('published_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.ForeignKeyConstraint(['published_by'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('coupon_redemptions',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('coupon_version_id', sa.Integer(), nullable=False),
    sa.Column('org_id', sa.Integer(), nullable=True),
    sa.Column('user_id', sa.Integer(), nullable=True),
    sa.Column('subscription_id', sa.Integer(), nullable=True),
    sa.Column('provider_redemption_id', sa.String(length=255), nullable=True),
    sa.Column('discount_snapshot_json', sa.JSON(), nullable=False),
    sa.Column('redeemed_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.ForeignKeyConstraint(['coupon_version_id'], ['coupon_versions.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['org_id'], ['organizations.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_coupon_redemptions_coupon', 'coupon_redemptions', ['coupon_version_id'], unique=False)
    op.create_index('ix_coupon_redemptions_org', 'coupon_redemptions', ['org_id'], unique=False)
    with op.batch_alter_table('plans') as batch_op:
        batch_op.create_foreign_key('fk_plans_current_version_id', 'plan_versions', ['current_version_id'], ['id'], ondelete='SET NULL')
    with op.batch_alter_table('coupons') as batch_op:
        batch_op.create_foreign_key('fk_coupons_current_version_id', 'coupon_versions', ['current_version_id'], ['id'], ondelete='SET NULL')
    # ### end Alembic commands ###


def downgrade() -> None:
    # ### commands auto generated by Alembic - please adjust! ###
    with op.batch_alter_table('coupons') as batch_op:
        batch_op.drop_constraint('fk_coupons_current_version_id', type_='foreignkey')
    with op.batch_alter_table('plans') as batch_op:
        batch_op.drop_constraint('fk_plans_current_version_id', type_='foreignkey')
    op.drop_index('ix_coupon_redemptions_org', table_name='coupon_redemptions')
    op.drop_index('ix_coupon_redemptions_coupon', table_name='coupon_redemptions')
    op.drop_table('coupon_redemptions')
    op.drop_table('pricing_publications')
    op.drop_index('ix_plan_prices_version', table_name='plan_prices')
    op.drop_table('plan_prices')
    op.drop_index('ix_plan_versions_status', table_name='plan_versions')
    op.drop_index('ix_plan_versions_plan', table_name='plan_versions')
    op.drop_table('plan_versions')
    op.drop_table('plans')
    op.drop_index('ix_coupon_versions_coupon', table_name='coupon_versions')
    op.drop_table('coupon_versions')
    op.drop_table('coupons')
    # ### end Alembic commands ###
