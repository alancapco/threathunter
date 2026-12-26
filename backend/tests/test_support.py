"""Shared explicit test-only application configuration; never loads runtime files."""
from __future__ import annotations
import json, os
import pytest
from app.config import Settings
from postgres_test_config import TestConfigurationError, require_integration_config


def test_settings() -> Settings:
    try:
        target = require_integration_config()
    except TestConfigurationError as exc:
        pytest.fail(f"Unsafe PostgreSQL integration-test configuration: {exc}", pytrace=False)
    if target is None:
        pytest.skip("PostgreSQL integration tests require TH_TEST_DATABASE_URL")
    try:
        credentials = json.loads(os.environ["TH_TEST_CREDENTIALS_JSON"])
        operator = json.loads(os.environ["TH_TEST_OPERATOR_JSON"])
    except (KeyError, json.JSONDecodeError) as exc:
        pytest.fail(f"Explicit test credentials are required: {type(exc).__name__}", pytrace=False)
    if not isinstance(credentials, dict) or not credentials or not isinstance(operator, dict) or not operator:
        pytest.fail("Explicit test credentials/operator configuration is invalid", pytrace=False)
    bridge_token = os.environ.get("TH_TEST_BRIDGE_TOKEN", "")
    return Settings(database_url=target["url"], worker_database_url=target["url"], credentials=credentials,
                    operator=operator, bridge_token=bridge_token, config_path="<explicit-test-environment>")
