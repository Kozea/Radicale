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
Tests for the check of push resource URLs.

"""

import socket
from typing import Any, List

import pytest

from radicale.push import security


def resolver(monkeypatch: pytest.MonkeyPatch, *addresses: str) -> List[Any]:
    calls: List[Any] = []

    def getaddrinfo(host: str, port: Any, *args: Any, **kwargs: Any
                    ) -> List[Any]:
        calls.append((host, port))
        return [(socket.AF_INET6 if ":" in a else socket.AF_INET,
                 socket.SOCK_STREAM, 6, "", (a, port)) for a in addresses]
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    return calls


def test_public_https_url_is_accepted(monkeypatch: pytest.MonkeyPatch
                                      ) -> None:
    calls = resolver(monkeypatch, "93.184.216.34")
    security.check_push_url("https://push.example.org/a?b=c", False)
    assert calls == [("push.example.org", 443)]


@pytest.mark.parametrize("url, message", [
    ("http://push.example.org/a", "https URL"),
    ("ftp://push.example.org/a", "https URL"),
    ("push.example.org/a", "https URL"),
    ("https:///a", "no host"),
    ("https://user:pw@push.example.org/a", "credentials"),
    ("https://user@push.example.org/a", "credentials"),
    ("https://:pw@push.example.org/a", "credentials"),
    ("https://push.example.org:notaport/a", "not a valid URL")])
def test_bad_url_is_refused(monkeypatch: pytest.MonkeyPatch, url: str,
                            message: str) -> None:
    resolver(monkeypatch, "93.184.216.34")
    with pytest.raises(ValueError, match=message):
        security.check_push_url(url, True)


# 2002:a00:1::, 64:ff9b:1::1, 2002:ffff::1 and 64:ff9b:1:ffff::1 are refused
# by is_global on current Pythons; their tuple entries matter on older ones.
@pytest.mark.parametrize("address", [
    "127.0.0.1", "10.0.0.1", "192.168.1.1", "172.16.0.1", "169.254.169.254",
    "0.0.0.0", "100.64.0.1", "224.0.0.1", "240.0.0.1", "::1", "::",
    "fe80::1", "fc00::1", "ff02::1",
    # Mapped addresses are judged as the IPv4 address they carry.
    "::ffff:127.0.0.1", "::ffff:169.254.169.254",
    "fec0::1", "::10.0.0.1", "::127.0.0.1", "::ffff:0:10.0.0.1",
    "2002:a00:1::", "64:ff9b:1::1", "64:ff9b::7f00:1",
    "64:ff9b::a9fe:a9fe", "::192.168.0.1", "::ffff:0:192.168.0.1",
    "fefe::1", "2002:ffff::1", "64:ff9b:1:ffff::1", "64:ff9b::ffff:ffff"])
def test_non_public_address_is_refused(monkeypatch: pytest.MonkeyPatch,
                                       address: str) -> None:
    resolver(monkeypatch, address)
    with pytest.raises(ValueError, match="not a public address"):
        security.check_push_url("https://push.example.org/a", False)
    security.check_push_url("https://push.example.org/a", True)


@pytest.mark.parametrize("address", [
    "::ffff:8.8.8.8", "64:ff9b::1:0:0", "::1:0:0"])  # just outside the lists
def test_public_address_is_accepted(monkeypatch: pytest.MonkeyPatch,
                                    address: str) -> None:
    # shortcut: patched Python releases judge a mapped address by is_global
    # alone, so no test here fails without the ipv4_mapped unwrap; it protects
    # unpatched 3.9 to 3.12 releases.
    resolver(monkeypatch, address)
    security.check_push_url("https://push.example.org/a", False)


def test_port_zero_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    resolver(monkeypatch, "93.184.216.34")
    with pytest.raises(ValueError, match="port 0"):
        security.check_push_url("https://push.example.org:0/a", True)


def test_unicode_error_and_empty_answer_are_refused(
        monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: Any, **kwargs: Any) -> Any:
        raise UnicodeError("label too long")
    monkeypatch.setattr(socket, "getaddrinfo", fail)
    with pytest.raises(ValueError, match="cannot be resolved"):
        security.check_push_url("https://push.example.org/a", True)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [])
    with pytest.raises(ValueError, match="cannot be resolved"):
        security.check_push_url("https://push.example.org/a", True)


def test_one_private_address_among_public_is_refused(
        monkeypatch: pytest.MonkeyPatch) -> None:
    resolver(monkeypatch, "93.184.216.34", "10.0.0.1")
    with pytest.raises(ValueError):
        security.check_push_url("https://push.example.org/a", False)


def test_unresolvable_host_is_refused(monkeypatch: pytest.MonkeyPatch
                                      ) -> None:
    def fail(*args: Any, **kwargs: Any) -> Any:
        raise socket.gaierror("no such host")
    monkeypatch.setattr(socket, "getaddrinfo", fail)
    with pytest.raises(ValueError):
        security.check_push_url("https://nowhere.invalid/a", True)


def test_ip_literal_and_port_are_resolved(monkeypatch: pytest.MonkeyPatch
                                          ) -> None:
    calls = resolver(monkeypatch, "127.0.0.1")
    with pytest.raises(ValueError):
        security.check_push_url("https://127.0.0.1:8443/a", False)
    assert calls == [("127.0.0.1", 8443)]


@pytest.mark.parametrize("error", [UnicodeError("label too long"),
                                   socket.gaierror("no such host")])
def test_resolver_errors_are_refused(monkeypatch: pytest.MonkeyPatch,
                                     error: Exception) -> None:
    def fail(*args: Any, **kwargs: Any) -> Any:
        raise error
    monkeypatch.setattr(socket, "getaddrinfo", fail)
    with pytest.raises(ValueError):
        security.check_push_url("https://%s.example.org/a" % ("a" * 64), True)


def test_overlong_label_with_real_resolver_is_refused() -> None:
    # The idna codec raises UnicodeError for a label above 63 characters,
    # before any lookup happens. UnicodeError is a ValueError, so this holds
    # with or without the handler in check_push_url (see the test above).
    with pytest.raises(ValueError):
        security.check_push_url("https://%s.example.org/a" % ("a" * 64), True)


def test_http_is_accepted_only_with_allow_http(
        monkeypatch: pytest.MonkeyPatch) -> None:
    resolver(monkeypatch, "127.0.0.1")
    security.check_push_url("http://127.0.0.1:8080/a", True, True)
    with pytest.raises(ValueError, match="https URL"):
        security.check_push_url("http://127.0.0.1:8080/a", True)
    with pytest.raises(ValueError, match="https URL"):
        security.check_push_url("ftp://127.0.0.1:8080/a", True, True)


@pytest.mark.parametrize("address, public", [
    ("93.184.216.34", True), ("127.0.0.1", False), ("::1", False),
    ("::ffff:10.0.0.1", False), ("fe80::1%en0", False),
    ("2606:4700::1111", True)])
def test_check_public_address(address: str, public: bool) -> None:
    if public:
        security.check_public_address(address)
    else:
        with pytest.raises(ValueError, match="not a public address"):
            security.check_public_address(address)
