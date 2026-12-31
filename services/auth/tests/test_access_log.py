import logging

from main import app  # noqa: F401  (installs the filter, as uvicorn's import of the app does)


def _line(path: str) -> str:
    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                               ("127.0.0.1:5000", "GET", path, "1.1", 200), None)
    for f in logging.getLogger("uvicorn.access").filters:
        f.filter(record)
    return record.getMessage()


def test_the_access_log_keeps_no_token():
    secret = "Zk3pQ9vX7aLmN2bR5tY8uWcE1dF4gH6j"
    for path in (f"/api/files/thumbnail?path=a.jpg&ht=home_{secret}", f"/api/share/{secret}", f"/api/share/{secret}/download",
                 f"/files/t/{secret}", f"/cal/{secret}.ics", f"/escrow/d/{secret}", f"/b/{secret}", f"/api/open/{secret}/x.pdf",
                 f"/auth/passkey/validate?access_token={secret}", f"/anything/{secret}/more"):
        line = _line(path)
        assert secret not in line and "?" not in line, line
    assert _line("/api/notes/projects/tpcloud") .endswith('"GET /api/notes/projects/tpcloud HTTP/1.1" 200')
