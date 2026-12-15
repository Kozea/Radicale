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
Tests for the subscription store of WebDAV-Push.

"""

import dataclasses
import json
import logging
import multiprocessing
import os
import sys
import threading
from typing import Any, List

import pytest

from radicale.push import store as store_module
from radicale.push.store import Subscription, SubscriptionStore

DAY = 86400.0


def _sub(path: str = "user/cal", push_resource: str = "https://push/1",
         **kwargs: Any) -> Subscription:
    values: Any = dict(
        id="", user="user", groups=["g"], path=path,
        push_resource=push_resource, content_encoding="aes128gcm",
        p256dh="p", auth="a", content_depth=1, property_depth=None,
        property_names=["{DAV:}displayname"], expires=1e12,
        last_success=None, first_failure=None, created=1000.0)
    values.update(kwargs)
    return Subscription(**values)


def _file(folder: Any) -> str:
    return os.path.join(str(folder), "subscriptions.json")


def _raw(folder: Any, records: List[Any]) -> None:
    with open(_file(folder), "w") as f:
        json.dump(records, f)


def _record(**kwargs: Any) -> dict:
    return dict(dataclasses.asdict(_sub(id="x")), **kwargs)


def _upsert_many(folder: str, prefix: str, count: int) -> None:
    s = SubscriptionStore(folder)
    for i in range(count):
        s.upsert(_sub(push_resource="https://push/%s%d" % (prefix, i)))


class TestSubscriptionStore:
    def test_upsert_new_returns_created_flag(self, tmp_path: Any) -> None:
        s = SubscriptionStore(str(tmp_path))
        sub, new = s.upsert(_sub(id="ignored"))
        assert new is True
        assert sub.id != "ignored" and len(sub.id) >= 16
        assert s.get(sub.id) == sub
        assert s.for_path("user/cal") == [sub]

    def test_upsert_same_push_resource_same_path_updates_and_keeps_id(
            self, tmp_path: Any) -> None:
        s = SubscriptionStore(str(tmp_path))
        first, _ = s.upsert(_sub(last_success=500.0, first_failure=600.0))
        second, new = s.upsert(_sub(auth="other", expires=2e12,
                                    created=2000.0))
        assert new is False
        assert second.id == first.id
        # created, last_success and first_failure come from the new value
        assert (second.created, second.last_success,
                second.first_failure) == (2000.0, None, None)
        assert s.get(first.id) == second
        assert second.auth == "other"
        assert len(s.for_path("user/cal")) == 1

    def test_same_push_resource_other_user_is_separate(
            self, tmp_path: Any) -> None:
        s = SubscriptionStore(str(tmp_path))
        a, new_a = s.upsert(_sub(user="a", auth="x"))
        b, new_b = s.upsert(_sub(user="b", auth="y"))
        assert new_a and new_b and a.id != b.id
        assert s.get(a.id) == a and s.get(b.id) == b
        assert (a.user, a.auth, b.user, b.auth) == ("a", "x", "b", "y")

    def test_same_push_resource_other_path_is_separate(
            self, tmp_path: Any) -> None:
        s = SubscriptionStore(str(tmp_path))
        a, new_a = s.upsert(_sub(path="user/a"))
        b, new_b = s.upsert(_sub(path="user/b"))
        assert new_a and new_b and a.id != b.id
        assert s.for_path("user/a") == [a]
        assert s.for_path("user/b") == [b]

    def test_expired_not_returned_by_for_path(
            self, tmp_path: Any, monkeypatch: Any) -> None:
        s = SubscriptionStore(str(tmp_path))
        monkeypatch.setattr(store_module, "_now", lambda: 100.0)
        s.upsert(_sub(push_resource="live", expires=101.0))
        s.upsert(_sub(push_resource="dead", expires=100.0))
        assert [x.push_resource for x in s.for_path("user/cal")] == ["live"]
        monkeypatch.setattr(store_module, "_now", lambda: 101.0)
        assert s.for_path("user/cal") == []

    def test_remove_unknown_false(self, tmp_path: Any) -> None:
        s = SubscriptionStore(str(tmp_path))
        sub, _ = s.upsert(_sub())
        assert s.remove("nope") is False
        assert s.get(sub.id) == sub
        assert s.remove(sub.id) is True
        assert s.get(sub.id) is None
        assert s.remove(sub.id) is False

    def test_prune_removes_expired_and_three_day_failing(
            self, tmp_path: Any) -> None:
        s = SubscriptionStore(str(tmp_path))
        now = 10 * DAY
        live = now + DAY

        def add(name: str, **kwargs: Any) -> str:
            return s.upsert(_sub(push_resource=name, expires=live,
                                 **kwargs))[0].id

        # never notified, however old: kept
        idle = add("idle", created=0.0)
        # failing: measured from first_failure, not from created or success
        failing = add("failing", created=0.0, last_success=0.0,
                      first_failure=now - 3 * DAY - 1)
        borderline = add("borderline", created=0.0,
                         first_failure=now - 3 * DAY)
        recovered = add("recovered", created=0.0, last_success=now - DAY,
                        first_failure=now - DAY)
        old_success = add("old_success", created=0.0,
                          last_success=now - 5 * DAY)
        expired = s.upsert(_sub(push_resource="expired", created=now,
                                expires=now))[0].id
        assert s.prune(now) == 2
        assert [s.get(i) is not None
                for i in (idle, failing, borderline, recovered, old_success,
                          expired)] == [True, False, True, True, True, False]
        assert s.prune(now) == 0
        assert s.prune(now, stale_after=DAY / 2) == 2  # both are failing
        assert s.get(borderline) is None and s.get(recovered) is None
        assert s.get(idle) is not None and s.get(old_success) is not None

    def test_record_success_clears_first_failure(
            self, tmp_path: Any, monkeypatch: Any) -> None:
        s = SubscriptionStore(str(tmp_path))
        sub, _ = s.upsert(_sub())
        monkeypatch.setattr(store_module, "_now", lambda: 50.0)
        s.record_failure(sub.id)
        monkeypatch.setattr(store_module, "_now", lambda: 60.0)
        s.record_failure(sub.id)  # the first failure time is kept
        got = s.get(sub.id)
        assert got is not None
        assert got.first_failure == 50.0 and got.last_success is None
        monkeypatch.setattr(store_module, "_now", lambda: 70.0)
        s.record_success(sub.id)
        got = s.get(sub.id)
        assert got is not None
        assert got.first_failure is None and got.last_success == 70.0

    def test_record_on_unknown_id_changes_nothing(self, tmp_path: Any) -> None:
        s = SubscriptionStore(str(tmp_path))
        sub, _ = s.upsert(_sub())
        s.record_success("nope")
        s.record_failure("nope")
        assert s.get(sub.id) == sub

    def test_distinct_active_dedupes_on_url_and_keys(
            self, tmp_path: Any, monkeypatch: Any) -> None:
        s = SubscriptionStore(str(tmp_path))
        monkeypatch.setattr(store_module, "_now", lambda: 100.0)
        first, _ = s.upsert(_sub(path="user/a", push_resource="r1",
                                 created=1.0))
        s.upsert(_sub(path="user/b", user="other", push_resource="r1",
                      created=2.0))  # same URL and keys: duplicate
        s.upsert(_sub(path="user/a", push_resource="r2"))
        # same URL with other keys must not hide the first one
        s.upsert(_sub(path="user/c", push_resource="r1", auth="evil"))
        s.upsert(_sub(path="user/d", push_resource="r1", p256dh="evil"))
        s.upsert(_sub(path="user/a", push_resource="r3", expires=100.0))
        got = s.distinct_active()
        assert sorted((x.push_resource, x.p256dh, x.auth) for x in got) == [
            ("r1", "evil", "a"), ("r1", "p", "a"), ("r1", "p", "evil"),
            ("r2", "p", "a")]
        # the first stored duplicate wins
        assert [x for x in got if x.push_resource == "r1"
                and x.p256dh == "p" and x.auth == "a"] == [first]

    def test_corrupt_file_is_logged_and_treated_as_empty_without_overwriting(
            self, tmp_path: Any, caplog: Any) -> None:
        with open(_file(tmp_path), "w") as f:
            f.write('[{"id": ')
        s = SubscriptionStore(str(tmp_path))
        with caplog.at_level(logging.ERROR):
            assert s.for_path("user/cal") == []
        assert "corrupt" in caplog.text
        corrupt = _file(tmp_path) + ".corrupt"
        with open(corrupt) as f:
            assert f.read() == '[{"id": '
        assert not os.path.exists(_file(tmp_path))
        sub, new = s.upsert(_sub())
        assert new and s.get(sub.id) == sub
        with open(corrupt) as f:
            assert f.read() == '[{"id": '

    @pytest.mark.parametrize("content", [
        b"", b"{}", b'"x"', b"\xff\xfe", b"[" * 100000])
    def test_empty_or_non_list_file_is_corrupt(
            self, tmp_path: Any, content: bytes) -> None:
        with open(_file(tmp_path), "wb") as f:
            f.write(content)
        assert SubscriptionStore(str(tmp_path)).distinct_active() == []
        with open(_file(tmp_path) + ".corrupt", "rb") as f:
            assert f.read() == content

    def test_second_corrupt_file_keeps_the_first(self, tmp_path: Any) -> None:
        s = SubscriptionStore(str(tmp_path))
        for content in ("first", "second"):
            with open(_file(tmp_path), "w") as f:
                f.write(content)
            s.get("x")
        with open(_file(tmp_path) + ".corrupt") as f:
            assert f.read() == "first"
        with open(_file(tmp_path) + ".corrupt.1") as f:
            assert f.read() == "second"

    @pytest.mark.parametrize("bad", [
        {"expires": "soon"}, {"expires": True}, {"groups": "g"}, {"groups": [1]},
        {"content_depth": True}, {"created": None}, {"created": True}, {"path": None},
        {"first_failure": "x"}, 5, None])
    def test_malformed_record_is_skipped_with_warning(
            self, tmp_path: Any, caplog: Any, bad: Any) -> None:
        good = _record(id="good", push_resource="ok")
        _raw(tmp_path, [_record(**bad) if isinstance(bad, dict) else bad,
                        good])
        s = SubscriptionStore(str(tmp_path))
        with caplog.at_level(logging.WARNING):
            assert [x.id for x in s.distinct_active()] == ["good"]
        assert "malformed" in caplog.text
        assert not os.path.exists(_file(tmp_path) + ".corrupt")

    def test_missing_required_field_is_skipped(self, tmp_path: Any) -> None:
        record = _record()
        del record["p256dh"]
        _raw(tmp_path, [record])
        assert SubscriptionStore(str(tmp_path)).distinct_active() == []

    def test_missing_optional_and_unknown_fields(self, tmp_path: Any) -> None:
        record = _record(extra="ignored")
        for name in ("groups", "property_names", "content_depth",
                     "property_depth", "last_success", "first_failure"):
            del record[name]
        _raw(tmp_path, [record])
        got = SubscriptionStore(str(tmp_path)).get("x")
        assert got == _sub(id="x", groups=[], property_names=[],
                           content_depth=None)

    def test_two_store_objects_share_the_file(self, tmp_path: Any) -> None:
        a = SubscriptionStore(str(tmp_path))
        b = SubscriptionStore(str(tmp_path))
        sub, _ = a.upsert(_sub())
        assert b.get(sub.id) == sub
        other, _ = b.upsert(_sub(push_resource="https://push/2"))
        assert a.get(other.id) == other
        assert a.remove(sub.id)
        assert b.get(sub.id) is None

    @pytest.mark.skipif(sys.platform == "win32",
                        reason="fork based multiprocessing is POSIX only")
    def test_real_processes_do_not_lose_writes(self, tmp_path: Any) -> None:
        ctx = multiprocessing.get_context("fork")
        procs = [ctx.Process(target=_upsert_many,
                             args=(str(tmp_path), "p%d-" % n, 10))
                 for n in range(3)]
        try:
            for p in procs:
                p.start()
            for p in procs:
                p.join(60)
                assert p.exitcode == 0
        finally:
            for p in procs:
                if p.is_alive():
                    p.terminate()
                    p.join()
        assert len(SubscriptionStore(str(tmp_path)).distinct_active()) == 30

    def test_threads_do_not_lose_writes(self, tmp_path: Any) -> None:
        s = SubscriptionStore(str(tmp_path))
        errors: List[BaseException] = []

        def work(n: int) -> None:
            try:
                for i in range(10):
                    s.upsert(_sub(push_resource="t%d-%d" % (n, i)))
            except BaseException as e:
                errors.append(e)

        threads = [threading.Thread(target=work, args=(n,)) for n in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert errors == []
        assert len(s.distinct_active()) == 40

    @pytest.mark.skipif(sys.platform == "win32",
                        reason="POSIX file modes are not available")
    def test_file_mode_0600(self, tmp_path: Any) -> None:
        old = os.umask(0)
        try:
            s = SubscriptionStore(str(tmp_path / "push"))
            s.upsert(_sub())
        finally:
            os.umask(old)
        assert os.stat(str(tmp_path / "push" / "subscriptions.json")
                       ).st_mode & 0o777 == 0o600
        assert sorted(os.listdir(str(tmp_path / "push"))) == [
            ".Radicale.lock", "subscriptions.json"]

    def test_failed_write_keeps_old_file_and_leaves_no_temp(
            self, tmp_path: Any, monkeypatch: Any) -> None:
        s = SubscriptionStore(str(tmp_path))
        sub, _ = s.upsert(_sub())
        with open(_file(tmp_path), "rb") as f:
            before = f.read()

        def fail(*args: Any) -> None:
            raise OSError("disk full")

        monkeypatch.setattr(os, "replace", fail)
        with pytest.raises(OSError):
            s.upsert(_sub(push_resource="https://push/2"))
        monkeypatch.undo()
        with open(_file(tmp_path), "rb") as f:
            assert f.read() == before
        assert sorted(os.listdir(str(tmp_path))) == [
            ".Radicale.lock", "subscriptions.json"]
        assert s.get(sub.id) == sub

    def test_read_only_operations_do_not_rewrite_the_file(
            self, tmp_path: Any) -> None:
        s = SubscriptionStore(str(tmp_path))
        s.upsert(_sub())
        before = os.stat(_file(tmp_path)).st_ino
        s.for_path("user/cal")
        s.get("nope")
        s.remove("nope")
        s.prune(0.0)
        s.record_success("nope")
        s.record_failure("nope")
        assert os.stat(_file(tmp_path)).st_ino == before

    def test_record_success_rewrites_only_when_it_matters(
            self, tmp_path: Any, monkeypatch: Any) -> None:
        s = SubscriptionStore(str(tmp_path))
        sub, _ = s.upsert(_sub())
        now = [1000.0]
        monkeypatch.setattr(store_module, "_now", lambda: now[0])

        def inode() -> int:
            return os.stat(_file(tmp_path)).st_ino

        def last_success() -> Any:
            got = s.get(sub.id)
            assert got is not None
            return got.last_success

        before = inode()
        s.record_success(sub.id)  # first success
        assert inode() != before and last_success() == 1000.0
        before = inode()
        now[0] = 1000.0 + 3600.0
        s.record_success(sub.id)  # within the granularity
        assert inode() == before and last_success() == 1000.0
        now[0] += 1
        s.record_success(sub.id)  # past it
        assert inode() != before and last_success() == now[0]
        s.record_failure(sub.id)
        before = inode()
        now[0] += 1
        s.record_success(sub.id)  # a failure is recorded: clear it
        got = s.get(sub.id)
        assert got is not None and got.first_failure is None
        assert inode() != before

    def test_missing_list_fields_do_not_share_a_default(
            self, tmp_path: Any) -> None:
        records = []
        for i in range(2):
            record = _record(id="x%d" % i, push_resource="r%d" % i)
            del record["groups"], record["property_names"]
            records.append(record)
        _raw(tmp_path, records)
        a, b = (SubscriptionStore(str(tmp_path)).get("x%d" % i)
                for i in range(2))
        assert a is not None and b is not None
        assert a.groups is not b.groups
        assert a.property_names is not b.property_names

    @pytest.mark.skipif(sys.platform == "win32",
                        reason="POSIX file modes are not available")
    def test_fresh_state_folder_has_mode_0700(self, tmp_path: Any) -> None:
        old = os.umask(0)
        try:
            SubscriptionStore(str(tmp_path / "push")).upsert(_sub())
        finally:
            os.umask(old)
        assert os.stat(str(tmp_path / "push")).st_mode & 0o777 == 0o700


def test_reads_do_not_create_the_folder(tmp_path: Any) -> None:
    folder = tmp_path / "push"
    store = SubscriptionStore(str(folder))
    assert store.for_path("user/cal") == []
    assert store.get("x") is None
    assert store.get_many(["x"]) == {}
    assert store.distinct_active() == []
    assert store.prune(0.0) == 0
    assert store.remove("x") is False
    store.record_success("x")
    store.record_failure("x")
    assert not folder.exists()
    store.upsert(_sub())
    assert folder.is_dir()


def test_reads_without_a_file_take_no_lock(tmp_path: Any) -> None:
    store = SubscriptionStore(str(tmp_path))
    assert store.for_path("user/cal") == []
    assert store.prune(0.0) == 0
    assert store.remove("x") is False
    assert os.listdir(str(tmp_path)) == []
    store.upsert(_sub())
    assert ".Radicale.lock" in os.listdir(str(tmp_path))
    assert len(store.for_path("user/cal")) == 1


@pytest.mark.parametrize("read", [
    lambda store: store.remove("x"),
    lambda store: store.prune(0.0),
    lambda store: store.record_success("x"),
    lambda store: store.record_failure("x"),
    lambda store: store.for_path("user/cal"),
], ids=["remove", "prune", "record_success", "record_failure", "for_path"])
def test_read_that_finds_no_file_cannot_cancel_a_first_upsert(
        tmp_path: Any, monkeypatch: pytest.MonkeyPatch,
        read: Any) -> None:
    """A read that decided "no file" before the first upsert, and returns
    after it set its dirty flag, must not make the upsert skip its write."""
    folder = tmp_path / "push"
    store = SubscriptionStore(str(folder))
    decided = threading.Event()
    upserting = threading.Event()
    reader_done = threading.Event()
    real_exists = os.path.exists

    def exists(path: Any) -> bool:
        found = real_exists(path)
        if threading.current_thread().name == "reader":
            decided.set()
            assert upserting.wait(5)
        return found
    real_replace = dataclasses.replace

    def replace(*args: Any, **kwargs: Any) -> Any:
        if threading.current_thread().name == "writer":
            upserting.set()  # the upsert has set its dirty flag
            assert reader_done.wait(5)  # the reader finishes meanwhile
        return real_replace(*args, **kwargs)

    def run_reader() -> None:
        try:
            read(store)
        finally:
            reader_done.set()
    monkeypatch.setattr(store_module.os.path, "exists", exists)
    monkeypatch.setattr(store_module.dataclasses, "replace", replace)
    reader = threading.Thread(target=run_reader, name="reader")
    reader.start()
    assert decided.wait(5)
    writer = threading.Thread(
        target=lambda: store.upsert(_sub()), name="writer")
    writer.start()
    writer.join()
    reader.join()
    monkeypatch.undo()
    assert len(store.for_path("user/cal")) == 1
    assert os.path.exists(str(folder / "subscriptions.json"))
