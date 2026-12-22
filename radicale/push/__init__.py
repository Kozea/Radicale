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
WebDAV-Push (https://bitfire.at/webdav-push).

Needs ``pywebpush`` and ``py_vapid``. Radicale depends on them on Python 3.10
and later (PyPy: 3.11 and later); elsewhere they are absent and push stays
off. Neither module
is imported here, so the server starts without them.

"""

import dataclasses
import functools
import importlib.util
import os
import time
from email.utils import formatdate
from typing import Collection, Dict, FrozenSet, Iterable, Optional, Tuple
from urllib.parse import urlsplit

from radicale import config, pathutils
from radicale import rights as rights_
from radicale import storage as storage_
from radicale.log import logger
from radicale.push import security, vapid, worker, xml
from radicale.push.store import Subscription, SubscriptionStore
from radicale.push.worker import Send
from radicale.push.xml import InvalidSubscription, RegisterRequest

MIN_MAX_LIFETIME = 3 * 24 * 3600
DEFAULT_LIFETIME = 30 * 24 * 3600
MAX_PUSH_RESOURCE_LENGTH = 2048
MAX_PROPERTY_NAMES = 50
MAX_REGISTRATIONS = 50  # per user and per collection
MAX_DONT_NOTIFY_IDS = 32  # more ids in Push-Dont-Notify are ignored
REQUIRED_MODULES = ("pywebpush", "py_vapid")


@dataclasses.dataclass
class RegisterResult:
    status: int  # 201 for a new subscription, 204 for an update
    location: str
    expires: float


def load(configuration: config.Configuration,
         storage: storage_.BaseStorage,
         rights: rights_.BaseRights) -> "Push":
    return Push(configuration, storage, rights)


class Push:
    enabled: bool
    max_lifetime: int
    merge_delay: float
    subject: str
    allow_private_targets: bool
    vapid_keys: Optional["vapid.VapidKeys"]
    store: Optional[SubscriptionStore]
    worker: Optional["worker.Worker"]

    def __init__(self, configuration: config.Configuration,
                 storage: storage_.BaseStorage,
                 rights: rights_.BaseRights) -> None:
        self._storage = storage
        self._rights = rights
        self.max_lifetime = configuration.get("push", "max_lifetime")
        if self.max_lifetime < MIN_MAX_LIFETIME:
            logger.warning(
                "[push] max_lifetime %d is below the minimum of %d seconds, "
                "using the minimum", self.max_lifetime, MIN_MAX_LIFETIME)
            self.max_lifetime = MIN_MAX_LIFETIME
        self.merge_delay = configuration.get("push", "merge_delay")
        self.subject = configuration.get("push", "subject")
        self.allow_private_targets = configuration.get(
            "push", "allow_private_targets")
        mode = configuration.get("push", "enabled")
        missing = [name for name in REQUIRED_MODULES
                   if importlib.util.find_spec(name) is None]
        self.enabled = mode != "false" and not missing
        if mode == "true" and missing:
            logger.error(
                "[push] enabled = true, but the push libraries are missing "
                "(%s). They are installed with Radicale on Python 3.10 and "
                "later (PyPy: 3.11 and later); on Python 3.9 and PyPy 3.10 "
                "push stays unavailable. Set "
                "enabled = auto or false. WebDAV-Push is disabled",
                ", ".join(missing))
        self.vapid_keys = None
        self.store = None
        self.worker = None
        self._send: worker.Send = functools.partial(
            worker.default_send, vapid=None, subject=self.subject,
            allow_private=self.allow_private_targets)
        if self.enabled:
            folder = os.path.join(
                configuration.get("storage", "filesystem_folder"),
                ".Radicale.push")
            try:
                self.vapid_keys = vapid.VapidKeys.load_or_create(folder)
            except Exception:
                logger.error(
                    "[push] cannot load or create the VAPID key %r, "
                    "WebDAV-Push is disabled. If the key file is corrupt, "
                    "delete it to generate a new one (this invalidates "
                    "existing subscriptions); the exception below gives the "
                    "cause",
                    os.path.join(folder, vapid.KEY_FILE), exc_info=True)
                self.enabled = False
            else:
                self.store = SubscriptionStore(folder)
                self._send = functools.partial(
                    worker.default_send, vapid=self.vapid_keys,
                    subject=self.subject,
                    allow_private=self.allow_private_targets)
                self.worker = worker.Worker(
                    self.store, self.vapid_keys,
                    lambda sub, payload, headers: self._send(
                        sub, payload, headers),
                    lambda path: self.token_for(path),
                    lambda sub: self.may_read(sub), self.merge_delay)

    def token_for(self, path: str) -> Optional[str]:
        """The sync token of a calendar or address book (stripped ``path``).

        ``None`` for a principal, which is the home set and has none, and on
        any error. Runs on the worker thread.

        """
        try:
            with self._storage.acquire_lock("r"):
                collection = next(iter(self._storage.discover(
                    pathutils.unstrip_path(path, True))), None)
                if not isinstance(collection, storage_.BaseCollection) or (
                        not collection.tag):
                    return None
                return collection.sync()[0]
        except Exception:
            logger.error("[push] cannot get the sync token of %r", path,
                         exc_info=True)
            return None

    def may_read(self, sub: Subscription) -> bool:
        """Whether the owner of ``sub`` may still read its collection.

        ``Access.check("r", collection)``: ``r`` on a calendar or address
        book, ``R`` on a principal. For a path that no longer exists it is
        ``check("r")`` without an item: ``r`` or ``R`` on the path, or ``r``
        on its parent. Runs on the worker thread.

        """
        from radicale.app.base import Access  # circular at module level
        path = pathutils.unstrip_path(sub.path, True)
        # Inside the lock: the check reads the tag of the collection.
        with self._storage.acquire_lock("r"):
            collection = next(iter(self._storage.discover(path)), None)
            # A collection that is gone (deleted or moved) is judged by its
            # path alone, so its subscribers still hear of that.
            return Access(self._rights, sub.user, set(sub.groups),
                          path).check("r", collection)

    def notify(self, path: str, kind: str, skip: Collection[str] = (),
               skip_all: bool = False) -> None:
        """Queue a change of the collection ``path`` (``content`` or
        ``property``). Only queues; never changes the status of a request.

        """
        if self.worker is None:
            return
        logger.debug("[push] change of %r (%s)", path, kind)
        try:
            self.worker.enqueue(
                pathutils.strip_path(pathutils.sanitize_path(path)), kind,
                skip, skip_all)
        except Exception:
            logger.error("[push] cannot notify subscribers of %r", path,
                         exc_info=True)

    def parse_dont_notify(self, value: Optional[str], user: str
                          ) -> Tuple[bool, FrozenSet[str]]:
        """Read ``Push-Dont-Notify``: (skip all, ids of subscriptions).

        ``*`` alone skips all. Anything else is a list of registration URLs
        (``<prefix>/.push/<id>``, any prefix is accepted); malformed ones and
        those of other users are dropped. ``*`` mixed with URLs makes the
        header invalid.

        """
        if not value or self.store is None:
            return False, frozenset()
        raw = [e.strip() for e in value.split(",")]
        if "*" in raw:  # only unquoted
            return raw == ["*"], frozenset()
        ids: Dict[str, None] = {}  # ordered set
        for entry in raw:
            try:
                path = urlsplit(entry.strip('"').strip("<>").strip()).path
            except ValueError:  # e.g. an unbalanced "["
                continue
            _, marker, sub_id = path.rpartition("/.push/")
            if marker and sub_id and "/" not in sub_id:
                ids[sub_id] = None
        if not ids:
            return False, frozenset()
        try:
            found = self.store.get_many(list(ids)[:MAX_DONT_NOTIFY_IDS])
        except Exception:
            logger.error("[push] cannot read the push registrations",
                         exc_info=True)
            return False, frozenset()
        return False, frozenset(
            i for i, sub in found.items() if sub.user == user)

    def stop(self) -> None:
        # No production caller on purpose (BaseTest.teardown_method calls
        # it): the worker is a daemon thread, and a message lost at shutdown
        # is one clients may find by polling anyway.
        if self.worker is not None:
            self.worker.stop()

    def topic_for(self, path: str) -> str:
        assert self.vapid_keys is not None
        return self.vapid_keys.topic_for(path)

    def capable_kind(self, collection: object) -> Optional[str]:
        """What a resource can be subscribed for.

        ``"collection"`` is a calendar, an address book or a principal. In
        Radicale the principal (``/user/``) is also the home set, which holds
        the calendars and address books, so it takes content updates at depth
        1 too. The ``"principal"`` kind of ``xml.supported_triggers_element``
        therefore has no user here. Items and other collections give ``None``,
        as does everything while push is off.

        """
        if not self.enabled or not isinstance(
                collection, storage_.BaseCollection):
            return None
        if collection.tag in ("VCALENDAR", "VADDRESSBOOK") or (
                collection.is_principal):
            return "collection"
        return None

    def register(self, user: str, groups: Iterable[str], path: str,
                 request: RegisterRequest, base_prefix: str
                 ) -> RegisterResult:
        """Store a subscription of ``user`` for the collection ``path``.

        The caller has checked that the user may subscribe. Raises
        ``InvalidSubscription`` for a refused request; a store error
        propagates.

        """
        assert self.store is not None
        if len(request.push_resource) > MAX_PUSH_RESOURCE_LENGTH:
            raise InvalidSubscription("the push resource is too long")
        if len(request.property_names) > MAX_PROPERTY_NAMES:
            raise InvalidSubscription("too many property names")
        now = time.time()
        lifetime: float = DEFAULT_LIFETIME
        if request.expires is not None and request.expires > now:
            lifetime = request.expires - now
        expires = now + min(lifetime, self.max_lifetime)
        sub = Subscription(
            id="", user=user, groups=sorted(groups),
            path=pathutils.strip_path(pathutils.sanitize_path(path)),
            push_resource=request.push_resource,
            content_encoding=request.content_encoding, p256dh=request.p256dh,
            auth=request.auth, content_depth=request.content_depth,
            property_depth=request.property_depth,
            property_names=list(request.property_names), expires=expires,
            last_success=None, first_failure=None, created=now)
        # Before the DNS lookup. Not atomic with upsert: parallel requests
        # may pass the limit by a few.
        if max(self.store.count_others(sub)) >= MAX_REGISTRATIONS:
            logger.info("[push] too many registrations of %r or %r", user,
                        sub.path)
            raise InvalidSubscription("too many registrations")
        try:
            security.check_push_url(request.push_resource,
                                    self.allow_private_targets)
        except ValueError as e:
            raise InvalidSubscription(str(e)) from None
        sub, new = self.store.upsert(sub)
        logger.info("[push] %s subscription %s of %r on %r, triggers: "
                    "content=%s property=%s, expires in %d s",
                    "new" if new else "renewed", sub.id, user, sub.path,
                    sub.content_depth, sub.property_depth, expires - now)
        return RegisterResult(201 if new else 204,
                              "%s/.push/%s" % (base_prefix, sub.id), expires)

    def unregister(self, user: str, sub_id: str) -> int:
        """Remove a subscription: 204, 403 (other user) or 404."""
        assert self.store is not None
        sub = self.store.get(sub_id)
        if sub is None:
            return 404
        if sub.expires <= time.time():
            self.store.remove(sub_id)
            return 404
        if sub.user != user:
            return 403
        self.store.remove(sub_id)
        return 204

    def rotate_key(self, send: Optional[Send] = None) -> int:
        """Replace the VAPID key; return how many subscriptions were told.

        Each distinct destination gets a ``transports`` property update
        signed with the old key, so clients register again. Then the
        subscriptions are dropped (they are bound to the old key) and the
        new key is written. The key is prepared before any message, so a
        failure there changes nothing. A failed send is logged and does not
        stop the rotation. Dropping first means a crash before the new key
        is written leaves the old key and no subscriptions, which a rerun
        handles. The running server holds the old key, so it must be
        restarted.

        """
        if self.store is None or self.vapid_keys is None:
            raise RuntimeError("WebDAV-Push is not enabled")
        send = send or self._send
        # Before any message: a key that cannot be prepared (no hard links)
        # must leave the clients and the subscriptions alone.
        publish, discard = vapid.VapidKeys.prepare_rotation(os.path.dirname(
            self.vapid_keys.private_pem_path))
        try:
            payload = xml.build_push_message(
                None, False, True, None, rotate_transports=True)
            headers = {"Urgency": "low", "TTL": str(worker.TTL)}
            notified = 0
            for sub in self.store.distinct_active():
                try:
                    result = send(sub, payload, headers)
                    status = result[0] if isinstance(result, tuple) else result
                except Exception as e:
                    # No traceback: the message may hold the secret push URL.
                    logger.warning("[push] sending the key rotation to "
                                   "subscription %s raised %s", sub.id,
                                   type(e).__name__)
                    continue
                if 200 <= status < 300:
                    notified += 1
                else:
                    logger.warning("[push] the key rotation to subscription %s "
                                   "failed with status %d", sub.id, status)
            self.store.clear()
            publish()
            return notified
        except BaseException:
            discard()  # no temporary key file is left behind
            raise


def http_date(timestamp: float) -> str:
    return formatdate(timestamp, usegmt=True)
