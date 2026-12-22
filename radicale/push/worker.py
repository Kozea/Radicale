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
The sender of push messages: merges events, sends, retries, drops dead
subscriptions.

One daemon thread, started by the first ``enqueue``, does all the work, store
access and network I/O included, so a request never waits for either.
``pywebpush`` and ``requests`` are imported inside ``default_send``, because
they are absent on Python 3.9.

"""

import contextlib
import socket
import sys
import threading
import time
from email.utils import parsedate_to_datetime
from typing import (Any, Callable, Collection, Dict, FrozenSet, List, Optional,
                    Sequence, Tuple, Union)

from radicale.log import logger
from radicale.push import security, xml
from radicale.push.store import Subscription, SubscriptionStore

TTL = 3 * 24 * 3600  # the push service may keep a message for 3 days
RETRY_DELAYS = (30.0, 120.0, 600.0)
SEND_TIMEOUT = 10.0
MAX_SEND_SECONDS = 2 * SEND_TIMEOUT  # total time of one send
MAX_RETRY_AFTER = 24 * 3600.0
LOOP_ERROR_BACKOFF = 1.0
MAX_RESPONSE_BYTES = 64 * 1024
NOT_RETRYABLE = -1  # status of a send that was refused on purpose

# What a send callable returns: the HTTP status (0: no response), or the
# status and the Retry-After delay in seconds.
SendResult = Union[int, Tuple[int, Optional[float]]]
Send = Callable[[Subscription, bytes, Dict[str, str]], SendResult]

# Per kind of event: None (no event), or (skip every subscription, ids of
# the subscriptions to skip), the intersection over the merged events.
_Skip = Optional[Tuple[bool, FrozenSet[str]]]


def _merge_skip(current: _Skip, skip_all: bool,
                skip: FrozenSet[str]) -> _Skip:
    if current is None or current[0]:
        return skip_all, skip
    if skip_all:
        return current
    return False, current[1] & skip


class _Batch:
    def __init__(self, due: float) -> None:
        self.due = due
        self.content: _Skip = None
        self.property: _Skip = None


class _Retry:
    def __init__(self, sub: Subscription, content: bool, property_: bool,
                 attempt: int, due: float) -> None:
        self.sub = sub
        self.content = content
        self.property = property_
        self.attempt = attempt
        self.due = due


def _wants(state: _Skip, sub_id: str) -> bool:
    return state is not None and not state[0] and sub_id not in state[1]


class Worker:
    def __init__(self, store: SubscriptionStore, vapid: Any, send: Send,
                 token_for: Callable[[str], Optional[str]],
                 may_read: Callable[[Subscription], bool],
                 merge_delay: float,
                 retry_delays: Sequence[float] = RETRY_DELAYS,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.store = store
        self.vapid = vapid
        self.send = send
        self.token_for = token_for
        self.may_read = may_read
        self.merge_delay = merge_delay
        self.retry_delays = tuple(retry_delays)
        self._clock = clock
        self._cond = threading.Condition()
        self._batches: Dict[str, _Batch] = {}
        self._retries: Dict[str, _Retry] = {}
        self._busy = False
        self._stopped = False
        self._thread: Optional[threading.Thread] = None

    def enqueue(self, path: str, kind: str, skip: Collection[str] = (),
                skip_all: bool = False) -> None:
        """Note a change of the collection ``path`` (stripped, ``user/cal``).

        ``kind`` is ``"content"`` or ``"property"``. ``skip`` holds the ids
        of subscriptions that must not hear of this event. Never blocks on
        the network or the store and never raises.

        """
        try:
            with self._cond:
                if self._stopped:
                    return
                batch = self._batches.get(path)
                if batch is None:
                    batch = self._batches[path] = _Batch(
                        self._clock() + self.merge_delay)
                if kind == "property":
                    batch.property = _merge_skip(
                        batch.property, skip_all, frozenset(skip))
                else:
                    batch.content = _merge_skip(
                        batch.content, skip_all, frozenset(skip))
                self._ensure_thread()
                self._cond.notify_all()
        except Exception:
            logger.error("[push] cannot queue a push message", exc_info=True)

    def _ensure_thread(self) -> None:
        if not self._stopped and (
                self._thread is None or not self._thread.is_alive()):
            self._thread = threading.Thread(
                target=self._loop, name="radicale-push", daemon=True)
            self._thread.start()

    def wait_idle(self, timeout: float) -> bool:
        """Wait until nothing is queued, retrying or being sent."""
        with self._cond:
            return self._cond.wait_for(
                lambda: not (self._batches or self._retries or self._busy),
                timeout)

    def stop(self, timeout: float = 5.0) -> None:
        """Stop the thread; queued messages are dropped."""
        with self._cond:
            self._stopped = True
            self._batches.clear()
            self._retries.clear()
            self._cond.notify_all()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)

    def _next_due(self) -> Optional[float]:
        dues = [b.due for b in self._batches.values()]
        dues.extend(r.due for r in self._retries.values())
        return min(dues) if dues else None

    def _loop(self) -> None:
        while True:
            try:
                with self._cond:
                    while True:
                        if self._stopped:
                            return
                        due = self._next_due()
                        if due is None:
                            self._cond.wait()
                        elif due - self._clock() > 0:
                            self._cond.wait(due - self._clock())
                        else:
                            break
                self.run_due()
            except Exception:
                logger.error("[push] the push thread failed, continuing",
                             exc_info=True)
                with self._cond:
                    if not self._stopped:
                        self._cond.wait(LOOP_ERROR_BACKOFF)

    def run_due(self) -> None:
        """Send what is due now; the thread calls this, tests may too."""
        with self._cond:
            now = self._clock()
            batches = {p: b for p, b in self._batches.items() if b.due <= now}
            retries = {i: r for i, r in self._retries.items() if r.due <= now}
            for path in batches:
                del self._batches[path]
            for sub_id in retries:
                del self._retries[sub_id]
            if not (batches or retries):
                return
            self._busy = True
        try:
            self._process(batches, retries)
        except Exception:
            logger.error("[push] a batch of push messages failed, treating "
                         "push as off for it", exc_info=True)
        finally:
            try:
                self.store.prune(time.time())
            except Exception:
                logger.error("[push] cannot prune the subscriptions",
                             exc_info=True)
            with self._cond:
                self._busy = False
                self._cond.notify_all()

    def _process(self, batches: Dict[str, _Batch],
                 retries: Dict[str, _Retry]) -> None:
        # sub id -> subscription, content, property, attempt
        todo: Dict[str, List[Any]] = {}
        for path, batch in batches.items():
            try:
                subs = self.store.for_path(path)
            except Exception:
                logger.error("[push] cannot read the subscriptions of a "
                             "collection, treating push as off for it",
                             exc_info=True)
                continue
            for sub in subs:
                try:
                    # Only the registered triggers. A content event is a
                    # change of the members of the path, or of the path
                    # itself when its collection is deleted or moved.
                    content = _wants(batch.content, sub.id) and (
                        sub.content_depth is not None)
                    property_ = _wants(batch.property, sub.id) and (
                        sub.property_depth is not None)
                    if not (content or property_) or not self._allowed(sub):
                        continue
                    with self._cond:
                        # A newer event replaces a pending retry, and keeps
                        # what the retry had to say.
                        old = self._retries.pop(sub.id, None)
                    old = retries.pop(sub.id, old)
                    # A stale retry may carry a trigger the client has since
                    # dropped by registering again (rare, and its own data).
                    if old is not None:
                        content = content or old.content
                        property_ = property_ or old.property
                    todo[sub.id] = [sub, content, property_, 0]
                except Exception:
                    logger.error("[push] cannot prepare a push message for "
                                 "subscription %s", sub.id, exc_info=True)
        for sub_id, retry in retries.items():
            try:
                current = self.store.get(sub_id)
                if current is not None and self._allowed(current):
                    todo[sub_id] = [current, retry.content, retry.property,
                                    retry.attempt]
            except Exception:
                logger.error("[push] cannot prepare a retry for "
                             "subscription %s", sub_id, exc_info=True)
        topics: Dict[str, str] = {}
        tokens: Dict[str, Optional[str]] = {}
        for sub, content, property_, attempt in todo.values():
            if self._stopped:
                return
            try:
                if sub.path not in topics:
                    topics[sub.path] = self.vapid.topic_for(sub.path)
                topic = topics[sub.path]
                # Only a content update carries the token, and finding it
                # lists the collection.
                if content and sub.path not in tokens:
                    tokens[sub.path] = self.token_for(sub.path)
                token = tokens.get(sub.path) if content else None
                payload = xml.build_push_message(
                    topic, content, property_, token)
                headers = {"Topic": topic, "Urgency": "low",
                           "TTL": str(TTL)}
                self._deliver(
                    sub, payload, headers, content, property_, attempt)
            except Exception:
                logger.error("[push] cannot send a push message to "
                             "subscription %s", sub.id, exc_info=True)

    def _allowed(self, sub: Subscription) -> bool:
        return sub.expires > time.time() and self.may_read(sub)

    def _deliver(self, sub: Subscription, payload: bytes,
                 headers: Dict[str, str], content: bool, property_: bool,
                 attempt: int) -> None:
        retry_after: Optional[float] = None
        try:
            result = self.send(sub, payload, headers)
            if isinstance(result, tuple):
                status, retry_after = result
            else:
                status = result
        except Exception:
            # No traceback: the message may hold the secret push URL.
            logger.warning("[push] sending to subscription %s raised %s",
                           sub.id, sys.exc_info()[0].__name__)  # type: ignore
            status = 0
        if 200 <= status < 300:
            logger.info("[push] delivered a push message to subscription "
                        "%s (status %d, content=%s property=%s)",
                        sub.id, status, content, property_)
            self._record(self.store.record_success, sub.id)
            return
        if status in (404, 410):
            logger.info("[push] removing subscription %s: the push service "
                        "answered %d", sub.id, status)
            self._record(self.store.remove, sub.id)
            return
        retryable = status == 0 or status == 429 or status >= 500
        if retryable and attempt < len(self.retry_delays):
            delay = self.retry_delays[attempt]
            if status in (429, 503) and retry_after is not None:
                delay = max(delay, retry_after)
            logger.warning("[push] push to subscription %s failed with "
                           "status %d, retrying in %g seconds",
                           sub.id, status, delay)
            with self._cond:
                if not self._stopped:
                    self._retries[sub.id] = _Retry(
                        sub, content, property_, attempt + 1,
                        self._clock() + delay)
        elif status != NOT_RETRYABLE:
            logger.warning("[push] push to subscription %s failed with "
                           "status %d, giving up", sub.id, status)
        # After the retry is scheduled: a store error must not lose it.
        self._record(self.store.record_failure, sub.id)

    @staticmethod
    def _record(update: Callable[[str], Any], sub_id: str) -> None:
        try:
            update(sub_id)
        except Exception:
            logger.error("[push] cannot update subscription %s", sub_id,
                         exc_info=True)


def _retry_after(value: Optional[str]) -> Optional[float]:
    """Seconds from a Retry-After header: delta-seconds or an HTTP date."""
    if not value:
        return None
    try:
        # Clamp before float(): a huge integer overflows it.
        return float(min(max(0, int(value)), int(MAX_RETRY_AFTER)))
    except ValueError:
        pass
    try:
        seconds = parsedate_to_datetime(value).timestamp() - time.time()
        return min(max(0.0, seconds), MAX_RETRY_AFTER)
    except (TypeError, ValueError, OverflowError):
        return None


def default_send(sub: Subscription, payload: bytes, headers: Dict[str, str],
                 vapid: Any, subject: str, allow_private: bool,
                 allow_http: bool = False
                 ) -> Tuple[int, Optional[float]]:
    """Encrypt, sign and POST ``payload``; return status, Retry-After.

    The status is 0 when there was no response (worth a retry) and
    ``NOT_RETRYABLE`` when the target was refused on purpose. The push
    resource is user-supplied, so: the URL is checked again
    (``check_push_url``), the connection is refused when the peer is not a
    public address (unless ``allow_private``), redirects are not followed (a
    3xx is a failure), TLS is verified, no proxy or CA bundle from the
    environment is used, and at most 64 KiB of an answer is read. Once the
    name is resolved, each connection attempt and each socket operation
    takes at most 10 seconds, and the whole send at most 20 seconds (the
    attempts stop at the deadline and a timer cuts connections that are
    open). ``allow_http`` allows plain http and is for tests only.

    shortcut: name resolution is not bounded, because ``getaddrinfo`` cannot
    be interrupted; upgrade when a resolver that hangs matters.

    """
    import pywebpush
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.connection import HTTPConnection, HTTPSConnection
    from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
    from urllib3.util.connection import create_connection

    connections: List[Any] = []
    blocked: List[bool] = []
    expired = threading.Event()

    def expire() -> None:
        expired.set()
        for connection in list(connections):
            # Only shutdown of the duplicate: it reaches the connection (a
            # TLS socket would race its reader), wakes a blocked read, and
            # the owner closes the sockets.
            with contextlib.suppress(OSError):
                connection._raw.shutdown(socket.SHUT_RDWR)

    class Checked:
        # Connects to the resolved addresses within the deadline, checks the
        # peer before any TLS or request data goes out (this closes the DNS
        # rebinding window of check_push_url), and remembers the connection
        # so that the timer can cut it.
        _dns_host: str
        port: int
        source_address: Any
        socket_options: Any

        def _new_conn(self) -> Any:
            # _dns_host needs urllib3 1.26 or later, as requests does.
            sock = None
            error: Optional[BaseException] = None
            addresses = []
            for info in socket.getaddrinfo(
                    self._dns_host, self.port, type=socket.SOCK_STREAM):
                if info[4][0] not in addresses:
                    addresses.append(info[4][0])
            if not allow_private:
                # Never send a SYN to a non-public address; a private one
                # among public ones is skipped.
                public = []
                for address in addresses:
                    try:
                        security.check_public_address(address)
                        public.append(address)
                    except ValueError:
                        pass
                if not public:
                    blocked.append(True)
                    raise ValueError("the push resource host is not a "
                                     "public address")
                addresses = public
            for address in addresses:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    expired.set()
                    raise TimeoutError("the push time limit is over")
                try:
                    sock = create_connection(
                        (address, self.port), min(SEND_TIMEOUT, remaining),
                        self.source_address, self.socket_options)
                    break
                except OSError as e:
                    error = e
            if sock is None:
                raise error or OSError("no address to connect to")
            if time.monotonic() > deadline:
                expired.set()
            if expired.is_set():
                sock.close()
                raise TimeoutError("the push time limit is over")
            try:
                # A duplicate: urllib3 hands the socket to the TLS layer,
                # which takes over its descriptor, and a shutdown reaches
                # both.
                dup = sock.dup()
            except BaseException:
                sock.close()
                raise
            previous = getattr(self, "_raw", None)
            self._raw = dup  # before the timer can see the connection
            if previous is not None:
                previous.close()
            else:
                connections.append(self)
            if expired.is_set():  # the timer fired just now
                sock.close()
                raise TimeoutError("the push time limit is over")
            if not allow_private:
                try:
                    security.check_public_address(sock.getpeername()[0])
                except BaseException as e:
                    if isinstance(e, ValueError):
                        blocked.append(True)
                    sock.close()
                    raise
            return sock

    # Checked only declares the attributes it reads; port clashes in type.
    class Connection(Checked, HTTPConnection):  # type: ignore[misc]
        pass

    class SecureConnection(  # type: ignore[misc]
            Checked, HTTPSConnection):
        pass

    class Pool(HTTPConnectionPool):
        ConnectionCls = Connection

    class SecurePool(HTTPSConnectionPool):
        ConnectionCls = SecureConnection

    class Adapter(HTTPAdapter):
        def init_poolmanager(self, *args: Any, **kwargs: Any) -> None:
            super().init_poolmanager(*args, **kwargs)
            self.poolmanager.pool_classes_by_scheme = {
                "http": Pool, "https": SecurePool}

    class Session(requests.Session):
        def request(self, *args: Any, **kwargs: Any) -> Any:
            kwargs["allow_redirects"] = False
            kwargs["stream"] = True
            response = super().request(*args, **kwargs)
            # pywebpush reads the body itself; bound it.
            data = b""
            while len(data) < MAX_RESPONSE_BYTES:
                if time.monotonic() > deadline:
                    expired.set()
                    response.close()
                    raise TimeoutError("the push time limit is over")
                # read1 needs urllib3 2; requests allows 1.26, where read
                # waits for the full amount (the timer still cuts it). The
                # body is not decoded: pywebpush only needs it for an error
                # message, and the cap then counts the bytes on the wire.
                chunk = getattr(response.raw, "read1", response.raw.read)(
                    min(4096, MAX_RESPONSE_BYTES - len(data)))
                if not chunk:
                    break
                data += chunk
            response.close()
            response._content = data
            return response

    deadline = time.monotonic() + MAX_SEND_SECONDS
    session = Session()
    session.trust_env = False
    session.mount("http://", Adapter())
    session.mount("https://", Adapter())
    timer = threading.Timer(MAX_SEND_SECONDS, expire)
    timer.daemon = True
    timer.start()
    try:
        try:
            security.check_push_url(
                sub.push_resource, allow_private, allow_http)
        except ValueError:
            logger.warning("[push] subscription %s is refused: its push "
                           "resource is not a public https URL", sub.id)
            return NOT_RETRYABLE, None
        response = pywebpush.webpush(
            {"endpoint": sub.push_resource,
             "keys": {"p256dh": sub.p256dh, "auth": sub.auth}},
            data=payload, vapid_private_key=vapid.vapid,
            vapid_claims={"sub": subject},
            content_encoding=sub.content_encoding,
            timeout=SEND_TIMEOUT, ttl=int(headers.get("TTL", TTL)),
            headers={k: v for k, v in headers.items() if k != "TTL"},
            requests_session=session)
        return response.status_code, None
    except pywebpush.WebPushException as e:
        if e.response is not None:
            return e.response.status_code, _retry_after(
                e.response.headers.get("Retry-After"))
        error: BaseException = e
    except Exception as e:
        error = e
    finally:
        timer.cancel()
        session.close()
        for connection in connections:
            with contextlib.suppress(OSError):
                connection._raw.close()
            # Closes the socket now; PyPy would leave that to the collector.
            with contextlib.suppress(OSError):
                connection.close()
    # The message of an error can hold the secret push URL: log the type.
    if blocked:
        logger.warning("[push] subscription %s is refused: it connects to a "
                       "non-public address", sub.id)
        return NOT_RETRYABLE, None
    logger.warning("[push] push to subscription %s failed (%s%s)", sub.id,
                   type(error).__name__,
                   ", time limit" if expired.is_set() else "")
    return 0, None
