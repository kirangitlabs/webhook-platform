"""Standalone mock receiver HTTP behavior tests."""

from threading import Thread

import httpx
import pytest
from tools.mock_receiver import MockReceiverServer


def _start_receiver(status_code: int = 200, delay_seconds: float = 0.0):
    server = MockReceiverServer(
        ("127.0.0.1", 0),
        response_status=status_code,
        delay_seconds=delay_seconds,
    )
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    return server, thread, f"http://{host}:{port}"


def _stop_receiver(server: MockReceiverServer, thread: Thread) -> None:
    server.shutdown()
    server.server_close()
    thread.join(timeout=1)


@pytest.mark.parametrize("status_code", [200, 503])
def test_receiver_captures_json_headers_and_returns_configured_status(status_code: int) -> None:
    server, thread, address = _start_receiver(status_code=status_code)
    try:
        response = httpx.post(
            f"{address}/webhook",
            json={"event": "test", "id": 3},
            headers={"X-Test-Header": "captured"},
        )
        assert response.status_code == status_code
        capture_response = httpx.get(f"{address}/requests", timeout=1)
        assert capture_response.status_code == 200
        requests = capture_response.json()
    finally:
        _stop_receiver(server, thread)

    assert len(requests) == 1
    assert requests[0]["method"] == "POST"
    assert requests[0]["path"] == "/webhook"
    assert requests[0]["headers"]["X-Test-Header"] == "captured"
    assert requests[0]["headers"]["Content-Type"] == "application/json"
    assert requests[0]["body"] == {"event": "test", "id": 3}


def test_receiver_delay_can_trigger_client_timeout() -> None:
    server, thread, address = _start_receiver(delay_seconds=0.2)
    try:
        with pytest.raises(httpx.ReadTimeout):
            httpx.post(f"{address}/webhook", json={"event": "slow"}, timeout=0.02)
    finally:
        _stop_receiver(server, thread)
