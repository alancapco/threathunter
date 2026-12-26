import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
from app.config import Settings


def base(**overrides):
    values = {
        'database_url': 'postgresql://th_api@runtime/soc',
        'worker_database_url': 'postgresql://th_worker@runtime/soc',
        'credentials': {},
        'operator': {},
    }
    values.update(overrides)
    return values


def test_p2_defaults_to_disabled():
    assert Settings(**base()).p2_isolate_enabled is False


@pytest.mark.parametrize('extra', [
    {},
    {'action_auth_database_url': 'postgresql://th_auth@isolated/soc'},
    {'action_database_url': 'postgresql://th_action_api@isolated/soc'},
])
def test_enabled_p2_requires_both_dedicated_urls(extra):
    with pytest.raises(ValueError, match='requires dedicated'):
        Settings(**base(p2_isolate_enabled=True, **extra))


def test_enabled_p2_rejects_runtime_url_fallback():
    with pytest.raises(ValueError, match='must not reuse'):
        Settings(**base(p2_isolate_enabled=True, action_auth_database_url='postgresql://th_auth@isolated/soc', action_database_url='postgresql://th_api@runtime/soc'))


def test_enabled_p2_rejects_wrong_dedicated_roles():
    with pytest.raises(ValueError, match='must use th_auth and th_action_api'):
        Settings(**base(p2_isolate_enabled=True, action_auth_database_url='postgresql://th_api@isolated/soc', action_database_url='postgresql://th_action_api@isolated/soc'))


@pytest.mark.parametrize('action_auth_url,action_url', [
    ('postgresql://th_auth:other@LOCALHOST/soc?sslmode=require', 'postgresql://th_action_api:secret@isolated/soc'),
    ('postgresql://th_auth@isolated/soc', 'postgresql://th_action_api:other@127.0.0.1:5432/soc#fragment'),
])
def test_enabled_p2_rejects_runtime_target_url_variants(action_auth_url, action_url):
    with pytest.raises(ValueError, match='must not reuse'):
        Settings(**base(
            database_url='postgresql://th_api:runtime@127.0.0.1:5432/soc?application_name=api',
            p2_isolate_enabled=True,
            action_auth_database_url=action_auth_url,
            action_database_url=action_url,
        ))


@pytest.mark.parametrize('runtime_url,action_auth_url,action_url', [
    ('postgres://th_api@runtime/soc', 'postgresql://th_auth@runtime/soc', 'postgresql://th_action_api@isolated/soc'),
    ('postgresql://th_api@runtime/soc', 'postgresql://th_auth@runtime/%73oc', 'postgresql://th_action_api@isolated/soc'),
])
def test_enabled_p2_rejects_runtime_scheme_and_encoded_path_equivalence(runtime_url, action_auth_url, action_url):
    with pytest.raises(ValueError, match='must not reuse'):
        Settings(**base(
            database_url=runtime_url,
            p2_isolate_enabled=True,
            action_auth_database_url=action_auth_url,
            action_database_url=action_url,
        ))


def test_enabled_p2_accepts_two_distinct_urls():
    settings = Settings(**base(p2_isolate_enabled=True, action_auth_database_url='postgresql://th_auth@isolated/soc', action_database_url='postgresql://th_action_api@isolated/soc'))
    assert settings.p2_isolate_enabled
