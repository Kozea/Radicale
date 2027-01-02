# This file is part of Radicale - CalDAV and CardDAV server
# Copyright © 2026-2026 Christoph Haas <email@christoph-haas.de>
# Copyright © 2027-2027 Peter Bieringer <pb@bieringer.de>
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
import sys
import threading

import pytest

from radicale import config
from radicale import item as radicale_item
from radicale import pathutils, storage
from radicale.storage import multifilesystem


def _storage(folder, storage_options=None):
    """A storage with the cache on, since it is off by default."""
    configuration = config.load()
    options = {
        "filesystem_folder": str(folder),
        "filesystem_fsync": False,
        "cache_sync_token": True,
    }
    if storage_options:
        options.update(storage_options)
    configuration.update({"storage": options}, "test", privileged=True)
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
    if not pathutils.path_is_collision_free_case_sensitive(tmp_path):
        pytest.skip("TEMP is not case-sensitive (catch problem with hfsplus): %r" % tmp_path)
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


# The waiting here is the cache lock of lock.py, which serialises processes;
# that it also serialises the threads of one process is a property of flock on
# two file descriptors, and does not hold where the lock is LockFileEx.  No
# Windows system is at hand to look into that, so the test is hidden there for
# now, as the tests that need flock are in test_storage.py.
@pytest.mark.skipif(sys.platform == "win32", reason="LockFileEx does not serialise handles of one process")
def test_a_cold_token_is_walked_once_by_concurrent_readers(tmp_path,
                                                           monkeypatch):
    """Four readers that find no remembered token walk the collection once.

    A write drops the name, and the four requests of a webmail all arrive
    before the first of them has stored it again.  Walking is what the
    collection costs, so exactly one of them may do it.
    """
    if not pathutils.path_is_collision_free_case_sensitive(tmp_path):
        pytest.skip("TEMP is not case-sensitive (catch problem with hfsplus): %r" % tmp_path)
    storage_ = _storage(tmp_path)
    collection = _calendar(storage_)
    with storage_.acquire_lock("w"):
        collection.sync_token()
    os.remove(_ctag_path(collection))

    walked = []
    original = type(collection)._state_and_token_name

    def counting(self):
        walked.append(self.path)
        return original(self)

    monkeypatch.setattr(type(collection), "_state_and_token_name", counting)

    started = threading.Barrier(4, timeout=10)
    tokens = []

    def read():
        started.wait()
        tokens.append(collection.sync_token())

    readers = [threading.Thread(target=read) for _ in range(4)]
    for reader in readers:
        reader.start()
    for reader in readers:
        reader.join(10)

    assert not any(reader.is_alive() for reader in readers)
    assert len(tokens) == 4
    assert len(set(tokens)) == 1
    assert walked == [collection.path]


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


def test_the_cache_can_be_turned_off(tmp_path):
    """The option turns the remembering off; the token is still correct."""
    storage_ = _storage(tmp_path, {"cache_sync_token": False})
    assert storage_._cache_sync_token is False
    collection = _calendar(storage_)
    with storage_.acquire_lock("w"):
        token = collection.sync_token()
        assert collection.sync(token) == (token, ())
    assert not os.path.exists(_ctag_path(collection))


def test_the_cache_is_off_by_default(tmp_path):
    """Nothing is remembered unless it is asked for."""
    configuration = config.load()
    configuration.update({
        "storage": {
            "filesystem_folder": str(tmp_path),
            "filesystem_fsync": False,
        },
    }, "test", privileged=True)
    storage_ = storage.load(configuration)
    assert storage_._cache_sync_token is False
    collection = _calendar(storage_)
    with storage_.acquire_lock("w"):
        assert collection.sync_token().startswith(
            "http://radicale.org/ns/sync/")
    assert not os.path.exists(_ctag_path(collection))


def test_the_cache_is_off_when_the_mtime_resolution_is_coarse(tmp_path,
                                                              monkeypatch):
    """A coarse mtime makes the check meaningless, so nothing is remembered."""
    monkeypatch.setattr(multifilesystem.Storage, "_analyse_mtime",
                        lambda self: (10000000, 10, "ms"))
    storage_ = _storage(tmp_path)
    assert storage_._cache_sync_token is False
    collection = _calendar(storage_)
    with storage_.acquire_lock("w"):
        assert collection.sync_token().startswith(
            "http://radicale.org/ns/sync/")
    assert not os.path.exists(_ctag_path(collection))


def test_the_cache_is_off_when_the_mtime_test_fails(tmp_path, monkeypatch):
    """Without a mtime resolution there is nothing to trust, so no cache."""
    def failing(self):
        raise OSError("no utime here")

    monkeypatch.setattr(multifilesystem.Storage, "_analyse_mtime", failing)
    storage_ = _storage(tmp_path)
    assert storage_._cache_sync_token is False
    collection = _calendar(storage_)
    with storage_.acquire_lock("w"):
        assert collection.sync_token().startswith(
            "http://radicale.org/ns/sync/")
    assert not os.path.exists(_ctag_path(collection))
