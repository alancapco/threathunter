"""S1 opt-in TLS server. Never started by the S0 entrypoint."""
import json
import os
import ssl
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from session_store import Store

def role(cert):
    # Exact CA-issued identity; no CN fallback or caller-supplied identity.
    names = [v for k, v in cert.get("subjectAltName", ()) if k == "URI"]
    if names == ["urn:threathunter:lab:test-driver"]:
        return "driver"
    if names == ["urn:threathunter:lab:executor"]:
        return "executor"
    return None

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, value):
        data = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def dispatch(self):
        identity = role(self.connection.getpeercert())
        allowed = {
            ("POST", "/v1/login"): "driver",
            ("GET", "/v1/test-resource"): "driver",
            ("POST", "/v1/control/session-status"): "executor",
            ("POST", "/v1/control/session-revoke"): "executor",
        }
        required = allowed.get((self.command, self.path))
        if required is None:
            return self.reply(404, {"error": "not found"})
        if identity != required:
            return self.reply(403, {"error": "forbidden"})
        try:
            if self.command == "GET":
                auth = self.headers.get("Authorization", "")
                if not auth.startswith("Bearer ") or len(auth) > 256:
                    raise PermissionError()
                return self.reply(200, self.server.store.resource(auth[7:]))
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4096:
                raise ValueError()
            body = json.loads(self.rfile.read(length))
            expected = {"username", "password", "scope"} if self.path == "/v1/login" else {"session_ref", "scope"}
            if not isinstance(body, dict) or set(body) != expected:
                raise ValueError()
            if not isinstance(body["scope"], dict):
                raise ValueError()
            if self.path == "/v1/login":
                if any(not isinstance(body[k], str) or len(body[k]) > 256 for k in ("username", "password")):
                    raise ValueError()
                value = self.server.store.login(body["username"], body["password"], body["scope"])
            else:
                if not isinstance(body["session_ref"], str) or not 1 <= len(body["session_ref"]) <= 128:
                    raise ValueError()
                value = self.server.store.control(body["session_ref"], body["scope"], self.path.endswith("session-revoke"))
            return self.reply(200, value)
        except LookupError:
            return self.reply(404, {"error": "not found"})
        except PermissionError:
            return self.reply(401, {"error": "unauthorized"})
        except (ValueError, TypeError, KeyError):
            return self.reply(400, {"error": "invalid request"})

    do_GET = dispatch
    do_POST = dispatch

def main():
    os.umask(0o077)
    secrets_dir = Path("/run/lab-secrets")
    # Missing secrets fail closed before opening any socket.
    scope = json.loads((secrets_dir / "scope.json").read_text())
    password = (secrets_dir / "demo-password").read_text().strip()
    if len(password) < 24:
        raise ValueError("invalid credential")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.verify_mode = ssl.CERT_REQUIRED
    context.load_cert_chain(secrets_dir / "server.crt", secrets_dir / "server.key")
    context.load_verify_locations(secrets_dir / "ca.crt")
    store = Store("/state/lab.sqlite", scope, password)
    server = HTTPServer(("0.0.0.0", 8443), Handler)
    server.store = store
    server.socket = context.wrap_socket(server.socket, server_side=True)
    server.serve_forever()

if __name__ == "__main__":
    main()
