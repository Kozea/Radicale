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

import importlib.util
import os
from typing import Optional

from radicale import config
from radicale import rights as rights_
from radicale import storage as storage_
from radicale.log import logger
from radicale.push import vapid

MIN_MAX_LIFETIME = 3 * 24 * 3600
REQUIRED_MODULES = ("pywebpush", "py_vapid")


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
