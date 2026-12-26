"""Independent lab session store; no SOC integration."""
import hashlib
import hmac
import os
import secrets
import sqlite3
import time

FIELDS = {"sandbox_id", "application_id", "source_id", "run_id", "scenario_id", "revision"}

class Store:
    def __init__(self, path, scope, password, ttl=300):
        if set(scope) != FIELDS or any(not isinstance(v, str) or not v for v in scope.values()):
            raise ValueError("invalid scope")
        self.scope = scope
        self.ttl = ttl
        self.db = sqlite3.connect(path, check_same_thread=False)
        os.chmod(path, 0o600)
        import json
        binding = json.dumps(scope, sort_keys=True)
        self.db.execute("CREATE TABLE IF NOT EXISTS configuration (id INTEGER PRIMARY KEY CHECK(id=1), scope TEXT)")
        current = self.db.execute("SELECT scope FROM configuration WHERE id=1").fetchone()
        if current and current[0] != binding:
            raise ValueError("persistent scope mismatch")
        self.db.execute("INSERT OR IGNORE INTO configuration VALUES (1,?)", (binding,))
        self.db.execute("CREATE TABLE IF NOT EXISTS identity (id INTEGER PRIMARY KEY CHECK(id=1), salt BLOB, digest BLOB)")
        self.db.execute("CREATE TABLE IF NOT EXISTS sessions (ref TEXT PRIMARY KEY, digest TEXT UNIQUE, scope TEXT, expires REAL, revoked INTEGER DEFAULT 0)")
        self.db.execute("CREATE TABLE IF NOT EXISTS attempts (at REAL)")
        if not self.db.execute("SELECT 1 FROM identity").fetchone():
            salt = secrets.token_bytes(16)
            digest = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)
            self.db.execute("INSERT INTO identity VALUES (1,?,?)", (salt, digest))
        self.db.commit()

    def binding(self, scope):
        import json
        if scope != self.scope:
            raise LookupError("not found")
        return json.dumps(scope, sort_keys=True)

    def login(self, username, password, scope):
        binding = self.binding(scope)
        now = time.time()
        self.db.execute("DELETE FROM attempts WHERE at < ?", (now-60,))
        count = self.db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0]
        if count >= 5:
            raise PermissionError("rate limited")
        self.db.execute("INSERT INTO attempts VALUES (?)", (now,))
        self.db.commit()
        salt, expected = self.db.execute("SELECT salt,digest FROM identity WHERE id=1").fetchone()
        actual = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)
        if username != "demo-user" or not hmac.compare_digest(expected, actual):
            raise PermissionError("unauthorized")
        token, ref = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
        self.db.execute("INSERT INTO sessions VALUES (?,?,?,?,0)", (ref, hashlib.sha256(token.encode()).hexdigest(), binding, now+self.ttl))
        self.db.commit()
        return {"token": token, "session_ref": ref, "expires_in": self.ttl}

    def resource(self, token):
        row = self.db.execute("SELECT expires,revoked FROM sessions WHERE digest=?", (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
        if not row or row[1] or row[0] <= time.time():
            raise PermissionError("unauthorized")
        return {"subject": "demo-user", "scope": self.scope}

    def control(self, ref, scope, revoke=False):
        binding = self.binding(scope)
        # A single transaction serializes competing revocations. A crash before
        # commit rolls back; after commit every retry observes the same state.
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute("SELECT expires,revoked FROM sessions WHERE ref=? AND scope=?", (ref,binding)).fetchone()
            if not row:
                raise LookupError("not found")
            if revoke:
                self.db.execute("UPDATE sessions SET revoked=1 WHERE ref=? AND scope=?", (ref,binding))
        return {"session_ref": ref, "state": "revoked" if revoke or row[1] else ("expired" if row[0] <= time.time() else "active")}
