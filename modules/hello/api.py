"""Hello's API: says who's asking (the gateway's headers) and, for admins, lists TPCloud's accounts
with the module's own key. Only the standard library, on the runtime's Python."""

import json
import os
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ["TPCLOUD_PORT"])
DATA = os.environ["TPCLOUD_DATA"]


def accounts() -> list:
    req = urllib.request.Request(
        os.environ["TPCLOUD_AUTH_URL"] + "/auth/modules/users",
        headers={"X-TPCloud-Module-Key": os.environ["TPCLOUD_MODULE_KEY"]},
    )
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.load(r)["users"]


class Handler(BaseHTTPRequestHandler):
    def send(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/api/whoami":
            setup = None
            try:
                with open(os.path.join(DATA, "setup.json")) as f:
                    setup = json.load(f)
            except OSError:
                pass
            self.send(200, {
                "greeting": os.environ.get("HELLO_GREETING", "Hello"),
                "user": self.headers.get("X-TPCloud-User"),
                "user_id": self.headers.get("X-TPCloud-User-Id"),
                "admin": self.headers.get("X-TPCloud-Admin") == "1",
                "storage": os.environ.get("TPCLOUD_STORAGE_FILES"),
                "setup": setup,
            })
        elif self.path == "/api/admin/accounts":
            self.send(200, {"accounts": [{"email": u["email"], "admin": u["is_admin"]} for u in accounts()]})
        else:
            self.send(404, {"detail": "Not found"})

    def log_message(self, fmt, *args):
        print(fmt % args, flush=True)


if __name__ == "__main__":
    print(f"hello listening on 127.0.0.1:{PORT}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
