"""Loopback-only mock webhook receiver for local delivery testing."""

import argparse
import json
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock
from typing import Any


class MockReceiverServer(ThreadingHTTPServer):
    """HTTP server that keeps received requests in memory for inspection."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        address: tuple[str, int],
        response_status: int = HTTPStatus.OK,
        delay_seconds: float = 0.0,
        retry_after: str | None = None,
    ) -> None:
        super().__init__(address, MockReceiverHandler)
        self.response_status = response_status
        self.delay_seconds = delay_seconds
        self.retry_after = retry_after
        self.requests: list[dict[str, Any]] = []
        self.requests_lock = Lock()


class MockReceiverHandler(BaseHTTPRequestHandler):
    """Capture POST request details and optionally provide an inspection endpoint."""

    server: MockReceiverServer

    def do_GET(self) -> None:
        if self.path != "/requests":
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        with self.server.requests_lock:
            payload = json.dumps(self.server.requests, ensure_ascii=False).encode("utf-8")
        self._write_response(HTTPStatus.OK, payload, "application/json")

    def do_POST(self) -> None:
        try:
            content_length = int(self.headers.get("Content-Length", "0"))
            if content_length <= 0 or content_length > 1_048_576:
                self.send_error(HTTPStatus.BAD_REQUEST, "Request body size is invalid")
                return
            raw_body = self.rfile.read(content_length)
            json_body = json.loads(raw_body)
        except (ValueError, json.JSONDecodeError):
            self.send_error(HTTPStatus.BAD_REQUEST, "Request body must be valid JSON")
            return

        received = {
            "method": self.command,
            "path": self.path,
            "headers": dict(self.headers.items()),
            "body": json_body,
        }
        with self.server.requests_lock:
            self.server.requests.append(received)
        if self.server.delay_seconds:
            time.sleep(self.server.delay_seconds)
        response_body = json.dumps({"received": True}).encode("utf-8")
        try:
            self._write_response(
                self.server.response_status,
                response_body,
                "application/json",
                headers={"Retry-After": self.server.retry_after}
                if self.server.retry_after
                else None,
            )
        except (BrokenPipeError, ConnectionResetError):
            # A caller that intentionally tests a timeout may disconnect before the response.
            return

    def _write_response(
        self,
        status_code: int,
        body: bytes,
        content_type: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status_code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        """Avoid writing received request paths or payload details to stdout."""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9000)
    parser.add_argument("--status-code", type=int, default=200)
    parser.add_argument("--delay-seconds", type=float, default=0.0)
    parser.add_argument("--retry-after", default=None)
    args = parser.parse_args()
    if not 100 <= args.status_code <= 599:
        parser.error("--status-code must be between 100 and 599")
    if args.delay_seconds < 0:
        parser.error("--delay-seconds must not be negative")
    return args


def main() -> None:
    args = parse_args()
    # The standalone default is loopback. Compose opts into 0.0.0.0 within its dev profile.
    server = MockReceiverServer(
        (args.host, args.port),
        response_status=args.status_code,
        delay_seconds=args.delay_seconds,
        retry_after=args.retry_after,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
