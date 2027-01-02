# This file is part of Radicale - CalDAV and CardDAV server
# Copyright © 2027-2027 David Huh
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

"""The remembered UIDs of the items of a collection.

A new item may only be stored if no other item has its UID, and finding that
out reads every item of the collection while the storage is locked.  With
``[storage] cache_uid`` the file name and the UID of each item are kept in one
file next to the other caches.

Every write of an item takes that file away before it changes the collection
and puts it back with the change applied, so a write that is interrupted leaves
no list behind.  A server that has the option turned off only takes it away.
All servers that share a collection folder share the list as well.

Files added or removed without Radicale are noticed through the modification
time of the collection folder, as for the sync token in ctag.py.  An item file
that is edited in place to get another UID is not noticed.
"""

import json
import os
from typing import Dict, Mapping, Optional, cast

from radicale import storage
from radicale.log import logger
from radicale.storage import multifilesystem
from radicale.storage.multifilesystem.base import CollectionBase


class CollectionPartUid(CollectionBase):

    _uids_path: str

    def __init__(self, storage_: "multifilesystem.Storage", path: str,
                 filesystem_path: Optional[str] = None) -> None:
        super().__init__(storage_, path, filesystem_path)
        self._uids_path = os.path.join(
            self._storage._get_collection_cache_subfolder(
                self._filesystem_path, ".Radicale.cache", "uid"),
            "current")

    def _uids_version(self) -> str:
        # Items above the size limit are skipped and not in the list, so it
        # does not fit anymore when the limit changes.
        return "%smax_resource_size=%d;" % (
            storage.CACHE_VERSION.decode(), self._storage._max_resource_size)

    def _load_uids(self) -> Optional[Dict[str, str]]:
        """The UID of each href, or None if there is no list to trust."""
        if not self._storage._cache_uid:
            return None
        try:
            with open(self._uids_path, encoding="ascii") as f:
                version, mtime_ns, uids = json.load(f)
            if not isinstance(uids, dict):
                raise ValueError("not a list of UIDs")
            if (version != self._uids_version() or
                    mtime_ns != os.stat(self._filesystem_path).st_mtime_ns):
                return None
        except (FileNotFoundError, NotADirectoryError):
            return None
        except (OSError, ValueError, TypeError) as e:
            logger.debug("Failed to read cached UIDs of %r: %s", self.path, e)
            return None
        return uids

    def _take_uids(self) -> Optional[Dict[str, str]]:
        """Load the list and remove it. Call this before a write."""
        uids = self._load_uids()
        try:
            os.remove(self._uids_path)
        except (FileNotFoundError, NotADirectoryError):
            pass
        except OSError as e:
            logger.debug("Failed to drop cached UIDs of %r: %s", self.path, e)
        return uids

    def _put_uids(self, uids: Optional[Dict[str, str]],
                  changes: Mapping[str, Optional[str]]) -> None:
        """Store the list again with ``changes``. Call this after a write.

        ``changes`` has the new UID of each href, or None if it is gone.
        """
        if uids is None:
            return
        for href, uid in changes.items():
            if uid is None:
                uids.pop(href, None)
            else:
                uids[href] = uid
        self._store_uids(uids)

    def _walk_uids(self) -> Dict[str, str]:
        """Read all items for their UIDs and remember them."""
        mtime_ns = None
        try:
            # Might be the first cache in the folder of the collection, which
            # changes the modification time.
            self._storage._makedirs_synced(os.path.dirname(self._uids_path))
            mtime_ns = os.stat(self._filesystem_path).st_mtime_ns
        except OSError as e:
            logger.debug("Failed to prepare cached UIDs of %r: %s",
                         self.path, e)
        uids = {cast(str, item.href): item.uid for item in self.get_all()}
        if mtime_ns is not None:
            self._store_uids(uids, mtime_ns)
        return uids

    def _store_uids(self, uids: Dict[str, str],
                    expected_mtime_ns: Optional[int] = None) -> None:
        """Remember ``uids``; failing to is not an error."""
        try:
            mtime_ns = os.stat(self._filesystem_path).st_mtime_ns
            if expected_mtime_ns is not None and mtime_ns != expected_mtime_ns:
                # changed while the items were read
                return
            # No atomic write and no fsync: what a crash cuts off is no valid
            # JSON and gets ignored, and every write would have to wait.
            with open(self._uids_path, "w", encoding="ascii") as f:
                json.dump((self._uids_version(), mtime_ns, uids), f)
        except OSError as e:
            logger.debug("Failed to store cached UIDs of %r: %s", self.path, e)
