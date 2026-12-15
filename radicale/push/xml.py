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
The XML of WebDAV-Push: the push-register request, the push message and the
``transports`` and ``supported-triggers`` properties.

The functions read elements that the caller has already parsed with a safe
parser. Nothing here parses bytes or logs a subscription secret.

"""

import base64
import binascii
import calendar
import dataclasses
import re
import unicodedata
from email.utils import parsedate_to_datetime
from typing import List, Optional, Tuple
from xml.etree import ElementTree as ET

from radicale import xmlutils

NS = "https://bitfire.at/webdav-push"
ET.register_namespace("P", NS)  # only the serialization prefix

# What the server supports (draft section 2.1).
MAX_CONTENT_DEPTH = 1
MAX_PROPERTY_DEPTH = 0
# These change with every content update (draft section 3.1.2).
_AUTOMATIC_PROPERTIES = frozenset(("getetag", "getlastmodified",
                                   "sync-token"))
_B64URL = re.compile(r"[A-Za-z0-9_-]+")
_IMF_FIXDATE = re.compile(
    r"(Mon|Tue|Wed|Thu|Fri|Sat|Sun), [0-9]{2} "
    r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) "
    r"(?:19|[2-9][0-9])[0-9]{2} "
    r"[0-9]{2}:[0-9]{2}:[0-9]{2} GMT")


class InvalidSubscription(Exception):
    """The request carries no valid subscription (403 invalid-subscription)."""


class NoSupportedTrigger(Exception):
    """No trigger is left to register (403 no-supported-trigger)."""


@dataclasses.dataclass
class RegisterRequest:
    push_resource: str
    content_encoding: str
    p256dh: str
    auth: str
    content_depth: Optional[int]
    property_depth: Optional[int]
    property_names: List[str]  # [] means the server chooses the list
    expires: Optional[float]


def _tag(name: str) -> str:
    return "{%s}%s" % (NS, name)


def _only_child(parent: ET.Element, tag: str, what: str) -> ET.Element:
    found = parent.findall(tag)
    if len(found) != 1:
        raise InvalidSubscription("expected exactly one %s" % what)
    return found[0]


def _text(parent: ET.Element, name: str) -> str:
    element = _only_child(parent, _tag(name), name)
    if len(element):
        raise InvalidSubscription("%s has child elements" % name)
    text = (element.text or "").strip()
    if not text:
        raise InvalidSubscription("%s is empty" % name)
    return text


def _push_resource(web_push: ET.Element) -> str:
    element = _only_child(web_push, _tag("push-resource"), "push-resource")
    if len(element):
        raise InvalidSubscription("push-resource has child elements")
    value = (element.text or "").strip()
    if not value:
        raise InvalidSubscription("push-resource is empty")
    if any(unicodedata.category(c)[0] in "CZ" for c in value):
        raise InvalidSubscription(
            "push-resource has whitespace or control characters")
    return value


def _b64url(value: str, name: str, size: int) -> Tuple[str, bytes]:
    """Return the canonical unpadded form and the decoded bytes."""
    if not _B64URL.fullmatch(value):
        raise InvalidSubscription("%s is not base64url" % name)
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (binascii.Error, ValueError):
        raise InvalidSubscription("%s is not base64url" % name) from None
    if len(raw) != size:
        raise InvalidSubscription("%s has the wrong length" % name)
    # Re-encoded, so that trailing-bit aliases compare equal.
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("="), raw


def _depth(trigger: ET.Element, maximum: int) -> int:
    """The depth to register, which never exceeds ``maximum``.

    Draft section 3.1.1 says to fall back to "the lowest supported value" when
    the requested depth is not supported. The sensible reading, and the one
    used here, is the highest supported depth below the request, because a
    request for infinity that falls back to 0 would lose the members the
    client asked for. A trigger without a depth gets the maximum, as the
    server may choose what is useful.

    """
    elements = trigger.findall("{DAV:}depth")
    if not elements:
        return maximum
    if len(elements) > 1:
        raise InvalidSubscription("expected at most one depth")
    text = (elements[0].text or "").strip().lower()
    if text == "infinity":
        return maximum
    if text not in ("0", "1"):
        raise InvalidSubscription("invalid depth")
    return min(int(text), maximum)


def _property_names(trigger: ET.Element) -> Tuple[bool, List[str]]:
    """Whether a list was given, and its names without automatic ones."""
    listed = False
    names: List[str] = []
    for prop in trigger.findall("{DAV:}prop"):
        for child in prop:
            tag = child.tag
            if not isinstance(tag, str):  # a comment or a processing instr.
                continue
            listed = True
            namespace, _, local = tag[1:].partition("}")
            if namespace == "DAV:" and local in _AUTOMATIC_PROPERTIES:
                continue
            if tag not in names:
                names.append(tag)
    return listed, names


def _expires(root: ET.Element) -> Optional[float]:
    elements = root.findall(_tag("expires"))
    if not elements:
        return None
    if len(elements) > 1:
        raise InvalidSubscription("expected at most one expires")
    text = (elements[0].text or "").strip()
    # The format is checked, not that the weekday matches the date.
    if not _IMF_FIXDATE.fullmatch(text):
        raise InvalidSubscription("expires is not an IMF-fixdate")
    try:
        return float(calendar.timegm(
            parsedate_to_datetime(text).utctimetuple()))
    except (TypeError, ValueError, IndexError, OverflowError):
        raise InvalidSubscription("expires is not an IMF-fixdate") from None


def parse_push_register(root: ET.Element) -> RegisterRequest:
    """Read a ``push-register`` element.

    The depths are reduced to what the server supports: content 1 (a request
    for 0 is raised to 1), property 0. Only unknown trigger elements are
    ignored.

    A property-update without a ``D:prop`` list, or with an empty one, gives
    ``property_names == []``, which means "the server chooses the list". Any
    listed name makes the list explicit, so an empty ``D:prop`` next to a
    non-empty one changes nothing. Dropping the property trigger when every
    listed name is automatic (getetag, getlastmodified, sync-token) is our
    reading of draft sections 3.1.2 and 3.1.3, not something the draft
    requires. Property names that the server does not know are kept; the
    caller deals with them when it matches changes. A ``prop`` element that
    is not in the ``DAV:`` namespace is ignored.

    The caller applies what each kind of resource supports and raises
    ``NoSupportedTrigger`` when nothing is left. ``root`` must come from a
    parser that drops comments and processing instructions.

    """
    if root.tag != _tag("push-register"):
        raise InvalidSubscription("the root element is not push-register")
    subscription = _only_child(root, _tag("subscription"), "subscription")
    if len(subscription) != 1 or subscription[0].tag != _tag(
            "web-push-subscription"):
        raise InvalidSubscription(
            "expected exactly one web-push-subscription")
    web_push = subscription[0]
    push_resource = _push_resource(web_push)
    content_encoding = _text(web_push, "content-encoding")
    if content_encoding != "aes128gcm":
        raise InvalidSubscription("unsupported content-encoding")
    p256dh, point = _b64url(_text(web_push, "subscription-public-key"),
                            "subscription-public-key", 65)
    if point[0] != 4:  # 0x04 marks an uncompressed point
        raise InvalidSubscription(
            "subscription-public-key is not an uncompressed point")
    auth = _b64url(_text(web_push, "auth-secret"), "auth-secret", 16)[0]
    expires = _expires(root)

    triggers = root.findall(_tag("trigger"))
    if len(triggers) > 1:
        raise InvalidSubscription("expected at most one trigger")
    content_depth = property_depth = None
    property_names: List[str] = []
    if triggers:
        content = triggers[0].findall(_tag("content-update"))
        prop = triggers[0].findall(_tag("property-update"))
        if len(content) > 1 or len(prop) > 1:
            raise InvalidSubscription("a trigger is given twice")
        if content:
            # Depth 0 is not supported; draft 3.1.1 falls back to the lowest
            # supported value.
            content_depth = max(1, _depth(content[0], MAX_CONTENT_DEPTH))
        if prop:
            listed, property_names = _property_names(prop[0])
            if not listed or property_names:
                property_depth = _depth(prop[0], MAX_PROPERTY_DEPTH)
    if content_depth is None and property_depth is None:
        raise NoSupportedTrigger("no supported trigger requested")
    return RegisterRequest(push_resource, content_encoding, p256dh, auth,
                           content_depth, property_depth, property_names,
                           expires)


def transports_element(public_key_b64url: str) -> ET.Element:
    transports = ET.Element(_tag("transports"))
    web_push = ET.SubElement(transports, _tag("web-push"))
    key = ET.SubElement(web_push, _tag("vapid-public-key"),
                        {"type": "p256ecdsa"})
    key.text = public_key_b64url
    return transports


def supported_triggers_element(kind: str) -> ET.Element:
    """The ``supported-triggers`` of a ``"collection"`` or ``"principal"``.

    A collection reports content updates (depth 1) and property updates
    (depth 0). A principal has no members to report, so only property updates.

    """
    if kind not in ("collection", "principal"):
        raise ValueError("unknown kind %r" % kind)
    triggers = ET.Element(_tag("supported-triggers"))
    for name, depth in (("content-update", MAX_CONTENT_DEPTH),
                        ("property-update", MAX_PROPERTY_DEPTH)):
        if kind == "principal" and name == "content-update":
            continue
        trigger = ET.SubElement(triggers, _tag(name))
        ET.SubElement(trigger, xmlutils.make_clark("D:depth")).text = str(
            depth)
    return triggers


def build_push_message(topic: Optional[str], content: bool, property_: bool,
                       sync_token: Optional[str],
                       rotate_transports: bool = False) -> bytes:
    """Build a ``push-message``.

    A key rotation message has no topic, no content update and only a
    property update that names ``transports``; it ignores ``topic``,
    ``content``, ``property_`` and ``sync_token``. Topic and sync token are
    trusted server values and are not checked for control characters.

    """
    message = ET.Element(_tag("push-message"))
    if rotate_transports:
        update = ET.SubElement(message, _tag("property-update"))
        prop = ET.SubElement(update, xmlutils.make_clark("D:prop"))
        ET.SubElement(prop, _tag("transports"))
    else:
        if topic is None:
            raise ValueError("only a key rotation message has no topic")
        if not (content or property_):
            raise ValueError("a push message needs a content or a property "
                             "update")
        ET.SubElement(message, _tag("topic")).text = topic
        if content:
            update = ET.SubElement(message, _tag("content-update"))
            if sync_token is not None:
                ET.SubElement(update, xmlutils.make_clark(
                    "D:sync-token")).text = sync_token
        if property_:
            ET.SubElement(message, _tag("property-update"))
    return ET.tostring(message, encoding="utf-8", xml_declaration=True)
