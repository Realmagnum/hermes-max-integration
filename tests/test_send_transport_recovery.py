"""Outbound transport failure: classify the error, rotate the HTTP client,
never replay an ambiguous POST.

Root cause these tests pin down (2026-11-30): the long-lived ``_http_client``
kept pooled connections through a proxy outage. Every later ``POST /messages``
failed with a blank log line (httpx timeouts stringify to ``''``), and the
adapter kept reusing the same broken client until the gateway was restarted.
"""

import asyncio
import logging

import httpx
import pytest

# httpx timeout/transport exceptions carry an empty ``str()``; that is exactly
# why the production log showed ``send failed chunk 1/1: `` with nothing after
# the colon.
_TIMEOUS = (
    httpx.ReadTimeout,
    httpx.ConnectTimeout,
    httpx.PoolTimeout,
    httpx.WriteTimeout,
)


def _transport_error(exc_cls, url: str = "https://platform-api2.max.ru/messages"):
    # ``request=`` is required by httpx so the exception can be raised from a
    # MockTransport handler.
    return exc_cls("", request=httpx.Request("POST", url))


async def test_send_failure_logs_exception_class_not_blank(make_adapter, max_api, caplog):
    """The log line must name the exception class (stage comes next)."""
    a = make_adapter()
    max_api.fail("POST", "/messages", _transport_error(httpx.ReadTimeout))
    with caplog.at_level("ERROR"):
        result = await a.send("chat:-100", "hello")
    assert not result.success
    assert "ReadTimeout" in caplog.text, caplog.text


async def test_next_send_after_transport_failure_uses_fresh_client(make_adapter, max_api, monkeypatch):
    """After a transport error the next send must go through a NEW client.

    The old client is not reused: in production it holds dead pooled
    connections and would fail again on every later send. The fresh client
    has its OWN transport, and the failing route stays in place on the old
    one — so a successful second send can only have gone through the new client.
    """
    a = make_adapter()
    stale = a._http_client
    made = []
    fresh_calls = []

    def fresh():
        def handler(request):
            fresh_calls.append(request)
            return httpx.Response(200, json={"message": {"body": {"mid": "m.fresh"}}}, request=request)

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://platform-api2.max.ru")
        made.append(client)
        return client

    monkeypatch.setattr(a, "_new_http_client", fresh)
    max_api.fail("POST", "/messages", httpx.ConnectError("reset", request=httpx.Request("POST", "https://platform-api2.max.ru/messages")))
    first = await a.send("chat:-100", "one")
    assert not first.success

    second = await a.send("chat:-100", "two")  # old route still fails
    assert second.success
    assert len(fresh_calls) == 1, "second send did not go through the fresh client"
    assert made and a._http_client is made[0] and a._http_client is not stale
    assert a._retired_clients == [stale], "old client must be retired, not reused"


async def test_transport_failure_never_replays_the_post(make_adapter, max_api):
    """Guard: an ambiguous timeout must NOT trigger an automatic resend.

    MAX may have accepted the message and only the response was lost; a
    replay would duplicate it in the chat. The user decides, not the adapter.
    """
    a = make_adapter()
    max_api.fail("POST", "/messages", _transport_error(httpx.ReadTimeout))
    result = await a.send("chat:-100", "ambiguous")
    assert not result.success
    assert len(max_api.calls("POST", "/messages")) == 1


async def test_http_status_errors_do_not_rotate_the_client(make_adapter, max_api, monkeypatch):
    """Only *transport* failures rotate the client; a 4xx/5xx from MAX is an
    API answer, the pool is fine and must be kept."""
    a = make_adapter()
    made = []
    monkeypatch.setattr(a, "_new_http_client", lambda: made.append(max_api.client()) or made[-1])
    max_api.route("POST", "/messages", status=400, json_body={"success": False})
    result = await a.send("chat:-100", "bad")
    assert not result.success
    assert made == []


async def test_upload_url_transport_failure_marks_client_and_logs_class(make_adapter, max_api, tmp_path, caplog):
    """``POST /uploads`` is the second path that died in production
    (``error_stage: upload_url`` after 30 s). It must mark the client for
    rebuild and name the exception class in the log, not just ``"error"``.

    The class is named at DEBUG only: the media-diagnostics row stays the single
    INFO+ record for the attempt, and the exception text (which can carry a
    private CDN URL) never reaches the log at INFO or above.
    """
    a = make_adapter()
    media = tmp_path / "tiny.png"
    media.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
    private_url = "https://platform-api2.max.ru/uploads"
    max_api.fail("POST", "/uploads", _transport_error(httpx.ConnectTimeout, private_url))
    with caplog.at_level(logging.DEBUG):
        token = await a._upload(str(media), "image")
    assert token is None
    assert a._client_broken is True
    debug_records = [r for r in caplog.records if ".mixins." in r.name and r.levelno == logging.DEBUG]
    assert any("ConnectTimeout" in r.getMessage() for r in debug_records), caplog.text
    loud = [r.getMessage() for r in caplog.records if r.levelno >= logging.INFO]
    assert all(private_url not in msg for msg in loud), loud


# ── Independent review findings (2026-11-30) ─────────────────────────────────

class _KillingTransport(httpx.AsyncBaseTransport):
    """Mimics httpcore 1.0.9: ``aclose()`` fails every in-flight request on the
    client (siblings get ``httpx.ReadError('')``), so closing a replaced client
    under its own in-flight requests would turn them into spurious failures.
    """

    def __init__(self):
        self.inflight: set = set()
        self.closed = False

    async def handle_async_request(self, request):
        task = asyncio.current_task()
        self.inflight.add(task)
        try:
            await asyncio.sleep(0.4)  # slow request (on a dead socket: 30 s)
            return httpx.Response(200, json={"message": {"body": {"mid": "m.1"}}}, request=request)
        except asyncio.CancelledError:
            raise httpx.ReadError("server disconnected", request=request) from None
        finally:
            self.inflight.discard(task)

    async def aclose(self):
        self.closed = True
        for task in list(self.inflight):
            task.cancel()


async def test_rotation_spares_inflight_sibling_and_does_not_cascade(make_adapter):
    """Rotation must not kill requests already in flight on the old client,
    and a failure on an already-replaced client must not re-mark the fresh one
    (otherwise each rotation provokes the next one in a multi-chat scenario).
    """
    a = make_adapter()
    old = _KillingTransport()
    a._http_client = httpx.AsyncClient(transport=old, base_url="https://platform-api2.max.ru")
    made = []

    def fresh():
        client = httpx.AsyncClient(transport=_KillingTransport(), base_url="https://platform-api2.max.ru")
        made.append(client)
        return client

    a._new_http_client = fresh
    real_handle = old.handle_async_request

    async def old_handle(request):
        if b"canary" in request.content:
            raise httpx.ConnectError("reset", request=request)
        return await real_handle(request)

    old.handle_async_request = old_handle

    slow = asyncio.create_task(a.send("chat:-1", "slow-in-flight-on-old"))
    await asyncio.sleep(0.05)
    r1 = await a.send("chat:-2", "canary")  # dies fast -> client marked broken
    assert not r1.success and a._client_broken and made == []

    r2 = await a.send("chat:-3", "trigger-rebuild")  # swaps the client under `slow`
    assert r2.success and len(made) == 1
    slow_result = await asyncio.wait_for(slow, 5)
    assert slow_result.success, "in-flight sibling on the OLD client was killed by the rotation"
    assert not a._client_broken, "failure on the replaced client re-marked the fresh one -> cascade"

    slow2 = asyncio.create_task(a.send("chat:-1", "slow-on-fresh"))
    await asyncio.sleep(0.05)
    r3 = await a.send("chat:-4", "next-send")
    assert r3.success and len(made) == 1, "cascade triggered a second rotation"
    assert (await asyncio.wait_for(slow2, 5)).success
    await a.disconnect()
    assert old.closed and made[0].is_closed, "disconnect must close retired and current clients"


async def test_failure_on_already_replaced_client_does_not_mark_the_current_one(make_adapter):
    """Depth-in-depth: a transport error reported by a request that ran on a
    client which is no longer ``self._http_client`` says nothing about the
    current client."""
    a = make_adapter()
    stale = a._http_client
    fresh = a._new_http_client()
    a._http_client = fresh
    try:
        a._note_transport_failure(httpx.ReadError("", request=httpx.Request("POST", "https://platform-api2.max.ru/messages")), stale)
        assert a._client_broken is False
        a._note_transport_failure(httpx.ReadError("", request=httpx.Request("POST", "https://platform-api2.max.ru/messages")), fresh)
        assert a._client_broken is True
    finally:
        await fresh.aclose()


async def test_ensure_http_client_refuses_to_revive_a_disconnected_adapter(make_adapter, monkeypatch):
    """After ``disconnect()`` no code path may silently create a new client
    (an untracked task racing the shutdown would otherwise keep posting and
    leave a live client behind)."""
    a = make_adapter()
    await a.disconnect()
    assert a._http_client is None and a._running is False
    made = []
    monkeypatch.setattr(a, "_new_http_client", lambda: made.append(1))
    with pytest.raises(RuntimeError):
        await a._ensure_http_client()
    assert made == [] and a._http_client is None
    # the public path turns it into a normal failure, not a crash
    assert not (await a.send("chat:-100", "late")).success


async def test_send_action_on_dead_pool_marks_client_for_rebuild(make_adapter, max_api, monkeypatch):
    """The typing indicator runs BEFORE ``send()`` in a typical reply. If it
    swallows a transport failure without marking the client, the very next
    ``send()`` still goes to the dead pool and eats a 30 s timeout — i.e. the
    first reply after an outage is lost."""
    a = make_adapter()
    made = []
    monkeypatch.setattr(a, "_new_http_client", lambda: made.append(max_api.client()) or made[-1])
    max_api.fail("POST", "/chats/-100/actions", httpx.ConnectError("reset", request=httpx.Request("POST", "https://platform-api2.max.ru/chats/-100/actions")))
    await a.send_action("chat:-100", "typing")  # best-effort, swallowed
    assert a._client_broken, "send_action saw the dead pool but did not mark the client"
    max_api.fail("POST", "/messages", httpx.ConnectError("reset", request=httpx.Request("POST", "https://platform-api2.max.ru/messages")))
    assert not (await a.send("chat:-100", "reply")).success
    assert len(made) == 1, "first send after the outage did not get a fresh client"
    await made[0].aclose()


async def test_concurrent_sends_after_failure_rebuild_exactly_once(make_adapter, max_api):
    a = make_adapter()
    made = []

    def fresh():
        made.append(max_api.client())
        return made[-1]

    a._new_http_client = fresh
    a._client_broken = True
    results = await asyncio.gather(a.send("chat:-1", "c1"), a.send("chat:-2", "c2"), a.send("chat:-3", "c3"))
    assert all(r.success for r in results) and len(made) == 1
    await made[0].aclose()
