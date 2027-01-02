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

"""A write of the sharing database that fails must not lose existing shares."""

import contextlib
import csv
import errno
import os
import pickle
import sys

import pytest

from radicale import pathutils, sharing
from radicale.tests import BaseTest


class TestSharingAtomicWrite(BaseTest):

    def _load(self, database_type: str, database_path: str = "") -> sharing.BaseSharing:
        """Load the database from disk, as after a restart."""
        self.configure({"sharing": {"type": database_type,
                                    "database_path": database_path,
                                    "collection_by_map": "True"}})
        return sharing.load(self.configuration)

    def _create(self, database: sharing.BaseSharing, name: str) -> dict:
        return database.database_create_sharing(
            ShareType="map", PathOrToken="/user/%s/" % name,
            PathMapped="/owner/%s/" % name, Conversion="none",
            Owner="owner", User="user")

    def _names(self, database: sharing.BaseSharing) -> list:
        return sorted(row["PathOrToken"] for row in
                      database.database_list_sharing(ShareType="map"))

    def test_csv_create_fails(self, monkeypatch) -> None:
        database = self._load("csv")
        assert self._create(database, "a")["status"] == "success"

        def writerows(self, rows) -> None:
            self.writer.writerow(["map", "/user/"])
            raise OSError("No space left on device")

        with monkeypatch.context() as patch:
            patch.setattr(csv.DictWriter, "writerows", writerows)
            with contextlib.suppress(OSError):
                self._create(database, "b")
        assert self._names(self._load("csv")) == ["/user/a/"]

    def test_files_update_fails(self, monkeypatch) -> None:
        database = self._load("files")
        assert self._create(database, "a")["status"] == "success"

        def dump(obj, file) -> None:
            file.write(b"\x80")
            raise OSError("No space left on device")

        with monkeypatch.context() as patch:
            patch.setattr(pickle, "dump", dump)
            assert database.database_update_sharing(
                ShareType="map", PathOrToken="/user/a/",
                Permissions="rw")["status"] == "error"
        assert self._names(self._load("files")) == ["/user/a/"]

    @pytest.mark.skipif(sys.platform == "win32", reason="needs POSIX modes")
    def test_csv_mode_is_kept(self) -> None:
        path = os.path.join(self.colpath, "sharing.csv")
        database = self._load("csv", path)
        try:
            os.chmod(path, 0o600)
        except PermissionError:
            pytest.skip("file system has no permissions")
        if os.stat(path).st_mode & 0o777 != 0o600:
            pytest.skip("file system has no permissions")
        assert self._create(database, "a")["status"] == "success"
        assert os.stat(path).st_mode & 0o777 == 0o600

    @pytest.mark.parametrize("database_type", ["csv", "files"])
    def test_file_system_without_permissions(
            self, monkeypatch, database_type) -> None:
        """VFAT and NTFS can refuse to change the mode of a file."""
        database = self._load(database_type)
        assert self._create(database, "a")["status"] == "success"

        def chmod(*args, **kwargs) -> None:
            raise PermissionError(errno.EPERM, "Operation not permitted")

        with monkeypatch.context() as patch:
            patch.setattr(os, "chmod", chmod)
            assert database.database_update_sharing(
                ShareType="map", PathOrToken="/user/a/",
                Permissions="rw")["status"] == "success"
        row, = self._load(database_type).database_list_sharing(ShareType="map")
        assert row["Permissions"] == "rw"

    def test_csv_symlink_is_kept(self) -> None:
        if not pathutils.path_supports_symlink(self.colpath):
            pytest.skip("file system has no symlinks")
        folder = os.path.join(self.colpath, "elsewhere")
        os.mkdir(folder)
        link = os.path.join(self.colpath, "sharing.csv")
        self._load("csv", os.path.join(folder, "real.csv"))
        os.symlink(os.path.join(folder, "real.csv"), link)
        assert self._create(self._load("csv", link), "a")["status"] == "success"
        assert os.path.islink(link)
        assert os.listdir(folder) == ["real.csv"]
        assert self._names(self._load("csv", link)) == ["/user/a/"]
