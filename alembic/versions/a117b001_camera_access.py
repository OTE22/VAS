"""Camera whitelist policies and passage-level access alert evidence."""
from alembic import op
revision='a117b001access'
down_revision='a112b001wanted'
branch_labels=None
depends_on=None

def upgrade():
    op.execute('''CREATE TABLE camera_access_policies (
      pipeline_id varchar(255) PRIMARY KEY REFERENCES pipelines(pipeline_id) ON DELETE CASCADE,
      enabled boolean NOT NULL DEFAULT false, alerts_enabled boolean NOT NULL DEFAULT true,
      paused_until timestamp, alert_unknown boolean NOT NULL DEFAULT true,
      alert_unverifiable boolean NOT NULL DEFAULT false, verification_seconds integer NOT NULL DEFAULT 2,
      effective_from timestamp NOT NULL DEFAULT timezone('UTC',now()), version integer NOT NULL DEFAULT 1,
      updated_by integer REFERENCES users(id) ON DELETE SET NULL, updated_at timestamp NOT NULL DEFAULT timezone('UTC',now()),
      CONSTRAINT ck_ca_wait CHECK(verification_seconds BETWEEN 0 AND 30))''')
    op.execute('''CREATE TABLE camera_access_grants (
      pipeline_id varchar(255) NOT NULL REFERENCES camera_access_policies(pipeline_id) ON DELETE CASCADE ON UPDATE CASCADE,
      identity_id uuid NOT NULL REFERENCES identities(id) ON DELETE CASCADE,
      created_by integer REFERENCES users(id) ON DELETE SET NULL, created_at timestamp NOT NULL DEFAULT timezone('UTC',now()),
      PRIMARY KEY(pipeline_id,identity_id))''')
    op.execute('''CREATE TABLE camera_access_passages (
      id uuid PRIMARY KEY, pipeline_id varchar(255) REFERENCES pipelines(pipeline_id) ON DELETE SET NULL,
      passage_key varchar(96) NOT NULL, identity_id uuid REFERENCES identities(id) ON DELETE SET NULL,
      identity_name varchar(255), detection_id integer REFERENCES detections(id) ON DELETE SET NULL,
      snapshot_path varchar(512), similarity double precision, reason varchar(32) NOT NULL, status varchar(24) NOT NULL,
      policy_version integer NOT NULL, first_seen_at timestamp NOT NULL, last_seen_at timestamp NOT NULL,
      due_at timestamp NOT NULL, alerted_at timestamp, notified_version integer NOT NULL DEFAULT 0, version integer NOT NULL DEFAULT 1,
      acknowledged_by integer REFERENCES users(id) ON DELETE SET NULL, acknowledged_at timestamp,
      resolved_by integer REFERENCES users(id) ON DELETE SET NULL, resolved_at timestamp, resolution_note text,
      CONSTRAINT uq_ca_passage UNIQUE(pipeline_id,passage_key),
      CONSTRAINT ck_ca_status CHECK(status IN ('pending','allowed','new','acknowledged','resolved','dismissed','paused')))''')
    for column in ('pipeline_id','identity_id','alerted_at'):
        op.execute(f'CREATE INDEX ix_camera_access_passages_{column} ON camera_access_passages ({column})')
    op.execute('CREATE INDEX ix_ca_pending ON camera_access_passages(status,due_at)')

def downgrade():
    raise RuntimeError('Access policy and alert history must be preserved; downgrade requires an explicit data migration.')
