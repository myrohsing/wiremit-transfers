"""Database settings, read from environment variables (see .env.example)."""

from __future__ import annotations

import os
from collections.abc import Mapping

from psycopg.conninfo import make_conninfo

REQUIRED = ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB")


def build_conninfo(env: Mapping[str, str] | None = None) -> str:
    """Build a libpq connection string from POSTGRES_* environment variables.

    Host and port have sensible defaults; user, password and database name do not,
    so a missing .env fails loudly instead of connecting with a guessed password.
    """
    env = os.environ if env is None else env
    missing = [name for name in REQUIRED if not env.get(name)]
    if missing:
        raise RuntimeError(
            "Missing required environment variable(s): "
            + ", ".join(missing)
            + ". Copy .env.example to .env and fill it in."
        )
    return make_conninfo(
        host=env.get("POSTGRES_HOST", "localhost"),
        port=env.get("POSTGRES_PORT", "5432"),
        dbname=env["POSTGRES_DB"],
        user=env["POSTGRES_USER"],
        password=env["POSTGRES_PASSWORD"],
        connect_timeout="3",
    )
