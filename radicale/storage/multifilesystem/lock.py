# This file is part of Radicale - CalDAV and CardDAV server
# Copyright © 2014 Jean-Marc Martins
# Copyright © 2012-2017 Guillaume Ayoub
# Copyright © 2017-2022 Unrud <unrud@outlook.com>
# Copyright © 2023-2026 Peter Bieringer <pb@bieringer.de>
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

import contextlib
import logging
import os
import shlex
import signal
import subprocess
import sys
from typing import Any, Iterator

from radicale import config, pathutils, types
from radicale.log import logger
from radicale.storage.multifilesystem.base import CollectionBase, StorageBase


def _escape_hook_value(value: str) -> str:
    """Escape a value for the shell word a placeholder feeds.

    Only a value that shlex.quote leaves unquoted reads as data in a
    double-quoted word, between single quotes and as a bare word.
    """
    if shlex.quote(value) != value and value:
        raise ValueError(value)
    return value


class CollectionPartLock(CollectionBase):

    @types.contextmanager
    def _acquire_cache_lock(self, ns: str = "") -> Iterator[None]:
        if self._storage._lock.locked == "w":
            yield
            return
        cache_folder = self._storage._get_collection_cache_subfolder(self._filesystem_path, ".Radicale.cache", ns)
        self._storage._makedirs_synced(cache_folder)
        lock_path = os.path.join(cache_folder,
                                 ".Radicale.lock" + (".%s" % ns if ns else ""))
        logger.debug("Lock file (CollectionPartLock): %r", lock_path)
        lock = pathutils.RwLock(lock_path)
        with lock.acquire("w"):
            yield


class StoragePartLock(StorageBase):

    _lock: pathutils.RwLock
    _hook: str

    def __init__(self, configuration: config.Configuration) -> None:
        super().__init__(configuration)
        lock_path = os.path.join(self._filesystem_folder, ".Radicale.lock")
        logger.debug("Lock file (StoragePartLock): %r", lock_path)
        self._lock = pathutils.RwLock(lock_path)
        self._hook = configuration.get("storage", "hook")

    @types.contextmanager
    def acquire_lock(self, mode: str, user: str = "", *args, **kwargs) -> Iterator[None]:
        with self._lock.acquire(mode):
            yield
            # execute hook
            if mode == "w" and self._hook:
                debug = logger.isEnabledFor(logging.DEBUG)
                # Use new process group for child to prevent terminals
                # from sending SIGINT etc.

                popen_kwargs: dict[str, Any] = {}
                if sys.platform == "win32":
                    popen_kwargs["creationflags"] = (
                        subprocess.CREATE_NEW_PROCESS_GROUP)
                elif sys.version_info < (3, 11):
                    # Process group is also used to identify child processes
                    popen_kwargs["preexec_fn"] = os.setpgrp
                else:
                    popen_kwargs["process_group"] = 0

                # optional argument
                path = kwargs.get('path', "")
                request = kwargs.get('request', "NONE")
                to_path = kwargs.get('to_path', "")
                actor = kwargs.get('actor', user)
                values = {}
                try:
                    for name, value in {
                        "path": os.path.join(self._get_collection_root_folder(), path.removeprefix('/')),
                        "to_path": os.path.join(self._get_collection_root_folder(), to_path.removeprefix('/')) if to_path else "",
                        "cwd": self._filesystem_folder,
                        "request": request,
                        "actor": actor or "Anonymous",
                        "user": user or "Anonymous"
                    }.items():
                        if "%(" + name + ")" not in self._hook:
                            continue
                        try:
                            values[name] = _escape_hook_value(value)
                        except ValueError:
                            logger.warning("Storage hook placeholder '%%(%s)s' contains a character that cannot be quoted safely in every hook position (skip execution of: %r)", name, self._hook)
                            return
                    command = self._hook % values
                except KeyError as e:
                    logger.error(
                        "Storage hook contains not supported placeholder %s "
                        "(skip execution of: %r)",
                        e, self._hook)
                    return

                logger.debug("Executing storage hook: '%s'", command)
                try:
                    p = subprocess.Popen(
                        command,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE if debug else subprocess.DEVNULL,
                        stderr=subprocess.PIPE if debug else subprocess.DEVNULL,
                        shell=True, text=True, cwd=self._filesystem_folder,
                        **popen_kwargs)
                except Exception as e:
                    logger.error(
                        "Execution of storage hook not successful on 'Popen': %s",
                        e)
                    return
                logger.debug("Executing storage hook started 'Popen'")
                try:
                    stdout_data, stderr_data = p.communicate()
                except BaseException as e:  # e.g. KeyboardInterrupt or SystemExit
                    logger.error(
                        "Execution of storage hook not successful on "
                        "'communicate': %s",
                        e)
                    p.kill()
                    p.wait()
                    return
                finally:
                    if sys.platform != "win32":
                        # Kill remaining children identified by process group
                        with contextlib.suppress(OSError):
                            os.killpg(p.pid, signal.SIGKILL)
                logger.debug("Executing storage hook finished")
                if stdout_data:
                    logger.debug("Captured stdout from storage hook:\n%s", stdout_data)
                if stderr_data:
                    logger.debug("Captured stderr from storage hook:\n%s", stderr_data)
                if p.returncode != 0:
                    logger.error(
                        "Execution of storage hook not successful: %s",
                        subprocess.CalledProcessError(p.returncode, p.args))
                    return
