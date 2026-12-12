"""Stands in for TPCloud's auth service when working on the Brain panel locally: everyone who
asks is the seeded owner (dev/seed.py). Never run it anywhere but your own computer."""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer

USER = {"email": "miguel@example.com", "display_name": "Miguel Taibo", "lang": "es", "admin": True}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps(USER if self.path.startswith("/auth/passkey/me") else {}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_POST = do_GET

    def log_message(self, *args):
        pass


HTTPServer(("127.0.0.1", 8000), Handler).serve_forever()
