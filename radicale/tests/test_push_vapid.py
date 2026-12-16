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
Tests for the VAPID key and the topics of WebDAV-Push.

"""

import base64
import errno
import importlib.util
import logging
import os
import shutil
import sys
import threading
from typing import Any, List

import pytest

from radicale.push.vapid import VapidKeys
from radicale.tests import BaseTest
from radicale.tests.helpers import get_file_content, skip_without_hard_links

needs_vapid = pytest.mark.skipif(
    importlib.util.find_spec("py_vapid") is None,
    reason="py_vapid is not installed")


def _decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


@needs_vapid
class TestVapidKeys:
    @pytest.mark.skipif(sys.platform == "win32",
                        reason="POSIX file modes are not available")
    def test_creates_key_with_mode_0600(self, tmp_path: Any) -> None:
        old = os.umask(0)  # a plain open() would then give 0666 or 0644
        try:
            keys = VapidKeys.load_or_create(str(tmp_path / "push"))
            VapidKeys.load_or_create(str(tmp_path / "push"))
        finally:
            os.umask(old)
        assert os.path.basename(keys.private_pem_path) == "vapid_private.pem"
        assert os.stat(keys.private_pem_path).st_mode & 0o777 == 0o600
        assert os.stat(str(tmp_path / "push")).st_mode & 0o777 == 0o700

    def test_reload_gives_same_public_key(self, tmp_path: Any) -> None:
        first = VapidKeys.load_or_create(str(tmp_path))
        second = VapidKeys.load_or_create(str(tmp_path))
        assert first.public_key_b64url == second.public_key_b64url
        assert first.topic_for("/a/b") == second.topic_for("/a/b")

    def test_public_key_is_65_byte_uncompressed_point(
            self, tmp_path: Any) -> None:
        keys = VapidKeys.load_or_create(str(tmp_path))
        assert "=" not in keys.public_key_b64url
        raw = _decode(keys.public_key_b64url)
        assert len(raw) == 65 and raw[0] == 0x04

    def test_topic_stable_and_distinct_per_path(self, tmp_path: Any) -> None:
        keys = VapidKeys.load_or_create(str(tmp_path))
        topic = keys.topic_for("/user/cal")
        assert len(topic) == 22
        assert topic == keys.topic_for("/user/cal")
        assert topic != keys.topic_for("/user/other")
        other = VapidKeys.load_or_create(str(tmp_path / "second"))
        assert topic != other.topic_for("/user/cal")

    def test_topic_ignores_trailing_slash(self, tmp_path: Any) -> None:
        keys = VapidKeys.load_or_create(str(tmp_path))
        assert keys.topic_for("/user/cal/") == keys.topic_for("/user/cal")
        assert keys.topic_for("user/cal") == keys.topic_for("/user/cal")

    def test_concurrent_creation_shares_one_key(self, tmp_path: Any) -> None:
        folder = str(tmp_path / "push")
        start = threading.Barrier(8)
        results: List[Any] = []

        def create() -> None:
            start.wait()
            try:
                results.append(VapidKeys.load_or_create(folder).topic_for("/a"))
            except Exception as e:
                results.append(e)

        threads = [threading.Thread(target=create) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert len(results) == 8
        assert not [r for r in results if isinstance(r, Exception)], results
        assert len(set(results)) == 1
        assert os.listdir(folder) == ["vapid_private.pem"]

    def test_wrong_curve_is_rejected(self, tmp_path: Any) -> None:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        pem = ec.generate_private_key(ec.SECP384R1()).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption())
        (tmp_path / "vapid_private.pem").write_bytes(pem)
        with pytest.raises(ValueError, match="secp384r1"):
            VapidKeys.load_or_create(str(tmp_path))

    def test_non_ec_key_is_rejected(self, tmp_path: Any) -> None:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        pem = rsa.generate_private_key(65537, 2048).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption())
        (tmp_path / "vapid_private.pem").write_bytes(pem)
        with pytest.raises(ValueError, match="elliptic curve"):
            VapidKeys.load_or_create(str(tmp_path))

    @pytest.mark.skipif(sys.platform == "win32",
                        reason="symlinks need privileges on Windows")
    def test_dangling_symlink_is_not_replaced_by_a_key(
            self, tmp_path: Any) -> None:
        target = tmp_path / "elsewhere.pem"
        os.symlink(str(target), str(tmp_path / "vapid_private.pem"))
        with pytest.raises(OSError):
            VapidKeys.load_or_create(str(tmp_path))
        assert not target.exists()

    def test_lost_link_race_without_key_is_not_generated(
            self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        # os.link reports a lost race, but no key is on disk: loading must
        # fail instead of generating one.
        def link(*args: Any, **kwargs: Any) -> None:
            raise FileExistsError(errno.EEXIST, "exists")
        monkeypatch.setattr(os, "link", link)
        with pytest.raises(FileNotFoundError):
            VapidKeys.load_or_create(str(tmp_path))
        assert os.listdir(str(tmp_path)) == []

    @pytest.mark.parametrize("content", [b"", b"not a pem"])
    def test_unreadable_pem_is_rejected(
            self, tmp_path: Any, content: bytes) -> None:
        (tmp_path / "vapid_private.pem").write_bytes(content)
        with pytest.raises(ValueError, match="deserialize"):
            VapidKeys.load_or_create(str(tmp_path))

    @pytest.mark.parametrize("code", [errno.EPERM, errno.ENOTSUP])
    def test_link_failure_raises_hard_link_error(
            self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch,
            code: int) -> None:
        def link(*args: Any, **kwargs: Any) -> None:
            raise OSError(code, "no links")
        monkeypatch.setattr(os, "link", link)
        with pytest.raises(RuntimeError, match="hard links") as exc_info:
            VapidKeys.load_or_create(str(tmp_path))
        cause = exc_info.value.__cause__
        assert isinstance(cause, OSError) and cause.errno == code
        assert os.listdir(str(tmp_path)) == []

    @pytest.mark.parametrize("code", [errno.EACCES, errno.ENOSPC])
    def test_other_link_errors_propagate(
            self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch,
            code: int) -> None:
        def link(*args: Any, **kwargs: Any) -> None:
            raise OSError(code, "other failure")
        monkeypatch.setattr(os, "link", link)
        with pytest.raises(OSError, match="other failure") as exc_info:
            VapidKeys.load_or_create(str(tmp_path))
        assert exc_info.value.errno == code
        assert "hard links" not in str(exc_info.value)
        assert os.listdir(str(tmp_path)) == []

    def test_link_file_exists_loads_existing_key(
            self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        existing = VapidKeys.load_or_create(str(tmp_path / "other"))
        folder = tmp_path / "push"
        os.makedirs(str(folder))
        key_path = str(folder / "vapid_private.pem")
        shutil.copy(existing.private_pem_path, key_path)
        real_exists = os.path.exists
        real_link = os.link
        hidden: List[str] = []
        link_errors: List[BaseException] = []

        def exists(p: Any) -> bool:
            if p == key_path:
                hidden.append(p)
                return False
            return real_exists(p)

        def link(src: Any, dst: Any) -> None:
            try:
                real_link(src, dst)
            except FileExistsError as e:
                link_errors.append(e)
                raise
        # Lose the race: the key appears after the exists check, so the
        # real os.link then raises FileExistsError.
        monkeypatch.setattr(os.path, "exists", exists)
        monkeypatch.setattr(os, "link", link)
        keys = VapidKeys.load_or_create(str(folder))
        assert len(hidden) == 1 and len(link_errors) == 1
        assert keys.public_key_b64url == existing.public_key_b64url
        assert os.listdir(str(folder)) == ["vapid_private.pem"]

    def test_failed_write_removes_temp_file(
            self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        def fsync(fd: int) -> None:
            raise OSError(errno.EIO, "disk error")
        monkeypatch.setattr(os, "fsync", fsync)
        with pytest.raises(OSError, match="disk error"):
            VapidKeys.load_or_create(str(tmp_path))
        assert os.listdir(str(tmp_path)) == []


class TestPushState(BaseTest):
    def setup_method(self) -> None:
        super().setup_method()
        # The default "auto" in setup_method may already have created it.
        shutil.rmtree(self.colpath + "/.Radicale.push", ignore_errors=True)

    def _put_event(self) -> None:
        self.mkcalendar("/u/calendar.ics/", REMOTE_USER="u")
        self.put("/u/calendar.ics/event1.ics", get_file_content("event1.ics"),
                 check=201, REMOTE_USER="u")

    def _remote_user(self, push: dict) -> dict:
        return {"push": push, "auth": {"type": "remote_user"},
                "rights": {"type": "authenticated"}}

    def test_disabled_creates_no_state_folder(self) -> None:
        self.configure({"push": {"enabled": "false"}})
        assert not os.path.exists(self.colpath + "/.Radicale.push")

    def test_auto_without_libraries_creates_no_state_folder(
            self, monkeypatch: pytest.MonkeyPatch) -> None:
        real = importlib.util.find_spec
        monkeypatch.setattr(
            importlib.util, "find_spec",
            lambda name, *a, **k: None if name == "py_vapid" else real(
                name, *a, **k))
        self.configure({})
        assert self.application._push.enabled is False
        assert not os.path.exists(self.colpath + "/.Radicale.push")

    @needs_vapid
    def test_enabled_creates_key_in_state_folder(self) -> None:
        pytest.importorskip("pywebpush")
        skip_without_hard_links()
        self.configure({"push": {"enabled": "true"}})
        assert self.application._push.enabled is True
        assert os.path.isfile(
            self.colpath + "/.Radicale.push/vapid_private.pem")

    @needs_vapid
    def test_unreadable_key_disables_push_and_logs_error(
            self, caplog: pytest.LogCaptureFixture) -> None:
        pytest.importorskip("pywebpush")
        folder = self.colpath + "/.Radicale.push"
        os.makedirs(folder)
        with open(folder + "/vapid_private.pem", "w") as f:
            f.write("not a pem")
        with caplog.at_level(logging.ERROR, logger="radicale"):
            self.configure(self._remote_user({"enabled": "true"}))
        assert self.application._push.enabled is False
        assert [r for r in caplog.records if r.levelno >= logging.ERROR
                and "VAPID" in r.getMessage()
                and "delete" in r.getMessage()]
        self._put_event()

    @needs_vapid
    def test_state_path_not_a_directory_disables_push_and_logs_error(
            self, caplog: pytest.LogCaptureFixture) -> None:
        pytest.importorskip("pywebpush")
        with open(self.colpath + "/.Radicale.push", "w") as f:
            f.write("a file where the folder should be")
        with caplog.at_level(logging.ERROR, logger="radicale"):
            self.configure(self._remote_user({"enabled": "true"}))
        assert self.application._push.enabled is False
        assert [r for r in caplog.records if r.levelno >= logging.ERROR
                and "VAPID" in r.getMessage()]
        self._put_event()

    @needs_vapid
    def test_link_failure_disables_push_and_logs_error(
            self, caplog: pytest.LogCaptureFixture,
            monkeypatch: pytest.MonkeyPatch) -> None:
        pytest.importorskip("pywebpush")

        def link(*args: Any, **kwargs: Any) -> None:
            raise OSError(errno.EPERM, "not permitted")
        monkeypatch.setattr(os, "link", link)
        with caplog.at_level(logging.ERROR, logger="radicale"):
            self.configure(self._remote_user({"enabled": "true"}))
        assert self.application._push.enabled is False
        assert [r for r in caplog.records if r.levelno >= logging.ERROR
                and "VAPID" in r.getMessage()
                and r.exc_info and "hard links" in str(r.exc_info[1])]
        self._put_event()

    @needs_vapid
    @pytest.mark.skipif(sys.platform == "win32" or (
        hasattr(os, "geteuid") and os.geteuid() == 0),
        reason="needs POSIX permissions and a non-root user")
    def test_read_only_storage_folder_disables_push(
            self, caplog: pytest.LogCaptureFixture) -> None:
        pytest.importorskip("pywebpush")
        skip_without_hard_links()
        try:
            os.chmod(self.colpath, 0o500)
        except PermissionError:
            pytest.skip("the filesystem does not support chmod")
        try:
            with caplog.at_level(logging.ERROR, logger="radicale"):
                self.configure({"push": {"enabled": "true"}})
        finally:
            os.chmod(self.colpath, 0o700)
        assert self.application._push.enabled is False
        assert [r for r in caplog.records if r.levelno >= logging.ERROR
                and "VAPID" in r.getMessage()
                and r.exc_info and isinstance(r.exc_info[1], PermissionError)]
