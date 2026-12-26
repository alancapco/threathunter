import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
from app.auth import action_feature_enabled, authenticate_action


class Cursor:
    def __init__(self, rows):
        self.rows = list(rows)
    def fetchone(self):
        return self.rows.pop(0) if self.rows else None


class Connection:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []
    def execute(self, sql, params):
        self.calls.append((sql, params))
        return Cursor(self.rows)


class Database:
    def __init__(self, rows):
        self.rows = rows
    def connect(self):
        db = self
        class Context:
            def __enter__(self):
                self.connection = Connection(db.rows)
                return self.connection
            def __exit__(self, *args):
                return False
        return Context()


def request(settings, cookie=None, rows=None):
    return SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(
            settings=settings,
            action_auth_database=object() if action_feature_enabled(settings) else None,
            action_database=Database(rows or []),
        )),
        cookies={} if cookie is None else {'th_action_session': cookie},
        method='GET',
        headers={},
    )


def enabled_settings():
    return SimpleNamespace(
        p2_isolate_enabled=True,
        action_auth_database_url='postgresql://th_auth@isolated/action',
        action_database_url='postgresql://th_p2_verifier@isolated/action',
    )


def test_action_feature_is_fail_closed_when_any_dedicated_setting_is_missing():
    assert not action_feature_enabled(SimpleNamespace())
    assert not action_feature_enabled(SimpleNamespace(p2_isolate_enabled=True, action_auth_database_url='x'))
    assert not action_feature_enabled(SimpleNamespace(p2_isolate_enabled=True, action_database_url='x'))


def test_legacy_operator_cookie_cannot_be_an_action_identity():
    with pytest.raises(PermissionError, match='UNAUTHENTICATED'):
        authenticate_action(request(enabled_settings(), cookie=None))


def test_disabled_or_expired_action_session_is_rejected():
    with pytest.raises(PermissionError, match='UNAUTHENTICATED'):
        authenticate_action(request(enabled_settings(), cookie='opaque', rows=[]))


def test_action_identity_is_only_derived_from_server_side_session_row():
    row = {
        'session_hash': 'a' * 64,
        'identity_id': '11111111-1111-1111-1111-111111111111',
        'role': 'requester',
        'source_scope': ['sandbox-app'],
    }
    identity = authenticate_action(request(enabled_settings(), cookie='opaque', rows=[row]))
    assert identity['identity_id'] == row['identity_id']
    assert identity['role'] == 'requester'
    assert identity['sources'] == ['sandbox-app']
    assert 'actor_uuid' not in identity
