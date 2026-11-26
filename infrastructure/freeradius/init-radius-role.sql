-- WiFiFlow Least-Privilege FreeRADIUS Database Role
-- Run as a PostgreSQL superuser during environment provisioning.
-- Replace 'CHANGE_ME_STRONG_RADIUS_DB_PASSWORD' from your secrets manager before applying.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'wiflow_radius') THEN
        CREATE ROLE wiflow_radius LOGIN PASSWORD 'CHANGE_ME_STRONG_RADIUS_DB_PASSWORD'
            NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    END IF;
END
$$;

-- Explicitly revoke default access to public, network, and audit schemas.
REVOKE ALL ON SCHEMA public FROM wiflow_radius;
REVOKE ALL ON SCHEMA network FROM wiflow_radius;
REVOKE ALL ON SCHEMA audit FROM wiflow_radius;

-- Grant strictly scoped access to the `radius` schema only (no ownership, no DDL).
GRANT USAGE ON SCHEMA radius TO wiflow_radius;

-- Read-only access for AAA policy & NAS client lookups.
GRANT SELECT ON
    radius.nas,
    radius.radcheck,
    radius.radreply,
    radius.radgroupcheck,
    radius.radgroupreply,
    radius.radusergroup
TO wiflow_radius;

-- Accounting & post-auth write permissions only.
GRANT SELECT, INSERT, UPDATE ON radius.radacct TO wiflow_radius;
GRANT SELECT, INSERT ON radius.radpostauth TO wiflow_radius;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA radius TO wiflow_radius;
