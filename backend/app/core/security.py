from urllib.parse import urlsplit

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from app.core.exceptions import _error_response


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, production: bool = False) -> None:
        super().__init__(app)
        self.production = production

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
        )
        if self.production:
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response


class AllowedHostMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, allowed_hosts: list[str]) -> None:
        super().__init__(app)
        self.allowed_hosts = tuple(host.lower().rstrip(".") for host in allowed_hosts)

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        host_header = request.headers.get("host", "")
        try:
            parsed_host = urlsplit(f"//{host_header}")
            hostname = parsed_host.hostname
            _port = parsed_host.port
            valid_host = bool(
                hostname
                and not parsed_host.username
                and not parsed_host.password
                and not parsed_host.path
                and not parsed_host.query
                and not parsed_host.fragment
            )
        except ValueError:
            valid_host = False
            hostname = None

        normalized_host = hostname.lower().rstrip(".") if valid_host and hostname else ""
        if not any(self._matches(normalized_host, allowed) for allowed in self.allowed_hosts):
            return _error_response(request, 400, "invalid_host", "Host header is not allowed.")
        return await call_next(request)

    @staticmethod
    def _matches(hostname: str, pattern: str) -> bool:
        if pattern == "*":
            return True
        if pattern.startswith("*."):
            return hostname.endswith(pattern[1:]) and hostname != pattern[2:]
        return hostname == pattern


class RequestSizeLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, max_body_bytes: int) -> None:
        super().__init__(app)
        self.max_body_bytes = max_body_bytes

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        content_length = request.headers.get("content-length")
        if content_length is not None:
            if not content_length.isascii() or not content_length.isdigit():
                return _error_response(
                    request, 400, "invalid_content_length", "Invalid Content-Length header."
                )
            if int(content_length) > self.max_body_bytes:
                return _error_response(
                    request, 413, "request_too_large", "Request body exceeds the configured limit."
                )

        bytes_received = 0
        exceeded_limit = False
        original_receive = request._receive

        async def receive_with_limit():
            nonlocal bytes_received, exceeded_limit
            message = await original_receive()
            if message["type"] == "http.request":
                bytes_received += len(message.get("body", b""))
                if bytes_received > self.max_body_bytes:
                    exceeded_limit = True
                    return {"type": "http.request", "body": b"", "more_body": False}
            return message

        request._receive = receive_with_limit
        response = await call_next(request)
        if exceeded_limit:
            return _error_response(
                request, 413, "request_too_large", "Request body exceeds the configured limit."
            )
        return response
