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
Tests for the VAPID key rotation of WebDAV-Push.

"""

import contextlib
import errno
import functools
import importlib.util
import io
import logging
import os
import sys
from typing import Any, Dict, List, Tuple

import pytest

from radicale import config, rights, storage
from radicale.push import Push, vapid, xml
from radicale.push.store import Subscription, SubscriptionStore
from radicale.tests.test_main import TestMain, _run_cli

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("py_vapid") is None
    or importlib.util.find_spec("pywebpush") is None,
    reason="the push libraries are not installed")


def make_push(folder: Any, **push_options: str) -> Push:
    configuration = config.load()
    configuration.update(
        {"storage": {"filesystem_folder": str(folder)},
         "push": push_options}, "test")
    return Push(configuration, storage.load(configuration),
                rights.load(configuration))


def add(store: SubscriptionStore, url: str, path: str = "user/cal",
        expires: float = 4e9, p256dh: str = "k", auth: str = "a") -> None:
    store.upsert(Subscription(
        id="", user="user", groups=[], path=path, push_resource=url,
        content_encoding="aes128gcm", p256dh=p256dh, auth=auth,
        content_depth=0, property_depth=None, property_names=[],
        expires=expires, last_success=None, first_failure=None, created=1.0))


class Recorder:
    """A send that records the destination, message and the key on disk."""

    def __init__(self, folder: Any, status: Any = 201) -> None:
        self.path = os.path.join(str(folder), ".Radicale.push",
                                 vapid.KEY_FILE)
        self.status = status
        self.calls: List[Tuple[str, bytes, Dict[str, str], str]] = []

    def __call__(self, sub: Subscription, payload: bytes,
                 headers: Dict[str, str]) -> Any:
        public = vapid.VapidKeys(self.path).public_key_b64url
        self.calls.append((sub.push_resource, payload, headers, public))
        if isinstance(self.status, Exception):
            raise self.status
        return self.status


@pytest.fixture
def push(tmp_path: Any) -> Push:
    return make_push(tmp_path)


def folder_of(tmp_path: Any) -> str:
    return os.path.join(str(tmp_path), ".Radicale.push")


def no_temp_files(tmp_path: Any) -> bool:
    return not [n for n in os.listdir(folder_of(tmp_path))
                if n.startswith(".vapid-")]


class TestRotateKey:
    def test_rotation_message_sent_once_per_push_resource(
            self, push: Push, tmp_path: Any) -> None:
        assert push.store is not None
        add(push.store, "https://a/1", path="user/cal")
        add(push.store, "https://a/1", path="user/other")  # same endpoint
        add(push.store, "https://a/2", path="user/third")
        add(push.store, "https://a/3", expires=1.0)  # expired
        send = Recorder(tmp_path)
        assert push.rotate_key(send) == 2
        assert sorted(c[0] for c in send.calls) == [
            "https://a/1", "https://a/2"]
        for _, payload, headers, _ in send.calls:
            assert payload == xml.build_push_message(
                None, False, True, None, rotate_transports=True)
            assert b"transports" in payload and b"topic" not in payload
            assert "Topic" not in headers

    def test_rotation_uses_old_key_then_new_key_differs(
            self, push: Push, tmp_path: Any) -> None:
        assert push.store is not None and push.vapid_keys is not None
        add(push.store, "https://a/1")
        old_public = push.vapid_keys.public_key_b64url
        old_pem = open(push.vapid_keys.private_pem_path, "rb").read()
        send = Recorder(tmp_path)
        push.rotate_key(send)
        assert [c[3] for c in send.calls] == [old_public]
        key_path = os.path.join(folder_of(tmp_path), vapid.KEY_FILE)
        assert vapid.VapidKeys(key_path).public_key_b64url != old_public
        with open(key_path + ".old", "rb") as f:
            assert f.read() == old_pem
        if sys.platform != "win32":
            assert os.stat(key_path).st_mode & 0o777 == 0o600
        names = os.listdir(folder_of(tmp_path))
        assert vapid.KEY_FILE in names and vapid.KEY_FILE + ".old" in names
        assert no_temp_files(tmp_path)

    def test_subscriptions_cleared_after_rotation(
            self, push: Push, tmp_path: Any) -> None:
        assert push.store is not None
        add(push.store, "https://a/1")
        add(push.store, "https://a/3", expires=1.0)
        push.rotate_key(Recorder(tmp_path))
        # A new store object reads the file: nothing, expired ones included.
        assert SubscriptionStore(folder_of(tmp_path)).clear() == 0
        assert push.store.distinct_active() == []

    @pytest.mark.parametrize("status,logged", [
        (500, "failed with status 500"),
        ((429, 30.0), "failed with status 429"),
        (RuntimeError("https://secret.example/token"), "raised RuntimeError")])
    def test_send_failure_does_not_abort(
            self, push: Push, tmp_path: Any, status: Any, logged: str,
            caplog: Any) -> None:
        assert push.store is not None
        add(push.store, "https://a/1")
        add(push.store, "https://a/2")
        old = vapid.VapidKeys(os.path.join(
            folder_of(tmp_path), vapid.KEY_FILE)).public_key_b64url
        send = Recorder(tmp_path, status)
        with caplog.at_level(logging.WARNING, logger="radicale"):
            assert push.rotate_key(send) == 0
        assert len(send.calls) == 2  # the first failure did not stop it
        assert caplog.text.count(logged) == 2  # one warning each
        assert "secret.example" not in caplog.text
        assert "https://a/" not in caplog.text
        assert vapid.VapidKeys(os.path.join(
            folder_of(tmp_path), vapid.KEY_FILE)).public_key_b64url != old
        assert push.store.distinct_active() == []

    def test_default_send_uses_the_loaded_key_and_config(
            self, tmp_path: Any) -> None:
        push = make_push(tmp_path, subject="mailto:a@example.org",
                         allow_private_targets="true")
        from radicale.push import worker
        assert isinstance(push._send, functools.partial)
        assert push._send.func is worker.default_send
        assert push._send.keywords == {
            "vapid": push.vapid_keys, "subject": "mailto:a@example.org",
            "allow_private": True}

    def test_hard_link_failure_changes_nothing(
            self, push: Push, tmp_path: Any, monkeypatch: Any) -> None:
        assert push.store is not None
        add(push.store, "https://a/1")
        key_path = os.path.join(folder_of(tmp_path), vapid.KEY_FILE)
        old = vapid.VapidKeys(key_path).public_key_b64url

        def no_link(*args: Any, **kwargs: Any) -> None:
            raise OSError(errno.EPERM, "no hard links")
        monkeypatch.setattr(os, "link", no_link)
        send = Recorder(tmp_path)
        with pytest.raises(RuntimeError, match="hard links"):
            push.rotate_key(send)
        assert send.calls == []  # nobody was told
        assert len(push.store.distinct_active()) == 1
        assert vapid.VapidKeys(key_path).public_key_b64url == old
        assert no_temp_files(tmp_path)

    def test_interrupted_rotation_can_be_repeated(
            self, push: Push, tmp_path: Any, monkeypatch: Any) -> None:
        assert push.store is not None
        add(push.store, "https://a/1")
        key_path = os.path.join(folder_of(tmp_path), vapid.KEY_FILE)
        old = vapid.VapidKeys(key_path).public_key_b64url
        real = vapid.VapidKeys.prepare_rotation

        def crashing(folder: str) -> Any:
            _, discard = real(folder)

            def publish() -> None:
                raise OSError("crash before the key is written")
            return publish, discard
        monkeypatch.setattr(vapid.VapidKeys, "prepare_rotation", crashing)
        with pytest.raises(OSError, match="crash"):
            push.rotate_key(Recorder(tmp_path))
        # Subscriptions are gone, the old key is intact.
        assert push.store.distinct_active() == []
        assert vapid.VapidKeys(key_path).public_key_b64url == old
        assert no_temp_files(tmp_path)
        monkeypatch.undo()
        assert push.rotate_key(Recorder(tmp_path)) == 0
        assert vapid.VapidKeys(key_path).public_key_b64url != old

    @pytest.mark.parametrize("failure", [OSError("disk"), KeyboardInterrupt()])
    def test_failure_before_publish_leaves_no_temp_files(
            self, push: Push, tmp_path: Any, monkeypatch: Any,
            failure: BaseException) -> None:
        assert push.store is not None
        add(push.store, "https://a/1")
        key_path = os.path.join(folder_of(tmp_path), vapid.KEY_FILE)
        old = vapid.VapidKeys(key_path).public_key_b64url

        def broken() -> int:
            raise failure
        monkeypatch.setattr(push.store, "clear", broken)
        with pytest.raises(type(failure)):
            push.rotate_key(Recorder(tmp_path))
        assert no_temp_files(tmp_path)
        assert vapid.VapidKeys(key_path).public_key_b64url == old
        assert not os.path.exists(key_path + ".old")
        assert len(push.store.distinct_active()) == 1

    def test_second_rotation_overwrites_the_old_key_file(
            self, push: Push, tmp_path: Any) -> None:
        key_path = os.path.join(folder_of(tmp_path), vapid.KEY_FILE)
        first = vapid.VapidKeys(key_path).public_key_b64url
        push.rotate_key(Recorder(tmp_path))
        second = vapid.VapidKeys(key_path).public_key_b64url
        push.rotate_key(Recorder(tmp_path))
        assert vapid.VapidKeys(key_path + ".old").public_key_b64url == second
        assert second != first

    def test_rotation_without_subscriptions_creates_no_store_files(
            self, push: Push, tmp_path: Any) -> None:
        assert push.rotate_key(Recorder(tmp_path)) == 0
        assert not os.path.exists(os.path.join(
            folder_of(tmp_path), "subscriptions.json"))

    def test_rotate_requires_push(self, tmp_path: Any) -> None:
        with pytest.raises(RuntimeError):
            make_push(tmp_path, enabled="false").rotate_key()


class TestClear:
    def test_clear_without_file_creates_nothing(self, tmp_path: Any) -> None:
        folder = tmp_path / "push"
        assert SubscriptionStore(str(folder)).clear() == 0
        assert not folder.exists()

    def test_clear_empties_the_file(self, tmp_path: Any) -> None:
        store = SubscriptionStore(str(tmp_path))
        add(store, "https://a/1")
        add(store, "https://a/2", expires=1.0)
        assert store.clear() == 2
        assert SubscriptionStore(str(tmp_path)).clear() == 0
        path = os.path.join(str(tmp_path), "subscriptions.json")
        with open(path) as f:
            assert f.read() == "[]"
        before = os.stat(path)
        assert store.clear() == 0  # nothing changed: no rewrite
        after = os.stat(path)
        assert (after.st_ino, after.st_mtime_ns) == (
            before.st_ino, before.st_mtime_ns)


class TestRotateCli:
    """The CLI; the logging fixture is that of ``TestMain``."""

    preserve_logging = TestMain.__dict__["preserve_logging"]

    def run_cli(self, tmp_path: Any, *args: str) -> Tuple[int, str]:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = _run_cli(["--push-rotate-key", "--storage-filesystem-folder",
                             str(tmp_path), *args])
        return code, stdout.getvalue()

    def test_cli_flag_exits_zero_and_prints_count(
            self, tmp_path: Any, monkeypatch: Any) -> None:
        folder = folder_of(tmp_path)
        store = SubscriptionStore(folder)
        add(store, "https://a/1")
        add(store, "https://a/2")
        keys = vapid.VapidKeys.load_or_create(folder)
        old = keys.public_key_b64url
        sent: List[str] = []

        def fake_send(sub: Subscription, payload: bytes,
                      headers: Dict[str, str], vapid: Any, subject: str,
                      allow_private: bool) -> int:
            # What default_send signs with: the key before the rotation.
            assert vapid.public_key_b64url == old
            sent.append(sub.push_resource)
            return 201
        monkeypatch.setattr("radicale.push.worker.default_send", fake_send)
        code, out = self.run_cli(tmp_path)
        assert code == 0
        assert out.strip() == "2"
        assert sorted(sent) == ["https://a/1", "https://a/2"]
        assert vapid.VapidKeys(os.path.join(
            folder, vapid.KEY_FILE)).public_key_b64url != old
        assert store.distinct_active() == []

    def test_cli_warns_that_a_running_server_keeps_the_old_key(
            self, tmp_path: Any, caplog: Any) -> None:
        vapid.VapidKeys.load_or_create(folder_of(tmp_path))
        with caplog.at_level(logging.WARNING, logger="radicale"):
            code, _ = self.run_cli(tmp_path)
        assert code == 0
        assert "keeps the old VAPID key until it is restarted" in caplog.text

    def test_cli_does_not_warn_when_the_rotation_fails(
            self, tmp_path: Any, monkeypatch: Any, caplog: Any) -> None:
        def broken(self: Push, send: Any = None) -> int:
            raise OSError("disk full")
        monkeypatch.setattr(Push, "rotate_key", broken)
        with caplog.at_level(logging.WARNING, logger="radicale"):
            code, _ = self.run_cli(tmp_path)
        assert code == 1
        assert "keeps the old VAPID key" not in caplog.text

    def test_rotate_when_push_disabled_errors(
            self, tmp_path: Any, caplog: Any) -> None:
        with caplog.at_level(logging.CRITICAL, logger="radicale"):
            code, out = self.run_cli(tmp_path, "--push-enabled", "false")
        assert code == 1
        assert out == ""
        assert "not enabled" in caplog.text
        assert not os.path.exists(folder_of(tmp_path))

    def test_rotate_error_exits_nonzero(
            self, tmp_path: Any, monkeypatch: Any, caplog: Any) -> None:
        def broken(self: Push, send: Any = None) -> int:
            raise OSError("disk full")
        monkeypatch.setattr(Push, "rotate_key", broken)
        with caplog.at_level(logging.CRITICAL, logger="radicale"):
            code, out = self.run_cli(tmp_path)
        assert code == 1
        assert out == ""
        assert "disk full" in caplog.text
