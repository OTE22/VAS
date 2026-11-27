"""Wanted vehicle candidates and literal-script matching keys."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID
import unicodedata
revision='a112b001wanted'
down_revision='a030b001plate'
branch_labels=None
depends_on=None

def upgrade():
    op.add_column('known_vehicles',sa.Column('wanted',sa.Boolean(),nullable=False,server_default='false'))
    op.add_column('known_vehicles',sa.Column('wanted_since',sa.DateTime()))
    op.add_column('known_vehicles',sa.Column('digits_key',sa.String(64)))
    op.add_column('known_vehicles',sa.Column('full_plate_key',sa.String(64)))
    conn=op.get_bind()
    for row in conn.execute(sa.text('SELECT id,plate FROM known_vehicles')).mappings():
        key=''.join(c for c in unicodedata.normalize('NFC',row['plate']).upper() if c.isalnum())
        conn.execute(sa.text('UPDATE known_vehicles SET full_plate_key=:key WHERE id=:id'),{'key':key,'id':row['id']})
    op.alter_column('known_vehicles','full_plate_key',nullable=False)
    op.drop_index('uq_known_vehicle_plate',table_name='known_vehicles')
    op.create_index('uq_known_vehicle_plate_literal','known_vehicles',['country','full_plate_key'],unique=True,postgresql_where=sa.text('NOT archived'))
    op.create_index('ix_known_vehicles_digits_key','known_vehicles',['digits_key'])
    op.create_table('vehicle_match_alerts',
        sa.Column('id',UUID(as_uuid=True),primary_key=True),
        sa.Column('sighting_id',UUID(as_uuid=True),sa.ForeignKey('vehicle_sightings.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('vehicle_id',UUID(as_uuid=True),sa.ForeignKey('known_vehicles.id',ondelete='RESTRICT'),nullable=False),
        sa.Column('pipeline_id',sa.String(255),nullable=False),sa.Column('event_id',sa.String(128),nullable=False),
        sa.Column('digits_key',sa.String(64),nullable=False),sa.Column('wanted_plate',sa.String(64),nullable=False),sa.Column('wanted_name',sa.String(160),nullable=False),
        sa.Column('status',sa.String(24),nullable=False,server_default='new'),sa.Column('note',sa.Text(),nullable=False,server_default=''),
        sa.Column('acknowledged_by',sa.Integer(),sa.ForeignKey('users.id',ondelete='SET NULL')),sa.Column('acknowledged_at',sa.DateTime()),
        sa.Column('resolved_by',sa.Integer(),sa.ForeignKey('users.id',ondelete='SET NULL')),sa.Column('resolved_at',sa.DateTime()),
        sa.Column('version',sa.Integer(),nullable=False,server_default='1'),sa.Column('created_at',sa.DateTime(),nullable=False),
        sa.UniqueConstraint('pipeline_id','event_id','vehicle_id',name='uq_vehicle_alert_passage'),
        sa.CheckConstraint("status IN ('new','acknowledged','confirmed','dismissed','no_match')",name='ck_vehicle_alert_status'))
    op.create_index('ix_vehicle_alert_status_created','vehicle_match_alerts',['status','created_at'])
    op.create_index('ix_vehicle_alert_sighting','vehicle_match_alerts',['sighting_id'])

def downgrade():
    # Downgrading can no longer express separate-script records with the old unique index.
    # Refuse instead of deleting or merging evidence.
    raise RuntimeError('Restore application image only; retain additive alert schema and evidence.')
