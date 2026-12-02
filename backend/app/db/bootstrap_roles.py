"""Idempotent runtime database-role bootstrap (M19.2-B5).

Ensures `wiflow_app`, `wiflow_worker`, and `wiflow_radius` exist with
`NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS`, updates their
passwords from environment variables when provided (never logging secrets),
and applies least-privilege grants across schemas after Alembic migrations.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from psycopg import sql as pg_sql
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.db.session import create_db_engine

logger = logging.getLogger(__name__)

RUNTIME_ROLES = ("wiflow_app", "wiflow_worker", "wiflow_radius")


def _default_sql_path() -> Path:
    candidates = [
        Path("/app/init-runtime-roles.sql"),
        Path(__file__).resolve().parents[3]
        / "infrastructure"
        / "postgres"
        / "init-runtime-roles.sql",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("init-runtime-roles.sql not found in container or repository.")


def apply_runtime_roles(
    engine: Engine,
    *,
    sql_path: Path | None = None,
    app_password: str | None = None,
    worker_password: str | None = None,
    radius_password: str | None = None,
) -> dict[str, dict[str, bool]]:
    """Apply `init-runtime-roles.sql`, sync optional passwords, and verify NOBYPASSRLS."""
    target_sql = (sql_path or _default_sql_path()).read_text(encoding="utf-8")

    with engine.begin() as conn:
        raw_conn = conn.connection
        cur = raw_conn.cursor()
        try:
            cur.execute(target_sql)

            password_map = {
                "wiflow_app": app_password,
                "wiflow_worker": worker_password,
                "wiflow_radius": radius_password,
            }
            for role_name, pwd in password_map.items():
                if pwd:
                    # Safe psycopg SQL identifier/literal composition; password is never logged.
                    stmt = pg_sql.SQL("ALTER ROLE {} WITH PASSWORD {}").format(
                        pg_sql.Identifier(role_name),
                        pg_sql.Literal(pwd),
                    )
                    cur.execute(stmt)
        finally:
            cur.close()

        rows = conn.execute(
            text(
                "SELECT rolname, rolsuper, rolbypassrls "
                "FROM pg_roles "
                "WHERE rolname IN ('wiflow_app', 'wiflow_worker', 'wiflow_radius')"
            )
        ).fetchall()

    status: dict[str, dict[str, bool]] = {}
    for rolname, rolsuper, rolbypassrls in rows:
        status[str(rolname)] = {
            "rolsuper": bool(rolsuper),
            "rolbypassrls": bool(rolbypassrls),
        }

    for role_name in RUNTIME_ROLES:
        if role_name not in status:
            raise RuntimeError(f"Expected runtime role {role_name!r} was not provisioned.")
        if status[role_name]["rolsuper"] or status[role_name]["rolbypassrls"]:
            raise RuntimeError(
                f"Security invariant violated: role {role_name!r} has SUPERUSER or BYPASSRLS."
            )

    return status


def main() -> None:
    admin_url = os.environ.get("ADMIN_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not admin_url:
        raise RuntimeError("ADMIN_DATABASE_URL or DATABASE_URL is required to bootstrap roles.")

    engine = create_db_engine(admin_url, pool_size=1, max_overflow=0)
    try:
        status = apply_runtime_roles(
            engine,
            app_password=os.environ.get("POSTGRES_APP_PASSWORD"),
            worker_password=os.environ.get("POSTGRES_WORKER_PASSWORD"),
            radius_password=os.environ.get("FREERADIUS_DB_PASSWORD")
            or os.environ.get("POSTGRES_RADIUS_PASSWORD"),
        )
        logger.info("Verified runtime database roles (NOSUPERUSER NOBYPASSRLS): %s", sorted(status))
    finally:
        engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
