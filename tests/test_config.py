"""Tests for reading database settings from the environment (no database needed)."""

import pytest
from psycopg.conninfo import conninfo_to_dict

from app.config import build_conninfo

ENV = {"POSTGRES_USER": "u", "POSTGRES_PASSWORD": "p", "POSTGRES_DB": "d"}


def test_defaults_for_host_and_port():
    parsed = conninfo_to_dict(build_conninfo(ENV))
    assert (parsed["host"], parsed["port"], parsed["dbname"], parsed["user"]) == ("localhost", "5432", "d", "u")


def test_host_and_port_come_from_the_environment():
    parsed = conninfo_to_dict(build_conninfo({**ENV, "POSTGRES_HOST": "db", "POSTGRES_PORT": "6543"}))
    assert (parsed["host"], parsed["port"]) == ("db", "6543")


def test_passwords_with_special_characters_survive():
    nasty = "p@ss w:rd'\"\\=/?#"
    assert conninfo_to_dict(build_conninfo({**ENV, "POSTGRES_PASSWORD": nasty}))["password"] == nasty


@pytest.mark.parametrize("missing", ["POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB"])
def test_missing_required_settings_fail_loudly(missing):
    env = {k: v for k, v in ENV.items() if k != missing}
    with pytest.raises(RuntimeError, match=missing):
        build_conninfo(env)
