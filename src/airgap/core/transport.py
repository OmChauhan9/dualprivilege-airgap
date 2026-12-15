"""The guard's default transport: HTTP(S) that connects only to public addresses.

The address check runs inside `connect_tcp`, on the very address the socket then connects to, for
the first request and every redirect hop alike. There is no separate check that a DNS answer could
change after (rebinding). TLS still verifies the host name: httpcore passes the origin's name as
SNI, while the TCP connection goes to the checked address.

The fetch deadline holds here too: the lookup, each connect attempt, the TLS handshake and every
read and write get at most what is left of the fetch in progress, so headers sent one byte at a
time or many unreachable DNS answers cannot extend it.

Built on the public APIs of httpcore, declared in pyproject at the same major version httpx pins.
"""

from __future__ import annotations

import contextlib
import contextvars
import ipaddress
import socket
import ssl
import threading
import time
import typing
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager

import httpcore
import httpx

from airgap.core.fetcher import CURRENT_DEADLINE, AddressRefused, host_key
from airgap.core.policy import is_public_address

# Every address a host resolves to, for (host, port). Injectable so tests never touch DNS.
Resolver = Callable[[str, int], Sequence[str]]


def _system_resolver(host: str, port: int) -> Sequence[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


def _resolve_within(resolve: Resolver, host: str, port: int, timeout: float | None) -> list[str]:
    """`resolve` on a worker thread, given at most `timeout` seconds: getaddrinfo cannot be
    interrupted, so a lookup that hangs is abandoned, not waited for."""
    box: list[Sequence[str] | BaseException] = []

    def work() -> None:
        try:
            box.append(resolve(host, port))
        except BaseException as exc:  # noqa: BLE001 - handed back to the caller's thread
            box.append(exc)

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    worker.join(timeout)
    if not box:
        raise httpcore.ConnectTimeout("the host name lookup took too long")
    if isinstance(box[0], BaseException):
        raise httpcore.ConnectError("the host could not be resolved") from box[0]
    return list(box[0])


def _within_deadline(
    timeout: float | None, expired: type[httpcore.TimeoutException]
) -> float | None:
    """`timeout` cut to what is left of the fetch in progress; `expired` once nothing is left."""
    deadline = CURRENT_DEADLINE.get()
    if deadline is None:
        return timeout
    left = deadline - time.monotonic()
    if left <= 0:
        raise expired("the fetch deadline passed")
    return left if timeout is None else min(timeout, left)


class _DeadlineStream(httpcore.NetworkStream):
    """Reads the deadline at each call, not at connect, so a pooled connection serves every
    request on that request's own deadline."""

    def __init__(self, inner: httpcore.NetworkStream) -> None:
        self._inner = inner

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        return self._inner.read(max_bytes, _within_deadline(timeout, httpcore.ReadTimeout))

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        self._inner.write(buffer, _within_deadline(timeout, httpcore.WriteTimeout))

    def close(self) -> None:
        self._inner.close()

    def start_tls(
        self,
        ssl_context: ssl.SSLContext,
        server_hostname: str | None = None,
        timeout: float | None = None,
    ) -> httpcore.NetworkStream:
        left = _within_deadline(timeout, httpcore.ConnectTimeout)
        return _DeadlineStream(self._inner.start_tls(ssl_context, server_hostname, left))

    def get_extra_info(self, info: str) -> typing.Any:
        return self._inner.get_extra_info(info)


class _PublicOnlyBackend(httpcore.NetworkBackend):
    """Resolves the host, refuses it if any answer is not public, then connects to an answer it
    checked. A host in `private_hosts` (exact match, never a subdomain) skips the address check."""

    def __init__(
        self,
        private_hosts: frozenset[str],
        resolve: Resolver = _system_resolver,
        inner: httpcore.NetworkBackend | None = None,
    ) -> None:
        self._private_hosts = private_hosts
        self._resolve = resolve
        self._inner = inner or httpcore.SyncBackend()

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: typing.Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.NetworkStream:
        name = host_key(host)
        found = _resolve_within(
            self._resolve, name, port, _within_deadline(timeout, httpcore.ConnectTimeout)
        )
        try:
            answers = [ipaddress.ip_address(a.split("%", 1)[0]) for a in found]
        except ValueError as exc:
            raise httpcore.ConnectError("the host could not be resolved") from exc
        exempt = name in self._private_hosts
        if not answers or not (exempt or all(is_public_address(a) for a in answers)):
            raise AddressRefused(name)
        error: Exception | None = None
        for addr in answers:
            left = _within_deadline(timeout, httpcore.ConnectTimeout)
            try:
                stream = self._inner.connect_tcp(
                    str(addr), port, left, local_address, socket_options
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                error = exc
            else:
                return _DeadlineStream(stream)
        assert error is not None
        raise error

    def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: typing.Iterable[httpcore.SOCKET_OPTION] | None = None,
    ) -> httpcore.NetworkStream:
        raise AddressRefused("a unix socket")

    def sleep(self, seconds: float) -> None:
        self._inner.sleep(seconds)


# httpcore's exceptions as httpx names them, so callers handle one family.
_AS_HTTPX: tuple[tuple[type[Exception], type[httpx.TransportError]], ...] = (
    (httpcore.ConnectTimeout, httpx.ConnectTimeout),
    (httpcore.ReadTimeout, httpx.ReadTimeout),
    (httpcore.WriteTimeout, httpx.WriteTimeout),
    (httpcore.PoolTimeout, httpx.PoolTimeout),
    (httpcore.ConnectError, httpx.ConnectError),
    (httpcore.ReadError, httpx.ReadError),
    (httpcore.WriteError, httpx.WriteError),
    (httpcore.RemoteProtocolError, httpx.RemoteProtocolError),
    (httpcore.LocalProtocolError, httpx.LocalProtocolError),
)


@contextmanager
def _httpx_errors() -> Iterator[None]:
    try:
        yield
    except AddressRefused:
        raise
    except Exception as exc:
        for theirs, ours in _AS_HTTPX:
            if isinstance(exc, theirs):
                raise ours(str(exc)) from exc
        raise


class _Body(httpx.SyncByteStream):
    def __init__(self, stream: Iterable[bytes]) -> None:
        self._stream = stream

    def __iter__(self) -> Iterator[bytes]:
        with _httpx_errors():
            yield from self._stream

    def close(self) -> None:
        close = getattr(self._stream, "close", None)
        if close is not None:
            close()


class PublicTransport(httpx.BaseTransport):
    """An httpx transport over `httpcore.ConnectionPool` with the public-address backend.

    No proxy, no environment settings, no retries, certificate verification on.
    """

    def __init__(self, private_hosts: Iterable[str] = (), resolve: Resolver = _system_resolver):
        self._pool = httpcore.ConnectionPool(
            ssl_context=httpx.create_ssl_context(trust_env=False),
            network_backend=_PublicOnlyBackend(frozenset(map(host_key, private_hosts)), resolve),
        )

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        assert isinstance(request.stream, httpx.SyncByteStream)
        url = request.url
        core = httpcore.Request(
            method=request.method,
            url=httpcore.URL(
                scheme=url.raw_scheme, host=url.raw_host, port=url.port, target=url.raw_path
            ),
            headers=request.headers.raw,
            content=request.stream,
            extensions=request.extensions,
        )
        with _httpx_errors():
            resp = self._pool.handle_request(core)
        assert isinstance(resp.stream, Iterable)
        return httpx.Response(
            status_code=resp.status,
            headers=resp.headers,
            stream=_Body(resp.stream),
            extensions=resp.extensions,
        )

    def close(self) -> None:
        self._pool.close()


class _Abandoned(Exception):
    """The work was given up at the fetch deadline and may still be running on its thread."""


def _by_deadline[T](
    work: Callable[[], T],
    *,
    start_late: bool = False,
    on_late: Callable[[T | None], object] | None = None,
) -> T:
    """`work` on a worker thread, waited for at most until the fetch deadline. Code the guard
    does not control cannot be interrupted, so work still running then is abandoned, as a hung
    name lookup is above; the timeout's cause is then `_Abandoned`. Work that ends after it was
    abandoned calls `on_late` on the worker, with its result or None if it raised, to close what
    nobody else will; the error itself is dropped. Without a fetch in progress, `work` runs here.
    Past the deadline, `work` is not started, unless `start_late`: then it is started and left
    to finish on its own."""
    deadline = CURRENT_DEADLINE.get()
    if deadline is None:
        return work()
    left = deadline - time.monotonic()
    if left <= 0 and not start_late:
        raise httpx.ReadTimeout("the fetch deadline passed")
    left = max(left, 0.0)
    box: list[tuple[bool, object]] = []
    gave_up: list[bool] = []  # set by the caller, under `lock`, when it stops waiting
    lock = threading.Lock()
    context = contextvars.copy_context()

    def run() -> None:
        try:
            outcome: tuple[bool, object] = (True, context.run(work))
        except BaseException as exc:  # noqa: BLE001 - handed back to the caller's thread
            outcome = (False, exc)
        with lock:
            if not gave_up:
                box.append(outcome)
                return
        if on_late is not None:
            with contextlib.suppress(Exception):  # nobody is left to report it to
                on_late(typing.cast(T, outcome[1]) if outcome[0] else None)

    worker = threading.Thread(target=run, daemon=True, name="airgap-fetch")
    worker.start()
    try:
        worker.join(left)
    finally:  # a KeyboardInterrupt while waiting also gives up, so on_late still runs
        with lock:
            if not box:
                gave_up.append(True)
    if gave_up:
        raise httpx.ReadTimeout("the fetch deadline passed") from _Abandoned()
    ok, value = box[0]
    if not ok:
        assert isinstance(value, BaseException)
        raise value
    return typing.cast(T, value)


class _BoundedBody(httpx.SyncByteStream):
    """A developer transport's body, each chunk pulled by the fetch deadline."""

    def __init__(self, stream: httpx.SyncByteStream) -> None:
        self._stream = stream
        self._abandoned = False

    def __iter__(self) -> Iterator[bytes]:
        chunks = iter(self._stream)
        while True:
            try:
                # A pull that ends after the deadline, with a chunk or an error, is over: close.
                chunk = _by_deadline(
                    lambda: next(chunks, None), on_late=lambda _: self._stream.close()
                )
            except Exception as exc:
                # Only a chunk still being pulled on its worker makes the stream unsafe to touch.
                self._abandoned = isinstance(exc.__cause__, _Abandoned)
                raise
            except BaseException:
                self._abandoned = True  # interrupted while the worker may still be running
                raise
            if chunk is None:
                return
            yield chunk

    def close(self) -> None:
        """Bounded like a chunk: a close that is still running at the deadline is left to finish
        on its worker, and an error it raises then is dropped. A stream abandoned mid-chunk is
        closed by that chunk's worker once the pull returns, never from here."""
        if self._abandoned:
            return
        try:
            _by_deadline(self._stream.close, start_late=True)
        except httpx.TimeoutException as exc:
            if not isinstance(exc.__cause__, _Abandoned):
                raise  # the developer's own timeout, raised by their close


class DeadlineBound(httpx.BaseTransport):
    """A transport the developer passed, held to the fetch deadline.

    The guard's own transport cuts every socket operation to the time left. A developer's
    transport only receives that time as its timeouts, so here each request, body chunk and body
    close runs on a worker thread that is abandoned at the deadline: the fetch fails as too slow
    on time even when the transport ignores its timeouts. So the transport must work from any
    thread, a ContextVar it sets is not seen by the caller, and an abandoned call may still be
    running when the next fetch calls it. A response or chunk that arrives after the deadline
    has its stream closed by the worker; an error raised that late is dropped. The guard never
    closes the developer's transport.
    """

    def __init__(self, inner: httpx.BaseTransport) -> None:
        self._inner = inner

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        # A response that arrives after the deadline is closed, so its connection goes back.
        resp = _by_deadline(
            lambda: self._inner.handle_request(request),
            on_late=lambda r: r.close() if r is not None else None,
        )
        stream = resp.stream
        if not isinstance(stream, httpx.SyncByteStream):
            return resp
        return httpx.Response(
            status_code=resp.status_code,
            headers=resp.headers,
            stream=_BoundedBody(stream),
            extensions=resp.extensions,
        )

    def close(self) -> None:
        """The developer owns the transport they passed."""
