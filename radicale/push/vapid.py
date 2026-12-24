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
The VAPID key of the server and the topics derived from it.

``py_vapid`` and ``cryptography`` are imported inside the functions, because
they are absent on Python 3.9.

"""

import base64
import contextlib
import errno
import hashlib
import hmac
import os
import tempfile
from typing import Any, Callable, Tuple

from radicale import pathutils

KEY_FILE = "vapid_private.pem"
# os.link errors that mean the filesystem has no hard links.
NO_HARD_LINKS = tuple(
    getattr(errno, name) for name in (
        "EPERM", "ENOTSUP", "EOPNOTSUPP", "EXDEV", "EMLINK", "ENOSYS")
    if hasattr(errno, name))


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


class VapidKeys:
    vapid: Any
    private_pem_path: str
    public_key_b64url: str

    def __init__(self, pem_path: str) -> None:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from py_vapid import Vapid
        self.private_pem_path = pem_path
        # Not Vapid.from_file: it generates and saves a key when the file is
        # missing, bypassing the 0600 creation and the atomic publish.
        with open(pem_path, "rb") as f:
            self.vapid = Vapid.from_pem(f.read())
        private_key = self.vapid.private_key
        if not isinstance(private_key, ec.EllipticCurvePrivateKey):
            raise ValueError("the VAPID key must be an elliptic curve key, "
                             "not %s" % type(private_key).__name__)
        if private_key.curve.name != "secp256r1":
            raise ValueError("the VAPID key must use the curve secp256r1 "
                             "(P-256), not %s" % private_key.curve.name)
        self._secret = private_key.private_bytes(
            serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption())
        self.public_key_b64url = _b64url(
            self.vapid.public_key.public_bytes(
                serialization.Encoding.X962,
                serialization.PublicFormat.UncompressedPoint))

    @classmethod
    def load_or_create(cls, folder: str) -> "VapidKeys":
        """Load the key in ``folder``, generating it first when missing.

        Concurrent callers all end up with the key that is on disk.

        """
        path = os.path.join(folder, KEY_FILE)
        if not os.path.exists(path):
            from py_vapid import Vapid
            key = Vapid()
            key.generate_keys()
            os.makedirs(folder, 0o700, exist_ok=True)
            tmp = cls._write_tmp(folder, key)
            try:
                try:
                    # Fails when another caller published a key first.
                    os.link(tmp, path)
                except FileExistsError:
                    pass
                except OSError as e:
                    cls._check_hard_links(folder, e)
                    raise
            finally:
                with contextlib.suppress(OSError):
                    os.unlink(tmp)
        return cls(path)

    @classmethod
    def prepare_rotation(cls, folder: str) -> Tuple[
            Callable[[], "VapidKeys"], Callable[[], None]]:
        """Prepare a new key for ``folder``: ``(publish, discard)``.

        Everything that can fail (generating the key, writing it, keeping
        the old one, hard links) happens here. The returned function only
        renames: the old key becomes ``vapid_private.pem.old`` (replacing an
        earlier one) and the new key replaces the key file atomically, so a
        crash leaves the old or the new key. ``discard`` removes the
        temporary files; ``publish`` calls it too, and the caller calls it
        when ``publish`` is not going to run. It can be called any number of
        times.

        """
        from py_vapid import Vapid
        path = os.path.join(folder, KEY_FILE)
        key = Vapid()
        key.generate_keys()
        tmp = cls._write_tmp(folder, key)
        old_tmp = tmp + ".old"
        try:
            # The hard link keeps the old key until the new one is in place.
            os.link(path, old_tmp)
        except OSError as e:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            cls._check_hard_links(folder, e)
            raise

        def discard() -> None:
            for leftover in (tmp, old_tmp):
                with contextlib.suppress(OSError):
                    os.unlink(leftover)

        def publish() -> "VapidKeys":
            try:
                os.replace(old_tmp, path + ".old")
                os.replace(tmp, path)
            finally:
                discard()
            return cls(path)
        return publish, discard

    @staticmethod
    def _write_tmp(folder: str, key: Any) -> str:
        # mkstemp creates the file with mode 0600, so the key is never
        # world-readable.
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".vapid-")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(key.private_pem())
                f.flush()
                os.fsync(f.fileno())
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise
        return tmp

    @staticmethod
    def _check_hard_links(folder: str, e: OSError) -> None:
        """Raise a ``RuntimeError`` when ``e`` says there are no hard links."""
        if e.errno in NO_HARD_LINKS:
            raise RuntimeError(
                "cannot publish the VAPID key in %r: the filesystem "
                "must support hard links (os.link failed: %s)" %
                (folder, e)) from e

    def topic_for(self, path: str) -> str:
        """Stable 22 character topic of a collection path."""
        key = pathutils.strip_path(pathutils.sanitize_path(path))
        digest = hmac.new(self._secret, key.encode("utf-8"),
                          hashlib.sha256).digest()
        return _b64url(digest)[:22]
