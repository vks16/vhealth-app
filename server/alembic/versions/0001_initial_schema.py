"""Initial Vhealth schema (platform + domain tables)

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-11-27

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("full_name", sa.String(length=200), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("unit_system", sa.String(length=16), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("is_admin", sa.Boolean(), nullable=False),
        sa.Column("plan_tier", sa.String(length=16), nullable=False),
        sa.Column("brand_display_name", sa.String(length=200), nullable=True),
        sa.Column("brand_logo_url", sa.String(length=500), nullable=True),
        sa.Column("brand_primary_color", sa.String(length=32), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("unit_system IN ('metric','imperial')", name="ck_users_unit_system"),
        sa.CheckConstraint("plan_tier IN ('free','capacity','premium')", name="ck_users_plan_tier"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("email"),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    op.create_table(
        "food_nutrition_catalog",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("canonical_name", sa.String(length=200), nullable=False),
        sa.Column("aliases_json", sa.JSON(), nullable=False),
        sa.Column("default_serving_unit", sa.String(length=64), nullable=True),
        sa.Column("default_serving_grams", sa.Float(), nullable=True),
        sa.Column("calories_per_100g", sa.Float(), nullable=False),
        sa.Column("protein_per_100g", sa.Float(), nullable=False),
        sa.Column("carbs_per_100g", sa.Float(), nullable=False),
        sa.Column("fat_per_100g", sa.Float(), nullable=False),
        sa.Column("fiber_per_100g", sa.Float(), nullable=False),
        sa.Column("micronutrients_json", sa.JSON(), nullable=False),
        sa.Column("verification_status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "verification_status IN ('seed','llm_inferred','human_verified')",
            name="ck_catalog_verification_status",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("canonical_name"),
    )
    op.create_index(
        "ix_food_nutrition_catalog_canonical_name",
        "food_nutrition_catalog",
        ["canonical_name"],
        unique=True,
    )

    op.create_table(
        "user_storage_settings",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("storage_mode", sa.String(length=32), nullable=False),
        sa.Column("local_sqlite_path", sa.String(length=1024), nullable=True),
        sa.Column("remote_database_url_encrypted", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "storage_mode IN ('platform','local_sqlite','remote_sql')",
            name="ck_storage_mode",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id"),
    )

    op.create_table(
        "usage_meters",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("meal_logs_count", sa.Integer(), nullable=False),
        sa.Column("exercise_logs_count", sa.Integer(), nullable=False),
        sa.Column("storage_bytes_est", sa.Integer(), nullable=False),
        sa.Column("mcp_calls_month", sa.Integer(), nullable=False),
        sa.Column("mcp_calls_month_key", sa.String(length=7), nullable=False),
        sa.Column("llm_parses_month", sa.Integer(), nullable=False),
        sa.Column("llm_parses_month_key", sa.String(length=7), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id"),
    )

    op.create_table(
        "refresh_tokens",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index("ix_refresh_tokens_user_id", "refresh_tokens", ["user_id"], unique=False)

    op.create_table(
        "personal_access_tokens",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("token_prefix", sa.String(length=16), nullable=False),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("scopes_json", sa.JSON(), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index(
        "ix_personal_access_tokens_user_id",
        "personal_access_tokens",
        ["user_id"],
        unique=False,
    )

    op.create_table(
        "idempotency_records",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("method", sa.String(length=10), nullable=False),
        sa.Column("path", sa.String(length=160), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column("response_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "method", "path", "idempotency_key", name="uq_idempotency_scope"),
    )
    op.create_index("ix_idempotency_records_user_id", "idempotency_records", ["user_id"], unique=False)
    op.create_index("ix_idempotency_user_created", "idempotency_records", ["user_id", "created_at"], unique=False)

    op.create_table(
        "user_nutrition_profiles",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("age", sa.Integer(), nullable=True),
        sa.Column("sex", sa.String(length=32), nullable=True),
        sa.Column("height_cm", sa.Float(), nullable=True),
        sa.Column("current_weight_kg", sa.Float(), nullable=True),
        sa.Column("target_weight_kg", sa.Float(), nullable=True),
        sa.Column("goal_type", sa.String(length=32), nullable=True),
        sa.Column("activity_level", sa.String(length=32), nullable=True),
        sa.Column("diet_type", sa.String(length=32), nullable=True),
        sa.Column("allergies_json", sa.JSON(), nullable=False),
        sa.Column("daily_calorie_target_kcal", sa.Float(), nullable=True),
        sa.Column("daily_protein_target_g", sa.Float(), nullable=True),
        sa.Column("daily_carbs_target_g", sa.Float(), nullable=True),
        sa.Column("daily_fat_target_g", sa.Float(), nullable=True),
        sa.Column("daily_fiber_target_g", sa.Float(), nullable=True),
        sa.Column("clinical_notes", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "sex IS NULL OR sex IN ('male','female','other','unspecified')",
            name="ck_profile_sex",
        ),
        sa.CheckConstraint(
            "goal_type IS NULL OR goal_type IN ('weight_gain','maintenance','fat_loss')",
            name="ck_profile_goal_type",
        ),
        sa.CheckConstraint(
            "activity_level IS NULL OR activity_level IN ('sedentary','light','moderate','active','athlete')",
            name="ck_profile_activity_level",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id"),
    )

    op.create_table(
        "meal_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("entry_source", sa.String(length=24), nullable=False),
        sa.Column("client_channel", sa.String(length=16), nullable=False),
        sa.Column("external_id", sa.String(length=128), nullable=True),
        sa.Column("raw_input_text", sa.Text(), nullable=True),
        sa.Column("eaten_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("meal_category", sa.String(length=32), nullable=True),
        sa.Column("llm_provider", sa.String(length=64), nullable=True),
        sa.Column("llm_model", sa.String(length=128), nullable=True),
        sa.Column("llm_raw_response_json", sa.JSON(), nullable=True),
        sa.Column("parse_status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("entry_source IN ('llm','structured','nutrients_only')", name="ck_meal_entry_source"),
        sa.CheckConstraint("client_channel IN ('api','mcp')", name="ck_meal_client_channel"),
        sa.CheckConstraint(
            "parse_status IN ('pending','parsed','manual','failed','verified')",
            name="ck_meal_parse_status",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "external_id", name="uq_meal_logs_user_external_id"),
    )
    op.create_index("ix_meal_logs_eaten_at", "meal_logs", ["eaten_at"], unique=False)
    op.create_index("ix_meal_logs_user_eaten_at", "meal_logs", ["user_id", "eaten_at"], unique=False)
    op.create_index("ix_meal_logs_user_id", "meal_logs", ["user_id"], unique=False)

    op.create_table(
        "meal_items",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("meal_log_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("catalog_food_id", sa.Integer(), nullable=True),
        sa.Column("cleaned_food_name", sa.String(length=200), nullable=False),
        sa.Column("portion_text", sa.String(length=200), nullable=True),
        sa.Column("estimated_grams", sa.Float(), nullable=True),
        sa.Column("manual_calories_kcal", sa.Float(), nullable=True),
        sa.Column("manual_protein_g", sa.Float(), nullable=True),
        sa.Column("manual_carbs_g", sa.Float(), nullable=True),
        sa.Column("manual_fat_g", sa.Float(), nullable=True),
        sa.Column("manual_fiber_g", sa.Float(), nullable=True),
        sa.Column("llm_calories_kcal", sa.Float(), nullable=True),
        sa.Column("llm_protein_g", sa.Float(), nullable=True),
        sa.Column("llm_carbs_g", sa.Float(), nullable=True),
        sa.Column("llm_fat_g", sa.Float(), nullable=True),
        sa.Column("llm_fiber_g", sa.Float(), nullable=True),
        sa.Column("verified_calories_kcal", sa.Float(), nullable=True),
        sa.Column("verified_protein_g", sa.Float(), nullable=True),
        sa.Column("verified_carbs_g", sa.Float(), nullable=True),
        sa.Column("verified_fat_g", sa.Float(), nullable=True),
        sa.Column("verified_fiber_g", sa.Float(), nullable=True),
        sa.Column("is_verified", sa.Boolean(), nullable=False),
        sa.Column("verified_by_user_id", sa.Integer(), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("micronutrients_json", sa.JSON(), nullable=False),
        sa.Column("coaching_note", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["catalog_food_id"], ["food_nutrition_catalog.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["meal_log_id"], ["meal_logs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["verified_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_meal_items_meal_log_id", "meal_items", ["meal_log_id"], unique=False)
    op.create_index("ix_meal_items_user_id", "meal_items", ["user_id"], unique=False)

    op.create_table(
        "exercise_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("entry_source", sa.String(length=24), nullable=False),
        sa.Column("client_channel", sa.String(length=16), nullable=False),
        sa.Column("external_id", sa.String(length=128), nullable=True),
        sa.Column("raw_input_text", sa.Text(), nullable=True),
        sa.Column("performed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("activity_type", sa.String(length=32), nullable=False),
        sa.Column("activity_name", sa.String(length=200), nullable=False),
        sa.Column("duration_minutes", sa.Float(), nullable=True),
        sa.Column("distance_km", sa.Float(), nullable=True),
        sa.Column("manual_calories_burned_kcal", sa.Float(), nullable=True),
        sa.Column("llm_provider", sa.String(length=64), nullable=True),
        sa.Column("llm_model", sa.String(length=128), nullable=True),
        sa.Column("llm_raw_response_json", sa.JSON(), nullable=True),
        sa.Column("llm_calories_burned_kcal", sa.Float(), nullable=True),
        sa.Column("verified_calories_burned_kcal", sa.Float(), nullable=True),
        sa.Column("is_verified", sa.Boolean(), nullable=False),
        sa.Column("verified_by_user_id", sa.Integer(), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("parse_status", sa.String(length=32), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("entry_source IN ('llm','structured')", name="ck_exercise_entry_source"),
        sa.CheckConstraint("client_channel IN ('api','mcp')", name="ck_exercise_client_channel"),
        sa.CheckConstraint(
            "activity_type IN ('cardio','strength','mobility','sport','daily_activity','other')",
            name="ck_exercise_activity_type",
        ),
        sa.CheckConstraint(
            "parse_status IN ('pending','parsed','manual','failed','verified')",
            name="ck_exercise_parse_status",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["verified_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "external_id", name="uq_exercise_logs_user_external_id"),
    )
    op.create_index("ix_exercise_logs_performed_at", "exercise_logs", ["performed_at"], unique=False)
    op.create_index("ix_exercise_logs_user_id", "exercise_logs", ["user_id"], unique=False)
    op.create_index("ix_exercise_logs_user_performed_at", "exercise_logs", ["user_id", "performed_at"], unique=False)

    op.create_table(
        "body_metric_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("weight_kg", sa.Float(), nullable=False),
        sa.Column("body_fat_pct", sa.Float(), nullable=True),
        sa.Column("waist_cm", sa.Float(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_body_metric_logs_recorded_at", "body_metric_logs", ["recorded_at"], unique=False)
    op.create_index("ix_body_metric_logs_user_id", "body_metric_logs", ["user_id"], unique=False)
    op.create_index("ix_body_metric_logs_user_recorded_at", "body_metric_logs", ["user_id", "recorded_at"], unique=False)

    op.create_table(
        "habit_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("habit_key", sa.String(length=64), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("unit", sa.String(length=32), nullable=True),
        sa.Column("logged_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_habit_logs_habit_key", "habit_logs", ["habit_key"], unique=False)
    op.create_index("ix_habit_logs_logged_at", "habit_logs", ["logged_at"], unique=False)
    op.create_index("ix_habit_logs_user_id", "habit_logs", ["user_id"], unique=False)
    op.create_index("ix_habit_logs_user_logged_at", "habit_logs", ["user_id", "logged_at"], unique=False)


def downgrade() -> None:
    op.drop_table("habit_logs")
    op.drop_table("body_metric_logs")
    op.drop_table("exercise_logs")
    op.drop_table("meal_items")
    op.drop_table("meal_logs")
    op.drop_table("user_nutrition_profiles")
    op.drop_table("idempotency_records")
    op.drop_table("personal_access_tokens")
    op.drop_table("refresh_tokens")
    op.drop_table("usage_meters")
    op.drop_table("user_storage_settings")
    op.drop_table("food_nutrition_catalog")
    op.drop_table("users")
