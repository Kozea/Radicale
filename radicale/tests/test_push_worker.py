# This file is part of Radicale - CalDAV and CardDAV server
# Copyright © 2026 dimac-h
#
# This library is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This library is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Radicale.  If not, see <http://www.gnu.org/licenses/>.

"""
Tests for the worker that merges, sends and retries push messages.

"""

import base64
import http.server
import logging
import threading
import time
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

import pytest

from radicale.push import security, worker
from radicale.push.store import Subscription, SubscriptionStore

SMALL = 0.02


class FakeVapid:
    def topic_for(self, path: str) -> str:
        return "topic-" + path.replace("/", "-")


class Sender:
    """A fake ``send``; ``plan`` gives the answers of one subscription."""

    def __init__(self) -> None:
        self.calls: List[Tuple[Subscription, bytes, Dict[str, str]]] = []
        self.plan: Callable[[Subscription, int], Any] = lambda s, n: 200
        self.entered = threading.Event()
        self.release: Optional[threading.Event] = None
        self.exception: Optional[Exception] = None
        self._lock = threading.Lock()

    def __call__(self, sub: Subscription, payload: bytes,
                 headers: Dict[str, str]) -> Any:
        self.entered.set()
        if self.release is not None:
            self.release.wait(10)
        with self._lock:
            self.calls.append((sub, payload, headers))
            number = len([c for c in self.calls if c[0].id == sub.id])
        if self.exception is not None:
            raise self.exception
        return self.plan(sub, number)

    def ids(self) -> List[str]:
        return [c[0].id for c in self.calls]


def make_sub(store: SubscriptionStore, url: str = "https://push/1",
             path: str = "user/cal", **kwargs: Any) -> Subscription:
    values: Any = dict(
        id="", user="user", groups=["g"], path=path, push_resource=url,
        content_encoding="aes128gcm", p256dh="p", auth="a", content_depth=1,
        property_depth=0, property_names=[], expires=time.time() + 1e6,
        last_success=None, first_failure=None, created=time.time())
    values.update(kwargs)
    return store.upsert(Subscription(**values))[0]


@pytest.fixture
def store(tmp_path: Any) -> SubscriptionStore:
    return SubscriptionStore(str(tmp_path))


@pytest.fixture
def sender() -> Sender:
    return Sender()


@pytest.fixture
def make_worker(store: SubscriptionStore, sender: Sender
                ) -> Iterator[Callable[..., worker.Worker]]:
    workers: List[worker.Worker] = []

    def make(**kwargs: Any) -> worker.Worker:
        values: Any = dict(
            store=store, vapid=FakeVapid(), send=sender,
            token_for=lambda path: "token-" + path,
            may_read=lambda sub: True, merge_delay=SMALL,
            retry_delays=(SMALL, SMALL, SMALL))
        values.update(kwargs)
        w = worker.Worker(**values)
        workers.append(w)
        return w
    yield make
    for w in workers:
        w.stop()


class Clock:
    now = 100.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def manual(make_worker: Callable[..., worker.Worker],
           monkeypatch: pytest.MonkeyPatch
           ) -> Callable[..., Tuple[worker.Worker, Clock]]:
    """A worker without thread and with a clock the test sets."""
    def make(**kwargs: Any) -> Tuple[worker.Worker, Clock]:
        clock = Clock()
        w = make_worker(clock=clock, **kwargs)
        monkeypatch.setattr(w, "_ensure_thread", lambda: None)
        return w, clock
    return make


def test_burst_of_100_enqueues_sends_one_message_per_subscription(
        store: SubscriptionStore, sender: Sender,
        manual: Callable[..., Tuple[worker.Worker, Clock]]) -> None:
    a = make_sub(store, "https://push/a")
    b = make_sub(store, "https://push/b")
    make_sub(store, "https://push/c", path="user/other")
    w, clock = manual(merge_delay=5.0)
    for _ in range(100):
        w.enqueue("user/cal", "content")
        clock.now += 0.01
    w.run_due()
    assert not sender.calls
    clock.now += 5
    w.run_due()
    assert sorted(sender.ids()) == sorted([a.id, b.id])
    assert b"content-update" in sender.calls[0][1]


def test_property_in_burst_still_reported(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker]) -> None:
    make_sub(store)
    w = make_worker(merge_delay=0.3)
    for i in range(50):
        w.enqueue("user/cal", "property" if i == 25 else "content")
    assert w.wait_idle(5)
    assert len(sender.calls) == 1
    assert b"content-update" in sender.calls[0][1]
    assert b"property-update" in sender.calls[0][1]


def test_only_property_event_sends_no_content_update(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker]) -> None:
    make_sub(store)
    w = make_worker()
    w.enqueue("user/cal", "property")
    assert w.wait_idle(5)
    assert b"property-update" in sender.calls[0][1]
    assert b"content-update" not in sender.calls[0][1]


def test_sync_token_in_content_update_and_omitted_without(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker]) -> None:
    make_sub(store)
    w = make_worker()
    w.enqueue("user/cal", "content")
    assert w.wait_idle(5)
    assert b"token-user/cal" in sender.calls[0][1]
    w.token_for = lambda path: None
    w.enqueue("user/cal", "content")
    assert w.wait_idle(5)
    assert b"sync-token" not in sender.calls[1][1]


@pytest.mark.parametrize("status", [404, 410])
def test_404_and_410_remove_subscription_immediately(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker], status: int) -> None:
    sub = make_sub(store)
    keep = make_sub(store, "https://push/keep")
    sender.plan = lambda s, n: status if s.id == sub.id else 200
    w = make_worker()
    w.enqueue("user/cal", "content")
    assert w.wait_idle(5)
    assert store.get(sub.id) is None
    assert store.get(keep.id) is not None
    assert sender.ids().count(sub.id) == 1


def test_500_retries_then_gives_up_after_three_retries(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker],
        caplog: pytest.LogCaptureFixture) -> None:
    sub = make_sub(store)
    sender.plan = lambda s, n: 500
    w = make_worker()
    with caplog.at_level(logging.WARNING, logger="radicale"):
        w.enqueue("user/cal", "content")
        assert w.wait_idle(5)
    assert "giving up" in caplog.text
    assert "treating push as off" not in caplog.text
    assert sender.ids() == [sub.id] * 4
    stored = store.get(sub.id)
    assert stored is not None and stored.first_failure is not None


@pytest.mark.parametrize("status", [0, 429, 502, 503])
def test_retried_statuses(store: SubscriptionStore, sender: Sender,
                          make_worker: Callable[..., worker.Worker],
                          status: int) -> None:
    make_sub(store)
    sender.plan = lambda s, n: status if n == 1 else 201
    w = make_worker()
    w.enqueue("user/cal", "content")
    assert w.wait_idle(5)
    assert len(sender.calls) == 2


@pytest.mark.parametrize("status", [400, 401, 403, 413, 300, 301, 302])
def test_other_statuses_not_retried_but_recorded_as_failure(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker], status: int) -> None:
    sub = make_sub(store)
    sender.plan = lambda s, n: status
    w = make_worker()
    w.enqueue("user/cal", "content")
    assert w.wait_idle(5)
    assert len(sender.calls) == 1
    stored = store.get(sub.id)
    assert stored is not None and stored.first_failure is not None


@pytest.mark.parametrize("status", [200, 201, 204, 299])
def test_2xx_is_success(store: SubscriptionStore, sender: Sender,
                        make_worker: Callable[..., worker.Worker],
                        status: int) -> None:
    sub = make_sub(store)
    sender.plan = lambda s, n: status
    w = make_worker()
    w.enqueue("user/cal", "content")
    assert w.wait_idle(5)
    stored = store.get(sub.id)
    assert len(sender.calls) == 1 and stored is not None
    assert stored.last_success is not None and stored.first_failure is None


def test_stop_during_send_drops_the_retry(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker]) -> None:
    make_sub(store)
    sender.plan = lambda s, n: 500
    sender.release = threading.Event()
    w = make_worker()
    w.enqueue("user/cal", "content")
    assert sender.entered.wait(5)
    stopper = threading.Thread(target=w.stop)
    stopper.start()
    while not w._stopped:
        time.sleep(0.005)
    sender.release.set()
    stopper.join(10)
    assert not w._retries


def test_success_is_recorded_and_clears_failure(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker]) -> None:
    sub = make_sub(store)
    sender.plan = lambda s, n: 500 if n == 1 else 201
    w = make_worker()
    w.enqueue("user/cal", "content")
    assert w.wait_idle(5)
    stored = store.get(sub.id)
    assert stored is not None
    assert stored.last_success is not None and stored.first_failure is None


@pytest.mark.parametrize("first, second", [
    ("property", "content"), ("content", "property")])
def test_retry_replaced_by_newer_event(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker], first: str,
        second: str) -> None:
    sub = make_sub(store)
    sender.plan = lambda s, n: 500 if n == 1 else 200
    w = make_worker(retry_delays=(0.5, 0.5, 0.5))
    w.enqueue("user/cal", first)
    assert sender.entered.wait(5)
    deadline = time.time() + 5
    while not w._retries and time.time() < deadline:
        time.sleep(0.005)
    w.enqueue("user/cal", second)
    assert w.wait_idle(5)
    # The retry never fires: the newer event sent at once and took over what
    # the pending retry had to say.
    assert sender.ids() == [sub.id, sub.id]
    assert b"content-update" in sender.calls[1][1]
    assert b"property-update" in sender.calls[1][1]


def test_due_retry_and_newer_event_make_one_message(
        store: SubscriptionStore, sender: Sender,
        manual: Callable[..., Tuple[worker.Worker, Clock]]) -> None:
    sub = make_sub(store)
    sender.plan = lambda s, n: 500 if n == 1 else 200
    w, clock = manual(retry_delays=(10.0,), merge_delay=5.0)
    w.enqueue("user/cal", "property")
    clock.now += 5
    w.run_due()
    assert len(sender.calls) == 1
    # The retry (due at +10) and a new event (due at +5 after it) fall
    # into one run.
    clock.now += 4
    w.enqueue("user/cal", "content")
    clock.now += 6
    w.run_due()
    assert sender.ids() == [sub.id, sub.id]
    assert b"property-update" in sender.calls[1][1]
    assert b"content-update" in sender.calls[1][1]


def test_retry_delays_are_30_120_600_seconds(
        store: SubscriptionStore, sender: Sender,
        manual: Callable[..., Tuple[worker.Worker, Clock]]) -> None:
    assert worker.RETRY_DELAYS == (30.0, 120.0, 600.0)
    make_sub(store)
    sender.plan = lambda s, n: 500
    w, clock = manual(retry_delays=worker.RETRY_DELAYS, merge_delay=5.0)
    w.enqueue("user/cal", "content")
    for expected_calls, wait in [(0, 4.9), (1, 29.9), (2, 119.9),
                                 (3, 599.9), (4, 100000)]:
        w.run_due()
        assert len(sender.calls) == expected_calls
        clock.now += wait
        w.run_due()
        assert len(sender.calls) == expected_calls
        clock.now += 0.2 if wait < 1000 else 0
    w.run_due()
    assert len(sender.calls) == 4
    assert not w._retries and not w._batches


def test_merge_delay_is_measured_from_the_first_event(
        store: SubscriptionStore, sender: Sender,
        manual: Callable[..., Tuple[worker.Worker, Clock]]) -> None:
    make_sub(store)
    w, clock = manual(merge_delay=5.0)
    w.enqueue("user/cal", "content")
    clock.now += 4
    w.enqueue("user/cal", "content")
    clock.now += 1.5
    w.run_due()
    assert len(sender.calls) == 1


@pytest.mark.parametrize("status, retry_after, delay", [
    (429, 100.0, 100.0), (429, 5.0, 30.0), (503, 100.0, 100.0),
    (503, 5.0, 30.0), (429, None, 30.0),
    (500, 100.0, 30.0), (0, 100.0, 30.0)])
def test_429_retry_after_respected(
        store: SubscriptionStore, sender: Sender,
        manual: Callable[..., Tuple[worker.Worker, Clock]], status: int,
        retry_after: Optional[float], delay: float) -> None:
    make_sub(store)
    sender.plan = lambda s, n: (status, retry_after)
    w, clock = manual(retry_delays=worker.RETRY_DELAYS, merge_delay=0)
    w.enqueue("user/cal", "content")
    w.run_due()
    assert len(sender.calls) == 1
    clock.now += delay - 0.1
    w.run_due()
    assert len(sender.calls) == 1
    clock.now += 0.2
    w.run_due()
    assert len(sender.calls) == 2


def test_subscription_failing_for_three_days_pruned(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker]) -> None:
    now = time.time()
    failing = make_sub(store, "https://push/failing", created=now - 9 * 86400,
                       first_failure=now - 3 * 86400 - 60)
    recent = make_sub(store, "https://push/recent", created=now - 9 * 86400,
                      last_success=now - 5 * 86400,
                      first_failure=now - 3600)
    idle = make_sub(store, "https://push/idle", created=now - 9 * 86400)
    quiet = make_sub(store, "https://push/quiet", created=now - 9 * 86400,
                     last_success=now - 8 * 86400)
    sender.plan = lambda s, n: 400
    w = make_worker()
    w.enqueue("user/other", "content")  # no subscription there; prune runs
    assert w.wait_idle(5)
    assert store.get(failing.id) is None
    for kept in (recent, idle, quiet):
        assert store.get(kept.id) is not None


def test_prune_runs_for_idle_subscriptions_of_any_collection(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker]) -> None:
    idle = make_sub(store, "https://push/idle", path="user/quiet",
                    created=time.time() - 9 * 86400)
    w = make_worker()
    w.enqueue("user/cal", "content")
    assert w.wait_idle(5)
    assert store.get(idle.id) is not None
    assert not sender.calls


def test_expired_subscription_never_notified(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker],
        monkeypatch: pytest.MonkeyPatch) -> None:
    live = make_sub(store, "https://push/live")
    dead = make_sub(store, "https://push/dead", expires=time.time() - 1)
    w = make_worker()
    # The worker checks again: the store filters at an earlier moment.
    monkeypatch.setattr(store, "for_path", lambda path: [live, dead])
    w.enqueue("user/cal", "content")
    assert w.wait_idle(5)
    assert sender.ids() == [live.id]


def test_skip_and_skip_all(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker]) -> None:
    a = make_sub(store, "https://push/a")
    b = make_sub(store, "https://push/b")
    w = make_worker()
    w.enqueue("user/cal", "content", skip=[a.id])
    assert w.wait_idle(5)
    assert sender.ids() == [b.id]
    w.enqueue("user/cal", "content", skip_all=True)
    assert w.wait_idle(5)
    assert sender.ids() == [b.id]


def test_skip_applies_to_the_skipped_event_only(
        store: SubscriptionStore, sender: Sender,
        manual: Callable[..., Tuple[worker.Worker, Clock]]) -> None:
    a = make_sub(store, "https://push/a")
    b = make_sub(store, "https://push/b")
    w, clock = manual(merge_delay=1.0)
    # a is skipped for the first content event only: still told of the
    # second. Property is skipped for both; only b hears of it.
    w.enqueue("user/cal", "content", skip=[a.id])
    w.enqueue("user/cal", "content", skip=[b.id])
    w.enqueue("user/cal", "property", skip=[a.id])
    clock.now += 2
    w.run_due()
    by_id = {c[0].id: c[1] for c in sender.calls}
    assert b"content-update" in by_id[a.id]
    assert b"property-update" not in by_id[a.id]
    assert b"content-update" in by_id[b.id]
    assert b"property-update" in by_id[b.id]
    # skipped by every event of the batch: nothing for it
    sender.calls.clear()
    w.enqueue("user/cal", "content", skip=[a.id])
    w.enqueue("user/cal", "content", skip=[a.id, b.id])
    clock.now += 2
    w.run_due()
    assert sender.ids() == [b.id]
    sender.calls.clear()
    w.enqueue("user/cal", "content", skip_all=True)
    w.enqueue("user/cal", "content", skip=[a.id])
    clock.now += 2
    w.run_due()
    assert sender.ids() == [b.id]


def test_no_message_when_may_read_false(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker]) -> None:
    ok = make_sub(store, "https://push/ok", user="alice")
    make_sub(store, "https://push/no", user="bob")
    w = make_worker(may_read=lambda sub: sub.user == "alice")
    w.enqueue("user/cal", "content")
    assert w.wait_idle(5)
    assert sender.ids() == [ok.id]


def test_no_retry_when_may_read_turns_false(
        store: SubscriptionStore, sender: Sender,
        manual: Callable[..., Tuple[worker.Worker, Clock]]) -> None:
    make_sub(store)
    sender.plan = lambda s, n: 500
    w, clock = manual(retry_delays=(10.0,), merge_delay=0)
    w.enqueue("user/cal", "content")
    w.run_due()
    w.may_read = lambda sub: False
    clock.now += 11
    w.run_due()
    assert len(sender.calls) == 1


def test_no_retry_after_subscription_removed(
        store: SubscriptionStore, sender: Sender,
        manual: Callable[..., Tuple[worker.Worker, Clock]]) -> None:
    sub = make_sub(store)
    sender.plan = lambda s, n: 500
    w, clock = manual(retry_delays=(10.0,), merge_delay=0)
    w.enqueue("user/cal", "content")
    w.run_due()
    store.remove(sub.id)
    clock.now += 11
    w.run_due()
    assert len(sender.calls) == 1


def test_send_exception_does_not_kill_worker(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker],
        caplog: pytest.LogCaptureFixture) -> None:
    make_sub(store)
    sender.exception = RuntimeError("boom")
    w = make_worker(retry_delays=())
    with caplog.at_level(logging.WARNING, logger="radicale"):
        w.enqueue("user/cal", "content")
        assert w.wait_idle(5)
    assert len(sender.calls) == 1
    assert "raised" in caplog.text
    sender.exception = None
    w.enqueue("user/cal", "content")
    assert w.wait_idle(5)
    assert len(sender.calls) == 2


def test_store_error_is_logged_and_does_not_kill_worker(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker],
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture) -> None:
    make_sub(store)
    original = store.for_path
    calls: List[str] = []

    def broken(path: str) -> Any:
        calls.append(path)
        if len(calls) == 1:
            raise OSError("disk")
        return original(path)
    monkeypatch.setattr(store, "for_path", broken)
    w = make_worker()
    with caplog.at_level(logging.ERROR, logger="radicale"):
        w.enqueue("user/cal", "content")
        assert w.wait_idle(5)
    assert not sender.calls
    assert "treating push as off" in caplog.text
    w.enqueue("user/cal", "content")
    assert w.wait_idle(5)
    assert len(sender.calls) == 1


def test_token_error_is_logged_and_does_not_kill_worker(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker]) -> None:
    make_sub(store)
    broken = [True]

    def token_for(path: str) -> Optional[str]:
        if broken[0]:
            raise RuntimeError("no token")
        return None
    w = make_worker(token_for=token_for)
    w.enqueue("user/cal", "content")
    assert w.wait_idle(5)
    assert not sender.calls
    broken[0] = False
    w.enqueue("user/cal", "content")
    assert w.wait_idle(5)
    assert len(sender.calls) == 1


def test_message_headers_topic_and_urgency(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker]) -> None:
    make_sub(store)
    w = make_worker()
    w.enqueue("user/cal", "content")
    assert w.wait_idle(5)
    _, payload, headers = sender.calls[0]
    assert headers == {"Topic": "topic-user-cal", "Urgency": "low",
                       "TTL": str(3 * 24 * 3600)}
    assert b"<P:topic>topic-user-cal</P:topic>" in payload


def test_message_ttl_comes_from_the_constant(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker],
        monkeypatch: pytest.MonkeyPatch) -> None:
    make_sub(store)
    monkeypatch.setattr(worker, "TTL", 777)
    w = make_worker()
    w.enqueue("user/cal", "content")
    assert w.wait_idle(5)
    assert sender.calls[0][2]["TTL"] == "777"


def test_enqueue_returns_immediately_while_send_blocks(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker]) -> None:
    make_sub(store)
    sender.release = threading.Event()
    w = make_worker()
    w.enqueue("user/cal", "content")
    assert sender.entered.wait(5)
    start = time.monotonic()
    for _ in range(20):
        w.enqueue("user/cal", "content")
    assert time.monotonic() - start < 0.5
    sender.release.set()
    assert w.wait_idle(5)


def test_enqueue_never_raises(make_worker: Callable[..., worker.Worker],
                              monkeypatch: pytest.MonkeyPatch,
                              caplog: pytest.LogCaptureFixture) -> None:
    w = make_worker()

    def boom() -> None:
        raise RuntimeError("no threads")
    monkeypatch.setattr(w, "_ensure_thread", boom)
    with caplog.at_level(logging.ERROR, logger="radicale"):
        w.enqueue("user/cal", "content")
    assert "cannot queue" in caplog.text


def test_thread_is_lazy_daemon_and_stop_joins_it(
        store: SubscriptionStore, make_worker: Callable[..., worker.Worker]
        ) -> None:
    w = make_worker()
    assert w._thread is None
    w.enqueue("user/cal", "content")
    thread = w._thread
    assert thread is not None and thread.daemon and thread.is_alive()
    w.stop()
    assert not thread.is_alive()
    w.enqueue("user/cal", "content")
    assert not w._batches


# default_send ---------------------------------------------------------------

class Server:
    def __init__(self) -> None:
        self.requests: List[Tuple[str, Dict[str, str], bytes]] = []
        self.status = 201
        self.headers: Dict[str, str] = {}
        self.body = b""
        self.trickle: Optional[str] = None
        self.keepalive = False
        server = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", 0))
                data = self.rfile.read(length)
                server.requests.append((
                    self.path,
                    {k.lower(): v for k, v in self.headers.items()}, data))
                if server.trickle is not None:
                    self.trickle(server.trickle)
                    return
                self.protocol_version = (
                    "HTTP/1.1" if server.keepalive else "HTTP/1.0")
                self.send_response(server.status)
                for key, value in server.headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(server.body)))
                self.end_headers()
                self.wfile.write(server.body)

            def trickle(self, where: str) -> None:
                # One byte every 50 ms, in the headers or in the body, until
                # the client goes away.
                try:
                    if where == "body":
                        self.send_response(200)
                        self.send_header("Content-Length", "1000000")
                        self.end_headers()
                    else:
                        self.wfile.write(b"HTTP/1.1 200 ")
                    while True:
                        self.wfile.write(b"x" if where == "body" else b"y")
                        self.wfile.flush()
                        time.sleep(0.05)
                except OSError:
                    pass

            def log_message(self, *args: Any) -> None:
                pass

        self.httpd = http.server.ThreadingHTTPServer(
            ("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, args=(0.01,))
        self.thread.start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join()


@pytest.fixture
def server() -> Iterator[Server]:
    s = Server()
    yield s
    s.close()


@pytest.fixture
def keys(tmp_path: Any) -> Any:
    pytest.importorskip("py_vapid")
    pytest.importorskip("pywebpush")
    from radicale.push.vapid import VapidKeys
    return VapidKeys.load_or_create(str(tmp_path / "keys"))


def real_sub(url: str) -> Subscription:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    point = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint)
    return Subscription(
        id="x", user="u", groups=[], path="user/cal", push_resource=url,
        content_encoding="aes128gcm",
        p256dh=base64.urlsafe_b64encode(point).rstrip(b"=").decode(),
        auth=base64.urlsafe_b64encode(bytes(range(16))).rstrip(b"=").decode(),
        content_depth=1, property_depth=None, property_names=[],
        expires=1e12, last_success=None, first_failure=None, created=0.0)


HEADERS = {"Topic": "abc", "Urgency": "low", "TTL": "259200"}
PAYLOAD = b"<P:push-message>plain xml</P:push-message>"


def send(keys: Any, sub: Subscription, allow_private: bool = True,
         allow_http: bool = True) -> Tuple[int, Optional[float]]:
    return worker.default_send(
        sub, PAYLOAD, HEADERS, keys, "mailto:admin@example.org",
        allow_private, allow_http)


def test_default_send_encrypts_and_signs(keys: Any, server: Server) -> None:
    assert send(keys, real_sub(server.url + "/push/1")) == (201, None)
    path, headers, body = server.requests[0]
    assert path == "/push/1"
    assert headers["authorization"].startswith("vapid ")
    assert headers["content-encoding"] == "aes128gcm"
    assert headers["ttl"] == "259200"
    assert headers["topic"] == "abc"
    assert headers["urgency"] == "low"
    assert PAYLOAD not in body and b"plain xml" not in body


def test_default_send_returns_status_and_retry_after(
        keys: Any, server: Server) -> None:
    server.status = 503
    server.headers = {"Retry-After": "42"}
    assert send(keys, real_sub(server.url)) == (503, 42.0)
    server.status = 410
    server.headers = {}
    assert send(keys, real_sub(server.url)) == (410, None)


@pytest.mark.parametrize("value, expected", [
    ("120", 120.0), ("-5", 0.0), ("soon", None), ("", None),
    ("1.5", None), ("9" * 6000, None)])
def test_retry_after_seconds(value: str, expected: Optional[float]) -> None:
    assert worker._retry_after(value) == expected
    assert worker._retry_after(None) is None


def test_retry_after_http_date() -> None:
    from email.utils import formatdate
    value = worker._retry_after(formatdate(time.time() + 60, usegmt=True))
    assert value is not None and 55 < value <= 60
    assert worker._retry_after(
        formatdate(time.time() - 60, usegmt=True)) == 0.0


def test_default_send_does_not_follow_redirects(
        keys: Any, server: Server) -> None:
    server.status = 302
    server.headers = {"Location": server.url + "/elsewhere"}
    assert send(keys, real_sub(server.url + "/push")) == (302, None)
    assert [r[0] for r in server.requests] == ["/push"]


def test_default_send_without_response_is_status_0(keys: Any) -> None:
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    assert send(keys, real_sub("http://127.0.0.1:%d" % port)) == (0, None)


def test_default_send_checks_the_url_again(
        keys: Any, server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: List[Any] = []

    def refuse(url: str, allow_private: bool, allow_http: bool = False
               ) -> None:
        seen.append((url, allow_private, allow_http))
        raise ValueError("refused")
    monkeypatch.setattr(security, "check_push_url", refuse)
    assert send(keys, real_sub(server.url), allow_private=False,
                allow_http=False) == (worker.NOT_RETRYABLE, None)
    assert seen == [(server.url, False, False)]
    assert not server.requests


def test_default_send_refuses_a_host_that_resolves_to_a_private_address(
        keys: Any, server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    # The URL check passes (as when DNS answers differently the second
    # time), but the host resolves to loopback: no connection is made. The
    # check of the connected peer is covered by
    # test_default_send_closes_the_refused_socket.
    monkeypatch.setattr(security, "check_push_url", lambda *a: None)
    assert send(keys, real_sub(server.url), allow_private=False) == (
        worker.NOT_RETRYABLE, None)
    assert not server.requests


def test_default_send_allows_a_private_peer_when_configured(
        keys: Any, server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(security, "check_push_url", lambda *a: None)
    assert send(keys, real_sub(server.url), allow_private=True)[0] == 201


def test_default_send_session_settings(
        keys: Any, server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    import pywebpush
    seen: Dict[str, Any] = {}

    def webpush(info: Any, **kwargs: Any) -> None:
        seen.update(kwargs)
        session = kwargs["requests_session"]
        seen["verify"] = session.verify
        seen["trust_env"] = session.trust_env
        seen["https_pool"] = session.get_adapter(
            "https://a.example").poolmanager.pool_classes_by_scheme["https"]
        seen["response"] = session.post(
            info["endpoint"], timeout=kwargs["timeout"], data=b"x")
    monkeypatch.setattr(pywebpush, "webpush", webpush)
    monkeypatch.setattr(worker, "MAX_RESPONSE_BYTES", 10)
    server.body = b"0123456789" * 100
    send(keys, real_sub(server.url))
    assert seen["timeout"] == 10.0
    assert seen["ttl"] == 259200
    assert seen["verify"] is True and seen["trust_env"] is False
    # https gets the checking connection class too
    pool = seen["https_pool"]
    assert any(c.__name__ == "Checked" for c in pool.ConnectionCls.__mro__)
    assert seen["response"].content == b"0123456789"


def test_default_send_honours_the_ttl_header(
        keys: Any, server: Server) -> None:
    worker.default_send(real_sub(server.url), PAYLOAD,
                        dict(HEADERS, TTL="123"), keys, "mailto:a@b.c",
                        True, True)
    assert server.requests[0][1]["ttl"] == "123"


def test_default_send_closes_the_refused_socket(
        keys: Any, server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    import urllib3.util.connection as urllib3_connection
    monkeypatch.setattr(security, "check_push_url", lambda *a: None)
    # The check before connecting lets the address pass (DNS answered
    # differently), the check of the connected peer does not.
    answers = iter([None, ValueError("not public")])

    def check_public_address(address: str) -> None:
        answer = next(answers)
        if answer is not None:
            raise answer
    monkeypatch.setattr(security, "check_public_address",
                        check_public_address)
    socks: List[Any] = []
    original = urllib3_connection.create_connection

    def create_connection(*args: Any, **kwargs: Any) -> Any:
        sock = original(*args, **kwargs)
        socks.append(sock)
        return sock
    monkeypatch.setattr(urllib3_connection, "create_connection",
                        create_connection)
    assert send(keys, real_sub(server.url), allow_private=False) == (
        worker.NOT_RETRYABLE, None)
    assert len(socks) == 1 and socks[0].fileno() == -1
    assert not server.requests


@pytest.mark.parametrize("where", ["header", "body"])
def test_default_send_enforces_a_total_time_limit(
        keys: Any, server: Server, monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture, where: str) -> None:
    monkeypatch.setattr(worker, "MAX_SEND_SECONDS", 0.5)
    server.trickle = where
    result: List[Any] = []
    sub = real_sub(server.url + "/secret/TOKEN")

    def run() -> None:
        result.append(send(keys, sub))
    with caplog.at_level(logging.WARNING, logger="radicale"):
        thread = threading.Thread(target=run, daemon=True)
        start = time.monotonic()
        thread.start()
        thread.join(8)
    assert not thread.is_alive()
    assert time.monotonic() - start < 6
    assert result == [(0, None)]
    assert "time limit" in caplog.text
    assert "TOKEN" not in caplog.text and "127.0.0.1" not in caplog.text


def test_default_send_enforces_the_limit_during_the_tls_handshake(
        keys: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    import socket
    monkeypatch.setattr(worker, "MAX_SEND_SECONDS", 0.5)
    silent = socket.socket()
    silent.bind(("127.0.0.1", 0))
    silent.listen(5)  # accepts in the kernel, never answers
    sub = real_sub("https://127.0.0.1:%d/" % silent.getsockname()[1])
    result: List[Any] = []
    thread = threading.Thread(
        target=lambda: result.append(send(keys, sub)), daemon=True)
    try:
        thread.start()
        thread.join(5)
        assert not thread.is_alive()
        assert result == [(0, None)]
    finally:
        silent.close()


def test_default_send_stops_trying_addresses_at_the_deadline(
        keys: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    import socket as socket_module

    import urllib3.util.connection as urllib3_connection
    monkeypatch.setattr(worker, "SEND_TIMEOUT", 0.4)
    monkeypatch.setattr(worker, "MAX_SEND_SECONDS", 0.6)
    addresses = ["93.184.216.%d" % i for i in range(1, 7)]
    monkeypatch.setattr(
        socket_module, "getaddrinfo", lambda host, port, *a, **k: [
            (socket_module.AF_INET, socket_module.SOCK_STREAM, 6, "",
             (a_, port)) for a_ in addresses])
    attempts: List[float] = []

    def blackhole(address: Any, timeout: float, *args: Any) -> Any:
        attempts.append(timeout)
        time.sleep(timeout)  # what a dropped SYN does
        raise socket_module.timeout("timed out")
    monkeypatch.setattr(urllib3_connection, "create_connection", blackhole)
    start = time.monotonic()
    assert send(keys, real_sub("https://push.example.org/"),
                allow_private=False, allow_http=False) == (0, None)
    # six addresses of 0.4 s would take 2.4 s
    assert time.monotonic() - start < 1.2
    assert len(attempts) == 2 and attempts[0] == 0.4 and attempts[1] < 0.4


def test_default_send_refuses_a_connection_made_after_the_deadline(
        keys: Any, server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    import urllib3.util.connection as urllib3_connection
    monkeypatch.setattr(worker, "MAX_SEND_SECONDS", 0.3)
    original = urllib3_connection.create_connection

    def slow(*args: Any, **kwargs: Any) -> Any:
        time.sleep(0.6)  # the timer fires before the socket exists
        return original(*args, **kwargs)
    monkeypatch.setattr(urllib3_connection, "create_connection", slow)
    assert send(keys, real_sub(server.url)) == (0, None)
    assert not server.requests


def test_default_send_cleans_up(
        keys: Any, server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    import socket as socket_module
    dups: List[Any] = []
    original = socket_module.socket.dup

    def dup(self: Any) -> Any:
        result = original(self)
        dups.append(result)
        return result
    monkeypatch.setattr(socket_module.socket, "dup", dup)

    def timers() -> List[Any]:
        return [t for t in threading.enumerate()
                if isinstance(t, threading.Timer) and t.is_alive()]
    for status in (201, 500):
        server.status = status
        assert send(keys, real_sub(server.url))[0] == status
        deadline = time.time() + 2
        while timers() and time.time() < deadline:
            time.sleep(0.01)
        assert not timers()
    assert len(dups) == 2 and all(d.fileno() == -1 for d in dups)


def test_default_send_closes_pooled_connections(
        keys: Any, server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    import urllib3.util.connection as urllib3_connection
    socks: List[Any] = []
    original = urllib3_connection.create_connection

    def create_connection(*args: Any, **kwargs: Any) -> Any:
        sock = original(*args, **kwargs)
        socks.append(sock)
        return sock
    monkeypatch.setattr(urllib3_connection, "create_connection",
                        create_connection)
    server.keepalive = True
    send(keys, real_sub(server.url))
    assert len(socks) == 1 and socks[0].fileno() == -1


def test_default_send_survives_a_failing_close(
        keys: Any, server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    import socket as socket_module
    original = socket_module.socket.dup

    class Bad:
        def __init__(self, sock: Any) -> None:
            self.sock = sock

        def shutdown(self, how: int) -> None:
            self.sock.shutdown(how)

        def close(self) -> None:
            self.sock.close()
            raise OSError("close failed")
    monkeypatch.setattr(socket_module.socket, "dup",
                        lambda self: Bad(original(self)))
    assert send(keys, real_sub(server.url)) == (201, None)


def test_default_send_closes_the_socket_when_the_peer_cannot_be_read(
        keys: Any, server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    import socket as socket_module

    import urllib3.util.connection as urllib3_connection
    socks: List[Any] = []
    original = urllib3_connection.create_connection

    def create_connection(*args: Any, **kwargs: Any) -> Any:
        socks.append(original(*args, **kwargs))
        return socks[-1]

    def getpeername(self: Any) -> Any:
        raise OSError("not connected")
    monkeypatch.setattr(urllib3_connection, "create_connection",
                        create_connection)
    monkeypatch.setattr(socket_module.socket, "getpeername", getpeername)
    monkeypatch.setattr(security, "check_push_url", lambda *a: None)
    monkeypatch.setattr(security, "check_public_address", lambda a: None)
    assert send(keys, real_sub(server.url), allow_private=False) == (0, None)
    assert len(socks) == 1 and socks[0].fileno() == -1


def test_timer_firing_early_does_not_break_default_send(
        keys: Any, server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    # The timer runs at once, while connections are being set up.
    monkeypatch.setattr(worker, "MAX_SEND_SECONDS", 0.0)
    assert send(keys, real_sub(server.url)) == (0, None)


def test_default_send_closes_the_socket_when_dup_fails(
        keys: Any, server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    import socket as socket_module

    import urllib3.util.connection as urllib3_connection
    socks: List[Any] = []
    original = urllib3_connection.create_connection

    def create_connection(*args: Any, **kwargs: Any) -> Any:
        socks.append(original(*args, **kwargs))
        return socks[-1]

    def dup(self: Any) -> Any:
        raise OSError("no descriptors")
    monkeypatch.setattr(urllib3_connection, "create_connection",
                        create_connection)
    monkeypatch.setattr(socket_module.socket, "dup", dup)
    assert send(keys, real_sub(server.url)) == (0, None)
    assert len(socks) == 1 and socks[0].fileno() == -1


@pytest.mark.parametrize("status, expected", [(410, 410), (503, 503)])
def test_huge_retry_after_keeps_the_status(
        keys: Any, server: Server, status: int, expected: int) -> None:
    server.status = status
    server.headers = {"Retry-After": "9" * 400}
    assert send(keys, real_sub(server.url)) == (expected, 86400.0)


def test_410_with_a_huge_retry_after_removes_the_subscription(
        store: SubscriptionStore, make_worker: Callable[..., worker.Worker],
        keys: Any, server: Server) -> None:
    sub = make_sub(store, server.url, p256dh=real_sub("x").p256dh,
                   auth=real_sub("x").auth)
    server.status = 410
    server.headers = {"Retry-After": "9" * 400}
    w = make_worker(send=lambda s, p, h: worker.default_send(
        s, p, h, keys, "mailto:a@b.c", True, True))
    w.enqueue("user/cal", "content")
    assert w.wait_idle(5)
    assert store.get(sub.id) is None
    assert len(server.requests) == 1


class NoTimer:
    """A timer that never fires: the code itself must notice the time."""
    daemon = True

    def __init__(self, *args: Any) -> None:
        pass

    def start(self) -> None:
        pass

    def cancel(self) -> None:
        pass


def resolver(monkeypatch: pytest.MonkeyPatch, *addresses: str
             ) -> List[Tuple[Any, ...]]:
    """Resolve every host to ``addresses``; return the connect attempts."""
    import socket as socket_module

    import urllib3.util.connection as urllib3_connection
    attempts: List[Tuple[Any, ...]] = []

    def create_connection(address: Any, *args: Any) -> Any:
        attempts.append(address)
        raise socket_module.timeout("timed out")
    monkeypatch.setattr(
        socket_module, "getaddrinfo", lambda host, port, *a, **k: [
            (socket_module.AF_INET, socket_module.SOCK_STREAM, 6, "",
             (a_, port)) for a_ in addresses])
    monkeypatch.setattr(urllib3_connection, "create_connection",
                        create_connection)
    monkeypatch.setattr(security, "check_push_url", lambda *a: None)
    return attempts


def test_default_send_skips_private_addresses_before_connecting(
        keys: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    attempts = resolver(monkeypatch, "10.0.0.5", "93.184.216.34")
    assert send(keys, real_sub("https://push.example.org/"),
                allow_private=False, allow_http=False) == (0, None)
    assert attempts == [("93.184.216.34", 443)]


def test_default_send_refuses_a_host_with_only_private_addresses(
        keys: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    attempts = resolver(monkeypatch, "10.0.0.5", "127.0.0.1")
    assert send(keys, real_sub("https://push.example.org/"),
                allow_private=False, allow_http=False) == (
        worker.NOT_RETRYABLE, None)
    assert attempts == []


def test_default_send_allow_private_connects_to_private_addresses(
        keys: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    attempts = resolver(monkeypatch, "10.0.0.5", "10.0.0.5", "93.184.216.34")
    send(keys, real_sub("https://push.example.org/"), allow_private=True,
         allow_http=False)
    # each distinct address once
    assert attempts == [("10.0.0.5", 443), ("93.184.216.34", 443)]


def test_default_send_logs_the_time_limit_when_connecting_runs_out(
        keys: Any, monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture) -> None:
    attempts = resolver(monkeypatch, "93.184.216.34", "93.184.216.35")
    monkeypatch.setattr(worker, "MAX_SEND_SECONDS", -1.0)
    monkeypatch.setattr(worker.threading, "Timer", NoTimer)
    with caplog.at_level(logging.WARNING, logger="radicale"):
        assert send(keys, real_sub("https://push.example.org/"),
                    allow_private=False, allow_http=False) == (0, None)
    assert attempts == [] and "time limit" in caplog.text


def test_default_send_notices_the_deadline_after_connecting(
        keys: Any, server: Server, monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture) -> None:
    import urllib3.util.connection as urllib3_connection
    monkeypatch.setattr(worker, "MAX_SEND_SECONDS", 0.2)
    monkeypatch.setattr(worker.threading, "Timer", NoTimer)
    original = urllib3_connection.create_connection

    def slow(*args: Any, **kwargs: Any) -> Any:
        time.sleep(0.4)
        return original(*args, **kwargs)
    monkeypatch.setattr(urllib3_connection, "create_connection", slow)
    with caplog.at_level(logging.WARNING, logger="radicale"):
        assert send(keys, real_sub(server.url)) == (0, None)
    assert "time limit" in caplog.text and not server.requests


def test_default_send_notices_a_timer_that_fires_while_setting_up(
        keys: Any, server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    import socket as socket_module
    monkeypatch.setattr(worker, "MAX_SEND_SECONDS", 0.3)
    original = socket_module.socket.dup

    def slow_dup(self: Any) -> Any:
        time.sleep(0.6)  # the timer fires before the connection is known
        return original(self)
    monkeypatch.setattr(socket_module.socket, "dup", slow_dup)
    assert send(keys, real_sub(server.url)) == (0, None)
    assert not server.requests


def test_default_send_reads_the_body_without_read1(
        keys: Any, server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    import pywebpush
    import urllib3.response
    seen: Dict[str, Any] = {}

    def webpush(info: Any, **kwargs: Any) -> None:
        seen["response"] = kwargs["requests_session"].post(
            info["endpoint"], timeout=5, data=b"x")
    monkeypatch.setattr(pywebpush, "webpush", webpush)
    monkeypatch.setattr(worker, "MAX_RESPONSE_BYTES", 10)
    # urllib3 1.26 has no read1: the attribute is missing.

    def missing(self: Any) -> Any:
        raise AttributeError("read1")
    monkeypatch.setattr(urllib3.response.HTTPResponse, "read1",
                        property(missing))
    server.body = b"0123456789" * 100
    send(keys, real_sub(server.url))
    assert seen["response"].content == b"0123456789"


def test_default_send_does_not_log_the_push_url(
        keys: Any, caplog: pytest.LogCaptureFixture) -> None:
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    sub = real_sub("http://127.0.0.1:%d/secret/TOKEN" % port)
    with caplog.at_level(logging.WARNING, logger="radicale"):
        assert send(keys, sub) == (0, None)
    assert "failed (" in caplog.text and sub.id in caplog.text
    assert "TOKEN" not in caplog.text and str(port) not in caplog.text


def test_worker_does_not_log_the_message_of_a_send_error(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker],
        caplog: pytest.LogCaptureFixture) -> None:
    make_sub(store)
    sender.exception = RuntimeError("url /secret/TOKEN")
    w = make_worker(retry_delays=())
    with caplog.at_level(logging.DEBUG, logger="radicale"):
        w.enqueue("user/cal", "content")
        assert w.wait_idle(5)
    assert "raised RuntimeError" in caplog.text
    assert "TOKEN" not in caplog.text


def test_refused_target_is_not_retried(
        store: SubscriptionStore, server: Server, keys: Any,
        make_worker: Callable[..., worker.Worker],
        monkeypatch: pytest.MonkeyPatch) -> None:
    # The URL check passes, the connected peer (loopback) is refused.
    monkeypatch.setattr(security, "check_push_url", lambda *a: None)
    sub = make_sub(store, server.url, p256dh=real_sub("x").p256dh,
                   auth=real_sub("x").auth)
    attempts: List[Any] = []

    def counting(*args: Any) -> Any:
        attempts.append(args)
        return worker.default_send(
            args[0], args[1], args[2], keys, "mailto:a@b.c", False, True)
    w = make_worker(send=counting)
    w.enqueue("user/cal", "content")
    assert w.wait_idle(5)
    assert len(attempts) == 1 and not server.requests
    stored = store.get(sub.id)
    assert stored is not None and stored.first_failure is not None


def test_not_retryable_status_is_recorded_once(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker],
        caplog: pytest.LogCaptureFixture) -> None:
    sub = make_sub(store)
    sender.plan = lambda s, n: (worker.NOT_RETRYABLE, None)
    w = make_worker()
    with caplog.at_level(logging.WARNING, logger="radicale"):
        w.enqueue("user/cal", "content")
        assert w.wait_idle(5)
    assert "giving up" not in caplog.text
    assert len(sender.calls) == 1
    stored = store.get(sub.id)
    assert stored is not None and stored.first_failure is not None


def test_retry_after_is_capped_at_one_day() -> None:
    assert worker._retry_after("9" * 400) == 86400.0
    from email.utils import formatdate
    assert worker._retry_after("99999999") == 86400.0
    assert worker._retry_after("86400") == 86400.0
    assert worker._retry_after(
        formatdate(time.time() + 10 * 86400, usegmt=True)) == 86400.0


# One failing subscription must not cost the others their message -----------

def three(store: SubscriptionStore) -> List[Subscription]:
    return [make_sub(store, "https://push/%d" % i) for i in range(3)]


@pytest.mark.parametrize("what", [
    "record_success", "record_failure", "remove", "may_read"])
def test_failing_subscription_does_not_stop_the_others(
        store: SubscriptionStore, sender: Sender,
        manual: Callable[..., Tuple[worker.Worker, Clock]],
        monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
        what: str) -> None:
    subs = three(store)
    first = subs[0].id
    sender.plan = lambda s, n: {"record_failure": 500, "remove": 404}.get(
        what, 200) if s.id == first else 200

    def boom(*args: Any, **kwargs: Any) -> Any:
        if args[0] == first or getattr(args[0], "id", None) == first:
            raise OSError("disk")
    w, clock = manual()
    if what == "may_read":
        w.may_read = lambda sub: boom(sub) or True
    else:
        monkeypatch.setattr(store, what, boom)
    with caplog.at_level(logging.ERROR, logger="radicale"):
        w.enqueue("user/cal", "content")
        clock.now += 10
        w.run_due()
    assert sorted(sender.ids()) == sorted(
        [s.id for s in subs] if what != "may_read"
        else [s.id for s in subs[1:]])
    assert "subscription %s" % first in caplog.text


def test_failing_token_does_not_stop_other_collections(
        store: SubscriptionStore, sender: Sender,
        manual: Callable[..., Tuple[worker.Worker, Clock]]) -> None:
    make_sub(store, "https://push/a", path="user/a")
    b = make_sub(store, "https://push/b", path="user/b")

    def token_for(path: str) -> Optional[str]:
        if path == "user/a":
            raise RuntimeError("no token")
        return None
    w, clock = manual(token_for=token_for)
    w.enqueue("user/a", "content")
    w.enqueue("user/b", "content")
    clock.now += 10
    w.run_due()
    assert sender.ids() == [b.id]


def test_failing_collection_lookup_does_not_stop_other_collections(
        store: SubscriptionStore, sender: Sender,
        manual: Callable[..., Tuple[worker.Worker, Clock]],
        monkeypatch: pytest.MonkeyPatch) -> None:
    make_sub(store, "https://push/a", path="user/a")
    b = make_sub(store, "https://push/b", path="user/b")
    original = store.for_path

    def for_path(path: str) -> Any:
        if path == "user/a":
            raise OSError("disk")
        return original(path)
    monkeypatch.setattr(store, "for_path", for_path)
    w, clock = manual()
    w.enqueue("user/a", "content")
    w.enqueue("user/b", "content")
    clock.now += 10
    w.run_due()
    assert sender.ids() == [b.id]


def test_failing_retry_lookup_does_not_stop_other_retries(
        store: SubscriptionStore, sender: Sender,
        manual: Callable[..., Tuple[worker.Worker, Clock]],
        monkeypatch: pytest.MonkeyPatch) -> None:
    a = make_sub(store, "https://push/a")
    b = make_sub(store, "https://push/b")
    sender.plan = lambda s, n: 500 if n == 1 else 200
    w, clock = manual(retry_delays=(10.0,))
    w.enqueue("user/cal", "content")
    clock.now += 10
    w.run_due()
    original = store.get

    def get(sub_id: str) -> Any:
        if sub_id == a.id:
            raise OSError("disk")
        return original(sub_id)
    monkeypatch.setattr(store, "get", get)
    clock.now += 11
    w.run_due()
    assert sender.ids() == [a.id, b.id, b.id]


def test_retry_of_a_removed_subscription_is_dropped_quietly(
        store: SubscriptionStore, sender: Sender,
        manual: Callable[..., Tuple[worker.Worker, Clock]],
        caplog: pytest.LogCaptureFixture) -> None:
    a = make_sub(store, "https://push/a")
    b = make_sub(store, "https://push/b")
    sender.plan = lambda s, n: 500 if n == 1 else 200
    w, clock = manual(retry_delays=(10.0,))
    w.enqueue("user/cal", "content")
    clock.now += 10
    w.run_due()
    store.remove(a.id)
    with caplog.at_level(logging.ERROR, logger="radicale"):
        clock.now += 11
        w.run_due()
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert sender.ids() == [a.id, b.id, b.id]


def test_failing_record_failure_does_not_lose_the_retry(
        store: SubscriptionStore, sender: Sender,
        manual: Callable[..., Tuple[worker.Worker, Clock]],
        monkeypatch: pytest.MonkeyPatch) -> None:
    a = make_sub(store, "https://push/a")
    b = make_sub(store, "https://push/b")
    sender.plan = lambda s, n: 500 if n == 1 else 200
    original = store.record_failure

    def record_failure(sub_id: str) -> None:
        if sub_id == a.id:
            raise OSError("disk")
        original(sub_id)
    monkeypatch.setattr(store, "record_failure", record_failure)
    w, clock = manual(retry_delays=(10.0,), merge_delay=0)
    w.enqueue("user/cal", "content")
    w.run_due()
    assert set(w._retries) == {a.id, b.id}
    clock.now += 11
    w.run_due()
    assert sorted(sender.ids()) == sorted([a.id, b.id] * 2)


def test_stop_during_a_batch_sends_nothing_more(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker]) -> None:
    make_sub(store, "https://push/a")
    make_sub(store, "https://push/b")
    sender.release = threading.Event()
    w = make_worker()
    w.enqueue("user/cal", "content")
    assert sender.entered.wait(5)
    stopper = threading.Thread(target=w.stop)
    stopper.start()
    while not w._stopped:
        time.sleep(0.005)
    sender.release.set()
    stopper.join(10)
    assert len(sender.calls) == 1


def test_dead_thread_is_restarted(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker],
        monkeypatch: pytest.MonkeyPatch) -> None:
    make_sub(store)
    w = make_worker()

    # A thread that ends at once, as one that died would.
    monkeypatch.setattr(w, "_loop", lambda: None)
    w.enqueue("user/cal", "content")
    thread = w._thread
    assert thread is not None
    thread.join(5)
    assert not thread.is_alive()
    monkeypatch.undo()
    w.enqueue("user/cal", "content")
    assert w._thread is not thread
    assert w.wait_idle(5)
    assert len(sender.calls) == 1


def test_loop_backs_off_after_an_error(
        make_worker: Callable[..., worker.Worker],
        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(worker, "LOOP_ERROR_BACKOFF", 0.05)
    w = make_worker()
    calls: List[int] = []

    def next_due() -> Optional[float]:
        calls.append(1)
        raise ValueError("clock")
    monkeypatch.setattr(w, "_next_due", next_due)
    w.enqueue("user/cal", "content")
    time.sleep(0.4)
    w.stop()
    assert 3 <= len(calls) <= 15


# Other branches ------------------------------------------------------------

def test_skip_all_merges_with_other_events(
        store: SubscriptionStore, sender: Sender,
        manual: Callable[..., Tuple[worker.Worker, Clock]]) -> None:
    sub = make_sub(store)
    w, clock = manual(merge_delay=1.0)
    for first, second in [(False, True), (True, False)]:
        sender.calls.clear()
        w.enqueue("user/cal", "content", skip_all=first)
        w.enqueue("user/cal", "content", skip_all=second)
        clock.now += 2
        w.run_due()
        assert sender.ids() == [sub.id]
    sender.calls.clear()
    w.enqueue("user/cal", "content", skip_all=True)
    w.enqueue("user/cal", "content", skip_all=True)
    clock.now += 2
    w.run_due()
    assert not sender.calls


def test_skip_all_after_a_skip_keeps_the_skip(
        store: SubscriptionStore, sender: Sender,
        manual: Callable[..., Tuple[worker.Worker, Clock]]) -> None:
    a = make_sub(store, "https://push/a")
    b = make_sub(store, "https://push/b")
    w, clock = manual(merge_delay=1.0)
    w.enqueue("user/cal", "content", skip=[a.id])
    w.enqueue("user/cal", "content", skip_all=True)
    clock.now += 2
    w.run_due()
    assert sender.ids() == [b.id]


def test_thread_is_started_once(
        store: SubscriptionStore, make_worker: Callable[..., worker.Worker]
        ) -> None:
    w = make_worker()
    w.enqueue("user/cal", "content")
    thread = w._thread
    w.enqueue("user/cal", "content")
    assert w._thread is thread
    assert len([t for t in threading.enumerate()
                if t.name == "radicale-push"]) == 1


def test_worker_is_busy_while_sending(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker]) -> None:
    make_sub(store)
    sender.release = threading.Event()
    w = make_worker()
    w.enqueue("user/cal", "content")
    assert sender.entered.wait(5)
    assert w.wait_idle(0.1) is False
    sender.release.set()
    assert w.wait_idle(5) is True


def test_stop_drops_pending_retries(
        store: SubscriptionStore, sender: Sender,
        manual: Callable[..., Tuple[worker.Worker, Clock]]) -> None:
    make_sub(store)
    sender.plan = lambda s, n: 500
    w, clock = manual(merge_delay=0)
    w.enqueue("user/cal", "content")
    w.run_due()
    assert w._retries
    w.stop()
    assert not w._retries and not w._batches


def test_enqueue_survives_any_exception(
        make_worker: Callable[..., worker.Worker],
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture) -> None:
    w = make_worker()

    def boom() -> None:
        raise OSError("cannot start thread")
    monkeypatch.setattr(w, "_ensure_thread", boom)
    with caplog.at_level(logging.ERROR, logger="radicale"):
        w.enqueue("user/cal", "content")
    assert "cannot queue" in caplog.text


def test_prune_error_is_logged_and_worker_stays_idle_ready(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker],
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture) -> None:
    make_sub(store)

    def prune(*args: Any) -> int:
        raise OSError("disk")
    monkeypatch.setattr(store, "prune", prune)
    w = make_worker()
    with caplog.at_level(logging.ERROR, logger="radicale"):
        w.enqueue("user/cal", "content")
        assert w.wait_idle(5)
    assert len(sender.calls) == 1
    assert "cannot prune" in caplog.text


def test_thread_survives_an_error_in_the_loop(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker],
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture) -> None:
    make_sub(store)
    monkeypatch.setattr(worker, "LOOP_ERROR_BACKOFF", 0.01)
    w = make_worker()
    original = w._next_due
    failed: List[bool] = []

    def next_due() -> Optional[float]:
        if not failed:
            failed.append(True)
            raise ValueError("clock")
        return original()
    monkeypatch.setattr(w, "_next_due", next_due)
    with caplog.at_level(logging.ERROR, logger="radicale"):
        w.enqueue("user/cal", "content")
        assert w.wait_idle(5)
    assert "push thread failed" in caplog.text
    assert len(sender.calls) == 1


# The wiring in Push ---------------------------------------------------------

def make_push(tmp_path: Any, enabled: str = "true", **options: str) -> Any:
    from radicale import config, push
    configuration = config.load()
    configuration.update({
        "storage": {"filesystem_folder": str(tmp_path)},
        "push": dict({"enabled": enabled, "merge_delay": "0.02"},
                     **options)}, "test")
    return push.load(configuration, None, None)  # type: ignore


@pytest.fixture
def push_instance(tmp_path: Any) -> Iterator[Any]:
    pytest.importorskip("py_vapid")
    pytest.importorskip("pywebpush")
    instances: List[Any] = []

    def make(**kwargs: Any) -> Any:
        p = make_push(tmp_path, **kwargs)
        instances.append(p)
        return p
    yield make
    for p in instances:
        p.stop()


def test_push_wires_token_may_read_and_send(
        tmp_path: Any, push_instance: Callable[..., Any],
        sender: Sender) -> None:
    p = push_instance()
    make_sub(p.store, "https://push/a", user="alice")
    make_sub(p.store, "https://push/b", user="bob")
    p._send = sender
    p.token_for = lambda path: "TOKEN-" + path
    p.may_read = lambda sub: sub.user == "alice"
    p.worker.enqueue("user/cal", "content")
    assert p.worker.wait_idle(5)
    assert [c[0].user for c in sender.calls] == ["alice"]
    assert b"TOKEN-user/cal" in sender.calls[0][1]
    assert sender.calls[0][2]["Topic"] == p.topic_for("user/cal")


def test_push_default_send_uses_the_configuration(
        push_instance: Callable[..., Any]) -> None:
    import functools
    p = push_instance(allow_private_targets="true",
                      subject="mailto:me@example.org")
    assert isinstance(p._send, functools.partial)
    assert p._send.func is worker.default_send
    assert p._send.keywords["allow_private"] is True
    assert p._send.keywords["subject"] == "mailto:me@example.org"
    assert p._send.keywords["vapid"] is p.vapid_keys
    assert p.worker.merge_delay == 0.02
    assert p.worker.retry_delays == (30.0, 120.0, 600.0)


def test_push_stop_ends_the_thread(push_instance: Callable[..., Any]) -> None:
    p = push_instance()
    p.worker.enqueue("user/cal", "content")
    thread = p.worker._thread
    assert thread is not None and thread.is_alive()
    p.stop()
    assert not thread.is_alive()


def test_push_disabled_has_no_worker(tmp_path: Any) -> None:
    p = make_push(tmp_path, enabled="false")
    assert p.worker is None
    p.stop()


def test_property_only_subscription_gets_no_content_message(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker]) -> None:
    make_sub(store, content_depth=None, property_depth=0)
    w = make_worker()
    w.enqueue("user/cal", "content")
    w.enqueue("user/cal", "property")
    assert w.wait_idle(5)
    assert len(sender.calls) == 1
    assert b"property-update" in sender.calls[0][1]
    assert b"content-update" not in sender.calls[0][1]


def test_subscription_without_any_trigger_gets_nothing(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker]) -> None:
    make_sub(store, content_depth=None, property_depth=None)
    w = make_worker()
    w.enqueue("user/cal", "content")
    w.enqueue("user/cal", "property")
    assert w.wait_idle(5)
    assert sender.calls == []


def test_token_is_looked_up_only_for_content_messages(
        store: SubscriptionStore, sender: Sender,
        make_worker: Callable[..., worker.Worker]) -> None:
    make_sub(store, "https://push/a")
    make_sub(store, "https://push/b")
    w = make_worker()
    lookups: List[str] = []
    w.token_for = lambda path: lookups.append(path) or "tok"  # type: ignore
    w.enqueue("user/cal", "property")
    assert w.wait_idle(5)
    assert len(sender.calls) == 2 and lookups == []
    w.enqueue("user/cal", "content")
    assert w.wait_idle(5)
    assert len(sender.calls) == 4 and lookups == ["user/cal"]
