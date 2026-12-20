"""Refuse a document upload that is too large before its body is read.

Only POST and PUT on /knowledge/documents are limited (other uploads, such as the extension's audio, are left alone).
The limit is on the Content-Length header: a request without one (chunked) is refused with 411, one over the limit with 413.
"""
import re

from starlette.responses import JSONResponse

MAX_DOCUMENT_REQUEST_BYTES = 6 * 1024 * 1024   # the 5 MB file plus the form around it
_DOCUMENT_PATH = re.compile(r"/knowledge/documents(/[^/]+)?/?")


class DocumentBodyLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] in ("POST", "PUT") and _DOCUMENT_PATH.fullmatch(scope["path"]):
            lengths = [v for k, v in scope["headers"] if k == b"content-length"]
            if not lengths or not lengths[0].isdigit():
                refusal = JSONResponse({"detail": "The request must say how large it is (Content-Length)."}, status_code=411)
            elif int(lengths[0]) > MAX_DOCUMENT_REQUEST_BYTES:
                refusal = JSONResponse({"detail": "The upload is too large. The limit is 5 MB."}, status_code=413)
            else:
                refusal = None
            if refusal:
                await refusal(scope, receive, send)
                return
        await self.app(scope, receive, send)
