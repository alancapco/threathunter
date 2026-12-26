import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parents[1]))
from fastapi.testclient import TestClient
from app import main as main_module
from app.auth import digest


class Cursor:
    def __init__(self, rows):
        self.rows = rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class Connection:
    def __init__(self, state):
        self.state = state

    def execute(self, sql, params=()):
        if 'soc.login_attempts' in sql and 'SELECT count' in sql:
            return Cursor([{'n': 0}])
        if 'FROM soc.sessions' in sql:
            return Cursor([{
                'caller': 'local-operator',
                'role': 'operator',
                'sources': ['sandbox-app'],
                'csrf_hash': self.state['csrf_hash'],
            }])
        return Cursor([])


class FakeDatabase:
    def __init__(self, url, state):
        self.url = url
        self.state = state

    @contextmanager
    def connect(self):
        yield Connection(self.state)


def client_with_fake_database(monkeypatch):
    state = {'csrf_hash': ''}
    monkeypatch.setattr(main_module, 'Database', lambda url: FakeDatabase(url, state))
    settings = SimpleNamespace(
        database_url='postgresql://fake@never-connected/soc',
        worker_database_url='postgresql://fake@never-connected/soc',
        credentials={},
        operator={'username': 'operator', 'password': 'correct horse', 'sources': ['sandbox-app']},
        bridge_token='',
        case_base_url='',
        p2_isolate_enabled=False,
        action_auth_database_url='',
        action_database_url='',
    )
    return TestClient(main_module.create_app(settings)), state


def test_login_sets_readable_csrf_companion_cookie_and_keeps_session_httponly(monkeypatch):
    client, _ = client_with_fake_database(monkeypatch)
    response = client.post('/api/v1/auth/login', json={'username': 'operator', 'password': 'correct horse'})
    assert response.status_code == 200
    csrf = response.json()['data']['csrf_token']
    cookies = response.cookies
    assert 'th_session' in cookies and 'th_csrf' in cookies
    assert cookies['th_session'] != csrf
    assert cookies['th_csrf'] == csrf

    headers = response.headers.get_list('set-cookie')
    session_header = next(h for h in headers if h.startswith('th_session='))
    csrf_header = next(h for h in headers if h.startswith('th_csrf='))
    assert 'HttpOnly' in session_header
    assert 'SameSite=strict' in session_header
    assert 'Max-Age=28800' in session_header
    assert 'HttpOnly' not in csrf_header
    assert 'SameSite=strict' in csrf_header
    assert 'Max-Age=28800' in csrf_header


def test_logout_clears_both_session_and_csrf_cookies(monkeypatch):
    client, state = client_with_fake_database(monkeypatch)
    login = client.post('/api/v1/auth/login', json={'username': 'operator', 'password': 'correct horse'})
    csrf = login.json()['data']['csrf_token']
    state['csrf_hash'] = digest(csrf)
    client.cookies.set('th_session', login.cookies['th_session'])
    client.cookies.set('th_csrf', csrf)

    logout = client.post('/api/v1/auth/logout', headers={'x-csrf-token': csrf})
    assert logout.status_code == 200
    cleared = logout.headers.get_list('set-cookie')
    assert any(h.startswith('th_session=') and 'Max-Age=0' in h for h in cleared)
    assert any(h.startswith('th_csrf=') and 'Max-Age=0' in h for h in cleared)
