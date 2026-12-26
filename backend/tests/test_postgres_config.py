"""Pure unit tests for PostgreSQL integration-test isolation guards."""
import sys
from pathlib import Path
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parent))
from postgres_test_config import TestConfigurationError,require_integration_config,validate_test_database_config


def base_env():
    return {
        "TH_TEST_DATABASE_URL":"postgresql://th_test_user:pw@db-test.internal:5432/th_test_ci_123",
        "TH_TEST_DATABASE_HOST":"db-test.internal",
        "TH_TEST_DATABASE_NAME":"th_test_ci_123",
        "TH_TEST_DATABASE_USER":"th_test_user",
        "TH_TEST_CREDENTIALS_JSON":"{}",
        "TH_TEST_OPERATOR_JSON":"{}",
    }


def test_missing_config_skips_unless_integration_gate_is_required():
    assert require_integration_config({}) is None
    with pytest.raises(TestConfigurationError):
        require_integration_config({"TH_REQUIRE_POSTGRES_TESTS":"1"})


@pytest.mark.parametrize("changes",[
    {"TH_TEST_DATABASE_URL":"not-a-url"},
    {"TH_TEST_DATABASE_NAME":"prod-db"},
    {"TH_TEST_DATABASE_USER":"th_api"},
    {"TH_TEST_DATABASE_HOST":"other.internal"},
    {"TH_TEST_DATABASE_URL":"postgresql://th_test_user:pw@db-test.internal:5432/th_test_ci_123","TH_RUNTIME_DATABASE_URL":"postgresql://th_test_user:pw@db-test.internal:5432/th_test_ci_123"},
])
def test_rejects_unsafe_or_mismatched_configuration(changes):
    env=base_env();env.update(changes)
    with pytest.raises(TestConfigurationError):
        validate_test_database_config(env)


def test_accepts_explicitly_declared_test_database_identity():
    config=validate_test_database_config(base_env())
    assert (config["host"],config["name"],config["user"])==("db-test.internal","th_test_ci_123","th_test_user")


def test_url_and_test_credentials_are_not_represented():
    config=validate_test_database_config(base_env())
    assert "pw" not in repr(config)
    assert "db-test.internal" not in repr(config)
