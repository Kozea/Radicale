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
The WebDAV-Push subscriptions, kept in ``subscriptions.json``.

Every operation is a read-modify-write under a ``pathutils.RwLock`` on
``<folder>/.Radicale.lock``. The lock is a ``flock`` on a file, so it
serializes threads, store objects and processes alike. It is not the storage
lock, because the worker thread has no request to hold that for. The lock is
not reentrant, so no method calls another public method.

Every operation, reads included, takes the exclusive lock (a read may move a
corrupt file aside), except a read that finds no subscriptions file: it has
nothing to protect, returns empty at once, and neither opens the lock file nor
creates anything. Registering and unregistering run on the request thread
by design (one short lock); sending notifications must stay off it.
An OSError, for example from moving a corrupt file aside, propagates; callers
treat a store error as "push off".

"""

import contextlib
import dataclasses
import json
import os
import secrets
import tempfile
import threading
import time
from typing import Any, Collection, Dict, Iterator, List, Optional, Tuple

from radicale import pathutils
from radicale.log import logger

SUBSCRIPTIONS_FILE = "subscriptions.json"
LOCK_FILE = ".Radicale.lock"
STALE_AFTER = 259200.0  # 3 days
# Only first_failure and the expiry decide what prune drops, but last_success
# is kept for information; an hourly granularity is enough for that.
SUCCESS_GRANULARITY = 3600.0


@dataclasses.dataclass
class Subscription:
    id: str
    user: str
    groups: List[str]
    path: str
    push_resource: str
    content_encoding: str
    p256dh: str
    auth: str
    content_depth: Optional[int]
    property_depth: Optional[int]
    property_names: List[str]
    expires: float
    last_success: Optional[float]
    first_failure: Optional[float]
    created: float


def _now() -> float:
    return time.time()


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_str_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


# name: (check, default) for each field; required-ness is
# defined by _REQUIRED, not by the defaults.
_STR = (lambda v: isinstance(v, str), None)
_OPT_NUMBER = (lambda v: v is None or _is_number(v), None)
_OPT_INT = (lambda v: v is None or (isinstance(v, int) and
                                    not isinstance(v, bool)), None)
_FIELDS: Dict[str, Tuple[Any, Any]] = {
    "id": _STR, "user": _STR, "path": _STR, "push_resource": _STR,
    "content_encoding": _STR, "p256dh": _STR, "auth": _STR,
    "groups": (_is_str_list, []), "property_names": (_is_str_list, []),
    "content_depth": _OPT_INT, "property_depth": _OPT_INT,
    "expires": (_is_number, None), "created": (_is_number, None),
    "last_success": _OPT_NUMBER, "first_failure": _OPT_NUMBER}
_REQUIRED = ("id", "user", "path", "push_resource", "content_encoding",
             "p256dh", "auth", "expires", "created")


def _parse_record(record: Any) -> Subscription:
    """Build a subscription from a JSON value, raising ValueError."""
    if not isinstance(record, dict):
        raise ValueError("not an object")
    values: Dict[str, Any] = {}
    for name, (check, default) in _FIELDS.items():
        if name not in record:
            if name in _REQUIRED:
                raise ValueError("missing field %r" % name)
            values[name] = list(default) if default is not None else None
            continue
        if not check(record[name]):
            raise ValueError("wrong type for field %r" % name)
        values[name] = record[name]
    return Subscription(**values)


class SubscriptionStore:
    def __init__(self, folder: str) -> None:
        self._folder = folder
        self._path = os.path.join(folder, SUBSCRIPTIONS_FILE)
        self._lock = pathutils.RwLock(os.path.join(folder, LOCK_FILE))
        # RwLock only detects two threads in its section (on Windows the file
        # lock does not keep them apart); this keeps them out of it.
        self._thread_lock = threading.Lock()
        # Only touched while the lock is held; the path without a lock
        # (no file, nothing to protect) must not touch it.
        self._dirty = False

    @contextlib.contextmanager
    def _locked(self, create: bool = False) -> Iterator[List[Subscription]]:
        """Yield the subscriptions under the write lock.

        The caller changes the yielded list in place. The file is rewritten
        only when the caller reports a change through ``self._dirty``. Only
        ``create`` makes the folder. Without it, a missing subscriptions file
        (never written, folder removed by the operator, or no user ever
        registered) means no subscriptions: that path yields an empty list
        without taking the lock, creating anything or touching shared state.

        """
        if create:
            os.makedirs(self._folder, 0o700, exist_ok=True)
        elif not os.path.exists(self._path):
            yield []
            return
        with self._thread_lock, self._lock.acquire("w"):
            subs = self._load()
            self._dirty = False
            yield subs
            if self._dirty:
                self._save(subs)

    def _load(self) -> List[Subscription]:
        try:
            with open(self._path, "rb") as f:
                data = json.loads(f.read().decode("utf-8"))
            if not isinstance(data, list):
                raise ValueError("the top level is not a list")
        except FileNotFoundError:
            return []
        except (ValueError, RecursionError) as e:  # JSON, Unicode, nesting
            self._quarantine(e)
            return []
        subs = []
        for record in data:
            try:
                subs.append(_parse_record(record))
            except ValueError as e:
                logger.warning("Ignoring a malformed push subscription in "
                               "%r: %s", self._path, e)
        return subs

    def _quarantine(self, error: Exception) -> None:
        """Move the unreadable file aside; never overwrite or delete it."""
        target = self._path + ".corrupt"
        n = 0
        while os.path.lexists(target):
            n += 1
            target = "%s.corrupt.%d" % (self._path, n)
        logger.error("The push subscriptions file %r is corrupt (%s). It is "
                     "moved to %r and push starts with no subscriptions.",
                     self._path, error, target)
        os.rename(self._path, target)

    def _save(self, subs: List[Subscription]) -> None:
        # mkstemp creates the file with mode 0600 and a unique name.
        fd, tmp = tempfile.mkstemp(dir=self._folder, prefix=".subscriptions-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump([dataclasses.asdict(s) for s in subs], f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self._path)
        finally:
            with contextlib.suppress(OSError):
                os.unlink(tmp)

    def upsert(self, sub: Subscription) -> Tuple[Subscription, bool]:
        """Store ``sub`` and return it with its id and whether it is new.

        The same ``(user, path, push_resource)`` replaces the stored
        subscription, keeping its id; another user's subscription with the
        same push resource and path is never touched. The id of ``sub``
        itself is ignored. Every other field comes from ``sub``, so
        ``created``, ``last_success`` and ``first_failure`` are reset. The
        caller passes the sanitised collection path here and to
        ``for_path`` (exact string match).

        """
        with self._locked(create=True) as subs:
            self._dirty = True
            for i, old in enumerate(subs):
                if (old.user, old.path, old.push_resource) == (
                        sub.user, sub.path, sub.push_resource):
                    subs[i] = dataclasses.replace(sub, id=old.id)
                    result = subs[i], False
                    break
            else:
                new = dataclasses.replace(
                    sub, id=secrets.token_urlsafe(16))
                subs.append(new)
                result = new, True
        # Not returned inside the with: when saving fails, PyPy 3.11 then
        # raises "'tuple' object is not callable" instead of the OSError.
        return result

    def count_others(self, sub: Subscription) -> Tuple[int, int]:
        """The unexpired subscriptions of ``sub.user`` and of ``sub.path``.

        The one that ``upsert`` would replace is not counted.

        """
        now = _now()
        with self._locked() as subs:
            others = [s for s in subs if s.expires > now and (
                s.user, s.path, s.push_resource) != (
                    sub.user, sub.path, sub.push_resource)]
            return (sum(s.user == sub.user for s in others),
                    sum(s.path == sub.path for s in others))

    def get(self, sub_id: str) -> Optional[Subscription]:
        with self._locked() as subs:
            return next((s for s in subs if s.id == sub_id), None)

    def get_many(self, sub_ids: Collection[str]) -> Dict[str, Subscription]:
        """The stored subscriptions among ``sub_ids``, in one pass."""
        wanted = frozenset(sub_ids)
        with self._locked() as subs:
            return {s.id: s for s in subs if s.id in wanted}

    def remove(self, sub_id: str) -> bool:
        with self._locked() as subs:
            kept = [s for s in subs if s.id != sub_id]
            changed = len(kept) != len(subs)
            if changed:
                self._dirty = True
            subs[:] = kept
            return changed

    def for_path(self, path: str) -> List[Subscription]:
        """The unexpired subscriptions of a collection.

        ``path`` must be the sanitised collection path (exact string match).

        """
        now = _now()
        with self._locked() as subs:
            return [s for s in subs if s.path == path and s.expires > now]

    def record_success(self, sub_id: str) -> None:
        now = _now()
        with self._locked() as subs:
            for s in subs:
                if s.id == sub_id and (
                        s.last_success is None or s.first_failure is not None
                        or now - s.last_success > SUCCESS_GRANULARITY):
                    s.last_success = now
                    s.first_failure = None
                    self._dirty = True

    def record_failure(self, sub_id: str) -> None:
        with self._locked() as subs:
            for s in subs:
                if s.id == sub_id and s.first_failure is None:
                    s.first_failure = _now()
                    self._dirty = True

    def distinct_active(self) -> List[Subscription]:
        """One unexpired subscription for each distinct destination.

        Destinations differ in push resource, p256dh or auth. Of duplicates
        the first stored (first in insertion order) wins.

        """
        now = _now()
        with self._locked() as subs:
            seen: Dict[Tuple[str, str, str], Subscription] = {}
            for s in subs:
                if s.expires > now:
                    seen.setdefault((s.push_resource, s.p256dh, s.auth), s)
            return list(seen.values())

    def clear(self) -> int:
        """Drop every subscription; return how many there were."""
        with self._locked() as subs:
            count = len(subs)
            if count:
                self._dirty = True
            subs.clear()
            return count

    def prune(self, now: float, stale_after: float = STALE_AFTER) -> int:
        """Drop expired and failing subscriptions; return how many.

        A subscription is dropped when it has expired, or when it has failed
        without a success since for more than ``stale_after`` seconds (its
        ``first_failure``, which a success clears). A subscription that was
        never notified, because nothing changed, is kept.

        """
        with self._locked() as subs:
            kept = [s for s in subs if s.expires > now and (
                s.first_failure is None or
                now - s.first_failure <= stale_after)]
            removed = len(subs) - len(kept)
            if removed:
                self._dirty = True
            subs[:] = kept
            return removed
