# This file is part of Radicale - CalDAV and CardDAV server
# Copyright © 2012-2017 Guillaume Ayoub
# Copyright © 2017-2019 Unrud <unrud@outlook.com>
# Copyright © 2024 Pieter Hijma <pieterhijma@users.noreply.github.com>
# Copyright © 2025 David Greaves <david@dgreaves.com>
# Copyright © 2025 Peter Bieringer <pb@bieringer.de>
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
Radicale tests with expand requests.

"""

import contextlib
import importlib.util
import os
import re
import time
from datetime import datetime
from typing import ClassVar, Iterator, List, Optional
from unittest import mock
from xml.etree import ElementTree

import dateutil.rrule
import pytest
import vobject.icalendar
from packaging.version import Version

from radicale import utils
from radicale.log import logger
from radicale.tests import BaseTest
from radicale.tests.helpers import get_file_content

ONLY_DATES = True
CONTAINS_TIMES = False

# Issue #2413: vobject up to 0.9.9 keeps one process-wide TZID map, and
# the first registration wins. With pytz installed, a TZID without
# VTIMEZONE resolves to a pytz zone that is registered there, and later
# recurrences in that zone keep the UTC offset of their first occurrence.
# A later VTIMEZONE with the same TZID is ignored. The fix is proposed for
# vobject 0.9.11 in py-vobject/vobject#155, and the VTIMEZONE generated for a
# TZID without one is fixed in py-vobject/vobject#157.
# vobject_supports_vcard4() is the vobject >= 1.0.0 check.
VOBJECT_0_9_11 = Version(utils.package_version("vobject")) >= Version("0.9.11")
HAS_PYTZ = importlib.util.find_spec("pytz") is not None
xfail_issue2413_fallback = pytest.mark.xfail(
    not VOBJECT_0_9_11 and HAS_PYTZ, raises=AssertionError,
    reason="vobject < 0.9.11 registers pytz TZID fallbacks process-wide "
    "(#2413)")
xfail_issue2413_registry = pytest.mark.xfail(
    not VOBJECT_0_9_11, raises=AssertionError,
    reason="vobject < 0.9.11 shares VTIMEZONE definitions process-wide "
    "(#2413)")
skipif_no_tzid_fallback = pytest.mark.skipif(
    not VOBJECT_0_9_11 and not HAS_PYTZ,
    reason="vobject < 0.9.11 resolves a TZID without VTIMEZONE only with "
    "pytz")


class TestExpandRequests(BaseTest):
    """Tests with expand requests."""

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
                                   "type": "from_file"}})

    def _req_without_expand(self,
                            expected_uid: str,
                            start: str,
                            end: str,
                            ) -> str:
        self.put("/calendar.ics/", get_file_content(f"{expected_uid}.ics"))
        return \
            f"""<?xml version="1.0" encoding="utf-8" ?>
            <C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
                <D:prop>
                    <C:calendar-data>
                    </C:calendar-data>
                </D:prop>
                <C:filter>
                    <C:comp-filter name="VCALENDAR">
                        <C:comp-filter name="VEVENT">
                            <C:time-range start="{start}" end="{end}"/>
                        </C:comp-filter>
                    </C:comp-filter>
                </C:filter>
            </C:calendar-query>
            """

    def _req_with_expand(self,
                         expected_uid: str,
                         start: str,
                         end: str,
                         ) -> str:
        self.put("/calendar.ics/", get_file_content(f"{expected_uid}.ics"))
        return \
            f"""<?xml version="1.0" encoding="utf-8" ?>
            <C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
                <D:prop>
                    <C:calendar-data>
                        <C:expand start="{start}" end="{end}"/>
                    </C:calendar-data>
                </D:prop>
                <C:filter>
                    <C:comp-filter name="VCALENDAR">
                        <C:comp-filter name="VEVENT">
                            <C:time-range start="{start}" end="{end}"/>
                        </C:comp-filter>
                    </C:comp-filter>
                </C:filter>
            </C:calendar-query>
            """

    def _test_expand(self,
                     expected_uid: str,
                     start: str,
                     end: str,
                     expected_recurrence_ids: List[str],
                     expected_start_times: List[str],
                     expected_end_times: List[str],
                     only_dates: bool,
                     nr_uids: int,
                     check: int = 207) -> None:
        _, responses = self.report("/calendar.ics/",
                                   self._req_without_expand(expected_uid, start, end))
        assert len(responses) == 1
        response_without_expand = responses[f'/calendar.ics/{expected_uid}.ics']
        assert isinstance(response_without_expand, dict)
        status, element = response_without_expand["C:calendar-data"]

        assert status == 200 and element.text

        assert "RRULE" in element.text
        if not only_dates:
            assert "BEGIN:VTIMEZONE" in element.text
        if nr_uids == 1:
            assert "RECURRENCE-ID" not in element.text

        uids: List[str] = []
        for line in element.text.split("\n"):
            if line.startswith("UID:"):
                uid = line[len("UID:"):]
                assert uid == expected_uid
                uids.append(uid)

        assert len(uids) == nr_uids

        _, responses = self.report("/calendar.ics/",
                                   self._req_with_expand(expected_uid, start, end), check=check)
        if check != 207:
            return

        assert len(responses) == 1

        response_with_expand = responses[f'/calendar.ics/{expected_uid}.ics']
        assert isinstance(response_with_expand, dict)
        status, element = response_with_expand["C:calendar-data"]

        logger.debug("lbt: element is %s",
                     ElementTree.tostring(element, encoding='unicode'))
        assert status == 200 and element.text
        assert "RRULE" not in element.text
        assert "BEGIN:VTIMEZONE" not in element.text

        uids = []
        recurrence_ids = []
        for line in element.text.split("\n"):
            if line.startswith("UID:"):
                assert line == f"UID:{expected_uid}"
                uids.append(line)

            if line.startswith("RECURRENCE-ID:"):
                if expected_recurrence_ids:
                    assert line in expected_recurrence_ids
                recurrence_ids.append(line)

            if line.startswith("DTSTART:"):
                if expected_start_times:
                    assert line in expected_start_times

            if line.startswith("DTEND:"):
                if expected_end_times:
                    assert line in expected_end_times

        if expected_recurrence_ids:
            assert len(uids) == len(expected_recurrence_ids)
            assert len(set(recurrence_ids)) == len(expected_recurrence_ids)

    def _test_expand_max(self,
                         expected_uid: str,
                         start: str,
                         end: str,
                         check: Optional[int] = None) -> None:
        _, responses = self.report("/calendar.ics/",
                                   self._req_without_expand(expected_uid, start, end))
        assert len(responses) == 1
        response_without_expand = responses[f'/calendar.ics/{expected_uid}.ics']
        assert isinstance(response_without_expand, dict)
        status, element = response_without_expand["C:calendar-data"]

        assert status == 200 and element.text

        assert "RRULE" in element.text

        status, _, _ = self.request(
            "REPORT", "/calendar.ics/",
            self._req_with_expand(expected_uid, start, end),
            check=check)

        assert status == 400

    def test_report_with_expand_property(self) -> None:
        """Test report with expand property"""
        self._test_expand(
            "event_daily_rrule",
            "20060103T000000Z",
            "20060105T000000Z",
            ["RECURRENCE-ID:20060103T170000Z", "RECURRENCE-ID:20060104T170000Z"],
            ["DTSTART:20060103T170000Z", "DTSTART:20060104T170000Z"],
            [],
            CONTAINS_TIMES,
            1
        )

    def test_report_with_expand_property_start_inside(self) -> None:
        """Test report with expand property start inside"""
        self._test_expand(
            "event_daily_rrule",
            "20060103T171500Z",
            "20060105T000000Z",
            ["RECURRENCE-ID:20060103T170000Z", "RECURRENCE-ID:20060104T170000Z"],
            ["DTSTART:20060103T170000Z", "DTSTART:20060104T170000Z"],
            [],
            CONTAINS_TIMES,
            1
        )

    def test_report_with_expand_property_just_inside(self) -> None:
        """Test report with expand property start and end inside event"""
        self._test_expand(
            "event_daily_rrule",
            "20060103T171500Z",
            "20060103T171501Z",
            ["RECURRENCE-ID:20060103T170000Z"],
            ["DTSTART:20060103T170000Z"],
            [],
            CONTAINS_TIMES,
            1
        )

    def test_report_with_expand_property_issue1812(self) -> None:
        """Test report with expand property for issue 1812"""
        self._test_expand(
            "event_issue1812",
            "20250127T183000Z",
            "20250127T183001Z",
            ["RECURRENCE-ID:20250127T180000Z"],
            ["DTSTART:20250127T180000Z"],
            ["DTEND:20250127T233000Z"],
            CONTAINS_TIMES,
            11
        )

    def test_report_with_expand_property_issue1812_DS(self) -> None:
        """Test report with expand property for issue 1812 - DS active"""
        self._test_expand(
            "event_issue1812",
            "20250627T183000Z",
            "20250627T183001Z",
            ["RECURRENCE-ID:20250627T170000Z"],
            ["DTSTART:20250627T170000Z"],
            ["DTEND:20250627T223000Z"],
            CONTAINS_TIMES,
            11
        )

    def test_report_with_expand_property_all_day_event(self) -> None:
        """Test report with expand property for all day events"""
        self._test_expand(
            "event_full_day_rrule",
            "20060103T000000Z",
            "20060105T000000Z",
            ["RECURRENCE-ID:20060103", "RECURRENCE-ID:20060104", "RECURRENCE-ID:20060105"],
            ["DTSTART:20060103", "DTSTART:20060104", "DTSTART:20060105"],
            ["DTEND:20060104", "DTEND:20060105", "DTEND:20060106"],
            ONLY_DATES,
            1
        )

    def test_report_with_expand_property_all_day_count_500_event_pass(self) -> None:
        """Test report with expand property for all day count 500 events"""
        self.configure({"reporting": {"max_expand_occurrence": 501}})
        self._test_expand(
            "event_full_day_rrule_count_500",
            "20060103T000000Z",
            "20080105T000000Z",
            [],
            [],
            [],
            ONLY_DATES,
            1
        )

    def test_report_with_expand_property_all_day_count_500_event_size_limited(self) -> None:
        """Test report with expand property for all day count 500 events"""
        self.configure({"reporting": {"max_expand_occurrence": 501, "max_expand_occurrence_size": 5000}})
        self._test_expand(
            "event_full_day_rrule_count_500",
            "20060103T000000Z",
            "20080105T000000Z",
            [],
            [],
            [],
            ONLY_DATES,
            1,
            400
        )

    def test_report_with_expand_property_all_day_count_500_event_reject(self) -> None:
        """Test report with expand property for all day count 500 events"""
        self.configure({"reporting": {"max_expand_occurrence": 10}})
        self._test_expand(
            "event_full_day_rrule_count_500",
            "20060103T000000Z",
            "20080105T000000Z",
            [],
            [],
            [],
            ONLY_DATES,
            1,
            400
        )

    def test_report_with_expand_property_overridden(self) -> None:
        """Test report with expand property with overridden events"""
        self._test_expand(
            "event_daily_rrule_overridden",
            "20060103T000000Z",
            "20060105T000000Z",
            ["RECURRENCE-ID:20060103T170000Z", "RECURRENCE-ID:20060104T170000Z"],
            ["DTSTART:20060103T170000Z", "DTSTART:20060104T190000Z"],
            [],
            CONTAINS_TIMES,
            2
        )

    def test_report_with_expand_property_timezone(self):
        self._test_expand(
            "event_weekly_rrule",
            "20060320T000000Z",
            "20060414T000000Z",
            [
                "RECURRENCE-ID:20060321T200000Z",
                "RECURRENCE-ID:20060328T200000Z",
                "RECURRENCE-ID:20060404T190000Z",
                "RECURRENCE-ID:20060411T190000Z",
            ],
            [
                "DTSTART:20060321T200000Z",
                "DTSTART:20060328T200000Z",
                "DTSTART:20060404T190000Z",
                "DTSTART:20060411T190000Z",
            ],
            [],
            CONTAINS_TIMES,
            1
        )

    @contextlib.contextmanager
    def _issue2413_tzid_map(self, *tzids: str) -> Iterator[None]:
        """Isolate vobject's process-wide TZID map (issue #2413).

        Snapshot the map, drop earlier entries for ``tzids`` so the order
        of tests does not matter, and restore the map afterwards.
        """
        # getattr: "__tzidMap" written as an attribute here would be mangled
        tzid_map = getattr(vobject.icalendar, "__tzidMap", None)
        if tzid_map is None:
            yield
            return
        with mock.patch.dict(tzid_map):
            for tzid in tzids:
                tzid_map.pop(tzid, None)
            yield

    @contextlib.contextmanager
    def _issue2413_after_tzid_only_event(self) -> Iterator[None]:
        """Store a TZID-only event first, in another calendar."""
        with self._issue2413_tzid_map("America/Chicago"):
            self.mkcalendar("/other/")
            self.put("/other/event_issue2413_tzid_only.ics",
                     get_file_content("event_issue2413_tzid_only.ics"))
            yield

    def _issue2413_matches(self, path: str, start: str, end: str) -> bool:
        """Time-range query; use a window strictly inside the event, so
        the item is parsed instead of answered from its cached range."""
        _, responses = self.report(
            path.rsplit("/", 1)[0] + "/", f"""
            <C:calendar-query xmlns:D="DAV:"
                xmlns:C="urn:ietf:params:xml:ns:caldav">
              <D:prop><D:getetag/></D:prop>
              <C:filter><C:comp-filter name="VCALENDAR">
                <C:comp-filter name="VEVENT">
                  <C:time-range start="{start}" end="{end}"/>
                </C:comp-filter>
              </C:comp-filter></C:filter>
            </C:calendar-query>""")
        return path in responses

    @xfail_issue2413_fallback
    def test_report_with_expand_property_dst_after_tzid_only_event(self) -> None:
        """A TZID-only event must not freeze the DST start of a later
        series that has its own VTIMEZONE (issue #2413)."""
        with self._issue2413_after_tzid_only_event():
            self._test_expand(
                "event_issue2413_weekly_dst",
                "20260222T000000Z",
                "20260322T000000Z",
                [
                    "RECURRENCE-ID:20260223T150000Z",
                    "RECURRENCE-ID:20260302T150000Z",
                    "RECURRENCE-ID:20260309T140000Z",
                    "RECURRENCE-ID:20260316T140000Z",
                ],
                [
                    "DTSTART:20260223T150000Z",
                    "DTSTART:20260302T150000Z",
                    "DTSTART:20260309T140000Z",
                    "DTSTART:20260316T140000Z",
                ],
                [
                    "DTEND:20260223T160000Z",
                    "DTEND:20260302T160000Z",
                    "DTEND:20260309T150000Z",
                    "DTEND:20260316T150000Z",
                ],
                CONTAINS_TIMES,
                1
            )

    @xfail_issue2413_fallback
    def test_report_with_expand_property_dst_end_after_tzid_only_event(self) -> None:
        """As above, across the end of DST (issue #2413)."""
        with self._issue2413_after_tzid_only_event():
            self._test_expand(
                "event_issue2413_weekly_dst_fall",
                "20261018T000000Z",
                "20261115T000000Z",
                [
                    "RECURRENCE-ID:20261019T140000Z",
                    "RECURRENCE-ID:20261026T140000Z",
                    "RECURRENCE-ID:20261102T150000Z",
                    "RECURRENCE-ID:20261109T150000Z",
                ],
                [
                    "DTSTART:20261019T140000Z",
                    "DTSTART:20261026T140000Z",
                    "DTSTART:20261102T150000Z",
                    "DTSTART:20261109T150000Z",
                ],
                [
                    "DTEND:20261019T150000Z",
                    "DTEND:20261026T150000Z",
                    "DTEND:20261102T160000Z",
                    "DTEND:20261109T160000Z",
                ],
                CONTAINS_TIMES,
                1
            )

    @skipif_no_tzid_fallback
    @xfail_issue2413_fallback
    def test_report_with_expand_property_tzid_only_recurring_dst(self) -> None:
        """A recurring TZID-only event follows DST itself (issue #2413)."""
        with self._issue2413_tzid_map("America/Chicago"):
            self._test_expand(
                "event_issue2413_tzid_only_weekly",
                "20260222T000000Z",
                "20260322T000000Z",
                [
                    "RECURRENCE-ID:20260223T150000Z",
                    "RECURRENCE-ID:20260302T150000Z",
                    "RECURRENCE-ID:20260309T140000Z",
                    "RECURRENCE-ID:20260316T140000Z",
                ],
                [
                    "DTSTART:20260223T150000Z",
                    "DTSTART:20260302T150000Z",
                    "DTSTART:20260309T140000Z",
                    "DTSTART:20260316T140000Z",
                ],
                [
                    "DTEND:20260223T160000Z",
                    "DTEND:20260302T160000Z",
                    "DTEND:20260309T150000Z",
                    "DTEND:20260316T150000Z",
                ],
                CONTAINS_TIMES,
                1
            )

    @xfail_issue2413_fallback
    def test_report_time_range_dst_after_tzid_only_event(self) -> None:
        """Time-range matches the real post-DST occurrence (issue #2413)."""
        path = "/calendar.ics/event_issue2413_weekly_dst.ics"
        with self._issue2413_after_tzid_only_event():
            self.mkcalendar("/calendar.ics/")
            self.put(path, get_file_content("event_issue2413_weekly_dst.ics"))
            # 2026-03-16 09:00 CDT is 14:00 UTC
            assert self._issue2413_matches(
                path, "20260316T141500Z", "20260316T143000Z")
            assert not self._issue2413_matches(
                path, "20260316T151500Z", "20260316T153000Z")

    @xfail_issue2413_registry
    def test_report_time_range_same_tzid_different_vtimezone(self) -> None:
        """Each item uses its own VTIMEZONE when two items define the
        same TZID differently (issue #2413)."""
        tzid = "Radicale/Issue2413"
        template = get_file_content("event_issue2413_tzid_only.ics").replace(
            "America/Chicago", tzid).replace(
            "20261201T090000", "20260115T120000").replace(
            "20261201T100000", "20260115T130000")
        with self._issue2413_tzid_map(tzid):
            self.mkcalendar("/test/")
            for hours in (1, 2):
                vtimezone = (
                    f"BEGIN:VTIMEZONE\nTZID:{tzid}\nBEGIN:STANDARD\n"
                    f"DTSTART:19700101T000000\nTZOFFSETFROM:+0{hours}00\n"
                    f"TZOFFSETTO:+0{hours}00\nEND:STANDARD\n"
                    f"END:VTIMEZONE\n")
                event = template.replace(
                    "BEGIN:VEVENT\n", vtimezone + "BEGIN:VEVENT\n").replace(
                    "UID:event_issue2413_tzid_only",
                    f"UID:issue2413-offset{hours}")
                self.put(f"/test/issue2413-offset{hours}.ics", event)
            for hours in (1, 2):
                # 12:00 local is 11:00 UTC at +01:00 and 10:00 UTC at +02:00
                assert self._issue2413_matches(
                    f"/test/issue2413-offset{hours}.ics",
                    f"20260115T{12 - hours:02}1500Z",
                    f"20260115T{12 - hours:02}3000Z")

    @skipif_no_tzid_fallback
    @xfail_issue2413_registry
    def test_report_time_range_tzid_only_after_vtimezone(self) -> None:
        """A TZID-only event does not use another item's VTIMEZONE for the
        same TZID (issue #2413)."""
        vtimezone = (
            "BEGIN:VTIMEZONE\nTZID:America/Chicago\nBEGIN:STANDARD\n"
            "DTSTART:19700101T000000\nTZOFFSETFROM:+0100\n"
            "TZOFFSETTO:+0100\nEND:STANDARD\nEND:VTIMEZONE\n")
        event = get_file_content("event_issue2413_tzid_only.ics").replace(
            "20261201T090000", "20260115T120000").replace(
            "20261201T100000", "20260115T130000")
        custom = event.replace(
            "BEGIN:VEVENT\n", vtimezone + "BEGIN:VEVENT\n").replace(
            "UID:event_issue2413_tzid_only", "UID:issue2413-custom")
        with self._issue2413_tzid_map("America/Chicago"):
            self.mkcalendar("/a/")
            self.put("/a/issue2413-custom.ics", custom)
            self.mkcalendar("/b/")
            self.put("/b/event_issue2413_tzid_only.ics", event)
            # 2026-01-15 12:00 CST is 18:00 UTC; +01:00 would give 11:00
            assert self._issue2413_matches(
                "/b/event_issue2413_tzid_only.ics",
                "20260115T181500Z", "20260115T183000Z")

    @skipif_no_tzid_fallback
    @pytest.mark.parametrize("zone, start, end, utc_start, utc_end", [
        # 1995 US rules: DST from April 2 to October 29
        ("America/Chicago", "19950715T120000", "19950715T130000",
         "19950715T171500Z", "19950715T173000Z"),
        ("America/Chicago", "19951030T120000", "19951030T130000",
         "19951030T181500Z", "19951030T183000Z"),
        # southern hemisphere, daylight time on January 1
        ("Australia/Sydney", "19900301T120000", "19900301T130000",
         "19900301T011500Z", "19900301T013000Z"),
        # Israel 2022: DST started on March 25, the last onset of the
        # 2019-2022 last-Friday rule
        ("Asia/Jerusalem", "20220325T120000", "20220325T130000",
         "20220325T091500Z", "20220325T093000Z"),
    ])
    def test_report_time_range_single_tzid_only_event(
            self, zone: str, start: str, end: str,
            utc_start: str, utc_end: str) -> None:
        """A single TZID-only event, read back from storage, keeps the
        zone's offset for its date (issue #2413). With vobject 1.0.0 this
        also needs the generated VTIMEZONE fix, py-vobject/vobject#157."""
        path = "/calendar.ics/event_issue2413_tzid_only.ics"
        event = get_file_content("event_issue2413_tzid_only.ics").replace(
            "America/Chicago", zone).replace(
            "20261201T090000", start).replace("20261201T100000", end)
        with self._issue2413_tzid_map(zone):
            self.mkcalendar("/calendar.ics/")
            self.put(path, event)
            assert self._issue2413_matches(path, utc_start, utc_end)

    @skipif_no_tzid_fallback
    def test_tzid_only_event_stored_vtimezone(self) -> None:
        """The VTIMEZONE stored for a TZID-only event keeps its name and
        the 02:00 local DST transitions (issue #2413)."""
        with self._issue2413_after_tzid_only_event():
            _, answer = self.get("/other/event_issue2413_tzid_only.ics")
        assert "DTSTART;TZID=America/Chicago:20261201T090000" in answer
        assert "TZID:America/Chicago" in answer
        assert "DTSTART:20071104T020000" in answer
        assert "DTSTART:20070311T020000" in answer

    def test_put_tzid_that_is_not_a_zone(self) -> None:
        """TZIDs that name no zone are stored unchanged, without a
        VTIMEZONE (issue #2413)."""
        self.mkcalendar("/test/")
        for i, tzid in enumerate(("America", "x" * 300, "Nope/Zone")):
            event = get_file_content("event_issue2413_tzid_only.ics").replace(
                "America/Chicago", tzid).replace(
                "UID:event_issue2413_tzid_only", "UID:issue2413-%d" % i)
            self.put("/test/issue2413-%d.ics" % i, event)
            _, answer = self.get("/test/issue2413-%d.ics" % i)
            unfolded = re.sub(r"\r?\n[ \t]", "", answer)
            assert "DTSTART;TZID=%s:20261201T090000" % tzid in unfolded
            assert "BEGIN:VTIMEZONE" not in unfolded

    def test_report_with_expand_property_max_occur(self) -> None:
        """Test report with expand property too many vevents"""
        self.configure({"reporting": {"max_expand_occurrence": 100}})
        self._test_expand_max(
            "event_daily_rrule_forever",
            "20060103T000000Z",
            "20060501T000000Z",
            check=400
        )

    def test_report_with_expand_property_max_occur_stops_early(self) -> None:
        """Test that expand stops generating occurrences at the limit"""
        self.configure({"reporting": {"max_expand_occurrence": 100}})
        request = self._req_with_expand(
            "event_daily_rrule_forever", "20060103T000000Z", "21060103T000000Z")
        original_iter = getattr(dateutil.rrule.rrule, "_iter")
        generated = 0

        def counting_iter(rule: dateutil.rrule.rrule) -> Iterator[datetime]:
            nonlocal generated
            for occurrence in original_iter(rule):
                generated += 1
                yield occurrence

        with mock.patch.object(dateutil.rrule.rrule, "_iter", counting_iter):
            status, _, _ = self.request(
                "REPORT", "/calendar.ics/", request, check=400)
        assert status == 400
        # 100 years of a daily event are more than 36000 occurrences
        assert 0 < generated <= 200

    def test_report_with_max_occur(self) -> None:
        """Test report with too many vevents"""
        self.configure({"reporting": {"max_expand_occurrence": 10}})

        uid = "event_multiple_too_many"
        start = "20130901T000000Z"
        end = "20130902T000000Z"
        check = 400

        status, responses = self.report("/calendar.ics/",
                                        self._req_without_expand(uid, start, end),
                                        check=check)
        assert len(responses) == 0
        assert status == check

    def test_report_with_max_expand_occurrence_unbounded_rrule(self) -> None:
        """Test that the plain calendar-query time-range filter respects
        max_expand_occurrence for unbounded RRULEs (PR #2354).

        The event recurs daily forever from 2006, the queried week is in
        November 2026. With the cap set to 10, only the first 10
        occurrences (January 2006) are enumerated, so the event must not
        match the queried week.
        """
        self.configure({"reporting": {"max_expand_occurrence": 10}})

        uid = "event_daily_rrule_forever"
        start = "20261115T000000Z"
        end = "20261122T000000Z"

        status, responses = self.report("/calendar.ics/",
                                        self._req_without_expand(uid, start, end))
        assert status == 207
        assert len(responses) == 0

    def test_report_with_max_expand_occurrence_unbounded_rrule_unlimited(self) -> None:
        """Control for the test above: with the cap disabled (0), the
        same unbounded event matches the queried week."""
        self.configure({"reporting": {"max_expand_occurrence": 0}})

        uid = "event_daily_rrule_forever"
        start = "20261115T000000Z"
        end = "20261122T000000Z"

        status, responses = self.report("/calendar.ics/",
                                        self._req_without_expand(uid, start, end))
        assert status == 207
        assert len(responses) == 1

    def test_report_vcalendar_all_components(self) -> None:
        """Test calendar-query with comp-filter VCALENDAR, returns all components."""
        self.mkcalendar("/test/")
        self.put("/test/calendar.ics", get_file_content("event_daily_rrule.ics"))
        self.put("/test/todo.ics", get_file_content("todo1.ics"))

        request = """
        <C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
            <D:prop>
                <C:calendar-data/>
            </D:prop>
            <C:filter>
                <C:comp-filter name="VCALENDAR"/>
            </C:filter>
        </C:calendar-query>
        """
        status, responses = self.report("/test", request)
        assert status == 207
        assert len(responses) == 2
        assert "/test/calendar.ics" in responses
        assert "/test/todo.ics" in responses

    def test_report_vevent_only(self) -> None:
        """Test calendar-query with comp-filter VEVENT, returns only VEVENT."""
        self.mkcalendar("/test/")
        self.put("/test/calendar.ics", get_file_content("event_daily_rrule.ics"))
        self.put("/test/todo.ics", get_file_content("todo1.ics"))

        start = "20060101T000000Z"
        end = "20060104T000000Z"

        request = f"""
        <C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
            <D:prop>
                <C:calendar-data>
                    <C:expand start="{start}" end="{end}"/>
                </C:calendar-data>
            </D:prop>
            <C:filter>
                <C:comp-filter name="VCALENDAR">
                    <C:comp-filter name="VEVENT">
                        <C:time-range start="{start}" end="{end}"/>
                    </C:comp-filter>
                </C:comp-filter>
            </C:filter>
        </C:calendar-query>
        """
        status, responses = self.report("/test", request)
        assert status == 207
        assert len(responses) == 1
        assert "/test/calendar.ics" in responses
        vevent_response = responses["/test/calendar.ics"]
        assert type(vevent_response) is dict
        status, element = vevent_response["C:calendar-data"]
        assert status == 200 and element.text
        assert "BEGIN:VEVENT" in element.text
        assert "UID:" in element.text
        assert "BEGIN:VTODO" not in element.text

    def test_report_time_range_no_vevent(self) -> None:
        """Test calendar-query with time-range filter, no matching VEVENT."""
        self.mkcalendar("/test/")
        self.put("/test/calendar.ics/", get_file_content("event_daily_rrule.ics"))

        request = """
        <C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
            <D:prop>
                <C:calendar-data>
                    <C:expand start="20000101T000000Z" end="20000105T000000Z"/>
                </C:calendar-data>
            </D:prop>
            <C:filter>
                <C:comp-filter name="VCALENDAR">
                    <C:comp-filter name="VEVENT">
                        <C:time-range start="20000101T000000Z" end="20000105T000000Z"/>
                    </C:comp-filter>
                </C:comp-filter>
            </C:filter>
        </C:calendar-query>
        """
        status, responses = self.report("/test", request)
        assert status == 207
        assert len(responses) == 0

    def test_report_time_range_one_vevent(self) -> None:
        """Test calendar-query with time-range filter, matches one VEVENT."""
        self.mkcalendar("/test/")
        self.put("/test/calendar1.ics/", get_file_content("event_daily_rrule.ics"))
        self.put("/test/calendar2.ics/", get_file_content("event1.ics"))

        start = "20060101T000000Z"
        end = "20060104T000000Z"

        request = f"""
        <C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
            <D:prop>
                <C:calendar-data>
                    <C:expand start="{start}" end="{end}"/>
                </C:calendar-data>
            </D:prop>
            <C:filter>
                <C:comp-filter name="VCALENDAR">
                    <C:comp-filter name="VEVENT">
                        <C:time-range start="{start}" end="{end}"/>
                    </C:comp-filter>
                </C:comp-filter>
            </C:filter>
        </C:calendar-query>
        """
        status, responses = self.report("/test", request)
        assert status == 207
        assert len(responses) == 1
        response = responses["/test/calendar1.ics"]
        assert type(response) is dict
        status, element = response["C:calendar-data"]
        assert status == 200 and element.text
        assert "BEGIN:VEVENT" in element.text
        assert "RECURRENCE-ID:20060103T170000Z" in element.text
        assert "DTSTART:20060103T170000Z" in element.text

    def test_expand_non_recurring_event_with_tzid(self) -> None:
        """Expand time-range compares a non-recurring TZID event in UTC."""
        self.mkcalendar("/test/")
        self.put("/test/event1.ics/", get_file_content("event1.ics"))

        # event1 is 18:00-19:00 Europe/Paris (CEST), i.e. 16:00-17:00 UTC
        start = "20130901T153000Z"
        end = "20130901T173000Z"

        request = f"""
        <C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
            <D:prop>
                <C:calendar-data>
                    <C:expand start="{start}" end="{end}"/>
                </C:calendar-data>
            </D:prop>
            <C:filter>
                <C:comp-filter name="VCALENDAR">
                    <C:comp-filter name="VEVENT">
                        <C:time-range start="{start}" end="{end}"/>
                    </C:comp-filter>
                </C:comp-filter>
            </C:filter>
        </C:calendar-query>
        """
        status, responses = self.report("/test", request)
        assert status == 207
        response = responses["/test/event1.ics"]
        assert type(response) is dict
        status, element = response["C:calendar-data"]
        assert status == 200 and element.text
        assert "UID:event1" in element.text

    def test_expand_report_for_recurring_and_non_recurring_events(self) -> None:
        """Test calendar-query with time-range filter, matches one VEVENT."""
        self.mkcalendar("/test/")
        self.put("/test/event.ics/", get_file_content("event_issue1812_2.ics"))
        self.put("/test/event2.ics/", get_file_content("event_issue1812_3.ics"))

        request = """
            <c:calendar-query xmlns:c="urn:ietf:params:xml:ns:caldav" xmlns:d="DAV:">
            <d:prop>
                <d:getetag/>
                <c:calendar-data>
                    <c:expand start="20250629T220000Z" end="20250803T220000Z"/>
                </c:calendar-data>
            </d:prop>
            <c:filter>
                <c:comp-filter name="VCALENDAR">
                    <c:comp-filter name="VEVENT">
                        <c:time-range start="20250629T220000Z" end="20250803T220000Z"/>
                    </c:comp-filter>
                </c:comp-filter>
            </c:filter>
            </c:calendar-query>
        """
        status, responses = self.report("/test", request)
        assert status == 207
        assert len(responses) == 2
        assert isinstance(responses, dict)
        assert "/test/event.ics" in responses
        assert "/test/event2.ics" in responses
        assert isinstance(responses["/test/event.ics"], dict)
        assert isinstance(responses["/test/event2.ics"], dict)

        assert "C:calendar-data" in responses["/test/event.ics"]
        status, event1_calendar_data = responses["/test/event.ics"]["C:calendar-data"]
        assert event1_calendar_data.text
        assert "UID:a07cfa8b-0ce6-4956-800d-c0bfe1f0730a" in event1_calendar_data.text
        assert "RECURRENCE-ID:20250716" in event1_calendar_data.text
        assert "RECURRENCE-ID:20250723" in event1_calendar_data.text
        assert "RECURRENCE-ID:20250730" in event1_calendar_data.text

        assert "C:calendar-data" in responses["/test/event2.ics"]
        status, event2_calendar_data = responses["/test/event2.ics"]["C:calendar-data"]
        assert event2_calendar_data.text
        assert "UID:c6be8b2c-3d72-453c-b698-4f25cdf1569e" in event2_calendar_data.text

    def test_report_getetag_expand_filter(self) -> None:
        """Test getetag with time-range filter and expand (example from #1880)."""
        self.mkcalendar("/test/")
        self.put("/test/event_issue1880_1.ics", get_file_content("event_issue1880_1.ics"))
        self.put("/test/event_issue1880_2.ics", get_file_content("event_issue1880_2.ics"))

        request = """
        <C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
            <D:prop>
                <D:getetag>
                    <C:expand start="20250921T220000Z" end="20250928T220000Z"/>
                </D:getetag>
            </D:prop>
            <C:filter>
                <C:comp-filter name="VCALENDAR">
                    <C:comp-filter name="VEVENT">
                        <C:time-range start="20250921T220000Z" end="20250928T220000Z"/>
                    </C:comp-filter>
                </C:comp-filter>
            </C:filter>
        </C:calendar-query>
        """
        status, responses = self.report("/test", request)
        assert status == 207
        assert len(responses) == 2
        assert isinstance(responses["/test/event_issue1880_1.ics"], dict)
        assert isinstance(responses["/test/event_issue1880_2.ics"], dict)
        assert "D:getetag" in responses["/test/event_issue1880_1.ics"]
        assert "D:getetag" in responses["/test/event_issue1880_2.ics"]

    def test_report_getetag_expand_filter_positive1(self) -> None:
        """Test getetag with time-range filter and expand (not applicable), should return as matching filter range (example from #1812)."""
        self.mkcalendar("/test/")
        self.put("/test/event_issue1812_getetag.ics", get_file_content("event_issue1812_getetag.ics"))

        request = """
        <C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
            <D:prop>
                <D:getetag>
                    <C:expand start="20250706T220000Z" end="20250713T220000Z" />
                </D:getetag>
            </D:prop>
            <C:filter>
                <C:comp-filter name="VCALENDAR">
                    <C:comp-filter name="VEVENT">
                        <C:time-range start="20250716T220000Z" end="20250717T220000Z" />
                    </C:comp-filter>
                </C:comp-filter>
            </C:filter>
        </C:calendar-query>
        """
        status, responses = self.report("/test", request)
        assert status == 207
        assert len(responses) == 1
        assert isinstance(responses["/test/event_issue1812_getetag.ics"], dict)
        assert "D:getetag" in responses["/test/event_issue1812_getetag.ics"]

    def test_report_getetag_expand_filter_positive2(self) -> None:
        """Test getetag with time-range filter and expand, should return as matching filter range (example from #1812)."""
        self.mkcalendar("/test/")
        self.put("/test/event_issue1812.ics", get_file_content("event_issue1812.ics"))

        request = """
        <C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
            <D:prop>
                <D:getetag>
                   <C:expand start="20250706T220000Z" end="20250730T220000Z" />
                </D:getetag>
            </D:prop>
            <C:filter>
                <C:comp-filter name="VCALENDAR">
                    <C:comp-filter name="VEVENT">
                        <C:time-range start="20250716T220000Z" end="20250723T220000Z" />
                    </C:comp-filter>
                </C:comp-filter>
            </C:filter>
        </C:calendar-query>
        """
        status, responses = self.report("/test", request)
        assert status == 207
        assert len(responses) == 1
        assert isinstance(responses["/test/event_issue1812.ics"], dict)
        assert "D:getetag" in responses["/test/event_issue1812.ics"]

    def test_report_getetag_expand_filter_negative1(self) -> None:
        """Test getetag with time-range filter and expand, should not return anything (example from #1812)."""
        self.mkcalendar("/test/")
        self.put("/test/event_issue1812_getetag.ics", get_file_content("event_issue1812_getetag.ics"))

        request = """
        <C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
            <D:prop>
                <D:getetag>
                    <C:expand start="20250706T220000Z" end="20250713T220000Z" />
                </D:getetag>
            </D:prop>
            <C:filter>
                <C:comp-filter name="VCALENDAR">
                    <C:comp-filter name="VEVENT">
                        <C:time-range start="20250706T220000Z" end="20250713T220000Z" />
                    </C:comp-filter>
                </C:comp-filter>
            </C:filter>
        </C:calendar-query>
        """
        status, responses = self.report("/test", request)
        assert status == 207
        assert len(responses) == 0

    def test_report_getetag_expand_filter_negative2(self) -> None:
        """Test getetag with time-range filter and expand, should not return anything (example from #1812)."""
        self.mkcalendar("/test/")
        self.put("/test/event_issue1812_getetag.ics", get_file_content("event_issue1812_getetag.ics"))

        request = """
        <C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
            <D:prop>
                <D:getetag />
                <C:calendar-data>
                    <C:expand start="20240706T220000Z" end="20240713T220000Z" />
                </C:calendar-data>
            </D:prop>
            <C:filter>
                <C:comp-filter name="VCALENDAR">
                    <C:comp-filter name="VEVENT">
                        <C:time-range start="20250706T220000Z" end="20250713T220000Z" />
                    </C:comp-filter>
                </C:comp-filter>
            </C:filter>
        </C:calendar-query>
        """
        status, responses = self.report("/test", request)
        assert status == 207
        assert len(responses) == 0

    def test_report_getetag_expand_filter_negative3(self) -> None:
        """Test getetag with time-range filter and expand, should not return anything (example from #1812)."""
        self.mkcalendar("/test/")
        self.put("/test/event_issue1812_getetag.ics", get_file_content("event_issue1812_getetag.ics"))

        request = """
        <C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
            <D:prop>
                <C:calendar-data>
                    <C:expand start="20240706T220000Z" end="20240713T220000Z" />
                </C:calendar-data>
            </D:prop>
            <C:filter>
                <C:comp-filter name="VCALENDAR">
                    <C:comp-filter name="VEVENT">
                        <C:time-range start="20250706T220000Z" end="20250713T220000Z" />
                    </C:comp-filter>
                </C:comp-filter>
            </C:filter>
        </C:calendar-query>
        """
        status, responses = self.report("/test", request)
        assert status == 207
        assert len(responses) == 0

    def test_report_getetag_expand_filter_negative4(self) -> None:
        """Test getetag with time-range filter and expand, nothing returned as filter is not matching (example from #1812)."""
        self.mkcalendar("/test/")
        self.put("/test/event_issue1812.ics", get_file_content("event_issue1812.ics"))

        request = """
        <C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
            <D:prop>
                <D:getetag>
                   <C:expand start="20250706T220000Z" end="20250730T220000Z" />
                </D:getetag>
            </D:prop>
            <C:filter>
                <C:comp-filter name="VCALENDAR">
                    <C:comp-filter name="VEVENT">
                        <C:time-range start="20240716T220000Z" end="20240723T220000Z" />
                    </C:comp-filter>
                </C:comp-filter>
            </C:filter>
        </C:calendar-query>
        """
        status, responses = self.report("/test", request)
        assert status == 207
        assert len(responses) == 0

    def test_report_with_incompatible_recurrence_id_dt_types(self, caplog) -> None:
        """Test report with incompatible RECURRENCE-ID value types (RFC 5545 3.8.4.4)"""

        import logging
        caplog.set_level(logging.WARNING)

        event_id = "event_mixed_recurrence_id_dt_type"
        start = "20060103T000000Z"
        end = "20060105T000000Z"

        self.put("/calendar.ics/", get_file_content(f"{event_id}.ics"))

        request = f"""<?xml version="1.0" encoding="utf-8" ?>
        <C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
            <D:prop>
                <C:calendar-data>
                    <C:expand start="{start}" end="{end}"/>
                </C:calendar-data>
            </D:prop>
            <C:filter>
                <C:comp-filter name="VCALENDAR">
                    <C:comp-filter name="VEVENT">
                        <C:time-range start="{start}" end="{end}"/>
                    </C:comp-filter>
                </C:comp-filter>
            </C:filter>
        </C:calendar-query>
        """

        status, _, _ = self.request("REPORT", "/calendar.ics/", request)

        assert status == 400

        logs = caplog.messages
        error_logs = [log for log in logs if "incompatible RECURRENCE-ID value type" in log]
        assert len(error_logs) > 0
        assert event_id in error_logs[0]
        assert "base DTSTART is datetime" in error_logs[0]
        assert "override RECURRENCE-ID is date" in error_logs[0]

    def test_report_with_expand_property_all_day_event_overridden(self) -> None:
        self._test_expand(
            "event_full_day_rrule_overridden",
            "20060101T000000Z",
            "20060111T235959Z",
            ["RECURRENCE-ID:20060102", "RECURRENCE-ID:20060104", "RECURRENCE-ID:20060103"],
            ["DTSTART:20060102", "DTSTART:20060104", "DTSTART:20060110"],
            ["DTEND:20060103", "DTEND:20060105", "DTEND:20060111"],
            ONLY_DATES,
            2
        )

    def _expand_dtstarts(self, dates: str, start: str, end: str,
                         time_range: bool = True, extra: str = "") -> List[str]:
        """Return the DTSTART values of an expanded event with ``dates``."""
        self.mkcalendar("/test/")
        self.put("/test/event.ics", f"""\
BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Radicale//Test//EN
BEGIN:VEVENT
UID:event
DTSTAMP:20200101T000000Z
{dates}
SUMMARY:Event
END:VEVENT
{extra}END:VCALENDAR
""")
        time_range_filter = f'<C:time-range start="{start}" end="{end}"/>' if time_range else ""
        _, responses = self.report("/test/", f"""\
<C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop>
        <C:calendar-data>
            <C:expand start="{start}" end="{end}"/>
        </C:calendar-data>
    </D:prop>
    <C:filter>
        <C:comp-filter name="VCALENDAR">
            <C:comp-filter name="VEVENT">{time_range_filter}</C:comp-filter>
        </C:comp-filter>
    </C:filter>
</C:calendar-query>""")
        self.delete("/test/")
        dtstarts: List[str] = []
        for response in responses.values():
            assert isinstance(response, dict)
            status, element = response["C:calendar-data"]
            assert status == 200 and element.text
            assert "DTEND" not in element.text
            dtstarts.extend(line.split(":")[1] for line in element.text.splitlines()
                            if line.startswith("DTSTART"))
        return dtstarts

    @pytest.mark.parametrize("dates", [
        "DTSTART;VALUE=DATE:20200105\nRRULE:FREQ=YEARLY",
        "DTSTART;VALUE=DATE:20260105"])
    def test_expand_all_day_event_without_dtend(self, dates: str) -> None:
        """An all-day event without DTEND lasts the whole day."""
        for start, end in (("20260105T000000Z", "20260105T230000Z"),
                           ("20260105T040000Z", "20260106T040000Z"),
                           ("20260105T235959Z", "20260106T010000Z")):
            assert self._expand_dtstarts(dates, start, end) == ["20260105"]
        for start, end in (("20260104T000000Z", "20260104T230000Z"),
                           ("20260106T000000Z", "20260106T230000Z")):
            assert self._expand_dtstarts(dates, start, end) == []

    def test_expand_all_day_event_without_dtend_overridden(self) -> None:
        """A moved occurrence without DTEND lasts the whole day as well."""
        dates = "DTSTART;VALUE=DATE:20200105\nRRULE:FREQ=YEARLY"
        override = """\
BEGIN:VEVENT
UID:event
DTSTAMP:20200101T000000Z
RECURRENCE-ID;VALUE=DATE:20260105
DTSTART;VALUE=DATE:20260110
SUMMARY:Moved
END:VEVENT
"""
        assert self._expand_dtstarts(
            dates, "20260110T120000Z", "20260110T130000Z", extra=override) == ["20260110"]

    def test_expand_all_day_event_without_dtend_no_time_range(self) -> None:
        """The occurrence of the day before the range is not in it."""
        dates = "DTSTART;VALUE=DATE:20260101\nRRULE:FREQ=DAILY;COUNT=10"
        assert self._expand_dtstarts(
            dates, "20260105T000000Z", "20260105T230000Z", time_range=False) == ["20260105"]
        assert self._expand_dtstarts(
            dates, "20260105T120000Z", "20260105T130000Z", time_range=False) == ["20260105"]

    @pytest.mark.parametrize("dates,start,end,expected", [
        ("DTSTART;VALUE=DATE:20201231\nRRULE:FREQ=YEARLY",
         "99991231T120000Z", "99991231T130000Z", ["99991231"]),
        ("DTSTART;VALUE=DATE:99991231",
         "99991230T120000Z", "99991231T130000Z", ["99991231"]),
        ("DTSTART;VALUE=DATE:20200105\nRRULE:FREQ=YEARLY",
         "00010101T000000Z", "20210101T000000Z", ["20200105"])])
    def test_expand_all_day_event_without_dtend_limits(
            self, dates: str, start: str, end: str, expected: List[str]) -> None:
        """The added day does not exceed the first and last supported year."""
        assert self._expand_dtstarts(dates, start, end) == expected

    @pytest.mark.parametrize("dates", [
        "DTSTART:20200105T120000Z\nRRULE:FREQ=YEARLY",
        "DTSTART:20260105T120000Z"])
    def test_expand_event_without_dtend_at_start_of_range(self, dates: str) -> None:
        """An event without DTEND is found by a range that starts with it."""
        assert self._expand_dtstarts(
            dates, "20260105T120000Z", "20260105T130000Z") == ["20260105T120000Z"]
        assert self._expand_dtstarts(
            dates, "20260105T120001Z", "20260105T130000Z") == []

    @pytest.fixture(params=["UTC", "America/New_York"])
    def server_timezone(self, request: pytest.FixtureRequest,
                        monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
        """Run the test with this timezone as the local one of the server."""
        if not hasattr(time, "tzset"):
            pytest.skip("Not supported on Windows")
        with monkeypatch.context() as context:
            context.setenv("TZ", request.param)
            time.tzset()
            yield
        time.tzset()

    def _expanded_times(self, uid: str, start: str, end: str) -> List[List[str]]:
        """Return the lines with a time of each expanded VEVENT."""
        _, responses = self.report(
            "/calendar.ics/", self._req_with_expand(uid, start, end))
        response = responses[f"/calendar.ics/{uid}.ics"]
        assert isinstance(response, dict)
        status, element = response["C:calendar-data"]
        assert status == 200 and element.text
        return sorted(
            sorted(line for line in vevent.splitlines()
                   if line.startswith(("DTSTART", "DTEND", "RECURRENCE-ID")))
            for vevent in element.text.split("BEGIN:VEVENT")[1:])

    @pytest.mark.usefixtures("server_timezone")
    def test_report_with_expand_property_floating(self) -> None:
        """Expand a recurring event without timezone next to another event."""
        uid = "event_floating_weekly_rrule"
        # The times count as UTC to select the occurrences: the first one ends
        # when the range starts, and the last one starts after the range
        assert self._expanded_times(
            uid, "20260105T110000Z", "20260202T095959Z") == [
                [f"DTEND:{day}T110000", f"DTSTART:{day}T100000",
                 f"RECURRENCE-ID:{day}T100000"]
                for day in ("20260112", "20260119", "20260126")]
        # It does not hide another event of the calendar, with a timezone
        request = self._req_with_expand(
            uid, "20060102T000000Z", "20260106T000000Z")
        self.put("/calendar.ics/event_daily_rrule.ics",
                 get_file_content("event_daily_rrule.ics"))
        _, responses = self.report("/calendar.ics/", request)
        assert set(responses) == {
            f"/calendar.ics/{uid}.ics", "/calendar.ics/event_daily_rrule.ics"}

    @pytest.mark.usefixtures("server_timezone")
    def test_report_with_expand_property_floating_overridden(self) -> None:
        """Expand a recurring event without timezone with EXDATE and overwritten
        recurrences, one of them in UTC."""
        # The EXDATE at 10:00 must not exclude the RDATE at 15:00 on the same
        # day. It would, if it was converted from New York time to UTC
        assert self._expanded_times(
            "event_floating_weekly_rrule_overridden",
            "20260101T000000Z", "20260301T000000Z") == [
                ["DTEND:20260105T110000", "DTSTART:20260105T100000",
                 "RECURRENCE-ID:20260105T100000"],
                ["DTEND:20260112T160000", "DTSTART:20260112T150000",
                 "RECURRENCE-ID:20260112T150000"],
                ["DTEND:20260120T150000", "DTSTART:20260120T140000",
                 "RECURRENCE-ID:20260119T100000"],
                ["DTEND:20260127T150000Z", "DTSTART:20260127T140000Z",
                 "RECURRENCE-ID:20260126T100000"],
                ["DTEND:20260202T110000", "DTSTART:20260202T100000",
                 "RECURRENCE-ID:20260202T100000"]]

    def test_report_with_expand_property_strips_recurrence_properties(self) -> None:
        """Expanded instances must not retain recurrence properties.

        Regression test: the stored event has an RRULE and an RDATE but no
        EXDATE/EXRULE. Expanded VEVENT instances represent a single
        occurrence (identified by RECURRENCE-ID) and must not carry any
        recurrence-defining property (RRULE, RDATE, EXRULE, EXDATE).
        """
        uid = "event_rrule_rdate"
        start = "20060102T000000Z"
        end = "20060105T000000Z"

        # Baseline (no expand): the stored event still holds RRULE and RDATE.
        _, responses = self.report(
            "/calendar.ics/", self._req_without_expand(uid, start, end))
        response = responses[f"/calendar.ics/{uid}.ics"]
        assert isinstance(response, dict)
        status, element = response["C:calendar-data"]
        assert status == 200 and element.text
        assert "RRULE" in element.text
        assert "RDATE" in element.text

        # Expanded: individual instances must not carry recurrence properties.
        _, responses = self.report(
            "/calendar.ics/", self._req_with_expand(uid, start, end))
        response = responses[f"/calendar.ics/{uid}.ics"]
        assert isinstance(response, dict)
        status, element = response["C:calendar-data"]
        assert status == 200 and element.text
        assert "RECURRENCE-ID" in element.text
        assert "RRULE" not in element.text
        assert "RDATE" not in element.text
