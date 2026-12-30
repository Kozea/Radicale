# This file is part of Radicale - CalDAV and CardDAV server
# Copyright © 2014 Jean-Marc Martins
# Copyright © 2012-2017 Guillaume Ayoub
# Copyright © 2017-2019 Unrud <unrud@outlook.com>
# Copyright © 2026 Christoph Haas <email@christoph-haas.de>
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

"""Remember a collection's sync token instead of deriving it every time.

Deriving the token walks every item of the collection, with a file operation
or two per item, and the answer only changes when the collection changes.
A client asks "has anything changed?" on every page load, and four such
questions arrive at once when a webmail lists the calendar: keeping the
derived name next to the other caches turns that walk into one file read.

Items added or removed behind Radicale's back are noticed through the
collection directory's modification time.  The content of an item file
changed in place is not noticed; write through the server, as its own tools
do, so that the name is dropped where it has to be.

The cache can be turned off with ``[storage] cache_sync_token``, and is not
used at all when the collection directory does not keep its mtimes apart
finitely enough for the check above to mean anything (measured at startup).
"""

import os
import re
from typing import Optional, TextIO, cast

from radicale.log import logger
from radicale.storage import multifilesystem
from radicale.storage.multifilesystem.base import CollectionBase

# The name of a sync token, as written by storage/multifilesystem/sync.py
TOKEN_NAME_RE = re.compile(r"^[0-9a-f]{64}$")


class CollectionPartCtag(CollectionBase):

    _ctag_path: str

    def __init__(self, storage_: "multifilesystem.Storage", path: str,
                 filesystem_path: Optional[str] = None) -> None:
        super().__init__(storage_, path, filesystem_path)
        # The "sync-token" cache is where the state behind a token already
        # lives, so the name of the current token belongs there too and
        # follows the same use_cache_subfolder_for_synctoken setting.
        self._ctag_path = os.path.join(
            self._storage._get_collection_cache_subfolder(
                self._filesystem_path, ".Radicale.cache", "sync-token"),
            "current")

    def _stored_token_name(self) -> Optional[str]:
        """The remembered token name, or None if there is none to trust."""
        if not self._storage._cache_sync_token:
            return None
        try:
            with open(self._ctag_path, encoding="ascii") as f:
                token_name, mtime_ns = f.read().split()
        except (FileNotFoundError, NotADirectoryError, ValueError):
            return None
        except OSError as e:
            logger.debug("Failed to read cached token of %r: %s",
                         self.path, e)
            return None
        if not TOKEN_NAME_RE.match(token_name):
            return None
        try:
            # Adding or removing a file behind our back changes this, so the
            # name is derived again instead of being trusted blindly.
            if str(os.stat(self._filesystem_path).st_mtime_ns) != mtime_ns:
                return None
        except OSError:
            return None
        return token_name

    def _store_token_name(self, token_name: str) -> None:
        """Remember ``token_name``; failing to is not an error."""
        if not self._storage._cache_sync_token:
            return
        try:
            mtime_ns = os.stat(self._filesystem_path).st_mtime_ns
            folder = os.path.dirname(self._ctag_path)
            self._storage._makedirs_synced(folder)
            with self._atomic_write(self._ctag_path, "w") as fo:  # type: ignore
                cast(TextIO, fo).write("%s %s\n" % (token_name, mtime_ns))
            self._storage._sync_directory(folder)
        except OSError as e:
            logger.debug("Failed to store cached token of %r: %s",
                         self.path, e)

    def _invalidate_token_name(self) -> None:
        """Drop the remembered token. The next read derives it again."""
        try:
            os.remove(self._ctag_path)
        except FileNotFoundError:
            pass
        except OSError as e:
            logger.debug("Failed to drop cached token of %r: %s",
                         self.path, e)
