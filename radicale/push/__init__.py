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
and later; on Python 3.9 they are absent and push stays off. Neither module
is imported here, so the server starts without them.

"""

import dataclasses
import functools
import importlib.util
import os
import time
from email.utils import formatdate
from typing import Callable, Iterable, Optional

from radicale import config, pathutils
from radicale import rights as rights_
from radicale import storage as storage_
from radicale.log import logger
from radicale.push import security, vapid, worker
from radicale.push.store import Subscription, SubscriptionStore
from radicale.push.xml import InvalidSubscription, RegisterRequest

MIN_MAX_LIFETIME = 3 * 24 * 3600
DEFAULT_LIFETIME = 30 * 24 * 3600
MAX_PUSH_RESOURCE_LENGTH = 2048
MAX_PROPERTY_NAMES = 50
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
    # The sync token of a collection path (stripped form), None for none.
    token_for: Callable[[str], Optional[str]]
    # Whether the owner of a subscription may still read its collection.
    may_read: Callable[[Subscription], bool]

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
                "later; on Python 3.9 push stays unavailable. Set "
                "enabled = auto or false. WebDAV-Push is disabled",
                ", ".join(missing))
        self.vapid_keys = None
        self.store = None
        self.worker = None
        self.token_for = lambda path: None
        self.may_read = lambda sub: True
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

    def stop(self) -> None:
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
        try:
            security.check_push_url(request.push_resource,
                                    self.allow_private_targets)
        except ValueError as e:
            raise InvalidSubscription(str(e)) from None
        now = time.time()
        lifetime: float = DEFAULT_LIFETIME
        if request.expires is not None and request.expires > now:
            lifetime = request.expires - now
        expires = now + min(lifetime, self.max_lifetime)
        sub, new = self.store.upsert(Subscription(
            id="", user=user, groups=sorted(groups),
            path=pathutils.strip_path(pathutils.sanitize_path(path)),
            push_resource=request.push_resource,
            content_encoding=request.content_encoding, p256dh=request.p256dh,
            auth=request.auth, content_depth=request.content_depth,
            property_depth=request.property_depth,
            property_names=list(request.property_names), expires=expires,
            last_success=None, first_failure=None, created=now))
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


def http_date(timestamp: float) -> str:
    return formatdate(timestamp, usegmt=True)
