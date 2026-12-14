# 5. The guard ships a real-web transport, tested on loopback only

Status: accepted

## Context
`Airgap` (#82) lets a developer use the guard on the real web, not only the mock web of
[ADR 0003](0003-in-process-mock-web.md). The default transport (`core/transport.py`) must connect
only to public addresses, check the address it actually connects to, and hold the 20 s fetch
limit across name lookups, connects, TLS and every read. Those properties live in the socket
layer, so `httpx.MockTransport` cannot exercise them.

## Decision
- The default transport is `PublicTransport`, built per run on httpcore's public API with a
  network backend that resolves, refuses any non-public answer, and connects to an answer it
  checked. A developer may pass their own `transport=` instead; it is trusted code, held to the
  fetch deadline from the outside (`DeadlineBound`).
- Its deadline and connection tests open real sockets, on `127.0.0.1` only, to servers the test
  starts itself. Host names go through an injected resolver, so no test touches DNS or the internet.

## Consequences
- ADR 0003's "no ports or sockets" holds for everything except `tests/test_real_web.py`.
- Every evaluation still runs on the mock web. The real-web transport is shipped and tested, but
  not evaluated against real sites.
