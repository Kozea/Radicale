# This file is part of Radicale - CalDAV and CardDAV server
# Copyright © 2026 Jesse Bedard <jesse@bedards.net>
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

"""The work to expand recurrence rules is limited by a budget."""

import datetime
import itertools
import logging
import random
import xml.etree.ElementTree as ET

import dateutil.rrule
import pytest
import vobject
from packaging.version import Version

from radicale import utils
from radicale.app import report as radicale_report
from radicale.item import Item, check_and_sanitize_items
from radicale.item import filter as radicale_filter
from radicale.item import read_components
from radicale.tests import BaseTest
from radicale.tests.test_cov_app import _grant

UTC = datetime.timezone.utc
TOO_MUCH = "takes too much work to expand"  # what PUT says
STOPPED = "take too much work"  # what the warning of a REPORT says
# A day is a set of one occurrence, so there is no second one to select.
NEVER = "RRULE:FREQ=DAILY;BYSETPOS=2"
# A date for each year up to 9998, and an EXRULE that takes none of them:
# dateutil moves the EXRULE through every day up to each of them.
YEARLY_DATES = "RDATE:" + ",".join("%d0601T100000Z" % y for y in range(2026, 9999))
BETWEEN_DATES = (YEARLY_DATES, "EXRULE:FREQ=DAILY;BYHOUR=1")


def _calendar(*lines, dtstart="DTSTART:20250101T100000Z", uid="event"):
    return "\r\n".join([
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:test", "BEGIN:VEVENT",
        "UID:" + uid, "DTSTAMP:20250101T000000Z", dtstart, *lines,
        "END:VEVENT", "END:VCALENDAR", ""])


def _event(*lines, **kwargs):
    return vobject.readOne(_calendar(*lines, **kwargs))


def _put(*lines, **kwargs):
    check_and_sanitize_items([_event(*lines, **kwargs)],
                             max_vevent_rrule_occurrence=10000, tag="VCALENDAR")


AUTUMN = "RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU"
SPRING = "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU"


def _zone(tzid, *parts):
    """A VTIMEZONE with these (DTSTART, rule) parts."""
    lines = ["BEGIN:VTIMEZONE", "TZID:" + tzid]
    for i, (dtstart, rule) in enumerate(parts):
        kind = "DAYLIGHT" if i else "STANDARD"
        lines += ["BEGIN:" + kind, "DTSTART:" + dtstart, "TZOFFSETFROM:+0%d00" % (2 - i),
                  "TZOFFSETTO:+0%d00" % (1 + i), rule, "END:" + kind]
    return "\r\n".join(lines + ["END:VTIMEZONE", ""])


def _zone_calendar(*parts):
    """An event in a timezone with these parts, between two other zones."""
    other = ("19961027T030000", AUTUMN), ("19810329T020000", SPRING)
    zones = _zone("first", *other) + _zone("zone", *parts) + _zone("last", *other)
    return _calendar(dtstart="DTSTART;TZID=zone:20250601T100000").replace(
        "BEGIN:VEVENT", zones + "BEGIN:VEVENT")


@pytest.mark.parametrize("freq, parts, steps", [
    # one to each occurrence after the first, and one that finds that COUNT
    # ends the rule
    *((freq, {}, 100) for freq in range(7)),
    # the first step is another one if the week starts after DTSTART's day
    (dateutil.rrule.WEEKLY, {"wkst": 6}, 100),
    # dateutil steps to the next value of the unit of FREQ in another place:
    # 1 step from 10 to 12 and 11 to the next 10, or 30 to each half
    (dateutil.rrule.HOURLY, {"interval": 2, "byhour": (10, 12)}, 50 * (1 + 11)),
    (dateutil.rrule.MINUTELY, {"byminute": (0, 30)}, 100 * 30),
    (dateutil.rrule.SECONDLY, {"bysecond": (0, 30)}, 100 * 30),
])
def test_every_step_of_a_scan_is_charged(freq, parts, steps):
    """The whole limit rests on dateutil adding the INTERVAL of a rule (for
    FREQ=WEEKLY, multiplying it) at every step of a scan. This fails if a
    future dateutil stops doing that: a rule of that FREQ which never matches
    would then be scanned to the year 9999 again. This is the first test, as
    others would run for hours then."""
    rule = dateutil.rrule.rrule(freq, count=100, dtstart=datetime.datetime(2025, 1, 1, 10), **parts)
    scan = radicale_filter._Scan()
    times = rule._timeset
    radicale_filter._count_work(rule, scan)
    rule._timeset = times  # count the steps only
    assert len(list(rule)) == 100
    # the first period comes before any step
    assert radicale_filter.RRULE_SCAN_WORK - scan.left == pytest.approx((1 + steps) * rule._interval.work)


@pytest.mark.parametrize("lines", [
    # These never match.
    ("RRULE:FREQ=SECONDLY;BYSETPOS=2",),
    ("RRULE:FREQ=HOURLY;BYSETPOS=2",),
    (NEVER,),
    ("RRULE:FREQ=WEEKLY;BYDAY=MO;BYSETPOS=2",),
    ("RRULE:FREQ=MONTHLY;BYMONTHDAY=1;BYSETPOS=2",),
    ("RRULE:FREQ=YEARLY;BYEASTER=0;BYMONTH=1",),
    # Matches, but too rarely for its COUNT.
    ("RRULE:FREQ=DAILY;BYMONTH=1;BYMONTHDAY=1;COUNT=7900",),
    # The EXRULE takes every occurrence.
    ("RRULE:FREQ=DAILY", "EXRULE:FREQ=DAILY"),
    # EXRULE lines without RRULE
    ("EXRULE:FREQ=DAILY;BYSETPOS=2",),
    pytest.param(BETWEEN_DATES, id="exrule-between-dates"),
    pytest.param(("RRULE:FREQ=YEARLY;COUNT=1", *BETWEEN_DATES), id="rrule-and-exrule-between-dates"),
], ids=" ".join)
def test_put_rejects_rule_that_takes_too_much_work(caplog, lines):
    with pytest.raises(ValueError, match=TOO_MUCH):
        _put(*lines)
    assert "REJECTED, " + TOO_MUCH in caplog.text


def test_put_names_the_object_with_a_rule_that_dateutil_does_not_take():
    # It gets to the same hour each day, which is not 9.
    with pytest.raises(ValueError, match="in VEVENT in object 'bad': Invalid combination"):
        _put("RRULE:FREQ=MINUTELY;INTERVAL=1440;BYHOUR=9", uid="bad")


def test_every_rule_is_in_the_log(caplog):
    with pytest.raises(ValueError, match=TOO_MUCH):
        _put("RRULE:FREQ=WEEKLY;COUNT=5", "RRULE:FREQ=DAILY;COUNT=5", "EXRULE:FREQ=DAILY;BYSETPOS=2")
    assert "'FREQ=WEEKLY;COUNT=5, FREQ=DAILY;COUNT=5, FREQ=DAILY;BYSETPOS=2'" in caplog.records[-1].getMessage()


def test_rejected_rule_is_cut_in_the_log(caplog):
    with pytest.raises(ValueError, match=TOO_MUCH):
        _put("EXRULE:FREQ=DAILY;BYSETPOS=2;BYMONTH=" + ",".join(["1"] * 500))
    message = caplog.records[-1].getMessage()
    assert "FREQ=DAILY;BYSETPOS=2" in message and len(message) < 700


def test_times_of_day_are_charged(monkeypatch):
    # Each day has 1440 occurrences, and the EXRULE takes all of them: the
    # days alone would not use up this budget before COUNT ends both rules.
    monkeypatch.setattr(radicale_filter, "RRULE_SCAN_WORK", 5000)
    every_minute = "FREQ=DAILY;COUNT=10000;BYHOUR=%s;BYMINUTE=%s" % (
        ",".join(map(str, range(24))), ",".join(map(str, range(60))))
    with pytest.raises(ValueError, match=TOO_MUCH):
        _put("RRULE:" + every_minute, "EXRULE:" + every_minute)


def test_put_looks_for_the_first_occurrence_of_a_rule_without_end(monkeypatch):
    # The second one is a year later, which is more than this budget.
    monkeypatch.setattr(radicale_filter, "RRULE_SCAN_WORK", 300)
    rrule = "RRULE:FREQ=DAILY;BYMONTH=1;BYMONTHDAY=1"
    _put(rrule)
    with pytest.raises(ValueError, match=TOO_MUCH):
        _put(rrule + ";COUNT=2")


@pytest.mark.parametrize("rrule", [
    "FREQ=DAILY;COUNT=10000",
    "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR",
    "FREQ=MONTHLY;BYDAY=-1FR",
    "FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1",
    "FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=29",
    "FREQ=MONTHLY;BYDAY=FR;BYMONTHDAY=13",
    "FREQ=MINUTELY;INTERVAL=30;BYHOUR=9,10,11",
    # Sparse: within the budget only with what each occurrence gives back.
    "FREQ=DAILY;BYMONTH=2;BYMONTHDAY=29;COUNT=100",
    # Within the budget only as the steps to the next BYHOUR cost less.
    "FREQ=MINUTELY;INTERVAL=5;BYMONTHDAY=1;BYHOUR=9;COUNT=5000",
    "FREQ=MINUTELY;BYMONTH=12;BYHOUR=9",
    # Within the budget only with a coarser FREQ.
    "FREQ=MINUTELY;BYDAY=MO;BYHOUR=9;BYMINUTE=0",
    "FREQ=SECONDLY;BYDAY=MO;BYHOUR=9;BYMINUTE=0;BYSECOND=0",
])
def test_ordinary_rule_is_accepted_and_expanded(caplog, rrule):
    caplog.set_level(logging.WARNING)
    _put("RRULE:" + rrule)
    component = _event("RRULE:" + rrule).vevent
    found = list(itertools.islice(radicale_filter._occurrences(component), 10000))
    assert STOPPED not in caplog.text
    assert found[:5] == list(itertools.islice(component.getrruleset(addRDate=True), 5))
    assert len(found) >= 100


def test_exrule_is_coarsened_too():
    _put("RRULE:FREQ=WEEKLY;COUNT=500", "EXRULE:FREQ=MINUTELY;BYDAY=WE;BYMONTH=12;BYHOUR=10;BYMINUTE=0")


def test_coarsen_gives_the_same_occurrences():
    rng = random.Random(1)
    coarsened = 0
    for _ in range(60):
        parts = {name: rng.sample(range(limit), rng.randint(1, 3))
                 for name, limit in (("byhour", 24), ("byminute", 60), ("bysecond", 60))
                 if rng.random() < 0.6}
        if rng.random() < 0.3:
            parts["byweekday"] = rng.sample(range(7), 2)
        if rng.random() < 0.2:
            parts["bymonthday"] = rng.choice((1, 13, -1))
        freq = rng.choice((dateutil.rrule.HOURLY, dateutil.rrule.MINUTELY, dateutil.rrule.SECONDLY))
        rule = dateutil.rrule.rrule(freq, dtstart=datetime.datetime(
            2025, 1, 1, rng.randrange(24), rng.randrange(60), rng.randrange(60)), **parts)
        coarse = radicale_filter._coarsen(rule)
        coarsened += coarse is not rule
        assert list(itertools.islice(coarse, 10)) == list(itertools.islice(rule, 10)), str(rule)
    assert coarsened > 20


def test_coarsen_keeps_until():
    rule = _event("RRULE:FREQ=MINUTELY;BYHOUR=9;BYMINUTE=0;UNTIL=20250301T080000Z",
                  dtstart="DTSTART;TZID=Europe/Berlin:20250101T100000"
                  ).vevent.getrruleset()._rrule[0]
    coarse = radicale_filter._coarsen(rule)
    assert coarse._freq == dateutil.rrule.DAILY
    assert len(list(coarse)) == 59  # January 2nd to March 1st
    assert list(coarse) == list(rule)


@pytest.mark.parametrize("freq, parts", [
    (dateutil.rrule.MINUTELY, {"interval": 2, "byhour": 9, "byminute": 0}),
    (dateutil.rrule.MINUTELY, {"byhour": 9, "byminute": 0, "bysetpos": 1}),
    (dateutil.rrule.HOURLY, {"byhour": (9, 24)}),
    (dateutil.rrule.MINUTELY, {"byminute": (0, 60)}),
    (dateutil.rrule.SECONDLY, {"bysecond": (-1, 0)}),
    (dateutil.rrule.SECONDLY, {"bysecond": 0, "byminute": (0, 60)}),
])
def test_coarsen_leaves_rule_it_would_change(freq, parts):
    rule = dateutil.rrule.rrule(freq, dtstart=datetime.datetime(2025, 1, 1), **parts)
    assert radicale_filter._coarsen(rule) is rule


@pytest.mark.parametrize("freq, parts", [
    (dateutil.rrule.DAILY, {"bysetpos": (1, -1)}),
    (dateutil.rrule.DAILY, {"bymonthday": range(1, 29)}),
    # built for each hour
    (dateutil.rrule.HOURLY, {"byminute": range(12)}),
    # and for each minute
    (dateutil.rrule.MINUTELY, {"bysecond": range(12)}),
])
def test_step_costs_more_with_more_to_look_through(freq, parts):
    def work(**parts):
        rule = dateutil.rrule.rrule(freq, dtstart=datetime.datetime(2025, 1, 1, 10), byhour=10, **parts)
        radicale_filter._count_work(rule, radicale_filter._Scan())
        return rule._interval.work

    assert work(**parts) > work()


@pytest.mark.parametrize("hours, work", [(1, (1 + 23 / 4) / 24), (12, (12 + 12 / 4) / 24)])
def test_step_to_an_hour_outside_byhour_costs_a_quarter(hours, work):
    rule = dateutil.rrule.rrule(dateutil.rrule.HOURLY, dtstart=datetime.datetime(2025, 1, 1), byhour=range(hours))
    radicale_filter._count_work(rule, radicale_filter._Scan())
    assert rule._interval.work == pytest.approx(work)


def test_occurrences_give_back_up_to_the_budget():
    rules = dateutil.rrule.rruleset()
    rules.rrule(dateutil.rrule.rrule(dateutil.rrule.DAILY, dtstart=datetime.datetime(2025, 1, 1)))
    occurrences = radicale_filter.scan_limited(rules)
    assert len(list(itertools.islice(occurrences, 100))) == 100
    assert rules._rrule[0]._interval.scan.left == radicale_filter.RRULE_SCAN_WORK


@pytest.mark.parametrize("lines, dtstart", [
    # DTSTART, a Wednesday, is not an occurrence, and counts for COUNT.
    (("RRULE:FREQ=WEEKLY;BYDAY=MO;COUNT=4",), "DTSTART:20250101T100000Z"),
    (("RRULE:FREQ=DAILY;COUNT=3", "RDATE:20250201T100000Z"), "DTSTART:20250101T100000Z"),
    (("RDATE:20250201T100000Z",), "DTSTART:20250101T100000Z"),
    (("RRULE:FREQ=WEEKLY;BYDAY=MO;COUNT=3",), "DTSTART;VALUE=DATE:20250101"),
    (("RRULE:FREQ=WEEKLY;BYDAY=MO;COUNT=3", "RRULE:FREQ=MONTHLY;BYMONTHDAY=3;COUNT=3"),
     "DTSTART:20250101T100000Z"),
    (("RRULE:FREQ=DAILY;COUNT=10", "EXRULE:FREQ=WEEKLY;BYDAY=SA,SU"), "DTSTART:20250101T100000Z"),
    (("RRULE:FREQ=DAILY;COUNT=5", "EXDATE:20250102T100000Z"), "DTSTART:20250101T100000Z"),
    # RDATE and EXDATE in another timezone than DTSTART
    (("RRULE:FREQ=DAILY;COUNT=400", "RDATE:20250702T070000Z",
      "EXDATE:20250108T080000Z,20250701T070000Z"), "DTSTART;TZID=Europe/Berlin:20250101T090000"),
    # an EXDATE that is before the year 1 in the timezone of DTSTART
    (("RRULE:FREQ=DAILY;COUNT=3", "EXDATE:00010101T000000Z"), "DTSTART;TZID=America/New_York:20250101T090000"),
    # an EXDATE, and two RDATEs, in the hour that the end of DST repeats
    (("RRULE:FREQ=DAILY;COUNT=3", "EXDATE:20251026T013000Z"), "DTSTART;TZID=Europe/Berlin:20251025T023000"),
    (("RRULE:FREQ=MONTHLY;COUNT=2", "RDATE:20251026T003000Z,20251026T013000Z"),
     "DTSTART;TZID=Europe/Berlin:20251001T090000"),
])
def test_occurrences_are_those_of_vobject_with_dtstart(lines, dtstart):
    component = _event(*lines, dtstart=dtstart).vevent
    expected = list(component.getrruleset(addRDate=True))
    assert expected
    assert list(radicale_filter.scan_limited(component.getrruleset(), component.dtstart.value)) == expected


def test_dtstart_is_no_occurrence_of_a_rule_that_has_none():
    component = _event("RRULE:FREQ=WEEKLY;BYDAY=MO;UNTIL=20250103T100000Z").vevent
    assert not list(component.getrruleset(addRDate=True))
    assert not list(radicale_filter._occurrences(component))


def test_rule_that_put_accepts_does_not_hide_the_other_occurrences(caplog):
    # Never matches from an odd year. To see that takes more than half of the budget.
    never = "RRULE:FREQ=YEARLY;INTERVAL=2;BYMONTH=2;BYMONTHDAY=29"
    _put(never, "RRULE:FREQ=WEEKLY")
    component = _event(never, "RRULE:FREQ=WEEKLY").vevent
    assert len(list(itertools.islice(radicale_filter._occurrences(component), 100))) == 100
    assert STOPPED not in caplog.text


def test_occurrences_of_vtodo_start_at_due():
    # DUE, a Wednesday, is not an occurrence of the rule, and counts for COUNT.
    lines = _calendar("RRULE:FREQ=WEEKLY;BYDAY=MO;COUNT=3", dtstart="DUE:20250101T100000Z")
    component = vobject.readOne(lines.replace("VEVENT", "VTODO")).vtodo
    assert [value.day for value in radicale_filter._occurrences(component)] == [1, 6, 13]


def _random_rule(rng, dtstart):
    parts = {"interval": rng.choice((1, 1, 1, 2, 7)), "count": rng.choice((None, 1, 5, 30))}
    for name, values in (("bymonth", range(1, 13)), ("bymonthday", (1, 13, 29, 31, -1)),
                         ("byweekday", range(7)), ("byhour", range(24)), ("byminute", (0, 15, 30)),
                         ("bysecond", (0, 30)), ("bysetpos", (1, -1, 2))):
        if rng.random() < 0.15:
            parts[name] = rng.sample(values, rng.randint(1, 2))
    return dateutil.rrule.rrule(rng.randrange(7), dtstart=dtstart, **parts)


def _random_rule_set(seed):
    rng = random.Random(seed)
    dtstart = datetime.datetime(2025, rng.randint(1, 12), rng.randint(1, 28),
                                rng.randrange(24), rng.choice((0, 30)))
    rules = dateutil.rrule.rruleset()
    rules.rrule(_random_rule(rng, dtstart))
    if rng.random() < 0.2:
        rules.exrule(_random_rule(rng, dtstart))
    if rng.random() < 0.2:
        rules.rdate(dtstart + datetime.timedelta(days=rng.randrange(400)))
    if rng.random() < 0.2:
        rules.exdate(dtstart + datetime.timedelta(days=rng.randrange(3)))
    return rules


def test_scan_limited_agrees_with_dateutil_up_to_where_it_stops(monkeypatch):
    monkeypatch.setattr(radicale_filter, "RRULE_SCAN_WORK", 20000)
    stopped = finished = 0
    for seed in range(300):
        found = []
        end = 30
        try:
            for value in itertools.islice(radicale_filter.scan_limited(_random_rule_set(seed)), end):
                found.append(value)
            finished += 1
        except radicale_filter.RruleScanLimitError:
            stopped += 1
            end = len(found)  # dateutil may not get to the next one
        assert found == list(itertools.islice(_random_rule_set(seed), end)), seed
    assert stopped > 5 and finished > 200


def test_warning_has_the_start_of_a_long_uid(caplog):
    assert not list(radicale_filter._occurrences(_event(NEVER, uid="u" * 500).vevent))
    assert "with UID '" + "u" * 199 + " " + STOPPED in caplog.records[-1].getMessage()


@pytest.mark.parametrize("hours", [-23.9, -12, 0, 14, 23.9])
def test_time_in_the_range_is_not_long_before_it(hours):
    start = datetime.datetime(2025, 6, 1, tzinfo=UTC)
    time = start.astimezone(datetime.timezone(datetime.timedelta(hours=hours)))
    assert not radicale_filter.is_long_before(time, start)
    assert radicale_filter.is_long_before(time - datetime.timedelta(days=2), start)


def test_expand_includes_an_occurrence_at_the_start_of_the_range():
    item = Item(collection_path="calendar", href="daily.ics", vobject_item=_event("RRULE:FREQ=DAILY"))
    _, n_vevents = radicale_report._expand(
        ET.Element("calendar-data"), item,
        start=datetime.datetime(2025, 1, 5, 10, tzinfo=UTC),
        end=datetime.datetime(2025, 1, 7, 11, tzinfo=UTC))
    assert n_vevents == 3


def test_expand_includes_an_occurrence_that_began_long_before_the_range():
    item = Item(collection_path="calendar", href="monthly.ics",
                vobject_item=_event("DURATION:P5D", "RRULE:FREQ=MONTHLY"))
    _, n_vevents = radicale_report._expand(
        ET.Element("calendar-data"), item,
        start=datetime.datetime(2025, 6, 5, tzinfo=UTC),
        end=datetime.datetime(2025, 6, 6, tzinfo=UTC))
    assert n_vevents == 1


def test_expand_of_interval_zero_ends(caplog):
    # PUT refuses INTERVAL=0, but such an item can be stored already.
    item = Item(collection_path="calendar", href="zero.ics",
                vobject_item=_event("RRULE:FREQ=DAILY;INTERVAL=0"))
    if Version(utils.package_version("vobject")) < Version("0.9.14"):
        _, n_vevents = radicale_report._expand(
            ET.Element("calendar-data"), item,
            start=datetime.datetime(2025, 1, 1, tzinfo=UTC),
            end=datetime.datetime(2026, 1, 1, tzinfo=UTC))
        assert n_vevents == 0
        assert STOPPED in caplog.text
    else:
        with pytest.raises(ValueError, match="Invalid recurrence rule"):
            _, n_vevents = radicale_report._expand(
                ET.Element("calendar-data"), item,
                start=datetime.datetime(2025, 1, 1, tzinfo=UTC),
                end=datetime.datetime(2026, 1, 1, tzinfo=UTC))


class TestTimezone(BaseTest):
    """Rules of a VTIMEZONE, which dateutil expands to convert a time."""

    def setup_method(self):
        super().setup_method()
        _grant(self)
        self.mkcalendar("/calendar.ics/")

    @pytest.mark.parametrize("dtstart, rule, message", [
        ("20200101T020000", "RRULE:FREQ=DAILY;BYMONTH=2;BYMONTHDAY=30", TOO_MUCH),
        # Within the budget of an event.
        ("20200101T020000", "RRULE:FREQ=DAILY;BYMONTH=2;BYMONTHDAY=29", TOO_MUCH),
        # Within the budget only with a coarser FREQ, which dateutil does not use.
        ("20200101T020000", "RRULE:FREQ=HOURLY;BYMONTH=3;BYMONTHDAY=25;BYHOUR=23", TOO_MUCH),
        ("20200101T020000", "RRULE:FREQ=WEEKLY", "too close together"),
        # Not needed for the times that vobject converts, but for later ones.
        ("20991231T200000", "RRULE:FREQ=HOURLY", "too close together"),
        ("20200101T020000", "RRULE:FREQ=FOO", "invalid 'FREQ'"),
    ])
    def test_put_rejects_zone_before_vobject_uses_it(self, caplog, monkeypatch, dtstart, rule, message):
        used = []
        monkeypatch.setattr(vobject.icalendar.TimezoneComponent, "registerTzinfo",
                            classmethod(lambda cls, tzinfo: used.append(tzinfo)))
        for parts in ([("20200101T030000", AUTUMN), (dtstart, rule)],
                      [(dtstart, rule), ("20200101T020000", SPRING)]):
            caplog.clear()
            self.put("/calendar.ics/event.ics", _zone_calendar(*parts), check=400)
            if Version(utils.package_version("vobject")) < Version("0.9.14"):
                assert [text for text in caplog.messages
                       if "Invalid VTIMEZONE 'zone': " in text and message in text]
            else:
                assert [text for text in caplog.messages
                       if "Invalid VTIMEZONE 'zone': " in text and "Unsupported RRULE in a VTIMEZONE" in text]
        assert not used

    @pytest.mark.parametrize("parts", [
        # as Outlook writes it
        [("16010101T030000", AUTUMN), ("16010101T020000", SPRING)],
        # a rule that ended before its first match, and two dates in every year
        [("19700101T030000", AUTUMN + ";UNTIL=19700101T000000Z"),
         ("20100502T000000", "RDATE:" + ",".join(
             "%d%s01T000000" % (year, month) for year in range(2010, 2020) for month in ("05", "08")))],
        # a real one: dateutil takes this for each day of January
        [("19700101T000000", "RRULE:FREQ=YEARLY;BYMONTH=1;BYMONTHDAY=0"), ("19810101T000000", SPRING)],
    ])
    def test_put_accept_zone(self, parts):
        self.put("/calendar.ics/event.ics", _zone_calendar(*parts))

    @pytest.mark.parametrize("parts", [
        # many in one year, but none after it
        [("20200101T020000", "RRULE:FREQ=MONTHLY;COUNT=12"), ("20200101T020000", SPRING)],
        # dateutil does not use the rule of a zone with one part
        [("20200101T000000", "RRULE:FREQ=DAILY")],
        # the second Sunday of March, found from its days
        [("20200101T030000", AUTUMN),
         ("20200101T020000", "RRULE:FREQ=DAILY;BYMONTH=3;BYMONTHDAY=8,9,10,11,12,13,14;BYDAY=SU")],
    ])
    def test_put_reject_zone(self, parts):
        if Version(utils.package_version("vobject")) < Version("0.9.14"):
            self.put("/calendar.ics/event.ics", _zone_calendar(*parts))
        else:
            self.put("/calendar.ics/event.ics", _zone_calendar(*parts), check=400)

    @pytest.mark.parametrize("name", ["time_range", "expand", "free_busy"])
    def test_offsets_of_occurrences_long_before_the_range_are_not_looked_up(self, monkeypatch, name):
        text = _zone_calendar(("19961027T030000", AUTUMN), ("19810329T020000", SPRING)).replace(
            "20250601T100000", "20050601T100000\r\nRRULE:FREQ=DAILY")
        item = Item(collection_path="calendar.ics", vobject_item=read_components(text)[0], href="event.ics")
        start, end = datetime.datetime(2025, 6, 1, tzinfo=UTC), datetime.datetime(2025, 6, 3, tzinfo=UTC)
        lookups = []
        zone = type(item.vobject_item.vevent.dtstart.value.tzinfo)
        find = zone._find_comp
        monkeypatch.setattr(zone, "_find_comp", lambda self, dt: lookups.append(dt) or find(self, dt))
        if name == "time_range":
            assert radicale_filter.time_range_match(item.vobject_item, ET.Element(
                "time-range", start="20250601T000000Z", end="20250603T000000Z"), "VEVENT", None)
        elif name == "expand":
            assert radicale_report._expand(ET.Element("data"), item, start, end)[1] == 2
        else:
            assert len(radicale_report.freebusy_periods(item, start, end, 10000)) == 2
        assert 0 < len(lookups) < 50

    def test_zone_without_parts_is_read(self):
        text = _calendar().replace("BEGIN:VEVENT", "BEGIN:VTIMEZONE\r\nEND:VTIMEZONE\r\nBEGIN:VEVENT")
        assert len(read_components(text)) == 1


class TestStoredRuleThatRunsOut(BaseTest):
    """PUT looks for the first occurrence of a rule without an end only. This
    one has it three years after DTSTART, and the budget runs out about a
    hundred leap days later, long before the year 9999."""

    def setup_method(self):
        super().setup_method()
        _grant(self)
        self.mkcalendar("/calendar.ics/")
        self.put("/calendar.ics/leap.ics", _calendar(
            "DURATION:PT1H", "RRULE:FREQ=DAILY;BYMONTH=2;BYMONTHDAY=29"))

    def _query(self, start, end, data=""):
        return self.report("/calendar.ics/", """<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop><C:calendar-data>%s</C:calendar-data></D:prop>
    <C:filter>
        <C:comp-filter name="VCALENDAR">
            <C:comp-filter name="VEVENT">
                <C:time-range start="%s" end="%s"/>
            </C:comp-filter>
        </C:comp-filter>
    </C:filter>
</C:calendar-query>""" % (data, start, end))[1]

    def test_put_of_rule_that_runs_out_before_its_first_occurrence(self):
        self.put("/calendar.ics/never.ics", _calendar(NEVER, uid="never"), check=400)

    def test_time_range(self, caplog):
        caplog.set_level(logging.WARNING)
        assert len(self._query("20280101T000000Z", "20290101T000000Z")) == 1
        assert STOPPED not in caplog.text
        assert len(self._query("80000101T000000Z", "80010101T000000Z")) == 0
        assert "with UID 'event' " + STOPPED in caplog.text

    def test_free_busy(self, caplog):
        caplog.set_level(logging.WARNING)
        _, answer = self.report("/calendar.ics/", """<?xml version="1.0" encoding="utf-8" ?>
<C:free-busy-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <C:time-range start="20250101T000000Z" end="90000101T000000Z"/>
</C:free-busy-query>""", check=200, is_xml=False)
        periods = sum(len(line.value) for line in answer[""].vfreebusy.freebusy_list)
        assert 50 < periods < 200
        assert STOPPED in caplog.text

    def test_expand(self, caplog):
        caplog.set_level(logging.WARNING)
        start, end = "20250101T000000Z", "90000101T000000Z"
        responses = self._query(start, end, '<C:expand start="%s" end="%s"/>' % (start, end))
        _, element = responses["/calendar.ics/leap.ics"]["C:calendar-data"]
        assert 50 < element.text.count("BEGIN:VEVENT") < 200
        assert "Recurrence rules in 'leap.ics' " + STOPPED in caplog.text
