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
The check of a push resource URL before it is stored or used (SSRF guard).

"""

import ipaddress
import socket
import urllib.parse

# These embed an IPv4 address, or are site-local; is_global does not refuse
# them on every Python version, so they are listed. On current Pythons
# 64:ff9b:1::/48 and 2002::/16 are redundant with is_global, so no test can
# pin those two entries; they stay for older patch levels.
_REFUSED = tuple(ipaddress.ip_network(n) for n in (
    "::/96",  # IPv4-compatible, deprecated
    "::ffff:0:0:0/96",  # SIIT, IPv4-translated
    "64:ff9b::/96", "64:ff9b:1::/48",  # NAT64
    "2002::/16",  # 6to4
    "fec0::/10"))  # site-local


def check_public_address(host: str) -> None:
    """Raise ``ValueError`` unless ``host`` is a public IP address."""
    # Defense in depth: drop an IPv6 scope id, and judge a mapped address as
    # the IPv4 address it carries, whatever the Python version does.
    address = ipaddress.ip_address(host.partition("%")[0])
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    if (address.is_multicast or not address.is_global or
            any(address in n for n in _REFUSED)):
        raise ValueError("the push resource host is not a public address")


def check_push_url(url: str, allow_private: bool,
                   allow_http: bool = False) -> None:
    """Raise ``ValueError`` unless ``url`` is a safe push target.

    The URL must be ``https`` with a host and without user information. The
    host is resolved and every address must be a public one (not loopback,
    link-local, private, unspecified, multicast or reserved) unless
    ``allow_private`` is set. A host that does not resolve is refused.
    ``allow_http`` accepts ``http`` too; it exists for tests only.

    shortcut: the addresses may change between this check and the send (DNS
    rebinding); the sender must check the peer address again when it
    connects. Numeric looking hosts (0177.0.0.1) are left to the platform
    resolver, the same one the sender uses.

    """
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
        host = parts.hostname
    except ValueError as e:
        raise ValueError("the push resource is not a valid URL") from e
    if parts.scheme != "https" and not (allow_http and
                                        parts.scheme == "http"):
        raise ValueError("the push resource must be an https URL")
    if parts.username is not None or parts.password is not None:
        raise ValueError("the push resource must not contain credentials")
    if port == 0:
        raise ValueError("the push resource has port 0")
    if not host:
        raise ValueError("the push resource has no host")
    try:
        infos = socket.getaddrinfo(host, port or 443, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as e:
        raise ValueError("the push resource host cannot be resolved") from e
    if not infos:
        raise ValueError("the push resource host cannot be resolved")
    if allow_private:
        return
    for info in infos:
        check_public_address(str(info[4][0]))
