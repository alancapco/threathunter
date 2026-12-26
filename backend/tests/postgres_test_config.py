"""Fail-closed configuration guards for PostgreSQL integration tests."""
from __future__ import annotations

import os
from urllib.parse import unquote, urlsplit


class TestConfigurationError(ValueError):
    __test__ = False
    """Raised when the integration-test target is not explicitly isolated."""


class TestDatabaseConfig(dict):
    __test__ = False

    def __repr__(self) -> str:
        return "<PostgreSQL test database config: credentials redacted>"


def _required(env: dict[str, str], name: str) -> str:
    value = env.get(name, "").strip()
    if not value:
        raise TestConfigurationError(f"missing required test configuration: {name}")
    return value


def validate_test_database_config(env: dict[str, str]) -> dict[str, str]:
    """Validate explicit target identity; never load application/runtime config."""
    url = _required(env, "TH_TEST_DATABASE_URL")
    declared_host = _required(env, "TH_TEST_DATABASE_HOST").lower()
    declared_name = _required(env, "TH_TEST_DATABASE_NAME")
    declared_user = _required(env, "TH_TEST_DATABASE_USER")

    parsed = urlsplit(url)
    if parsed.scheme not in {"postgres", "postgresql"} or not parsed.hostname or not parsed.path.strip("/"):
        raise TestConfigurationError("TH_TEST_DATABASE_URL must be a PostgreSQL URL")
    actual_host = parsed.hostname.lower()
    actual_name = unquote(parsed.path.strip("/"))
    actual_user = unquote(parsed.username or "")

    if (actual_host, actual_name, actual_user) != (declared_host, declared_name, declared_user):
        raise TestConfigurationError("test database URL does not match declared host/name/user")
    if not actual_name.startswith("th_test_"):
        raise TestConfigurationError("test database name must start with th_test_")
    if actual_user in {"postgres", "soc_api", "th_api", "threathunter"}:
        raise TestConfigurationError("runtime or privileged database user is not allowed")
    if any(marker in actual_name.lower() for marker in ("runtime", "prod", "production", "shared")):
        raise TestConfigurationError("runtime/shared database name is not allowed")

    # Optional secret comparison input: compare only, never return or print it.
    runtime_url = env.get("TH_RUNTIME_DATABASE_URL", "").strip()
    if runtime_url and url == runtime_url:
        raise TestConfigurationError("test database URL must differ from runtime database URL")

    return TestDatabaseConfig(url=url, host=actual_host, name=actual_name, user=actual_user)


def require_integration_config(env: dict[str, str] | None = None) -> dict[str, str] | None:
    env = os.environ if env is None else env
    if not env.get("TH_TEST_DATABASE_URL", "").strip():
        if env.get("TH_REQUIRE_POSTGRES_TESTS", "") == "1":
            raise TestConfigurationError("PostgreSQL integration gate requires TH_TEST_DATABASE_URL")
        return None
    return validate_test_database_config(env)
