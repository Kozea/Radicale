# This file is part of Radicale - CalDAV and CardDAV server
# Copyright © 2008 Nicolas Kandel
# Copyright © 2008 Pascal Halter
# Copyright © 2008-2017 Guillaume Ayoub
# Copyright © 2017-2021 Unrud <unrud@outlook.com>
# Copyright © 2026-2026 Peter Bieringer <pb@bieringer.de>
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
Radicale Helpers module.

This module offers helpers to use in tests.

"""

import builtins
import hashlib
import logging
import os
import re
import tempfile
import uuid
from typing import IO, Any, Optional

import pytest

from radicale import config, types
from radicale.push import vapid

EXAMPLES_FOLDER: str = os.path.join(os.path.dirname(__file__), "static")


def get_file_path(file_name: str) -> str:
    return os.path.join(EXAMPLES_FOLDER, file_name)


def skip_without_hard_links() -> None:
    """Skip the test when the temporary folder has no hard links.

    The VAPID key is published with ``os.link``, so push cannot start in
    the storage folder there. Pytest's own ``tmp_path`` is not checked: the
    filesystem tox environments keep it off that filesystem.
    """
    with tempfile.TemporaryDirectory() as folder:
        source = os.path.join(folder, "source")
        with open(source, "w"):
            pass
        try:
            os.link(source, os.path.join(folder, "link"))
        except OSError as e:
            if e.errno not in vapid.NO_HARD_LINKS:
                raise
            pytest.skip("the temporary folder does not support hard links")


def get_file_content(file_name: str) -> str:
    with open(get_file_path(file_name), encoding="utf-8") as f:
        return f.read()


class DefaultEncodingOpen:
    """``open`` that uses ``encoding`` for text files opened without one."""

    def __init__(self, encoding: str) -> None:
        self.encoding = encoding
        self.calls = 0

    def __call__(self, file: Any, mode: str = "r", *args: Any,
                 **kwargs: Any) -> IO[Any]:
        self.calls += 1
        if "b" not in mode:
            if len(args) >= 2:
                if args[1] is None:
                    args = (args[0], self.encoding) + args[2:]
            elif kwargs.get("encoding") is None:
                kwargs["encoding"] = self.encoding
        return builtins.open(file, mode, *args, **kwargs)


def busy_event_uid(collection_path: str, start: str, end: str, fbtype: str) -> str:
    """UID of one busy VEVENT: SHA-256 of path, UTC period, and FBTYPE."""
    key = "%s\n%s\n%s\n%s" % (collection_path, start, end, fbtype)
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return str(uuid.UUID(digest[:32]))


def build_itip_ics(source_ics: str, method: str, recipient_email: str,
                   sequence: Optional[int] = None) -> str:
    """Build the iTIP calendar object for one recipient."""
    # Not at the top, as few of the tests that import this module need it.
    from radicale.hook.email.scheduling import itip_builder

    return itip_builder(source_ics, method, sequence)(recipient_email)


def configuration_to_dict(configuration: config.Configuration) -> types.CONFIG:
    """Convert configuration to a dict with raw values."""
    return {section: {option: configuration.get_raw(section, option)
                      for option in configuration.options(section)
                      if not option.startswith("_")}
            for section in configuration.sections()
            if not section.startswith("_")}


def compare_dict(d: dict[str, str], d_ref: dict[str, str]) -> bool:
    """Compare dictionary against reference."""
    for key in d_ref:
        logging.debug("* check d[%s]=%r <-> d_ref[%s]=%r", key, d[key], key, d_ref[key])
        assert key in d
        assert d[key] == d_ref[key]
    return True


def find_hook_json_in_list(lines: list[str]) -> str:
    """Find hook-json in list."""
    s = None
    for line in lines:
        if line.find("hook-json ") != -1:
            r = re.search('\nhook-json ({.*})\n', line)
            if r:
                s = r.group(1).replace("'", "\"")
                break
    assert s is not None
    return s
