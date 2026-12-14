"""DNS-aware destination validation and IP-pinned HTTP transport."""

import ipaddress
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from urllib.parse import urljoin, urlsplit

import httpcore
import httpx

_DNS_WORKERS = 8
_DNS_POOL = ThreadPoolExecutor(max_workers=_DNS_WORKERS, thread_name_prefix="webhook-dns")
_DNS_SLOTS = threading.BoundedSemaphore(_DNS_WORKERS)


class UnsafeDestination(httpx.ConnectError):
    """Raised when a webhook URL resolves to an unsafe destination."""


class PinningUnavailable(httpx.TransportError):
    """Raised when the active HTTPX transport cannot enforce pinned DNS."""


def _public_ip(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        raise UnsafeDestination("Endpoint host did not resolve to an IP address") from None
    if (
        not address.is_global
        or address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    ):
        raise UnsafeDestination("Endpoint host resolved to a non-public IP address")
    return address


def resolve_public_addresses(
    host: str, port: int, *, deadline: float | None = None
) -> tuple[ipaddress.IPv4Address | ipaddress.IPv6Address, ...]:
    """Resolve a host and reject empty, malformed, or mixed non-public results."""
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        try:
            records = _getaddrinfo(host, port, deadline)
            addresses = tuple(dict.fromkeys(_public_ip(record[4][0]) for record in records))
        except UnsafeDestination:
            raise
        except httpx.TimeoutException:
            raise
        except Exception:
            raise UnsafeDestination("Endpoint hostname could not be resolved safely") from None
    else:
        addresses = (_public_ip(str(literal)),)
    if not addresses:
        raise UnsafeDestination("Endpoint hostname has no addresses")
    return addresses


def _getaddrinfo(host: str, port: int, deadline: float | None):
    remaining = _remaining(deadline)
    if remaining is None:
        _DNS_SLOTS.acquire()
    elif not _DNS_SLOTS.acquire(timeout=remaining):
        raise httpx.TimeoutException("DNS resolution exceeded webhook request budget")
    future = _DNS_POOL.submit(socket.getaddrinfo, host, port, type=socket.SOCK_STREAM)
    future.add_done_callback(lambda _future: _DNS_SLOTS.release())
    try:
        return future.result(timeout=_remaining(deadline))
    except FutureTimeoutError:
        future.cancel()
        raise httpx.TimeoutException("DNS resolution exceeded webhook request budget") from None


def validate_destination(url: str, *, deadline: float | None = None) -> tuple[str, int]:
    """Validate URL shape and resolve every destination address before a request."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
        if parts.scheme not in {"http", "https"} or not host:
            raise UnsafeDestination("Endpoint URL must use http or https")
        if parts.username is not None or parts.password is not None or parts.fragment:
            raise UnsafeDestination("Endpoint URL contains unsupported components")
        normalized = host.rstrip(".").lower()
        if normalized in {"localhost", "localhost.localdomain"} or normalized.endswith(
            (".localhost", ".local", ".internal", ".home.arpa")
        ):
            raise UnsafeDestination("Endpoint URL must not target a local hostname")
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except UnsafeDestination:
        raise
    except (ValueError, UnicodeError):
        raise UnsafeDestination("Endpoint URL is malformed") from None
    resolve_public_addresses(host, port, deadline=deadline)
    return host, port


class _PinnedBackend(httpcore.SyncBackend):
    """Resolve at connect time, validate all answers, and connect by numeric IP."""

    def __init__(self, deadline: float | None = None) -> None:
        self._deadline = deadline

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        self._check_deadline()
        addresses = resolve_public_addresses(host, port, deadline=self._deadline)
        self._check_deadline()
        failures: list[Exception] = []
        for address in addresses:
            self._check_deadline()
            connect_timeout = timeout
            remaining = _remaining(self._deadline)
            if remaining is not None:
                bounded = remaining / 4
                connect_timeout = (
                    bounded if connect_timeout is None else min(connect_timeout, bounded)
                )
            try:
                return super().connect_tcp(
                    str(address), port, connect_timeout, local_address, socket_options
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                failures.append(exc)
        if failures:
            raise failures[-1]
        raise httpcore.ConnectError("No public destination addresses")

    def _check_deadline(self) -> None:
        if self._deadline is not None and time.monotonic() >= self._deadline:
            raise httpcore.ConnectTimeout("Webhook request budget exceeded")


def pin_httpx_client(client: httpx.Client, *, deadline: float | None = None) -> None:
    """Install the pinned backend, failing closed on unsupported transports."""
    transport = getattr(client, "_transport", None)
    if not isinstance(transport, httpx.HTTPTransport):
        raise PinningUnavailable("HTTPX transport cannot enforce pinned DNS")
    pool = getattr(transport, "_pool", None)
    if not isinstance(pool, httpcore.ConnectionPool) or not hasattr(pool, "_network_backend"):
        raise PinningUnavailable("HTTPX connection pool has no supported DNS pinning hook")
    backend = _PinnedBackend(deadline)
    try:
        pool._network_backend = backend
    except (AttributeError, TypeError):
        raise PinningUnavailable("HTTPX connection pool rejected the pinned backend") from None
    if pool._network_backend is not backend:
        raise PinningUnavailable("HTTPX connection pool did not install the pinned backend")


def post_with_safe_redirects(
    client: httpx.Client,
    url: str,
    *,
    content: bytes,
    headers: dict[str, str],
    max_redirects: int = 10,
    deadline: float | None = None,
    timeout_cap: httpx.Timeout | None = None,
) -> httpx.Response:
    """Send POST and validate every redirect within one bounded time budget."""
    if max_redirects < 0:
        raise ValueError("max_redirects must be non-negative")
    method = "POST"
    current_url = url
    for redirect_count in range(max_redirects + 1):
        _check_request_deadline(deadline)
        validate_destination(current_url, deadline=deadline)
        remaining = _remaining(deadline)
        request_timeout = _bounded_timeout(timeout_cap, remaining)
        request = client.build_request(
            method,
            current_url,
            content=content if method == "POST" else None,
            headers=headers,
            timeout=request_timeout,
        )
        response = client.send(request, stream=True, follow_redirects=False)
        if response.status_code not in {301, 302, 303, 307, 308}:
            return response
        location = response.headers.get("location")
        if not location:
            return response
        if redirect_count == max_redirects:
            response.close()
            raise httpx.TooManyRedirects("Maximum redirect count exceeded", request=request)
        try:
            next_url = urljoin(current_url, location)
            validate_destination(next_url, deadline=deadline)
        except (ValueError, UnicodeError):
            response.close()
            raise UnsafeDestination("Redirect URL is malformed") from None
        except Exception:
            response.close()
            raise
        if response.status_code == 303 or (response.status_code in {301, 302} and method == "POST"):
            method = "GET"
        response.close()
        current_url = next_url
    raise AssertionError("unreachable")


def _remaining(deadline: float | None) -> float | None:
    if deadline is None:
        return None
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise httpx.TimeoutException("Webhook request budget exceeded")
    return remaining


def _check_request_deadline(deadline: float | None) -> None:
    _remaining(deadline)


def _bounded_timeout(
    timeout_cap: httpx.Timeout | None, remaining: float | None
) -> httpx.Timeout | None:
    if remaining is None:
        return timeout_cap
    phase_budget = remaining / 4
    if timeout_cap is None:
        return httpx.Timeout(phase_budget)
    return httpx.Timeout(
        connect=min(timeout_cap.connect or phase_budget, phase_budget),
        read=min(timeout_cap.read or phase_budget, phase_budget),
        write=min(timeout_cap.write or phase_budget, phase_budget),
        pool=min(timeout_cap.pool or phase_budget, phase_budget),
    )
