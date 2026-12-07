"""Unknown public product prices/costs stay NULL, never synthesized."""
from alembic import op
import sqlalchemy as sa

revision = "0006_public_product_prices"
down_revision = "0005_m7_media_bytes"
branch_labels = None
depends_on = None

def upgrade():
    with op.batch_alter_table("m0_products") as batch:
        batch.alter_column("sale_price_usd", existing_type=sa.Float(), nullable=True)
        batch.alter_column("unit_cost_usd", existing_type=sa.Float(), nullable=True)

def downgrade():
    connection = op.get_bind()
    count = connection.execute(sa.text("SELECT count(*) FROM m0_products WHERE sale_price_usd IS NULL OR unit_cost_usd IS NULL")).scalar()
    if count:
        raise RuntimeError("Cannot downgrade: unknown prices exist; do not replace them with invented values")
    with op.batch_alter_table("m0_products") as batch:
        batch.alter_column("sale_price_usd", existing_type=sa.Float(), nullable=False)
        batch.alter_column("unit_cost_usd", existing_type=sa.Float(), nullable=False)
