"""Per-pipeline acceptance of vehicle and direct plate events."""
from alembic import op
import sqlalchemy as sa
revision = 'a030b001plate'
down_revision = 'a027b001cars'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('vehicle_pipelines', sa.Column('processing_purpose', sa.String(16), nullable=False, server_default='vehicles'))
    op.create_check_constraint('ck_vehicle_purpose', 'vehicle_pipelines', "processing_purpose IN ('vehicles','plates','both')")


def downgrade():
    op.drop_constraint('ck_vehicle_purpose', 'vehicle_pipelines', type_='check')
    op.drop_column('vehicle_pipelines', 'processing_purpose')
