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

"""Unsatisfiable recurrence rules are rejected and never expanded."""

import datetime
import logging

import dateutil.rrule
import pytest
import vobject

from radicale.item import Item, check_and_sanitize_items
from radicale.item.filter import (_rrule_weekno_matches,
                                  nonpositive_interval_rules,
                                  probe_rrule_satisfiable, unsatisfiable_rules,
                                  visit_time_ranges)


def _ics(event_body: str) -> str:
    return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:test\r\n"
            + event_body + "END:VCALENDAR\r\n")


def _visit(body, range_fn, infinity_fn):
    item = Item(collection_path="calendar",
                vobject_item=vobject.readOne(_ics(body)))
    visit_time_ranges(
        item.vobject_item, "VEVENT", range_fn, infinity_fn,
        max_occurrences=5)


# --- probe_rrule_satisfiable ------------------------------------------------

@pytest.mark.parametrize("rrule,dtstart", [
    # The reported DoS repro: February 31st never exists.
    ("FREQ=DAILY;BYMONTH=2;BYMONTHDAY=31;COUNT=1", datetime.date(2025, 1, 1)),
    # 30-day months with month-day 31.
    ("FREQ=MONTHLY;BYMONTHDAY=31;BYMONTH=4,6,9,11;COUNT=1", datetime.date(2025, 1, 1)),
    # RFC 5545 limits BYMONTHDAY to 1..31 / -31..-1, so within the
    # legal negative range no single value is unsatisfiable (-31 is day 1
    # of a 31-day month). Use a valid combination instead: February 30
    # never exists.
    ("FREQ=MONTHLY;BYMONTHDAY=30;BYMONTH=2;COUNT=1", datetime.date(2025, 1, 1)),
    # Time-level frequency with unsatisfiable date parts.
    ("FREQ=MINUTELY;BYMONTHDAY=31;BYMONTH=2;COUNT=1", datetime.date(2025, 1, 1)),
    # The last ISO week of a year never falls in June.
    ("FREQ=YEARLY;BYWEEKNO=-1;BYMONTH=6", datetime.date(2025, 1, 1)),
    # dateutil maps a negative week only into the year it counts back in,
    # so the days of the next year's week 1 at the end of December never
    # match -52.
    ("FREQ=YEARLY;BYWEEKNO=-52;BYMONTH=12;BYMONTHDAY=29,30,31", datetime.date(2025, 1, 1)),
    # dateutil accepts a month outside 1..12 and never matches it.
    ("FREQ=YEARLY;BYMONTH=0,13", datetime.date(2025, 1, 1)),
])
def test_probe_rejects_unsatisfiable_rules(rrule, dtstart):
    assert not probe_rrule_satisfiable(rrule, dtstart)


def test_probe_matches_byweekno_as_dateutil_does():
    # 1992 has 53 ISO weeks; dateutil puts 1994-01-01, in ISO week 52 of
    # 1993, in week 53, and 1995-01-01, in ISO week 52 of 1994, in week 52.
    start, end = datetime.datetime(1992, 1, 1), datetime.datetime(1995, 1, 31)
    for weeks in [[w] for w in range(-53, 54) if w] + [[-1, 53], [1, -52]]:
        expanded = {d.date() for d in dateutil.rrule.rrule(
            dateutil.rrule.DAILY, byweekno=weeks, dtstart=start, until=end)}
        day = start.date()
        while day <= end.date():
            assert _rrule_weekno_matches(day, weeks) == (day in expanded), (day, weeks)
            day += datetime.timedelta(days=1)


@pytest.mark.parametrize("rrule,dtstart", [
    # Feb 29 does not exist from 2100 to 2103 but does exist within the
    # 400-year window: must NOT be rejected.
    ("FREQ=DAILY;BYMONTH=2;BYMONTHDAY=29", datetime.date(2100, 1, 1)),
    # No date-level parts at all.
    ("FREQ=DAILY;COUNT=10", datetime.date(2025, 1, 1)),
    # Ordinal BYDAY: probe strips ordinals (safe false-negative direction).
    ("FREQ=MONTHLY;BYDAY=5MO;COUNT=1", datetime.date(2025, 1, 1)),
    # INTERVAL may skip the matching month for a long time.
    ("FREQ=DAILY;INTERVAL=30;BYMONTH=2;COUNT=1", datetime.date(2025, 1, 1)),
    # WKST other than MO with BYWEEKNO: probe skips the week check.
    ("FREQ=YEARLY;BYWEEKNO=53;WKST=SU;COUNT=1", datetime.date(2025, 1, 1)),
    # December 28 is always in the last ISO week (2029-12-28 is a Friday).
    ("FREQ=YEARLY;BYWEEKNO=-1;BYMONTH=12;BYMONTHDAY=28;BYDAY=FR", datetime.date(2025, 1, 1)),
    # A January 3 that is a Sunday is in the last ISO week of the year before.
    ("FREQ=YEARLY;BYWEEKNO=-1;BYMONTH=1;BYMONTHDAY=3", datetime.date(2025, 1, 1)),
    # dateutil matches the months within 1..12, whatever their order.
    ("FREQ=YEARLY;BYMONTH=13,1", datetime.date(2025, 1, 1)),
])
def test_probe_accepts_satisfiable_rules(rrule, dtstart):
    assert probe_rrule_satisfiable(rrule, dtstart)


def test_put_of_month_outside_1_to_12_before_a_valid_one_passes():
    _put(_event("RRULE:FREQ=YEARLY;BYMONTH=13,1;COUNT=2"))


# --- visit_time_ranges skips the expansion ----------------------------------

def test_unsatisfiable_rrule_is_not_expanded():
    body = ("BEGIN:VEVENT\r\nUID:never@example.com\r\n"
            "DTSTAMP:20250101T000000Z\r\nDTSTART:20250101T100000Z\r\n"
            "DURATION:PT1H\r\nRRULE:FREQ=DAILY;BYMONTH=2;BYMONTHDAY=31;COUNT=1\r\n"
            "SUMMARY:never\r\nEND:VEVENT\r\n")
    seen = []

    def range_fn(start, end, is_recurrence):
        seen.append((start, end, is_recurrence))
        return False

    _visit(body, range_fn, lambda _start: False)
    assert seen == []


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

def test_put_of_unsatisfiable_rrule_is_rejected():
    text = vobject.readOne(_ics(
        "BEGIN:VEVENT\r\nUID:never@example.com\r\n"
        "DTSTAMP:20250101T000000Z\r\nDTSTART:20250101T100000Z\r\n"
        "DURATION:PT1H\r\nRRULE:FREQ=DAILY;BYMONTH=2;BYMONTHDAY=31;COUNT=1\r\n"
        "END:VEVENT\r\n"))
    with pytest.raises(ValueError, match="has no occurrences"):
        check_and_sanitize_items([text], max_vevent_rrule_occurrence=50000, tag="VCALENDAR")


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


# --- every RRULE and EXRULE line is probed ----------------------------------

@pytest.mark.parametrize("line", [
    "RRULE:FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30;COUNT=1",
    # An EXRULE that never matches excludes nothing, but dateutil scans it.
    "EXRULE:FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30",
])
def test_put_of_unsatisfiable_later_line_is_rejected(line):
    with pytest.raises(ValueError, match="never matches"):
        _put(_event("RRULE:FREQ=WEEKLY;COUNT=3", line))


@pytest.mark.parametrize("line", [
    "RRULE:FREQ=YEARLY;BYMONTH=x",
    "RRULE:FREQ=YEARLY;BYWEEKNO=1;WKST=",
    # The probe evaluates these, and finds that they never match.
    "RRULE:FREQ=YEARLY;BYMONTH=",
    "RRULE:FREQ=YEARLY;BYDAY=XX",
    "EXRULE:FREQ=YEARLY;BYMONTHDAY=",
])
def test_put_of_malformed_later_line_is_reported_by_vobject(line):
    with pytest.raises(ValueError, match="Invalid recurrence rules"):
        _put(_event("RRULE:FREQ=WEEKLY;COUNT=3", line))


def test_unsatisfiable_rules_probes_every_rule():
    rules = ["FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30", "FREQ=DAILY",
             "FREQ=YEARLY;BYMONTH=x", "FREQ=MONTHLY;BYMONTHDAY=31;BYMONTH=4"]
    # A rule the probe cannot evaluate is not yielded.
    assert list(unsatisfiable_rules(rules, datetime.date(2025, 1, 1))) == [rules[0], rules[3]]


# --- a VTODO without DTSTART starts at DUE ----------------------------------

def _starts(vobject_item, child_name="VEVENT"):
    seen = []
    visit_time_ranges(vobject_item, child_name, lambda s, e, r: seen.append(s) or False,
                      lambda _start: False)
    return seen


_VTODO_DUE_ONLY = _ics("BEGIN:VTODO\r\nUID:todo@example.com\r\n"
                       "DTSTAMP:20250101T000000Z\r\nDUE:20250101T100000Z\r\n"
                       "RRULE:FREQ=DAILY;BYMONTH=2;BYMONTHDAY=31;COUNT=1\r\n"
                       "END:VTODO\r\n")


def test_put_of_vtodo_without_dtstart_is_probed_from_due():
    with pytest.raises(ValueError, match="has no occurrences"):
        _put(vobject.readOne(_VTODO_DUE_ONLY))


def test_put_of_vtodo_without_dtstart_probes_later_lines_from_due():
    with pytest.raises(ValueError, match="never matches"):
        _put(vobject.readOne(_ics(
            "BEGIN:VTODO\r\nUID:todo@example.com\r\n"
            "DTSTAMP:20250101T000000Z\r\nDUE:20250101T100000Z\r\n"
            "RRULE:FREQ=WEEKLY;COUNT=3\r\n"
            "RRULE:FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30\r\n"
            "END:VTODO\r\n")))


def test_report_of_vtodo_without_dtstart_is_probed_from_due(caplog):
    caplog.set_level(logging.WARNING, logger="radicale")
    assert _starts(vobject.readOne(_VTODO_DUE_ONLY), "VTODO") == []
    assert "unsatisfiable recurrence rule" in caplog.text


# --- the EXRULE lines of a component without RRULE are probed --------------

@pytest.mark.parametrize("exrule,message", [
    ("FREQ=DAILY;BYMONTH=2;BYMONTHDAY=31", "never matches"),
    ("FREQ=YEARLY;BYMONTH=x", "Invalid recurrence rules"),
    # The probe evaluates it, and finds that it never matches.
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


def test_put_of_exrule_without_rrule_in_vtodo_is_probed_from_due():
    with pytest.raises(ValueError, match="never matches"):
        _put(vobject.readOne(_ics(
            "BEGIN:VTODO\r\nUID:todo@example.com\r\n"
            "DTSTAMP:20250101T000000Z\r\nDUE:20250101T100000Z\r\n"
            "RDATE:20250201T100000Z\r\nEXRULE:FREQ=DAILY;BYMONTH=2;BYMONTHDAY=31\r\n"
            "END:VTODO\r\n")))


@pytest.mark.parametrize("lines", [
    ("RRULE:FREQ=WEEKLY;COUNT=3", "RRULE:FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30"),
    ("RRULE:FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30", "RRULE:FREQ=WEEKLY;COUNT=3"),
])
def test_report_leaves_a_line_the_probe_raises_on_to_dateutil(lines):
    # From DTSTART in 9700 the probe runs past the year 9999.
    assert len(_starts(_event(*lines, dtstart="97000101T100000Z"))) == 3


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

    _visit(body, range_fn, lambda _start: False)
    assert seen == []
    assert "INTERVAL <= 0" in caplog.text


def test_report_of_nonpositive_interval_with_count_is_skipped(caplog):
    caplog.set_level(logging.WARNING, logger="radicale")
    body = ("BEGIN:VEVENT\r\nUID:frozen@example.com\r\n"
            "DTSTAMP:20250101T000000Z\r\nDTSTART:20250101T100000Z\r\n"
            "DURATION:PT1H\r\nRRULE:FREQ=DAILY;INTERVAL=0;COUNT=5\r\n"
            "SUMMARY:frozen\r\nEND:VEVENT\r\n")
    seen = []
    _visit(body, lambda s, e, r: seen.append(s) or False, lambda _start: False)
    assert seen == []
    assert "INTERVAL <= 0" in caplog.text


def test_report_of_exrule_with_nonpositive_interval_is_skipped(caplog):
    caplog.set_level(logging.WARNING, logger="radicale")
    body = ("BEGIN:VEVENT\r\nUID:frozen@example.com\r\n"
            "DTSTAMP:20250101T000000Z\r\nDTSTART:20250101T100000Z\r\n"
            "DURATION:PT1H\r\nRDATE:20250201T100000Z\r\n"
            "EXRULE:FREQ=DAILY;INTERVAL=0;UNTIL=20991231T000000Z\r\n"
            "END:VEVENT\r\n")
    seen = []
    _visit(body, lambda s, e, r: seen.append(s) or False, lambda _start: False)
    assert seen == []
    assert "INTERVAL <= 0" in caplog.text
