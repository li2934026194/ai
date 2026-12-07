"""Persist M7 media bytes; preserve legacy records for explicit backfill."""
from alembic import op
import sqlalchemy as sa

revision = "0005_m7_media_bytes"
down_revision = "0004_product_image_url"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("m7_workflow_registry", sa.Column("org_id", sa.String(64), nullable=False, server_default="org_demo"))
    op.add_column("m7_generation_media", sa.Column("file_data", sa.LargeBinary(), nullable=True))
    op.add_column("m0_products", sa.Column("data_source", sa.String(24), nullable=False, server_default="UNVERIFIED"))
    op.add_column("m0_products", sa.Column("source_reference", sa.Text(), nullable=True))
    op.create_table("m7_agent_runs",
        sa.Column("run_id", sa.String(64), primary_key=True),
        sa.Column("org_id", sa.String(64), nullable=False, index=True),
        sa.Column("job_id", sa.String(64), sa.ForeignKey("m7_generation_jobs.job_id"), nullable=False, unique=True),
        sa.Column("strategy", sa.String(64), nullable=False),
        sa.Column("facts_json", sa.JSON(), nullable=False),
        sa.Column("result_json", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))


def downgrade() -> None:
    op.drop_table("m7_agent_runs")
    op.drop_column("m7_workflow_registry", "org_id")
    op.drop_column("m0_products", "source_reference")
    op.drop_column("m0_products", "data_source")
    op.drop_column("m7_generation_media", "file_data")
