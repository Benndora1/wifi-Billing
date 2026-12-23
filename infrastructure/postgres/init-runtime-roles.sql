-- =============================================================================
-- WiFiFlow Runtime Database Role Separation (M19.2-B5)
-- =============================================================================
-- Separates migration/DBA admin credentials from runtime application, Celery
-- worker, and FreeRADIUS SQL credentials so PostgreSQL FORCE ROW LEVEL SECURITY
-- is genuinely enforced at runtime.
--
-- Roles provisioned (all NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS):
--   1. wiflow_app     — FastAPI backend runtime role
--   2. wiflow_worker  — Celery worker & Beat runtime role
--   3. wiflow_radius  — FreeRADIUS least-privilege role (scoped strictly to `radius` schema)
--
-- Safe to run repeatedly (idempotent) both during fresh PostgreSQL init
-- (`/docker-entrypoint-initdb.d/`) and after Alembic migrations.
-- Replace default passwords via environment / secrets manager in staging & production.
-- =============================================================================

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'wiflow_app') THEN
        CREATE ROLE wiflow_app LOGIN PASSWORD 'change_me_app_runtime_password'
            NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    ELSE
        ALTER ROLE wiflow_app
            NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'wiflow_worker') THEN
        CREATE ROLE wiflow_worker LOGIN PASSWORD 'change_me_worker_runtime_password'
            NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    ELSE
        ALTER ROLE wiflow_worker
            NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'wiflow_radius') THEN
        CREATE ROLE wiflow_radius LOGIN PASSWORD 'change_me_radius_sql_password'
            NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    ELSE
        ALTER ROLE wiflow_radius
            NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    END IF;
END
$$;

-- Grant runtime DML & function execution on existing schemas (no DDL / ownership).
DO $$
DECLARE
    v_schema text;
BEGIN
    FOREACH v_schema IN ARRAY ARRAY['public', 'network', 'radius', 'audit']
    LOOP
        IF EXISTS (SELECT 1 FROM information_schema.schemata s WHERE s.schema_name = v_schema) THEN
            EXECUTE format('GRANT USAGE ON SCHEMA %I TO wiflow_app, wiflow_worker', v_schema);
            EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA %I TO wiflow_app, wiflow_worker', v_schema);
            EXECUTE format('GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA %I TO wiflow_app, wiflow_worker', v_schema);
            EXECUTE format('GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA %I TO wiflow_app, wiflow_worker', v_schema);
            EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA %I GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO wiflow_app, wiflow_worker', v_schema);
            EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA %I GRANT USAGE, SELECT ON SEQUENCES TO wiflow_app, wiflow_worker', v_schema);
            EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA %I GRANT EXECUTE ON FUNCTIONS TO wiflow_app, wiflow_worker', v_schema);
        END IF;
    END LOOP;

    -- Preserve scheduler queue least-privilege if `init-scheduler-role.sql` was already applied.
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'wiflow_scheduler_definer')
       AND to_regclass('public.scheduler_tenant_queue') IS NOT NULL THEN
        REVOKE SELECT ON public.scheduler_tenant_queue FROM wiflow_app, wiflow_worker;
    END IF;
END
$$;

-- Scope `wiflow_radius` strictly to the `radius` schema (zero access to public/network/audit).
DO $$
BEGIN
    REVOKE ALL ON SCHEMA public FROM wiflow_radius;
    IF EXISTS (SELECT 1 FROM information_schema.schemata WHERE schema_name = 'network') THEN
        REVOKE ALL ON SCHEMA network FROM wiflow_radius;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.schemata WHERE schema_name = 'audit') THEN
        REVOKE ALL ON SCHEMA audit FROM wiflow_radius;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.schemata WHERE schema_name = 'radius') THEN
        GRANT USAGE ON SCHEMA radius TO wiflow_radius;
        IF to_regclass('radius.nas') IS NOT NULL THEN
            GRANT SELECT ON
                radius.nas,
                radius.radcheck,
                radius.radreply,
                radius.radgroupcheck,
                radius.radgroupreply,
                radius.radusergroup
            TO wiflow_radius;
            GRANT SELECT, INSERT, UPDATE ON radius.radacct TO wiflow_radius;
            GRANT SELECT, INSERT ON radius.radpostauth TO wiflow_radius;
            GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA radius TO wiflow_radius;
        END IF;
    END IF;
END
$$;
