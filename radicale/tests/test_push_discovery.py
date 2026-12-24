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
Tests for the advertising of WebDAV-Push and its PROPFIND properties.

"""

import json
import logging
import os
from typing import Any, Dict, List, Optional
from xml.etree import ElementTree as ET

import pytest

from radicale import push
from radicale.app.base import Access
from radicale.push import vapid
from radicale.push import xml as push_xml
from radicale.tests import BaseTest
from radicale.tests.helpers import get_file_content, skip_without_hard_links

NS = "https://bitfire.at/webdav-push"
PROP = """<?xml version="1.0"?>
<propfind xmlns="DAV:" xmlns:P="%s"><prop>
  <P:transports/><P:topic/><P:supported-triggers/>
</prop></propfind>""" % NS
CAL = "/user/cal/"


class TestPushDiscovery(BaseTest):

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

    def _auth(self) -> None:
        # A real login type, so that owner_only really checks the user.
        path = os.path.join(self.colpath, "htpasswd")
        with open(path, "w") as f:
            f.write("user:pw\na:pw\nreader:pw\nwriter:pw\nfbuser:pw\n"
                    "both:pw\ngrouped:pw\nupper:pw\n")
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": path,
                                 "htpasswd_encryption": "plain"}})

    def _configure(self, **extra: Any) -> None:
        self._auth()
        self.configure({"push": {"enabled": "true"},
                        "rights": {"type": "authenticated"}, **extra})

    def _dav(self, path: str, **kwargs: Any) -> List[str]:
        """The tokens of the DAV header."""
        _, headers, _ = self.request("OPTIONS", path, check=200, **kwargs)
        return headers["DAV"].split(", ")

    def _props(self, path: str, **kwargs: Any) -> Any:
        return self.propfind(path, PROP, **kwargs)[1][path]

    def _topic(self, path: str) -> str:
        # Independent of the application: a new instance reads the key file.
        return vapid.VapidKeys(self._key_file()).topic_for(path)

    def _key_file(self) -> str:
        return os.path.join(self.colpath, ".Radicale.push", vapid.KEY_FILE)

    def test_options_advertises_webdav_push_to_reader(self) -> None:
        self._configure()
        assert "webdav-push" in self._dav("/user/")

    def test_options_not_advertised_when_disabled(self) -> None:
        self._auth()
        self.configure({"push": {"enabled": "false"},
                        "rights": {"type": "authenticated"}})
        assert "webdav-push" not in self._dav("/user/")

    def test_options_not_advertised_to_anonymous(self) -> None:
        # Without authentication every path is readable by everyone.
        self.configure({"auth": {"type": "none"},
                        "push": {"enabled": "true"},
                        "rights": {"type": "authenticated"}})
        assert "webdav-push" not in self._dav("/user/", login="")

    def test_options_not_advertised_without_read_access(self) -> None:
        self._configure(rights={"type": "owner_only"})
        assert "webdav-push" in self._dav("/user/")
        assert "webdav-push" not in self._dav("/other/")

    def test_propfind_returns_transports_topic_triggers_on_calendar(
            self) -> None:
        self._configure()
        self.mkcalendar(CAL)
        props = self._props(CAL)
        for name in ("transports", "topic", "supported-triggers"):
            assert props["{%s}%s" % (NS, name)][0] == 200
        topic = props["{%s}topic" % NS][1]
        assert topic.text == self._topic("user/cal")
        triggers = props["{%s}supported-triggers" % NS][1]
        assert [t.tag for t in triggers] == [
            "{%s}content-update" % NS, "{%s}property-update" % NS]
        assert [t.find("{DAV:}depth").text for t in triggers] == ["1", "0"]

    def test_propfind_principal_has_triggers(self) -> None:
        # The principal is the home set: content updates at depth 1 too.
        self._configure()
        self.mkcalendar(CAL)
        props = self._props("/user/")
        triggers = props["{%s}supported-triggers" % NS][1]
        assert [t.tag for t in triggers] == [
            "{%s}content-update" % NS, "{%s}property-update" % NS]
        assert [t.find("{DAV:}depth").text for t in triggers] == ["1", "0"]
        assert props["{%s}topic" % NS][1].text == self._topic("user")

    def test_propfind_plain_item_has_no_topic_404_propstat(self) -> None:
        self._configure()
        self.mkcalendar(CAL)
        self.put("/user/cal/event.ics", get_file_content("event1.ics"))
        props = self._props("/user/cal/event.ics")
        for name in ("transports", "topic", "supported-triggers"):
            assert props["{%s}%s" % (NS, name)][0] == 404

    def test_propfind_root_collection_has_no_topic(self) -> None:
        self._configure()
        props = self._props("/")
        for name in ("transports", "topic", "supported-triggers"):
            assert props["{%s}%s" % (NS, name)][0] == 404

    def test_propfind_disabled_returns_404(self) -> None:
        self._auth()
        self.configure({"push": {"enabled": "false"},
                        "rights": {"type": "authenticated"}})
        self.mkcalendar(CAL)
        props = self._props(CAL)
        for name in ("transports", "topic", "supported-triggers"):
            assert props["{%s}%s" % (NS, name)][0] == 404

    def test_propname_lists_push_properties_on_calendar_only(self) -> None:
        self._configure()
        self.mkcalendar(CAL)
        self.put("/user/cal/event.ics", get_file_content("event1.ics"))
        for path, expected in ((CAL, True), ("/user/cal/event.ics", False)):
            _, responses = self.propfind(
                path, '<propfind xmlns="DAV:"><propname/></propfind>')
            props = responses[path]
            assert isinstance(props, dict)
            for name in ("transports", "topic", "supported-triggers"):
                assert ("{%s}%s" % (NS, name) in props) is expected

    def test_topic_stable_across_requests(self) -> None:
        self._configure()
        self.mkcalendar(CAL)
        first = self._props(CAL)["{%s}topic" % NS][1].text
        self.put("/user/cal/event.ics", get_file_content("event1.ics"))
        assert self._props(CAL)["{%s}topic" % NS][1].text == first
        assert self._props("/user/")["{%s}topic" % NS][1].text != first

    def test_vapid_key_in_propfind_matches_key_file(self) -> None:
        self._configure()
        self.mkcalendar(CAL)
        transports = self._props(CAL)["{%s}transports" % NS][1]
        key: Optional[ET.Element] = transports.find(
            "{%s}web-push/{%s}vapid-public-key" % (NS, NS))
        assert key is not None and key.get("type") == "p256ecdsa"
        assert key.text == vapid.VapidKeys(self._key_file()).public_key_b64url

    def test_push_property_uses_p_prefix(self) -> None:
        self._configure()
        self.mkcalendar(CAL)
        _, _, answer = self.request("PROPFIND", CAL, PROP)
        assert "<P:topic>" in answer and "xmlns:P=" in answer
        ET.fromstring(answer)

    def test_propname_disabled_lists_no_push_properties(self) -> None:
        self._auth()
        self.configure({"push": {"enabled": "false"},
                        "rights": {"type": "authenticated"}})
        self.mkcalendar(CAL)
        _, responses = self.propfind(
            CAL, '<propfind xmlns="DAV:"><propname/></propfind>')
        props = responses[CAL]
        assert isinstance(props, dict)
        assert not [t for t in props if t.startswith("{%s}" % NS)]

    def test_propfind_allprop_has_no_push_properties(self) -> None:
        self._configure()
        self.mkcalendar(CAL)
        _, responses = self.propfind(
            CAL, '<propfind xmlns="DAV:"><allprop/></propfind>')
        props = responses[CAL]
        assert isinstance(props, dict) and "D:resourcetype" in props
        assert not [t for t in props if t.startswith("{%s}" % NS)]

    def test_propfind_anonymous_has_no_push_properties(self) -> None:
        self._configure()
        self.mkcalendar(CAL)
        self.configure({"auth": {"type": "none"}})
        assert "webdav-push" not in self._dav(CAL, login="")
        props = self._props(CAL, login="")
        for name in ("transports", "topic", "supported-triggers"):
            assert props["{%s}%s" % (NS, name)][0] == 404

    def test_propfind_addressbook(self) -> None:
        self._configure()
        self.create_addressbook("/user/book/")
        props = self._props("/user/book/")
        for name in ("transports", "topic", "supported-triggers"):
            assert props["{%s}%s" % (NS, name)][0] == 200
        assert props["{%s}topic" % NS][1].text == self._topic("user/book")

    def _rights_file(self) -> None:
        path = os.path.join(self.colpath, "rights")
        with open(path, "w") as f:
            f.write("""\
[owner]
user: .+
collection: {user}(/.*)?
permissions: RrWw
[reader]
user: reader
collection: a/cal
permissions: r
[writer]
user: writer
collection: a/cal
permissions: w
[freebusy]
user: fbuser
collection: a/cal
permissions: f
[readwriter]
user: both
collection: a/cal
permissions: rw
[grouped]
user:
groups: readers
collection: a/cal
permissions: r
[parent]
user: writer|both|upper
collection: a
permissions: R
[upper]
user: upper
collection: a/cal
permissions: Rw
""")
        self._auth()
        htgroup = os.path.join(self.colpath, "htgroup")
        with open(htgroup, "w") as f:
            f.write("readers:grouped\n")
        self.configure({"group": {"type": "htgroup",
                                  "htgroup_filename": htgroup},
                        "push": {"enabled": "true"},
                        "rights": {"type": "from_file", "file": path}})
        self.mkcalendar("/a/cal/", login="a:pw")

    def test_options_tracks_read_permission(self) -> None:
        self._rights_file()
        assert "webdav-push" in self._dav("/a/cal/", login="a:pw")
        assert "webdav-push" in self._dav("/a/cal/", login="reader:pw")
        # write only, and free-busy only
        assert "webdav-push" not in self._dav("/a/cal/", login="writer:pw")
        assert "webdav-push" not in self._dav("/a/cal/", login="fbuser:pw")

    def test_options_follows_group_read_permission(self) -> None:
        self._rights_file()
        assert "webdav-push" in self._dav("/a/cal/", login="grouped:pw")

    def test_propfind_depth_one_needs_read_per_child(self) -> None:
        self._rights_file()
        for login, expected in (("writer", 404), ("both", 200)):
            _, responses = self.propfind(
                "/a/", PROP, HTTP_DEPTH="1", login=login + ":pw")
            child = responses["/a/cal/"]
            assert isinstance(child, dict)
            assert child["{%s}topic" % NS][0] == expected, login
        _, responses = self.propfind(
            "/a/", PROP, HTTP_DEPTH="1", login="a:pw")
        owner_child = responses["/a/cal/"]
        assert isinstance(owner_child, dict)
        assert owner_child["{%s}topic" % NS][0] == 200

    def test_propfind_tagged_collection_needs_lowercase_r(self) -> None:
        # "R" on a calendar does not let the user read it (403), so no push
        # properties are listed for it at depth 1 either.
        self._rights_file()
        self.propfind("/a/cal/", PROP, login="upper:pw", check=403)
        _, responses = self.propfind(
            "/a/", PROP, HTTP_DEPTH="1", login="upper:pw")
        child = responses["/a/cal/"]
        assert isinstance(child, dict)
        assert child["{%s}topic" % NS][0] == 404

    def test_propfind_free_busy_only_has_no_push_properties(self) -> None:
        self._rights_file()
        assert "{%s}topic" % NS in self._props("/a/cal/", login="reader:pw")
        props = self._props("/a/cal/", login="fbuser:pw")
        for name in ("transports", "topic", "supported-triggers"):
            assert props["{%s}%s" % (NS, name)][0] == 404
        _, responses = self.propfind(
            "/a/cal/", '<propfind xmlns="DAV:"><propname/></propfind>',
            login="fbuser:pw")
        listed = responses["/a/cal/"]
        assert isinstance(listed, dict)
        assert "{%s}topic" % NS not in listed

    def test_propfind_token_share_has_no_push_properties(self) -> None:
        self._auth()
        db = os.path.join(self.colpath, "sharing.csv")
        self.configure({"push": {"enabled": "true"},
                        "rights": {"type": "authenticated"},
                        "sharing": {"type": "csv", "database_path": db,
                                    "collection_by_token": "True",
                                    "permit_create_token": "True"}})
        self.mkcalendar("/a/cal/", login="a:pw")
        _, _, answer = self.request(
            "POST", "/.sharing/v1/token/create",
            json.dumps({"PathMapped": "/a/cal/", "Permissions": "r",
                        "Enabled": True, "Hidden": False}),
            login="a:pw", content_type="application/json",
            accept="application/json", check=200)
        shared = json.loads(answer)["PathOrToken"]
        # the owner's own path still gets them
        assert self._props("/a/cal/", login="a:pw")[
            "{%s}topic" % NS][0] == 200
        props = self._props(shared, login="")
        for name in ("transports", "topic", "supported-triggers"):
            assert props["{%s}%s" % (NS, name)][0] == 404

    def _boom(self, *args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("boom")

    @pytest.mark.parametrize("target", [
        (Access, "check", None), (push.Push, "topic_for", "topic"),
        (push_xml, "transports_element", "transports"),
        (push_xml, "supported_triggers_element", "supported-triggers")])
    def test_failures_never_change_the_status(
            self, target: tuple, monkeypatch: pytest.MonkeyPatch,
            caplog: pytest.LogCaptureFixture) -> None:
        self._configure()
        self.mkcalendar(CAL)
        owner, name, prop = target
        monkeypatch.setattr(owner, name, self._boom)
        with caplog.at_level(logging.ERROR, logger="radicale"):
            if owner is Access:
                assert "webdav-push" not in self._dav(CAL)
                assert "Cannot decide on advertising" in caplog.text
                assert "RuntimeError: boom" in caplog.text
                return
            props: Any = self.propfind(CAL, PROP)[1][CAL]
        assert "Cannot build the push property" in caplog.text
        assert "RuntimeError: boom" in caplog.text
        assert props["{%s}%s" % (NS, prop)][0] == 404
        others = {"transports", "topic", "supported-triggers"} - {prop}
        assert all(props["{%s}%s" % (NS, n)][0] == 200 for n in others)

    def test_rights_failure_never_changes_options_status(
            self, monkeypatch: pytest.MonkeyPatch,
            caplog: pytest.LogCaptureFixture) -> None:
        self._configure()
        self.mkcalendar(CAL)
        monkeypatch.setattr(self.application._rights, "authorization",
                            self._boom)
        with caplog.at_level(logging.ERROR, logger="radicale"):
            assert "webdav-push" not in self._dav(CAL)
        assert "Cannot decide on advertising" in caplog.text
        assert "RuntimeError: boom" in caplog.text
