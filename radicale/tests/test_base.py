# This file is part of Radicale - CalDAV and CardDAV server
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
Radicale tests with simple requests.

"""

import datetime
import errno
import gzip
import logging
import os
import plistlib
import posixpath
import re
import sys
import urllib
from typing import (Any, Callable, ClassVar, Dict, Iterable, List, Optional,
                    Tuple)

try:
    from compression import zstd
except ImportError:
    zstd = None

import defusedxml.ElementTree as DefusedET
import pytest
import vobject

import radicale
from radicale import pathutils, storage, utils, xmlutils
from radicale.item import get_etag
from radicale.tests import RESPONSES, BaseTest
from radicale.tests.helpers import busy_event_uid, get_file_content

_PARIS_ZONE = """\
BEGIN:VTIMEZONE
TZID:Europe/Paris
X-LIC-LOCATION:Europe/Paris
BEGIN:STANDARD
DTSTART:19701025T030000
TZOFFSETFROM:+0200
TZOFFSETTO:+0100
TZNAME:CET
RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU
END:STANDARD
BEGIN:DAYLIGHT
DTSTART:19700329T020000
TZOFFSETFROM:+0100
TZOFFSETTO:+0200
TZNAME:CEST
RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU
END:DAYLIGHT
END:VTIMEZONE
"""


def _utc(value: datetime.datetime) -> datetime.datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=datetime.timezone.utc)
    return value.astimezone(datetime.timezone.utc)


def _period_end(period: Tuple) -> datetime.datetime:
    start, end = period
    if isinstance(end, datetime.timedelta):
        return _utc(start + end)
    return _utc(end)


def _freebusy_periods(vfb: vobject.base.Component) -> List[Tuple[datetime.datetime, datetime.datetime, str]]:
    periods = []
    for fb in vfb.freebusy_list:
        fbtype = fb.params.get("FBTYPE", ["BUSY"])[0]
        periods.append((_utc(fb.value[0][0]), _period_end(fb.value[0]), fbtype))
    return periods


class TestBaseRequests(BaseTest):
    """Tests with simple requests."""

    # Allow skipping sync-token tests, when not fully supported by the backend
    full_sync_token_support: ClassVar[bool] = True

    def setup_method(self) -> None:
        BaseTest.setup_method(self)
        rights_file_path = os.path.join(self.colpath, "rights")
        with open(rights_file_path, "w") as f:
            f.write("""\
[permit delete collection]
user: .*
collection: test-permit-delete
permissions: RrWwD

[forbid delete collection]
user: .*
collection: test-forbid-delete
permissions: RrWwd

[permit overwrite collection]
user: .*
collection: test-permit-overwrite
permissions: RrWwO

[forbid overwrite collection]
user: .*
collection: test-forbid-overwrite
permissions: RrWwo

[allow all]
user: .*
collection: .*
permissions: RrWw""")
        self.configure({"rights": {"file": rights_file_path,
                                   "type": "from_file"},
                        "server": {"delay_on_error": 0},
                        "logging": {"request_header_on_debug": "True",
                                    "request_content_on_debug": "True",
                                    "response_header_on_debug": "True",
                                    "response_content_on_debug": "True"}})

    def test_root(self) -> None:
        """GET request at "/"."""
        for path in ["", "/", "//"]:
            _, headers, answer = self.request("GET", path, check=302)
            assert headers.get("Location") == "/.web"
            assert answer == "Redirected to /.web"

    def test_root_script_name(self) -> None:
        """GET request at "/" with SCRIPT_NAME."""
        for path in ["", "/", "//"]:
            _, headers, _ = self.request("GET", path, check=302,
                                         SCRIPT_NAME="/radicale")
            assert headers.get("Location") == "/radicale/.web"

    def test_root_broken_script_name(self) -> None:
        """GET request at "/" with SCRIPT_NAME ending with "/"."""
        for script_name, prefix in [
                ("/", ""), ("//", ""), ("/radicale/", "/radicale"),
                ("radicale", None), ("radicale//", None)]:
            _, headers, _ = self.request(
                "GET", "/", check=500 if prefix is None else 302,
                SCRIPT_NAME=script_name)
            assert (prefix is None or
                    headers.get("Location") == prefix + "/.web")

    def test_root_http_x_script_name(self) -> None:
        """GET request at "/" with HTTP_X_SCRIPT_NAME."""
        for path in ["", "/", "//"]:
            _, headers, _ = self.request("GET", path, check=302,
                                         HTTP_X_SCRIPT_NAME="/radicale")
            assert headers.get("Location") == "/radicale/.web"

    def test_root_broken_http_x_script_name(self) -> None:
        """GET request at "/" with HTTP_X_SCRIPT_NAME ending with "/"."""
        for script_name, prefix in [
                ("/", ""), ("//", ""), ("/radicale/", "/radicale"),
                ("radicale", None), ("radicale//", None)]:
            _, headers, _ = self.request(
                "GET", "/", check=400 if prefix is None else 302,
                HTTP_X_SCRIPT_NAME=script_name)
            assert (prefix is None or
                    headers.get("Location") == prefix + "/.web")

    def test_unsafe_script_name(self) -> None:
        """SCRIPT_NAME with "//", a backslash or a control character."""
        for script_name in [
                "//evil.example.com", "///evil.example.com",
                "//evil.example.com/", "/\\evil.example.com",
                "/\t/evil.example.com", "/\n/evil.example.com",
                "/radicale//evil.example.com", "/radicale\\evil.example.com",
                "/radicale\r", "/radicale\x00", "/radicale\x1f",
                "/radicale\x7f"]:
            for path in ["/", "/.web", "/.web//", "/.well-known/caldav",
                         "/.well-known/carddav"]:
                _, headers, _ = self.request(
                    "GET", path, check=500, SCRIPT_NAME=script_name)
                assert "Location" not in headers

    def test_unsafe_http_x_script_name(self) -> None:
        """HTTP_X_SCRIPT_NAME with "//", a backslash or a control character."""
        for script_name in [
                "//evil.example.com", "///evil.example.com",
                "//evil.example.com/", "/\\evil.example.com",
                "/\t/evil.example.com", "/\n/evil.example.com",
                "/radicale//evil.example.com", "/radicale\\evil.example.com",
                "/radicale\r", "/radicale\x00", "/radicale\x1f",
                "/radicale\x7f"]:
            for path in ["/", "/.web", "/.web//", "/.well-known/caldav",
                         "/.well-known/carddav"]:
                _, headers, _ = self.request(
                    "GET", path, check=400, HTTP_X_SCRIPT_NAME=script_name)
                assert "Location" not in headers

    def test_http_x_script_name_other_characters(self) -> None:
        """HTTP_X_SCRIPT_NAME with a space, percent-encoding, non-ASCII or two segments is kept."""
        for script_name in ["/a b", "/a%2f%2fb", "/caf\xe9", "/a/b"]:
            _, headers, _ = self.request("GET", "/", check=302,
                                         HTTP_X_SCRIPT_NAME=script_name)
            assert headers.get("Location") == script_name + "/.web"

    def test_sanitized_path(self) -> None:
        """GET request with unsanitized paths."""
        for path, sane_path in [
                ("//.web", "/.web"), ("//.web/", "/.web/"),
                ("/.web//", "/.web/"), ("/.web/a//b", "/.web/a/b")]:
            _, headers, _ = self.request("GET", path, check=301)
            assert headers.get("Location") == sane_path
            _, headers, _ = self.request("GET", path, check=301,
                                         SCRIPT_NAME="/radicale")
            assert headers.get("Location") == "/radicale%s" % sane_path
            _, headers, _ = self.request("GET", path, check=301,
                                         HTTP_X_SCRIPT_NAME="/radicale")
            assert headers.get("Location") == "/radicale%s" % sane_path

    def test_response_compression(self) -> None:
        """Responses are compressed according to Accept-Encoding."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        path = "/calendar.ics/event1.ics"
        self.put(path, event)
        _, _, expected = self.request("GET", path, check=200)
        assert "UID:event" in expected

        cases: List[Tuple[Optional[str], Optional[str]]] = [
            (None, None),
            ("", None),
            ("identity", None),
            ("deflate, br", None),
            ("gzip", "gzip"),
            ("deflate, gzip", "gzip"),
            ("gzip,deflate", "gzip")]
        if zstd is not None:
            cases.extend([
                ("zstd", "zstd"),
                ("gzip, zstd", "zstd"),
                ("zstd, gzip", "zstd"),
                ("deflate, gzip, br, zstd", "zstd")])
        for accept_encoding, expected_encoding in cases:
            kwargs = {}
            if accept_encoding is not None:
                kwargs["http_accept_encoding"] = accept_encoding
            _, headers, body = self.request_raw("GET", path, check=200,
                                                **kwargs)
            msg = "Accept-Encoding: %r" % accept_encoding
            assert headers.get("Content-Encoding") == expected_encoding, msg
            assert headers["Content-Length"] == str(len(body)), msg
            if expected_encoding == "gzip":
                body = gzip.decompress(body)
            elif expected_encoding == "zstd":
                body = zstd.decompress(body)
            assert body.decode() == expected, msg

    def test_add_event(self) -> None:
        """Add an event."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        path = "/calendar.ics/event1.ics"
        self.put(path, event)
        _, headers, answer = self.request("GET", path, check=200)
        assert "ETag" in headers
        assert headers["Content-Type"] == "text/calendar; charset=utf-8"
        assert "VEVENT" in answer
        assert "Event" in answer
        assert "UID:event" in answer

    def test_add_event_y2040(self) -> None:
        """Add an event with year 2040."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1_y2040.ics")
        path = "/calendar.ics/event1_y2040.ics"
        self.put(path, event)
        _, headers, answer = self.request("GET", path, check=200)
        assert "ETag" in headers
        assert headers["Content-Type"] == "text/calendar; charset=utf-8"
        assert "VEVENT" in answer
        assert "Event" in answer
        assert "UID:event" in answer

    @pytest.mark.skipif(not utils.vobject_has_no_AttributeError(), reason="vobject <= 0.9.9 has issues with event")
    def test_add_event_event8(self) -> None:
        """Add an event event8."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event8.ics")
        path = "/calendar.ics/event8"
        self.put(path, event)
        _, headers, answer = self.request("GET", path, check=200)
        assert "ETag" in headers
        assert headers["Content-Type"] == "text/calendar; charset=utf-8"
        assert "VEVENT" in answer
        assert "UID:event" in answer

    @pytest.mark.skipif(not utils.vobject_supports_period(), reason="vobject <= 0.9.9 does not support PERIOD")
    def test_add_event_with_rdate_period_start_duration_single(self) -> None:
        """Add an event with RDATE/PERIOD with start+duration."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_rdate_period_start_duration.ics")
        path = "/calendar.ics/event_rdate_period_start_duration.ics"
        self.put(path, event)
        _, headers, answer = self.request("GET", path, check=200)
        assert "RDATE;VALUE=PERIOD:20000102T000000Z/PT2H" in answer

    @pytest.mark.skipif(not utils.vobject_supports_period(), reason="vobject <= 0.9.9 does not support PERIOD")
    def test_add_event_with_rdate_period_start_duration_multi(self) -> None:
        """Add an event with RDATE/PERIOD with multiple start+duration."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_rdate_period_start_duration_multi.ics")
        path = "/calendar.ics/event_rdate_period_start_duration_multi.ics"
        self.put(path, event)
        _, headers, answer = self.request("GET", path, check=200)
        assert "RDATE;VALUE=PERIOD:20000102T000000Z/PT2H,20010102T000000Z/PT2H" in answer

    @pytest.mark.skipif(not utils.vobject_supports_period(), reason="vobject <= 0.9.9 does not support PERIOD")
    def test_add_event_with_rdate_period_start_stop_single(self) -> None:
        """Add an event with RDATE/PERIOD with start+stop."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_rdate_period_start_stop.ics")
        path = "/calendar.ics/event_rdate_period_start_stop.ics"
        self.put(path, event)
        _, headers, answer = self.request("GET", path, check=200)
        assert "RDATE;VALUE=PERIOD:20000102T000000Z/20000402T000000Z" in answer

    @pytest.mark.skipif(not utils.vobject_supports_period(), reason="vobject <= 0.9.9 does not support PERIOD")
    def test_add_event_with_rdate_period_start_stop_multi(self) -> None:
        """Add an event with RDATE/PERIOD with multiple start+stop."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_rdate_period_start_stop_multi.ics")
        path = "/calendar.ics/event_rdate_period_start_stop_multi.ics"
        self.put(path, event)
        _, headers, answer = self.request("GET", path, check=200)
        # wrapped answer
        assert "RDATE;VALUE=PERIOD:20000102T000000Z/20000402T000000Z,20010102T000000Z/20010" in answer
        assert " 402T000000Z" in answer

    def test_add_event_with_tz_trailing_space(self) -> None:
        """Add an event."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_issue2172.ics")
        path = "/calendar.ics/event_issue2172.ics"
        self.put(path, event)
        _, headers, answer = self.request("GET", path, check=200)
        assert "ETag" in headers
        assert headers["Content-Type"] == "text/calendar; charset=utf-8"
        assert "DESCRIPTION" in answer
        assert "TZID:Mitteleuropäische Zeit " not in answer
        assert "TZID:Mitteleuropäische Zeit" in answer
        assert "TZNAME:Mitteleuropäische Zeit " not in answer
        assert "TZNAME:Mitteleuropäische Zeit" in answer
        assert "DTSTART;TZID=Mitteleuropäische Zeit :20260701T170000" not in answer
        assert "DTSTART;TZID=Mitteleuropäische Zeit:20260701T170000" in answer
        assert "DTEND;TZID=Mitteleuropäische Zeit :20260701T183000" not in answer
        assert "DTEND;TZID=Mitteleuropäische Zeit:20260701T183000" in answer

    def test_add_event_never(self) -> None:
        """Add an event which never happens."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_never.ics")
        path = "/calendar.ics/event_never.ics"
        self.put(path, event, check=400)

    def test_add_event_with_desc_ok(self) -> None:
        """Add an event."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_issue1970_ok.ics")
        path = "/calendar.ics/event_issue1970_ok.ics"
        self.put(path, event)
        _, headers, answer = self.request("GET", path, check=200)
        assert "ETag" in headers
        assert headers["Content-Type"] == "text/calendar; charset=utf-8"
        assert "DESCRIPTION" in answer
        assert "VEVENT" in answer
        assert "Event" in answer
        assert "UID:event" in answer

    def test_add_event_with_desc_problem(self) -> None:
        """Add an event."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_issue1970_problem.ics")
        path = "/calendar.ics/event_issue1970_problem.ics"
        self.put(path, event)
        _, headers, answer = self.request("GET", path, check=200)
        assert "ETag" in headers
        assert headers["Content-Type"] == "text/calendar; charset=utf-8"
        assert "DESCRIPTION" in answer
        assert "VEVENT" in answer
        assert "Event" in answer
        assert "UID:event" in answer

    def test_add_event_exceed_size(self) -> None:
        """Add an event which is exceeding max-resource-size."""
        self.configure({"server": {"max_resource_size": 20}})
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        path = "/calendar.ics/event1.ics"
        self.put(path, event, check=412)

    def test_add_events_exceed_size(self) -> None:
        """Add multipe events where last is exceeding max-resource-size."""
        self.configure({"server": {"max_resource_size": 603}})
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_multiple3.ics")
        path = "/calendar.ics/"
        self.put(path, event, check=412)

    def test_get_vcard_exceed_size(self) -> None:
        """Add vcards partially exceeding max-resource-size (adjusted after upload)."""
        path_base = "/contacts.vcf/"
        file1 = "contact1.vcf"
        file2 = "contact_photo_with_data_uri.vcf"
        self.create_addressbook(path_base)
        contact1 = get_file_content(file1)
        contact2 = get_file_content(file2)
        path1 = path_base + file1
        path2 = path_base + file2
        self.put(path1, contact1)
        self.put(path2, contact2)
        self.configure({"server": {"max_resource_size": 100}})
        # test "get"
        self.get(path1, check=200)
        self.get(path2, check=404)
        # test "report"
        _, responses = self.report(path_base, """\
<?xml version="1.0"?>
<CR:addressbook-multiget xmlns="DAV:" xmlns:CR="urn:ietf:params:xml:ns:carddav">
   <prop>
     <getetag />
   </prop>
   <href>""" + path_base + """</href>
</CR:addressbook-multiget>""")
        logging.info("response: %r", responses)
        assert len(responses) == 1
        response = responses[path1]
        assert isinstance(response, dict)
        status, prop = response["D:getetag"]
        assert status == 200 and prop.text

    def test_add_event_broken(self) -> None:
        """Add a broken event."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("broken-vevent.ics")
        path = "/calendar.ics/broken-vevent.ics"
        self.put(path, event, check=400)

    @pytest.mark.skipif(radicale.log.logger.getEffectiveLevel() >= logging.INFO, reason="requires loglevel DEBUG")
    def test_add_event_broken_hexdump(self, caplog) -> None:
        """Add a broken event with hexdump."""
        self.configure({"logging": {"bad_put_request_content": True}})
        caplog.set_level(logging.DEBUG)
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("broken-vevent.ics")
        path = "/calendar.ics/broken-vevent.ics"
        caplog.clear()
        self.put(path, event, check=400)
        assert "Hexdump" in caplog.text

    def test_add_events_broken2(self) -> None:
        """Add a broken event (2nd one is broken)."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("broken-vevents.ics")
        path = "/calendar.ics/"
        self.put(path, event, check=400)

    def test_add_event_without_uid(self) -> None:
        """Add an event without UID."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics").replace("UID:event1\n", "")
        assert "\nUID:" not in event
        path = "/calendar.ics/event.ics"
        self.put(path, event, check=400)

    def test_add_event_duplicate_uid(self) -> None:
        """Add an event with an existing UID."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        self.put("/calendar.ics/event1.ics", event)
        status, answer = self.put(
            "/calendar.ics/event1-duplicate.ics", event, check=None)
        assert status in (403, 409)
        xml = DefusedET.fromstring(answer)
        assert xml.tag == xmlutils.make_clark("D:error")
        assert xml.find(xmlutils.make_clark("C:no-uid-conflict")) is not None

    @pytest.mark.skipif(not utils.vobject_has_no_AttributeError(), reason="vobject <= 0.9.9 has issues with event")
    def test_add_event_with_mixed_datetime_and_date(self) -> None:
        """Test event with DTSTART as DATE-TIME and EXDATE as DATE."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_mixed_datetime_and_date.ics")
        self.put("/calendar.ics/event.ics", event)

    def test_add_event_with_rrule_count_500_limit_100(self) -> None:
        """Test event with RRULE COUNT=500 and limit 100."""
        self.configure({"server": {"max_vevent_rrule_occurrence": 100}})
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_full_day_rrule_count_500.ics")
        self.put("/calendar.ics/event_full_day_rrule_count_500.ics", event, check=400)

    def test_add_event_with_rrule_count_500_limit_600(self) -> None:
        """Test event with RRULE COUNT=500 and limit 600."""
        self.configure({"server": {"max_vevent_rrule_occurrence": 600}})
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_full_day_rrule_count_500.ics")
        self.put("/calendar.ics/event_full_day_rrule_count_500.ics", event)

    def test_add_event_with_rrule_until_2y_limit_100(self) -> None:
        """Test event with RRULE UNTIL=+2y and limit 100."""
        self.configure({"server": {"max_vevent_rrule_occurrence": 100}})
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_full_day_rrule_until_2y.ics")
        self.put("/calendar.ics/event_full_day_rrule_until_2y.ics", event, check=400)

    def test_add_event_with_rrule_until_2y_limit_800(self) -> None:
        """Test event with RRULE UNTIL=+2y and limit 800."""
        self.configure({"server": {"max_vevent_rrule_occurrence": 800}})
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_full_day_rrule_until_2y.ics")
        self.put("/calendar.ics/event_full_day_rrule_until_2y.ics", event)

    def test_add_event_with_rrule_until_before_dtstart(self) -> None:
        """Test event with RRULE UNTIL < DTSTART."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_full_day_rrule_until_before_dtstart.ics")
        self.put("/calendar.ics/event_full_day_rrule_until_before_dtstart.ics", event, check=400)

    @pytest.mark.skipif(sys.maxsize <= 2**32, reason="So far not working on on 32-bit platform")
    def test_add_event_with_rrule_until_50y_limit_100(self) -> None:
        """Test event with RRULE UNTIL=+50y and limit 100."""
        self.configure({"server": {"max_vevent_rrule_occurrence": 100}})
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_full_day_rrule_until_50y.ics")
        self.put("/calendar.ics/event_full_day_rrule_until_50y.ics", event, check=400)

    @pytest.mark.skipif(sys.maxsize <= 2**32, reason="So far not working on on 32-bit platform")
    def test_add_event_with_rrule_until_50y_limit_20000(self) -> None:
        """Test event with RRULE UNTIL=+50y and limit 20000."""
        self.configure({"server": {"max_vevent_rrule_occurrence": 20000}})
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_full_day_rrule_until_50y.ics")
        self.put("/calendar.ics/event_full_day_rrule_until_50y.ics", event)

    @pytest.mark.skipif(sys.maxsize <= 2**32, reason="So far not working on on 32-bit platform")
    def test_add_event_with_rrule_until_5000y_limit_100(self) -> None:
        """Test event with RRULE UNTIL=+5000y and limit 100."""
        self.configure({"server": {"max_vevent_rrule_occurrence": 100}})
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_full_day_rrule_until_5000y.ics")
        self.put("/calendar.ics/event_full_day_rrule_until_5000y.ics", event, check=400)

    @pytest.mark.skipif(sys.maxsize <= 2**32, reason="So far not working on on 32-bit platform")
    def test_add_event_with_rrule_until_5000y_limit_2000000(self) -> None:
        """Test event with RRULE UNTIL=+5000y and limit 2000000."""
        self.configure({"server": {"max_vevent_rrule_occurrence": 2000000}})
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_full_day_rrule_until_5000y.ics")
        self.put("/calendar.ics/event_full_day_rrule_until_5000y.ics", event)

    @pytest.mark.parametrize("line, stored", [
        # control: the rule is rejected when it is sent as a property
        ("RRULE:FREQ=SECONDLY;COUNT=100000000", None),
        ("ATTENDEE;ENCODING=QUOTED-PRINTABLE:x=0D=0A"
         "RRULE:FREQ=3DSECONDLY;COUNT=3D100000000", None),
        ("ATTENDEE;QUOTED-PRINTABLE:x=0A"
         "RRULE:FREQ=3DSECONDLY;COUNT=3D100000000", None),
        # the name of the encoding in a folded line
        ("ATTENDEE;ENCODING=QUOTED-PRINT\n ABLE:x=0D=0A"
         "RRULE:FREQ=3DSECONDLY;COUNT=3D100000000", None),
        # a carriage return ends a line when the stored item is read
        ("ATTENDEE;ENCODING=QUOTED-PRINTABLE:x=0D"
         "RRULE:FREQ=3DSECONDLY;COUNT=3D100000000", None),
        ("ATTENDEE:x\rRRULE:FREQ=SECONDLY;COUNT=100000000", None),
        ("ATTENDEE;ENCODING=QUOTED-PRINTABLE:x=0D=0A"
         "END:VEVENT=0D=0ABEGIN:VEVENT=0D=0AUID:other", None),
        ("URL;ENCODING=QUOTED-PRINTABLE:x=0D=0AEND:VEVENT=0D=0A"
         "END:VCALENDAR=0D=0ABEGIN:VCALENDAR=0D=0ABEGIN:VEVENT", None),
        ("ATTENDEE;ENCODING=QUOTED-PRINTABLE:x=0D=0AATTENDEE:y", None),
        ("ATTENDEE;ENCODING=QUOTED-PRINTABLE:x=0D=0Awithout colon", None),
        # a line break at the end of the value adds an empty line
        ("ATTENDEE;ENCODING=QUOTED-PRINTABLE:mailto:a=40example.org=0D=0A",
         None),
        # in a component of the event
        ("BEGIN:X-NESTED\nATTENDEE;ENCODING=QUOTED-PRINTABLE:x=0D=0A"
         "X-ADDED:1\nEND:X-NESTED", None),
        # in the name of a component
        ("BEGIN:X-N\rRRULE:FREQ=SECONDLY;COUNT=100000000\nX-A:1\n"
         "END:X-N\rRRULE:FREQ=SECONDLY;COUNT=100000000", None),
        ("BEGIN;ENCODING=QUOTED-PRINTABLE:X-N=0D=0AX-ADDED:1\nX-A:1\n"
         "END;ENCODING=QUOTED-PRINTABLE:X-N=0D=0AX-ADDED:1", None),
        # a carriage return in the value of a parameter: no property is
        # added, but the stored item cannot be parsed
        ("ATTENDEE;CN=a\rRRULE;X=1:FREQ=SECONDLY;COUNT=100000000", None),
        # controls: the line break of a text value is escaped in the stored
        # item, and a value without a line break is stored as it is
        ("DESCRIPTION;ENCODING=QUOTED-PRINTABLE:line1=0D=0Aline2",
         "DESCRIPTION:line1\\nline2"),
        ("ATTENDEE;ENCODING=QUOTED-PRINTABLE:mailto:a=40example.org",
         "ATTENDEE:mailto:a@example.org"),
        # ... also when vobject folds the line
        ("DESCRIPTION;ENCODING=QUOTED-PRINTABLE:%s=0D=0A%s"
         % ("a" * 100, "b" * 100),
         "DESCRIPTION:%s\\n%s" % ("a" * 100, "b" * 100)),
    ])
    def test_add_event_line_break_in_value(
            self, line: str, stored: Optional[str]) -> None:
        """Test that a line break in a value, in a parameter or in the
        name of a component cannot add a property or make the stored item
        unreadable."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_full_day_rrule_until_2y.ics").replace(
            "RRULE:FREQ=DAILY;UNTIL=20080101", line)
        assert line in event
        if stored is None:
            self.put("/calendar.ics/event.ics", event, check=400)
            self.get("/calendar.ics/event.ics", check=404)
        else:
            self.put("/calendar.ics/event.ics", event)
            _, answer = self.get("/calendar.ics/event.ics")
            answer = answer.replace("\r\n ", "")
            assert [text for text in answer.splitlines()
                    if text.startswith(line.split(";")[0])] == [stored]

    @pytest.mark.parametrize("lines, status", [
        # control: the rule is rejected when it is a property of the event
        (["RRULE:FREQ=SECONDLY;COUNT=100000000"], 400),
        # a component without a name, also with a group, with a PROFILE,
        # next to another component and inside one
        (["BEGIN:", "RRULE:FREQ=SECONDLY;COUNT=100000000", "END:"], 400),
        (["BEGIN:X-N", "END:X-N", "BEGIN:",
          "RRULE:FREQ=SECONDLY;COUNT=100000000", "END:"], 400),
        (["BEGIN:", "RRULE:FREQ=SECONDLY;COUNT=100000000", "END:",
          "BEGIN:X-N", "END:X-N"], 400),
        (["g.BEGIN:", "RRULE:FREQ=SECONDLY;COUNT=100000000", "g.END:"], 400),
        (["BEGIN:", "PROFILE:X-P", "RRULE:FREQ=SECONDLY;COUNT=100000000",
          "END:X-P"], 400),
        (["BEGIN:VALARM", "ACTION:DISPLAY", "TRIGGER:-PT1H", "BEGIN:",
          "X-ADDED:1", "END:", "END:VALARM"], 400),
        # control: a component with a name keeps its properties
        (["BEGIN:X-N", "RRULE:FREQ=SECONDLY;COUNT=100000000", "END:X-N"],
         201),
    ])
    def test_add_event_component_without_name(
            self, lines: List[str], status: int,
            caplog: pytest.LogCaptureFixture) -> None:
        """Test that a component without a name cannot add its properties
        to the event."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_full_day_rrule_until_2y.ics").replace(
            "RRULE:FREQ=DAILY;UNTIL=20080101", "\n".join(lines))
        assert lines[-1] in event
        self.put("/calendar.ics/event.ics", event, check=status)
        rejected = "Component without BEGIN" in caplog.text
        if status == 201:
            _, answer = self.get("/calendar.ics/event.ics")
            assert "BEGIN:X-N\r\nRRULE:" in answer
            assert not rejected
        else:
            self.get("/calendar.ics/event.ics", check=404)
            assert rejected is (len(lines) > 1)

    def test_add_event_inside_item_without_begin(self) -> None:
        """Test that a calendar inside an item without BEGIN is rejected.

        The item was stored as the calendar inside, with a rule that is
        rejected when the calendar is sent as it is. The VALUE property
        is needed for that: without it the item failed later by accident.
        """
        self.mkcalendar("/calendar.ics/")
        calendar = "\r\n".join([
            "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:x", "VALUE:1",
            "BEGIN:VEVENT", "UID:event", "DTSTART:20200101T000000Z",
            "RRULE:FREQ=SECONDLY;COUNT=100000000", "END:VEVENT",
            "END:VCALENDAR", ""])
        self.put("/calendar.ics/event.ics", calendar, check=400)
        self.put("/calendar.ics/event.ics",
                 "PROFILE:VCALENDAR\r\n" + calendar, check=400)
        self.get("/calendar.ics/event.ics", check=404)

    def test_add_contact_component_without_name(self) -> None:
        """Test that a component without a name cannot add its properties
        to a contact."""
        card = "\r\n".join([
            "BEGIN:VCARD", "VERSION:3.0", "UID:%s", "FN:Contact",
            "N:Contact;;;;", "%s", "END:VCARD", ""])
        good = card % ("good", "NOTE:1")
        bad = card % ("bad", "BEGIN:\r\nTEL:123\r\nEND:")
        self.create_addressbook("/contacts.vcf/")
        self.put("/contacts.vcf/contact.vcf", good)
        self.put("/contacts.vcf/contact.vcf", bad, check=400)
        # every contact of a whole address book is checked
        for cards in (good + bad, bad + good):
            self.put("/contacts.vcf/", cards, check=400)
        _, answer = self.get("/contacts.vcf/")
        assert "UID:good" in answer and "TEL" not in answer
        # a contact that itself starts without BEGIN was stored without
        # BEGIN and END, as an item that cannot be read again
        self.put("/contacts.vcf/profile.vcf", "\r\n".join([
            "PROFILE:VCARD", "VERSION:3.0", "UID:profile", "FN:Contact",
            "N:Contact;;;;", "END:VCARD", ""]), check=400)
        self.get("/contacts.vcf/profile.vcf", check=404)

    @pytest.mark.parametrize("skip_broken_item", [True, False])
    def test_get_event_line_break_in_value(self, skip_broken_item: bool
                                           ) -> None:
        """Test that an item file with a line break in a value, as it was
        stored before, is a broken item."""
        self.configure({"storage": {"skip_broken_item": skip_broken_item}})
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_full_day_rrule_until_2y.ics")
        self.put("/calendar.ics/good.ics", event.replace(
            "UID:event_full_day_rrule_until_2y", "UID:good"))
        with open(os.path.join(self.colpath, "collection-root",
                               "calendar.ics", "event.ics"), "w",
                  newline="") as f:
            f.write(event.replace("RRULE:FREQ=DAILY;UNTIL=20080101",
                                  "ATTENDEE:x\rRRULE:FREQ=DAILY;COUNT=5"))
        if skip_broken_item:
            self.get("/calendar.ics/event.ics", check=404)
            _, answer = self.get("/calendar.ics/")
            assert "UID:good" in answer and "ATTENDEE" not in answer
        else:
            self.get("/calendar.ics/event.ics", check=500)
            self.get("/calendar.ics/", check=500)

    def test_add_event_without_uid_quoted_printable(self) -> None:
        """Test that an event without UID is rejected with a
        quoted-printable value as well.

        Control, rejected before: serializing the whole event to check its
        line breaks would add the UID.
        """
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_full_day_rrule_until_2y.ics").replace(
            "UID:event_full_day_rrule_until_2y",
            "DESCRIPTION;ENCODING=QUOTED-PRINTABLE:line1=0D=0Aline2")
        assert "UID:" not in event and "QUOTED-PRINTABLE" in event
        self.put("/calendar.ics/event.ics", event, check=400)

    def test_add_contact_line_break_in_value(self) -> None:
        """Test that a line break in a value cannot add a property to a
        contact."""
        card = "\r\n".join([
            "BEGIN:VCARD", "VERSION:3.0", "UID:%s", "FN:Contact",
            "N:Contact;;;;", "%s", "END:VCARD", ""])
        good = card % ("good", "GEO:1;2")
        bad = card % ("bad", "GEO;ENCODING=QUOTED-PRINTABLE:1=0D=0ATEL:123")
        self.create_addressbook("/contacts.vcf/")
        self.put("/contacts.vcf/contact.vcf", good)
        self.put("/contacts.vcf/contact.vcf", bad, check=400)
        _, answer = self.get("/contacts.vcf/contact.vcf")
        assert "UID:good" in answer and "TEL" not in answer
        # every contact of a whole address book is checked
        for cards in (good + bad, bad + good):
            self.put("/contacts.vcf/", cards, check=400)
        _, answer = self.get("/contacts.vcf/")
        assert "UID:good" in answer and "TEL" not in answer

    def test_add_contact_quoted_printable_line_break(self) -> None:
        """Test that a vCard 2.1 note with a line break is stored with the
        line break escaped, as before."""
        self.create_addressbook("/contacts.vcf/")
        self.put("/contacts.vcf/contact.vcf", "\r\n".join([
            "BEGIN:VCARD", "VERSION:2.1", "UID:contact", "FN:Contact",
            "N;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:=C3=96zg=C3=BCr;A",
            "NOTE;ENCODING=QUOTED-PRINTABLE:line1=0D=0AEMAIL:b=40example.org",
            "END:VCARD", ""]))
        _, answer = self.get("/contacts.vcf/contact.vcf")
        assert "NOTE:line1\\nEMAIL:b@example.org" in answer.splitlines()
        assert not any(text.startswith("EMAIL") for text in answer.splitlines())

    @pytest.mark.skipif(not utils.vobject_has_no_AttributeError(), reason="vobject <= 0.9.9 has issues with event")
    def test_add_event_with_exdate_without_rrule(self) -> None:
        """Test event with EXDATE but not having RRULE."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_exdate_without_rrule.ics")
        self.put("/calendar.ics/event.ics", event)

    @pytest.mark.skipif(not utils.vobject_has_no_AttributeError(), reason="vobject <= 0.9.9 has issues with event")
    def test_add_event_exdate_no_tz(self) -> None:
        """Test event where EXDATE has no tzinfo."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_issue2151.ics")
        self.put("/calendar.ics/event_issue2151.ics", event)

    @pytest.mark.skipif(not utils.vobject_has_no_AttributeError(), reason="vobject <= 0.9.9 has issues with event")
    def test_add_event_dtstart_no_tz_exdate_tz(self) -> None:
        """Test event where DTSTART has no tzinfo but EXDATE."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_mixed_datetime_and_date_exdate.ics")
        self.put("/calendar.ics/event_mixed_datetime_and_date_exdate.ics", event)

    def test_add_todo(self) -> None:
        """Add a todo."""
        self.mkcalendar("/calendar.ics/")
        todo = get_file_content("todo1.ics")
        path = "/calendar.ics/todo1.ics"
        self.put(path, todo)
        _, headers, answer = self.request("GET", path, check=200)
        assert "ETag" in headers
        assert headers["Content-Type"] == "text/calendar; charset=utf-8"
        assert "VTODO" in answer
        assert "Todo" in answer
        assert "UID:todo" in answer

    def test_add_contact(self) -> None:
        """Add a contact."""
        self.create_addressbook("/contacts.vcf/")
        contact = get_file_content("contact1.vcf")
        path = "/contacts.vcf/contact.vcf"
        self.put(path, contact)
        _, headers, answer = self.request("GET", path, check=200)
        assert "ETag" in headers
        assert headers["Content-Type"] == "text/vcard; charset=utf-8"
        assert "VCARD" in answer
        assert "UID:contact1" in answer
        _, answer = self.get(path)
        assert "UID:contact1" in answer

    def test_add_contact_broken(self) -> None:
        """Add a broken contact."""
        self.create_addressbook("/contacts.vcf/")
        contact = get_file_content("broken-vcard.vcf")
        path = "/contacts.vcf/broken-vcards.vcf"
        self.put(path, contact, check=400)

    def test_add_contacts_broken(self) -> None:
        """Add broken contacts."""
        self.create_addressbook("/contacts.vcf/")
        contact = get_file_content("broken-vcards.vcf")
        path = "/contacts.vcf/"
        self.put(path, contact, check=400)

    def test_add_contacts_broken2(self) -> None:
        """Add broken contacts (only 2nd one is broken)."""
        self.create_addressbook("/contacts.vcf/")
        contact = get_file_content("broken-vcards2.vcf")
        path = "/contacts.vcf/"
        self.put(path, contact, check=400)

    def test_add_contacts_broken2_no_uid(self) -> None:
        """Add broken contacts (only 2nd one is broken and has no UID)."""
        self.create_addressbook("/contacts.vcf/")
        contact = get_file_content("broken-vcards2-no_uid.vcf")
        path = "/contacts.vcf/"
        self.put(path, contact, check=400)

    def test_add_contact_photo_with_data_uri(self) -> None:
        """Test workaround for broken PHOTO data from InfCloud"""
        self.create_addressbook("/contacts.vcf/")
        contact = get_file_content("contact_photo_with_data_uri.vcf")
        self.put("/contacts.vcf/contact.vcf", contact)

    def test_add_contact_without_uid(self) -> None:
        """Add a contact without UID."""
        self.create_addressbook("/contacts.vcf/")
        contact = get_file_content("contact1.vcf").replace("UID:contact1\n",
                                                           "")
        assert "\nUID" not in contact
        path = "/contacts.vcf/contact.vcf"
        self.put(path, contact, check=400)

    def test_add_contact_v3(self) -> None:
        """Add a vCard 3.0 contact."""
        self.create_addressbook("/contacts.vcf/")
        contact = get_file_content("contact1.vcf")
        path = "/contacts.vcf/contact.vcf"
        self.put(path, contact)
        _, headers, answer = self.request("GET", path, check=200)
        assert "ETag" in headers
        assert headers["Content-Type"] == "text/vcard; charset=utf-8"
        assert "VCARD" in answer
        assert "UID:contact1" in answer
        assert "VERSION:3.0" in answer

    @pytest.mark.skipif(not utils.vobject_supports_vcard4(),
                        reason="vobject < 1.0.0 does not support vCard 4.0")
    def test_add_contact_v4(self) -> None:
        """Add a vCard 4.0 contact (requires vobject >= 1.0.0)."""
        self.create_addressbook("/contacts.vcf/")
        contact = get_file_content("contact1_v4.vcf")
        path = "/contacts.vcf/contact.vcf"
        self.put(path, contact)
        _, headers, answer = self.request("GET", path, check=200)
        assert "ETag" in headers
        assert headers["Content-Type"] == "text/vcard; charset=utf-8"
        assert "VCARD" in answer
        assert "UID:contact1" in answer
        assert "VERSION:4.0" in answer

    def test_add_contact_photo_with_data_uri_v3(self) -> None:
        """Test vCard 3.0 PHOTO format"""
        self.create_addressbook("/contacts.vcf/")
        contact = get_file_content("contact_photo_with_data_uri.vcf")
        self.put("/contacts.vcf/contact.vcf", contact)

    @pytest.mark.skipif(not utils.vobject_supports_vcard4(),
                        reason="vobject < 1.0.0 does not support vCard 4.0")
    def test_add_contact_photo_with_data_uri_v4(self) -> None:
        """Test vCard 4.0 PHOTO data URI format (requires vobject >= 1.0.0)"""
        self.create_addressbook("/contacts.vcf/")
        contact = get_file_content("contact_photo_with_data_uri_v4.vcf")
        self.put("/contacts.vcf/contact.vcf", contact)

    def test_update_event(self) -> None:
        """Update an event."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        event_modified = get_file_content("event1_modified.ics")
        path = "/calendar.ics/event1.ics"
        self.put(path, event)
        self.put(path, event_modified, check=204)
        _, answer = self.get("/calendar.ics/")
        assert answer.count("BEGIN:VEVENT") == 1
        _, answer = self.get(path)
        assert "DTSTAMP:20130902T150159Z" in answer

    def test_update_event_no_etag_strict_preconditions_true(self) -> None:
        """Update an event without serving etag having strict_preconditions enabled (Precondition Failed)."""
        self.configure({"storage": {"strict_preconditions": True}})
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        event_modified = get_file_content("event1_modified.ics")
        path = "/calendar.ics/event1.ics"
        self.put(path, event, check=201)
        self.put(path, event_modified, check=412)

    def test_update_event_with_etag_strict_preconditions_true(self) -> None:
        """Update an event with serving equal etag having strict_preconditions enabled (OK)."""
        self.configure({"storage": {"strict_preconditions": True}})
        self.configure({"logging": {"response_content_on_debug": True}})
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        event_modified = get_file_content("event1_modified.ics")
        path = "/calendar.ics/event1.ics"
        self.put(path, event, check=201)
        # get etag
        _, responses = self.report("/calendar.ics/", """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop xmlns:D="DAV:">
        <D:getetag/>
    </D:prop>
</C:calendar-query>""")
        assert len(responses) == 1
        response = responses["/calendar.ics/event1.ics"]
        assert not isinstance(response, int)
        status, prop = response["D:getetag"]
        assert status == 200 and prop.text
        self.put(path, event_modified, check=204, http_if_match=prop.text)

    def test_update_event_with_etag_mismatch(self) -> None:
        """Update an event with serving mismatch etag (Precondition Failed)."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        event_modified = get_file_content("event1_modified.ics")
        path = "/calendar.ics/event1.ics"
        self.put(path, event, check=201)
        self.put(path, event_modified, check=412, http_if_match="0000")

    def test_add_event_with_etag(self) -> None:
        """Add an event with serving etag (Precondition Failed)."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        path = "/calendar.ics/event1.ics"
        self.put(path, event, check=412, http_if_match="0000")

    def test_update_event_with_etag_wildcard(self) -> None:
        """Update an event with serving wildcard etag (OK)."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        event_modified = get_file_content("event1_modified.ics")
        path = "/calendar.ics/event1.ics"
        self.put(path, event, check=201)
        self.put(path, event_modified, check=204, http_if_match="*")
        _, answer = self.get(path)
        assert "DTSTAMP:20130902T150159Z" in answer

    def test_update_event_with_etag_wildcard_strict_preconditions_true(self) -> None:
        """Update an event with serving wildcard etag having strict_preconditions enabled (OK)."""
        self.configure({"storage": {"strict_preconditions": True}})
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        event_modified = get_file_content("event1_modified.ics")
        path = "/calendar.ics/event1.ics"
        self.put(path, event, check=201)
        self.put(path, event_modified, check=204, http_if_match="*")

    def test_add_event_with_etag_wildcard(self) -> None:
        """Add an event with serving wildcard etag (Precondition Failed)."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        path = "/calendar.ics/event1.ics"
        self.put(path, event, check=412, http_if_match="*")

    def test_update_event_uid_event(self) -> None:
        """Update an event with a different UID."""
        self.mkcalendar("/calendar.ics/")
        event1 = get_file_content("event1.ics")
        event2 = get_file_content("event2.ics")
        path = "/calendar.ics/event1.ics"
        self.put(path, event1)
        status, answer = self.put(path, event2, check=None)
        assert status in (403, 409)
        xml = DefusedET.fromstring(answer)
        assert xml.tag == xmlutils.make_clark("D:error")
        assert xml.find(xmlutils.make_clark("C:no-uid-conflict")) is not None

    def test_put_whole_calendar(self) -> None:
        """Create and overwrite a whole calendar."""
        self.put("/calendar.ics/", "BEGIN:VCALENDAR\r\nEND:VCALENDAR")
        event1 = get_file_content("event1.ics")
        self.put("/calendar.ics/test_event.ics", event1)
        # Overwrite
        events = get_file_content("event_multiple.ics")
        self.put("/calendar.ics/", events)
        self.get("/calendar.ics/test_event.ics", check=404)
        _, answer = self.get("/calendar.ics/")
        assert "\r\nUID:event\r\n" in answer and "\r\nUID:todo\r\n" in answer
        assert "\r\nUID:event1\r\n" not in answer

    @pytest.mark.skipif(not hasattr(vobject.icalendar.VCalendar2_0, "transformContext"),
                        reason="vobject lacks scoped timezone handling")
    def test_put_whole_calendar_keeps_supplied_timezone(self) -> None:
        """Split resources retain the supplied observances and extension."""
        import io

        from dateutil.tz import tzical

        unused = """\
BEGIN:VTIMEZONE
TZID:Example/Unused
BEGIN:STANDARD
DTSTART:19700101T000000
TZOFFSETFROM:+0300
TZOFFSETTO:+0300
END:STANDARD
END:VTIMEZONE
"""
        event = """\
BEGIN:VEVENT
UID:one
DTSTAMP:20250101T000000Z
DTSTART;TZID=Europe/Paris:20250330T120000
DTEND;TZID=Europe/Paris:20250330T130000
RRULE:FREQ=DAILY;COUNT=2
END:VEVENT
BEGIN:VEVENT
UID:one
DTSTAMP:20250101T000000Z
RECURRENCE-ID;TZID=Europe/Paris:20250331T120000
DTSTART;TZID=Europe/Paris:20250331T140000
END:VEVENT
"""
        second = """\
BEGIN:VTODO
UID:two
DTSTAMP:20250101T000000Z
DTSTART;TZID=Europe/Paris:20250115T120000
END:VTODO
"""
        calendar = ("BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//Example//Test//EN\n"
                    + _PARIS_ZONE + unused + event + second + "END:VCALENDAR\n")
        self.put("/calendar.ics/", calendar)
        for name in ("one", "two"):
            _, member = self.get("/calendar.ics/%s.ics" % name)
            assert "DTSTART:19701025T030000\r\n" in member
            assert "DTSTART:19700329T020000\r\n" in member
            assert "X-LIC-LOCATION:Europe/Paris\r\n" in member
            assert "TZID:Example/Unused" not in member
            assert "TZID=Europe/Paris:" in member
        # Parse the returned values and the returned definitions independently
        # of vobject, including the moved occurrence and the VTODO.
        expected = {
            ("VEVENT", "one", None): ("20250330T120000", (2025, 3, 30, 10)),
            ("VEVENT", "one", "20250331T120000"): (
                "20250331T140000", (2025, 3, 31, 12)),
            ("VTODO", "two", None): ("20250115T120000", (2025, 1, 15, 11)),
        }
        for path, uids in (("/calendar.ics/one.ics", {"one"}),
                           ("/calendar.ics/two.ics", {"two"}),
                           ("/calendar.ics/", {"one", "two"})):
            _, body = self.get(path)
            assert "X-LIC-LOCATION:Europe/Paris\r\n" in body
            tz = tzical(io.StringIO(body.replace(
                "X-LIC-LOCATION:Europe/Paris\r\n", ""))).get("Europe/Paris")
            found = {}
            for kind, block in re.findall(
                    r"BEGIN:(VEVENT|VTODO)\r\n(.*?)END:\1\r\n", body, re.S):
                uid_match = re.search(r"^UID:([^\r\n]+)", block, re.M)
                assert uid_match is not None
                uid = uid_match.group(1)
                rid = re.search(r"^RECURRENCE-ID;TZID=Europe/Paris:([^\r\n]+)", block, re.M)
                start = re.search(r"^DTSTART;TZID=Europe/Paris:([^\r\n]+)", block, re.M)
                assert start is not None
                key = (kind, uid, rid.group(1) if rid else None)
                assert key not in found
                found[key] = start.group(1)
                if rid:
                    recurrence = datetime.datetime.strptime(rid.group(1), "%Y%m%dT%H%M%S")
                    assert recurrence.replace(tzinfo=tz).astimezone(datetime.timezone.utc) == (
                        datetime.datetime(2025, 3, 31, 10, tzinfo=datetime.timezone.utc))
                value, utc_parts = expected[key]
                assert start.group(1) == value
                local = datetime.datetime.strptime(start.group(1), "%Y%m%dT%H%M%S")
                assert local.replace(tzinfo=tz).astimezone(datetime.timezone.utc) == (
                    datetime.datetime(*utc_parts, tzinfo=datetime.timezone.utc))
            assert found == {key: value[0] for key, value in expected.items()
                             if key[1] in uids}
        query = """\
<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:D="DAV:">
  <D:prop><D:getetag/></D:prop>
  <C:filter><C:comp-filter name="VCALENDAR"><C:comp-filter name="VEVENT">
    <C:time-range start="{start}" end="{end}"/>
  </C:comp-filter></C:comp-filter></C:filter>
</C:calendar-query>"""
        _, matching = self.report("/calendar.ics/", query.format(
            start="20250330T100000Z", end="20250330T103000Z"))
        _, earlier = self.report("/calendar.ics/", query.format(
            start="20250330T090000Z", end="20250330T093000Z"))
        assert "/calendar.ics/one.ics" in matching
        assert "/calendar.ics/one.ics" not in earlier

    @pytest.mark.parametrize("limit,retained", [(625, False), (1000, True)])
    @pytest.mark.skipif(not hasattr(vobject.icalendar.VCalendar2_0, "transformContext"),
                        reason="vobject lacks scoped timezone handling")
    def test_put_whole_calendar_timezone_size(self, limit: int,
                                              retained: bool) -> None:
        """Keep the native accepted resource when retention would exceed it."""
        event = """\
BEGIN:VEVENT
UID:one@example.test
DTSTAMP:20250101T000000Z
DTSTART;TZID=Europe/Paris:19980701T120000
DTEND;TZID=Europe/Paris:19980701T130000
SUMMARY:First
END:VEVENT
"""
        calendar = ("BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//Example//Test//EN\n"
                    + _PARIS_ZONE + event + event.replace("one@", "two@")
                    + "END:VCALENDAR\n")
        self.configure({"server": {"max_resource_size": str(limit)}})
        self.put("/calendar.ics/", calendar)
        for name in ("one", "two"):
            _, member = self.get("/calendar.ics/%s@example.test.ics" % name)
            assert ("X-LIC-LOCATION:Europe/Paris" in member) == retained
            assert "DTSTART;TZID=Europe/Paris:19980701T120000" in member

    @pytest.mark.skipif(not hasattr(vobject.icalendar.VCalendar2_0, "transformContext"),
                        reason="vobject lacks scoped timezone handling")
    def test_put_whole_calendar_scoped_timezone(self) -> None:
        """The same TZID can have different definitions in two collections."""
        query = """\
<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:D="DAV:">
<D:prop><D:getetag/></D:prop><C:filter><C:comp-filter name="VCALENDAR">
<C:comp-filter name="VEVENT"><C:time-range start="{start}" end="{end}"/>
</C:comp-filter></C:comp-filter></C:filter></C:calendar-query>"""
        for name, offset in (("one", "+0100"), ("two", "+0300")):
            zone = ("BEGIN:VTIMEZONE\nTZID:Example/Scoped\nX-LIC-LOCATION:Example/Scoped\n"
                    "BEGIN:STANDARD\n"
                    "DTSTART:19700101T000000\nTZOFFSETFROM:{offset}\n"
                    "TZOFFSETTO:{offset}\nEND:STANDARD\nEND:VTIMEZONE\n").format(offset=offset)
            event = ("BEGIN:VEVENT\nUID:{name}\nDTSTAMP:20250101T000000Z\n"
                     "DTSTART;TZID=Example/Scoped:20250115T120000\n"
                     "DTEND;TZID=Example/Scoped:20250115T130000\nEND:VEVENT\n").format(name=name)
            calendar = ("BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//Example//Test//EN\n"
                        + zone + event + "END:VCALENDAR\n")
            self.put("/%s.ics/" % name, calendar)
        for name, offset, hour in (("one", "+0100", "11"), ("two", "+0300", "09")):
            for path in ("/%s.ics/%s.ics" % (name, name), "/%s.ics/" % name):
                _, body = self.get(path)
                assert "TZOFFSETTO:%s" % offset in body
                assert "DTSTART:19700101T000000" in body
                assert "X-LIC-LOCATION:Example/Scoped" in body
                assert "DTSTART;TZID=Example/Scoped:20250115T120000" in body
            for window in ("09", "11"):
                _, matches = self.report("/%s.ics/" % name, query.format(
                    start="20250115T%s1500Z" % window,
                    end="20250115T%s4500Z" % window))
                assert ("/%s.ics/%s.ics" % (name, name) in matches) == (window == hour)

    @pytest.mark.skipif(hasattr(vobject.icalendar.VCalendar2_0, "transformContext"),
                        reason="vobject supports scoped timezone handling")
    def test_put_whole_calendar_unscoped_timezone(self) -> None:
        """Leave the native result alone when timezone handling is unscoped."""
        zone = ("BEGIN:VTIMEZONE\nTZID:Example/Scoped\n"
                "X-LIC-LOCATION:Example/Scoped\nBEGIN:STANDARD\n"
                "DTSTART:19700101T000000\nTZOFFSETFROM:+0300\n"
                "TZOFFSETTO:+0300\nEND:STANDARD\nEND:VTIMEZONE\n")
        event = ("BEGIN:VEVENT\nUID:one\nDTSTAMP:20250101T000000Z\n"
                 "DTSTART;TZID=Example/Scoped:20250115T120000\nEND:VEVENT\n")
        calendar = ("BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//Example//Test//EN\n"
                    + zone + event + "END:VCALENDAR\n")
        self.put("/calendar.ics/", calendar)
        for path in ("/calendar.ics/one.ics", "/calendar.ics/"):
            _, body = self.get(path)
            assert "X-LIC-LOCATION:Example/Scoped" not in body
            assert "DTSTART;TZID=Example/Scoped:20250115T120000" in body

    def test_put_whole_calendar_native_size_rejection(self) -> None:
        """A shorter supplied zone cannot rescue a rejected native item."""
        zone = """\
BEGIN:VTIMEZONE
TZID:Example/Fixed
BEGIN:STANDARD
DTSTART:19700101T000000
TZOFFSETFROM:+0230
TZOFFSETTO:+0230
END:STANDARD
END:VTIMEZONE
"""
        event = ("BEGIN:VEVENT\nUID:a\nDTSTAMP:20250101T000000Z\n"
                 "DTSTART;TZID=Example/Fixed:19980701T120000\n"
                 "SUMMARY:" + "x" * 20 + "\nEND:VEVENT\n")
        calendar = ("BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//Example//Test//EN\n"
                    + zone + event + "END:VCALENDAR\n")
        self.configure({"server": {"max_resource_size": "400"}})
        self.put("/calendar.ics/", calendar, check=412)
        self.get("/calendar.ics/", check=404)

    @pytest.mark.parametrize("modified_source", ["supplied", "generated"])
    @pytest.mark.skipif(not hasattr(vobject.icalendar.VCalendar2_0, "transformContext"),
                        reason="vobject lacks scoped timezone handling")
    def test_timezone_retention_preserves_timezone_state(
            self, modified_source: str, monkeypatch: pytest.MonkeyPatch) -> None:
        """Serializing either zone must leave the caller's timezone registry alone."""
        from contextlib import contextmanager

        from radicale.app.put import _retain_collection_timezones
        from radicale.item import Item

        def calendar_text(modified: bool) -> str:
            return ("BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//Example//Test//EN\n"
                    "BEGIN:VTIMEZONE\nTZID:Example/Retention\n"
                    "X-LIC-LOCATION:Example/Retention\n"
                    + ("LAST-MODIFIED;TZID=Example/Retention:20250101T120000\n"
                       if modified else "")
                    + "BEGIN:STANDARD\nDTSTART:19700101T000000\n"
                    "TZOFFSETFROM:+0100\nTZOFFSETTO:+0100\n"
                    "END:STANDARD\nEND:VTIMEZONE\n"
                    "BEGIN:VEVENT\nUID:one\nDTSTAMP:20250101T000000Z\n"
                    "DTSTART;TZID=Example/Retention:20250115T120000\n"
                    "END:VEVENT\nEND:VCALENDAR\n")

        supplied = vobject.readOne(calendar_text(modified_source == "supplied"))
        generated = vobject.readOne(calendar_text(modified_source == "generated"))
        item = Item(collection_path="calendar", vobject_item=generated)
        item.prepare()
        registry = vobject.icalendar.__dict__["__tzidMap"].copy()
        monkeypatch.setattr(vobject.icalendar, "__tzidMap", registry)
        before = registry.copy()
        supplied_zone = supplied.vtimezone
        generated_zone = item.vobject_item.vtimezone
        serialize = vobject.base.Component.serialize
        context = vobject.icalendar.VCalendar2_0.transformContext
        active: List[vobject.base.Component] = []
        scopes: Dict[str, bool] = {}

        @contextmanager
        def track_context(calendar: vobject.base.Component) -> Any:
            with context(calendar):
                active.append(calendar)
                try:
                    yield
                finally:
                    active.pop()

        def check_scope(component: vobject.base.Component,
                        *args: Any, **kwargs: Any) -> Any:
            if component is supplied_zone:
                scopes["supplied"] = bool(active) and active[-1] is supplied
            if component is generated_zone:
                scopes["generated"] = bool(active) and active[-1] is item.vobject_item
            return serialize(component, *args, **kwargs)

        monkeypatch.setattr(vobject.icalendar.VCalendar2_0, "transformContext",
                            staticmethod(track_context))
        monkeypatch.setattr(vobject.base.Component, "serialize", check_scope)
        retained, = _retain_collection_timezones(supplied, (item,), "calendar", 10000)
        assert scopes == {"supplied": True, "generated": True}
        assert registry == before
        assert "X-LIC-LOCATION:Example/Retention" in retained.serialize()

    @pytest.mark.skipif(not hasattr(vobject.icalendar.VCalendar2_0, "transformContext"),
                        reason="vobject lacks scoped timezone handling")
    def test_put_whole_calendar_single_supplied_timezone(self) -> None:
        """A single UID retains its referenced supplied definition."""
        calendar = ("BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//Example//Test//EN\n"
                    + _PARIS_ZONE + "BEGIN:VEVENT\nUID:one\n"
                    "DTSTAMP:20250101T000000Z\n"
                    "DTSTART;TZID=Europe/Paris:19980701T120000\n"
                    "END:VEVENT\nEND:VCALENDAR\n")
        self.put("/calendar.ics/", calendar)
        _, member = self.get("/calendar.ics/one.ics")
        assert "DTSTART:19701025T030000" in member
        assert "X-LIC-LOCATION:Europe/Paris" in member

    @pytest.mark.skipif(not hasattr(vobject.icalendar.VCalendar2_0, "transformContext"),
                        reason="vobject lacks scoped timezone handling")
    def test_put_whole_calendar_timezone_retention_failure(
            self, monkeypatch: pytest.MonkeyPatch) -> None:
        """An optional retention failure cannot reject a native import."""
        from radicale.app import put as put_module

        calls = []

        def fail(*args: object) -> None:
            calls.append(True)
            raise ValueError("synthetic retention failure")

        monkeypatch.setattr(put_module, "_retain_collection_timezones", fail)
        calendar = ("BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//Example//Test//EN\n"
                    + _PARIS_ZONE + "BEGIN:VEVENT\nUID:one\n"
                    "DTSTAMP:20250101T000000Z\n"
                    "DTSTART;TZID=Europe/Paris:19980701T120000\n"
                    "END:VEVENT\nEND:VCALENDAR\n")
        self.put("/calendar.ics/", calendar)
        assert calls == [True]
        _, member = self.get("/calendar.ics/one.ics")
        assert "X-LIC-LOCATION:Europe/Paris" not in member
        assert "DTSTART;TZID=Europe/Paris:19980701T120000" in member

    @pytest.mark.skipif(not hasattr(vobject.icalendar.VCalendar2_0, "transformContext"),
                        reason="vobject lacks scoped timezone handling")
    def test_put_whole_calendar_timezone_size_is_per_definition(self) -> None:
        """One oversized definition does not discard an unrelated one."""
        import io

        from dateutil.tz import tzical

        fixed = """\
BEGIN:VTIMEZONE
TZID:Example/Fixed
X-LIC-LOCATION:Example/Fixed
BEGIN:STANDARD
DTSTART:19700101T000000
TZOFFSETFROM:+0230
TZOFFSETTO:+0230
END:STANDARD
END:VTIMEZONE
"""
        event = ("BEGIN:VEVENT\nUID:{uid}\nDTSTAMP:20250101T000000Z\n"
                 "DTSTART;TZID={tz}:19980701T120000\n"
                 "DTEND;TZID={tz}:19980701T130000\nSUMMARY:{summary}\nEND:VEVENT\n")
        calendar = ("BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//Example//Test//EN\n"
                    + _PARIS_ZONE + fixed
                    + event.format(uid="one", tz="Europe/Paris", summary="x" * 500)
                    + event.format(uid="two", tz="Europe/Paris", summary="short")
                    + event.format(uid="three", tz="Example/Fixed", summary="short")
                    + "END:VCALENDAR\n")
        self.configure({"server": {"max_resource_size": "1125"}})
        self.put("/calendar.ics/", calendar)
        for name in ("one", "two"):
            _, member = self.get("/calendar.ics/%s.ics" % name)
            assert "X-LIC-LOCATION:Europe/Paris" not in member
        _, third = self.get("/calendar.ics/three.ics")
        assert "X-LIC-LOCATION:Example/Fixed" in third
        tz = tzical(io.StringIO(third.replace(
            "X-LIC-LOCATION:Example/Fixed\r\n", ""))).get("Example/Fixed")
        assert datetime.datetime(1998, 7, 1, 12, tzinfo=tz).astimezone(
            datetime.timezone.utc) == datetime.datetime(
                1998, 7, 1, 9, 30, tzinfo=datetime.timezone.utc)

    @pytest.mark.parametrize("conflict", [False, True])
    def test_put_whole_calendar_duplicate_timezone(self, conflict: bool) -> None:
        """Do not choose among duplicate definitions of a TZID."""
        other = _PARIS_ZONE
        if conflict:
            other = other.replace("+0200", "+0300").replace("+0100", "+0200")
        event = ("BEGIN:VEVENT\nUID:one\nDTSTAMP:20250101T000000Z\n"
                 "DTSTART;TZID=Europe/Paris:19980701T120000\nEND:VEVENT\n")
        calendar = ("BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//Example//Test//EN\n"
                    + _PARIS_ZONE + other + event + "END:VCALENDAR\n")
        self.put("/calendar.ics/", calendar)
        _, member = self.get("/calendar.ics/one.ics")
        assert member.count("BEGIN:VTIMEZONE") == 1
        assert "X-LIC-LOCATION:Europe/Paris" not in member
        assert "DTSTART;TZID=Europe/Paris:19980701T120000" in member

    def test_put_whole_calendar_placeholder_timezone(self) -> None:
        """Leave a timezone without observances to the native behavior."""
        calendar = ("BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//Example//Test//EN\n"
                    "BEGIN:VTIMEZONE\nTZID:Europe/Paris\n"
                    "X-LIC-LOCATION:Europe/Paris\nEND:VTIMEZONE\n"
                    "BEGIN:VEVENT\nUID:one\nDTSTAMP:20250101T000000Z\n"
                    "DTSTART;TZID=Europe/Paris:19980701T120000\nEND:VEVENT\n"
                    "END:VCALENDAR\n")
        # vobject 0.9.8 and 0.9.9 reject this placeholder during parsing.
        if utils.package_version("vobject") in ("0.9.8", "0.9.9"):
            self.put("/calendar.ics/", calendar, check=400)
            return
        self.put("/calendar.ics/", calendar)
        _, member = self.get("/calendar.ics/one.ics")
        assert "X-LIC-LOCATION:Europe/Paris" not in member
        assert "DTSTART;TZID=Europe/Paris:19980701T120000" in member

    def test_put_whole_calendar_without_uids(self) -> None:
        """Create a whole calendar without UID."""
        event = get_file_content("event_multiple.ics")
        event = event.replace("UID:event\n", "").replace("UID:todo\n", "")
        assert "\nUID:" not in event
        self.put("/calendar.ics/", event)
        _, answer = self.get("/calendar.ics")
        uids = []
        for line in answer.split("\r\n"):
            if line.startswith("UID:"):
                uids.append(line[len("UID:"):])
        assert len(uids) == 2
        for i, uid1 in enumerate(uids):
            assert uid1
            for uid2 in uids[i + 1:]:
                assert uid1 != uid2

    def test_put_whole_calendar_case_sensitive_uids(self) -> None:
        """Create a whole calendar with case-sensitive UIDs."""
        events = get_file_content("event_multiple_case_sensitive_uids.ics")
        self.put("/calendar.ics/", events)
        _, answer = self.get("/calendar.ics/")
        assert "\r\nUID:event\r\n" in answer and "\r\nUID:EVENT\r\n" in answer

    def test_put_whole_addressbook(self) -> None:
        """Create and overwrite a whole addressbook."""
        contacts = get_file_content("contact_multiple.vcf")
        self.put("/contacts.vcf/", contacts)
        _, answer = self.get("/contacts.vcf/")
        assert answer is not None
        assert "\r\nUID:contact1\r\n" in answer
        assert "\r\nUID:contact2\r\n" in answer

    def test_put_whole_addressbook_without_uids(self) -> None:
        """Create a whole addressbook without UID."""
        contacts = get_file_content("contact_multiple.vcf")
        contacts = contacts.replace("UID:contact1\n", "").replace(
            "UID:contact2\n", "")
        assert "\nUID:" not in contacts
        self.put("/contacts.vcf/", contacts)
        _, answer = self.get("/contacts.vcf")
        uids = []
        for line in answer.split("\r\n"):
            if line.startswith("UID:"):
                uids.append(line[len("UID:"):])
        assert len(uids) == 2
        for i, uid1 in enumerate(uids):
            assert uid1
            for uid2 in uids[i + 1:]:
                assert uid1 != uid2

    def test_add_event_tz_dtend_only(self) -> None:
        """Add an event having TZ only on DTEND."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_issue1847_1.ics")
        path = "/calendar.ics/event_issue1847_1.ics"
        self.put(path, event)
        _, headers, answer = self.request("GET", path, check=200)

    def test_add_event_tz_dtstart_only(self) -> None:
        """Add an event having TZ only on DTSTART."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_issue1847_2.ics")
        path = "/calendar.ics/event_issue1847_2.ics"
        self.put(path, event)
        _, headers, answer = self.request("GET", path, check=200)

    def test_verify(self) -> None:
        """Verify the storage."""
        contacts = get_file_content("contact_multiple.vcf")
        self.put("/contacts.vcf/", contacts)
        events = get_file_content("event_multiple.ics")
        self.put("/calendar.ics/", events)
        s = storage.load(self.configuration)
        assert s.verify()

    def test_delete(self) -> None:
        """Delete an event."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        path = "/calendar.ics/event1.ics"
        self.put(path, event)
        _, responses = self.delete(path)
        assert responses[path] == 200
        _, answer = self.get("/calendar.ics/")
        assert "VEVENT" not in answer

    def test_mkcalendar(self) -> None:
        """Make a calendar."""
        self.mkcalendar("/calendar.ics/")
        _, answer = self.get("/calendar.ics/")
        assert "BEGIN:VCALENDAR" in answer
        assert "END:VCALENDAR" in answer

    @pytest.mark.parametrize("method, nested", [
        ("MKCALENDAR", True), ("MKCOL", True), ("MKCOL", False),
    ])
    def test_create_webcal_subscription(self, method: str, nested: bool) -> None:
        self.mkcol("/fixture/")
        path = "/fixture/subscription/"
        namespaces = (
            'xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav" '
            'xmlns:CS="http://calendarserver.org/ns/"')
        feed = "https://example.invalid/holidays.ics?a=a%2Bb&amp;b=2"
        root = "C:mkcalendar" if method == "MKCALENDAR" else "D:mkcol"
        source = f"<D:href>{feed}</D:href>" if nested else feed
        self.request(method, path, f"""\
<{root} {namespaces}><D:set><D:prop>
  <D:resourcetype><D:collection/><CS:subscribed/></D:resourcetype>
  <D:displayname>Holidays</D:displayname>
  <CS:source>{source}</CS:source>
</D:prop></D:set></{root}>""", check=201)
        propfind = f"""\
<D:propfind {namespaces}><D:prop>
  <D:resourcetype/><D:displayname/><CS:source/>
  <C:supported-calendar-component-set/>
</D:prop></D:propfind>"""
        _, responses = self.propfind("/fixture/", propfind, HTTP_DEPTH="1")
        response = responses[path]
        assert isinstance(response, dict)
        status, resource_type = response["D:resourcetype"]
        assert status == 200
        assert {element.tag for element in resource_type} == {
            xmlutils.make_clark("D:collection"),
            xmlutils.make_clark("CS:subscribed")}
        status, components = response["C:supported-calendar-component-set"]
        assert status == 200
        assert [(element.tag, element.get("name")) for element in components] == [
            (xmlutils.make_clark("C:comp"), "VEVENT")]
        _, properties = self.propfind(path, '<propfind xmlns="DAV:"><propname/></propfind>')
        property_names = properties[path]
        assert isinstance(property_names, dict)
        assert "C:supported-calendar-component-set" in property_names
        status, display_name = response["D:displayname"]
        assert status == 200 and display_name.text == "Holidays"
        status, source_property = response["CS:source"]
        assert status == 200
        assert source_property.findtext(xmlutils.make_clark("D:href")) == (
            "https://example.invalid/holidays.ics?a=a%2Bb&b=2")

    def test_proppatch_webcal_subscription_source(self) -> None:
        path = "/subscription/"
        namespaces = ('xmlns:D="DAV:" xmlns:CS="http://calendarserver.org/ns/" '
                      'xmlns:I="http://apple.com/ns/ical/"')
        self.mkcol(path, f"""\
<D:mkcol {namespaces}><D:set><D:prop>
  <D:resourcetype><D:collection/><CS:subscribed/></D:resourcetype>
  <CS:source>https://example.invalid/old.ics</CS:source>
</D:prop></D:set></D:mkcol>""")
        feed = "webcals://example.invalid/new.ics?filter=a%2Bb"
        _, responses = self.proppatch(path, f"""\
<D:propertyupdate {namespaces}><D:set><D:prop>
  <CS:source><D:href>{feed}</D:href></CS:source>
  <I:refreshrate>PT1H</I:refreshrate>
</D:prop></D:set></D:propertyupdate>""")
        response = responses[path]
        assert isinstance(response, dict) and response["CS:source"][0] == 200
        assert response["ICAL:refreshrate"][0] == 200
        self.proppatch(path, f"""\
<D:propertyupdate {namespaces}><D:set><D:prop>
  <CS:source><D:href>relative.ics</D:href></CS:source>
  <I:refreshrate>PT5M</I:refreshrate>
</D:prop></D:set></D:propertyupdate>""", check=400)
        _, responses = self.propfind(path, f"""\
<D:propfind {namespaces}><D:prop>
  <CS:source/><I:refreshrate/>
</D:prop></D:propfind>""")
        response = responses[path]
        assert isinstance(response, dict)
        status, source_property = response["CS:source"]
        assert status == 200 and source_property.findtext(xmlutils.make_clark("D:href")) == feed
        status, refresh = response["ICAL:refreshrate"]
        assert status == 200 and refresh.text == "PT1H"

    @pytest.mark.parametrize("source", [
        "",
        "<CS:source><D:href/></CS:source>",
        "<CS:source><D:href>https://example.invalid/</D:href><D:href/></CS:source>",
        "<CS:source><D:href>relative.ics</D:href></CS:source>",
        "<CS:source><D:href>//example.invalid/feed.ics</D:href></CS:source>",
        "<CS:source><D:href>https:///feed.ics</D:href></CS:source>",
        "<CS:source><D:href>https://example.invalid:bad/feed.ics</D:href></CS:source>",
        "<CS:source><D:href>https://example.invalid/my feed.ics</D:href></CS:source>",
        "<CS:source><D:href>file:///tmp/feed.ics</D:href></CS:source>",
    ])
    def test_mkcalendar_rejects_missing_or_malformed_webcal_source(self, source: str) -> None:
        self.mkcalendar("/subscription/", f"""\
<C:mkcalendar xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav"
              xmlns:CS="http://calendarserver.org/ns/">
  <D:set><D:prop>
    <D:resourcetype><D:collection/><CS:subscribed/></D:resourcetype>
    {source}
  </D:prop></D:set>
</C:mkcalendar>""", check=400)
        self.get("/subscription/", check=404)

    def test_mkcol_rejects_malformed_nested_webcal_source(self) -> None:
        self.mkcol("/subscription/", """\
<D:mkcol xmlns:D="DAV:" xmlns:CS="http://calendarserver.org/ns/">
  <D:set><D:prop>
    <D:resourcetype><D:collection/><CS:subscribed/></D:resourcetype>
    <CS:source><D:href/></CS:source>
  </D:prop></D:set>
</D:mkcol>""", check=400)
        self.get("/subscription/", check=404)

    def test_mkcalendar_overwrite(self) -> None:
        """Try to overwrite an existing calendar."""
        self.mkcalendar("/calendar.ics/")
        status, answer = self.mkcalendar("/calendar.ics/", check=None)
        assert status in (403, 409)
        xml = DefusedET.fromstring(answer)
        assert xml.tag == xmlutils.make_clark("D:error")
        assert xml.find(xmlutils.make_clark(
            "D:resource-must-be-null")) is not None

    def test_mkcalendar_intermediate(self) -> None:
        """Try make a calendar in a unmapped collection."""
        self.mkcalendar("/unmapped/calendar.ics/", check=409)

    def test_mkcol(self) -> None:
        """Make a collection."""
        self.mkcol("/user/")

    def test_mkcol_overwrite(self) -> None:
        """Try to overwrite an existing collection."""
        self.mkcol("/user/")
        self.mkcol("/user/", check=405)

    def test_mkcol_intermediate(self) -> None:
        """Try make a collection in a unmapped collection."""
        self.mkcol("/unmapped/user/", check=409)

    def test_mkcol_make_calendar(self) -> None:
        """Make a calendar with additional props."""
        mkcol_make_calendar = get_file_content("mkcol_make_calendar.xml")
        self.mkcol("/calendar.ics/", mkcol_make_calendar)
        _, answer = self.get("/calendar.ics/")
        assert answer is not None
        assert "BEGIN:VCALENDAR" in answer
        assert "END:VCALENDAR" in answer
        # Read additional properties
        propfind = get_file_content("propfind_calendar_color.xml")
        _, responses = self.propfind("/calendar.ics/", propfind)
        response = responses["/calendar.ics/"]
        assert not isinstance(response, int) and len(response) == 1
        status, prop = response["ICAL:calendar-color"]
        assert status == 200 and prop.text == "#BADA55"

    def test_move(self) -> None:
        """Move a item."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        path1 = "/calendar.ics/event1.ics"
        path2 = "/calendar.ics/event2.ics"
        self.put(path1, event)
        self.request("MOVE", path1, check=201,
                     HTTP_DESTINATION="http://127.0.0.1/"+path2)
        self.get(path1, check=404)
        self.get(path2)

    def test_move_collection(self) -> None:
        """Rename a calendar."""
        self.mkcol("/user/")
        self.mkcalendar("/user/calendar.ics/")
        self.put("/user/calendar.ics/event1.ics", get_file_content("event1.ics"))
        self.request("MOVE", "/user/calendar.ics/", check=201,
                     HTTP_DESTINATION="http://127.0.0.1/user/renamed.ics/")
        self.get("/user/calendar.ics/", check=404)
        self.get("/user/renamed.ics/event1.ics")

    def test_move_collection_rejected(self) -> None:
        """Invalid collection moves."""
        self.mkcol("/user/")
        self.mkcalendar("/user/a.ics/")
        self.mkcalendar("/user/b.ics/")
        # destination exists
        self.request("MOVE", "/user/a.ics/", check=412,
                     HTTP_DESTINATION="http://127.0.0.1/user/b.ics/")
        # destination parent missing
        self.request("MOVE", "/user/a.ics/", check=409,
                     HTTP_DESTINATION="http://127.0.0.1/nobody/a.ics/")
        # destination inside a calendar
        self.request("MOVE", "/user/a.ics/", check=403,
                     HTTP_DESTINATION="http://127.0.0.1/user/b.ics/a.ics/")
        self.get("/user/a.ics/")

    def test_move_collection_forbidden_by_rights(self) -> None:
        """Moving a collection needs the same permission as deleting it."""
        self.mkcalendar("/test-forbid-delete/")
        self.request("MOVE", "/test-forbid-delete/", check=401,
                     HTTP_DESTINATION="http://127.0.0.1/test-moved/")
        self.get("/test-forbid-delete/")

    def test_move_unicode(self) -> None:
        """Move a item."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        path1 = "/calendar.ics/event😀1.ics"
        path2 = "/calendar.ics/event😁2.ics"
        if not pathutils.path_supports_unicode(self.colpath):
            check_put = 400
            check_move = 400
            check_get1 = 400
            check_get2 = 400
        else:
            check_put = 201
            check_move = 201
            check_get1 = 200
            check_get2 = 404
        self.put(path1, event, check=check_put)
        self.get(path1, check=check_get1)
        self.get(path2, check=check_get2)
        self.request("MOVE", path1, check=check_move,
                     HTTP_DESTINATION="http://127.0.0.1/"+path2)
        self.get(path1, check=check_get2)
        self.get(path2, check=check_get1)

    def test_move_letter_unicode_dst_reject(self) -> None:
        """Move a item."""
        self.configure({"server": {"validate_path_value": "unicode-letter"}})
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        path1 = "/calendar.ics/event1.ics"
        path2 = "/calendar.ics/event😁2.ics"
        self.put(path1, event)
        self.request("MOVE", path1, check=400,
                     HTTP_DESTINATION="http://127.0.0.1/"+path2)
        self.get(path1, check=200)
        self.get(path2, check=400)

    def test_move_letter_unicode_dst_pass(self) -> None:
        """Move a item."""
        self.configure({"server": {"validate_path_value": "unicode-letter"}})
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        path1 = "/calendar.ics/event1.ics"
        path2 = "/calendar.ics/event2.ics"
        self.put(path1, event)
        self.request("MOVE", path1, check=201,
                     HTTP_DESTINATION="http://127.0.0.1/"+path2)
        self.get(path1, check=404)
        self.get(path2, check=200)

    @pytest.mark.parametrize("validate_type", ["no-unicode", "unicode-none"])
    def test_mkcalendar_no_unicode(self, validate_type: str) -> None:
        """Create a calendar with and without chars above U+00FF."""
        self.configure({"server": {"validate_path_value": validate_type}})
        self.mkcalendar("/日本.ics/", check=400)
        self.propfind("/日本.ics/", check=400)
        # first char above U+00FF
        self.mkcalendar("/x\u0100.ics/", check=400)
        self.mkcalendar("/calendar.ics/", check=201)
        self.propfind("/calendar.ics/", check=207)
        if pathutils.path_supports_unicode(self.colpath):
            # Latin-1 chars up to U+00FF are permitted
            self.mkcalendar("/caf\u00e9.ics/", check=201)
            self.mkcalendar("/x\u00ff.ics/", check=201)
            self.propfind("/x\u00ff.ics/", check=207)

    @pytest.mark.parametrize("option", [
        "validate_user_value", "validate_path_value"])
    @pytest.mark.parametrize("validate_type", [
        "unicode-none", "no-unicode", None])
    def test_validate_value_alias_warning(self, option: str,
                                          validate_type: Optional[str],
                                          caplog) -> None:
        """Former spelling is reported on start, once and only for it."""
        caplog.set_level(logging.WARNING)
        caplog.clear()
        if validate_type is None:
            self.configure({})
        else:
            self.configure({"server": {option: validate_type}})
        messages = [message for message in caplog.messages
                    if "former spelling" in message]
        if validate_type == "unicode-none":
            assert len(messages) == 1
            assert ("[server] %s = 'unicode-none' is the former spelling of 'no-unicode'" % option) in messages[0]
            assert "names with characters above U+00FF are refused now" in messages[0]
        else:
            assert messages == []

    @pytest.mark.parametrize("validate_type", ["no-unicode", "unicode-none"])
    def test_move_no_unicode_dst_reject(self, validate_type: str) -> None:
        """Move a item."""
        self.configure({"server": {"validate_path_value": validate_type}})
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        path1 = "/calendar.ics/event1.ics"
        path2 = "/calendar.ics/event日2.ics"
        self.put(path1, event)
        self.request("MOVE", path1, check=400,
                     HTTP_DESTINATION="http://127.0.0.1/"+path2)
        self.get(path1, check=200)
        self.get(path2, check=400)

    @pytest.mark.parametrize("validate_type", ["no-unicode", "unicode-none"])
    def test_move_no_unicode_dst_pass(self, validate_type: str) -> None:
        """Move a item."""
        self.configure({"server": {"validate_path_value": validate_type}})
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        path1 = "/calendar.ics/event1.ics"
        path2 = "/calendar.ics/event2.ics"
        self.put(path1, event)
        self.request("MOVE", path1, check=201,
                     HTTP_DESTINATION="http://127.0.0.1/"+path2)
        self.get(path1, check=404)
        self.get(path2, check=200)

    def test_move_strict_unicode_dst(self) -> None:
        """Move a item."""
        self.configure({"server": {"validate_path_value": "strict"}})
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        path1 = "/calendar.ics/event1.ics"
        path2 = "/calendar.ics/event😁2.ics"
        self.put(path1, event)
        self.request("MOVE", path1, check=400,
                     HTTP_DESTINATION="http://127.0.0.1/"+path2)
        self.get(path1, check=200)
        self.get(path2, check=400)

    def test_move_strict_unicode_src(self) -> None:
        """Move a item."""
        self.configure({"server": {"validate_path_value": "strict"}})
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        path1 = "/calendar.ics/event😀1.ics"
        path2 = "/calendar.ics/event2.ics"
        self.put(path1, event, check=400)
        self.request("MOVE", path1, check=400,
                     HTTP_DESTINATION="http://127.0.0.1/"+path2)
        self.get(path1, check=400)
        self.get(path2, check=404)

    def test_move_between_collections(self) -> None:
        """Move a item."""
        self.mkcalendar("/calendar1.ics/")
        self.mkcalendar("/calendar2.ics/")
        event = get_file_content("event1.ics")
        path1 = "/calendar1.ics/event1.ics"
        path2 = "/calendar2.ics/event2.ics"
        self.put(path1, event)
        self.request("MOVE", path1, check=201,
                     HTTP_DESTINATION="http://127.0.0.1/"+path2)
        self.get(path1, check=404)
        self.get(path2)

    def test_move_between_collections_with_at_native(self) -> None:
        """Move a item."""
        self.mkcalendar("/calendar1@domain.ics/")
        self.mkcalendar("/calendar2@domain.ics/")
        event = get_file_content("event1.ics")
        path1 = "/calendar1@domain.ics/event1.ics"
        path2 = "/calendar2@domain.ics/event2.ics"
        self.put(path1, event)
        self.request("MOVE", path1, check=201,
                     HTTP_DESTINATION="http://127.0.0.1/"+path2)
        self.get(path1, check=404)
        self.get(path2)

    def test_move_between_collections_with_at_encoded(self) -> None:
        """Move a item."""
        self.mkcalendar("/calendar1@domain.ics/")
        self.mkcalendar("/calendar2@domain.ics/")
        event = get_file_content("event1.ics")
        path1 = "/calendar1@domain.ics/event1.ics"
        path2 = "/calendar2@domain.ics/event2.ics"
        path2_encoded = urllib.parse.quote(path2)
        self.put(path1, event)
        self.request("MOVE", path1, check=201,
                     HTTP_DESTINATION="http://127.0.0.1/"+path2_encoded)
        self.get(path1, check=404)
        self.get(path2)

    def test_move_between_collections_duplicate_uid(self) -> None:
        """Move a item to a collection which already contains the UID."""
        self.mkcalendar("/calendar1.ics/")
        self.mkcalendar("/calendar2.ics/")
        event = get_file_content("event1.ics")
        path1 = "/calendar1.ics/event1.ics"
        path2 = "/calendar2.ics/event2.ics"
        self.put(path1, event)
        self.put("/calendar2.ics/event1.ics", event)
        status, _, answer = self.request(
            "MOVE", path1, HTTP_DESTINATION="http://127.0.0.1/"+path2)
        assert status in (403, 409)
        xml = DefusedET.fromstring(answer)
        assert xml.tag == xmlutils.make_clark("D:error")
        assert xml.find(xmlutils.make_clark("C:no-uid-conflict")) is not None

    def test_move_between_collections_overwrite(self) -> None:
        """Move a item to a collection which already contains the item."""
        self.mkcalendar("/calendar1.ics/")
        self.mkcalendar("/calendar2.ics/")
        event = get_file_content("event1.ics")
        path1 = "/calendar1.ics/event1.ics"
        path2 = "/calendar2.ics/event1.ics"
        self.put(path1, event)
        self.put(path2, event)
        self.request("MOVE", path1, check=412,
                     HTTP_DESTINATION="http://127.0.0.1/"+path2)
        self.request("MOVE", path1, check=204, HTTP_OVERWRITE="T",
                     HTTP_DESTINATION="http://127.0.0.1/"+path2)

    def test_move_between_collections_overwrite_uid_conflict(self) -> None:
        """Move an item to a collection which already contains the item with
           a different UID."""
        self.mkcalendar("/calendar1.ics/")
        self.mkcalendar("/calendar2.ics/")
        event1 = get_file_content("event1.ics")
        event2 = get_file_content("event2.ics")
        path1 = "/calendar1.ics/event1.ics"
        path2 = "/calendar2.ics/event2.ics"
        self.put(path1, event1)
        self.put(path2, event2)
        status, _, answer = self.request(
            "MOVE", path1, HTTP_OVERWRITE="T",
            HTTP_DESTINATION="http://127.0.0.1/"+path2)
        assert status in (403, 409)
        xml = DefusedET.fromstring(answer)
        assert xml.tag == xmlutils.make_clark("D:error")
        assert xml.find(xmlutils.make_clark("C:no-uid-conflict")) is not None

    def test_head(self) -> None:
        _, headers, answer = self.request("HEAD", "/", check=302)
        assert int(headers.get("Content-Length", "0")) > 0 and not answer

    def test_a_response_without_a_body_yields_a_chunk(self) -> None:
        """A bodyless response yields one empty chunk, not an empty iterable.

        A WSGI application may return an empty iterable, but hypercorn's wrapper sends
        `http.response.start` with the first chunk and drops the head when there is none, so
        the request fails as `UnexpectedMessageError` and the client gets a 500 (#2445). Every
        answer built from `None` takes this path: HEAD, 204, 201 and OPTIONS.

        """
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        self.put("/calendar.ics/event1.ics", event)
        event2 = get_file_content("event2.ics")
        for method, path, data, kwargs, expected in (
                ("HEAD", "/calendar.ics/event1.ics", None, {}, 200),
                ("OPTIONS", "/", None, {}, 200),
                ("PUT", "/calendar.ics/event1.ics", event, {"http_if_match": "*"}, 204),
                ("PUT", "/calendar.ics/event2.ics", event2, {}, 201)):
            status: List[int] = []
            headers: List[Dict[str, str]] = []

            def start_response(status_: str, headers_: List[Tuple[str, str]]) -> None:
                status.append(int(status_.split()[0]))
                headers.append(dict(headers_))
            answers = list(self.application(
                self.request_environ(method, path, data, **kwargs), start_response))
            assert answers == [b""]
            assert status == [expected]
            if method == "HEAD":
                assert int(headers[0].get("Content-Length", "0")) > 0
                assert "ETag" in headers[0]

    def test_options(self) -> None:
        _, headers, _ = self.request("OPTIONS", "/", check=200)
        assert "calendarserver-subscribed" in {token.strip() for token in headers["DAV"].split(",")}

    def test_server_error_delay_basic(self) -> None:
        """Trigger a server error and check delay."""
        delay = .3
        delay_min = delay * 0.9  # no random jitter during test
        delay_max = delay + 0.2  # no random jitter during test
        if sys.platform == "darwin" or sys.platform == "win32":  # no reliable sleep times
            delay_max = delay_max * 2

        self.configure({"server": {"delay_on_error": delay}})
        os.environ["PYTEST_RADICALE_RAISE_GENERIC_ERROR"] = "1"
        time_begin = datetime.datetime.now()
        _, headers, answer = self.request("OPTIONS", "/", check=500)
        time_end = datetime.datetime.now()
        time_delta = (time_end - time_begin).total_seconds()
        assert time_delta > delay_min
        assert time_delta < delay_max
        del os.environ["PYTEST_RADICALE_RAISE_GENERIC_ERROR"]

    def test_delete_collection(self) -> None:
        """Delete a collection."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        self.put("/calendar.ics/event1.ics", event)
        _, responses = self.delete("/calendar.ics/")
        assert responses["/calendar.ics/"] == 200
        self.get("/calendar.ics/", check=404)

    def test_delete_collection_global_forbid_base(self) -> None:
        """Delete a collection (expect forbidden)."""
        self.configure({"rights": {"permit_delete_collection": False}})
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        self.put("/calendar.ics/event1.ics", event)
        _, responses = self.delete("/calendar.ics/", check=401)
        self.get("/calendar.ics/", check=200)

    def test_delete_collection_global_forbid_delay(self) -> None:
        """Delete a collection (expect forbidden, check delay)."""
        delay = .3
        delay_min = delay * 0.9  # no random jitter during test
        delay_max = delay + 0.2  # no random jitter during test
        if sys.platform == "darwin" or sys.platform == "win32":  # no reliable sleep times
            delay_max = delay_max * 2

        self.configure({"rights": {"permit_delete_collection": False}, "auth": {"delay": delay}})
        self.mkcalendar("/calendar.ics/")
        time_begin = datetime.datetime.now()
        _, responses = self.delete("/calendar.ics/", check=401)
        time_end = datetime.datetime.now()
        time_delta = (time_end - time_begin).total_seconds()
        assert time_delta > delay_min
        assert time_delta < delay_max

    def test_delete_collection_global_forbid_explicit_permit(self) -> None:
        """Delete a collection with permitted path (expect permit)."""
        self.configure({"rights": {"permit_delete_collection": False}})
        self.mkcalendar("/test-permit-delete/")
        event = get_file_content("event1.ics")
        self.put("/test-permit-delete/event1.ics", event)
        _, responses = self.delete("/test-permit-delete/", check=200)
        self.get("/test-permit-delete/", check=404)

    def test_delete_collection_global_permit_explicit_forbid(self) -> None:
        """Delete a collection with permitted path (expect forbid)."""
        self.configure({"rights": {"permit_delete_collection": True}})
        self.mkcalendar("/test-forbid-delete/")
        event = get_file_content("event1.ics")
        self.put("/test-forbid-delete/event1.ics", event)
        _, responses = self.delete("/test-forbid-delete/", check=401)
        self.get("/test-forbid-delete/", check=200)

    def test_delete_root_collection(self) -> None:
        """Delete the root collection."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        self.put("/event1.ics", event)
        self.put("/calendar.ics/event1.ics", event)
        _, responses = self.delete("/")
        assert len(responses) == 1 and responses["/"] == 200
        self.get("/calendar.ics/", check=404)
        self.get("/event1.ics", 404)

    def test_overwrite_collection_global_forbid(self) -> None:
        """Overwrite a collection (expect forbid)."""
        self.configure({"rights": {"permit_overwrite_collection": False}})
        event = get_file_content("event1.ics")
        self.put("/calender.ics/", event, check=401)

    def test_overwrite_collection_global_forbid_explict_permit(self) -> None:
        """Overwrite a collection with permitted path (expect permit)."""
        self.configure({"rights": {"permit_overwrite_collection": False}})
        event = get_file_content("event1.ics")
        self.put("/test-permit-overwrite/", event, check=201)

    def test_overwrite_collection_global_permit(self) -> None:
        """Overwrite a collection (expect permit)."""
        self.configure({"rights": {"permit_overwrite_collection": True}})
        event = get_file_content("event1.ics")
        self.put("/calender.ics/", event, check=201)

    def test_overwrite_collection_global_permit_explict_forbid(self) -> None:
        """Overwrite a collection with forbidden path (expect forbid)."""
        self.configure({"rights": {"permit_overwrite_collection": True}})
        event = get_file_content("event1.ics")
        self.put("/test-forbid-overwrite/", event, check=401)

    def test_propfind(self) -> None:
        calendar_path = "/calendar.ics/"
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        event_path = posixpath.join(calendar_path, "event.ics")
        self.put(event_path, event)
        _, responses = self.propfind("/", HTTP_DEPTH="1")
        assert len(responses) == 2
        assert "/" in responses and calendar_path in responses
        _, responses = self.propfind(calendar_path, HTTP_DEPTH="1")
        assert len(responses) == 2
        assert calendar_path in responses and event_path in responses

    def test_propfind_propname(self) -> None:
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        self.put("/calendar.ics/event.ics", event)
        propfind = get_file_content("propname.xml")
        _, responses = self.propfind("/calendar.ics/", propfind)
        response = responses["/calendar.ics/"]
        assert not isinstance(response, int)
        status, prop = response["D:sync-token"]
        assert status == 200 and not prop.text
        _, responses = self.propfind("/calendar.ics/event.ics", propfind)
        response = responses["/calendar.ics/event.ics"]
        assert not isinstance(response, int)
        status, prop = response["D:getetag"]
        assert status == 200 and not prop.text

    def test_propfind_vcalendar_allprop(self) -> None:
        self.configure({"logging": {"limit_content": 5000}})
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        self.put("/calendar.ics/event.ics", event)
        propfind = get_file_content("allprop.xml")
        _, responses = self.propfind("/calendar.ics/", propfind)
        response = responses["/calendar.ics/"]
        assert not isinstance(response, int)
        status, prop = response["D:sync-token"]
        assert status == 200 and prop.text
        assert "C:max-resource-size" not in response
        assert "C:supported-calendar-component-set" in response
        assert "CR:supported-address-data" not in response
        assert "D:resourcetype" in response
        status, resourcetype = response["D:resourcetype"]
        resourcetypes = resourcetype.find(xmlutils.make_clark("C:calendar"))
        assert resourcetypes is not None
        assert "{urn:ietf:params:xml:ns:caldav}calendar" in resourcetypes.tag
        assert "{urn:ietf:params:xml:ns:carddav}addressbook" not in resourcetypes.tag
        status, sup_cal_comp_set = response["C:supported-calendar-component-set"]
        sup_cal_comp_sets = sup_cal_comp_set.findall(xmlutils.make_clark("C:comp"))
        comp_attr = []
        for comp in sup_cal_comp_sets:
            comp_attr.append(comp.attrib)
            logging.debug("comp: %r", comp.attrib)
        assert {'name': 'VEVENT'} in comp_attr
        assert {'name': 'VTODO'} in comp_attr
        assert {'name': 'VJOURNAL'} in comp_attr
        _, responses = self.propfind("/calendar.ics/event.ics", propfind)
        response = responses["/calendar.ics/event.ics"]
        assert not isinstance(response, int)
        status, prop = response["D:getetag"]
        assert status == 200 and prop.text
        assert "C:max-resource-size" not in response
        _, responses = self.propfind("/calendar.ics/event-not-exists.ics", propfind, check=404)

    def test_propfind_vaddressbook_allprop(self) -> None:
        self.configure({"logging": {"limit_content": 5000}})
        self.create_addressbook("/addressbook.vcf/")
        contact = get_file_content("contact1.vcf")
        self.put("/addressbook.vcf/contact1.vcf", contact)
        propfind = get_file_content("allprop.xml")
        _, responses = self.propfind("/addressbook.vcf/", propfind)
        response = responses["/addressbook.vcf/"]
        assert not isinstance(response, int)
        status, prop = response["D:sync-token"]
        assert status == 200 and prop.text
        assert "C:max-resource-size" not in response
        assert "C:supported-calendar-component-set" not in response
        assert "CR:supported-address-data" in response
        assert "D:resourcetype" in response
        status, resourcetype = response["D:resourcetype"]
        resourcetypes = resourcetype.find(xmlutils.make_clark("CR:addressbook"))
        assert resourcetypes is not None
        assert "{urn:ietf:params:xml:ns:carddav}addressbook" in resourcetypes.tag
        assert "{urn:ietf:params:xml:ns:caldav}calendar" not in resourcetypes.tag
        _, responses = self.propfind("/addressbook.vcf/contact1.vcf", propfind)
        response = responses["/addressbook.vcf/contact1.vcf"]
        assert not isinstance(response, int)
        status, prop = response["D:getetag"]
        assert status == 200 and prop.text
        assert "C:max-resource-size" not in response

    def test_propfind_nonexistent(self) -> None:
        """Read a property that does not exist."""
        self.mkcalendar("/calendar.ics/")
        propfind = get_file_content("propfind_calendar_color.xml")
        _, responses = self.propfind("/calendar.ics/", propfind)
        response = responses["/calendar.ics/"]
        assert not isinstance(response, int) and len(response) == 1
        status, prop = response["ICAL:calendar-color"]
        assert status == 404 and not prop.text

    def test_propfind_max_resource_size(self) -> None:
        """Read property C:max-resource-size"""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        self.put("/calendar.ics/event.ics", event)
        _, responses = self.propfind("/calendar.ics/", """\
<?xml version="1.0"?>
 <propfind xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
   <prop>
     <C:max-resource-size />
   </prop>
 </propfind>""")
        response = responses["/calendar.ics/"]
        assert not isinstance(response, int)
        status, prop = response["C:max-resource-size"]
        assert status == 200 and prop.text

    def test_propfind_getctag(self) -> None:
        """Read property CS:getctag"""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        self.put("/calendar.ics/event.ics", event)
        _, responses = self.propfind("/calendar.ics/", """\
<?xml version="1.0"?>
<propfind xmlns="DAV:" xmlns:CS="http://calendarserver.org/ns/">
  <prop>
    <CS:getctag />
  </prop>
</propfind>""")
        response = responses["/calendar.ics/"]
        assert not isinstance(response, int)
        status, prop = response["CS:getctag"]
        assert status == 200 and prop.text

    def test_propfind_getctag_create_delete(self) -> None:
        """CS:getctag must not return to an earlier value when an item is
        created and deleted again (the collection returns to an earlier
        state). Clients that cached the earlier value would otherwise miss
        the deletion."""
        calendar_path = "/calendar.ics/"
        self.mkcalendar(calendar_path)

        def getctag() -> str:
            _, responses = self.propfind(calendar_path, """\
<?xml version="1.0"?>
<propfind xmlns="DAV:" xmlns:CS="http://calendarserver.org/ns/">
  <prop>
    <CS:getctag />
  </prop>
</propfind>""")
            response = responses[calendar_path]
            assert not isinstance(response, int)
            status, prop = response["CS:getctag"]
            assert status == 200 and prop.text
            return prop.text

        ctag_before = getctag()
        event = get_file_content("event1.ics")
        event_path = posixpath.join(calendar_path, "event.ics")
        self.put(event_path, event)
        ctag_created = getctag()
        assert ctag_created != ctag_before
        self.delete(event_path)
        ctag_deleted = getctag()
        assert ctag_deleted != ctag_created
        if not self.full_sync_token_support:
            return
        assert ctag_deleted != ctag_before

    def test_propfind_supported_address_data(self) -> None:
        """Read property CR:supported-address-data on addressbook"""
        self.create_addressbook("/addressbook.vcf/")
        contact = get_file_content("contact1.vcf")
        self.put("/addressbook.vcf/contact.vcf", contact)
        _, responses = self.propfind("/addressbook.vcf/", """\
<?xml version="1.0"?>
<propfind xmlns="DAV:" xmlns:CR="urn:ietf:params:xml:ns:carddav">
  <prop>
    <CR:supported-address-data />
  </prop>
</propfind>""")
        response = responses["/addressbook.vcf/"]
        assert not isinstance(response, int)
        status, prop = response["CR:supported-address-data"]
        assert status == 200
        # Should have at least one address-data-type element
        address_data_types = prop.findall(
            xmlutils.make_clark("CR:address-data-type"))
        assert len(address_data_types) >= 1
        # Check that 3.0 is always supported
        versions = [e.get("version") for e in address_data_types]
        assert "3.0" in versions
        # Check content-type is text/vcard for all
        for e in address_data_types:
            assert e.get("content-type") == "text/vcard"
        # If vobject >= 1.0.0, should also support 4.0
        if utils.vobject_supports_vcard4():
            assert "4.0" in versions
            # vCard 4.0 should be listed first (preferred)
            assert versions[0] == "4.0"

    def test_propfind_supported_address_data_on_calendar(self) -> None:
        """Read property CR:supported-address-data on calendar (should 404)"""
        self.mkcalendar("/calendar.ics/")
        _, responses = self.propfind("/calendar.ics/", """\
<?xml version="1.0"?>
<propfind xmlns="DAV:" xmlns:CR="urn:ietf:params:xml:ns:carddav">
  <prop>
    <CR:supported-address-data />
  </prop>
</propfind>""")
        response = responses["/calendar.ics/"]
        assert not isinstance(response, int)
        status, prop = response["CR:supported-address-data"]
        assert status == 404

    def test_proppatch(self) -> None:
        """Set/Remove a property and read it back."""
        self.mkcalendar("/calendar.ics/")
        proppatch = get_file_content("proppatch_set_calendar_color.xml")
        _, responses = self.proppatch("/calendar.ics/", proppatch)
        response = responses["/calendar.ics/"]
        assert not isinstance(response, int) and len(response) == 1
        status, prop = response["ICAL:calendar-color"]
        assert status == 200 and not prop.text
        # Read property back
        propfind = get_file_content("propfind_calendar_color.xml")
        _, responses = self.propfind("/calendar.ics/", propfind)
        response = responses["/calendar.ics/"]
        assert not isinstance(response, int) and len(response) == 1
        status, prop = response["ICAL:calendar-color"]
        assert status == 200 and prop.text == "#BADA55"
        propfind = get_file_content("allprop.xml")
        _, responses = self.propfind("/calendar.ics/", propfind)
        response = responses["/calendar.ics/"]
        assert not isinstance(response, int)
        status, prop = response["ICAL:calendar-color"]
        assert status == 200 and prop.text == "#BADA55"
        # Remove property
        proppatch = get_file_content("proppatch_remove_calendar_color.xml")
        _, responses = self.proppatch("/calendar.ics/", proppatch)
        response = responses["/calendar.ics/"]
        assert not isinstance(response, int) and len(response) == 1
        status, prop = response["ICAL:calendar-color"]
        assert status == 200 and not prop.text
        # Read property back
        propfind = get_file_content("propfind_calendar_color.xml")
        _, responses = self.propfind("/calendar.ics/", propfind)
        response = responses["/calendar.ics/"]
        assert not isinstance(response, int) and len(response) == 1
        status, prop = response["ICAL:calendar-color"]
        assert status == 404

    def test_proppatch_multiple1(self) -> None:
        """Set/Remove a multiple properties and read them back."""
        self.mkcalendar("/calendar.ics/")
        propfind = get_file_content("propfind_multiple.xml")
        proppatch = get_file_content("proppatch_set_multiple1.xml")
        _, responses = self.proppatch("/calendar.ics/", proppatch)
        response = responses["/calendar.ics/"]
        assert not isinstance(response, int) and len(response) == 2
        status, prop = response["ICAL:calendar-color"]
        assert status == 200 and not prop.text
        status, prop = response["C:calendar-description"]
        assert status == 200 and not prop.text
        # Read properties back
        _, responses = self.propfind("/calendar.ics/", propfind)
        response = responses["/calendar.ics/"]
        assert not isinstance(response, int) and len(response) == 2
        status, prop = response["ICAL:calendar-color"]
        assert status == 200 and prop.text == "#BADA55"
        status, prop = response["C:calendar-description"]
        assert status == 200 and prop.text == "test"
        # Remove properties
        proppatch = get_file_content("proppatch_remove_multiple1.xml")
        _, responses = self.proppatch("/calendar.ics/", proppatch)
        response = responses["/calendar.ics/"]
        assert not isinstance(response, int) and len(response) == 2
        status, prop = response["ICAL:calendar-color"]
        assert status == 200 and not prop.text
        status, prop = response["C:calendar-description"]
        assert status == 200 and not prop.text
        # Read properties back
        _, responses = self.propfind("/calendar.ics/", propfind)
        response = responses["/calendar.ics/"]
        assert not isinstance(response, int) and len(response) == 2
        status, prop = response["ICAL:calendar-color"]
        assert status == 404
        status, prop = response["C:calendar-description"]
        assert status == 404

    def test_proppatch_multiple2(self) -> None:
        """Set/Remove a multiple properties and read them back."""
        self.mkcalendar("/calendar.ics/")
        propfind = get_file_content("propfind_multiple.xml")
        proppatch = get_file_content("proppatch_set_multiple2.xml")
        _, responses = self.proppatch("/calendar.ics/", proppatch)
        response = responses["/calendar.ics/"]
        assert not isinstance(response, int) and len(response) == 2
        status, prop = response["ICAL:calendar-color"]
        assert status == 200 and not prop.text
        status, prop = response["C:calendar-description"]
        assert status == 200 and not prop.text
        # Read properties back
        _, responses = self.propfind("/calendar.ics/", propfind)
        response = responses["/calendar.ics/"]
        assert not isinstance(response, int) and len(response) == 2
        assert len(response) == 2
        status, prop = response["ICAL:calendar-color"]
        assert status == 200 and prop.text == "#BADA55"
        status, prop = response["C:calendar-description"]
        assert status == 200 and prop.text == "test"
        # Remove properties
        proppatch = get_file_content("proppatch_remove_multiple2.xml")
        _, responses = self.proppatch("/calendar.ics/", proppatch)
        response = responses["/calendar.ics/"]
        assert not isinstance(response, int) and len(response) == 2
        status, prop = response["ICAL:calendar-color"]
        assert status == 200 and not prop.text
        status, prop = response["C:calendar-description"]
        assert status == 200 and not prop.text
        # Read properties back
        _, responses = self.propfind("/calendar.ics/", propfind)
        response = responses["/calendar.ics/"]
        assert not isinstance(response, int) and len(response) == 2
        status, prop = response["ICAL:calendar-color"]
        assert status == 404
        status, prop = response["C:calendar-description"]
        assert status == 404

    def test_proppatch_set_and_remove(self) -> None:
        """Set and remove multiple properties in single request."""
        self.mkcalendar("/calendar.ics/")
        propfind = get_file_content("propfind_multiple.xml")
        # Prepare
        proppatch = get_file_content("proppatch_set_multiple1.xml")
        self.proppatch("/calendar.ics/", proppatch)
        # Remove and set properties in single request
        proppatch = get_file_content("proppatch_set_and_remove.xml")
        _, responses = self.proppatch("/calendar.ics/", proppatch)
        response = responses["/calendar.ics/"]
        assert not isinstance(response, int) and len(response) == 2
        status, prop = response["ICAL:calendar-color"]
        assert status == 200 and not prop.text
        status, prop = response["C:calendar-description"]
        assert status == 200 and not prop.text
        # Read properties back
        _, responses = self.propfind("/calendar.ics/", propfind)
        response = responses["/calendar.ics/"]
        assert not isinstance(response, int) and len(response) == 2
        status, prop = response["ICAL:calendar-color"]
        assert status == 404
        status, prop = response["C:calendar-description"]
        assert status == 200 and prop.text == "test2"

    def test_put_whole_calendar_multiple_events_with_same_uid(self) -> None:
        """Add two events with the same UID."""
        self.put("/calendar.ics/", get_file_content("event2.ics"))
        _, responses = self.report("/calendar.ics/", """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop xmlns:D="DAV:">
        <D:getetag/>
    </D:prop>
</C:calendar-query>""")
        assert len(responses) == 1
        response = responses["/calendar.ics/event2.ics"]
        assert not isinstance(response, int)
        status, prop = response["D:getetag"]
        assert status == 200 and prop.text
        _, answer = self.get("/calendar.ics/")
        assert answer.count("BEGIN:VEVENT") == 2

    def _test_filter(self, filters: Iterable[str], kind: str = "event",
                     test: Optional[str] = None, items: Iterable[int] = (1,)
                     ) -> List[str]:
        filter_template = "<C:filter>%s</C:filter>"
        create_collection_fn: Callable[[str], Any]
        if kind in ("event", "journal", "todo", "valarm"):
            create_collection_fn = self.mkcalendar
            path = "/calendar.ics/"
            filename_template = "%s%d.ics"
            namespace = "urn:ietf:params:xml:ns:caldav"
            report = "calendar-query"
        elif kind == "contact":
            create_collection_fn = self.create_addressbook
            if test:
                filter_template = '<C:filter test="%s">%%s</C:filter>' % test
            path = "/contacts.vcf/"
            filename_template = "%s%d.vcf"
            namespace = "urn:ietf:params:xml:ns:carddav"
            report = "addressbook-query"
        else:
            raise ValueError("Unsupported kind: %r" % kind)
        status, _, = self.delete(path, check=None)
        assert status in (200, 404)
        create_collection_fn(path)
        logging.warning("Upload items %r", items)
        for i in items:
            logging.warning("Upload %d", i)
            filename = filename_template % (kind, i)
            event = get_file_content(filename)
            self.put(posixpath.join(path, filename), event)
        logging.warning("Upload items finished")
        filters_text = "".join(filter_template % f for f in filters)
        _, responses = self.report(path, """\
<?xml version="1.0" encoding="utf-8" ?>
<C:{1} xmlns:C="{0}">
    <D:prop xmlns:D="DAV:">
        <D:getetag/>
    </D:prop>
    {2}
</C:{1}>""".format(namespace, report, filters_text))
        assert responses is not None
        paths = []
        for path, props in responses.items():
            assert not isinstance(props, int) and len(props) == 1
            status, prop = props["D:getetag"]
            assert status == 200 and prop.text
            paths.append(path)
        return paths

    def test_addressbook_empty_filter(self) -> None:
        self._test_filter([""], kind="contact")

    def test_addressbook_prop_filter_empty_text_match(self) -> None:
        """An empty text-match matches every value of the property."""
        assert "/contacts.vcf/contact1.vcf" in self._test_filter(["""\
<C:prop-filter name="NICKNAME">
    <C:text-match collation="i;unicode-casemap" match-type="contains"/>
</C:prop-filter>"""], "contact")
        assert "/contacts.vcf/contact1.vcf" not in self._test_filter(["""\
<C:prop-filter name="NICKNAME">
    <C:text-match negate-condition="yes"></C:text-match>
</C:prop-filter>"""], "contact")

    def test_addressbook_prop_filter(self) -> None:
        assert "/contacts.vcf/contact1.vcf" in self._test_filter(["""\
<C:prop-filter name="NICKNAME">
    <C:text-match collation="i;unicode-casemap" match-type="contains"
        >es</C:text-match>
</C:prop-filter>"""], "contact")
        assert "/contacts.vcf/contact1.vcf" in self._test_filter(["""\
<C:prop-filter name="NICKNAME">
    <C:text-match collation="i;unicode-casemap">es</C:text-match>
</C:prop-filter>"""], "contact")
        assert "/contacts.vcf/contact1.vcf" not in self._test_filter(["""\
<C:prop-filter name="NICKNAME">
    <C:text-match collation="i;unicode-casemap" match-type="contains"
        >a</C:text-match>
</C:prop-filter>"""], "contact")
        assert "/contacts.vcf/contact1.vcf" in self._test_filter(["""\
<C:prop-filter name="NICKNAME">
    <C:text-match collation="i;unicode-casemap" match-type="equals"
        >test</C:text-match>
</C:prop-filter>"""], "contact")
        assert "/contacts.vcf/contact1.vcf" not in self._test_filter(["""\
<C:prop-filter name="NICKNAME">
    <C:text-match collation="i;unicode-casemap" match-type="equals"
        >tes</C:text-match>
</C:prop-filter>"""], "contact")
        assert "/contacts.vcf/contact1.vcf" not in self._test_filter(["""\
<C:prop-filter name="NICKNAME">
    <C:text-match collation="i;unicode-casemap" match-type="equals"
        >est</C:text-match>
</C:prop-filter>"""], "contact")
        assert "/contacts.vcf/contact1.vcf" in self._test_filter(["""\
<C:prop-filter name="NICKNAME">
    <C:text-match collation="i;unicode-casemap" match-type="starts-with"
        >tes</C:text-match>
</C:prop-filter>"""], "contact")
        assert "/contacts.vcf/contact1.vcf" not in self._test_filter(["""\
<C:prop-filter name="NICKNAME">
    <C:text-match collation="i;unicode-casemap" match-type="starts-with"
        >est</C:text-match>
</C:prop-filter>"""], "contact")
        assert "/contacts.vcf/contact1.vcf" in self._test_filter(["""\
<C:prop-filter name="NICKNAME">
    <C:text-match collation="i;unicode-casemap" match-type="ends-with"
        >est</C:text-match>
</C:prop-filter>"""], "contact")
        assert "/contacts.vcf/contact1.vcf" not in self._test_filter(["""\
<C:prop-filter name="NICKNAME">
    <C:text-match collation="i;unicode-casemap" match-type="ends-with"
        >tes</C:text-match>
</C:prop-filter>"""], "contact")

    def test_addressbook_prop_filter_any(self) -> None:
        assert "/contacts.vcf/contact1.vcf" in self._test_filter(["""\
<C:prop-filter name="NICKNAME">
    <C:text-match collation="i;unicode-casemap">test</C:text-match>
</C:prop-filter>
<C:prop-filter name="EMAIL">
    <C:text-match collation="i;unicode-casemap">test</C:text-match>
</C:prop-filter>"""], "contact", test="anyof")
        assert "/contacts.vcf/contact1.vcf" not in self._test_filter(["""\
<C:prop-filter name="NICKNAME">
    <C:text-match collation="i;unicode-casemap">a</C:text-match>
</C:prop-filter>
<C:prop-filter name="EMAIL">
    <C:text-match collation="i;unicode-casemap">test</C:text-match>
</C:prop-filter>"""], "contact", test="anyof")
        assert "/contacts.vcf/contact1.vcf" in self._test_filter(["""\
<C:prop-filter name="NICKNAME">
    <C:text-match collation="i;unicode-casemap">test</C:text-match>
</C:prop-filter>
<C:prop-filter name="EMAIL">
    <C:text-match collation="i;unicode-casemap">test</C:text-match>
</C:prop-filter>"""], "contact")

    def test_addressbook_prop_filter_all(self) -> None:
        assert "/contacts.vcf/contact1.vcf" in self._test_filter(["""\
<C:prop-filter name="NICKNAME">
    <C:text-match collation="i;unicode-casemap">tes</C:text-match>
</C:prop-filter>
<C:prop-filter name="NICKNAME">
    <C:text-match collation="i;unicode-casemap">est</C:text-match>
</C:prop-filter>"""], "contact", test="allof")
        assert "/contacts.vcf/contact1.vcf" not in self._test_filter(["""\
<C:prop-filter name="NICKNAME">
    <C:text-match collation="i;unicode-casemap">test</C:text-match>
</C:prop-filter>
<C:prop-filter name="EMAIL">
    <C:text-match collation="i;unicode-casemap">test</C:text-match>
</C:prop-filter>"""], "contact", test="allof")

    def test_addressbook_prop_filter_anyof_allof(self) -> None:
        """The ``test`` of a prop-filter defaults to ``anyof`` (rfc6352-10.5.1)."""
        prop_filter = """\
<C:prop-filter name="NICKNAME"%s>
    <C:text-match collation="i;unicode-casemap">test</C:text-match>
    <C:text-match collation="i;unicode-casemap">a</C:text-match>
</C:prop-filter>"""
        assert "/contacts.vcf/contact1.vcf" in self._test_filter(
            [prop_filter % ""], "contact")
        assert "/contacts.vcf/contact1.vcf" in self._test_filter(
            [prop_filter % ' test="anyof"'], "contact")
        assert "/contacts.vcf/contact1.vcf" not in self._test_filter(
            [prop_filter % ' test="allof"'], "contact")
        assert "/contacts.vcf/contact1.vcf" in self._test_filter(["""\
<C:prop-filter name="NICKNAME">
    <C:text-match collation="i;unicode-casemap">a</C:text-match>
    <C:param-filter name="TYPE"><C:is-not-defined/></C:param-filter>
</C:prop-filter>"""], "contact")

    def test_addressbook_prop_filter_structured(self) -> None:
        """text-match on a structured property (N) that vobject parses into a
        non-string value must not crash the REPORT."""
        assert "/contacts.vcf/contact1.vcf" in self._test_filter(["""\
<C:prop-filter name="N">
    <C:text-match collation="i;unicode-casemap">contact</C:text-match>
</C:prop-filter>"""], "contact")
        assert "/contacts.vcf/contact1.vcf" not in self._test_filter(["""\
<C:prop-filter name="N">
    <C:text-match collation="i;unicode-casemap">nonexistent</C:text-match>
</C:prop-filter>"""], "contact")

    def test_calendar_empty_filter(self) -> None:
        self._test_filter([""])

    def test_calendar_tag_filter(self) -> None:
        """Report request with tag-based filter on calendar."""
        assert "/calendar.ics/event1.ics" in self._test_filter(["""\
<C:comp-filter name="VCALENDAR"></C:comp-filter>"""])

    def test_item_tag_filter(self) -> None:
        """Report request with tag-based filter on an item."""
        assert "/calendar.ics/event1.ics" in self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT"></C:comp-filter>
</C:comp-filter>"""])
        assert "/calendar.ics/event1.ics" not in self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VTODO"></C:comp-filter>
</C:comp-filter>"""])

    def test_item_not_tag_filter(self) -> None:
        """Report request with tag-based is-not filter on an item."""
        assert "/calendar.ics/event1.ics" not in self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:is-not-defined />
    </C:comp-filter>
</C:comp-filter>"""])
        assert "/calendar.ics/event1.ics" in self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VTODO">
        <C:is-not-defined />
    </C:comp-filter>
</C:comp-filter>"""])

    def test_item_prop_filter(self) -> None:
        """Report request with prop-based filter on an item."""
        assert "/calendar.ics/event1.ics" in self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:prop-filter name="SUMMARY"></C:prop-filter>
    </C:comp-filter>
</C:comp-filter>"""])
        assert "/calendar.ics/event1.ics" not in self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:prop-filter name="UNKNOWN"></C:prop-filter>
    </C:comp-filter>
</C:comp-filter>"""])

    def test_item_not_prop_filter(self) -> None:
        """Report request with prop-based is-not filter on an item."""
        assert "/calendar.ics/event1.ics" not in self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:prop-filter name="SUMMARY">
            <C:is-not-defined />
        </C:prop-filter>
    </C:comp-filter>
</C:comp-filter>"""])
        assert "/calendar.ics/event1.ics" in self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:prop-filter name="UNKNOWN">
            <C:is-not-defined />
        </C:prop-filter>
    </C:comp-filter>
</C:comp-filter>"""])

    def test_mutiple_filters(self) -> None:
        """Report request with multiple filters on an item."""
        assert "/calendar.ics/event1.ics" not in self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:prop-filter name="SUMMARY">
            <C:is-not-defined />
        </C:prop-filter>
    </C:comp-filter>
</C:comp-filter>""", """
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:prop-filter name="UNKNOWN">
            <C:is-not-defined />
        </C:prop-filter>
    </C:comp-filter>
</C:comp-filter>"""])
        assert "/calendar.ics/event1.ics" in self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:prop-filter name="SUMMARY"></C:prop-filter>
    </C:comp-filter>
</C:comp-filter>""", """
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:prop-filter name="UNKNOWN">
            <C:is-not-defined />
        </C:prop-filter>
    </C:comp-filter>
</C:comp-filter>"""])
        assert "/calendar.ics/event1.ics" in self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:prop-filter name="SUMMARY"></C:prop-filter>
        <C:prop-filter name="UNKNOWN">
            <C:is-not-defined />
        </C:prop-filter>
    </C:comp-filter>
</C:comp-filter>"""])

    @pytest.mark.skipif(not utils.vobject_has_no_AttributeError(), reason="vobject <= 0.9.9 has issues with event")
    def test_text_match_filter(self) -> None:
        """Report request with text-match filter on calendar."""
        assert "/calendar.ics/event1.ics" in self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:prop-filter name="SUMMARY">
            <C:text-match>event</C:text-match>
        </C:prop-filter>
    </C:comp-filter>
</C:comp-filter>"""])
        assert "/calendar.ics/event1.ics" in self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:prop-filter name="CATEGORIES">
            <C:text-match>some_category1</C:text-match>
        </C:prop-filter>
    </C:comp-filter>
</C:comp-filter>"""])
        assert "/calendar.ics/event1.ics" in self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:prop-filter name="CATEGORIES">
            <C:text-match collation="i;octet">some_category1</C:text-match>
        </C:prop-filter>
    </C:comp-filter>
</C:comp-filter>"""])
        assert "/calendar.ics/event1.ics" not in self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:prop-filter name="UNKNOWN">
            <C:text-match>event</C:text-match>
        </C:prop-filter>
    </C:comp-filter>
</C:comp-filter>"""])
        assert "/calendar.ics/event1.ics" not in self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:prop-filter name="SUMMARY">
            <C:text-match>unknown</C:text-match>
        </C:prop-filter>
    </C:comp-filter>
</C:comp-filter>"""])
        assert "/calendar.ics/event1.ics" not in self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:prop-filter name="SUMMARY">
            <C:text-match negate-condition="yes">event</C:text-match>
        </C:prop-filter>
    </C:comp-filter>
</C:comp-filter>"""])

    def test_text_match_filter_collation(self) -> None:
        """Report request with text-match filter using the case-sensitive
           "i;octet" collation (rfc4791-7.5, rfc4791-9.7.5)."""
        # event1: SUMMARY:Event, ATTENDEE;...;PARTSTAT=ACCEPTED;...
        for collation, text, expected in (
                (None, "event", True),
                ("i;ascii-casemap", "EVENT", True),
                ("i;unicode-casemap", "eVeNt", True),
                ("i;octet", "Event", True),
                ("i;octet", "vent", True),
                ("i;octet", "event", False),
                ("i;octet", "EVENT", False)):
            attrib = ' collation="%s"' % collation if collation else ""
            for negate in (False, True):
                answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:prop-filter name="SUMMARY">
            <C:text-match%s%s>%s</C:text-match>
        </C:prop-filter>
    </C:comp-filter>
</C:comp-filter>""" % (attrib, ' negate-condition="yes"' if negate else "",
                       text)])
                assert ("/calendar.ics/event1.ics" in answer) is (
                    expected is not negate), (collation, text, negate)
        for text, expected in (("ACCEPTED", True), ("accepted", False)):
            answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:prop-filter name="ATTENDEE">
            <C:param-filter name="PARTSTAT">
                <C:text-match collation="i;octet">%s</C:text-match>
            </C:param-filter>
        </C:prop-filter>
    </C:comp-filter>
</C:comp-filter>""" % text])
            assert ("/calendar.ics/event1.ics" in answer) is expected, text
        # contact1: NICKNAME:test
        for collation, text, expected in (
                (None, "TEST", True),
                ("i;octet", "test", True),
                ("i;octet", "TEST", False)):
            attrib = ' collation="%s"' % collation if collation else ""
            answer = self._test_filter(["""\
<C:prop-filter name="NICKNAME">
    <C:text-match%s match-type="equals">%s</C:text-match>
</C:prop-filter>""" % (attrib, text)], "contact")
            assert ("/contacts.vcf/contact1.vcf" in answer) is expected, (
                collation, text)

    def test_param_filter(self) -> None:
        """Report request with param-filter on calendar."""
        assert "/calendar.ics/event1.ics" in self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:prop-filter name="ATTENDEE">
            <C:param-filter name="PARTSTAT">
                <C:text-match collation="i;ascii-casemap"
                    >ACCEPTED</C:text-match>
            </C:param-filter>
        </C:prop-filter>
    </C:comp-filter>
</C:comp-filter>"""])
        assert "/calendar.ics/event1.ics" not in self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:prop-filter name="ATTENDEE">
            <C:param-filter name="PARTSTAT">
                <C:text-match collation="i;ascii-casemap"
                    >UNKNOWN</C:text-match>
            </C:param-filter>
        </C:prop-filter>
    </C:comp-filter>
</C:comp-filter>"""])
        assert "/calendar.ics/event1.ics" not in self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:prop-filter name="ATTENDEE">
            <C:param-filter name="PARTSTAT">
                <C:is-not-defined />
            </C:param-filter>
        </C:prop-filter>
    </C:comp-filter>
</C:comp-filter>"""])
        assert "/calendar.ics/event1.ics" in self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:prop-filter name="ATTENDEE">
            <C:param-filter name="UNKNOWN">
                <C:is-not-defined />
            </C:param-filter>
        </C:prop-filter>
    </C:comp-filter>
</C:comp-filter>"""])

    @pytest.mark.skipif(not utils.vobject_has_no_AttributeError(), reason="vobject <= 0.9.9 has issues with event")
    def test_time_range_filter_events(self) -> None:
        """Report request with time-range filter on events."""
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:time-range start="20130801T000000Z" end="20131001T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "event", items=range(1, 6))
        assert "/calendar.ics/event1.ics" in answer
        assert "/calendar.ics/event2.ics" in answer
        assert "/calendar.ics/event3.ics" in answer
        assert "/calendar.ics/event4.ics" in answer
        assert "/calendar.ics/event5.ics" in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VTODO">
        <C:time-range start="20130801T000000Z" end="20131001T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "event", items=range(1, 6))
        assert "/calendar.ics/event1.ics" not in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:prop-filter name="ATTENDEE">
            <C:param-filter name="PARTSTAT">
                <C:is-not-defined />
            </C:param-filter>
        </C:prop-filter>
        <C:time-range start="20130801T000000Z" end="20131001T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], items=range(1, 6))
        assert "/calendar.ics/event1.ics" not in answer
        assert "/calendar.ics/event2.ics" not in answer
        assert "/calendar.ics/event3.ics" not in answer
        assert "/calendar.ics/event4.ics" not in answer
        assert "/calendar.ics/event5.ics" not in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:time-range start="20130902T000000Z" end="20131001T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], items=range(1, 6))
        assert "/calendar.ics/event1.ics" not in answer
        assert "/calendar.ics/event2.ics" in answer
        assert "/calendar.ics/event3.ics" in answer
        assert "/calendar.ics/event4.ics" in answer
        assert "/calendar.ics/event5.ics" in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:time-range start="20130903T000000Z" end="20130908T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], items=range(1, 6))
        assert "/calendar.ics/event1.ics" not in answer
        assert "/calendar.ics/event2.ics" not in answer
        assert "/calendar.ics/event3.ics" in answer
        assert "/calendar.ics/event4.ics" in answer
        assert "/calendar.ics/event5.ics" in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:time-range start="20130903T000000Z" end="20130904T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], items=range(1, 6))
        assert "/calendar.ics/event1.ics" not in answer
        assert "/calendar.ics/event2.ics" not in answer
        assert "/calendar.ics/event3.ics" in answer
        assert "/calendar.ics/event4.ics" not in answer
        assert "/calendar.ics/event5.ics" not in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:time-range start="20130805T000000Z" end="20130810T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], items=range(1, 6))
        assert "/calendar.ics/event1.ics" not in answer
        assert "/calendar.ics/event2.ics" not in answer
        assert "/calendar.ics/event3.ics" not in answer
        assert "/calendar.ics/event4.ics" not in answer
        assert "/calendar.ics/event5.ics" not in answer
        # HACK: VObject doesn't match RECURRENCE-ID to recurrences, the
        # overwritten recurrence is still used for filtering.
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:time-range start="20170601T063000Z" end="20170601T070000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], items=(6, 7, 8, 9))
        assert "/calendar.ics/event6.ics" in answer
        assert "/calendar.ics/event7.ics" in answer
        assert "/calendar.ics/event8.ics" in answer
        assert "/calendar.ics/event9.ics" in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:time-range start="20170701T060000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], items=(6, 7, 8, 9))
        assert "/calendar.ics/event6.ics" in answer
        assert "/calendar.ics/event7.ics" in answer
        assert "/calendar.ics/event8.ics" in answer
        assert "/calendar.ics/event9.ics" not in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:time-range start="20170702T070000Z" end="20170704T060000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], items=(6, 7, 8, 9))
        assert "/calendar.ics/event6.ics" not in answer
        assert "/calendar.ics/event7.ics" not in answer
        assert "/calendar.ics/event8.ics" not in answer
        assert "/calendar.ics/event9.ics" not in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:time-range start="20170602T075959Z" end="20170602T080000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], items=(9,))
        assert "/calendar.ics/event9.ics" in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:time-range start="20170602T080000Z" end="20170603T083000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], items=(9,))
        assert "/calendar.ics/event9.ics" not in answer

    def test_time_range_filter_events_whole_day_duration(self) -> None:
        """Report time-range filter on an event with a whole-day DURATION.

        event11 starts 2013-09-01T00:00:00Z and lasts DURATION:P2D, i.e. it is
        ongoing until 2013-09-03T00:00:00Z. A time-range that falls inside the
        span (but after DTSTART) must match it, exactly as it would for an
        equivalent event expressed with DTEND.
        """
        # Time-range fully inside the 2-day event, after DTSTART.
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:time-range start="20130902T000000Z" end="20130902T120000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], items=(11,))
        assert "/calendar.ics/event11.ics" in answer
        # Time-range fully after the event must not match.
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:time-range start="20130904T000000Z" end="20130905T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], items=(11,))
        assert "/calendar.ics/event11.ics" not in answer

    @pytest.mark.skipif(not utils.vobject_has_no_AttributeError(), reason="vobject <= 0.9.9 has issues with event")
    def test_time_range_filter_without_comp_filter(self) -> None:
        """Report request with time-range filter without comp-filter on events."""
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
        <C:time-range start="20130801T000000Z" end="20131001T000000Z"/>
</C:comp-filter>"""], "event", items=range(1, 6))
        assert "/calendar.ics/event1.ics" in answer
        assert "/calendar.ics/event2.ics" in answer
        assert "/calendar.ics/event3.ics" in answer
        assert "/calendar.ics/event4.ics" in answer
        assert "/calendar.ics/event5.ics" in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
        <C:time-range start="20130902T000000Z" end="20131001T000000Z"/>
</C:comp-filter>"""], items=range(1, 6))
        assert "/calendar.ics/event1.ics" not in answer
        assert "/calendar.ics/event2.ics" in answer
        assert "/calendar.ics/event3.ics" in answer
        assert "/calendar.ics/event4.ics" in answer
        assert "/calendar.ics/event5.ics" in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
        <C:time-range start="20130903T000000Z" end="20130908T000000Z"/>
</C:comp-filter>"""], items=range(1, 6))
        assert "/calendar.ics/event1.ics" not in answer
        assert "/calendar.ics/event2.ics" not in answer
        assert "/calendar.ics/event3.ics" in answer
        assert "/calendar.ics/event4.ics" in answer
        assert "/calendar.ics/event5.ics" in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
        <C:time-range start="20130903T000000Z" end="20130904T000000Z"/>
</C:comp-filter>"""], items=range(1, 6))
        assert "/calendar.ics/event1.ics" not in answer
        assert "/calendar.ics/event2.ics" not in answer
        assert "/calendar.ics/event3.ics" in answer
        assert "/calendar.ics/event4.ics" not in answer
        assert "/calendar.ics/event5.ics" not in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
        <C:time-range start="20130805T000000Z" end="20130810T000000Z"/>
</C:comp-filter>"""], items=range(1, 6))
        assert "/calendar.ics/event1.ics" not in answer
        assert "/calendar.ics/event2.ics" not in answer
        assert "/calendar.ics/event3.ics" not in answer
        assert "/calendar.ics/event4.ics" not in answer
        assert "/calendar.ics/event5.ics" not in answer
        # HACK: VObject doesn't match RECURRENCE-ID to recurrences, the
        # overwritten recurrence is still used for filtering.
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
        <C:time-range start="20170601T063000Z" end="20170601T070000Z"/>
</C:comp-filter>"""], items=(6, 7, 8, 9))
        assert "/calendar.ics/event6.ics" in answer
        assert "/calendar.ics/event7.ics" in answer
        assert "/calendar.ics/event8.ics" in answer
        assert "/calendar.ics/event9.ics" in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
        <C:time-range start="20170701T060000Z"/>
</C:comp-filter>"""], items=(6, 7, 8, 9))
        assert "/calendar.ics/event6.ics" in answer
        assert "/calendar.ics/event7.ics" in answer
        assert "/calendar.ics/event8.ics" in answer
        assert "/calendar.ics/event9.ics" not in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
        <C:time-range start="20170702T070000Z" end="20170704T060000Z"/>
</C:comp-filter>"""], items=(6, 7, 8, 9))
        assert "/calendar.ics/event6.ics" not in answer
        assert "/calendar.ics/event7.ics" not in answer
        assert "/calendar.ics/event8.ics" not in answer
        assert "/calendar.ics/event9.ics" not in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
        <C:time-range start="20170602T075959Z" end="20170602T080000Z"/>
</C:comp-filter>"""], items=(9,))
        assert "/calendar.ics/event9.ics" in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
        <C:time-range start="20170602T080000Z" end="20170603T083000Z"/>
</C:comp-filter>"""], items=(9,))
        assert "/calendar.ics/event9.ics" not in answer

    def test_time_range_filter_events_rrule(self) -> None:
        """Report request with time-range filter on events with rrules."""
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:time-range start="20130801T000000Z" end="20131001T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "event", items=(1, 2))
        assert "/calendar.ics/event1.ics" in answer
        assert "/calendar.ics/event2.ics" in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:time-range start="20140801T000000Z" end="20141001T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "event", items=(1, 2))
        assert "/calendar.ics/event1.ics" not in answer
        assert "/calendar.ics/event2.ics" in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:time-range start="20120801T000000Z" end="20121001T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "event", items=(1, 2))
        assert "/calendar.ics/event1.ics" not in answer
        assert "/calendar.ics/event2.ics" not in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:time-range start="20130903T000000Z" end="20130907T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "event", items=(1, 2))
        assert "/calendar.ics/event1.ics" not in answer
        assert "/calendar.ics/event2.ics" not in answer

    def test_time_range_filter_todos(self) -> None:
        """Report request with time-range filter on todos."""
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VTODO">
        <C:time-range start="20130801T000000Z" end="20131001T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "todo", items=range(1, 9))
        assert "/calendar.ics/todo1.ics" in answer
        assert "/calendar.ics/todo2.ics" in answer
        assert "/calendar.ics/todo3.ics" in answer
        assert "/calendar.ics/todo4.ics" in answer
        assert "/calendar.ics/todo5.ics" in answer
        assert "/calendar.ics/todo6.ics" in answer
        assert "/calendar.ics/todo7.ics" in answer
        assert "/calendar.ics/todo8.ics" in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VTODO">
        <C:time-range start="20130901T160000Z" end="20130901T183000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "todo", items=range(1, 9))
        assert "/calendar.ics/todo1.ics" not in answer
        assert "/calendar.ics/todo2.ics" in answer
        assert "/calendar.ics/todo3.ics" in answer
        assert "/calendar.ics/todo4.ics" not in answer
        assert "/calendar.ics/todo5.ics" not in answer
        assert "/calendar.ics/todo6.ics" not in answer
        assert "/calendar.ics/todo7.ics" in answer
        assert "/calendar.ics/todo8.ics" in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VTODO">
        <C:time-range start="20130903T160000Z" end="20130901T183000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "todo", items=range(1, 9))
        assert "/calendar.ics/todo2.ics" not in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VTODO">
        <C:time-range start="20130903T160000Z" end="20130901T173000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "todo", items=range(1, 9))
        assert "/calendar.ics/todo2.ics" not in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VTODO">
        <C:time-range start="20130903T160000Z" end="20130903T173000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "todo", items=range(1, 9))
        assert "/calendar.ics/todo3.ics" not in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VTODO">
        <C:time-range start="20130903T160000Z" end="20130803T203000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "todo", items=range(1, 9))
        assert "/calendar.ics/todo7.ics" in answer

    def test_time_range_filter_todos_dtstart_due_completed(self) -> None:
        """Report request with time-range filter on a completed todo which
           also has DTSTART and DUE (rfc4791-9.9: DTSTART/DUE take
           precedence over CREATED/COMPLETED)."""
        # inside DTSTART..DUE, but outside CREATED..COMPLETED
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VTODO">
        <C:time-range start="20130902T000000Z" end="20130903T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "todo", items=(10,))
        assert "/calendar.ics/todo10.ics" in answer
        # entirely before DTSTART and CREATED
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VTODO">
        <C:time-range start="20130801T000000Z" end="20130901T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "todo", items=(10,))
        assert "/calendar.ics/todo10.ics" not in answer

    def test_time_range_filter_todos_created_completed(self) -> None:
        """Report request with time-range filter on todos which only have
           CREATED and COMPLETED (rfc4791-9.9: such a todo overlaps every
           time range that intersects the interval between both)."""
        # todo5:  CREATED 20130903T160000Z, COMPLETED 20130920T160000Z
        # todo11: COMPLETED 20130903T160000Z, CREATED 20130920T160000Z
        for start, end, expected in (
                # between CREATED and COMPLETED
                ("20130910T000000Z", "20130911T000000Z", True),
                # contains only the earlier or only the later date
                ("20130903T150000Z", "20130903T170000Z", True),
                ("20130920T150000Z", "20130920T170000Z", True),
                # ends at the earlier date or starts at the later date
                ("20130903T150000Z", "20130903T160000Z", True),
                ("20130920T160000Z", "20130920T170000Z", True),
                # entirely before or after both dates
                ("20130817T150000Z", "20130817T170000Z", False),
                ("20130903T140000Z", "20130903T150000Z", False),
                ("20130920T170000Z", "20130921T000000Z", False),
                ("20131007T150000Z", "20131007T170000Z", False)):
            # without and with a non-simple filter (no prefilter shortcut)
            for prop_filter in ("", """\
        <C:prop-filter name="DTSTART">
            <C:is-not-defined/>
        </C:prop-filter>"""):
                answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VTODO">
        <C:time-range start="%s" end="%s"/>
%s
    </C:comp-filter>
</C:comp-filter>""" % (start, end, prop_filter)], "todo", items=(5, 11))
                for i in (5, 11):
                    assert (("/calendar.ics/todo%d.ics" % i in answer) is
                            expected), (i, start, end, bool(prop_filter))

    def test_time_range_filter_events_valarm(self) -> None:
        """Report request with time-range filter on events having absolute VALARM."""
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:comp-filter name="VALARM">
            <C:time-range start="20151010T030000Z" end="20151010T040000Z"/>
        </C:comp-filter>
    </C:comp-filter>
</C:comp-filter>"""], "valarm", items=[1, 2])
        assert "/calendar.ics/valarm1.ics" not in answer
        assert "/calendar.ics/valarm2.ics" in answer  # absolute date
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:comp-filter name="VALARM">
            <C:time-range start="20151010T010000Z" end="20151010T020000Z"/>
        </C:comp-filter>
    </C:comp-filter>
</C:comp-filter>"""], "valarm", items=[1, 2])
        assert "/calendar.ics/valarm1.ics" not in answer
        assert "/calendar.ics/valarm2.ics" not in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:comp-filter name="VALARM">
            <C:time-range start="20151010T080000Z" end="20151010T090000Z"/>
        </C:comp-filter>
    </C:comp-filter>
</C:comp-filter>"""], "valarm", items=[1, 2])
        assert "/calendar.ics/valarm1.ics" not in answer
        assert "/calendar.ics/valarm2.ics" not in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:comp-filter name="VALARM">
            <C:time-range start="20151010T053000Z" end="20151010T055000Z"/>
        </C:comp-filter>
    </C:comp-filter>
</C:comp-filter>"""], "valarm", items=[1, 2])
        assert "/calendar.ics/valarm1.ics" in answer  # -15 min offset
        assert "/calendar.ics/valarm2.ics" not in answer

    def _test_filter_all_day(self, component: str, properties: str,
                             start: str, end: str, *overrides: str) -> bool:
        """Report request with time-range filter on an all-day component
           without an end, whose first occurrence is on 20151009."""
        self.delete("/calendar.ics/", check=None)
        self.mkcalendar("/calendar.ics/")
        head = "\n".join((
            "BEGIN:%s" % component, "UID:allday", "DTSTAMP:20151001T000000Z",
            "SUMMARY:All day", ""))
        overridden = "".join("%s%s\nEND:%s\n" % (head, override, component)
                             for override in overrides)
        self.put("/calendar.ics/allday.ics", """\
BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Radicale//NONSGML Radicale Server//EN
%sDTSTART;VALUE=DATE:20151009
%s
END:%s
%sEND:VCALENDAR
""" % (head, properties, component, overridden))
        _, responses = self.report("/calendar.ics/", """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <C:filter>
        <C:comp-filter name="VCALENDAR">
            <C:comp-filter name="%s">
                <C:time-range start="%s" end="%s"/>
            </C:comp-filter>
        </C:comp-filter>
    </C:filter>
</C:calendar-query>""" % (component, start, end))
        return "/calendar.ics/allday.ics" in responses

    def test_time_range_filter_all_day_rrule(self) -> None:
        """Each occurrence of a recurring all-day event or journal lasts the
           whole day."""
        for component in ("VEVENT", "VJOURNAL"):
            for start, end, expected in (
                    ("20151009T120000Z", "20151009T130000Z", True),
                    ("20151016T120000Z", "20151016T130000Z", True),
                    ("20151016T230000Z", "20151017T000000Z", True),
                    ("20151017T000000Z", "20151017T010000Z", False),
                    ("20151023T120000Z", "20151023T130000Z", True)):
                assert self._test_filter_all_day(
                    component, "RRULE:FREQ=WEEKLY;COUNT=3", start, end
                    ) is expected, (component, start, end)

    def test_time_range_filter_all_day_overwritten(self) -> None:
        """An overwritten recurrence of an all-day event, todo or journal does
           not match on its original day."""
        def override(old: str, new: str) -> str:
            return ("RECURRENCE-ID;VALUE=DATE:201510%s\n"
                    "DTSTART;VALUE=DATE:201510%s" % (old, new))

        for component in ("VEVENT", "VTODO", "VJOURNAL"):
            for rule, overrides, days in (
                    ("FREQ=WEEKLY;COUNT=4",
                     (override("16", "20"), override("23", "27")),
                     (9, 20, 27, 30)),
                    # The first occurrence of an infinite rule
                    ("FREQ=WEEKLY", (override("09", "11"),),
                     (11, 16, 23, 30))):
                for day in range(8, 31):
                    assert self._test_filter_all_day(
                        component, "RRULE:%s" % rule,
                        "201510%02dT000000Z" % day,
                        "201510%02dT000001Z" % day, *overrides
                        ) is (day in days), (component, rule, day)

    def test_time_range_filter_events_valarm_zero_offset(self) -> None:
        """Report request with time-range filter on event having VALARM TRIGGER:PT0S."""
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:comp-filter name="VALARM">
            <C:time-range start="20151010T055000Z" end="20151010T061000Z"/>
        </C:comp-filter>
    </C:comp-filter>
</C:comp-filter>"""], "valarm", items=[3])
        assert "/calendar.ics/valarm3.ics" in answer  # alarm at event start
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:comp-filter name="VALARM">
            <C:time-range start="20151010T063000Z" end="20151010T064500Z"/>
        </C:comp-filter>
    </C:comp-filter>
</C:comp-filter>"""], "valarm", items=[3])
        assert "/calendar.ics/valarm3.ics" not in answer  # event, not alarm

    def _test_filter_valarm(self, item: int, inner: str) -> bool:
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VEVENT">
        <C:comp-filter name="VALARM">
            %s
        </C:comp-filter>
    </C:comp-filter>
</C:comp-filter>""" % inner], "valarm", items=[item])
        return "/calendar.ics/valarm%d.ics" % item in answer

    def test_time_range_filter_events_valarm_multiple(self) -> None:
        """Report request with time-range filter on event having two VALARMs."""
        for start, end, expected in (
                ("20151010T054000Z", "20151010T055000Z", True),  # -15 min
                ("20151010T045000Z", "20151010T051000Z", True),  # -1 hour
                ("20151010T051000Z", "20151010T054000Z", False),  # between
                ("20151010T061000Z", "20151010T062000Z", False)):  # event
            assert self._test_filter_valarm(
                4, '<C:time-range start="%s" end="%s"/>' % (start, end)
                ) is expected, (start, end)

    def test_time_range_filter_events_valarm_edges(self) -> None:
        """An alarm at the start of the time range matches, one at the end
           does not (rfc4791-9.9)."""
        for item, start, end, expected in (
                (1, "20151010T054500Z", "20151010T055000Z", True),
                (1, "20151010T054000Z", "20151010T054500Z", False),
                # absolute date
                (2, "20151010T033000Z", "20151010T034000Z", True),
                (2, "20151010T032000Z", "20151010T033000Z", False)):
            assert self._test_filter_valarm(
                item, '<C:time-range start="%s" end="%s"/>' % (start, end)
                ) is expected, (item, start, end)

    def test_time_range_filter_events_valarm_recurrence_without(self) -> None:
        """Report request with time-range filter on recurring event having
           a VALARM, but not in an overwritten recurrence."""
        for start, end, expected in (
                ("20151010T054000Z", "20151010T055000Z", True),
                ("20151011T054000Z", "20151011T055000Z", False),  # moved
                ("20151011T094000Z", "20151011T095000Z", False),  # no alarm
                ("20151012T054000Z", "20151012T055000Z", True)):
            assert self._test_filter_valarm(
                5, '<C:time-range start="%s" end="%s"/>' % (start, end)
                ) is expected, (start, end)

    def _test_filter_trigger(self, component: str, properties: str,
                             trigger: str, start: str, end: str) -> bool:
        """Report request with time-range filter on the VALARM of a component
           with the given properties, whose times are all on 20151010."""
        self.delete("/calendar.ics/", check=None)
        self.mkcalendar("/calendar.ics/")
        self.put("/calendar.ics/alarm.ics", """\
BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Radicale//NONSGML Radicale Server//EN
BEGIN:%(component)s
UID:alarm
DTSTAMP:20151001T000000Z
SUMMARY:Alarm
%(properties)s
BEGIN:VALARM
ACTION:AUDIO
TRIGGER%(trigger)s
END:VALARM
END:%(component)s
END:VCALENDAR
""" % {"component": component, "properties": properties, "trigger": trigger})
        _, responses = self.report("/calendar.ics/", """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <C:filter>
        <C:comp-filter name="VCALENDAR">
            <C:comp-filter name="%s">
                <C:comp-filter name="VALARM">
                    <C:time-range start="20151010T%sZ" end="20151010T%sZ"/>
                </C:comp-filter>
            </C:comp-filter>
        </C:comp-filter>
    </C:filter>
</C:calendar-query>""" % (component, start, end))
        return "/calendar.ics/alarm.ics" in responses

    def test_time_range_filter_todos_valarm(self) -> None:
        """The offset of an alarm of a todo is relative to the start of the
           todo, or to its due date if it has no start."""
        start = "DTSTART:20151010T060000Z"
        due = "DUE:20151010T080000Z"
        for properties, trigger_start, trigger_end in (
                (start, "054500", "054501"),
                (start + "\n" + due, "054500", "054501"),
                (start + "\nDURATION:PT2H", "054500", "054501"),
                (due, "074500", "074501")):
            for range_start, range_end, expected in (
                    (trigger_start, trigger_end, True),
                    ("050000", trigger_start, False),
                    (trigger_end, "090000", False)):
                assert self._test_filter_trigger(
                    "VTODO", properties, ":-PT15M", range_start, range_end
                    ) is expected, (properties, range_start, range_end)

    def test_time_range_filter_valarm_out_of_range(self) -> None:
        """An alarm before the year 1 matches nothing."""
        assert not self._test_filter_trigger(
            "VEVENT", "DTSTART:00010101T000000Z", ":-PT15M",
            "000000", "235959")

    def test_time_range_filter_valarm_related_end(self) -> None:
        """The offset of an alarm with RELATED=END is relative to the end of
           the event or todo (rfc5545-3.8.6.3)."""
        start = "DTSTART:20151010T060000Z"
        for component, properties, trigger, trigger_start, trigger_end in (
                ("VEVENT", start + "\nDTEND:20151010T080000Z",
                 ";RELATED=END:-PT15M", "074500", "074501"),
                ("VEVENT", start + "\nDTEND:20151010T080000Z",
                 ";related=end:PT15M", "081500", "081501"),
                ("VEVENT", start + "\nDTEND:20151010T080000Z",
                 ";RELATED=START:PT15M", "061500", "061501"),
                ("VEVENT", start + "\nDURATION:PT2H",
                 ";RELATED=END:-PT15M", "074500", "074501"),
                # ends when it starts
                ("VEVENT", start, ";RELATED=END:PT0S", "060000", "060001"),
                # all-day
                ("VEVENT", "DTSTART;VALUE=DATE:20151009",
                 ";RELATED=END:PT6H", "060000", "060001"),
                ("VEVENT", "DTSTART;VALUE=DATE:20151007\n"
                 "RRULE:FREQ=DAILY;COUNT=3",
                 ";RELATED=END:PT6H", "060000", "060001"),
                # the third occurrence
                ("VEVENT", "DTSTART:20151008T060000Z\n"
                 "DTEND:20151008T080000Z\nRRULE:FREQ=DAILY;COUNT=5",
                 ";RELATED=END:-PT15M", "074500", "074501"),
                ("VTODO", start + "\nDUE:20151010T080000Z",
                 ";RELATED=END:-PT15M", "074500", "074501"),
                ("VTODO", start + "\nDURATION:PT2H",
                 ";RELATED=END:-PT15M", "074500", "074501"),
                ("VTODO", "DUE:20151010T080000Z",
                 ";RELATED=END:-PT15M", "074500", "074501")):
            for range_start, range_end, expected in (
                    (trigger_start, trigger_end, True),
                    ("050000", trigger_start, False),
                    (trigger_end, "090000", False)):
                assert self._test_filter_trigger(
                    component, properties, trigger, range_start, range_end
                    ) is expected, (component, properties, trigger,
                                    range_start, range_end)

    def test_prop_filter_events_valarm(self) -> None:
        """Report request with prop-filter on properties of the VALARMs."""
        for action, expected in (
                ("AUDIO", True), ("DISPLAY", True), ("EMAIL", False)):
            assert self._test_filter_valarm(4, """\
<C:prop-filter name="ACTION">
    <C:text-match>%s</C:text-match>
</C:prop-filter>""" % action) is expected, action
        # a property of the event, not of the alarms
        assert not self._test_filter_valarm(
            4, '<C:prop-filter name="SUMMARY"/>')

    def test_comp_filter_valarm_defined(self) -> None:
        """Report request with comp-filter on whether there is a VALARM."""
        for kind, item, component, name, defined, not_defined in (
                ("valarm", 1, "VEVENT", "VALARM", True, False),
                # an overwritten recurrence has no alarm
                ("valarm", 5, "VEVENT", "VALARM", True, True),
                ("event", 1, "VEVENT", "VALARM", False, True),
                ("valarm", 6, "VTODO", "VALARM", True, False),
                ("todo", 1, "VTODO", "VALARM", False, True),
                # a property, not a component
                ("valarm", 1, "VEVENT", "SUMMARY", False, True)):
            for inner, expected in (
                    ("", defined), ("<C:is-not-defined/>", not_defined)):
                answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="%s">
        <C:comp-filter name="%s">%s</C:comp-filter>
    </C:comp-filter>
</C:comp-filter>""" % (component, name, inner)], kind, items=[item])
                assert ("/calendar.ics/%s%d.ics" % (kind, item) in answer
                        ) is expected, (kind, item, name, inner)

    def test_time_range_filter_todos_completed(self) -> None:
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
  <C:comp-filter name="VTODO">
    <C:prop-filter name="COMPLETED">
      <C:time-range start="20130918T000000Z" end="20130922T000000Z"/>
    </C:prop-filter>
  </C:comp-filter>
</C:comp-filter>"""], "todo", items=range(1, 9))
        assert "/calendar.ics/todo6.ics" in answer

    def test_time_range_filter_todos_rrule(self) -> None:
        """Report request with time-range filter on todos with rrules."""
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VTODO">
        <C:time-range start="20130801T000000Z" end="20131001T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "todo", items=(1, 2, 9))
        assert "/calendar.ics/todo1.ics" in answer
        assert "/calendar.ics/todo2.ics" in answer
        assert "/calendar.ics/todo9.ics" in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VTODO">
        <C:time-range start="20140801T000000Z" end="20141001T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "todo", items=(1, 2, 9))
        assert "/calendar.ics/todo1.ics" not in answer
        assert "/calendar.ics/todo2.ics" in answer
        assert "/calendar.ics/todo9.ics" in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VTODO">
        <C:time-range start="20140902T000000Z" end="20140903T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "todo", items=(1, 2))
        assert "/calendar.ics/todo1.ics" not in answer
        assert "/calendar.ics/todo2.ics" in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VTODO">
        <C:time-range start="20140904T000000Z" end="20140914T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "todo", items=(1, 2))
        assert "/calendar.ics/todo1.ics" not in answer
        assert "/calendar.ics/todo2.ics" not in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VTODO">
        <C:time-range start="20130902T000000Z" end="20130906T235959Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "todo", items=(9,))
        assert "/calendar.ics/todo9.ics" not in answer

    def test_time_range_filter_journals(self) -> None:
        """Report request with time-range filter on journals."""
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VJOURNAL">
        <C:time-range start="19991229T000000Z" end="20000202T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "journal", items=(1, 2, 3))
        assert "/calendar.ics/journal1.ics" not in answer
        assert "/calendar.ics/journal2.ics" in answer
        assert "/calendar.ics/journal3.ics" in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VJOURNAL">
        <C:time-range start="19991229T000000Z" end="20000202T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "journal", items=(1, 2, 3))
        assert "/calendar.ics/journal1.ics" not in answer
        assert "/calendar.ics/journal2.ics" in answer
        assert "/calendar.ics/journal3.ics" in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VJOURNAL">
        <C:time-range start="19981229T000000Z" end="19991012T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "journal", items=(1, 2, 3))
        assert "/calendar.ics/journal1.ics" not in answer
        assert "/calendar.ics/journal2.ics" not in answer
        assert "/calendar.ics/journal3.ics" not in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VJOURNAL">
        <C:time-range start="20131229T000000Z" end="21520202T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "journal", items=(1, 2, 3))
        assert "/calendar.ics/journal1.ics" not in answer
        assert "/calendar.ics/journal2.ics" in answer
        assert "/calendar.ics/journal3.ics" not in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VJOURNAL">
        <C:time-range start="20000101T000000Z" end="20000202T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "journal", items=(1, 2, 3))
        assert "/calendar.ics/journal1.ics" not in answer
        assert "/calendar.ics/journal2.ics" in answer
        assert "/calendar.ics/journal3.ics" in answer

    def test_time_range_filter_journals_rrule(self) -> None:
        """Report request with time-range filter on journals with rrules."""
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VJOURNAL">
        <C:time-range start="19991229T000000Z" end="20000202T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "journal", items=(1, 2))
        assert "/calendar.ics/journal1.ics" not in answer
        assert "/calendar.ics/journal2.ics" in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VJOURNAL">
        <C:time-range start="20051229T000000Z" end="20060202T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "journal", items=(1, 2))
        assert "/calendar.ics/journal1.ics" not in answer
        assert "/calendar.ics/journal2.ics" in answer
        answer = self._test_filter(["""\
<C:comp-filter name="VCALENDAR">
    <C:comp-filter name="VJOURNAL">
        <C:time-range start="20060102T000000Z" end="20060202T000000Z"/>
    </C:comp-filter>
</C:comp-filter>"""], "journal", items=(1, 2))
        assert "/calendar.ics/journal1.ics" not in answer
        assert "/calendar.ics/journal2.ics" not in answer

    def test_report_item(self) -> None:
        """Test report request on an item"""
        calendar_path = "/calendar.ics/"
        self.mkcalendar(calendar_path)
        event = get_file_content("event1.ics")
        event_path = posixpath.join(calendar_path, "event.ics")
        self.put(event_path, event)
        _, responses = self.report(event_path, """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop xmlns:D="DAV:">
        <D:getetag />
    </D:prop>
</C:calendar-query>""")
        assert len(responses) == 1
        response = responses[event_path]
        assert isinstance(response, dict)
        status, prop = response["D:getetag"]
        assert status == 200 and prop.text

    def test_report_item_name_too_long(self) -> None:
        """An item with a name that is too long for the file system is
           reported as not found, and does not fail the other items"""
        self.mkcalendar("/calendar.ics/")
        event_path = "/calendar.ics/event1.ics"
        self.put(event_path, get_file_content("event1.ics"))
        long_path = "/calendar.ics/%s.ics" % ("x" * 300)
        _, responses = self.report("/calendar.ics/", """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-multiget xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop>
        <D:getetag />
    </D:prop>
    <D:href>%s</D:href>
    <D:href>%s</D:href>
</C:calendar-multiget>""" % (long_path, event_path))
        assert responses[long_path] == 404
        assert isinstance(responses[event_path], dict)

    def test_report_item_read_error(self, monkeypatch) -> None:
        """An item that cannot be read is not reported as not found, as the
           client would delete its copy then"""
        from radicale.storage.multifilesystem import get

        def failing_open(path, *args, **kwargs):
            if path.endswith("event1.ics"):
                raise OSError(errno.EIO, "Input/output error")
            return open(path, *args, **kwargs)

        self.mkcalendar("/calendar.ics/")
        self.put("/calendar.ics/event1.ics", get_file_content("event1.ics"))
        monkeypatch.setattr(get, "open", failing_open, raising=False)
        self.report("/calendar.ics/", """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-multiget xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop>
        <D:getetag />
    </D:prop>
    <D:href>/calendar.ics/event1.ics</D:href>
</C:calendar-multiget>""", check=500)

    def test_report_direct_write_item_ok(self) -> None:
        """Test report request on a directly written item"""
        calendar_path = "/calendar.ics/"
        self.mkcalendar(calendar_path)
        event = get_file_content("event1.ics")
        event_path = posixpath.join(calendar_path, "event.ics")
        with open(os.path.join(self.colpath, "collection-root", "calendar.ics", "event.ics"), "w") as f:
            f.write(event)
        _, responses = self.report(event_path, """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop xmlns:D="DAV:">
        <D:getetag />
    </D:prop>
</C:calendar-query>""")
        assert len(responses) == 1
        response = responses[event_path]
        assert isinstance(response, dict)
        status, prop = response["D:getetag"]
        assert status == 200 and prop.text

    def test_report_direct_write_item_broken_exception(self) -> None:
        """Test report request on a directly written broken item resulting in exception"""
        self.configure({"storage": {"skip_broken_item": False}})
        calendar_path = "/calendar.ics/"
        self.mkcalendar(calendar_path)
        event = get_file_content("broken-vevent.ics")
        event_path = posixpath.join(calendar_path, "event.ics")
        with open(os.path.join(self.colpath, "collection-root", "calendar.ics", "event.ics"), "w") as f:
            f.write(event)
        _, responses = self.report(event_path, """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop xmlns:D="DAV:">
        <D:getetag />
    </D:prop>
</C:calendar-query>""", check=500)

    def test_report_direct_write_item_broken_skip(self) -> None:
        """Test report request on a directly written broken item"""
        self.configure({"storage": {"skip_broken_item": True}})
        calendar_path = "/calendar.ics/"
        self.mkcalendar(calendar_path)
        event = get_file_content("broken-vevent.ics")
        event_path = posixpath.join(calendar_path, "event.ics")
        with open(os.path.join(self.colpath, "collection-root", "calendar.ics", "event.ics"), "w") as f:
            f.write(event)
        _, responses = self.report(event_path, """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop xmlns:D="DAV:">
        <D:getetag />
    </D:prop>
</C:calendar-query>""", check=404)

    def test_report_free_busy(self) -> None:
        """Test free busy report on a few items"""
        calendar_path = "/calendar.ics/"
        self.mkcalendar(calendar_path)
        for i in (1, 2, 10):
            filename = "event{}.ics".format(i)
            event = get_file_content(filename)
            self.put(posixpath.join(calendar_path, filename), event)
        overlapping = """\
BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Radicale//EN
BEGIN:VEVENT
UID:overlap-secret
SUMMARY:Hidden title
DESCRIPTION:Hidden details
LOCATION:Hidden place
ORGANIZER:mailto:hidden@example.com
ATTENDEE:mailto:hidden@example.com
DTSTART:20130831T120000Z
DTEND:20130901T150000Z
END:VEVENT
END:VCALENDAR
"""
        self.put(posixpath.join(calendar_path, "overlap.ics"), overlapping)
        trailing = """\
BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Radicale//EN
BEGIN:VEVENT
UID:trailing-secret
SUMMARY:Hidden trailing
DTSTART:20130908T200000Z
DTEND:20130909T020000Z
END:VEVENT
END:VCALENDAR
"""
        self.put(posixpath.join(calendar_path, "trailing.ics"), trailing)
        freebusy_query = """\
<?xml version="1.0" encoding="utf-8" ?>
<C:free-busy-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <C:time-range start="20130901T140000Z" end="20130908T220000Z"/>
</C:free-busy-query>"""
        status, headers, answer = self.request(
            "REPORT", calendar_path, freebusy_query, check=200)
        assert headers["Content-Type"].startswith("text/calendar")
        for secret in ("SUMMARY", "DESCRIPTION", "LOCATION", "ORGANIZER",
                       "ATTENDEE", "UID", "Hidden title", "Hidden trailing",
                       "hidden@example.com", "overlap-secret", "trailing-secret",
                       "event1", "event2", "event10", "Jane Doe",
                       "20130902T150158"):
            assert secret not in answer
        assert "\nFBTYPE" not in answer
        vcalendar = vobject.readOne(answer)
        assert len(vcalendar.vfreebusy_list) == 1
        vfb = vcalendar.vfreebusy
        window_start = datetime.datetime(2013, 9, 1, 14, 0, tzinfo=datetime.timezone.utc)
        window_end = datetime.datetime(2013, 9, 8, 22, 0, tzinfo=datetime.timezone.utc)
        assert _utc(vfb.dtstart.value) == window_start
        assert _utc(vfb.dtend.value) == window_end
        periods = _freebusy_periods(vfb)
        utc = datetime.timezone.utc
        assert (window_start, datetime.datetime(2013, 9, 1, 15, 0, tzinfo=utc), "BUSY") in periods
        assert (datetime.datetime(2013, 9, 1, 16, 0, tzinfo=utc),
                datetime.datetime(2013, 9, 1, 17, 0, tzinfo=utc), "BUSY") in periods
        assert (datetime.datetime(2013, 9, 2, 16, 0, tzinfo=utc),
                datetime.datetime(2013, 9, 2, 17, 0, tzinfo=utc), "BUSY") in periods
        assert (datetime.datetime(2013, 9, 8, 20, 0, tzinfo=utc), window_end, "BUSY") in periods
        for start, end, _fbtype in periods:
            assert window_start <= start and end <= window_end
        fbtypes: dict[str, int] = {}
        for _start, _end, fbtype_val in periods:
            fbtypes[fbtype_val] = fbtypes.get(fbtype_val, 0) + 1
        assert fbtypes == {'BUSY': 4, 'FREE': 1}

        status, headers, answer = self.request(
            "REPORT", posixpath.join(calendar_path, "event1.ics"),
            freebusy_query, check=403)
        assert headers["Content-Type"].startswith("text/xml")
        assert "text/calendar" not in headers["Content-Type"]
        for secret in ("SUMMARY", "BEGIN:VEVENT", "event1", "Jane Doe"):
            assert secret not in answer
        error_xml = DefusedET.fromstring(answer)
        assert error_xml.tag == xmlutils.make_clark("D:error")
        assert error_xml.find(xmlutils.make_clark("D:supported-report")) is not None

        # Test max_freebusy_occurrence limit
        self.configure({"reporting": {"max_freebusy_occurrence": 1}})
        code, responses = self.report(calendar_path, freebusy_query, 400, is_xml=False)

        # Test max_freebusy_occurrence_size limit
        self.configure({"reporting": {"max_freebusy_occurrence": 500, "max_freebusy_occurrence_size": 200}})
        code, responses = self.report(calendar_path, freebusy_query, 400, is_xml=False)

        # Test max_freebusy_occurrence set to 0 (limit disabled)
        self.configure({"reporting": {"max_freebusy_occurrence": 0, "max_freebusy_occurrence_size": 0}})
        code, responses = self.report(calendar_path, freebusy_query, 200, is_xml=False)
        assert len(responses) == 1
        vcalendar = list(responses.values())[0]
        assert isinstance(vcalendar, vobject.base.Component)
        assert len(vcalendar.vfreebusy_list) == 1
        assert len(vcalendar.vfreebusy.freebusy_list) == 5

    def test_report_free_busy_recurrence_and_case(self) -> None:
        """Per-instance FBTYPE, including overrides and enumerated case."""
        calendar_path = "/calendar.ics/"
        self.mkcalendar(calendar_path)
        series = """\
BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Radicale//EN
BEGIN:VEVENT
UID:series-secret
SUMMARY:Secret series
DTSTART:20130902T100000Z
DTEND:20130902T110000Z
RRULE:FREQ=DAILY;COUNT=4
STATUS:CONFIRMED
END:VEVENT
BEGIN:VEVENT
UID:series-secret
SUMMARY:Secret cancelled
RECURRENCE-ID:20130903T100000Z
DTSTART:20130903T100000Z
DTEND:20130903T110000Z
STATUS:CANCELLED
END:VEVENT
BEGIN:VEVENT
UID:series-secret
SUMMARY:Secret moved
RECURRENCE-ID:20130904T100000Z
DTSTART:20130904T150000Z
DTEND:20130904T160000Z
STATUS:CONFIRMED
END:VEVENT
BEGIN:VEVENT
UID:series-secret
SUMMARY:Secret transparent
RECURRENCE-ID:20130905T100000Z
DTSTART:20130905T100000Z
DTEND:20130905T110000Z
TRANSP:TRANSPARENT
END:VEVENT
END:VCALENDAR
"""
        self.put(posixpath.join(calendar_path, "series.ics"), series)
        tentative = """\
BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Radicale//EN
BEGIN:VEVENT
UID:tentative-secret
SUMMARY:Secret tentative
DTSTART:20130902T180000Z
DTEND:20130902T190000Z
TRANSP:opaque
STATUS:tentative
END:VEVENT
END:VCALENDAR
"""
        self.put(posixpath.join(calendar_path, "tentative.ics"), tentative)
        hidden_master = """\
BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Radicale//EN
BEGIN:VEVENT
UID:hidden-master-secret
SUMMARY:Secret hidden master
DTSTART:20130902T200000Z
DTEND:20130902T210000Z
RRULE:FREQ=DAILY;COUNT=2
TRANSP:TRANSPARENT
END:VEVENT
BEGIN:VEVENT
UID:hidden-master-secret
SUMMARY:Secret shown override
RECURRENCE-ID:20130903T200000Z
DTSTART:20130903T200000Z
DTEND:20130903T210000Z
TRANSP:OPAQUE
END:VEVENT
END:VCALENDAR
"""
        self.put(posixpath.join(calendar_path, "hidden.ics"), hidden_master)
        query = """\
<?xml version="1.0" encoding="utf-8" ?>
<C:free-busy-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <C:time-range start="20130902T000000Z" end="20130906T000000Z"/>
</C:free-busy-query>"""
        status, headers, answer = self.request("REPORT", calendar_path, query, check=200)
        for secret in ("SUMMARY", "UID", "series-secret", "Secret series",
                       "Secret cancelled", "Secret moved", "Secret tentative",
                       "Secret hidden master", "Secret shown override"):
            assert secret not in answer
        vcalendar = vobject.readOne(answer)
        assert len(vcalendar.vfreebusy_list) == 1
        periods = set(_freebusy_periods(vcalendar.vfreebusy))
        utc = datetime.timezone.utc

        def at(day: int, hour: int) -> datetime.datetime:
            return datetime.datetime(2013, 9, day, hour, 0, tzinfo=utc)
        assert (at(2, 10), at(2, 11), "BUSY") in periods
        assert (at(3, 10), at(3, 11), "FREE") in periods
        assert (at(4, 10), at(4, 11), "BUSY") not in periods
        assert (at(4, 15), at(4, 16), "BUSY") in periods
        assert (at(5, 10), at(5, 11), "BUSY") not in periods
        assert (at(5, 10), at(5, 11), "FREE") not in periods
        assert (at(2, 18), at(2, 19), "BUSY-TENTATIVE") in periods
        assert (at(2, 20), at(2, 21), "BUSY") not in periods
        assert (at(3, 20), at(3, 21), "BUSY") in periods

    def test_report_free_busy_transparent_limit(self) -> None:
        """Transparent recurrences are not expanded into free-busy periods."""
        calendar_path = "/calendar.ics/"
        self.mkcalendar(calendar_path)
        event = """\
BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Radicale//EN
BEGIN:VEVENT
UID:transparent-secret
SUMMARY:Secret transparent series
DTSTART:20100101T100000Z
DTEND:20100101T110000Z
RRULE:FREQ=DAILY
TRANSP:TRANSPARENT
END:VEVENT
END:VCALENDAR
"""
        self.put(posixpath.join(calendar_path, "transparent.ics"), event)
        week = """\
<?xml version="1.0" encoding="utf-8" ?>
<C:free-busy-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <C:time-range start="20100101T000000Z" end="20100108T000000Z"/>
</C:free-busy-query>"""
        status, headers, answer = self.request(
            "REPORT", calendar_path, week, check=200)
        assert headers["Content-Type"].startswith("text/calendar")
        for secret in ("SUMMARY", "UID", "transparent-secret",
                       "Secret transparent series", "TRANSPARENT", "RRULE"):
            assert secret not in answer
        vcalendar = vobject.readOne(answer)
        assert len(vcalendar.vfreebusy_list) == 1
        assert "freebusy" not in vcalendar.vfreebusy.contents

        self.configure({"reporting": {"max_freebusy_occurrence": 4}})
        multiyear = """\
<?xml version="1.0" encoding="utf-8" ?>
<C:free-busy-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <C:time-range start="20100101T000000Z" end="20130101T000000Z"/>
</C:free-busy-query>"""
        status, headers, answer = self.request(
            "REPORT", calendar_path, multiyear, check=200)
        assert headers["Content-Type"].startswith("text/calendar")
        vcalendar = vobject.readOne(answer)
        assert len(vcalendar.vfreebusy_list) == 1
        assert "freebusy" not in vcalendar.vfreebusy.contents
        assert "transparent-secret" not in answer
        open_ended = """\
<?xml version="1.0" encoding="utf-8" ?>
<C:free-busy-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <C:time-range start="20100101T000000Z"/>
</C:free-busy-query>"""
        self.configure({"reporting": {"max_freebusy_occurrence": 0}})
        status, headers, answer = self.request(
            "REPORT", calendar_path, open_ended, check=200)
        assert headers["Content-Type"].startswith("text/calendar")
        vcalendar = vobject.readOne(answer)
        assert len(vcalendar.vfreebusy_list) == 1
        assert "freebusy" not in vcalendar.vfreebusy.contents

    def test_get_freebusy_view(self) -> None:
        """GET/HEAD ?view=freebusy&format=vfreebusy returns one VFREEBUSY."""
        self.configure({"auth": {"type": "none"}})
        calendar_path = "/calendar.ics/"
        self.mkcalendar(calendar_path)
        event = """\
BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Radicale//EN
BEGIN:VEVENT
UID:hidden-secret
SUMMARY:Hidden title
DESCRIPTION:Hidden details
LOCATION:Hidden place
ORGANIZER:mailto:hidden@example.com
ATTENDEE:mailto:hidden@example.com
DTSTART:20130901T160000Z
DTEND:20130901T170000Z
END:VEVENT
END:VCALENDAR
"""
        event_path = posixpath.join(calendar_path, "event.ics")
        self.put(event_path, event)
        other = event.replace("hidden-secret", "other-secret").replace(
            "Hidden title", "Other secret").replace(
                "20130901T160000Z", "20130901T180000Z").replace(
                    "20130901T170000Z", "20130901T190000Z")
        self.put(posixpath.join(calendar_path, "other.ics"), other)
        _, headers, full = self.request("GET", calendar_path, check=200)
        assert "Hidden title" in full
        assert "Last-Modified" in headers
        collection_etag = headers["ETag"]

        query = ("view=freebusy&format=vfreebusy"
                 "&start=20130901T140000Z&end=20130901T180000Z")
        _, headers, answer = self.request(
            "GET", calendar_path, check=200, QUERY_STRING=query)
        assert headers["Content-Type"].startswith("text/calendar")
        assert "Last-Modified" not in headers
        assert headers["ETag"] == get_etag(answer)
        assert headers["ETag"] != collection_etag
        assert headers["Content-Disposition"] == (
            "attachment; filename*=utf-8''Calendar-freebusy.ics")
        for secret in ("SUMMARY", "DESCRIPTION", "LOCATION", "ORGANIZER",
                       "ATTENDEE", "UID", "Hidden title", "Hidden details",
                       "Hidden place", "hidden@example.com", "hidden-secret",
                       "Other secret", "other-secret", "BEGIN:VEVENT"):
            assert secret not in answer
        assert answer.count("BEGIN:VFREEBUSY") == 1
        assert "FREEBUSY;FBTYPE=BUSY:20130901T160000Z/20130901T170000Z" in answer
        vcalendar = vobject.readOne(answer)
        assert len(vcalendar.vfreebusy_list) == 1
        utc = datetime.timezone.utc
        window_start = datetime.datetime(2013, 9, 1, 14, 0, tzinfo=utc)
        window_end = datetime.datetime(2013, 9, 1, 18, 0, tzinfo=utc)
        assert _utc(vcalendar.vfreebusy.dtstart.value) == window_start
        assert _utc(vcalendar.vfreebusy.dtend.value) == window_end
        assert _freebusy_periods(vcalendar.vfreebusy) == [
            (datetime.datetime(2013, 9, 1, 16, 0, tzinfo=utc),
             datetime.datetime(2013, 9, 1, 17, 0, tzinfo=utc), "BUSY")]

        _, headers, answer = self.request(
            "HEAD", calendar_path, check=200, QUERY_STRING=query)
        assert answer == ""
        assert headers["ETag"].startswith('"') and headers["ETag"].endswith('"')
        assert len(headers["ETag"]) == 66
        assert "Last-Modified" not in headers

        replacement = event.replace("Hidden title", "Replaced title")
        self.request("PUT", event_path, replacement, check=405,
                     QUERY_STRING="view=freebusy")
        self.request("PUT", event_path, replacement, check=405,
                     QUERY_STRING="view=freebusy&view=x")
        self.request("DELETE", event_path, check=405, QUERY_STRING="view=freebusy")
        self.request("REPORT", calendar_path, """\
<?xml version="1.0" encoding="utf-8" ?>
<C:free-busy-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <C:time-range start="20130901T140000Z" end="20130901T180000Z"/>
</C:free-busy-query>""", check=405, QUERY_STRING="view=freebusy")
        _, _, answer = self.request("GET", event_path, check=200)
        assert "Hidden title" in answer
        assert "Replaced title" not in answer

        _, _, answer = self.request(
            "GET", calendar_path, check=400,
            QUERY_STRING="view=freebusy&view=other")
        assert "Hidden title" not in answer
        assert "BEGIN:VEVENT" not in answer
        for bad_query in (
                "view=freebusy&start=20130901T000000Z",
                "view=freebusy&end=20130902T000000Z",
                "view=freebusy&start=20130902T000000Z&end=20130901T000000Z",
                "view=freebusy&start=20130901T160000z&end=20130902T000000Z",
                "view=freebusy&start=20130901T000000Z&start=20130902T000000Z"
                "&end=20130903T000000Z"):
            self.request("GET", calendar_path, check=400, QUERY_STRING=bad_query)
        _, _, answer = self.request(
            "GET", calendar_path, check=200,
            QUERY_STRING=("view=freebusy&format=vfreebusy"
                          "&start=20130901T160000Z&end=20130901T160000Z"))
        vcalendar = vobject.readOne(answer)
        assert _utc(vcalendar.vfreebusy.dtstart.value) == _utc(
            vcalendar.vfreebusy.dtend.value)
        assert "freebusy" not in vcalendar.vfreebusy.contents
        assert "Hidden title" not in answer

        self.create_addressbook("/contacts.vcf/")
        _, _, answer = self.request(
            "GET", "/contacts.vcf/", check=403, login="tmp:x",
            QUERY_STRING="view=freebusy")
        assert "BEGIN:VCARD" not in answer
        _, _, answer = self.request(
            "GET", event_path, check=403, login="tmp:x", QUERY_STRING=query)
        assert "Hidden title" not in answer
        assert "BEGIN:VEVENT" not in answer

        utc = datetime.timezone.utc
        today = datetime.datetime.now(utc).replace(
            hour=0, minute=0, second=0, microsecond=0)
        inside = today.replace(hour=12)
        outside = (today - datetime.timedelta(days=3)).replace(hour=12)

        def timed_event(uid: str, summary: str, start: datetime.datetime) -> str:
            end = start + datetime.timedelta(hours=1)
            return """\
BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Radicale//EN
BEGIN:VEVENT
UID:%s
SUMMARY:%s
DTSTART:%s
DTEND:%s
END:VEVENT
END:VCALENDAR
""" % (uid, summary, start.strftime("%Y%m%dT%H%M%SZ"),
                end.strftime("%Y%m%dT%H%M%SZ"))

        self.put(posixpath.join(calendar_path, "inside.ics"),
                 timed_event("inside-secret", "Inside secret", inside))
        self.put(posixpath.join(calendar_path, "outside.ics"),
                 timed_event("outside-secret", "Outside secret", outside))
        self.configure({"reporting": {"freebusy_view_past_days": 1,
                                      "freebusy_view_future_days": 1}})
        _, _, answer = self.request(
            "GET", calendar_path, check=200,
            QUERY_STRING="view=freebusy&format=vfreebusy")
        for secret in ("Inside secret", "Outside secret", "Hidden title",
                       "inside-secret", "outside-secret", "SUMMARY", "UID"):
            assert secret not in answer
        vcalendar = vobject.readOne(answer)
        assert len(vcalendar.vfreebusy_list) == 1
        assert _utc(vcalendar.vfreebusy.dtstart.value) == today - datetime.timedelta(days=1)
        assert _utc(vcalendar.vfreebusy.dtend.value) == today + datetime.timedelta(days=1)
        periods = _freebusy_periods(vcalendar.vfreebusy)
        assert (inside, inside + datetime.timedelta(hours=1), "BUSY") in periods
        assert (outside, outside + datetime.timedelta(hours=1), "BUSY") not in periods

        self.configure({"reporting": {"freebusy_view_past_days": 0,
                                      "freebusy_view_future_days": 0}})
        _, _, answer = self.request(
            "GET", calendar_path, check=200,
            QUERY_STRING="view=freebusy&format=vfreebusy")
        vcalendar = vobject.readOne(answer)
        assert _utc(vcalendar.vfreebusy.dtstart.value) == today
        assert _utc(vcalendar.vfreebusy.dtend.value) == today
        assert "freebusy" not in vcalendar.vfreebusy.contents
        with pytest.raises(RuntimeError):
            self.configure({"reporting": {"freebusy_view_past_days": -1}})

        self.configure({"reporting": {"max_freebusy_occurrence": 1}})
        _, _, answer = self.request(
            "GET", calendar_path, check=400,
            QUERY_STRING="view=freebusy&start=20130901T000000Z&end=20130902T000000Z")
        assert "Hidden title" not in answer
        assert "Other secret" not in answer

    def test_get_freebusy_view_vevent(self) -> None:
        """format=vevent honors the free/busy window and stays read-only."""
        self.configure({"auth": {"type": "none"}})
        calendar_path = "/calendar.ics/"
        self.mkcalendar(calendar_path)
        event_path = posixpath.join(calendar_path, "event.ics")

        def vevent(uid: str, summary: str, start: str, end: str) -> str:
            return "\n".join([
                "BEGIN:VCALENDAR",
                "VERSION:2.0",
                "PRODID:-//Radicale//EN",
                "BEGIN:VEVENT",
                "UID:%s" % uid,
                "SUMMARY:%s" % summary,
                "DESCRIPTION:Hidden details",
                "LOCATION:Hidden place",
                "DTSTART:%s" % start,
                "DTEND:%s" % end,
                "END:VEVENT",
                "END:VCALENDAR",
                "",
            ])

        self.put(event_path, vevent(
            "hidden-secret", "Hidden title",
            "20130901T160000Z", "20130901T170000Z"))
        self.put(posixpath.join(calendar_path, "later.ics"), vevent(
            "later-secret", "Later title",
            "20130901T180000Z", "20130901T190000Z"))
        secrets = ("Hidden title", "Hidden details", "Hidden place",
                   "hidden-secret", "Later title", "later-secret",
                   "DESCRIPTION", "LOCATION", "FREEBUSY", "VFREEBUSY")
        query = ("view=freebusy&format=vevent"
                 "&start=20130901T140000Z&end=20130901T200000Z")
        _, headers, answer = self.request(
            "GET", calendar_path, check=200, QUERY_STRING=query)
        assert headers["Content-Type"].startswith("text/calendar")
        assert "Last-Modified" not in headers
        assert headers["Content-Disposition"] == (
            "attachment; filename*=utf-8''Calendar-busy.ics")
        assert headers["ETag"] == get_etag(answer)
        for secret in secrets:
            assert secret not in answer
        vcalendar = vobject.readOne(answer)
        events = vcalendar.contents["vevent"]
        assert len(events) == 2
        utc = datetime.timezone.utc
        parsed = [(_utc(component.dtstart.value), _utc(component.dtend.value),
                   component.summary.value, component.uid.value)
                  for component in events]
        assert parsed == [
            (datetime.datetime(2013, 9, 1, 16, 0, tzinfo=utc),
             datetime.datetime(2013, 9, 1, 17, 0, tzinfo=utc),
             "Busy",
             busy_event_uid("calendar.ics", "20130901T160000Z",
                            "20130901T170000Z", "BUSY")),
            (datetime.datetime(2013, 9, 1, 18, 0, tzinfo=utc),
             datetime.datetime(2013, 9, 1, 19, 0, tzinfo=utc),
             "Busy",
             busy_event_uid("calendar.ics", "20130901T180000Z",
                            "20130901T190000Z", "BUSY")),
        ]
        _, headers_again, answer_again = self.request(
            "GET", calendar_path, check=200, QUERY_STRING=query)
        assert answer_again == answer
        assert headers_again["ETag"] == headers["ETag"]
        _, head_headers, head_answer = self.request(
            "HEAD", calendar_path, check=200, QUERY_STRING=query)
        assert head_answer == ""
        assert head_headers["ETag"] == headers["ETag"]

        _, plain_headers, plain = self.request(
            "GET", calendar_path, check=200, QUERY_STRING=(
                "view=freebusy&start=20130901T140000Z&end=20130901T200000Z"))
        assert plain == answer
        assert "-busy.ics" in plain_headers["Content-Disposition"]
        _, _, named = self.request(
            "GET", calendar_path, check=200, QUERY_STRING=(
                "view=freebusy&format=vfreebusy"
                "&start=20130901T140000Z&end=20130901T200000Z"))
        assert named.count("BEGIN:VFREEBUSY") == 1
        assert "BEGIN:VEVENT" not in named
        for bad_query in (
                "view=freebusy&format=calendar&start=20130901T140000Z"
                "&end=20130901T200000Z",
                "view=freebusy&format=vevent&format=vfreebusy"
                "&start=20130901T140000Z&end=20130901T200000Z",
                "view=freebusy&format=&start=20130901T140000Z"
                "&end=20130901T200000Z"):
            _, _, answer = self.request(
                "GET", calendar_path, check=400, QUERY_STRING=bad_query)
            for secret in secrets:
                assert secret not in answer
        _, _, answer = self.request(
            "GET", calendar_path, check=200, QUERY_STRING=(
                "view=freebusy&format=vevent&start=20130901T160000Z"
                "&end=20130901T160000Z"))
        vcalendar = vobject.readOne(answer)
        assert "vevent" not in vcalendar.contents
        _, _, answer = self.request(
            "GET", event_path, check=403, login="tmp:x", QUERY_STRING=query)
        assert "Hidden title" not in answer
        self.request("PUT", event_path, vevent(
            "hidden-secret", "Replaced title",
            "20130901T160000Z", "20130901T170000Z"), check=405,
            QUERY_STRING=query)
        self.request("DELETE", event_path, check=405, QUERY_STRING=query)
        _, _, answer = self.request("GET", event_path, check=200)
        assert "Hidden title" in answer
        assert "Replaced title" not in answer

        utc = datetime.timezone.utc
        today = datetime.datetime.now(utc).replace(
            hour=0, minute=0, second=0, microsecond=0)
        inside = today.replace(hour=12)
        outside = (today - datetime.timedelta(days=3)).replace(hour=12)
        inside_end = inside + datetime.timedelta(hours=1)
        outside_end = outside + datetime.timedelta(hours=1)
        self.put(posixpath.join(calendar_path, "inside.ics"), vevent(
            "inside-secret", "Inside secret",
            inside.strftime("%Y%m%dT%H%M%SZ"),
            inside_end.strftime("%Y%m%dT%H%M%SZ")))
        self.put(posixpath.join(calendar_path, "outside.ics"), vevent(
            "outside-secret", "Outside secret",
            outside.strftime("%Y%m%dT%H%M%SZ"),
            outside_end.strftime("%Y%m%dT%H%M%SZ")))
        self.configure({"reporting": {"freebusy_view_past_days": 1,
                                      "freebusy_view_future_days": 1}})
        _, _, answer = self.request(
            "GET", calendar_path, check=200,
            QUERY_STRING="view=freebusy&format=vevent")
        for secret in ("Inside secret", "Outside secret", "Hidden title",
                       "inside-secret", "outside-secret", "DESCRIPTION"):
            assert secret not in answer
        vcalendar = vobject.readOne(answer)
        found = [(_utc(component.dtstart.value), _utc(component.dtend.value))
                 for component in vcalendar.contents["vevent"]]
        assert (inside, inside_end) in found
        assert (outside, outside_end) not in found
        assert (datetime.datetime(2013, 9, 1, 16, 0, tzinfo=utc),
                datetime.datetime(2013, 9, 1, 17, 0, tzinfo=utc)) not in found
        self.configure({"reporting": {"freebusy_view_past_days": 0,
                                      "freebusy_view_future_days": 0}})
        _, _, answer = self.request(
            "GET", calendar_path, check=200,
            QUERY_STRING="view=freebusy&format=vevent")
        vcalendar = vobject.readOne(answer)
        assert "vevent" not in vcalendar.contents

        self.configure({"reporting": {"max_freebusy_occurrence": 1}})
        _, _, answer = self.request(
            "GET", calendar_path, check=400, QUERY_STRING=query)
        for secret in secrets:
            assert secret not in answer

        self.configure({"reporting": {"max_freebusy_occurrence": 10, "max_freebusy_occurrence_size": 200}})
        _, _, answer = self.request(
            "GET", calendar_path, check=400, QUERY_STRING=query)
        for secret in secrets:
            assert secret not in answer

    def _report_sync_token(
            self, calendar_path: str, sync_token: Optional[str] = None, **kwargs
            ) -> Tuple[str, RESPONSES]:
        sync_token_xml = (
            "<sync-token><![CDATA[%s]]></sync-token>" % sync_token
            if sync_token else "<sync-token />")
        status, _, answer = self.request("REPORT", calendar_path, """\
<?xml version="1.0" encoding="utf-8" ?>
<sync-collection xmlns="DAV:">
    <prop>
        <getetag />
    </prop>
    %s
</sync-collection>""" % sync_token_xml, **kwargs)
        xml = DefusedET.fromstring(answer)
        if status in (403, 409):
            assert xml.tag == xmlutils.make_clark("D:error")
            assert sync_token and xml.find(
                xmlutils.make_clark("D:valid-sync-token")) is not None
            return "", {}
        assert status == 207
        assert xml.tag == xmlutils.make_clark("D:multistatus")
        sync_token = xml.find(xmlutils.make_clark("D:sync-token")).text.strip()
        assert sync_token
        responses = self.parse_responses(answer)
        for href, response in responses.items():
            if not isinstance(response, int):
                status, prop = response["D:getetag"]
                assert status == 200 and prop.text and len(response) == 1
                responses[href] = response = 200
            assert response in (200, 404)
        return sync_token, responses

    def test_report_sync_collection_no_change(self) -> None:
        """Test sync-collection report without modifying the collection"""
        calendar_path = "/calendar.ics/"
        self.mkcalendar(calendar_path)
        event = get_file_content("event1.ics")
        event_path = posixpath.join(calendar_path, "event.ics")
        self.put(event_path, event)
        sync_token, responses = self._report_sync_token(calendar_path)
        assert len(responses) == 1 and responses[event_path] == 200
        new_sync_token, responses = self._report_sync_token(
            calendar_path, sync_token)
        if not self.full_sync_token_support and not new_sync_token:
            return
        assert sync_token == new_sync_token and len(responses) == 0

    def test_report_sync_collection_add(self) -> None:
        """Test sync-collection report with an added item"""
        calendar_path = "/calendar.ics/"
        self.mkcalendar(calendar_path)
        sync_token, responses = self._report_sync_token(calendar_path)
        assert len(responses) == 0
        event = get_file_content("event1.ics")
        event_path = posixpath.join(calendar_path, "event.ics")
        self.put(event_path, event)
        sync_token, responses = self._report_sync_token(
            calendar_path, sync_token)
        if not self.full_sync_token_support and not sync_token:
            return
        assert len(responses) == 1 and responses[event_path] == 200

    def test_report_sync_collection_delete(self) -> None:
        """Test sync-collection report with a deleted item"""
        calendar_path = "/calendar.ics/"
        self.mkcalendar(calendar_path)
        event = get_file_content("event1.ics")
        event_path = posixpath.join(calendar_path, "event.ics")
        self.put(event_path, event)
        sync_token, responses = self._report_sync_token(calendar_path)
        assert len(responses) == 1 and responses[event_path] == 200
        self.delete(event_path)
        sync_token, responses = self._report_sync_token(
            calendar_path, sync_token)
        if not self.full_sync_token_support and not sync_token:
            return
        assert len(responses) == 1 and responses[event_path] == 404

    def test_report_sync_collection_create_delete(self) -> None:
        """Test sync-collection report with a created and deleted item"""
        calendar_path = "/calendar.ics/"
        self.mkcalendar(calendar_path)
        sync_token, responses = self._report_sync_token(calendar_path)
        assert len(responses) == 0
        event = get_file_content("event1.ics")
        event_path = posixpath.join(calendar_path, "event.ics")
        self.put(event_path, event)
        self.delete(event_path)
        sync_token, responses = self._report_sync_token(
            calendar_path, sync_token)
        if not self.full_sync_token_support and not sync_token:
            return
        assert len(responses) == 1 and responses[event_path] == 404

    def test_report_sync_collection_modify_undo(self) -> None:
        """Test sync-collection report with a modified and changed back item"""
        calendar_path = "/calendar.ics/"
        self.mkcalendar(calendar_path)
        event1 = get_file_content("event1.ics")
        event2 = get_file_content("event1_modified.ics")
        event_path = posixpath.join(calendar_path, "event.ics")
        self.put(event_path, event1)
        sync_token, responses = self._report_sync_token(calendar_path)
        assert len(responses) == 1 and responses[event_path] == 200
        self.put(event_path, event2, check=204)
        self.put(event_path, event1, check=204)
        sync_token, responses = self._report_sync_token(
            calendar_path, sync_token)
        if not self.full_sync_token_support and not sync_token:
            return
        assert len(responses) == 1 and responses[event_path] == 200

    def test_report_sync_collection_move(self) -> None:
        """Test sync-collection report a moved item"""
        calendar_path = "/calendar.ics/"
        self.mkcalendar(calendar_path)
        event = get_file_content("event1.ics")
        event1_path = posixpath.join(calendar_path, "event1.ics")
        event2_path = posixpath.join(calendar_path, "event2.ics")
        self.put(event1_path, event)
        sync_token, responses = self._report_sync_token(calendar_path)
        assert len(responses) == 1 and responses[event1_path] == 200
        self.request("MOVE", event1_path, check=201,
                     HTTP_DESTINATION="http://127.0.0.1/"+event2_path)
        sync_token, responses = self._report_sync_token(
            calendar_path, sync_token)
        if not self.full_sync_token_support and not sync_token:
            return
        assert len(responses) == 2 and (responses[event1_path] == 404 and
                                        responses[event2_path] == 200)

    def test_report_sync_collection_move_undo(self) -> None:
        """Test sync-collection report with a moved and moved back item"""
        calendar_path = "/calendar.ics/"
        self.mkcalendar(calendar_path)
        event = get_file_content("event1.ics")
        event1_path = posixpath.join(calendar_path, "event1.ics")
        event2_path = posixpath.join(calendar_path, "event2.ics")
        self.put(event1_path, event)
        sync_token, responses = self._report_sync_token(calendar_path)
        assert len(responses) == 1 and responses[event1_path] == 200
        self.request("MOVE", event1_path, check=201,
                     HTTP_DESTINATION="http://127.0.0.1/"+event2_path)
        self.request("MOVE", event2_path, check=201,
                     HTTP_DESTINATION="http://127.0.0.1/"+event1_path)
        sync_token, responses = self._report_sync_token(
            calendar_path, sync_token)
        if not self.full_sync_token_support and not sync_token:
            return
        assert len(responses) == 2 and (responses[event1_path] == 200 and
                                        responses[event2_path] == 404)

    def test_report_sync_collection_invalid_sync_token(self) -> None:
        """Test sync-collection report with an invalid sync token"""
        calendar_path = "/calendar.ics/"
        self.mkcalendar(calendar_path)
        sync_token, _ = self._report_sync_token(
            calendar_path, "http://radicale.org/ns/sync/INVALID")
        assert not sync_token

    def test_report_sync_collection_invalid_sync_token_with_user(self) -> None:
        """Test sync-collection report with an invalid sync token and user+host+useragent"""
        self.configure({"auth": {"type": "none"}})
        calendar_path = "/calendar.ics/"
        self.mkcalendar(calendar_path)
        sync_token, _ = self._report_sync_token(
            calendar_path, "http://radicale.org/ns/sync/INVALID", login="testuser:", remote_host="192.0.2.1", remote_useragent="Testclient/1.0")
        assert not sync_token

    def test_propfind_sync_token(self) -> None:
        """Retrieve the sync-token with a propfind request"""
        calendar_path = "/calendar.ics/"
        self.mkcalendar(calendar_path)
        propfind = get_file_content("allprop.xml")
        _, responses = self.propfind(calendar_path, propfind)
        response = responses[calendar_path]
        assert not isinstance(response, int)
        status, sync_token = response["D:sync-token"]
        assert status == 200 and sync_token.text
        event = get_file_content("event1.ics")
        event_path = posixpath.join(calendar_path, "event.ics")
        self.put(event_path, event)
        _, responses = self.propfind(calendar_path, propfind)
        response = responses[calendar_path]
        assert not isinstance(response, int)
        status, new_sync_token = response["D:sync-token"]
        assert status == 200 and new_sync_token.text
        assert sync_token.text != new_sync_token.text

    def test_propfind_same_as_sync_collection_sync_token(self) -> None:
        """Compare sync-token property with sync-collection sync-token"""
        calendar_path = "/calendar.ics/"
        self.mkcalendar(calendar_path)
        propfind = get_file_content("allprop.xml")
        _, responses = self.propfind(calendar_path, propfind)
        response = responses[calendar_path]
        assert not isinstance(response, int)
        status, sync_token = response["D:sync-token"]
        assert status == 200 and sync_token.text
        report_sync_token, _ = self._report_sync_token(calendar_path)
        assert sync_token.text == report_sync_token

    def test_calendar_getcontenttype(self) -> None:
        """Test report request on an item"""
        self.mkcalendar("/test/")
        for component in ("event", "todo", "journal"):
            event = get_file_content("%s1.ics" % component)
            status, _ = self.delete("/test/test.ics", check=None)
            assert status in (200, 404)
            self.put("/test/test.ics", event)
            _, responses = self.report("/test/", """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop xmlns:D="DAV:">
        <D:getcontenttype />
    </D:prop>
</C:calendar-query>""")
            assert len(responses) == 1
            response = responses["/test/test.ics"]
            assert not isinstance(response, int) and len(response) == 1
            status, prop = response["D:getcontenttype"]
            assert status == 200 and prop.text == (
                "text/calendar;charset=utf-8;component=V%s" %
                component.upper())

    def test_addressbook_getcontenttype(self) -> None:
        """Test report request on an item"""
        self.create_addressbook("/test/")
        contact = get_file_content("contact1.vcf")
        self.put("/test/test.vcf", contact)
        _, responses = self.report("/test/", """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop xmlns:D="DAV:">
        <D:getcontenttype />
    </D:prop>
</C:calendar-query>""")
        assert len(responses) == 1
        response = responses["/test/test.vcf"]
        assert not isinstance(response, int) and len(response) == 1
        status, prop = response["D:getcontenttype"]
        assert status == 200 and prop.text == "text/vcard;charset=utf-8"

    def test_authorization(self) -> None:
        self.configure({"auth": {"type": "none"}})
        _, responses = self.propfind("/", """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <prop>
        <current-user-principal />
    </prop>
</propfind>""", login="user:")
        response = responses["/"]
        assert not isinstance(response, int) and len(response) == 1
        status, prop = response["D:current-user-principal"]
        assert status == 200 and len(prop) == 1
        element = prop.find(xmlutils.make_clark("D:href"))
        assert element is not None and element.text == "/user/"

    def test_version_exposure_authenticated(self) -> None:
        """Test if the version is returned for authenticated users."""
        self.configure({"auth": {"type": "none"}})
        status, responses = self.propfind("/", """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:" xmlns:R="http://radicale.org/ns/">
    <prop>
        <R:version />
    </prop>
</propfind>""", login="user:")
        assert status == 207
        response = responses["/"]
        assert not isinstance(response, int)
        status_code, prop = response["RADICALE:version"]
        assert status_code == 200
        assert prop.text == utils.package_version("radicale")

    def test_version_exposure_unauthenticated(self) -> None:
        """Test if the version is hidden for unauthenticated users."""
        self.configure({"auth": {"type": "none"}})
        # Without login, 'user' will be empty
        status, responses = self.propfind("/", """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:" xmlns:R="http://radicale.org/ns/">
    <prop>
        <R:version />
    </prop>
</propfind>""")
        assert status == 207
        response = responses["/"]
        assert not isinstance(response, int)
        status_code, _ = response["RADICALE:version"]
        assert status_code == 404

    def test_authentication(self) -> None:
        """Test if server sends authentication request."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": os.devnull,
                                 "htpasswd_encryption": "plain"},
                        "rights": {"type": "owner_only"}})
        status, headers, _ = self.request("MKCOL", "/user/")
        assert status in (401, 403)
        assert headers.get("WWW-Authenticate")

    def test_principal_collection_creation(self) -> None:
        """Verify existence of the principal collection."""
        self.configure({"auth": {"type": "none"}})
        self.propfind("/user/", login="user:")

    def test_authentication_current_user_principal_hack(self) -> None:
        """Test if server sends authentication request when accessing
           current-user-principal prop (workaround for DAVx5)."""
        status, headers, _ = self.request("PROPFIND", "/", """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <prop>
        <current-user-principal />
    </prop>
</propfind>""")
        assert status in (401, 403)
        assert headers.get("WWW-Authenticate")

    def test_existence_of_root_collections(self) -> None:
        """Verify that the root collection always exists."""
        # Use PROPFIND because GET returns message
        self.propfind("/")
        # it should still exist after deletion
        self.delete("/")
        self.propfind("/")

    def test_apple_mobileconfig_unauthorized(self) -> None:
        path = "/.mobileconfig"
        _, headers, body = self.request("GET", path, check=401)

    def test_apple_mobileconfig_authorized(self) -> None:
        self.configure({"auth": {"type": "none"}})
        path = "/.mobileconfig"
        _, headers, body = self.request("GET", path, check=200, login="appleuser:")
        assert headers.get("Content-Type") == 'application/x-apple-aspen-config; charset=utf-8'
        if sys.version_info < (3, 13):
            pl = plistlib.loads(body.encode("utf-8"))
        else:
            pl = plistlib.loads(body)
        assert pl["PayloadType"] == "Configuration"
        assert type(pl["PayloadContent"]) is list
        assert pl["PayloadContent"][0]["CalDAVUsername"] == "appleuser"
        assert pl["PayloadContent"][0]["CalDAVUseSSL"] is False
        assert pl["PayloadContent"][0]["CalDAVPort"] == 80
        assert pl["PayloadContent"][0]["CalDAVPrincipalURL"] == "/"
        assert pl["PayloadContent"][1]["CardDAVUsername"] == "appleuser"
        assert pl["PayloadContent"][1]["CardDAVUseSSL"] is False
        assert pl["PayloadContent"][1]["CardDAVPort"] == 80
        assert pl["PayloadContent"][1]["CardDAVPrincipalURL"] == "/"

    def test_apple_mobileconfig_authorized_SSL(self) -> None:
        self.configure({"auth": {"type": "none"}})
        path = "/.mobileconfig"
        _, headers, body = self.request("GET", path, check=200, login="appleuser:", SSL_PROTOCOL="TLS1.2", HTTP_X_FORWARDED_PROTO="https", HTTP_X_FORWARDED_HOST="localhost", HTTP_X_FORWARDED_PORT="8443")
        assert headers.get("Content-Type") == 'application/x-apple-aspen-config; charset=utf-8'
        if sys.version_info < (3, 13):
            pl = plistlib.loads(body.encode("utf-8"))
        else:
            pl = plistlib.loads(body)
        assert pl["PayloadType"] == "Configuration"
        assert type(pl["PayloadContent"]) is list
        assert pl["PayloadContent"][0]["CalDAVUsername"] == "appleuser"
        assert pl["PayloadContent"][0]["CalDAVUseSSL"] is True
        assert pl["PayloadContent"][0]["CalDAVPrincipalURL"] == "/"
        assert pl["PayloadContent"][1]["CardDAVUsername"] == "appleuser"
        assert pl["PayloadContent"][1]["CardDAVUseSSL"] is True
        assert pl["PayloadContent"][1]["CardDAVPrincipalURL"] == "/"

    def test_apple_mobileconfig_authorized_scriptname(self) -> None:
        self.configure({"auth": {"type": "none"}})
        path = "/.mobileconfig"
        _, headers, body = self.request("GET", path, check=200, login="appleuser:", SCRIPT_NAME="/radicale")
        assert headers.get("Content-Type") == 'application/x-apple-aspen-config; charset=utf-8'
        if sys.version_info < (3, 13):
            pl = plistlib.loads(body.encode("utf-8"))
        else:
            pl = plistlib.loads(body)
        assert pl["PayloadType"] == "Configuration"
        assert type(pl["PayloadContent"]) is list
        assert pl["PayloadContent"][0]["CalDAVUsername"] == "appleuser"
        assert pl["PayloadContent"][0]["CalDAVUseSSL"] is False
        assert pl["PayloadContent"][0]["CalDAVPort"] == 80
        assert pl["PayloadContent"][0]["CalDAVPrincipalURL"] == "/radicale/"
        assert pl["PayloadContent"][1]["CardDAVUsername"] == "appleuser"
        assert pl["PayloadContent"][1]["CardDAVUseSSL"] is False
        assert pl["PayloadContent"][1]["CardDAVPort"] == 80
        assert pl["PayloadContent"][1]["CardDAVPrincipalURL"] == "/radicale/"

    def test_well_known(self) -> None:
        for path in ["/.well-known/caldav", "/.well-known/carddav"]:
            for path in [path, "/foo" + path]:
                _, headers, _ = self.request("GET", path, check=301)
                assert headers.get("Location") == "/"

    def test_well_known_script_name(self) -> None:
        for path in ["/.well-known/caldav", "/.well-known/carddav"]:
            for path in [path, "/foo" + path]:
                _, headers, _ = self.request(
                    "GET", path, check=301,  SCRIPT_NAME="/radicale")
                assert headers.get("Location") == "/radicale/"

    def test_well_known_not_found(self) -> None:
        for path in ["/.well-known", "/.well-known/", "/.well-known/foo"]:
            for path in [path, "/foo" + path]:
                self.get(path, check=404)

    def test_custom_headers(self) -> None:
        self.configure({"headers": {"test": "123"}})
        # Test if header is set on success
        _, headers, _ = self.request("OPTIONS", "/", check=200)
        assert headers.get("test") == "123"
        # Test if header is set on failure
        _, headers, _ = self.request("GET", "/.well-known/foo", check=404)
        assert headers.get("test") == "123"

    def test_timezone_seconds(self) -> None:
        """Verify that timezones with minutes and seconds work."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_timezone_seconds.ics")
        self.put("/calendar.ics/event.ics", event)

    @pytest.mark.skipif(radicale.log.logger.getEffectiveLevel() > logging.INFO, reason="requires loglevel INFO")
    def test_logging_conditional_basic(self, caplog) -> None:
        caplog.set_level(logging.INFO)
        self.configure({"logging": {"request_header_on_debug": "False",
                                    "request_content_on_debug": "False",
                                    "response_header_on_debug": "False",
                                    "response_content_on_debug": "False",
                                    "request_header_on_notice_condition": '{"method": {"match": "equal", "value": "GET"}, "login": {"match": "equal", "value": "owner"}}',
                                    "request_content_on_notice_condition": '{"method": {"match": "equal", "value": "PUT"}, "useragent": {"match": "startswith", "value": "caldavsync"}}',
                                    "response_header_on_notice_condition": '{"method": {"match": "equal", "value": "PUT"}, "status": {"match": ">=", "value": "201"}, "host": {"match": "included", "value": "127.0.0.0/8"}}',
                                    "response_content_on_notice_condition": '{"method": {"match": "equal", "value": "GET"}, "path": {"match": "endswith", "value": ".ics"}}',
                                    }})
        self.mkcalendar("/test/")
        event = get_file_content("event1.ics")
        path = "/test/event1.ics"
        path2 = "/test/event2.ics"

        logging.info("\n*** check log condition: Response header (found)")
        caplog.clear()
        self.put(path, event, remote_host='127.0.0.1')
        assert "Response header (log condition passed)" in "\n".join(caplog.messages)

        logging.info("\n*** check log condition: Response header (not found)")
        caplog.clear()
        self.put(path, event, remote_host='192.0.2.1', check=204)
        assert "Response header (log condition passed)" not in "\n".join(caplog.messages)

        logging.info("\n*** check log condition: Response content (found)")
        caplog.clear()
        self.get(path)
        assert "Response content (nonXML, log condition passed)" in "\n".join(caplog.messages)

        logging.info("\n*** check log condition: Response content (not found)")
        caplog.clear()
        self.get(path2, check=404)
        assert "Response content (log condition passed)" not in "\n".join(caplog.messages)

        logging.info("\n*** check log condition: Request header (found)")
        caplog.clear()
        self.get(path2, check=401, login="owner:ownerpw")
        assert "Request header (log condition passed)" in "\n".join(caplog.messages)

        logging.info("\n*** check log condition: Request content (found)")
        caplog.clear()
        self.put(path, event, remote_useragent='caldavsync', check=204)
        assert "Request content (log condition passed)" in "\n".join(caplog.messages)

    @pytest.mark.skipif(radicale.log.logger.getEffectiveLevel() > logging.INFO, reason="requires loglevel INFO")
    def test_logging_conditional_ip_included(self, caplog) -> None:
        self.configure({"logging": {"request_header_on_debug": "False",
                                    "request_content_on_debug": "False",
                                    "response_header_on_debug": "False",
                                    "response_content_on_debug": "False",
                                    "response_header_on_notice_condition": '{"host": {"match": "included", "value": "127.0.0.0/8"}}',
                                    }})

        self.mkcalendar("/test/")
        event = get_file_content("event1.ics")
        path = "/test/event1.ics"

        logging.info("\n*** check log condition: Response header (not found)")
        caplog.clear()
        self.put(path, event, remote_host='192.0.2.1')
        assert "Response header (log condition passed)" not in "\n".join(caplog.messages)

        logging.info("\n*** check log condition: Response header (found)")
        caplog.clear()
        self.put(path, event, remote_host='127.0.0.1', check=204)
        assert "Response header (log condition passed)" in "\n".join(caplog.messages)

        logging.info("\n*** check log condition: Response header (not found, no remote_host)")
        caplog.clear()
        self.put(path, event, check=204)
        assert "Response header (log condition passed)" not in "\n".join(caplog.messages)

        logging.info("\n*** check log condition: Response header (IPv6, not found)")
        caplog.clear()
        self.put(path, event, check=204, remote_host='2001:db8::1')
        assert "Response header (log condition passed)" not in "\n".join(caplog.messages)

    @pytest.mark.skipif(radicale.log.logger.getEffectiveLevel() > logging.INFO, reason="requires loglevel INFO")
    def test_logging_conditional_report(self, caplog) -> None:
        caplog.set_level(logging.INFO)
        self.configure({"logging": {"request_header_on_debug": "False",
                                    "request_content_on_debug": "False",
                                    "response_header_on_debug": "False",
                                    "response_content_on_debug": "False",
                                    "response_content_on_notice_condition": '{"status": {"match": "equal", "value": "207"}, "method": {"match": "equal", "value": "REPORT"}}',
                                    }})
        self.mkcalendar("/test/")

        logging.info("\n*** check log condition: Response content (found)")
        caplog.clear()
        _, responses = self.report("/test/", """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop xmlns:D="DAV:">
        <D:getetag/>
    </D:prop>
</C:calendar-query>""")
        assert "Response content (XML, log condition passed)" in "\n".join(caplog.messages)

    @pytest.mark.skipif(radicale.log.logger.getEffectiveLevel() > logging.INFO, reason="requires loglevel INFO")
    def test_logging_conditional_propfind(self, caplog) -> None:
        caplog.set_level(logging.INFO)
        self.configure({"logging": {"request_header_on_debug": "False",
                                    "request_content_on_debug": "False",
                                    "response_header_on_debug": "False",
                                    "response_content_on_debug": "False",
                                    "response_content_on_notice_condition": '{"status": {"match": "equal", "value": "207"}, "method": {"match": "equal", "value": "PROPFIND"}}',
                                    }})
        self.mkcalendar("/test/")

        logging.info("\n*** check log condition: Response content (found)")
        caplog.clear()
        _, responses = self.propfind("/test/")
        assert "Response content (XML, log condition passed)" in "\n".join(caplog.messages)

    @pytest.mark.skipif(radicale.log.logger.getEffectiveLevel() > logging.INFO, reason="requires loglevel INFO")
    def test_logging_conditional_proppatch(self, caplog) -> None:
        caplog.set_level(logging.INFO)
        self.configure({"logging": {"request_header_on_debug": "False",
                                    "request_content_on_debug": "False",
                                    "response_header_on_debug": "False",
                                    "response_content_on_debug": "False",
                                    "response_content_on_notice_condition": '{"status": {"match": "equal", "value": "207"}, "method": {"match": "equal", "value": "PROPPATCH"}}',
                                    }})
        self.mkcalendar("/test/")
        proppatch = get_file_content("proppatch_set_calendar_color.xml")

        logging.info("\n*** check log condition: Response content (found)")
        caplog.clear()
        _, responses = self.proppatch("/test/", proppatch)
        assert "Response content (XML, log condition passed)" in "\n".join(caplog.messages)

    @pytest.mark.skipif(radicale.log.logger.getEffectiveLevel() > logging.INFO, reason="requires loglevel INFO")
    def test_logging_conditional_mkcalendar(self, caplog) -> None:
        caplog.set_level(logging.INFO)
        self.configure({"logging": {"request_header_on_debug": "False",
                                    "request_content_on_debug": "False",
                                    "response_header_on_debug": "False",
                                    "response_content_on_debug": "False",
                                    "request_header_on_notice_condition": '{"method": {"match": "equal", "value": "MKCALENDAR"}}',
                                    }})

        logging.info("\n*** check log condition: Request content (found)")
        caplog.clear()
        self.mkcalendar("/test/")
        assert "Request header (log condition passed)" in "\n".join(caplog.messages)

    @pytest.mark.skipif(radicale.log.logger.getEffectiveLevel() > logging.INFO, reason="requires loglevel INFO")
    def test_logging_conditional_mkcol(self, caplog) -> None:
        caplog.set_level(logging.INFO)
        self.configure({"logging": {"request_header_on_debug": "False",
                                    "request_content_on_debug": "False",
                                    "response_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_notice_condition": '{"method": {"match": "equal", "value": "MKCOL"}}',
                                    }})

        logging.info("\n*** check log condition: Request content (found)")
        caplog.clear()
        self.create_addressbook("/test/")
        assert "Request content (XML, log condition passed)" in "\n".join(caplog.messages)

    @pytest.mark.skipif(radicale.log.logger.getEffectiveLevel() > logging.INFO, reason="requires loglevel INFO")
    def test_logging_conditional_regex_basic(self, caplog) -> None:
        caplog.set_level(logging.INFO)
        self.configure({"logging": {"request_header_on_debug": "False",
                                    "request_content_on_debug": "False",
                                    "response_header_on_debug": "False",
                                    "response_content_on_debug": "False",
                                    "response_header_on_notice_condition": '{"method": {"match": "equal", "value": "PUT"}, "path": {"match": "re", "value": "ev?nt[01]"}}',
                                    }})
        self.mkcalendar("/test/")
        event = get_file_content("event1.ics")
        event2 = get_file_content("event2.ics")
        path = "/test/event1.ics"
        path2 = "/test/event2.ics"

        logging.info("\n*** check log condition: Response header (found/re)")
        caplog.clear()
        self.put(path, event, remote_host='127.0.0.1')
        assert "Response header (log condition passed)" in "\n".join(caplog.messages)

        logging.info("\n*** check log condition: Response header (found/re)")
        caplog.clear()
        self.put(path2, event2, remote_host='127.0.0.1')
        assert "Response header (log condition passed)" not in "\n".join(caplog.messages)

    def test_logging_conditional_problems(self, caplog) -> None:
        logging.info("\n*** check log condition config: re ok")
        self.configure({"logging": {"request_header_on_debug": "False",
                                    "request_content_on_debug": "False",
                                    "response_header_on_debug": "False",
                                    "response_content_on_debug": "False",
                                    "request_header_on_notice_condition": '{"path": {"match": "re", "value": "ev?.*nt[01]"}}',
                                    }})
        self.mkcalendar("/test1/")

        logging.info("\n*** check log condition config: re broken")
        try:
            self.configure({"logging": {"request_header_on_debug": "False",
                                        "request_content_on_debug": "False",
                                        "response_header_on_debug": "False",
                                        "response_content_on_debug": "False",
                                        "request_header_on_notice_condition": '{"path": {"match": "re", "value": "*.ics"}}',
                                        }})
        except RuntimeError:
            pass
        else:
            raise

        logging.info("\n*** check log condition config: status not supported <100")
        try:
            self.configure({"logging": {"request_header_on_debug": "False",
                                        "request_content_on_debug": "False",
                                        "response_header_on_debug": "False",
                                        "response_content_on_debug": "False",
                                        "response_header_on_notice_condition": '{"status": {"match": "<=", "value": "99"}}',
                                        }})
        except RuntimeError:
            pass
        else:
            raise

        logging.info("\n*** check log condition config: status not supported >599")
        try:
            self.configure({"logging": {"request_header_on_debug": "False",
                                        "request_content_on_debug": "False",
                                        "response_header_on_debug": "False",
                                        "response_content_on_debug": "False",
                                        "response_header_on_notice_condition": '{"status": {"match": "<=", "value": "600"}}',
                                        }})
        except RuntimeError:
            pass
        else:
            raise
