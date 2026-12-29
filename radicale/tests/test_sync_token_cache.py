# This file is part of Radicale - CalDAV and CardDAV server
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

"""The sync token is remembered instead of being derived for every request.

Deriving it walks every item of the collection, and a client asks for the
token on every page load, several times at once, only to be told that nothing
changed.  These tests pin the remembering to the token, and the diffing that
an old token still gets.
"""

import os

from radicale import config
from radicale import item as radicale_item
from radicale import storage


def _storage(folder):
    configuration = config.load()
    configuration.update({
        "storage": {
            "filesystem_folder": str(folder),
            "filesystem_fsync": False,
        },
    }, "test", privileged=True)
    return storage.load(configuration)


def _event(uid):
    text = (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n"
        "BEGIN:VEVENT\r\nUID:%s\r\nSUMMARY:Event\r\n"
        "DTSTART:20130901T160000Z\r\nDTEND:20130901T170000Z\r\n"
        "END:VEVENT\r\nEND:VCALENDAR\r\n" % uid)
    return radicale_item.Item(collection_path="", text=text)


def _calendar(storage_):
    with storage_.acquire_lock("w"):
        return storage_.create_collection(
            "/user/cal/", items=[_event("event1")],
            props={"tag": "VCALENDAR"})[0]


def _ctag_path(collection):
    return os.path.join(collection._filesystem_path, ".Radicale.cache",
                        "sync-token", "current")


def test_sync_token_is_remembered(tmp_path, monkeypatch):
    """Reading the token back does not walk the collection."""
    storage_ = _storage(tmp_path)
    collection = _calendar(storage_)
    with storage_.acquire_lock("w"):
        token = collection.sync_token()
    assert os.path.exists(_ctag_path(collection))

    walked = []
    monkeypatch.setattr(
        type(collection), "get_all",
        lambda self: (walked.append(self.path), iter(()))[1])
    with storage_.acquire_lock("w"):
        assert collection.sync_token() == token
        assert collection.sync(token) == (token, ())
    assert walked == []


def test_a_write_drops_the_remembered_token(tmp_path):
    """A write makes the next read derive the token again."""
    storage_ = _storage(tmp_path)
    collection = _calendar(storage_)
    with storage_.acquire_lock("w"):
        token = collection.sync_token()
    with storage_.acquire_lock("w"):
        collection.upload("event2.ics", _event("event2"))
    assert not os.path.exists(_ctag_path(collection))
    with storage_.acquire_lock("w"):
        assert collection.sync_token() != token


def test_an_old_token_is_still_answered_with_a_diff(tmp_path):
    """The token a client brings is diffed against the current one."""
    storage_ = _storage(tmp_path)
    collection = _calendar(storage_)
    with storage_.acquire_lock("w"):
        first = collection.sync_token()
    with storage_.acquire_lock("w"):
        collection.upload("event2.ics", _event("event2"))
    with storage_.acquire_lock("w"):
        second, changes = collection.sync(first)
    assert second != first
    assert "event2.ics" in changes


def test_metadata_write_drops_the_remembered_token(tmp_path):
    """A collection property write drops the cache entry.

    The token itself does not cover the properties of a collection, so this
    only keeps the cache honest if that ever changes.
    """
    storage_ = _storage(tmp_path)
    collection = _calendar(storage_)
    with storage_.acquire_lock("w"):
        collection.sync_token()
    with storage_.acquire_lock("w"):
        collection.set_meta({"tag": "VCALENDAR", "D:displayname": "Renamed"})
    assert not os.path.exists(_ctag_path(collection))
