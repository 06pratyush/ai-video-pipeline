"""Who may talk to the engine: the app, and nothing else running in a browser.

The engine listens on this computer only, but every website the user visits runs on this
computer too. CORS alone does not stop one: it hides the *answer* to a request, while a
plain POST or a WebSocket still goes through. So a foreign origin is refused outright.
"""
import re

from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse
from starlette.websockets import WebSocketClose

# The dev server and the API docs page. The packaged app is a file:// page, which Electron
# sends with no Origin on requests and with "file://" on sockets; a browser sends neither
# for a website ("null" is what a sandboxed frame gets, so that one stays out).
LOOPBACK = r"https?://(localhost|127\.0\.0\.1)(:\d+)?"


class OriginGuard:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            origin = Headers(scope=scope).get("origin")
            if origin and origin != "file://" and not re.fullmatch(LOOPBACK, origin):
                refuse = (WebSocketClose(code=1008) if scope["type"] == "websocket"
                          else PlainTextResponse("Origin not allowed", status_code=403))
                return await refuse(scope, receive, send)
        await self.app(scope, receive, send)
