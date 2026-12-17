"""Personal Docs consent. Project only non-secret connection state into integrations."""

from alembic import op

from app.db.roles import app_role_name

revision = "0034_personal_docs"
down_revision = "0033_consultant_runs"


def _services(extra: str = "") -> None:
    op.execute(f"""
        ALTER TABLE google_oauth_requests DROP CONSTRAINT google_oauth_requests_service_check;
        ALTER TABLE google_oauth_requests ADD CONSTRAINT google_oauth_requests_service_check
          CHECK (service IN ('drive','gmail','sheets','calendar'{extra}));
    """)


def upgrade() -> None:
    _services(", 'google_docs'")
    # The shared connection uses the same SQL column list but can never enable Docs.
    op.execute(f"""
        ALTER TABLE google_connections ADD COLUMN google_docs_enabled boolean
            NOT NULL DEFAULT false CHECK (NOT google_docs_enabled);
        GRANT UPDATE(google_docs_enabled) ON google_connections TO {app_role_name()};
        ALTER TABLE gmail_connections ADD COLUMN google_docs_enabled boolean
            NOT NULL DEFAULT false;
        CREATE FUNCTION sync_personal_docs() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF NEW.google_docs_enabled AND NEW.status='active' THEN
            INSERT INTO integration_connections
              (id,tenant_id,provider,owner_user_id,state,external_identity,external_account,
               created_by,connected_at,last_verified_at)
            VALUES (gen_random_uuid(),NEW.tenant_id,'google_docs',NEW.authorized_by,
                    'connected',NEW.google_subject,NEW.google_email,NEW.authorized_by,now(),now())
            ON CONFLICT (tenant_id, provider, owner_user_id) WHERE owner_user_id IS NOT NULL
            DO UPDATE SET state='connected',generation=integration_connections.generation+1,
              external_identity=NEW.google_subject,external_account=NEW.google_email,
              connected_at=now(),disconnected_at=NULL,last_verified_at=now(),fake=false,
              last_error_code=NULL,updated_at=now();
          ELSE
            UPDATE integration_connections SET
              state=CASE WHEN NEW.google_docs_enabled THEN 'expired' ELSE 'disconnected' END,
              generation=generation+1,disconnected_at=now(),updated_at=now()
            WHERE tenant_id=NEW.tenant_id AND owner_user_id=NEW.authorized_by
              AND provider='google_docs' AND NOT fake AND state <> 'disconnected';
          END IF;
          RETURN NEW;
        END $$;
        CREATE TRIGGER docs_insert AFTER INSERT ON gmail_connections
          FOR EACH ROW WHEN (NEW.google_docs_enabled) EXECUTE FUNCTION sync_personal_docs();
        CREATE TRIGGER docs_update AFTER UPDATE ON gmail_connections FOR EACH ROW WHEN (
          (OLD.google_docs_enabled,OLD.status,OLD.google_subject,OLD.google_email,OLD.generation)
          IS DISTINCT FROM
          (NEW.google_docs_enabled,NEW.status,NEW.google_subject,NEW.google_email,NEW.generation)
        ) EXECUTE FUNCTION sync_personal_docs();
    """)


def downgrade() -> None:
    op.execute("""
        DELETE FROM google_oauth_requests WHERE service='google_docs';
        UPDATE gmail_connections SET google_docs_enabled=false WHERE google_docs_enabled;
        DROP TRIGGER docs_insert ON gmail_connections;
        DROP TRIGGER docs_update ON gmail_connections;
        DROP FUNCTION sync_personal_docs();
        ALTER TABLE gmail_connections DROP COLUMN google_docs_enabled;
        ALTER TABLE google_connections DROP COLUMN google_docs_enabled;
    """)
    _services()
