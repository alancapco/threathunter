"""S0 only: loopback health probe, no identity or management API."""
from http.server import BaseHTTPRequestHandler, HTTPServer

class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/health":
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"status":"ok","stage":"S0"}')

    def log_message(self, *args):
        pass

HTTPServer(("127.0.0.1", 8090), Health).serve_forever()
