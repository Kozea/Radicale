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
Tests for the registration and removal of WebDAV-Push subscriptions.

"""

import base64
import json
import logging
import os
import socket
import time
from email.utils import formatdate, parsedate_to_datetime
from typing import Any, Dict, List, Optional, Tuple
from xml.etree import ElementTree as ET

import pytest

from radicale import push
from radicale.push import store as push_store
from radicale.push import xml as push_xml
from radicale.tests import BaseTest
from radicale.tests.helpers import get_file_content, skip_without_hard_links

NS = "https://bitfire.at/webdav-push"
CAL = "/user/cal/"
URL = "https://push.example.org/endpoint"


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def register_xml(url: str = URL, expires: Optional[float] = None,
                 trigger: Optional[str] = None, extra: str = "",
                 auth: bytes = bytes(range(16))) -> str:
    if trigger is None:
        trigger = ("<P:trigger><P:content-update><D:depth>1</D:depth>"
                   "</P:content-update></P:trigger>")
    date = "" if expires is None else "<P:expires>%s</P:expires>" % (
        formatdate(expires, usegmt=True))
    return """<?xml version="1.0"?>
<P:push-register xmlns:D="DAV:" xmlns:P="%s"><P:subscription>
<P:web-push-subscription>
<P:push-resource>%s</P:push-resource>
<P:content-encoding>aes128gcm</P:content-encoding>
<P:subscription-public-key>%s</P:subscription-public-key>
<P:auth-secret>%s</P:auth-secret>
</P:web-push-subscription></P:subscription>%s%s%s</P:push-register>""" % (
        NS, url, _b64(b"\x04" + bytes(range(64))), _b64(auth),
        date, trigger, extra)


class TestPushRegister(BaseTest):

    def setup_method(self) -> None:
        pytest.importorskip("py_vapid")
        pytest.importorskip("pywebpush")
        skip_without_hard_links()  # before the folder that needs cleanup
        super().setup_method()

    def request_environ(self, method: str, path: str,
                        data: Optional[str] = None, **kwargs: Any
                        ) -> Dict[str, Any]:
        kwargs.setdefault("login", "user:pw")
        return super().request_environ(method, path, data, **kwargs)

    @pytest.fixture(autouse=True)
    def _resolver(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.addresses = ["93.184.216.34"]
        self.resolved: List[str] = []

        def getaddrinfo(host: str, port: Any, *args: Any, **kwargs: Any
                        ) -> List[Any]:
            self.resolved.append(host)
            if any(len(label) > 63 for label in host.split(".")):
                raise UnicodeError("label too long")  # as the idna codec
            if host not in ("push.example.org", "push.example.net"):
                if host.replace(".", "").isdigit():
                    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                             (host, port))]
                raise socket.gaierror("no such host")
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port))
                    for a in self.addresses]
        monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)

    def _configure(self, **push_options: str) -> None:
        path = os.path.join(self.colpath, "htpasswd")
        with open(path, "w") as f:
            f.write("user:pw\nother:pw\nreader:pw\n")
        htgroup = os.path.join(self.colpath, "htgroup")
        with open(htgroup, "w") as f:
            f.write("zeta:user\nalpha:user other\n")
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": path,
                                 "htpasswd_encryption": "plain"},
                        "group": {"type": "htgroup",
                                  "htgroup_filename": htgroup},
                        "push": {"enabled": "true", **push_options},
                        "rights": {"type": "authenticated"}})
        self.mkcalendar(CAL)

    def _subscriptions(self) -> List[Dict[str, Any]]:
        path = os.path.join(self.colpath, ".Radicale.push",
                            push_store.SUBSCRIPTIONS_FILE)
        if not os.path.exists(path):
            return []
        with open(path) as f:
            return json.load(f)

    def _register(self, data: str, path: str = CAL, check: int = 201,
                  **kwargs: Any) -> Tuple[int, Dict[str, str], str]:
        return self.request("POST", path, data, check=check, **kwargs)

    def _precondition(self, answer: str) -> str:
        root = ET.fromstring(answer)
        assert root.tag == "{DAV:}error"
        assert len(root) == 1 and root[0].tag.startswith("{%s}" % NS)
        return root[0].tag.split("}")[1]

    def _refused(self, data: str, name: str, **kwargs: Any) -> None:
        _, headers, answer = self._register(data, check=403, **kwargs)
        assert headers["Content-Type"] == "text/xml; charset=utf-8"
        assert self._precondition(answer) == name
        assert self._subscriptions() == []

    def test_register_201_with_location_and_expires(self) -> None:
        self._configure()
        now = time.time()
        _, headers, _ = self._register(register_xml())
        subs = self._subscriptions()
        assert len(subs) == 1
        assert headers["Location"] == "/.push/" + subs[0]["id"]
        assert headers["Expires"] == formatdate(subs[0]["expires"],
                                                usegmt=True)
        assert abs(subs[0]["expires"] - (now + push.DEFAULT_LIFETIME)) < 5

    def test_register_stores_the_subscription_fields(self) -> None:
        self._configure()
        now = time.time()
        names = ("<D:prop><D:displayname/><n xmlns='urn:x'/>"
                 "<D:getetag/></D:prop>")
        self._register(
            register_xml(auth=b"\x07" * 16, trigger=(
                "<P:trigger><P:content-update/><P:property-update>%s"
                "</P:property-update></P:trigger>" % names)),
            path="//user//cal/")
        sub = self._subscriptions()[0]
        assert sub["user"] == "user"
        assert abs(sub["created"] - now) < 5
        assert sub["groups"] == ["alpha", "zeta"]
        assert sub["path"] == "user/cal"
        assert sub["push_resource"] == URL
        assert sub["content_encoding"] == "aes128gcm"
        assert sub["p256dh"] == _b64(b"\x04" + bytes(range(64)))
        assert sub["auth"] == _b64(b"\x07" * 16)
        assert (sub["content_depth"], sub["property_depth"]) == (1, 0)
        assert sub["property_names"] == ["{DAV:}displayname", "{urn:x}n"]

    def test_register_stores_groups_sorted(self) -> None:
        self._configure()
        request = push_xml.parse_push_register(ET.fromstring(register_xml()))
        # A list in a fixed unsorted order, so that only sorted() orders it.
        self.application._push.register(
            "user", ["zeta", "alpha", "mid", "beta"], "user/cal", request, "")
        assert self._subscriptions()[0]["groups"] == [
            "alpha", "beta", "mid", "zeta"]

    def test_register_stores_only_the_requested_depths(self) -> None:
        self._configure()
        self._register(register_xml(trigger=(
            "<P:trigger><P:content-update/></P:trigger>")))
        sub = self._subscriptions()[0]
        assert (sub["content_depth"], sub["property_depth"]) == (1, None)
        self._register(register_xml(trigger=(
            "<P:trigger><P:property-update/></P:trigger>")), check=204)
        sub = self._subscriptions()[0]
        assert (sub["content_depth"], sub["property_depth"]) == (None, 0)

    def test_register_again_resets_the_delivery_state(self) -> None:
        self._configure()
        self._register(register_xml())
        sub_id = self._subscriptions()[0]["id"]
        store = self.application._push.store
        assert store is not None
        store.record_success(sub_id)
        store.record_failure(sub_id)
        sub = self._subscriptions()[0]
        assert sub["last_success"] is not None
        assert sub["first_failure"] is not None
        self._register(register_xml(), check=204)
        sub = self._subscriptions()[0]
        assert (sub["last_success"], sub["first_failure"]) == (None, None)

    def test_register_keeps_the_case_of_the_push_resource(self) -> None:
        self._configure()
        url = "https://push.example.org/EndPoint/AbC"
        self._register(register_xml(url))
        assert self._subscriptions()[0]["push_resource"] == url

    def test_register_property_names_boundary(self) -> None:
        self._configure()

        def trigger(count: int) -> str:
            names = "".join("<n%d xmlns='urn:x'/>" % i for i in range(count))
            return ("<P:trigger><P:property-update><D:prop>%s</D:prop>"
                    "</P:property-update></P:trigger>" % names)
        self._register(register_xml(trigger=trigger(push.MAX_PROPERTY_NAMES)))
        assert len(self._subscriptions()[0]["property_names"]) == (
            push.MAX_PROPERTY_NAMES)
        _, _, answer = self._register(
            register_xml(trigger=trigger(push.MAX_PROPERTY_NAMES + 1)),
            check=403)
        assert self._precondition(answer) == "invalid-subscription"

    def test_delete_other_push_like_paths_are_not_push(self) -> None:
        self._configure()
        location = self._location()
        # Not "/.push/<id>": the normal DELETE answers (no such collection).
        self.request("DELETE", location.replace("/.push/", "/.pushx/"),
                     check=404)
        self.request("DELETE", "/.push", check=404)
        # One character in place of the slash would still slice to the id.
        self.request("DELETE", "/.push_" + location.rsplit("/", 1)[1],
                     check=404)
        assert len(self._subscriptions()) == 1

    def test_register_with_base_prefix(self) -> None:
        self._configure()
        _, headers, _ = self._register(register_xml(),
                                       script_name="/radicale")
        sub_id = self._subscriptions()[0]["id"]
        assert headers["Location"] == "/radicale/.push/" + sub_id
        self.request("DELETE", "/.push/" + sub_id, check=204,
                     script_name="/radicale")
        assert self._subscriptions() == []

    def test_two_users_same_url_and_path_are_separate(self) -> None:
        self._configure()
        _, a, _ = self._register(register_xml())
        _, b, _ = self._register(register_xml(), login="other:pw")
        assert a["Location"] != b["Location"]
        assert sorted(s["user"] for s in self._subscriptions()) == [
            "other", "user"]
        self.request("DELETE", a["Location"], check=204)
        left = self._subscriptions()
        assert len(left) == 1 and left[0]["user"] == "other"
        self.request("DELETE", b["Location"], check=204, login="other:pw")
        assert self._subscriptions() == []

    def test_register_again_updates_and_returns_204_same_location(
            self) -> None:
        self._configure()
        _, first, _ = self._register(register_xml())
        _, second, _ = self._register(
            register_xml(trigger="<P:trigger><P:property-update/>"
                                 "</P:trigger>"), check=204)
        assert first["Location"] == second["Location"]
        assert "Expires" in second
        subs = self._subscriptions()
        assert len(subs) == 1 and subs[0]["property_depth"] == 0
        self._register(register_xml("https://push.example.net/x"))
        assert len(self._subscriptions()) == 2

    def _fill(self, count: int, **kwargs: Any) -> None:
        for i in range(count):
            self._register(register_xml("https://push.example.org/e%d" % i),
                           **kwargs)

    def test_register_limit_per_user_across_collections(self) -> None:
        self._configure()
        self._fill(push.MAX_REGISTRATIONS)
        self.resolved.clear()
        # Another collection of the same user, which has none yet.
        _, _, answer = self._register(
            register_xml("https://push.example.org/more"), path="/user/",
            check=403)
        assert self._precondition(answer) == "invalid-subscription"
        assert len(self._subscriptions()) == push.MAX_REGISTRATIONS
        assert self.resolved == []  # refused before the DNS lookup

    def test_register_limit_per_collection_across_users(self) -> None:
        self._configure()
        self._fill(push.MAX_REGISTRATIONS)
        self.request("MKCOL", "/other/", check=201)
        _, _, answer = self._register(
            register_xml("https://push.example.org/more"), login="other:pw",
            check=403)
        assert self._precondition(answer) == "invalid-subscription"
        assert len(self._subscriptions()) == push.MAX_REGISTRATIONS

    def test_register_again_works_at_the_limit(self) -> None:
        self._configure()
        self._fill(push.MAX_REGISTRATIONS)
        self._register(register_xml("https://push.example.org/e0"),
                       check=204)
        assert len(self._subscriptions()) == push.MAX_REGISTRATIONS

    def test_register_limit_ignores_expired_and_freed_slots(self) -> None:
        self._configure()
        self._fill(push.MAX_REGISTRATIONS)
        path = os.path.join(self.colpath, ".Radicale.push",
                            push_store.SUBSCRIPTIONS_FILE)
        subs = self._subscriptions()
        subs[0]["expires"] = time.time() - 1
        with open(path, "w") as f:
            json.dump(subs, f)
        self._register(register_xml("https://push.example.org/more"))

    def test_register_on_untagged_collection_403_push_not_available(
            self) -> None:
        self._configure()
        # The root is a readable collection that is no calendar, address
        # book or principal (Radicale has no nested plain collections).
        self.request("PROPFIND", "/", check=207)
        self._refused(register_xml(), "push-not-available", path="/")

    def test_register_requires_read_access_403_push_not_available(
            self) -> None:
        self._configure()
        self.configure({"rights": {"type": "owner_only"}})
        self._refused(register_xml(), "push-not-available", login="other:pw")

    def test_register_access_through_a_group_only(self) -> None:
        self._configure()
        rights = os.path.join(self.colpath, "rights")
        with open(rights, "w") as f:
            f.write("[root]\nuser: .+\ncollection:\npermissions: R\n"
                    "[own]\nuser: .+\ncollection: {user}(/.*)?\n"
                    "permissions: RrWw\n"
                    "[grp]\nuser:\ngroups: alpha\ncollection: user/cal\n"
                    "permissions: r\n")
        self.configure({"rights": {"type": "from_file", "file": rights}})
        # "other" is in the group alpha, "reader" is in no group.
        self._register(register_xml(), login="other:pw")
        sub = self._subscriptions()[0]
        assert (sub["user"], sub["groups"]) == ("other", ["alpha"])
        _, _, answer = self._register(
            register_xml("https://push.example.net/"), check=403,
            login="reader:pw")
        assert self._precondition(answer) == "push-not-available"
        assert len(self._subscriptions()) == 1

    def test_register_client_timeout_408(self,
                                         monkeypatch: pytest.MonkeyPatch
                                         ) -> None:
        self._configure()

        def timeout(*args: Any, **kwargs: Any) -> Any:
            raise socket.timeout()
        monkeypatch.setattr(self.application, "_read_xml_request_body",
                            timeout)
        self._register(register_xml(), check=408)

    def test_max_property_names_is_50(self) -> None:
        assert push.MAX_PROPERTY_NAMES == 50

    def test_register_write_only_403_push_not_available(self) -> None:
        self._configure()
        rights = os.path.join(self.colpath, "rights")
        with open(rights, "w") as f:
            f.write("[w]\nuser: .*\ncollection: .*\npermissions: w\n")
        self.configure({"rights": {"type": "from_file",
                                   "file": rights}})
        self._refused(register_xml(), "push-not-available")

    def test_register_missing_collection_403_nothing_stored(
            self) -> None:
        self._configure()
        self._refused(register_xml(), "push-not-available",
                      path="/user/missing/")

    def test_register_on_principal_and_plain_item(self) -> None:
        self._configure()
        self._register(register_xml(), path="/user/")
        self.put("/user/cal/event.ics", get_file_content("event1.ics"))
        self._register(register_xml(), path="/user/cal/event.ics", check=403)
        assert len(self._subscriptions()) == 1

    def test_register_without_credentials_401(self) -> None:
        # The user is "": the guard answers, not push-not-available (403).
        self._configure()
        self.request("POST", CAL, register_xml(), check=401, login="")
        assert self._subscriptions() == []

    def test_register_http_url_403_invalid_subscription(self) -> None:
        self._configure()
        self._refused(register_xml("http://push.example.org/x"),
                      "invalid-subscription")

    def test_register_loopback_403(self) -> None:
        self._configure()
        self._refused(register_xml("https://127.0.0.1/x"),
                      "invalid-subscription")
        # A mapped address is judged as the IPv4 address it carries.
        # shortcut: current Pythons refuse it by is_global alone too, so
        # this case does not pin the unwrap in check_push_url.
        self.addresses = ["::ffff:127.0.0.1"]
        self._refused(register_xml(), "invalid-subscription")

    def test_register_metadata_ip_403(self) -> None:
        self._configure()
        self._refused(register_xml("https://169.254.169.254/latest"),
                      "invalid-subscription")

    def test_register_overlong_host_label_403(self) -> None:
        self._configure()
        self._refused(register_xml("https://%s.example.org/x" % ("a" * 64)),
                      "invalid-subscription")

    def test_register_private_allowed_with_option(self) -> None:
        self._configure(allow_private_targets="true")
        self._register(register_xml("https://10.1.2.3/x"))
        assert len(self._subscriptions()) == 1

    def test_register_url_length_boundary(self) -> None:
        self._configure()
        self._register(register_xml("https://push.example.org/" + "a" * (
            2048 - len("https://push.example.org/"))))
        _, _, answer = self._register(register_xml(
            "https://push.example.org/" + "a" * (
                2049 - len("https://push.example.org/"))), check=403)
        assert self._precondition(answer) == "invalid-subscription"
        assert len(self._subscriptions()) == 1

    def test_register_overlong_url_and_many_properties_403(self) -> None:
        self._configure()
        self._refused(register_xml("https://push.example.org/" + "a" * 2048),
                      "invalid-subscription")
        names = "".join("<n%d xmlns='urn:x'/>" % i for i in range(51))
        self._refused(register_xml(trigger=(
            "<P:trigger><P:property-update><D:prop>%s</D:prop>"
            "</P:property-update></P:trigger>" % names)),
            "invalid-subscription")

    def test_register_invalid_subscription_403(self) -> None:
        self._configure()
        self._refused(register_xml().replace("aes128gcm", "aesgcm"),
                      "invalid-subscription")

    def test_register_bad_xml_400(self) -> None:
        self._configure()
        self._register("<P:push-register", check=400)
        assert self._subscriptions() == []

    def test_post_with_other_body_stays_405(self) -> None:
        self._configure()
        self.request("POST", CAL, "<a/>", check=405)
        self.request("POST", CAL, "", check=405)

    def test_no_supported_trigger_403(self) -> None:
        self._configure()
        self._refused(register_xml(
            trigger="<P:trigger><P:unknown/></P:trigger>"),
            "no-supported-trigger")

    def test_expires_capped_at_max_lifetime(self) -> None:
        self._configure(max_lifetime="345600")  # 4 days
        now = time.time()
        _, headers, _ = self._register(
            register_xml(expires=now + 20 * 86400))
        expires = parsedate_to_datetime(headers["Expires"]).timestamp()
        assert abs(expires - (now + 345600)) < 5

    def test_expires_below_max_is_kept_and_default_is_capped(self) -> None:
        self._configure(max_lifetime="345600")
        now = time.time()
        _, headers, _ = self._register(register_xml(expires=now + 4000))
        expires = parsedate_to_datetime(headers["Expires"]).timestamp()
        assert abs(expires - (now + 4000)) < 5
        _, headers, _ = self._register(
            register_xml("https://push.example.net/"))
        expires = parsedate_to_datetime(headers["Expires"]).timestamp()
        assert abs(expires - (now + 345600)) < 5

    def test_default_lifetime_is_30_days_not_max_lifetime(self) -> None:
        self._configure(max_lifetime=str(100 * 86400))
        now = time.time()
        _, headers, _ = self._register(register_xml())
        expires = parsedate_to_datetime(headers["Expires"]).timestamp()
        assert abs(expires - (now + 30 * 86400)) < 5

    def test_expires_in_past_uses_default(self) -> None:
        self._configure()
        now = time.time()
        _, headers, _ = self._register(register_xml(expires=now - 86400))
        expires = parsedate_to_datetime(headers["Expires"]).timestamp()
        assert abs(expires - (now + push.DEFAULT_LIFETIME)) < 5

    def _location(self, **kwargs: Any) -> str:
        _, headers, _ = self._register(register_xml(), **kwargs)
        return headers["Location"]

    def test_delete_own_204(self) -> None:
        self._configure()
        location = self._location()
        self.request("DELETE", location, check=204)
        assert self._subscriptions() == []
        self.request("DELETE", location, check=404)

    def test_delete_other_user_403(self) -> None:
        self._configure()
        location = self._location()
        self.request("DELETE", location, check=403, login="other:pw")
        assert len(self._subscriptions()) == 1

    def test_delete_unknown_404(self) -> None:
        self._configure()
        self.request("DELETE", "/.push/unknown", check=404)

    def test_delete_without_credentials_401(self) -> None:
        self._configure()
        location = self._location()
        self.request("DELETE", location, check=401, login="")
        assert len(self._subscriptions()) == 1

    def test_delete_unknown_without_credentials_401(self) -> None:
        # Without the guard an unknown id would give 404.
        self._configure()
        self.request("DELETE", "/.push/unknown", check=401, login="")

    def test_delete_with_trailing_slash_204(self) -> None:
        self._configure()
        self.request("DELETE", self._location() + "/", check=204)
        assert self._subscriptions() == []

    def test_delete_after_expiry_404(self) -> None:
        self._configure()
        location = self._location()
        path = os.path.join(self.colpath, ".Radicale.push",
                            push_store.SUBSCRIPTIONS_FILE)
        subs = self._subscriptions()
        subs[0]["expires"] = time.time() - 1
        with open(path, "w") as f:
            json.dump(subs, f)
        self.request("DELETE", location, check=404)
        assert self._subscriptions() == []

    def test_store_failure_register_403_push_not_available_delete_500(
            self, caplog: pytest.LogCaptureFixture) -> None:
        self._configure()
        location = self._location()
        # A subscriptions path that is a directory cannot be read.
        path = os.path.join(self.colpath, ".Radicale.push",
                            push_store.SUBSCRIPTIONS_FILE)
        os.unlink(path)
        os.mkdir(path)
        with caplog.at_level(logging.ERROR, logger="radicale"):
            _, _, answer = self._register(
                register_xml("https://push.example.net/x"), check=403)
            self.request("DELETE", location, check=500)
        assert self._precondition(answer) == "push-not-available"
        assert "Cannot store a push registration" in caplog.text
        assert "Cannot remove a push registration" in caplog.text

    def test_post_when_push_disabled_405(self) -> None:
        self._configure(enabled="false")
        self.request("POST", CAL, register_xml(), check=405)
        # DELETE is the normal DELETE: no collection, so 404 as before.
        self.request("DELETE", "/.push/x", check=404)
        assert self._subscriptions() == []
