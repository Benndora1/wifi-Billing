-- WiFiFlow Staging / Production Least-Privilege Scheduler Definer Role Provisioning
-- Run as PostgreSQL database owner/DBA after applying Alembic migration 20261127_0010.
--
-- Security properties:
-- - `wiflow_scheduler_definer` is NOSUPERUSER, NOCREATEDB, NOCREATEROLE, NOBYPASSRLS, NOLOGIN.
-- - Grants SELECT ONLY on `public.scheduler_tenant_queue` (PII-free tenant_id queue).
-- - Transfers ownership of the two tenant-discovery functions to `wiflow_scheduler_definer`.
-- - Application & Celery worker role (`wiflow`) remains NOSUPERUSER NOBYPASSRLS.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'wiflow_scheduler_definer') THEN
        CREATE ROLE wiflow_scheduler_definer
            NOLOGIN
            NOSUPERUSER
            NOCREATEDB
            NOCREATEROLE
            NOBYPASSRLS;
    END IF;
END
$$;

REVOKE ALL ON SCHEMA public FROM wiflow_scheduler_definer;
GRANT USAGE ON SCHEMA public TO wiflow_scheduler_definer;

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM wiflow_scheduler_definer;
GRANT SELECT (tenant_id, queue_kind, due_at)
    ON public.scheduler_tenant_queue
    TO wiflow_scheduler_definer;

-- Prevent the application/worker roles from directly enumerating other tenants via SELECT on the queue.
REVOKE SELECT ON public.scheduler_tenant_queue FROM wiflow;

ALTER FUNCTION public.app_list_tenants_with_pending_outbox(integer)
    OWNER TO wiflow_scheduler_definer;
ALTER FUNCTION public.app_list_tenants_with_due_subscriptions(integer)
    OWNER TO wiflow_scheduler_definer;

REVOKE ALL ON FUNCTION public.app_list_tenants_with_pending_outbox(integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION public.app_list_tenants_with_due_subscriptions(integer) FROM PUBLIC;

GRANT EXECUTE ON FUNCTION public.app_list_tenants_with_pending_outbox(integer) TO wiflow;
GRANT EXECUTE ON FUNCTION public.app_list_tenants_with_due_subscriptions(integer) TO wiflow;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'wiflow_app') THEN
        REVOKE SELECT ON public.scheduler_tenant_queue FROM wiflow_app;
        GRANT EXECUTE ON FUNCTION public.app_list_tenants_with_pending_outbox(integer) TO wiflow_app;
        GRANT EXECUTE ON FUNCTION public.app_list_tenants_with_due_subscriptions(integer) TO wiflow_app;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'wiflow_worker') THEN
        REVOKE SELECT ON public.scheduler_tenant_queue FROM wiflow_worker;
        GRANT EXECUTE ON FUNCTION public.app_list_tenants_with_pending_outbox(integer) TO wiflow_worker;
        GRANT EXECUTE ON FUNCTION public.app_list_tenants_with_due_subscriptions(integer) TO wiflow_worker;
    END IF;
END
$$;
