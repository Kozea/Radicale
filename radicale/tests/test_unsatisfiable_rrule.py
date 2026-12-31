# This file is part of Radicale - CalDAV and CardDAV server
# Copyright © 2026 Peter Bieringer <pb@bieringer.de>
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

"""Recurrence rules that never match give no occurrences, and PUT rejects them
if it takes too much work to find that out."""

import datetime
import logging

import pytest
import vobject
from packaging.version import Version

from radicale import utils
from radicale.item import Item, check_and_sanitize_items
from radicale.item.filter import nonpositive_interval_rules, visit_time_ranges


def _ics(event_body: str) -> str:
    return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:test\r\n"
            + event_body + "END:VCALENDAR\r\n")


def _visit(body, range_fn, infinity_fn):
    item = Item(collection_path="calendar",
                vobject_item=vobject.readOne(_ics(body)))
    visit_time_ranges(
        item.vobject_item, "VEVENT", range_fn, infinity_fn,
        max_occurrences=5)


def _starts(vobject_item, child_name="VEVENT"):
    seen = []
    visit_time_ranges(vobject_item, child_name, lambda s, e, r: seen.append(s) or False,
                      lambda _start: False)
    return seen


# February 31st never exists.
_NEVER_VEVENT = _ics("BEGIN:VEVENT\r\nUID:never@example.com\r\n"
                     "DTSTAMP:20250101T000000Z\r\nDTSTART:20250101T100000Z\r\n"
                     "DURATION:PT1H\r\nRRULE:FREQ=DAILY;BYMONTH=2;BYMONTHDAY=31;COUNT=1\r\n"
                     "END:VEVENT\r\n")
# A VTODO without DTSTART starts at DUE.
_NEVER_VTODO = _ics("BEGIN:VTODO\r\nUID:todo@example.com\r\n"
                    "DTSTAMP:20250101T000000Z\r\nDUE:20250101T100000Z\r\n"
                    "RRULE:FREQ=DAILY;BYMONTH=2;BYMONTHDAY=31;COUNT=1\r\n"
                    "END:VTODO\r\n")
# February 30th does not exist either, but every 4th year is soon scanned.
_NEVER_BUT_CHEAP = "RRULE:FREQ=YEARLY;INTERVAL=4;BYMONTH=2;BYMONTHDAY=30"


def test_put_of_month_outside_1_to_12_before_a_valid_one_passes():
    _put(_event("RRULE:FREQ=YEARLY;BYMONTH=13,1;COUNT=2"))


# --- REPORT finds no occurrence of a rule which never matches ---------------

@pytest.mark.parametrize("text,child_name", [
    (_NEVER_VEVENT, "VEVENT"),
    (_NEVER_VTODO, "VTODO"),
], ids=["VEVENT", "VTODO"])
def test_report_of_unsatisfiable_rrule_is_stopped(caplog, text, child_name):
    caplog.set_level(logging.WARNING, logger="radicale")
    if Version(utils.package_version("vobject")) < Version("0.9.14"):
        assert _starts(vobject.readOne(text), child_name) == []
        assert "take too much work" in caplog.text
    else:
        with pytest.raises(ValueError, match="Recurrence rule never matches"):
            assert _starts(vobject.readOne(text), child_name) == []


def test_report_of_unsatisfiable_rrule_within_the_budget(caplog):
    caplog.set_level(logging.WARNING, logger="radicale")
    # DTSTART is not an occurrence either.
    if Version(utils.package_version("vobject")) < Version("0.9.14"):
        assert _starts(_event(_NEVER_BUT_CHEAP)) == []
        assert "too much work" not in caplog.text
    else:
        with pytest.raises(ValueError, match="Recurrence rule never matches"):
            assert _starts(_event(_NEVER_BUT_CHEAP)) == []


@pytest.mark.parametrize("lines", [
    ("RRULE:FREQ=WEEKLY;COUNT=3", _NEVER_BUT_CHEAP),
    (_NEVER_BUT_CHEAP, "RRULE:FREQ=WEEKLY;COUNT=3"),
    # With an RDATE line, vobject counts DTSTART as well.
    (_NEVER_BUT_CHEAP, "RDATE:20250201T100000Z,20250202T100000Z"),
])
def test_report_of_unsatisfiable_line_finds_those_of_the_other_line(lines):
    if Version(utils.package_version("vobject")) < Version("0.9.14"):
        assert len(_starts(_event(*lines))) == 3
    else:
        with pytest.raises(ValueError, match="Recurrence rule never matches"):
            assert len(_starts(_event(*lines))) == 3


def test_satisfiable_rrule_is_still_expanded():
    body = ("BEGIN:VEVENT\r\nUID:daily@example.com\r\n"
            "DTSTAMP:20250101T000000Z\r\nDTSTART:20250101T100000Z\r\n"
            "DURATION:PT1H\r\nRRULE:FREQ=DAILY;COUNT=3\r\n"
            "END:VEVENT\r\n")
    seen = []
    _visit(body, lambda s, e, r: seen.append(s) or False,
           lambda _start: False)
    assert len(seen) == 3


# --- PUT-time rejection ------------------------------------------------------

@pytest.mark.parametrize("text", [_NEVER_VEVENT, _NEVER_VTODO], ids=["VEVENT", "VTODO"])
def test_put_of_unsatisfiable_rrule_is_rejected(text):
    if Version(utils.package_version("vobject")) < Version("0.9.14"):
        with pytest.raises(ValueError, match="takes too much work to expand"):
            _put(vobject.readOne(text))
    else:
        with pytest.raises(ValueError, match="Invalid recurrence rules"):
            _put(vobject.readOne(text))


@pytest.mark.parametrize("lines", [
    (_NEVER_BUT_CHEAP,),
    (_NEVER_BUT_CHEAP + ";COUNT=1",),
    ("RRULE:FREQ=WEEKLY;COUNT=3", _NEVER_BUT_CHEAP.replace("RRULE", "EXRULE")),
], ids=" ".join)
def test_put_of_unsatisfiable_rrule_within_the_budget_passes(lines):
    if Version(utils.package_version("vobject")) < Version("0.9.14"):
        _put(_event(*lines))
    else:
        with pytest.raises(ValueError, match="Invalid recurrence rule"):
            _put(_event(*lines))


def test_put_of_unsatisfiable_rrule_is_rejected_interval_0_with_until():
    text = vobject.readOne(_ics(
        "BEGIN:VEVENT\r\nUID:never@example.com\r\n"
        "DTSTAMP:20250101T000000Z\r\nDTSTART:20250101T100000Z\r\n"
        "DURATION:PT1H\r\nRRULE:FREQ=DAILY;INTERVAL=0;UNTIL=20991231T000000Z\r\n"
        "END:VEVENT\r\n"))
    with pytest.raises(ValueError, match="INTERVAL <= 0"):
        check_and_sanitize_items([text], max_vevent_rrule_occurrence=50000, tag="VCALENDAR")


def test_put_of_unsatisfiable_rrule_is_rejected_interval_0_with_count():
    text = vobject.readOne(_ics(
        "BEGIN:VEVENT\r\nUID:never@example.com\r\n"
        "DTSTAMP:20250101T000000Z\r\nDTSTART:20250101T100000Z\r\n"
        "DURATION:PT1H\r\nRRULE:FREQ=DAILY;INTERVAL=0;COUNT=5\r\n"
        "END:VEVENT\r\n"))
    with pytest.raises(ValueError, match="INTERVAL <= 0"):
        check_and_sanitize_items([text], max_vevent_rrule_occurrence=50000, tag="VCALENDAR")


def test_put_of_satisfiable_rrule_still_passes():
    text = vobject.readOne(_ics(
        "BEGIN:VEVENT\r\nUID:daily@example.com\r\n"
        "DTSTAMP:20250101T000000Z\r\nDTSTART:20250101T100000Z\r\n"
        "DURATION:PT1H\r\nRRULE:FREQ=DAILY;BYMONTH=2;BYMONTHDAY=29;COUNT=1\r\n"
        "END:VEVENT\r\n"))
    check_and_sanitize_items([text], max_vevent_rrule_occurrence=50000, tag="VCALENDAR")


def _event(*lines, dtstart="20250101T100000Z"):
    return vobject.readOne(_ics(
        "BEGIN:VEVENT\r\nUID:test@example.com\r\nDTSTAMP:20250101T000000Z\r\n"
        "DTSTART:" + dtstart + "\r\n" + "".join(line + "\r\n" for line in lines) +
        "END:VEVENT\r\n"))


def _put(vobject_item, limit=10000):
    check_and_sanitize_items([vobject_item], max_vevent_rrule_occurrence=limit, tag="VCALENDAR")


def test_put_count_stops_one_past_the_limit():
    # The UNTIL estimate sees 10000 days, but BYHOUR and BYMINUTE make 14.4
    # million occurrences.
    with pytest.raises(ValueError, match=r": 10001 \(limit: 10000\)"):
        _put(_event("RRULE:FREQ=DAILY;BYHOUR=" + ",".join(map(str, range(24))) +
                    ";BYMINUTE=" + ",".join(map(str, range(60))) + ";UNTIL=20520519T000000Z",
                    dtstart="20250101T000000Z"))


# --- every RRULE and EXRULE line is checked ---------------------------------

@pytest.mark.parametrize("line", [
    "RRULE:FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30;COUNT=1",
    # An EXRULE that never matches excludes nothing, but dateutil scans it.
    "EXRULE:FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30",
])
def test_put_of_unsatisfiable_later_line_is_rejected(line):
    if Version(utils.package_version("vobject")) < Version("0.9.14"):
        with pytest.raises(ValueError, match="takes too much work to expand"):
            _put(_event("RRULE:FREQ=WEEKLY;COUNT=3", line))
    else:
        with pytest.raises(ValueError, match="Invalid recurrence rules"):
            _put(_event("RRULE:FREQ=WEEKLY;COUNT=3", line))


@pytest.mark.parametrize("line", [
    "RRULE:FREQ=YEARLY;BYMONTH=x",
    "RRULE:FREQ=YEARLY;BYWEEKNO=1;WKST=",
    "RRULE:FREQ=YEARLY;BYMONTH=",
    "RRULE:FREQ=YEARLY;BYDAY=XX",
    "EXRULE:FREQ=YEARLY;BYMONTHDAY=",
])
def test_put_of_malformed_later_line_is_reported_by_vobject(line):
    with pytest.raises(ValueError, match="Invalid recurrence rules"):
        _put(_event("RRULE:FREQ=WEEKLY;COUNT=3", line))


# --- the EXRULE lines of a component without RRULE are checked -------------

@pytest.mark.parametrize("exrule,message", [
    ("FREQ=YEARLY;BYMONTH=x", "Invalid recurrence rules"),
    ("FREQ=YEARLY;BYDAY=XX", "Invalid recurrence rules"),
    ("FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=28", None),
])
def test_put_of_exrule_without_rrule(exrule, message):
    vobject_item = _event("RDATE:20250201T100000Z", "EXRULE:" + exrule)
    if message is None:
        _put(vobject_item)
    else:
        with pytest.raises(ValueError, match=message):
            _put(vobject_item)


def test_put_of_unsatisfiable_exrule_in_vtodo_with_due_is_rejected():
    if Version(utils.package_version("vobject")) < Version("0.9.14"):
        with pytest.raises(ValueError, match="takes too much work to expand"):
            _put(vobject.readOne(_ics(
                "BEGIN:VTODO\r\nUID:todo@example.com\r\n"
                "DTSTAMP:20250101T000000Z\r\nDUE:20250101T100000Z\r\n"
                "RDATE:20250201T100000Z\r\nEXRULE:FREQ=DAILY;BYMONTH=2;BYMONTHDAY=31\r\n"
                "END:VTODO\r\n")))
    else:
        with pytest.raises(ValueError, match="Invalid recurrence rule"):
            _put(vobject.readOne(_ics(
                "BEGIN:VTODO\r\nUID:todo@example.com\r\n"
                "DTSTAMP:20250101T000000Z\r\nDUE:20250101T100000Z\r\n"
                "RDATE:20250201T100000Z\r\nEXRULE:FREQ=DAILY;BYMONTH=2;BYMONTHDAY=31\r\n"
                "END:VTODO\r\n")))


# --- the rule set is counted only when there is one --------------------------

# The lower-case spelling was taken for infinite. It is taken for finite
# since the comparison ignores case, so it reaches the check for a
# missing rule set.
@pytest.mark.parametrize("line", [
    "RRULE:FREQ=DAILY;COUNT=3", "RRULE:freq=daily;count=3", "EXRULE:FREQ=DAILY;COUNT=3"])
def test_put_of_vtodo_without_start_is_accepted(line):
    # vobject has no rule set without DTSTART or DUE.
    _put(vobject.readOne(_ics("BEGIN:VTODO\r\nUID:todo@example.com\r\n"
                              "DTSTAMP:20250101T000000Z\r\n" + line + "\r\nEND:VTODO\r\n")))


# --- the rule set is infinite if any RRULE line is --------------------------

def test_put_of_infinite_later_line_is_not_counted():
    _put(_event("RRULE:FREQ=WEEKLY;COUNT=1", "RRULE:FREQ=SECONDLY"))


@pytest.mark.parametrize("first_line", [
    # dateutil reads the parts in any case and order, so this set is finite.
    "RRULE:COUNT=1;FREQ=WEEKLY",
    "RRULE:freq=weekly;count=1",
])
def test_put_of_finite_rule_set_is_counted(first_line):
    with pytest.raises(ValueError, match=r": 10001 \(limit: 10000\)"):
        _put(_event(first_line, "RRULE:FREQ=MINUTELY;COUNT=20000"))


# --- INTERVAL <= 0 (dateutil never advances the period, #1441) --------------

@pytest.mark.parametrize("rrule,dtstart", [
    ("FREQ=DAILY;INTERVAL=0;UNTIL=20991231T000000Z", datetime.date(2025, 1, 1)),
    ("FREQ=DAILY;INTERVAL=-1;COUNT=5", datetime.date(2025, 1, 1)),
    # The part comparison ignores case.
    ("FREQ=DAILY;interval=0;UNTIL=20991231T000000Z", datetime.date(2025, 1, 1)),
])
def test_nonpositive_interval_rules_finds_them(rrule, dtstart):
    assert list(nonpositive_interval_rules([rrule])) == [rrule]


@pytest.mark.parametrize("rrule", [
    "FREQ=DAILY;COUNT=3",            # omitted INTERVAL defaults to 1
    "FREQ=DAILY;INTERVAL=30;COUNT=3",
    "FREQ=DAILY;INTERVAL=x",         # malformed is left to vobject and dateutil
    "FREQ=DAILY;INTERVAL=;COUNT=3",
])
def test_nonpositive_interval_rules_leaves_others_alone(rrule):
    assert list(nonpositive_interval_rules([rrule])) == []


@pytest.mark.parametrize("line", [
    "RRULE:FREQ=DAILY;INTERVAL=0;UNTIL=20991231T000000Z",
    "RRULE:FREQ=DAILY;INTERVAL=0;COUNT=5",
    "RRULE:FREQ=DAILY;INTERVAL=-1;COUNT=5",
    "RRULE:freq=daily;interval=0;count=5",
    # An EXRULE is merged into the same set and scanned by dateutil, too.
    "EXRULE:FREQ=DAILY;INTERVAL=0;UNTIL=20991231T000000Z",
])
def test_put_of_later_line_with_nonpositive_interval_is_rejected(line):
    with pytest.raises(ValueError, match="INTERVAL <= 0"):
        _put(_event("RRULE:FREQ=WEEKLY;COUNT=3", line))


def test_put_of_exrule_without_rrule_with_nonpositive_interval_is_rejected():
    with pytest.raises(ValueError, match="INTERVAL <= 0"):
        _put(_event("RDATE:20250201T100000Z",
                    "EXRULE:FREQ=DAILY;INTERVAL=0;UNTIL=20991231T000000Z"))


def test_put_of_vtodo_with_nonpositive_interval_is_rejected():
    with pytest.raises(ValueError, match="INTERVAL <= 0"):
        _put(vobject.readOne(_ics(
            "BEGIN:VTODO\r\nUID:todo@example.com\r\n"
            "DTSTAMP:20250101T000000Z\r\nDUE:20250101T100000Z\r\n"
            "RRULE:FREQ=DAILY;INTERVAL=0;UNTIL=20991231T000000Z\r\n"
            "END:VTODO\r\n")))


def test_put_of_vtodo_without_start_with_nonpositive_interval_is_rejected():
    # The textual check runs before anything that needs DTSTART or DUE.
    with pytest.raises(ValueError, match="INTERVAL <= 0"):
        _put(vobject.readOne(_ics(
            "BEGIN:VTODO\r\nUID:todo@example.com\r\n"
            "DTSTAMP:20250101T000000Z\r\n"
            "RRULE:FREQ=DAILY;INTERVAL=0;UNTIL=20991231T000000Z\r\n"
            "END:VTODO\r\n")))


# --- REPORT skips the expansion instead of hanging --------------------------

@pytest.mark.parametrize("interval", ["0", "-1"])
def test_report_of_nonpositive_interval_does_not_hang(caplog, interval):
    # Without the guard, expansion of the UNTIL variant never terminates
    # (dateutil issue #1441), so this test only passes with the guard.
    caplog.set_level(logging.WARNING, logger="radicale")
    body = ("BEGIN:VEVENT\r\nUID:frozen@example.com\r\n"
            "DTSTAMP:20250101T000000Z\r\nDTSTART:20250101T100000Z\r\n"
            "DURATION:PT1H\r\n"
            "RRULE:FREQ=DAILY;INTERVAL=" + interval + ";UNTIL=20991231T000000Z\r\n"
            "SUMMARY:frozen\r\nEND:VEVENT\r\n")
    seen = []

    def range_fn(start, end, is_recurrence):
        seen.append((start, end, is_recurrence))
        return False

    if Version(utils.package_version("vobject")) < Version("0.9.14"):
        _visit(body, range_fn, lambda _start: False)
        assert seen == []
        assert "INTERVAL <= 0" in caplog.text
    else:
        with pytest.raises(ValueError, match="Invalid recurrence rule"):
            _visit(body, range_fn, lambda _start: False)


def test_report_of_nonpositive_interval_with_count_is_skipped(caplog):
    caplog.set_level(logging.WARNING, logger="radicale")
    body = ("BEGIN:VEVENT\r\nUID:frozen@example.com\r\n"
            "DTSTAMP:20250101T000000Z\r\nDTSTART:20250101T100000Z\r\n"
            "DURATION:PT1H\r\nRRULE:FREQ=DAILY;INTERVAL=0;COUNT=5\r\n"
            "SUMMARY:frozen\r\nEND:VEVENT\r\n")
    if Version(utils.package_version("vobject")) < Version("0.9.14"):
        seen = []
        _visit(body, lambda s, e, r: seen.append(s) or False, lambda _start: False)
        assert seen == []
        assert "INTERVAL <= 0" in caplog.text
    else:
        with pytest.raises(ValueError, match="Invalid recurrence rule"):
            _visit(body, lambda s, e, r: seen.append(s) or False, lambda _start: False)


def test_report_of_exrule_with_nonpositive_interval_is_skipped(caplog):
    caplog.set_level(logging.WARNING, logger="radicale")
    body = ("BEGIN:VEVENT\r\nUID:frozen@example.com\r\n"
            "DTSTAMP:20250101T000000Z\r\nDTSTART:20250101T100000Z\r\n"
            "DURATION:PT1H\r\nRDATE:20250201T100000Z\r\n"
            "EXRULE:FREQ=DAILY;INTERVAL=0;UNTIL=20991231T000000Z\r\n"
            "END:VEVENT\r\n")
    if Version(utils.package_version("vobject")) < Version("0.9.14"):
        seen = []
        _visit(body, lambda s, e, r: seen.append(s) or False, lambda _start: False)
        assert seen == []
        assert "INTERVAL <= 0" in caplog.text
    else:
        with pytest.raises(ValueError, match="Invalid recurrence rule"):
            _visit(body, lambda s, e, r: seen.append(s) or False, lambda _start: False)
