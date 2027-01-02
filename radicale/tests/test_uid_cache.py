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

Looking for a UID reads every item of the collection.  These tests check that
the remembered list avoids that, and that it is never trusted when it does not
fit the files: a missed UID would allow the same event twice.
"""

import os
import shutil

import pytest

from radicale import config, storage
from radicale.item import Item
from radicale.storage import multifilesystem
from radicale.tests import BaseTest


def _storage(folder, **options):
    configuration = config.load()
    configuration.update({"storage": {
        "filesystem_folder": str(folder), "filesystem_fsync": False,
        "cache_uid": True, **options}}, "test", privileged=True)
    return storage.load(configuration)


@pytest.fixture
def storage_(tmp_path):
    storage_ = _storage(tmp_path)
    if not storage_._cache_uid:
        pytest.skip("TEMP does not keep mtimes apart")
    return storage_


def _text(uid):
    return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:test\r\n"
            "BEGIN:VEVENT\r\nUID:%s\r\nSUMMARY:Event\r\n"
            "DTSTART:20130901T160000Z\r\nDTEND:20130901T170000Z\r\n"
            "END:VEVENT\r\nEND:VCALENDAR\r\n" % uid)


def _event(uid):
    return Item(collection_path="", text=_text(uid))


def _calendar(storage_, name="cal", uids=("one", "two")):
    """A calendar with items whose names say nothing about their UIDs."""
    collection = storage_.create_collection(
        "/user/%s/" % name, props={"tag": "VCALENDAR"})[0]
    for uid in uids:
        collection.upload("name-of-%s.ics" % uid, _event(uid))
    return collection


def _open(storage_, name="cal"):
    return next(iter(storage_.discover("/user/%s/" % name)))


def _count_walks(monkeypatch):
    walks = []
    get_all = multifilesystem.Collection.get_all

    def counting(self):
        walks.append(self.path)
        return get_all(self)

    monkeypatch.setattr(multifilesystem.Collection, "get_all", counting)
    return walks


def test_items_are_read_only_once(storage_, monkeypatch):
    """Uploads, deletes and look-ups after the first one read no other item."""
    with storage_.acquire_lock("w"):
        collection = _calendar(storage_)
        walks = _count_walks(monkeypatch)
        assert not collection.has_uid("new")
        assert len(walks) == 1
        for i in range(3):
            collection = _open(storage_)
            assert not collection.has_uid("new%d" % i)
            collection.upload("file%d.ics" % i, _event("new%d" % i))
            assert collection.has_uid("new%d" % i)
        collection.delete("name-of-one.ics")
        assert not collection.has_uid("one")
        assert collection.has_uid("two")
        assert len(walks) == 1


def test_replaced_item_gives_its_uid_free(storage_, monkeypatch):
    with storage_.acquire_lock("w"):
        collection = _calendar(storage_)
        assert collection.has_uid("one")
        walks = _count_walks(monkeypatch)
        collection.upload("name-of-one.ics", _event("three"))
        assert not collection.has_uid("one")
        assert collection.has_uid("three")
        assert walks == []


def test_move_to_another_collection(storage_, monkeypatch):
    with storage_.acquire_lock("w"):
        source = _calendar(storage_)
        target = _calendar(storage_, "other", ["three"])
        assert source.has_uid("one") and not target.has_uid("one")
        walks = _count_walks(monkeypatch)
        item = source._get("name-of-one.ics")
        storage_.move(item, target, "moved.ics")
        assert not source.has_uid("one")
        assert source.has_uid("two")
        assert target.has_uid("one")
        assert target.has_uid("three")
        assert walks == []


def test_move_within_a_collection(storage_, monkeypatch):
    with storage_.acquire_lock("w"):
        collection = _calendar(storage_)
        assert collection.has_uid("one")
        walks = _count_walks(monkeypatch)
        # two objects for the same collection, as in a MOVE request
        item = collection._get("name-of-one.ics")
        storage_.move(item, _open(storage_), "moved.ics")
        assert collection.has_uid("one")
        collection.delete("moved.ics")
        assert not collection.has_uid("one")
        assert walks == []


def test_two_items_with_the_same_uid(storage_):
    """The UID stays in use until the second one is gone too."""
    with storage_.acquire_lock("w"):
        collection = _calendar(storage_)
        shutil.copy(
            os.path.join(collection._filesystem_path, "name-of-one.ics"),
            os.path.join(collection._filesystem_path, "copy.ics"))
        assert collection.has_uid("one")
        collection.delete("name-of-one.ics")
        assert collection.has_uid("one")
        collection.delete("copy.ics")
        assert not collection.has_uid("one")


@pytest.mark.parametrize("option_of_other", [True, False])
def test_two_servers_share_the_folder(tmp_path, storage_, option_of_other):
    """What one server writes, the other one knows, without mtimes."""
    other = _storage(tmp_path, cache_uid=option_of_other)
    with storage_.acquire_lock("w"):
        collection = _calendar(storage_)
        assert not collection.has_uid("new")
        folder = collection._filesystem_path
        stat = os.stat(folder)
    with other.acquire_lock("w"):
        _open(other).upload("file.ics", _event("new"))
        _open(other).delete("name-of-one.ics")
    if not option_of_other:
        # Even if both writes had happened in the same moment.
        os.utime(folder, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    with storage_.acquire_lock("w"):
        collection = _open(storage_)
        assert collection.has_uid("new")
        assert not collection.has_uid("one")


def test_two_servers_with_a_cache_folder_of_their_own(tmp_path):
    """A list that the other server can't reach does not fit anymore."""
    servers = [_storage(
        tmp_path / "shared", filesystem_cache_folder=str(tmp_path / name),
        use_cache_subfolder_for_synctoken=True) for name in ("a", "b")]
    if not servers[0]._cache_uid:
        pytest.skip("TEMP does not keep mtimes apart")
    with servers[0].acquire_lock("w"):
        collection = _calendar(servers[0])
        assert not collection.has_uid("new")
        assert collection._uids_path.startswith(str(tmp_path / "a"))
        assert os.path.exists(collection._uids_path)
        # The mtime is all there is to notice the other server, so don't
        # depend on how fast this test is.
        stat = os.stat(collection._filesystem_path)
    with servers[1].acquire_lock("w"):
        collection = _open(servers[1])
        collection.upload("file.ics", _event("new"))
        os.utime(collection._filesystem_path,
                 ns=(stat.st_atime_ns, stat.st_mtime_ns + 20000000))
    with servers[0].acquire_lock("w"):
        assert _open(servers[0]).has_uid("new")


def test_file_added_without_radicale(storage_):
    with storage_.acquire_lock("w"):
        collection = _calendar(storage_)
        assert not collection.has_uid("new")
        stat = os.stat(collection._filesystem_path)
        with open(os.path.join(collection._filesystem_path, "added.ics"),
                  "w", newline="") as f:
            f.write(_text("new"))
        os.utime(collection._filesystem_path,
                 ns=(stat.st_atime_ns, stat.st_mtime_ns + 20000000))
        assert collection.has_uid("new")


def test_file_edited_in_place_is_no_false_conflict(storage_):
    """A UID that the list still has but the file has not is free."""
    with storage_.acquire_lock("w"):
        collection = _calendar(storage_)
        assert collection.has_uid("one")
        with open(os.path.join(collection._filesystem_path,
                               "name-of-one.ics"), "w", newline="") as f:
            f.write(_text("changed"))
        assert not collection.has_uid("one")
        assert collection.has_uid("changed")


def test_interrupted_write_leaves_no_list(storage_, monkeypatch):
    """A server that dies in a write can't leave a list that looks valid."""
    with storage_.acquire_lock("w"):
        collection = _calendar(storage_)
        assert not collection.has_uid("new")
        stat = os.stat(collection._filesystem_path)

        def dies(*args):
            raise KeyboardInterrupt

        with monkeypatch.context() as patch:
            patch.setattr(multifilesystem.Collection, "_store_item_cache", dies)
            with pytest.raises(KeyboardInterrupt):
                collection.upload("file.ics", _event("new"))
        os.utime(collection._filesystem_path,
                 ns=(stat.st_atime_ns, stat.st_mtime_ns))
        assert collection.has_uid("new")


@pytest.mark.parametrize("content", [
    "", "[", "5", "cut off", "[1, 2, 3]", '["a", 1, {}]', '{"a": 1}', "\xff"])
def test_damaged_list_is_ignored(storage_, content):
    with storage_.acquire_lock("w"):
        collection = _calendar(storage_)
        assert collection.has_uid("one")
        with open(collection._uids_path, encoding="ascii") as f:
            stored = f.read()
        with open(collection._uids_path, "w", encoding="latin-1") as f:
            f.write(stored[:-9] if content == "cut off" else content)
        assert collection.has_uid("one")
        assert not collection.has_uid("new")


def test_list_of_another_size_limit_is_ignored(tmp_path, storage_):
    """Too large items are not in the list, so a new limit needs a new one."""
    with storage_.acquire_lock("w"):
        collection = _calendar(storage_)
        storage_._max_resource_size = 10
        assert not collection.has_uid("one")
    with _storage(tmp_path).acquire_lock("w"):
        assert _open(_storage(tmp_path)).has_uid("one")


def test_new_list_replaces_collection(storage_):
    """Overwriting a whole calendar does not keep the old UIDs."""
    with storage_.acquire_lock("w"):
        collection = _calendar(storage_)
        assert collection.has_uid("one")
        collection = storage_.create_collection(
            "/user/cal/", [_event("three")], {"tag": "VCALENDAR"})[0]
        assert not collection.has_uid("one")
        assert collection.has_uid("three")


def test_off_by_default(tmp_path):
    configuration = config.load()
    configuration.update({"storage": {
        "filesystem_folder": str(tmp_path)}}, "test", privileged=True)
    storage_ = storage.load(configuration)
    assert storage_._cache_uid is False
    with storage_.acquire_lock("w"):
        collection = _calendar(storage_)
        assert collection.has_uid("one")
        assert not collection.has_uid("new")
        assert not os.path.exists(collection._uids_path)


@pytest.mark.parametrize("failing", [True, False])
def test_off_when_mtimes_are_too_coarse(tmp_path, monkeypatch, failing):
    def analyse(self):
        if failing:
            raise OSError("no utime here")
        return 10000000, 10, "ms"

    monkeypatch.setattr(multifilesystem.Storage, "_analyse_mtime", analyse)
    assert _storage(tmp_path)._cache_uid is False


class TestUidCacheRequests(BaseTest):
    """The same over HTTP: a UID that is in use is refused."""

    def test_put_and_move(self) -> None:
        self.configure({"auth": {"type": "none"},
                        "storage": {"cache_uid": "True"}})
        login = "user:"
        self.mkcalendar("/user/a.ics/", login=login)
        self.mkcalendar("/user/b.ics/", login=login)

        def move(check: int) -> None:
            self.request(
                "MOVE", "/user/a.ics/x.ics", check=check, login=login,
                HTTP_DESTINATION="http://127.0.0.1/user/b.ics/z.ics")

        for _ in range(2):
            self.put("/user/a.ics/x.ics", _text("one"), 201, login=login)
            self.put("/user/a.ics/y.ics", _text("one"), 409, login=login)
            self.put("/user/a.ics/y.ics", _text("two"), 201, login=login)
            self.put("/user/b.ics/x.ics", _text("one"), 201, login=login)
            move(409)
            self.delete("/user/b.ics/x.ics", login=login)
            move(201)
            self.put("/user/a.ics/x.ics", _text("one"), 201, login=login)
            self.delete("/user/a.ics/x.ics", login=login)
            self.delete("/user/a.ics/y.ics", login=login)
            self.delete("/user/b.ics/z.ics", login=login)
