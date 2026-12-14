"""SSRF validation, transport pinning, and redirect tests."""

import ipaddress
import socket
import ssl
import threading
from datetime import UTC, datetime, timedelta

import httpcore
import httpx
import pytest
from app.services import ssrf


@pytest.mark.parametrize(
    "address",
    [
        "0.0.0.0",
        "10.0.0.1",
        "127.0.0.1",
        "169.254.1.1",
        "192.168.1.1",
        "224.0.0.1",
        "240.0.0.1",
        "255.255.255.255",
        "::",
        "::1",
        "fc00::1",
        "fe80::1",
        "ff02::1",
        "2001:db8::1",
    ],
)
def test_non_public_ipv4_and_ipv6_literals_rejected(address: str) -> None:
    url_host = f"[{address}]" if ":" in address else address
    with pytest.raises(ssrf.UnsafeDestination):
        ssrf.validate_destination(f"https://{url_host}/hook")


@pytest.mark.parametrize("address", ["8.8.8.8", "1.1.1.1", "2606:4700:4700::1111"])
def test_public_ip_literals_are_allowed(address: str) -> None:
    url_host = f"[{address}]" if ":" in address else address
    assert ssrf.validate_destination(f"https://{url_host}/hook")


def _record(address: str, family: int = socket.AF_INET):
    return (family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, 443))


def test_hostname_resolution_checks_ipv4_and_ipv6_answers(monkeypatch) -> None:
    answers = [_record("8.8.8.8"), _record("2606:4700:4700::1111", socket.AF_INET6)]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_args, **_kwargs: answers)
    resolved = ssrf.resolve_public_addresses("hooks.example", 443)
    assert resolved == (
        ipaddress.ip_address("8.8.8.8"),
        ipaddress.ip_address("2606:4700:4700::1111"),
    )


def test_mixed_public_and_private_dns_answers_are_rejected(monkeypatch) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [_record("8.8.8.8"), _record("10.0.0.2")],
    )
    with pytest.raises(ssrf.UnsafeDestination):
        ssrf.validate_destination("https://hooks.example/hook")


@pytest.mark.parametrize("records", [[], None])
def test_empty_dns_results_are_rejected(monkeypatch, records) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_args, **_kwargs: records or [])
    with pytest.raises(ssrf.UnsafeDestination):
        ssrf.resolve_public_addresses("hooks.example", 443)


def test_dns_resolution_obeys_request_deadline(monkeypatch) -> None:
    released = threading.Event()

    def slow_resolver(*_args, **_kwargs):
        released.wait(timeout=1)
        return [_record("8.8.8.8")]

    monkeypatch.setattr(socket, "getaddrinfo", slow_resolver)
    try:
        with pytest.raises(httpx.TimeoutException):
            ssrf.resolve_public_addresses(
                "hooks.example", 443, deadline=ssrf.time.monotonic() + 0.05
            )
    finally:
        released.set()


@pytest.mark.parametrize(
    "error", [socket.gaierror("lookup failed"), RuntimeError("resolver failed")]
)
def test_resolver_errors_are_rejected(monkeypatch, error) -> None:
    def fail(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(socket, "getaddrinfo", fail)
    with pytest.raises(ssrf.UnsafeDestination):
        ssrf.validate_destination("https://hooks.example/hook")


@pytest.mark.parametrize(
    "url",
    [
        "https://[bad-ip]/hook",
        "https://hooks.example:99999/hook",
        "file:///etc/passwd",
        "https:///missing-host",
    ],
)
def test_malformed_or_unsupported_urls_are_rejected(url: str) -> None:
    with pytest.raises(ssrf.UnsafeDestination):
        ssrf.validate_destination(url)


def test_dns_change_to_private_between_preflight_and_connect_is_rejected(monkeypatch) -> None:
    answers = iter([[_record("8.8.8.8")], [_record("127.0.0.1")]])
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_args, **_kwargs: next(answers))
    connected = []
    monkeypatch.setattr(
        httpcore.SyncBackend,
        "connect_tcp",
        lambda _self, host, port, *_args, **_kwargs: connected.append((host, port)),
    )

    ssrf.validate_destination("https://hooks.example/hook")
    with pytest.raises(ssrf.UnsafeDestination):
        ssrf._PinnedBackend().connect_tcp("hooks.example", 443)
    assert connected == []


@pytest.mark.parametrize(
    "transport", [object(), httpx.MockTransport(lambda _request: httpx.Response(200))]
)
def test_unsupported_transport_fails_closed(transport) -> None:
    class Client:
        def __init__(self):
            self._transport = transport

    with pytest.raises(ssrf.PinningUnavailable):
        ssrf.pin_httpx_client(Client())


def test_missing_connection_pool_hook_fails_closed(monkeypatch) -> None:
    client = httpx.Client(transport=httpx.HTTPTransport())
    original_pool = client._transport._pool
    try:
        monkeypatch.setattr(client._transport, "_pool", None)
        with pytest.raises(ssrf.PinningUnavailable):
            ssrf.pin_httpx_client(client)
    finally:
        monkeypatch.setattr(client._transport, "_pool", original_pool)
        client.close()


class _FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def build_request(self, method, url, **kwargs):
        request = httpx.Request(
            method,
            url,
            content=kwargs.get("content"),
            headers=kwargs.get("headers"),
        )
        request.extensions["timeout"] = kwargs.get("timeout")
        return request

    def send(self, request, **_kwargs):
        self.requests.append(request)
        return self.responses.pop(0)


class _TrackingResponse(httpx.Response):
    def __init__(self, status_code, headers=None):
        self.close_calls = 0
        super().__init__(status_code, headers=headers, content=b"")
        self.close_calls = 0

    def close(self):
        self.close_calls += 1
        super().close()


def test_public_relative_redirect_is_followed_and_closed(monkeypatch) -> None:
    monkeypatch.setattr(
        ssrf, "validate_destination", lambda _url, **_kwargs: ("hooks.example", 443)
    )
    first = _TrackingResponse(302, {"location": "/next"})
    final = _TrackingResponse(200)
    client = _FakeClient([first, final])

    response = ssrf.post_with_safe_redirects(
        client,
        "https://hooks.example/start",
        content=b"payload",
        headers={"X-Test": "yes"},
    )

    assert response is final
    assert [request.url.path for request in client.requests] == ["/start", "/next"]
    assert [request.method for request in client.requests] == ["POST", "GET"]
    assert first.close_calls == 1


@pytest.mark.parametrize(
    ("status", "next_method"),
    [(301, "GET"), (302, "GET"), (303, "GET"), (307, "POST"), (308, "POST")],
)
def test_supported_redirect_codes_preserve_expected_method(
    monkeypatch, status: int, next_method: str
) -> None:
    monkeypatch.setattr(
        ssrf, "validate_destination", lambda _url, **_kwargs: ("hooks.example", 443)
    )
    client = _FakeClient(
        [
            _TrackingResponse(status, {"location": "https://hooks.example/end"}),
            _TrackingResponse(200),
        ]
    )

    ssrf.post_with_safe_redirects(
        client, "https://hooks.example/start", content=b"body", headers={}
    )

    assert [request.method for request in client.requests] == ["POST", next_method]


def test_redirect_chain_limit_is_enforced_and_final_response_closed(monkeypatch) -> None:
    monkeypatch.setattr(
        ssrf, "validate_destination", lambda _url, **_kwargs: ("hooks.example", 443)
    )
    redirects = [_TrackingResponse(302, {"location": "/next"}) for _ in range(3)]
    client = _FakeClient(redirects)

    with pytest.raises(httpx.TooManyRedirects):
        ssrf.post_with_safe_redirects(
            client,
            "https://hooks.example/start",
            content=b"body",
            headers={},
            max_redirects=2,
        )

    assert len(client.requests) == 3
    assert redirects[-1].close_calls == 1


@pytest.mark.parametrize(
    "destination",
    [
        "http://10.0.0.1/private",
        "http://127.0.0.1/loopback",
        "http://169.254.1.1/link-local",
        "http://224.0.0.1/multicast",
        "http://240.0.0.1/reserved",
        "http://[fc00::1]/private-v6",
        "http://[::1]/loopback-v6",
        "http://[fe80::1]/link-local-v6",
        "http://[ff02::1]/multicast-v6",
        "http://[2001:db8::1]/reserved-v6",
    ],
)
def test_redirect_to_non_public_destination_fails_and_closes_response(
    monkeypatch, destination: str
) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [_record("8.8.8.8")],
    )
    response = _TrackingResponse(302, {"location": destination})
    client = _FakeClient([response])

    with pytest.raises(ssrf.UnsafeDestination):
        ssrf.post_with_safe_redirects(
            client, "https://hooks.example/start", content=b"body", headers={}
        )
    assert len(client.requests) == 1
    assert response.close_calls == 1


def test_malformed_redirect_url_fails_and_closes_response(monkeypatch) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [_record("8.8.8.8")],
    )
    response = _TrackingResponse(302, {"location": "https://[malformed"})
    client = _FakeClient([response])

    with pytest.raises(ssrf.UnsafeDestination):
        ssrf.post_with_safe_redirects(
            client, "https://hooks.example/start", content=b"body", headers={}
        )
    assert response.close_calls == 1


def test_expired_request_budget_stops_before_sending(monkeypatch) -> None:
    client = _FakeClient([_TrackingResponse(200)])
    monkeypatch.setattr(
        ssrf, "validate_destination", lambda _url, **_kwargs: ("hooks.example", 443)
    )

    with pytest.raises(httpx.TimeoutException):
        ssrf.post_with_safe_redirects(
            client,
            "https://hooks.example/start",
            content=b"body",
            headers={},
            deadline=0,
        )
    assert client.requests == []


def test_redirect_timeouts_shrink_with_remaining_budget() -> None:
    first = ssrf._bounded_timeout(httpx.Timeout(8), 8)
    second = ssrf._bounded_timeout(httpx.Timeout(8), 4)
    assert first is not None and second is not None
    assert (first.connect, first.read, first.write, first.pool) == (2, 2, 2, 2)
    assert (second.connect, second.read, second.write, second.pool) == (1, 1, 1, 1)


def test_real_connection_pins_ip_and_preserves_tls_and_host(tmp_path, monkeypatch) -> None:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.now(UTC).replace(tzinfo=None)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "hooks.example")])
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(minutes=5))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("hooks.example")]), critical=False)
        .sign(key, hashes.SHA256())
    )
    cert_path = tmp_path / "receiver.pem"
    key_path = tmp_path / "receiver-key.pem"
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )

    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(cert_path, key_path)
    observed_sni = []
    observed_host = []
    server_context.set_servername_callback(
        lambda _socket, server_name, _context: observed_sni.append(server_name)
    )
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]

    def serve_once():
        for _ in range(2):
            connection, _ = listener.accept()
            try:
                with server_context.wrap_socket(connection, server_side=True) as secured:
                    data = b""
                    while b"\r\n\r\n" not in data:
                        data += secured.recv(4096)
                    header_bytes, body = data.split(b"\r\n\r\n", 1)
                    header_block = header_bytes.decode("ascii")
                    content_length = int(
                        next(
                            line.split(":", 1)[1].strip()
                            for line in header_block.split("\r\n")
                            if line.lower().startswith("content-length:")
                        )
                    )
                    while len(body) < content_length:
                        body += secured.recv(4096)
                    observed_host.append(
                        next(
                            line.split(":", 1)[1].strip()
                            for line in header_block.split("\r\n")
                            if line.lower().startswith("host:")
                        )
                    )
                    secured.sendall(
                        b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                    )
            except OSError:
                # The wrong-host client must reject this certificate.
                pass
        listener.close()

    thread = threading.Thread(target=serve_once, daemon=True)
    thread.start()
    original_getaddrinfo = socket.getaddrinfo

    def resolve(host, requested_port, *args, **kwargs):
        if host in {"hooks.example", "wrong.example"}:
            return [
                (
                    socket.AF_INET,
                    socket.SOCK_STREAM,
                    socket.IPPROTO_TCP,
                    "",
                    ("127.0.0.1", requested_port),
                )
            ]
        return original_getaddrinfo(host, requested_port, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(ssrf, "_public_ip", lambda value: ipaddress.ip_address(value))
    connected_hosts = []
    original_connect = httpcore.SyncBackend.connect_tcp

    def record_connect(backend, host, *args, **kwargs):
        connected_hosts.append(host)
        return original_connect(backend, host, *args, **kwargs)

    monkeypatch.setattr(httpcore.SyncBackend, "connect_tcp", record_connect)
    client_context = ssl.create_default_context(cafile=str(cert_path))
    client = httpx.Client(verify=client_context, trust_env=False)
    try:
        ssrf.pin_httpx_client(client)
        response = ssrf.post_with_safe_redirects(
            client,
            f"https://hooks.example:{port}/webhook",
            content=b"payload",
            headers={"Content-Type": "application/octet-stream"},
        )
        assert response.status_code == 200
        response.close()
        with pytest.raises(httpx.ConnectError):
            ssrf.post_with_safe_redirects(
                client,
                f"https://wrong.example:{port}/webhook",
                content=b"payload",
                headers={"Content-Type": "application/octet-stream"},
            )
    finally:
        client.close()
        thread.join(timeout=5)

    assert connected_hosts == ["127.0.0.1", "127.0.0.1"]
    assert observed_sni == ["hooks.example", "wrong.example"]
    assert observed_host == [f"hooks.example:{port}"]
