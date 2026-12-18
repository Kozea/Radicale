# This file is part of Radicale - CalDAV and CardDAV server
# Copyright © 2012-2016 Jean-Marc Martins
# Copyright © 2012-2017 Guillaume Ayoub
# Copyright © 2017-2022 Unrud <unrud@outlook.com>
# Copyright © 2024-2026 Peter Bieringer <pb@bieringer.de>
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
Radicale tests with simple requests and authentication.

"""

import base64
import logging
import os
import sys
from types import SimpleNamespace
from typing import Iterable, Tuple, Union

import pytest

import radicale
from radicale import pathutils, xmlutils
from radicale.auth import BaseAuth, htpasswd
from radicale.tests import BaseTest


class TestBaseAuthRequests(BaseTest):
    """Tests basic requests with auth.

    We should setup auth for each type before creating the Application object.

    """

    @pytest.fixture(autouse=True)
    def disable_backend_padding(self, monkeypatch):
        # Only check authentication behavior in this module. Padding has its own tests.
        monkeypatch.setattr(BaseAuth, "_sleep_for_constant_exec_time",
                            lambda *args, **kwargs: None)

    BCRYPT_MAX_PWLEN = htpasswd.Auth.BCRYPT_MAX_PWLEN

    ERROR_AUTODETECT_UNSUPPORTED = "hash method not supported or hash malformed, value starting with '$<id>$' or '{<scheme>}' is not compared as plaintext"
    WARNING_AUTODETECT_UNSUPPORTED = "htpasswd file contains unsupported or malformed hash for login: '%s' (line: %d / login will be rejected, a plaintext password starting with '$<id>$' or '{<scheme>}' requires htpasswd_encryption = plain)"

    # test for available bcrypt module
    try:
        import bcrypt
    except ImportError:
        has_bcrypt = 0
    else:
        has_bcrypt = 1

    # test for available argon2 module
    try:
        # argon2-cffi is passlib's backend: imported only to fail early if absent
        import argon2 as argon2_backend  # noqa: F401
        from passlib.hash import argon2
    except ImportError:
        has_argon2 = 0
    else:
        has_argon2 = 1

    def _test_htpasswd(self, htpasswd_encryption: str, htpasswd_content: str,
                       test_matrix: Union[str, Iterable[Tuple[str, str, bool]]]
                       = "ascii", delay: float = 0, check: int = 207) -> None:
        """Test htpasswd authentication with user "tmp" and password "bepo" for
           ``test_matrix`` "ascii" or user "😀" and password "🔑" for
           ``test_matrix`` "unicode"."""
        htpasswd_file_path = os.path.join(self.colpath, ".htpasswd")
        encoding: str = self.configuration.get("encoding", "stock")
        with open(htpasswd_file_path, "w", encoding=encoding) as f:
            f.write(htpasswd_content)
        self.configure({"auth": {"type": "htpasswd",
                                 "delay": delay,
                                 "htpasswd_filename": htpasswd_file_path,
                                 "htpasswd_encryption": htpasswd_encryption},
                        "server": {"delay_on_error": 0}})
        if test_matrix == "ascii":
            test_matrix = (("tmp", "bepo", True), ("tmp", "tmp", False),
                           ("tmp", "", False), ("unk", "unk", False),
                           ("unk", "", False), ("", "", False))
        elif test_matrix == "unicode":
            test_matrix = (("😀", "🔑", True), ("😀", "🌹", False),
                           ("😁", "🔑", False), ("😀", "", False),
                           ("", "🔑", False), ("", "", False))
        elif isinstance(test_matrix, str):
            raise ValueError("Unknown test matrix %r" % test_matrix)
        for user, password, valid in test_matrix:
            self.propfind("/", check=check if valid else 401,
                          login="%s:%s" % (user, password))

    def test_htpasswd_plain(self) -> None:
        self._test_htpasswd("plain", "tmp:bepo")

    def test_htpasswd_blacklist_plain(self) -> None:
        self._test_htpasswd("plain", "tmp:be:po", (
            ("tm" + chr(9) + "p", "be:po", True), ("tm" + chr(9) + "p", "bepo", False)), check=401)
        self._test_htpasswd("plain", "tmp:be:po", (
            ("tm'p", "be:po", True), ("tm'p", "bepo", False)), check=401)
        self._test_htpasswd("plain", "tmp:be:po", (
            ('tm"p', "be:po", True), ('tm"p', "bepo", False)), check=401)

    def test_htpasswd_plain_autodetect(self) -> None:
        self._test_htpasswd("autodetect", "tmp:bepo")

    def test_htpasswd_plain_autodetect_no_hash_marker(self, caplog) -> None:
        # not marked as hash by "$<id>$..." or "{<scheme>}...": plaintext
        caplog.set_level(logging.DEBUG)
        for password in ("$bepo", "be$po$", "$$bepo", "$1$", "$be po$x", "$be.po$x", "$-bepo$x", "{bepo", "{}bepo", "be{po}", "{SHA}", "{be po}x", "{-bepo}x"):
            self._test_htpasswd("autodetect", "tmp:%s" % password, (
                ("tmp", password, True), ("tmp", "bepo", False)))
        assert not [line for line in caplog.messages if "unsupported or malformed hash" in line]

    def test_htpasswd_plain_hash_marker(self, caplog) -> None:
        # "plain": a value marked as hash is the password, nothing reported
        caplog.set_level(logging.DEBUG)
        for password in ("{SHA}bepo", "$1$bepo"):
            self._test_htpasswd("plain", "tmp:%s" % password, (
                ("tmp", password, True), ("tmp", "bepo", False)))
        assert not [line for line in caplog.messages if "unsupported or malformed hash" in line]

    def _test_htpasswd_autodetect_rejected(self, caplog, digest: str, error: str, htpasswd_extra: str = "") -> None:
        """Test that neither the password "bepo" nor the stored value is
           accepted for user "tmp", that the reason is logged on login, that
           the entry is reported when the file is read on start and that
           none of the log lines of this test contains the stored value."""
        caplog.set_level(logging.DEBUG)
        caplog.clear()
        self._test_htpasswd("autodetect", "tmp:%s%s" % (digest, htpasswd_extra), (
            ("tmp", "bepo", False), ("tmp", digest, False),
            ("tmp", digest.strip(), False)))
        expected = "Login verification failed for user: 'tmp' (htpasswd/autodetect) with error '%s'" % error
        assert caplog.messages.count(expected) == 3
        assert caplog.messages.count(self.WARNING_AUTODETECT_UNSUPPORTED % ("tmp", 1)) == 1
        assert not [line for line in caplog.messages if digest.strip() in line]

    def test_htpasswd_autodetect_unsupported_sha1(self, caplog) -> None:
        # htpasswd -s
        self._test_htpasswd_autodetect_rejected(caplog, "{SHA}UWRS3uSJJq2itZQEUyIH8rRajCM=", self.ERROR_AUTODETECT_UNSUPPORTED)

    def test_htpasswd_autodetect_unsupported_yescrypt(self, caplog) -> None:
        # example value in yescrypt format, not a hash of "bepo"
        self._test_htpasswd_autodetect_rejected(caplog, "$y$j9T$F5Jx5fExrKuPp53xLKQ..1$X3DX6M94c7o.9agCG9G317fhZg9SqC.5i5rd.RhAtQ7", self.ERROR_AUTODETECT_UNSUPPORTED)

    def test_htpasswd_autodetect_unsupported_marker(self, caplog) -> None:
        # example values (not hashes of "bepo"): multi-character <id> and
        # <scheme>, lower case and each of the non-alphanumeric characters
        for digest in ("$1$short$3LLzyyDKL3Tyhm/NQhPDs1",
                       "$sha1$40000$jtNX3nZ2$hBNaIXkt4wBI2o5rsi8KejSjNqIq",
                       "$pbkdf2-sha256$29000$x$y",
                       "$md5,rounds=5000$GUBv0xjJ$mSwgIswdjlTY0YxV7HBVm0",
                       "$dynamic_82$x$y",
                       "$2y$05$abc",
                       "{SSHA}6qPzyJjtvtOSHWTzmqnVxhJCd7ZzaG9ydA==",
                       "{sha}UWRS3uSJJq2itZQEUyIH8rRajCM=",
                       "{PBKDF2-SHA256}x",
                       "{SHA256.HEX}x",
                       "{X_Y}x"):
            self._test_htpasswd_autodetect_rejected(caplog, digest, self.ERROR_AUTODETECT_UNSUPPORTED)

    def test_htpasswd_autodetect_unsupported_md5_short_salt(self, caplog) -> None:
        # valid MD5-APR1 hash of "bepo", accepted by "md5", but not detected
        # by "autodetect" (salt shorter than 8 characters): has to be rejected
        self._test_htpasswd("md5", "tmp:$apr1$abc$4oD7VOc0IL50B1X7VJFww0")
        self._test_htpasswd_autodetect_rejected(caplog, "$apr1$abc$4oD7VOc0IL50B1X7VJFww0", self.ERROR_AUTODETECT_UNSUPPORTED)

    def test_htpasswd_autodetect_leading_whitespace_rejected(self, caplog) -> None:
        # valid hash behind whitespace: "sha512" strips the value, "autodetect"
        # does not detect the method and has to reject it
        self._test_htpasswd_autodetect_rejected(caplog, "\t $6$3Qhl8r6FLagYdHYa$UCH9yXCed4A.J9FQsFPYAOXImzZUMfvLa0lwcWOxWYLOF5sE/lF99auQ4jKvHY2vijxmefl7G6kMqZ8JPdhIJ/", self.ERROR_AUTODETECT_UNSUPPORTED)

    def test_htpasswd_autodetect_malformed_sha256(self, caplog) -> None:
        # salt longer than 16 characters
        self._test_htpasswd_autodetect_rejected(caplog, "$5$i4Ni4TQq6L5FKss5X$ilpTjkmnxkwZeV35GB9cYSsDXTALBn6KtWRJAzNlCL/", self.ERROR_AUTODETECT_UNSUPPORTED)

    def test_htpasswd_autodetect_malformed_sha512(self, caplog) -> None:
        # salt longer than 16 characters
        self._test_htpasswd_autodetect_rejected(caplog, "$6$3Qhl8r6FLagYdHYaX$UCH9yXCed4A.J9FQsFPYAOXImzZUMfvLa0lwcWOxWYLOF5sE/lF99auQ4jKvHY2vijxmefl7G6kMqZ8JPdhIJ/", self.ERROR_AUTODETECT_UNSUPPORTED)

    def test_htpasswd_autodetect_length_not_matching_bcrypt(self, caplog) -> None:
        # only BCRYPT-like entry in the file, works also without bcrypt module
        self._test_htpasswd_autodetect_rejected(caplog, "$2y$05$oD7hbiQFQlvCM7zoalo/T.MssV3VNTRI3w5KDnj8NTUKJNWfVpvRqX", "hash length not matching for BCRYPT: 61")

    def test_htpasswd_autodetect_unsupported_cache_reread(self, caplog) -> None:
        # entry is also reported when the cached file is read again
        caplog.set_level(logging.DEBUG)
        digest = "{SHA}UWRS3uSJJq2itZQEUyIH8rRajCM="
        self.configure({"auth": {"htpasswd_cache": "True"}})
        self._test_htpasswd("autodetect", "tmp:bepo")
        assert not [line for line in caplog.messages if "unsupported or malformed hash" in line]
        with open(os.path.join(self.colpath, ".htpasswd"), "w", encoding=self.configuration.get("encoding", "stock")) as f:
            f.write("ign:ign\ntmp:%s" % digest)
        for password in ("bepo", digest):
            self.propfind("/", check=401, login="tmp:%s" % password)
        assert caplog.messages.count(self.WARNING_AUTODETECT_UNSUPPORTED % ("tmp", 2)) == 1
        assert not [line for line in caplog.messages if digest in line]

    HASH_BCRYPT = "$2y$05$oD7hbiQFQlvCM7zoalo/T.MssV3VNTRI3w5KDnj8NTUKJNWfVpvRq"
    HASH_ARGON2 = "$argon2id$v=19$m=32,t=1,p=4$t7bWuneOkdIa45xTqjXGmA$RveW7okKV7cx5I2jmD0uW+eqj21J9zg+EGXErg1HZGo"

    def _test_htpasswd_autodetect_changed_after_start(self, cache: bool, start: str, *steps: str) -> None:
        """Start with htpasswd content ``start`` (user "tmp", password
           "bepo"), then replace the content of the file by each of ``steps``:
           an entry of user "tmp" has to accept the password "bepo" and to
           refuse the stored value, without entry the login is refused."""
        self.configure({"auth": {"htpasswd_cache": str(cache)}})
        self._test_htpasswd("autodetect", start)
        for content in steps:
            with open(os.path.join(self.colpath, ".htpasswd"), "w", encoding=self.configuration.get("encoding", "stock")) as f:
                f.write(content)
            digest = dict(line.split(":", maxsplit=1) for line in content.split("\n")).get("tmp")
            self.propfind("/", check=207 if digest else 401, login="tmp:bepo")
            if digest:
                self.propfind("/", check=401, login="tmp:%s" % digest)

    @pytest.mark.skipif(has_bcrypt == 0, reason="No bcrypt module installed")
    def test_htpasswd_autodetect_bcrypt_added_after_start(self) -> None:
        self._test_htpasswd_autodetect_changed_after_start(False, "tmp:bepo", "ign:ign\ntmp:" + self.HASH_BCRYPT)

    @pytest.mark.skipif(has_bcrypt == 0, reason="No bcrypt module installed")
    def test_htpasswd_autodetect_bcrypt_added_after_start_cache(self) -> None:
        self._test_htpasswd_autodetect_changed_after_start(True, "tmp:bepo", "ign:ign\ntmp:" + self.HASH_BCRYPT)

    @pytest.mark.skipif(has_argon2 == 0, reason="No argon2 module installed")
    def test_htpasswd_autodetect_argon2_added_after_start(self) -> None:
        self._test_htpasswd_autodetect_changed_after_start(False, "tmp:bepo", "ign:ign\ntmp:" + self.HASH_ARGON2)

    @pytest.mark.skipif(has_argon2 == 0, reason="No argon2 module installed")
    def test_htpasswd_autodetect_argon2_added_after_start_cache(self) -> None:
        self._test_htpasswd_autodetect_changed_after_start(True, "tmp:bepo", "ign:ign\ntmp:" + self.HASH_ARGON2)

    @pytest.mark.skipif(has_bcrypt == 0 or has_argon2 == 0, reason="No bcrypt or no argon2 module installed")
    def test_htpasswd_autodetect_argon2_added_after_start_with_bcrypt(self) -> None:
        for cache in (False, True):
            self._test_htpasswd_autodetect_changed_after_start(cache, "tmp:" + self.HASH_BCRYPT, "tmp:" + self.HASH_ARGON2, "tmp:" + self.HASH_BCRYPT)

    @pytest.mark.skipif(has_bcrypt == 0, reason="No bcrypt module installed")
    def test_htpasswd_autodetect_bcrypt_removed_and_added_again(self) -> None:
        for cache in (False, True):
            self._test_htpasswd_autodetect_changed_after_start(cache, "tmp:bepo", "ign:ign\ntmp:" + self.HASH_BCRYPT, "ign:ign", "ign:ign\ntmp:" + self.HASH_BCRYPT)

    def test_htpasswd_plain_password_split(self) -> None:
        self._test_htpasswd("plain", "tmp:be:po", (
            ("tmp", "be:po", True), ("tmp", "bepo", False)))

    def test_htpasswd_plain_unicode(self) -> None:
        if not pathutils.path_supports_unicode(self.colpath):
            check = 401
        else:
            check = 207
        self._test_htpasswd("plain", "😀:🔑", "unicode", check=check)

    def test_htpasswd_strict_plain_unicode(self) -> None:
        """user with unicode chars is not permitted"""
        self.configure({"server": {"validate_user_value": "strict"}})
        if not pathutils.path_supports_unicode(self.colpath):
            check = 401
        else:
            check = 401
        self._test_htpasswd("plain", "😀:🔑", "unicode", check=check)

    def test_htpasswd_minimal_plain_unicode(self) -> None:
        """user with unicode chars is permitted"""
        self.configure({"server": {"validate_user_value": "minimal"}})
        if not pathutils.path_supports_unicode(self.colpath):
            check = 401
        else:
            check = 207
        self._test_htpasswd("plain", "😀:🔑", "unicode", check=check)

    def test_htpasswd_minimal_plain_special(self) -> None:
        """user with special chars is not permitted"""
        self.configure({"server": {"validate_user_value": "minimal"}})
        check = 401
        self._test_htpasswd("plain", "*?*:bepo", "ascii", check=check)

    def test_htpasswd_unicode_plain_unicode(self) -> None:
        """user with unicode symbols is not permitted"""
        self.configure({"server": {"validate_user_value": "unicode-letter"}})
        if not pathutils.path_supports_unicode(self.colpath):
            check = 401
        else:
            check = 401
        self._test_htpasswd("plain", "😀:🔑", "unicode", check=check)

    @pytest.mark.parametrize("validate_type", ["no-unicode", "unicode-none"])
    def test_htpasswd_no_unicode_plain_unicode(self, validate_type: str
                                               ) -> None:
        """user with chars above U+00FF is not permitted"""
        self.configure({"server": {"validate_user_value": validate_type}})
        self._test_htpasswd("plain", "😀:🔑", "unicode", check=401)
        # first char above U+00FF
        self._test_htpasswd("plain", "x\u0100:bepo", (
            ("x\u0100", "bepo", True), ("tmp", "bepo", False)), check=401)

    @pytest.mark.parametrize("validate_type", ["no-unicode", "unicode-none"])
    def test_htpasswd_no_unicode_plain_latin1(self, validate_type: str
                                              ) -> None:
        """user with chars up to U+00FF is permitted"""
        self.configure({"server": {"validate_user_value": validate_type}})
        if not pathutils.path_supports_unicode(self.colpath):
            pytest.skip("storage folder does not support unicode")
        self._test_htpasswd("plain", "x\u00ff:bepo", (
            ("x\u00ff", "bepo", True), ("tmp", "bepo", False)), check=207)

    @pytest.mark.parametrize("validate_type", ["no-unicode", "unicode-none"])
    def test_htpasswd_no_unicode_plain_ascii(self, validate_type: str
                                             ) -> None:
        """user with ASCII chars is permitted"""
        self.configure({"server": {"validate_user_value": validate_type}})
        self._test_htpasswd("plain", "tmp:bepo", "ascii", check=207)

    def test_htpasswd_invalid_user_start_with_at(self) -> None:
        """user start with @ is not permitted"""
        self._test_htpasswd("plain", "@domain.example:test", (
            ("@domain.example", "test", True), ("@domain.example", "test", False)), check=401)

    def test_htpasswd_invalid_user_end_with_at(self) -> None:
        """user end with @ is not permitted"""
        self._test_htpasswd("plain", "domain.example@:test", (
            ("domain.example@", "test", True), ("domain.example@", "test", False)), check=401)

    def test_htpasswd_invalid_user_start_with_encoded_at(self) -> None:
        """user start with encoded @ is not permitted"""
        self.configure({"auth": {"urldecode_username": "True"}})
        self._test_htpasswd("plain", "@domain.example:test", (
            ("%40domain.example", "test", True), ("%40domain.example", "test", False)), check=401)

    def test_htpasswd_invalid_user_end_with_encoded_at(self) -> None:
        """user end with encoded @ is not permitted"""
        self.configure({"auth": {"urldecode_username": "True"}})
        self._test_htpasswd("plain", "domain.example@:test", (
            ("domain.example%40", "test", True), ("domain.example%40", "test", False)), check=401)

    def test_htpasswd_invalid_user_with_more_encoded_at(self) -> None:
        """user with more encoded @ is not permitted"""
        self.configure({"auth": {"urldecode_username": "True"}})
        self._test_htpasswd("plain", "user@group@domain.example:test", (
            ("user%40group%40domain.example", "test", True), ("user%40group%40domain.example", "test", False)), check=401)

    def test_htpasswd_invalid_user_start_with_colon(self) -> None:
        """user start with : is not permitted"""
        try:
            self._test_htpasswd("plain", ":group:test", (
                (":group", "test", True), (":group", "test", False)), check=401)
        except RuntimeError:
            pass
        else:
            raise

    def test_htpasswd_invalid_user_start_with_encoded_colon(self) -> None:
        """user start with encoded : is not permitted"""
        self.configure({"auth": {"urldecode_username": "True"}})
        self._test_htpasswd("plain", "'%3Adomain.example:test", (
            ("%3Adomain.example", "test", True), ("%3Adomain.example", "test", False)), check=401)

    def test_htpasswd_invalid_user_end_with_encoded_colon(self) -> None:
        """user end with encoded : is not permitted"""
        self.configure({"auth": {"urldecode_username": "True"}})
        self._test_htpasswd("plain", "domain.example:test", (
            ("domain.example%3A", "test", True), ("domain.example%3A", "test", False)), check=401)

    def test_htpasswd_invalid_user_with_any_encoded_colon(self) -> None:
        """user with any encoded : is not permitted"""
        self.configure({"auth": {"urldecode_username": "True"}})
        self._test_htpasswd("plain", "user%3Adomain.example:test", (
            ("user%3Adomain.example", "test", True), ("user%3Adomain.example", "test", False)), check=401)

    def test_htpasswd_md5(self) -> None:
        self._test_htpasswd("md5", "tmp:$apr1$BI7VKCZh$GKW4vq2hqDINMr8uv7lDY/")

    def test_htpasswd_md5_autodetect(self) -> None:
        self._test_htpasswd("autodetect", "tmp:$apr1$BI7VKCZh$GKW4vq2hqDINMr8uv7lDY/")

    def test_htpasswd_md5_unicode(self):
        if not pathutils.path_supports_unicode(self.colpath):
            check = 401
        else:
            check = 207
        self._test_htpasswd(
            "md5", "😀:$apr1$w4ev89r1$29xO8EvJmS2HEAadQ5qy11", "unicode", check=check)

    def test_htpasswd_sha256(self) -> None:
        self._test_htpasswd("sha256", "tmp:$5$i4Ni4TQq6L5FKss5$ilpTjkmnxkwZeV35GB9cYSsDXTALBn6KtWRJAzNlCL/")

    def test_htpasswd_sha256_autodetect(self) -> None:
        self._test_htpasswd("autodetect", "tmp:$5$i4Ni4TQq6L5FKss5$ilpTjkmnxkwZeV35GB9cYSsDXTALBn6KtWRJAzNlCL/")

    def test_htpasswd_sha256_autodetect_with_rounds(self) -> None:
        self._test_htpasswd("autodetect", "tmp:$5$rounds=2500$9QD/kpJlV71PCXWy$/AbUzxa6kjDWHJ8BLU1hyQUBN/8wsGEf.rNjuKDHA24")

    def test_htpasswd_sha512(self) -> None:
        self._test_htpasswd("sha512", "tmp:$6$3Qhl8r6FLagYdHYa$UCH9yXCed4A.J9FQsFPYAOXImzZUMfvLa0lwcWOxWYLOF5sE/lF99auQ4jKvHY2vijxmefl7G6kMqZ8JPdhIJ/")

    def test_htpasswd_sha512_autodetect(self) -> None:
        self._test_htpasswd("autodetect", "tmp:$6$3Qhl8r6FLagYdHYa$UCH9yXCed4A.J9FQsFPYAOXImzZUMfvLa0lwcWOxWYLOF5sE/lF99auQ4jKvHY2vijxmefl7G6kMqZ8JPdhIJ/")

    def test_htpasswd_sha512_autodetect_with_rounds(self) -> None:
        self._test_htpasswd("autodetect", "tmp:$6$rounds=2500$A1H/cZUl3CBnsplz$bSKYCDQ/YGR..YhxaZcM1eKmAi/jlnpbENKU8a.9kE95JBIpyUss3.cUyss0xQnhjD4PReN4sAzmdziWmoCsg/")

    def _test_htpasswd_autodetect_hash(self, caplog, digest: str) -> None:
        """Test that the password "bepo" is accepted for user "tmp", the
           stored hash is not and the entry is not reported as unsupported."""
        caplog.set_level(logging.DEBUG)
        self._test_htpasswd("autodetect", "tmp:%s" % digest, (
            ("tmp", "bepo", True), ("tmp", digest, False),
            ("tmp", "tmp", False), ("tmp", "", False)))
        assert not [line for line in caplog.messages if "unsupported or malformed hash" in line]

    def test_htpasswd_sha256_autodetect_short_salt(self, caplog) -> None:
        self._test_htpasswd_autodetect_hash(caplog, "$5$short$dlFe73QftAtQ4kbCZGMRybg1W5fvpDKkCVAp1B3AwE3")

    def test_htpasswd_sha256_autodetect_short_salt_with_rounds(self, caplog) -> None:
        self._test_htpasswd_autodetect_hash(caplog, "$5$rounds=2500$short$FWzHT9yqXdpbZWzoYN8AO2laBNs2N7yZ0oUOxF1m0u7")

    def test_htpasswd_sha256_autodetect_empty_salt(self, caplog) -> None:
        self._test_htpasswd_autodetect_hash(caplog, "$5$$hX7DQSt2VBnrbtLxSeE/cjRs/b4OBW/y8uRccBDeDU/")

    def test_htpasswd_sha512_autodetect_short_salt(self, caplog) -> None:
        self._test_htpasswd_autodetect_hash(caplog, "$6$short$VrWq3sVYdM8vXkXXUNuI7JB1QMTN4B7AtfAcSBpHGyQS5P.xQfSQ2raq/eyd19utZ4TOVhx/PEAlo6VE3qoF4.")

    def test_htpasswd_sha512_autodetect_short_salt_with_rounds(self, caplog) -> None:
        self._test_htpasswd_autodetect_hash(caplog, "$6$rounds=2500$short$lpUQsoV2d3vlsXkcnpA1gQAcb.e/NX8M72/.OLPiS4FtRmA09TtPEiB2cVKBgLtSWGVfTHb81NKjuFsBwb.VM1")

    def test_htpasswd_sha512_autodetect_empty_salt(self, caplog) -> None:
        self._test_htpasswd_autodetect_hash(caplog, "$6$$vGi9HfPeA/JYYKXjooqAkyfiUN688MJSITYU1dzKAwgzwX7fECCq8UHJb8f2SoZkXfbYrXB5/WCgNR3xSzSau1")

    # Most bcrypt vectors use low work factors. C10 checks double-digit costs.
    @pytest.mark.skipif(has_bcrypt == 0, reason="No bcrypt module installed")
    def test_htpasswd_bcrypt_2a(self) -> None:
        self._test_htpasswd("bcrypt", "tmp:$2a$04$Mj4A9vMecAp/K7.0fMKoVOnRUvBu.iQ5wnmt5qp/4uQGqgOD9DSfq")

    @pytest.mark.skipif(has_bcrypt == 0, reason="No bcrypt module installed")
    def test_htpasswd_bcrypt_2a_autodetect(self) -> None:
        self._test_htpasswd("autodetect", "tmp:$2a$04$Mj4A9vMecAp/K7.0fMKoVOnRUvBu.iQ5wnmt5qp/4uQGqgOD9DSfq")

    @pytest.mark.skipif(has_bcrypt == 0, reason="No bcrypt module installed")
    def test_htpasswd_bcrypt_2b(self) -> None:
        self._test_htpasswd("bcrypt", "tmp:$2b$04$7a4z/fdmXlBIfkz0smvzW.eqQPOi4rZkF8iQaorhBAvqnoFSg/AdW")

    @pytest.mark.skipif(has_bcrypt == 0, reason="No bcrypt module installed")
    def test_htpasswd_bcrypt_2b_autodetect(self) -> None:
        self._test_htpasswd("autodetect", "tmp:$2b$04$7a4z/fdmXlBIfkz0smvzW.eqQPOi4rZkF8iQaorhBAvqnoFSg/AdW")

    @pytest.mark.skipif(has_bcrypt == 0, reason="No bcrypt module installed")
    def test_htpasswd_bcrypt_2y(self) -> None:
        self._test_htpasswd("bcrypt", "tmp:$2y$05$oD7hbiQFQlvCM7zoalo/T.MssV3VNTRI3w5KDnj8NTUKJNWfVpvRq")

    @pytest.mark.skipif(has_bcrypt == 0, reason="No bcrypt module installed")
    def test_htpasswd_bcrypt_2y_autodetect(self) -> None:
        self._test_htpasswd("autodetect", "tmp:$2y$05$oD7hbiQFQlvCM7zoalo/T.MssV3VNTRI3w5KDnj8NTUKJNWfVpvRq")

    @pytest.mark.skipif(has_bcrypt == 0, reason="No bcrypt module installed")
    def test_htpasswd_bcrypt_C10(self) -> None:
        self._test_htpasswd("bcrypt", "tmp:$2y$10$bZsWq06ECzxqi7RmulQvC.T1YHUnLW2E3jn.MU2pvVTGn1dfORt2a")

    @pytest.mark.skipif(has_bcrypt == 0, reason="No bcrypt module installed")
    def test_htpasswd_bcrypt_C10_autodetect(self) -> None:
        self._test_htpasswd("autodetect", "tmp:$2y$10$bZsWq06ECzxqi7RmulQvC.T1YHUnLW2E3jn.MU2pvVTGn1dfORt2a")

    @pytest.mark.skipif(has_bcrypt == 0, reason="No bcrypt module installed")
    def test_htpasswd_bcrypt_autodetect_not_reported(self, caplog) -> None:
        self._test_htpasswd_autodetect_hash(caplog, "$2y$05$oD7hbiQFQlvCM7zoalo/T.MssV3VNTRI3w5KDnj8NTUKJNWfVpvRq")

    @pytest.mark.skipif(has_bcrypt == 0, reason="No bcrypt module installed")
    def test_htpasswd_bcrypt_autodetect_length_not_matching(self, caplog) -> None:
        # with a second, valid BCRYPT entry: BCRYPT is enabled on autodetect
        digest = "$2y$05$oD7hbiQFQlvCM7zoalo/T.MssV3VNTRI3w5KDnj8NTUKJNWfVpvRqX"
        self._test_htpasswd_autodetect_rejected(caplog, digest, "hash length not matching for BCRYPT: 61", "\nign:$2y$05$oD7hbiQFQlvCM7zoalo/T.MssV3VNTRI3w5KDnj8NTUKJNWfVpvRq")

    @pytest.mark.skipif(has_bcrypt == 0, reason="No bcrypt module installed")
    def test_htpasswd_bcrypt_unicode(self) -> None:
        if not pathutils.path_supports_unicode(self.colpath):
            check = 401
        else:
            check = 207
        self._test_htpasswd("bcrypt", "😀:$2y$04$Oyz5aHV4MD9eQJbk6GPemOiJd0xWa2A8YRYXpx84iIb57raZfAvWa", "unicode", check=check)

    @pytest.mark.skipif(has_bcrypt == 0, reason="No bcrypt module installed")
    def test_htpasswd_bcrypt_long(self) -> None:
        import bcrypt
        m = (
             # full available len
             ("tmp", "a" * self.BCRYPT_MAX_PWLEN, True),
             # longer than valid -> same password
             ("tmp", "a" * (self.BCRYPT_MAX_PWLEN + 42), True),
             # shorter that before -> some other password
             ("tmp", "a" * (self.BCRYPT_MAX_PWLEN - 1), False),
             )
        hash = bcrypt.hashpw(("a" * self.BCRYPT_MAX_PWLEN).encode(), bcrypt.gensalt(rounds=4))
        self._test_htpasswd("bcrypt", "tmp:" + hash.decode('utf-8'), m)

    @pytest.mark.skipif(has_bcrypt == 0, reason="No bcrypt module installed")
    def test_bcrypt_hash_long(self) -> None:
        import bcrypt
        salt = bcrypt.gensalt(rounds=4)
        h0 = bcrypt.hashpw(("a" * self.BCRYPT_MAX_PWLEN).encode(), salt)
        try:
            h1 = bcrypt.hashpw(("a" * (self.BCRYPT_MAX_PWLEN + 1)).encode(), salt)
        # bcrypt >= 5, truncated for us
        except ValueError:
            return

        # overlong password produced same hash as maxlen
        assert h0 == h1

    @pytest.mark.skipif(has_argon2 == 0, reason="No argon2 module installed")
    def test_htpasswd_argon2_i(self) -> None:
        self._test_htpasswd("argon2", "tmp:$argon2i$v=19$m=32,t=1,p=4$NgZg7F1rzRkDoNSaMwag9A$J6bCcHMcR4VLTfCPxzc5Y6UWU6JveQwQZiPAAY1EzMs")

    @pytest.mark.skipif(has_argon2 == 0, reason="No argon2 module installed")
    def test_htpasswd_argon2_d(self) -> None:
        self._test_htpasswd("argon2", "tmp:$argon2d$v=19$m=32,t=1,p=4$ufe+txYiJKR0zlkLwVirVQ$f1UQbk8yy9yoA4CsI7W4DYLhS7cU4UVwBA8JQdXY5EM")

    @pytest.mark.skipif(has_argon2 == 0, reason="No argon2 module installed")
    def test_htpasswd_argon2_id(self) -> None:
        self._test_htpasswd("argon2", "tmp:$argon2id$v=19$m=32,t=1,p=4$t7bWuneOkdIa45xTqjXGmA$RveW7okKV7cx5I2jmD0uW+eqj21J9zg+EGXErg1HZGo")

    @pytest.mark.skipif(has_argon2 == 0, reason="No argon2 module installed")
    def test_htpasswd_argon2_id_autodetect(self, caplog) -> None:
        self._test_htpasswd_autodetect_hash(caplog, "$argon2id$v=19$m=32,t=1,p=4$t7bWuneOkdIa45xTqjXGmA$RveW7okKV7cx5I2jmD0uW+eqj21J9zg+EGXErg1HZGo")

    def test_htpasswd_multi(self) -> None:
        self._test_htpasswd("plain", "ign:ign\ntmp:bepo")

    # login cache successful
    @pytest.mark.skipif(radicale.log.logger.getEffectiveLevel() > logging.INFO, reason="requires loglevel INFO")
    def test_htpasswd_login_cache_successful_plain(self, caplog) -> None:
        caplog.set_level(logging.INFO)
        self.configure({"auth": {"cache_logins": "True"}})
        self._test_htpasswd("plain", "tmp:bepo", [("tmp", "bepo", True), ("tmp", "bepo", True)])
        htpasswd_found = False
        htpasswd_cached_found = False
        for line in caplog.messages:
            if line == "Successful login: 'tmp' (htpasswd)":
                htpasswd_found = True
            elif line == "Successful login: 'tmp' (htpasswd/cached)":
                htpasswd_cached_found = True
        if (htpasswd_found is False) or (htpasswd_cached_found is False):
            raise ValueError("Logging misses expected log lines")

    # login cache failed
    def test_htpasswd_login_cache_failed_plain(self, caplog) -> None:
        caplog.set_level(logging.INFO)
        self.configure({"auth": {"cache_logins": "True"}})
        self._test_htpasswd("plain", "tmp:bepo", [("tmp", "bepo1", False), ("tmp", "bepo1", False)])
        htpasswd_found = False
        htpasswd_cached_found = False
        for line in caplog.messages:
            if line == "Failed login attempt from unknown: 'tmp' (htpasswd)":
                htpasswd_found = True
            elif line == "Failed login attempt from unknown: 'tmp' (htpasswd/cached)":
                htpasswd_cached_found = True
        if (htpasswd_found is False) or (htpasswd_cached_found is False):
            raise ValueError("Logging misses expected log lines")

    # login cache failed
    def test_htpasswd_login_cache_failed_delay_plain(self, caplog, monkeypatch) -> None:
        caplog.set_level(logging.INFO)
        sleeps: list[float] = []
        monkeypatch.setattr("radicale.app.time", SimpleNamespace(sleep=sleeps.append))
        monkeypatch.setenv("PYTEST_VERSION", pytest.__version__)
        self.configure({"auth": {"cache_logins": "True"}})
        self._test_htpasswd("plain", "tmp:bepo", [("tmp", "bepo1", False)] * 2,
                            delay=0.3)

        assert sleeps == [0.3, 0.3]
        prefix = "Failed login attempt from unknown: 'tmp'"
        assert [line for line in caplog.messages if line.startswith(prefix)] == [
            prefix + " (htpasswd)",
            prefix + " (htpasswd/cached)",
        ]

    # htpasswd file cache
    def test_htpasswd_file_cache(self, caplog) -> None:
        self.configure({"auth": {"htpasswd_cache": "True"}})
        self._test_htpasswd("plain", "tmp:bepo")

    # detection of broken htpasswd file entries
    def test_htpasswd_broken(self) -> None:
        for userpass in ["tmp:", ":tmp"]:
            try:
                self._test_htpasswd("plain", userpass)
            except RuntimeError:
                pass
            else:
                raise

    def test_htpasswd_whitespace_user(self) -> None:
        for user in (" tmp", "tmp ", " tmp "):
            if not pathutils.path_supports_trailing_whitespace(self.colpath) and user.endswith(' '):
                check = 401
            else:
                check = 207
            self._test_htpasswd("plain", "%s:bepo" % user, (
                (user, "bepo", True), ("tmp", "bepo", False)), check=check)

    def test_htpasswd_problem_user_none(self) -> None:
        self.configure({"server": {"validate_user_value": "none"}})
        for user in ("tm*p", "tm?p"):
            if not pathutils.path_supports_problematic_chars(self.colpath):
                check = 401
            else:
                check = 207
            self._test_htpasswd("plain", "%s:bepo" % user, (
                (user, "bepo", True), ("tmp", "bepo", False)), check=check)

    def test_htpasswd_problem_user_minimal(self) -> None:
        self.configure({"server": {"validate_user_value": "none"}})
        for user in ("tm*p", "tm?p"):
            if not pathutils.path_supports_problematic_chars(self.colpath):
                check = 401
            else:
                check = 207
            self._test_htpasswd("plain", "%s:bepo" % user, (
                (user, "bepo", True), ("tmp", "bepo", False)), check=check)

    def test_htpasswd_whitespace_password(self) -> None:
        for password in (" bepo", "bepo ", " bepo "):
            self._test_htpasswd("plain", "tmp:%s" % password, (
                ("tmp", password, True), ("tmp", "bepo", False)))

    def test_htpasswd_comment(self) -> None:
        self._test_htpasswd("plain", "#comment\n #comment\n \ntmp:bepo\n\n")

    def test_htpasswd_lc_username(self) -> None:
        self.configure({"auth": {"lc_username": "True"}})
        self._test_htpasswd("plain", "tmp:bepo", (
            ("tmp", "bepo", True), ("TMP", "bepo", True), ("tmp1", "bepo", False)))

    def test_htpasswd_uc_username(self) -> None:
        self.configure({"auth": {"uc_username": "True"}})
        self._test_htpasswd("plain", "TMP:bepo", (
            ("tmp", "bepo", True), ("TMP", "bepo", True), ("TMP1", "bepo", False)))

    def test_htpasswd_strip_domain(self) -> None:
        self.configure({"auth": {"strip_domain": "True"}})
        self._test_htpasswd("plain", "tmp:bepo", (
            ("tmp", "bepo", True), ("tmp@domain.example", "bepo", True), ("tmp1", "bepo", False)))

    def test_htpasswd_email_encoding_url_true(self) -> None:
        self.configure({"auth": {"urldecode_username": "True"}})
        self._test_htpasswd("plain", "tmp@domain.example:bepo", (
            ("tmp", "bepo", False), ("tmp%40domain.example", "bepo", True), ("tmp@domain.example", "bepo", True)))

    def test_htpasswd_email_encoding_url_false(self) -> None:
        self.configure({"auth": {"urldecode_username": "False"}})
        self._test_htpasswd("plain", "tmp@domain.example:bepo", (
            ("tmp", "bepo", False), ("tmp%40domain.example", "bepo", False), ("tmp@domain.example", "bepo", True)))

    def test_remote_user(self) -> None:
        self.configure({"auth": {"type": "remote_user"}})
        _, responses = self.propfind("/", """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <prop>
        <current-user-principal />
    </prop>
</propfind>""", REMOTE_USER="test")
        assert responses is not None
        response = responses["/"]
        assert not isinstance(response, int)
        status, prop = response["D:current-user-principal"]
        assert status == 200
        href_element = prop.find(xmlutils.make_clark("D:href"))
        assert href_element is not None and href_element.text == "/test/"

    def test_http_remote_user(self) -> None:
        self.configure({"auth": {"type": "http_remote_user"}})
        _, responses = self.propfind("/", """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <prop>
        <current-user-principal />
    </prop>
</propfind>""", HTTP_REMOTE_USER="test")
        assert responses is not None
        response = responses["/"]
        assert not isinstance(response, int)
        status, prop = response["D:current-user-principal"]
        assert status == 200
        href_element = prop.find(xmlutils.make_clark("D:href"))
        assert href_element is not None and href_element.text == "/test/"

    def test_http_x_remote_user(self) -> None:
        self.configure({"auth": {"type": "http_x_remote_user"}})
        _, responses = self.propfind("/", """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <prop>
        <current-user-principal />
    </prop>
</propfind>""", HTTP_X_REMOTE_USER="test")
        assert responses is not None
        response = responses["/"]
        assert not isinstance(response, int)
        status, prop = response["D:current-user-principal"]
        assert status == 200
        href_element = prop.find(xmlutils.make_clark("D:href"))
        assert href_element is not None and href_element.text == "/test/"

    @pytest.mark.skipif(sys.platform == 'win32', reason="Not supported on Windows")
    def _test_dovecot(
            self, user, password, expected_status, expected_rip=None,
            response=b'FAIL\t1', mech=[b'PLAIN'], broken=None,
            extra_config=None, extra_env=None):
        import socket
        from unittest.mock import DEFAULT, patch

        if extra_env is None:
            extra_env = {}
        if extra_config is None:
            extra_config = {}

        config = {"auth": {"type": "dovecot",
                           "dovecot_socket": "./dovecot.sock"}}
        for toplvl, entries in extra_config.items():
            for key, val in entries.items():
                config[toplvl][key] = val
        self.configure(config)

        if broken is None:
            broken = []

        handshake = b''
        if "version" not in broken:
            handshake += b'VERSION\t'
            if "incompatible" in broken:
                handshake += b'2'
            else:
                handshake += b'1'
            handshake += b'\t2\n'

        if "mech" not in broken:
            handshake += b'MECH\t%b\n' % b' '.join(mech)

        if "duplicate" in broken:
            handshake += b'VERSION\t1\t2\n'

        if "done" not in broken:
            handshake += b'DONE\n'

        sent_rip = None

        def record_sent_data(s, data, flags=None):
            nonlocal sent_rip
            if b'\trip=' in data:
                sent_rip = data.split(b'\trip=')[1].split(b'\t')[0]
            return len(data)

        with patch.multiple(
                'socket.socket',
                connect=DEFAULT,
                send=record_sent_data,
                recv=DEFAULT
                ) as mock_socket:
            if "socket" in broken:
                mock_socket["connect"].side_effect = socket.error(
                        "Testing error with the socket"
                )
            mock_socket["recv"].side_effect = [handshake, response]
            status, _, answer = self.request(
                "PROPFIND", "/",
                HTTP_AUTHORIZATION="Basic %s" % base64.b64encode(
                    ("%s:%s" % (user, password)).encode()).decode(),
                **extra_env)
            assert sent_rip == expected_rip
            assert status == expected_status

    @pytest.mark.skipif(sys.platform == 'win32', reason="Not supported on Windows")
    def test_dovecot_no_user(self):
        self._test_dovecot("", "", 401)

    @pytest.mark.skipif(sys.platform == 'win32', reason="Not supported on Windows")
    def test_dovecot_no_password(self):
        self._test_dovecot("user", "", 401)

    @pytest.mark.skipif(sys.platform == 'win32', reason="Not supported on Windows")
    def test_dovecot_broken_handshake_no_version(self):
        self._test_dovecot("user", "password", 401, broken=["version"])

    @pytest.mark.skipif(sys.platform == 'win32', reason="Not supported on Windows")
    def test_dovecot_broken_handshake_incompatible(self):
        self._test_dovecot("user", "password", 401, broken=["incompatible"])

    @pytest.mark.skipif(sys.platform == 'win32', reason="Not supported on Windows")
    def test_dovecot_broken_handshake_duplicate(self):
        self._test_dovecot(
                "user", "password", 207, response=b'OK\t1',
                broken=["duplicate"]
        )

    @pytest.mark.skipif(sys.platform == 'win32', reason="Not supported on Windows")
    def test_dovecot_broken_handshake_no_mech(self):
        self._test_dovecot("user", "password", 401, broken=["mech"])

    @pytest.mark.skipif(sys.platform == 'win32', reason="Not supported on Windows")
    def test_dovecot_broken_handshake_unsupported_mech(self):
        self._test_dovecot("user", "password", 401, mech=[b'ONE', b'TWO'])

    @pytest.mark.skipif(sys.platform == 'win32', reason="Not supported on Windows")
    def test_dovecot_broken_handshake_no_done(self):
        self._test_dovecot("user", "password", 401, broken=["done"])

    @pytest.mark.skipif(sys.platform == 'win32', reason="Not supported on Windows")
    def test_dovecot_broken_socket(self):
        self._test_dovecot("user", "password", 401, broken=["socket"])

    @pytest.mark.skipif(sys.platform == 'win32', reason="Not supported on Windows")
    def test_dovecot_auth_good1(self):
        self._test_dovecot("user", "password", 207, response=b'OK\t1')

    @pytest.mark.skipif(sys.platform == 'win32', reason="Not supported on Windows")
    def test_dovecot_auth_good2(self):
        self._test_dovecot(
                "user", "password", 207, response=b'OK\t1',
                mech=[b'PLAIN\nEXTRA\tTERM']
        )

        self._test_dovecot("user", "password", 207, response=b'OK\t1')

    @pytest.mark.skipif(sys.platform == 'win32', reason="Not supported on Windows")
    def test_dovecot_auth_bad1(self):
        self._test_dovecot("user", "password", 401, response=b'FAIL\t1')

    @pytest.mark.skipif(sys.platform == 'win32', reason="Not supported on Windows")
    def test_dovecot_auth_bad2(self):
        self._test_dovecot("user", "password", 401, response=b'CONT\t1')

    @pytest.mark.skipif(sys.platform == 'win32', reason="Not supported on Windows")
    def test_dovecot_auth_id_mismatch(self):
        self._test_dovecot("user", "password", 401, response=b'OK\t2')

    @pytest.mark.skipif(sys.platform == 'win32', reason="Not supported on Windows")
    def test_dovecot_remote_addr(self):
        self._test_dovecot("user", "password", 401, expected_rip=b'172.17.16.15',
                           extra_env={
                               'REMOTE_ADDR': '172.17.16.15',
                               'HTTP_X_REMOTE_ADDR': '127.0.0.1',
                           })

    @pytest.mark.skipif(sys.platform == 'win32', reason="Not supported on Windows")
    def test_dovecot_x_remote_addr(self):
        self._test_dovecot("user", "password", 401, expected_rip=b'172.17.16.15',
                           extra_env={
                               'REMOTE_ADDR': '127.0.0.1',
                               'HTTP_X_REMOTE_ADDR': '172.17.16.15',
                           },
                           extra_config={
                               'auth': {"remote_ip_source": "X-Remote-Addr"},
                           })

    @pytest.mark.skipif(sys.platform == 'win32', reason="Not supported on Windows")
    def test_dovecot_x_remote_addr_whitespace(self):
        self._test_dovecot("user", "password", 401, expected_rip=b'172.17.16.15rip=127.0.0.1',
                           extra_env={
                               'REMOTE_ADDR': '127.0.0.1',
                               'HTTP_X_REMOTE_ADDR': '172.17.16.15\trip=127.0.0.1',
                           },
                           extra_config={
                               'auth': {"remote_ip_source": "X-Remote-Addr"},
                           })

    def test_dovecot_port_config(self) -> None:
        # check for invalid port
        logging.info("Try invalid port: 0")
        try:
            self.configure({"auth": {"dovecot_port": 0}})
        except RuntimeError as e:
            logging.info("Exception: %s", str(e))
        else:
            raise

        # check for invalid port
        logging.info("Try invalid port: 65535")
        try:
            self.configure({"auth": {"dovecot_port": 65535}})
        except RuntimeError as e:
            logging.info("Exception: %s", str(e))
        else:
            raise

        # check for valid port
        logging.info("Try valid port")
        self.configure({"auth": {"dovecot_port": 143}})

    def test_custom(self) -> None:
        """Custom authentication."""
        self.configure({"auth": {"type": "radicale.tests.custom.auth"}})
        self.propfind("/tmp/", login="tmp:")

    def test_none(self) -> None:
        self.configure({"auth": {"type": "none"}})
        self.propfind("/tmp/", login="tmp:")

    def test_denyall(self) -> None:
        self.configure({"auth": {"type": "denyall"}})
        self.propfind("/tmp/", login="tmp:", check=401)

    def test_htpasswd_cache_reload_uses_new_password(self) -> None:
        htpasswd_file_path = os.path.join(self.colpath, ".htpasswd")
        with open(htpasswd_file_path, "w") as f:
            f.write("tmp:bepo\n")
        self.configure({
            "auth": {"type": "htpasswd",
                     "htpasswd_filename": htpasswd_file_path,
                     "htpasswd_encryption": "plain",
                     "htpasswd_cache": "True",
                     "delay": "0"},
            "server": {"delay_on_error": "0"}})
        self.propfind("/", login="tmp:bepo", check=207)
        with open(htpasswd_file_path, "w") as f:
            f.write("tmp:newsecret\n")
        self.propfind("/", login="tmp:newsecret", check=207)
        self.propfind("/", login="tmp:bepo", check=401)

    def test_htpasswd_cache_reread_skips_bad_line_and_reminds(self, monkeypatch, caplog) -> None:
        import radicale.auth.htpasswd as htpasswd_module

        caplog.set_level(logging.WARNING)
        htpasswd_file_path = os.path.join(self.colpath, ".htpasswd")
        with open(htpasswd_file_path, "w") as f:
            f.write("tmp:bepo\n")
        self.configure({
            "auth": {"type": "htpasswd",
                     "htpasswd_filename": htpasswd_file_path,
                     "htpasswd_encryption": "plain",
                     "htpasswd_cache": "True",
                     "delay": "0"},
            "server": {"delay_on_error": "0"}})
        self.propfind("/", login="tmp:bepo", check=207)
        with open(htpasswd_file_path, "w") as f:
            f.write("tmp:bepo\n:broken\n")
        clock = {"now": 1_000_000.0}
        monkeypatch.setattr(htpasswd_module.time, "time", lambda: clock["now"])
        self.propfind("/", login="tmp:bepo", check=207)
        clock["now"] += 61
        caplog.clear()
        self.propfind("/", login="tmp:bepo", check=207)
        assert any("htpasswd file still contains issues (REMINDER" in message
                   for message in caplog.messages)
