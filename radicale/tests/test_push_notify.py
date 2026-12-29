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
Tests that the write paths send WebDAV-Push messages.

"""

import contextlib
import logging
import os
import re
import shutil
import socket
import threading
from typing import Any, Dict, FrozenSet, Iterator, List, Optional, Tuple

import pytest

from radicale.push import MAX_DONT_NOTIFY_IDS as push_cap_value
from radicale.push import store as push_store
from radicale.tests import BaseTest
from radicale.tests.helpers import get_file_content, skip_without_hard_links
from radicale.tests.test_push_register import CAL, register_xml
from radicale.tests.test_schedule_outbox import (BOB, JEFF, _organizer_event,
                                                 _reply)

OTHER_URL = "https://push.example.org/other"
CONTENT = ("<P:trigger><P:content-update><D:depth>%d</D:depth>"
           "</P:content-update></P:trigger>")
PROPERTY = ("<P:trigger><P:property-update><D:prop><D:displayname/></D:prop>"
            "</P:property-update></P:trigger>")
BOTH = ("<P:trigger><P:content-update><D:depth>1</D:depth></P:content-update>"
        "<P:property-update><D:prop><D:displayname/></D:prop>"
        "</P:property-update></P:trigger>")
PROPPATCH_BODY = """\
<propertyupdate xmlns="DAV:"><set><prop><displayname>x</displayname>
</prop></set></propertyupdate>"""


class TestPushNotify(BaseTest):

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
        def getaddrinfo(host: str, port: Any, *args: Any, **kwargs: Any
                        ) -> List[Any]:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                     ("93.184.216.34", port))]
        monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)

    def _configure(self, **extra: Any) -> None:
        path = os.path.join(self.colpath, "htpasswd")
        with open(path, "w") as f:
            f.write("user:pw\nother:pw\n")
        config: Dict[str, Any] = {
            "auth": {"type": "htpasswd", "htpasswd_filename": path,
                     "htpasswd_encryption": "plain"},
            "push": {"enabled": "true", "merge_delay": "0"},
            "rights": {"type": "authenticated"}}
        config.update(extra)
        self.configure(config)
        self.sent: List[Tuple[push_store.Subscription, bytes]] = []

        def send(sub: push_store.Subscription, payload: bytes,
                 headers: Dict[str, str]) -> int:
            self.sent.append((sub, payload))
            return 201
        self.application._push._send = send
        self.mkcalendar(CAL)
        self.mkcalendar("/other/cal/", login="other:pw")

    def _register(self, url: str = "https://push.example.org/endpoint",
                  path: str = CAL, login: str = "user:pw",
                  trigger: str = BOTH) -> str:
        _, headers, _ = self.request(
            "POST", path, register_xml(url, trigger=trigger), check=201,
            login=login)
        return headers["Location"]

    def _flush(self) -> List[Tuple[str, str]]:
        """The messages sent so far, as (push resource, payload)."""
        push = self.application._push
        assert push.worker is not None and push.worker.wait_idle(5)
        return [(s.push_resource, p.decode()) for s, p in self.sent]

    def test_put_notifies_content_with_sync_token(self) -> None:
        self._configure()
        self._register()
        event = get_file_content("event1.ics")
        self.put(CAL + "event1.ics", event)
        (url, payload), = self._flush()
        assert url == "https://push.example.org/endpoint"
        assert "content-update" in payload
        assert "property-update" not in payload
        token = self.application._push.token_for("user/cal")
        assert token and token in payload

    def test_sync_token_matches_sync_collection_report(self) -> None:
        self._configure()
        self._register()
        self.put(CAL + "event1.ics", get_file_content("event1.ics"))
        (_, payload), = self._flush()
        found = re.search(r"sync-token>([^<]+)<", payload)
        assert found
        _, _, answer = self.request(
            "REPORT", CAL,
            "<sync-collection xmlns='DAV:'><sync-token/>"
            "<sync-level>1</sync-level><prop><getetag/></prop>"
            "</sync-collection>", check=207)
        assert found.group(1) in answer

    def test_delete_item_notifies(self) -> None:
        self._configure()
        self.put(CAL + "event1.ics", get_file_content("event1.ics"))
        self._register()
        self.delete(CAL + "event1.ics")
        (_, payload), = self._flush()
        assert "content-update" in payload

    def test_proppatch_displayname_notifies_property(self) -> None:
        self._configure()
        self._register()
        self.proppatch(CAL, """\
<propertyupdate xmlns="DAV:"><set><prop><displayname>x</displayname>
</prop></set></propertyupdate>""")
        (_, payload), = self._flush()
        assert "property-update" in payload
        assert "content-update" not in payload

    def test_mkcalendar_notifies_home_set_content_and_no_token(self) -> None:
        self._configure()
        self._register(path="/user/")
        self.mkcalendar("/user/cal2/")
        (_, payload), = self._flush()
        assert "content-update" in payload
        assert "sync-token" not in payload
        assert self.application._push.token_for("user") is None

    def test_mkcol_notifies_home_set(self) -> None:
        self._configure()
        self._register(path="/user/")
        self.create_addressbook("/user/book/")
        (_, payload), = self._flush()
        assert "content-update" in payload

    def test_delete_collection_notifies_collection_and_parent(self) -> None:
        self._configure(rights={"type": "authenticated",
                                "permit_delete_collection": "True"})
        self._register(url="https://push.example.org/home", path="/user/")
        self._register(url="https://push.example.org/cal")
        self.delete(CAL)
        sent = self._flush()
        assert sorted(url for url, _ in sent) == [
            "https://push.example.org/cal", "https://push.example.org/home"]
        assert all("content-update" in payload for _, payload in sent)

    def test_move_item_notifies_both_collections(self) -> None:
        self._configure()
        self.mkcalendar("/user/cal2/")
        self.put(CAL + "event1.ics", get_file_content("event1.ics"))
        self._register(url="https://push.example.org/a")
        self._register(url="https://push.example.org/b", path="/user/cal2/")
        self.request("MOVE", CAL + "event1.ics", check=201,
                     HTTP_DESTINATION="http://127.0.0.1/user/cal2/e.ics")
        assert sorted(url for url, _ in self._flush()) == [
            "https://push.example.org/a", "https://push.example.org/b"]

    def test_move_inside_one_collection_notifies_it_once(
            self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._configure()
        self.put(CAL + "event1.ics", get_file_content("event1.ics"))
        self._register()
        calls: List[str] = []
        push = self.application._push
        original = push.notify

        def notify(path: str, *args: Any) -> Any:
            calls.append(path)
            return original(path, *args)
        monkeypatch.setattr(push, "notify", notify)
        self.request("MOVE", CAL + "event1.ics", check=201,
                     HTTP_DESTINATION="http://127.0.0.1/user/cal/e2.ics")
        assert len(calls) == 1
        assert len(self._flush()) == 1

    def test_move_collection_notifies_old_and_new_parent_and_collection(
            self) -> None:
        self._configure()
        self._register(url="https://push.example.org/old", path=CAL)
        self._register(url="https://push.example.org/oldparent",
                       path="/user/")
        self._register(url="https://push.example.org/newparent",
                       path="/other/", login="other:pw")
        self.request("MOVE", CAL, check=201,
                     HTTP_DESTINATION="http://127.0.0.1/other/moved/")
        sent = self._flush()
        assert sorted(url for url, _ in sent) == [
            "https://push.example.org/newparent",
            "https://push.example.org/old",
            "https://push.example.org/oldparent"]
        assert all("content-update" in payload for _, payload in sent)

    def test_put_whole_collection_notifies(self) -> None:
        self._configure()
        self._register()
        self.request("PUT", CAL, get_file_content("event1.ics"),
                     check=201, content_type="text/calendar")
        (_, payload), = self._flush()
        assert "content-update" in payload

    def test_put_new_collection_notifies_parent_but_overwrite_does_not(
            self) -> None:
        self._configure(rights={"type": "authenticated",
                                "permit_overwrite_collection": "True"})
        self._register(path="/user/")
        self.request("PUT", "/user/new/", get_file_content("event1.ics"),
                     check=201, content_type="text/calendar")
        assert len(self._flush()) == 1
        self.request("PUT", "/user/new/", get_file_content("event1.ics"),
                     check=201, content_type="text/calendar")
        assert len(self._flush()) == 1

    def test_failed_put_sends_nothing(self) -> None:
        self._configure()
        self._register()
        self.put(CAL + "event1.ics", "not a calendar", check=400)
        assert self._flush() == []

    def test_schedule_outbox_reply_notifies_the_organizers_calendar(
            self) -> None:
        self._configure(hook={
            "itip_outbox": "True",
            "itip_owner_map": '{"user": "%s", "other": "%s"}' % (JEFF, BOB)})
        self.put(CAL + "event1.ics", _organizer_event())
        self._register()

        def reply(partstat: str, **kwargs: Any) -> None:
            self.request("POST", "/.outbox/other/",
                         _reply([(BOB, partstat)]), check=204,
                         login="other:pw", content_type="text/calendar",
                         **kwargs)

        reply("ACCEPTED")
        (_, payload), = self._flush()
        token = self.application._push.token_for("user/cal")
        assert token and token in payload
        reply("ACCEPTED")  # nothing changes
        assert len(self._flush()) == 1
        reply("DECLINED", HTTP_PUSH_DONT_NOTIFY="*")
        assert len(self._flush()) == 1

    def _quiet(self) -> None:
        for path in (CAL, "/user/"):
            self._register(url="https://push.example.org" + path, path=path)
        self.sent.clear()

    def test_rejected_mkcol_sends_nothing(self) -> None:
        self._configure()
        self._quiet()
        assert self.create_addressbook(CAL, check=None) != 201
        assert self._flush() == []

    def test_rejected_mkcalendar_sends_nothing(self) -> None:
        self._configure()
        self._quiet()
        status, _ = self.mkcalendar(CAL, check=None)
        assert status != 201
        assert self._flush() == []

    def test_rejected_delete_sends_nothing(self) -> None:
        self._configure()
        self.put(CAL + "event1.ics", get_file_content("event1.ics"))
        self._quiet()
        self.request("DELETE", CAL + "missing.ics", check=404)
        self.request("DELETE", CAL + "event1.ics", check=412,
                     http_if_match='"nope"')
        assert self._flush() == []

    def test_rejected_move_sends_nothing(self) -> None:
        self._configure()
        self.put(CAL + "event1.ics", get_file_content("event1.ics"))
        self.put(CAL + "event2.ics", get_file_content("event2.ics"))
        self._quiet()
        self.request("MOVE", CAL + "missing.ics", check=404,
                     HTTP_DESTINATION="http://127.0.0.1/user/cal/x.ics")
        self.request("MOVE", CAL + "event1.ics", check=412,
                     HTTP_DESTINATION="http://127.0.0.1/user/cal/event2.ics")
        status, _, _ = self.request(
            "MOVE", CAL, HTTP_DESTINATION="http://127.0.0.1/user/")
        assert status >= 400
        assert self._flush() == []

    def test_rejected_proppatch_sends_nothing(self) -> None:
        self._configure()
        self._quiet()
        status, _, _ = self.request(
            "PROPPATCH", "/user/missing/", """\
<propertyupdate xmlns="DAV:"><set><prop><displayname>x</displayname>
</prop></set></propertyupdate>""")
        assert status == 404
        assert self._flush() == []

    BAD_HEADER = "http://[abc, http://[abc/.push/x, //[, <http://[::1>"

    def test_malformed_push_dont_notify_never_fails_a_request(self) -> None:
        self._configure()
        assert self.application._push.parse_dont_notify(
            self.BAD_HEADER, "user") == (False, frozenset())
        self.put(CAL + "event1.ics", get_file_content("event1.ics"),
                 HTTP_PUSH_DONT_NOTIFY=self.BAD_HEADER)
        self.mkcalendar("/user/c2/", HTTP_PUSH_DONT_NOTIFY=self.BAD_HEADER)
        self.create_addressbook(
            "/user/ab/", HTTP_PUSH_DONT_NOTIFY=self.BAD_HEADER)
        self.proppatch(CAL, """\
<propertyupdate xmlns="DAV:"><set><prop><displayname>x</displayname>
</prop></set></propertyupdate>""", HTTP_PUSH_DONT_NOTIFY=self.BAD_HEADER)
        self.request("MOVE", CAL + "event1.ics", check=201,
                     HTTP_DESTINATION="http://127.0.0.1/user/c2/e.ics",
                     HTTP_PUSH_DONT_NOTIFY=self.BAD_HEADER)
        self.delete(CAL + "event1.ics", check=404,
                    HTTP_PUSH_DONT_NOTIFY=self.BAD_HEADER)
        self.delete("/user/c2/e.ics",
                    HTTP_PUSH_DONT_NOTIFY=self.BAD_HEADER)

    def test_unexpected_parse_error_is_logged_and_ignored(
            self, caplog: pytest.LogCaptureFixture) -> None:
        self._configure()

        def broken(value: Any, user: str) -> Any:
            raise RuntimeError("boom")
        self.application._push.parse_dont_notify = broken  # type: ignore
        with caplog.at_level(logging.ERROR, logger="radicale"):
            self.put(CAL + "event1.ics", get_file_content("event1.ics"),
                     HTTP_PUSH_DONT_NOTIFY="*")
        assert "cannot read Push-Dont-Notify" in caplog.text

    def test_rejected_proppatch_me_card_sends_nothing(self) -> None:
        self._configure()
        self._quiet()
        body = """\
<D:propertyupdate xmlns:D="DAV:" xmlns:CS="http://calendarserver.org/ns/">
<D:set><D:prop><CS:me-card><D:href>%s</D:href></CS:me-card></D:prop></D:set>
</D:propertyupdate>"""
        status, _, _ = self.request(
            "PROPPATCH", "/user/", body % "/user/nothere/card.vcf")
        assert status == 403
        status, _, _ = self.request("PROPPATCH", "/user/", body % " ")
        assert status == 400
        assert self._flush() == []

    def test_create_collection_error_sends_nothing(self) -> None:
        self._configure()
        self._quiet()

        def boom(*args: Any, **kwargs: Any) -> Any:
            raise ValueError("bad")
        self.application._storage.create_collection = boom  # type: ignore
        assert self.create_addressbook("/user/ab/", check=None) == 400
        status, _ = self.mkcalendar("/user/new/", check=None)
        assert status == 400
        status, _, _ = self.request(
            "PUT", "/user/whole/", get_file_content("event1.ics"),
            content_type="text/calendar")
        assert status == 400
        assert self._flush() == []

    def test_put_rejected_after_checks_sends_nothing(
            self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._configure()
        self.put(CAL + "event1.ics", get_file_content("event1.ics"))
        self._quiet()
        # The same UID under another name.
        self.put(CAL + "other.ics", get_file_content("event1.ics"),
                 check=409)
        assert self._flush() == []
        from radicale.storage import multifilesystem

        def boom(*args: Any, **kwargs: Any) -> Any:
            raise ValueError("bad")
        monkeypatch.setattr(multifilesystem.Collection, "upload", boom)
        self.put(CAL + "e.ics", get_file_content("event1.ics").replace(
            "UID:event1", "UID:event9"), check=400)
        assert self._flush() == []

    def test_move_item_uid_conflict_sends_nothing(self) -> None:
        self._configure()
        self.mkcalendar("/user/cal2/")
        self.put(CAL + "event1.ics", get_file_content("event1.ics"))
        self.put("/user/cal2/e.ics", get_file_content("event1.ics"))
        self._quiet()
        self._register(url="https://push.example.org/cal2",
                       path="/user/cal2/")
        self.sent.clear()
        self.request("MOVE", CAL + "event1.ics", check=409,
                     HTTP_DESTINATION="http://127.0.0.1/user/cal2/f.ics")
        assert self._flush() == []

    def test_move_collection_onto_existing_collection_sends_nothing(
            self) -> None:
        self._configure()
        self._quiet()
        self.request("MOVE", CAL, check=412,
                     HTTP_DESTINATION="http://127.0.0.1/other/cal/")
        assert self._flush() == []

    # Per write path: setup before registering, the request, and the
    # registrations (calendar "cal", home set "home") that must hear of it.
    def _setup_put(self) -> None:
        pass

    def _setup_item(self) -> None:
        self.put(CAL + "event1.ics", get_file_content("event1.ics"))

    def _do_put(self, **headers: Any) -> None:
        self.put(CAL + "event1.ics", get_file_content("event1.ics"),
                 check=None, **headers)

    def _do_delete(self, **headers: Any) -> None:
        self.delete(CAL + "event1.ics", check=None, **headers)

    def _do_mkcol(self, **headers: Any) -> None:
        self.create_addressbook("/user/ab/", check=None, **headers)

    def _do_mkcalendar(self, **headers: Any) -> None:
        self.mkcalendar("/user/c2/", check=None, **headers)

    def _do_move(self, **headers: Any) -> None:
        self.request("MOVE", CAL + "event1.ics",
                     HTTP_DESTINATION="http://127.0.0.1/user/cal/e2.ics",
                     **headers)

    def _do_proppatch(self, **headers: Any) -> None:
        self.proppatch(CAL, PROPPATCH_BODY, **headers)

    def _do_put_new_collection(self, **headers: Any) -> None:
        self.request("PUT", "/user/new/", get_file_content("event1.ics"),
                     check=201, content_type="text/calendar", **headers)

    def _do_put_overwrite_collection(self, **headers: Any) -> None:
        self.request("PUT", CAL, get_file_content("event1.ics"), check=201,
                     content_type="text/calendar", **headers)

    def _do_move_collection(self, **headers: Any) -> None:
        self.request("MOVE", CAL, check=201,
                     HTTP_DESTINATION="http://127.0.0.1/user/renamed/",
                     **headers)

    def _do_delete_collection(self, **headers: Any) -> None:
        self.delete(CAL, **headers)

    WRITES = [("put", "_setup_put", ("cal",)),
              ("delete", "_setup_item", ("cal",)),
              ("mkcol", "_setup_put", ("home",)),
              ("mkcalendar", "_setup_put", ("home",)),
              ("move", "_setup_item", ("cal",)),
              ("proppatch", "_setup_put", ("cal",)),
              ("put_new_collection", "_setup_put", ("home",)),
              ("put_overwrite_collection", "_setup_put", ("cal",)),
              ("move_collection", "_setup_put", ("cal", "home")),
              ("delete_collection", "_setup_put", ("cal", "home"))]

    def _write_with_header(self, op: str, setup: str, header: str,
                           mine: bool) -> Dict[str, str]:
        """Do ``op`` with two registrations each on the calendar and home."""
        self._configure(rights={"type": "authenticated",
                                "permit_delete_collection": "True",
                                "permit_overwrite_collection": "True"})
        getattr(self, setup)()
        urls = {}
        for name in ("a", "b"):
            for where, path in (("cal", CAL), ("home", "/user/")):
                url = "https://push.example.org/%s-%s" % (name, where)
                urls[url] = self._register(url=url, path=path)
        listed = ", ".join(location for url, location in urls.items()
                           if "/a-" in url)
        getattr(self, "_do_" + op)(
            HTTP_PUSH_DONT_NOTIFY=listed if header == "list" else "*")
        return urls

    @pytest.mark.parametrize("op, setup, where", WRITES)
    def test_push_dont_notify_star_on_every_write_path(
            self, op: str, setup: str, where: Tuple[str, ...]) -> None:
        self._write_with_header(op, setup, "*", False)
        assert self._flush() == []

    @pytest.mark.parametrize("op, setup, where", WRITES)
    def test_push_dont_notify_lists_urls_on_every_write_path(
            self, op: str, setup: str, where: Tuple[str, ...]) -> None:
        self._write_with_header(op, setup, "list", True)
        assert sorted(u for u, _ in self._flush()) == sorted(
            "https://push.example.org/b-" + w for w in where)

    def test_token_and_rights_check_take_the_read_lock_on_the_worker(
            self, monkeypatch: pytest.MonkeyPatch) -> None:
        from radicale.storage import multifilesystem
        self._configure()
        self._register()
        events: List[str] = []
        outside: List[str] = []
        state = threading.local()
        push = self.application._push
        storage = self.application._storage
        real_lock = storage.acquire_lock

        def on_worker() -> bool:
            return threading.current_thread().name == "radicale-push"

        @contextlib.contextmanager
        def lock(mode: str, *args: Any, **kwargs: Any) -> Iterator[None]:
            with real_lock(mode, *args, **kwargs):
                state.held = on_worker()
                if state.held:
                    events.append("lock-" + mode)
                try:
                    yield
                finally:
                    state.held = False

        def guard(name: str, real: Any) -> Any:
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                if on_worker():
                    if not getattr(state, "held", False):
                        outside.append(name)
                    events.append(name)
                return real(*args, **kwargs)
            return wrapper
        storage.acquire_lock = lock  # type: ignore
        rights = push._rights
        rights.authorization = guard(  # type: ignore
            "authorization", rights.authorization)
        storage.discover = guard(  # type: ignore
            "discover", storage.discover)
        for name in ("sync", "get_meta"):
            monkeypatch.setattr(
                multifilesystem.Collection, name,
                guard(name, getattr(multifilesystem.Collection, name)))
        self.put(CAL + "event1.ics", get_file_content("event1.ics"))
        assert len(self._flush()) == 1
        assert outside == []
        assert events[0] == "lock-r" and "lock-r" in events[1:]
        assert {"authorization", "discover", "get_meta", "sync"} <= set(events)

    def test_a_worker_run_does_not_recreate_a_removed_storage_folder(
            self) -> None:
        self._configure()
        self._register()
        push = self.application._push
        assert push.worker is not None
        shutil.rmtree(self.colpath)
        push.worker.enqueue("user/cal", "content")
        assert push.worker.wait_idle(5)
        assert not os.path.exists(self.colpath)
        os.makedirs(self.colpath)  # for the teardown

    def test_worker_run_without_subscriptions_takes_no_lock(self) -> None:
        self._configure()
        self.put(CAL + "event1.ics", get_file_content("event1.ics"))
        assert self._flush() == []
        folder = os.path.join(self.colpath, ".Radicale.push")
        assert ".Radicale.lock" not in os.listdir(folder)
        assert "subscriptions.json" not in os.listdir(folder)

    def test_base_teardown_stops_every_application(self) -> None:
        test = BaseTest()
        test.setup_method()
        try:
            htpasswd = os.path.join(test.colpath, "htpasswd")
            with open(htpasswd, "w") as f:
                f.write("user:pw\n")
            options = {"auth": {"type": "htpasswd",
                                "htpasswd_filename": htpasswd,
                                "htpasswd_encryption": "plain"},
                       "push": {"enabled": "true"},
                       "rights": {"type": "authenticated"}}
            test.configure(options)
            first = test.application
            test.mkcalendar("/user/cal/", login="user:pw")
            test.configure(options)
            second = test.application
            assert first is not second
            test.mkcalendar("/user/cal2/", login="user:pw")
            for application in (first, second):
                worker = application._push.worker
                assert worker is not None and worker._thread is not None
                assert worker._thread.is_alive()
        finally:
            test.teardown_method()
        for application in (first, second):
            worker = application._push.worker
            assert worker is not None and worker._thread is not None
            assert not worker._thread.is_alive()
        assert not os.path.exists(test.colpath)

    def test_revoked_subscriber_of_a_vanished_collection_gets_nothing(
            self) -> None:
        self._configure(rights={"type": "authenticated",
                                "permit_delete_collection": "True"})
        self._register()
        rights = self.application._push._rights
        authorization = rights.authorization

        def revoked(user: str, groups: Any, path: str) -> str:
            if threading.current_thread().name == "radicale-push":
                return ""
            return authorization(user, groups, path)
        rights.authorization = revoked  # type: ignore
        self.delete(CAL)
        assert self._flush() == []

    def test_property_only_registration_gets_only_property_messages(
            self) -> None:
        self._configure()
        self._register(trigger=PROPERTY)
        self.put(CAL + "event1.ics", get_file_content("event1.ics"))
        assert self._flush() == []
        self.proppatch(CAL, PROPPATCH_BODY)
        (_, payload), = self._flush()
        assert "property-update" in payload
        assert "content-update" not in payload

    def test_header_is_read_before_the_storage_lock(self) -> None:
        self._configure()
        self._setup_item()
        events: List[str] = []
        push = self.application._push
        storage = self.application._storage
        real_parse = push.parse_dont_notify
        real_lock = storage.acquire_lock

        def parse(value: Any, user: str) -> Any:
            events.append("parse")
            return real_parse(value, user)

        def lock(mode: str, *args: Any, **kwargs: Any) -> Any:
            if mode == "w":
                events.append("lock")
            return real_lock(mode, *args, **kwargs)
        push.parse_dont_notify = parse  # type: ignore
        storage.acquire_lock = lock  # type: ignore
        for op in ("put", "mkcol", "mkcalendar", "proppatch", "move",
                   "delete"):
            events.clear()
            getattr(self, "_do_" + op)()
            assert events[:2] == ["parse", "lock"], op

    def test_rejected_by_preconditions_and_missing_parents(self) -> None:
        self._configure()
        self.put(CAL + "event1.ics", get_file_content("event1.ics"))
        self._quiet()
        data = get_file_content("event1.ics")
        self.put(CAL + "event1.ics", data, check=412, http_if_match='"x"')
        self.put(CAL + "event1.ics", data, check=412,
                 HTTP_IF_NONE_MATCH="*")
        self.put("/user/nodir/e.ics", data, check=409)
        assert self.create_addressbook("/user/a/b/", check=None) >= 400
        status, _ = self.mkcalendar("/user/a/b/", check=None)
        assert status >= 400
        self.request("MOVE", CAL + "event1.ics", check=409,
                     HTTP_DESTINATION="http://127.0.0.1/user/nodir/e.ics")
        status, _, _ = self.request("PROPPATCH", CAL + "event1.ics",
                                    PROPPATCH_BODY)
        assert status == 403
        assert self._flush() == []

    def test_push_dont_notify_star_suppresses(self) -> None:
        self._configure()
        self._register()
        self.put(CAL + "event1.ics", get_file_content("event1.ics"),
                 HTTP_PUSH_DONT_NOTIFY="*")
        assert self._flush() == []

    def test_push_dont_notify_lists_registration_url(self) -> None:
        self._configure()
        mine = self._register(url="https://push.example.org/mine")
        self._register(url="https://push.example.org/also")
        self.put(CAL + "event1.ics", get_file_content("event1.ics"),
                 HTTP_PUSH_DONT_NOTIFY="<%s>" % mine)
        assert [u for u, _ in self._flush()] == [
            "https://push.example.org/also"]

    def test_push_dont_notify_other_users_url_ignored(self) -> None:
        self._configure()
        theirs = self._register(url=OTHER_URL, login="other:pw")
        self._register()
        self.put(CAL + "event1.ics", get_file_content("event1.ics"),
                 HTTP_PUSH_DONT_NOTIFY=theirs)
        assert sorted(u for u, _ in self._flush()) == [
            "https://push.example.org/endpoint", OTHER_URL]

    def test_rights_revoked_after_registration_no_message(self) -> None:
        self._configure()
        self._register()
        rights = self.application._push._rights
        authorization = rights.authorization

        def revoked(user: str, groups: Any, path: str) -> str:
            if threading.current_thread().name == "radicale-push":
                return ""
            return authorization(user, groups, path)
        rights.authorization = revoked  # type: ignore
        self.put(CAL + "event1.ics", get_file_content("event1.ics"))
        assert self._flush() == []

    def test_may_read_uses_the_subscribers_own_user_and_groups(self) -> None:
        self._configure()
        self._register(path="/other/", login="other:pw")
        seen: List[Tuple[str, FrozenSet[str], str]] = []

        def authorization(user: str, groups: Any, path: str) -> str:
            seen.append((user, frozenset(groups), path))
            return "rR"
        push = self.application._push
        push._rights.authorization = authorization  # type: ignore
        assert push.store is not None
        sub, = push.store.for_path("other")
        sub.groups = ["g1"]
        assert push.may_read(sub)
        assert seen[0] == ("other", frozenset(["g1"]), "/other/")
        assert {user for user, _, _ in seen} == {"other"}

    def test_may_read_needs_r_on_the_calendar_itself(self) -> None:
        self._configure()
        self._register()
        rights = self.application._push._rights
        authorization = rights.authorization

        def lost_r(user: str, groups: Any, path: str) -> str:
            if (threading.current_thread().name == "radicale-push" and
                    path == CAL):
                return "R"  # not "r"; the parent keeps everything
            return authorization(user, groups, path)
        rights.authorization = lost_r  # type: ignore
        self.put(CAL + "event1.ics", get_file_content("event1.ics"))
        assert self._flush() == []

    def test_registered_triggers_are_honoured(self) -> None:
        self._configure()
        self._register(url="https://push.example.org/content",
                       trigger=CONTENT % 1)
        self._register(url="https://push.example.org/property",
                       trigger=PROPERTY)
        # Depth 0 is not supported and is registered as depth 1.
        self._register(url="https://push.example.org/depth0",
                       trigger=CONTENT % 0)
        self.put(CAL + "event1.ics", get_file_content("event1.ics"))
        assert sorted((u, "content-update" in p)
                      for u, p in self._flush()) == [
            ("https://push.example.org/content", True),
            ("https://push.example.org/depth0", True)]
        self.sent.clear()
        self.proppatch(CAL, PROPPATCH_BODY)
        sent = self._flush()
        assert [(u, "property-update" in p, "content-update" in p)
                for u, p in sent] == [
            ("https://push.example.org/property", True, False)]

    def test_works_with_hook_type_none(self) -> None:
        self._configure(hook={"type": "none"})
        assert not self.application._hook.enabled
        self._register()
        self.put(CAL + "event1.ics", get_file_content("event1.ics"))
        assert len(self._flush()) == 1

    def test_notify_error_does_not_fail_put(
            self, caplog: pytest.LogCaptureFixture) -> None:
        self._configure()
        push = self.application._push
        assert push.worker is not None

        def enqueue(*args: Any, **kwargs: Any) -> None:
            raise RuntimeError("boom")
        push.worker.enqueue = enqueue  # type: ignore
        with caplog.at_level(logging.ERROR, logger="radicale"):
            self.put(CAL + "event1.ics", get_file_content("event1.ics"),
                     check=201)
        assert "[push] cannot notify subscribers of" in caplog.text

    def test_notify_is_a_noop_when_push_is_off(self) -> None:
        self._configure(push={"enabled": "false"})
        push = self.application._push
        assert push.worker is None
        assert not push.enabled and push.store is None
        push.notify("user/cal", "content")
        assert push.parse_dont_notify("*", "user") == (False, frozenset())
        self.put(CAL + "event1.ics", get_file_content("event1.ics"),
                 HTTP_PUSH_DONT_NOTIFY="*")

    def test_token_for_none_on_error_and_for_unknown_path(self) -> None:
        self._configure()
        push = self.application._push
        assert push.token_for("user/cal")
        assert push.token_for("user/missing") is None
        push._storage.discover = (  # type: ignore
            lambda *a, **k: (_ for _ in ()).throw(OSError("x")))
        assert push.token_for("user/cal") is None

    def test_notify_passes_the_stripped_path(self) -> None:
        self._configure()
        push = self.application._push
        assert push.worker is not None
        calls: List[Any] = []
        push.worker.enqueue = (  # type: ignore
            lambda *args: calls.append(args))
        push.notify("/user/cal/", "content", ("x",), False)
        assert calls == [("user/cal", "content", ("x",), False)]

    def _push_with_sub(self) -> Any:
        self._configure()
        push = self.application._push
        assert push.store is not None
        sub, _ = push.store.upsert(push_store.Subscription(
            id="", user="user", groups=[], path="user/cal",
            push_resource="https://push.example.org/p",
            content_encoding="aes128gcm", p256dh="p", auth="a",
            content_depth=1, property_depth=None, property_names=[],
            expires=1e12, last_success=None, first_failure=None,
            created=0))
        return push, sub

    def test_parse_dont_notify_reads_the_store_once(self) -> None:
        push, sub = self._push_with_sub()
        calls: List[Any] = []
        real = push.store.get_many

        def get_many(ids: Any) -> Any:
            calls.append(list(ids))
            return real(ids)
        push.store.get_many = get_many
        value = ", ".join(["/.push/%s" % sub.id] * 100 + ["/.push/x"])
        assert push.parse_dont_notify(value, "user") == (
            False, frozenset([sub.id]))
        assert calls == [[sub.id, "x"]]

    def test_parse_dont_notify_ignores_ids_beyond_the_cap(self) -> None:
        push, sub = self._push_with_sub()
        cap = push_cap_value
        value = ", ".join(["/.push/x%d" % i for i in range(cap)] +
                          ["/.push/" + sub.id])
        assert push.parse_dont_notify(value, "user") == (False, frozenset())
        value = ", ".join(["/.push/x%d" % i for i in range(cap - 1)] +
                          ["/.push/" + sub.id])
        assert push.parse_dont_notify(value, "user") == (
            False, frozenset([sub.id]))

    def test_parse_dont_notify_store_error(
            self, caplog: pytest.LogCaptureFixture) -> None:
        push, sub = self._push_with_sub()

        def broken(ids: Any) -> Any:
            raise OSError("boom")
        push.store.get_many = broken
        with caplog.at_level(logging.ERROR, logger="radicale"):
            assert push.parse_dont_notify("/.push/" + sub.id, "user") == (
                False, frozenset())
        assert "cannot read the push registrations" in caplog.text
        self.put(CAL + "event1.ics", get_file_content("event1.ics"),
                 HTTP_PUSH_DONT_NOTIFY="/.push/" + sub.id)

    def test_parse_dont_notify_rejects_an_extra_path_segment(self) -> None:
        push, sub = self._push_with_sub()
        calls: List[Any] = []

        def get_many(ids: Any) -> Any:
            calls.append(ids)
            return {}
        push.store.get_many = get_many
        assert push.parse_dont_notify(
            "/.push/%s/x" % sub.id, "user") == (False, frozenset())
        assert calls == []

    @pytest.mark.parametrize("value, skip_all, ids", [
        (None, False, []),
        ("ID", False, []),
        ("", False, []),
        ("*", True, []),
        (" * ", True, []),
        ('"*"', False, []),
        ("*, /.push/ID", False, []),
        ("/.push/ID, *", False, []),
        ("/.push/ID?x=1", False, ["ID"]),
        ("/.push/ID#f", False, ["ID"]),
        ("http://[abc, http://[abc/.push/x, //[, <http://[::1>", False, []),
        ("garbage, <>, /.push/, /.push/nope, ,", False, []),
        ("</.push/ID>", False, ["ID"]),
        ('"https://host/.push/ID"', False, ["ID"]),
        ('"https://host/.push/ID", "/pre/.push/other"', False, ["ID"]),
        ('"/.push/ID"', False, ["ID"]),
        ("/pre/.push/ID, https://host/.push/ID/x", False, ["ID"]),
        ("https://host/pre/.push/ID", False, ["ID"]),
    ])
    def test_parse_dont_notify(self, value: Optional[str], skip_all: bool,
                               ids: List[str]) -> None:
        self._configure()
        push = self.application._push
        assert push.store is not None
        sub, _ = push.store.upsert(push_store.Subscription(
            id="", user="user", groups=[], path="user/cal",
            push_resource="https://push.example.org/p",
            content_encoding="aes128gcm", p256dh="p", auth="a",
            content_depth=1, property_depth=None, property_names=[],
            expires=1e12, last_success=None, first_failure=None,
            created=0))
        if value is not None:
            value = value.replace("ID", sub.id)
        assert push.parse_dont_notify(value, "user") == (
            skip_all, frozenset(i.replace("ID", sub.id) for i in ids))
        assert push.parse_dont_notify(value, "other") == (
            skip_all, frozenset())
