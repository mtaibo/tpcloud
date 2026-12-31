"""A cap on the size of a request's body, for routes that read it whole (a JSON model, a form)
before any check: past the limit it's refused with 413, whether it says its length or comes in
chunks, so nobody can fill the service's memory with one request. The same file is in each service."""

from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse


class _TooBig(HTTPException):
    """An HTTPException, so a framework reading the body (FastAPI turns other errors there into a
    400) answers it as it is: 413."""

    def __init__(self):
        super().__init__(413, "Too big")


class BodyLimit:
    def __init__(self, app, limit: int, applies=lambda scope: True):
        self.app = app
        self.limit = limit
        self.applies = applies

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS") or not self.applies(scope):
            return await self.app(scope, receive, send)
        length = dict(scope.get("headers") or []).get(b"content-length", b"")
        if length.isdigit() and int(length) > self.limit:
            return await JSONResponse({"detail": "Too big"}, status_code=413)(scope, receive, send)
        seen = 0
        started = False

        async def counted():
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > self.limit:
                    raise _TooBig()
            return message

        async def watched(message):
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, counted, watched)
        except _TooBig:
            if not started:
                await JSONResponse({"detail": "Too big"}, status_code=413)(scope, receive, send)
