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
Tests for the XML of WebDAV-Push.

"""

import base64
import calendar
from xml.etree import ElementTree as ET

import pytest

from radicale.push import xml as push_xml
from radicale.push.xml import (InvalidSubscription, NoSupportedTrigger,
                               build_push_message, parse_push_register,
                               supported_triggers_element, transports_element)

NS = "{https://bitfire.at/webdav-push}"
KEY = ("BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7V"
       "d8pZGH6SRpkNtoIAiw4")
AUTH = "BTBZMqHH6r4Tts7J_aSIgg"
SUBSCRIPTION = """<subscription><web-push-subscription>
  <push-resource>https://up.example.net/yohd4yai5Phiz1wi</push-resource>
  <content-encoding>aes128gcm</content-encoding>
  <subscription-public-key type="p256dh">%s</subscription-public-key>
  <auth-secret>%s</auth-secret>
</web-push-subscription></subscription>""" % (KEY, AUTH)
TRIGGER = """<trigger>
  <content-update><D:depth>infinity</D:depth></content-update>
  <property-update><D:depth>0</D:depth>
    <D:prop><D:displayname/><D:owner/></D:prop></property-update>
</trigger>"""
EXPIRES = "<expires>Wed, 20 Dec 2023 10:03:31 GMT</expires>"


def _register(subscription: str = SUBSCRIPTION, trigger: str = TRIGGER,
              expires: str = EXPIRES) -> ET.Element:
    return ET.fromstring(
        '<push-register xmlns="https://bitfire.at/webdav-push" '
        'xmlns:D="DAV:">%s%s%s</push-register>'
        % (subscription, trigger, expires))


def _trigger(inner: str) -> str:
    return "<trigger>%s</trigger>" % inner


def test_parse_full_request() -> None:
    request = parse_push_register(_register())
    assert request.push_resource == "https://up.example.net/yohd4yai5Phiz1wi"
    assert request.content_encoding == "aes128gcm"
    assert request.p256dh == KEY
    assert request.auth == AUTH
    assert request.content_depth == 1
    assert request.property_depth == 0
    assert request.property_names == ["{DAV:}displayname", "{DAV:}owner"]
    assert request.expires == calendar.timegm((2023, 12, 20, 10, 3, 31))


def test_wrong_root_invalid() -> None:
    root = ET.fromstring('<push-register xmlns="DAV:"/>')
    with pytest.raises(InvalidSubscription, match="push-register"):
        parse_push_register(root)


@pytest.mark.parametrize("subscription", [
    "", SUBSCRIPTION + SUBSCRIPTION, "<subscription/>"])
def test_missing_or_repeated_subscription_invalid(subscription: str) -> None:
    with pytest.raises(InvalidSubscription):
        parse_push_register(_register(subscription=subscription))


def test_missing_push_resource_invalid() -> None:
    subscription = SUBSCRIPTION.replace(
        "<push-resource>https://up.example.net/yohd4yai5Phiz1wi"
        "</push-resource>", "")
    with pytest.raises(InvalidSubscription, match="push-resource"):
        parse_push_register(_register(subscription=subscription))


def test_empty_push_resource_invalid() -> None:
    subscription = SUBSCRIPTION.replace(
        "https://up.example.net/yohd4yai5Phiz1wi", " ")
    with pytest.raises(InvalidSubscription, match="push-resource is empty"):
        parse_push_register(_register(subscription=subscription))


def test_push_resource_with_child_element_invalid() -> None:
    subscription = SUBSCRIPTION.replace(
        "https://up.example.net/yohd4yai5Phiz1wi",
        "https://up.example.net/<x/>evil")
    with pytest.raises(InvalidSubscription, match="child elements"):
        parse_push_register(_register(subscription=subscription))


@pytest.mark.parametrize("url", [
    "https://up.example.net/a b", "https://up.example.net/a\tb",
    "https://up.example.net/a&#10;b", "https://up.example.net/a\u202eb",
    "https://up.example.net/a\u200bb", "https://up.example.net/a\u00a0b",
    "https://up.example.net/a\x7fb"])
def test_push_resource_whitespace_or_control_invalid(url: str) -> None:
    subscription = SUBSCRIPTION.replace(
        "https://up.example.net/yohd4yai5Phiz1wi", url)
    with pytest.raises(InvalidSubscription,
                       match="whitespace or control characters"):
        parse_push_register(_register(subscription=subscription))


@pytest.mark.parametrize("name", [
    "content-encoding", "subscription-public-key", "auth-secret"])
def test_text_field_with_child_element_invalid(name: str) -> None:
    subscription = SUBSCRIPTION.replace("</%s>" % name,
                                        "<x/></%s>" % name)
    with pytest.raises(InvalidSubscription, match=name + " has child"):
        parse_push_register(_register(subscription=subscription))


def test_two_transports_invalid() -> None:
    inner = SUBSCRIPTION[len("<subscription>"):-len("</subscription>")]
    with pytest.raises(InvalidSubscription, match="exactly one"):
        parse_push_register(_register(
            subscription="<subscription>%s%s</subscription>"
            % (inner, inner)))


def test_other_transport_invalid() -> None:
    with pytest.raises(InvalidSubscription,
                       match="exactly one web-push-subscription"):
        parse_push_register(_register(
            subscription="<subscription><other-transport>%s"
            "</other-transport></subscription>"
            % SUBSCRIPTION[len("<subscription><web-push-subscription>"):
                           -len("</web-push-subscription></subscription>")]))


def test_unknown_content_encoding_invalid() -> None:
    subscription = SUBSCRIPTION.replace("aes128gcm", "aesgcm")
    with pytest.raises(InvalidSubscription, match="content-encoding"):
        parse_push_register(_register(subscription=subscription))


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


@pytest.mark.parametrize("bad, message", [
    ("not base64!", "not base64url"),  # regex
    (KEY[:-1] + "=", "not base64url"),  # regex
    (KEY.replace("-", "+", 1), "not base64url"),  # regex
    (KEY[:-2], "not base64url"),  # binascii: 1 mod 4 characters
    (KEY[:-4], "wrong length"),
    (KEY + "AAAA", "wrong length"),
    (_b64(bytes(65)), "not an uncompressed point"),
    (_b64(b"\x02" + bytes(64)), "not an uncompressed point")])
def test_bad_public_key_invalid(bad: str, message: str) -> None:
    subscription = SUBSCRIPTION.replace(KEY, bad)
    with pytest.raises(InvalidSubscription,
                       match="subscription-public-key.*" + message):
        parse_push_register(_register(subscription=subscription))


@pytest.mark.parametrize("bad, message", [
    ("", "is empty"), ("a+b/c", "not base64url"),
    (AUTH + "==", "not base64url"),
    (AUTH[:-1], "not base64url"),  # binascii
    (AUTH[:-4], "wrong length"), (AUTH + "AAAA", "wrong length")])
def test_bad_auth_secret_invalid(bad: str, message: str) -> None:
    subscription = SUBSCRIPTION.replace(AUTH, bad)
    with pytest.raises(InvalidSubscription, match="auth-secret.*" + message):
        parse_push_register(_register(subscription=subscription))


def test_non_canonical_key_and_auth_are_canonicalised() -> None:
    # The last character carries unused bits: "5" and "h" alias "4" and "g".
    subscription = SUBSCRIPTION.replace(KEY, KEY[:-1] + "5").replace(
        AUTH, AUTH[:-1] + "h")
    request = parse_push_register(_register(subscription=subscription))
    assert (request.p256dh, request.auth) == (KEY, AUTH)


def test_error_messages_do_not_contain_secrets() -> None:
    for secret, bad in ((AUTH, "a+b/c"), (KEY, "k+y/" + KEY[4:])):
        subscription = SUBSCRIPTION.replace(secret, bad)
        with pytest.raises(InvalidSubscription) as excinfo:
            parse_push_register(_register(subscription=subscription))
        assert bad not in str(excinfo.value)
    subscription = SUBSCRIPTION.replace(
        "https://up.example.net/yohd4yai5Phiz1wi",
        "https://up.example.net/a b")
    with pytest.raises(InvalidSubscription) as excinfo:
        parse_push_register(_register(subscription=subscription))
    assert "up.example.net" not in str(excinfo.value)


def test_missing_trigger_no_supported_trigger() -> None:
    with pytest.raises(NoSupportedTrigger):
        parse_push_register(_register(trigger=""))


def test_empty_trigger_no_supported_trigger() -> None:
    with pytest.raises(NoSupportedTrigger):
        parse_push_register(_register(trigger=_trigger("")))


def test_unknown_trigger_no_supported_trigger() -> None:
    with pytest.raises(NoSupportedTrigger):
        parse_push_register(_register(trigger=_trigger("<other-update/>")))


def test_two_triggers_invalid() -> None:
    with pytest.raises(InvalidSubscription, match="at most one trigger"):
        parse_push_register(_register(trigger=TRIGGER + TRIGGER))


@pytest.mark.parametrize("inner", [
    "<content-update/><content-update/>",
    "<property-update/><property-update/>"])
def test_repeated_trigger_kind_invalid(inner: str) -> None:
    with pytest.raises(InvalidSubscription, match="given twice"):
        parse_push_register(_register(trigger=_trigger(inner)))


@pytest.mark.parametrize("requested, expected", [
    ("infinity", 1), ("Infinity", 1), ("1", 1), ("0", 1)])
def test_content_depth(requested: str, expected: int) -> None:
    request = parse_push_register(_register(trigger=_trigger(
        "<content-update><D:depth>%s</D:depth></content-update>"
        % requested)))
    assert request.content_depth == expected
    assert request.property_depth is None


@pytest.mark.parametrize("requested", ["infinity", "1", "0"])
def test_property_depth_is_at_most_zero(requested: str) -> None:
    request = parse_push_register(_register(trigger=_trigger(
        "<property-update><D:depth>%s</D:depth></property-update>"
        % requested)))
    assert request.property_depth == 0
    assert request.content_depth is None


def test_infinity_depth_is_downgraded() -> None:
    request = parse_push_register(_register(trigger=_trigger(
        "<content-update><D:depth>infinity</D:depth></content-update>"
        "<property-update><D:depth>infinity</D:depth></property-update>")))
    assert (request.content_depth, request.property_depth) == (1, 0)


def test_missing_depth_gets_the_maximum() -> None:
    request = parse_push_register(_register(trigger=_trigger(
        "<content-update/><property-update/>")))
    assert (request.content_depth, request.property_depth) == (1, 0)


@pytest.mark.parametrize("depth", ["2", "-1", "", "deep", "01"])
def test_invalid_depth(depth: str) -> None:
    with pytest.raises(InvalidSubscription, match="depth"):
        parse_push_register(_register(trigger=_trigger(
            "<content-update><D:depth>%s</D:depth></content-update>"
            % depth)))


def test_two_depths_invalid() -> None:
    with pytest.raises(InvalidSubscription, match="at most one depth"):
        parse_push_register(_register(trigger=_trigger(
            "<content-update><D:depth>0</D:depth><D:depth>1</D:depth>"
            "</content-update>")))


def test_etag_in_property_list_ignored() -> None:
    request = parse_push_register(_register(trigger=_trigger(
        "<property-update><D:prop><D:getetag/><D:getlastmodified/>"
        "<D:sync-token/><D:displayname/></D:prop></property-update>")))
    assert request.property_names == ["{DAV:}displayname"]


def test_automatic_property_filter_is_case_sensitive() -> None:
    request = parse_push_register(_register(trigger=_trigger(
        "<property-update><D:prop><D:GetETag/></D:prop>"
        "</property-update>")))
    assert request.property_names == ["{DAV:}GetETag"]


def test_property_names_are_deduplicated_in_order() -> None:
    request = parse_push_register(_register(trigger=_trigger(
        "<property-update><D:prop><D:owner/><D:displayname/><D:owner/>"
        "<D:displayname/></D:prop><D:prop><D:owner/><D:resourcetype/>"
        "</D:prop></property-update>")))
    assert request.property_names == [
        "{DAV:}owner", "{DAV:}displayname", "{DAV:}resourcetype"]


AUTOMATIC = ("<D:prop><D:getetag/><D:getlastmodified/><D:sync-token/>"
             "</D:prop>")


def test_only_automatic_properties_drop_property_trigger() -> None:
    request = parse_push_register(_register(trigger=_trigger(
        "<content-update/><property-update>%s</property-update>"
        % AUTOMATIC)))
    assert request.property_depth is None
    assert request.property_names == []
    assert request.content_depth == 1


def test_only_automatic_properties_alone_no_supported_trigger() -> None:
    with pytest.raises(NoSupportedTrigger):
        parse_push_register(_register(trigger=_trigger(
            "<property-update>%s</property-update>" % AUTOMATIC)))


def test_automatic_list_next_to_empty_list_drops_trigger() -> None:
    with pytest.raises(NoSupportedTrigger):
        parse_push_register(_register(trigger=_trigger(
            "<property-update>%s<D:prop/></property-update>" % AUTOMATIC)))


@pytest.mark.parametrize("prop", ["", "<D:prop/>"])
def test_property_update_without_list_is_kept(prop: str) -> None:
    request = parse_push_register(_register(trigger=_trigger(
        "<property-update>%s</property-update>" % prop)))
    assert request.property_depth == 0
    assert request.property_names == []


def test_automatic_and_real_property_keeps_only_real() -> None:
    request = parse_push_register(_register(trigger=_trigger(
        "<property-update><D:prop><D:getetag/><D:owner/></D:prop>"
        "</property-update>")))
    assert request.property_depth == 0
    assert request.property_names == ["{DAV:}owner"]


def test_comments_in_property_list_skipped() -> None:
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True,
                                                insert_pis=True))
    parser.feed(
        '<push-register xmlns="https://bitfire.at/webdav-push" '
        'xmlns:D="DAV:">' + SUBSCRIPTION + _trigger(
            "<property-update><D:prop><!-- c --><?pi x?><D:owner/></D:prop>"
            "</property-update>") + "</push-register>")
    request = parse_push_register(parser.close())
    assert request.property_names == ["{DAV:}owner"]


def test_automatic_property_name_in_other_namespace_kept() -> None:
    request = parse_push_register(_register(trigger=_trigger(
        '<property-update><D:prop><X:getetag xmlns:X="urn:x"/></D:prop>'
        "</property-update>")))
    assert request.property_names == ["{urn:x}getetag"]


def test_property_names_ignored_for_content_trigger_only() -> None:
    request = parse_push_register(_register(trigger=_trigger(
        "<content-update><D:prop><D:displayname/></D:prop>"
        "</content-update>")))
    assert request.property_names == []


def test_no_expires_is_none() -> None:
    assert parse_push_register(_register(expires="")).expires is None


def test_expires_imf_fixdate_parsed() -> None:
    request = parse_push_register(_register(
        expires="<expires>Sun, 06 Nov 1994 08:49:37 GMT</expires>"))
    assert request.expires == 784111777.0


@pytest.mark.parametrize("year", [1900, 9999])
def test_expires_year_bounds_accepted(year: int) -> None:
    request = parse_push_register(_register(
        expires="<expires>Mon, 01 Jan %d 00:00:00 GMT</expires>" % year))
    assert request.expires == calendar.timegm((year, 1, 1, 0, 0, 0))


@pytest.mark.parametrize("text", [
    "tomorrow", "", "Wed, 99 Foo 2023 10:03:31 GMT", "12345",
    "Wed, 20 Dec 2023 10:03:31 EST", "20 Dec 2023 10:03:31 GMT",
    "Wed, 20 Dec 2023 10:03:31 +0500", "Wed, 20 Dec 2023 10:03:31",
    "Wednesday, 20-Dec-23 10:03:31 GMT", "Wed Dec 20 10:03:31 2023",
    "Wed, 20 Dec 2023 10:03:31 GMT junk",
    "Wed, 20 Dec 2023 \u0661\u0660:03:31 GMT",
    "Wed, 31 Feb 2023 10:03:31 GMT",
    "Xyz, 20 Dec 2023 10:03:31 GMT"] + [
    "Mon, 01 Jan %s 00:00:00 GMT" % year
    for year in ("0000", "0001", "0070", "0099", "1899")])
def test_expires_garbage_invalid(text: str) -> None:
    with pytest.raises(InvalidSubscription, match="expires"):
        parse_push_register(_register(
            expires="<expires>%s</expires>" % text))


def test_two_expires_invalid() -> None:
    with pytest.raises(InvalidSubscription, match="at most one expires"):
        parse_push_register(_register(expires=EXPIRES + EXPIRES))


def _message(data: bytes) -> ET.Element:
    return ET.fromstring(data)


def test_message_content_only_has_sync_token() -> None:
    root = _message(build_push_message("topic1", True, False, "sync/10"))
    assert root.tag == NS + "push-message"
    assert [c.tag for c in root] == [NS + "topic", NS + "content-update"]
    assert root.find(NS + "topic").text == "topic1"  # type: ignore[union-attr]
    token = root.find(NS + "content-update/{DAV:}sync-token")
    assert token is not None and token.text == "sync/10"
    assert root.find(NS + "property-update") is None


def test_message_without_sync_token_omits_it() -> None:
    root = _message(build_push_message("topic1", True, False, None))
    update = root.find(NS + "content-update")
    assert update is not None and len(update) == 0


def test_message_property_only_has_empty_property_update() -> None:
    root = _message(build_push_message("topic1", False, True, "ignored"))
    assert [c.tag for c in root] == [NS + "topic", NS + "property-update"]
    update = root.find(NS + "property-update")
    assert update is not None and len(update) == 0
    assert "sync-token" not in ET.tostring(root, encoding="unicode")


def test_message_both_updates() -> None:
    root = _message(build_push_message("t", True, True, "s"))
    assert [c.tag for c in root] == [
        NS + "topic", NS + "content-update", NS + "property-update"]


def test_message_is_utf8_with_declaration() -> None:
    data = build_push_message("tä", True, False, None)
    assert data.startswith(b"<?xml version='1.0' encoding='utf-8'?>")
    assert _message(data).find(NS + "topic").text == "tä"  # type: ignore


def test_message_without_updates_is_refused() -> None:
    with pytest.raises(ValueError, match="needs a content or a property"):
        build_push_message("t", False, False, None)
    with pytest.raises(ValueError, match="needs a content or a property"):
        build_push_message("t", False, False, None)


def test_message_rotation_has_only_transports_property_update() -> None:
    root = _message(build_push_message(None, False, False, None, True))
    assert [c.tag for c in root] == [NS + "property-update"]
    prop = root.find(NS + "property-update/{DAV:}prop")
    assert prop is not None
    assert [c.tag for c in prop] == [NS + "transports"]
    assert len(prop[0]) == 0


def test_message_without_topic_refused_unless_rotating() -> None:
    with pytest.raises(ValueError, match="no topic"):
        build_push_message(None, True, False, "tok")


def test_message_has_no_topic_when_rotating() -> None:
    root = _message(build_push_message("topic1", True, True, "s", True))
    assert root.find(NS + "topic") is None
    assert root.find(NS + "content-update") is None
    assert b"topic1" not in build_push_message("topic1", True, True, "s", True)


def test_transports_element() -> None:
    transports = transports_element("PUBKEY")
    assert transports.tag == NS + "transports"
    assert [c.tag for c in transports] == [NS + "web-push"]
    key = transports.find(NS + "web-push/" + NS + "vapid-public-key")
    assert key is not None
    assert key.text == "PUBKEY"
    assert key.attrib == {"type": "p256ecdsa"}


def _triggers(kind: str) -> dict:
    return {t.tag: t.find("{DAV:}depth").text  # type: ignore[union-attr]
            for t in supported_triggers_element(kind)}


def test_supported_triggers_collection() -> None:
    assert _triggers("collection") == {
        NS + "content-update": "1", NS + "property-update": "0"}


def test_supported_triggers_principal_has_only_property_update() -> None:
    assert _triggers("principal") == {NS + "property-update": "0"}


def test_supported_triggers_unknown_kind() -> None:
    with pytest.raises(ValueError, match="unknown kind"):
        supported_triggers_element("item")


def test_supported_triggers_match_parser_limits() -> None:
    # The advertised maximum is what the parser downgrades to.
    request = parse_push_register(_register())
    advertised = _triggers("collection")
    assert advertised[NS + "content-update"] == str(request.content_depth)
    assert advertised[NS + "property-update"] == str(request.property_depth)
    assert push_xml.MAX_CONTENT_DEPTH == request.content_depth
