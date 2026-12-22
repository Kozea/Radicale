# This file is part of Radicale - CalDAV and CardDAV server
# Copyright © 2008 Nicolas Kandel
# Copyright © 2008 Pascal Halter
# Copyright © 2008-2015 Guillaume Ayoub
# Copyright © 2017-2021 Unrud <unrud@outlook.com>
# Copyright © 2023-2024 Ray <ray@react0r.com>
# Copyright © 2024-2025 Peter Bieringer <pb@bieringer.de>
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


import calendar
import logging
import math
import sys
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from itertools import chain
from typing import (Any, Callable, Iterable, Iterator, List, Optional,
                    Sequence, Tuple, Union)

import vobject

from radicale import item, xmlutils
from radicale.log import logger
from radicale.utils import format_ut

DAY: timedelta = timedelta(days=1)
SECOND: timedelta = timedelta(seconds=1)
DATETIME_MIN: datetime = datetime.min.replace(tzinfo=timezone.utc)
DATETIME_MAX: datetime = datetime.max.replace(tzinfo=timezone.utc)
TIMESTAMP_MIN: int = math.floor(DATETIME_MIN.timestamp())
TIMESTAMP_MAX: int = math.ceil(DATETIME_MAX.timestamp())

if sys.version_info < (3, 10):
    TRIGGER = Union[datetime, None]
else:
    TRIGGER = datetime | None


def date_to_datetime(d: date, tzinfo=vobject.icalendar.utc) -> datetime:
    """Transform any date to a UTC datetime.

    If ``d`` is a datetime without timezone, return as UTC datetime. If ``d``
    is already a datetime with timezone, return as is.

    """
    if not isinstance(d, datetime):
        d = datetime.combine(d, datetime.min.time())
    if not d.tzinfo:
        # NOTE: using vobject's UTC as it wasn't playing well with datetime's.
        d = d.replace(tzinfo=tzinfo)
    return d


def add_capped(d: datetime, delta: timedelta) -> datetime:
    """Return ``d + delta``, or ``DATETIME_MAX`` if that is after the year
    9999, as for the end of the last occurrence of a yearly all-day event on
    December 31."""
    try:
        return d + delta
    except OverflowError:
        if delta < timedelta(0):
            raise
        return DATETIME_MAX


def parse_time_range(time_filter: ET.Element) -> Tuple[datetime, datetime]:
    start_text = time_filter.get("start")
    end_text = time_filter.get("end")
    if start_text:
        start = datetime.strptime(
            start_text, "%Y%m%dT%H%M%SZ").replace(
                tzinfo=timezone.utc)
    else:
        start = DATETIME_MIN
    if end_text:
        end = datetime.strptime(
            end_text, "%Y%m%dT%H%M%SZ").replace(
                tzinfo=timezone.utc)
    else:
        end = DATETIME_MAX
    return start, end


def time_range_timestamps(time_filter: ET.Element) -> Tuple[int, int]:
    start, end = parse_time_range(time_filter)
    return (math.floor(start.timestamp()), math.ceil(end.timestamp()))


def _capped_iter(iterable: Iterable[date], limit: int) -> Iterator[date]:
    """Yield at most ``limit`` items from ``iterable``.

    This bounds the work spent enumerating occurrences of a recurrence
    rule: an infinite rule with a fine frequency (e.g. SECONDLY) and a
    DTSTART far before the queried time range would otherwise force the
    server to enumerate every occurrence from DTSTART on. ``limit`` <= 0
    means no cap.
    """
    if limit <= 0:
        yield from iterable
        return
    count = 0
    for value in iterable:
        count += 1
        if count > limit:
            logger.warning(
                "item/filter: occurrence limit of %d hit, stopping "
                "enumeration of recurrence rule", limit)
            return
        yield value


# Work budget for expanding a set of recurrence rules: dateutil checks COUNT
# and UNTIL only on a match, so a rule that rarely or never matches is
# otherwise scanned up to the year 9999. One unit is about one scanned day of
# a FREQ=DAILY rule. Each occurrence gives some back, up to the full budget.
#
# This relies on how dateutil iterates a rule (it adds the rule's INTERVAL to
# the date at every step, and runs through its _timeset). A dateutil that
# iterates differently would not be charged, and the budget would not bound
# its scans: test_every_step_of_a_scan_is_charged and
# test_times_of_day_are_charged guard against that.
RRULE_SCAN_WORK: int = 400 * 366
RRULE_SCAN_WORK_PER_OCCURRENCE: int = 64
# work of one period, indexed by dateutil's FREQ from YEARLY to SECONDLY
_RRULE_PERIOD_WORK: Tuple[int, ...] = (24, 4, 2, 1, 1, 1, 1)


class RruleScanLimitError(ValueError):

    def __init__(self) -> None:
        super().__init__("Recurrence rule takes too much work to expand")


class _Scan:
    """The work that one expansion has left."""

    def __init__(self) -> None:
        self.left: float = RRULE_SCAN_WORK

    def charge(self, work: float) -> None:
        self.left -= work
        if self.left < 0:
            raise RruleScanLimitError()


class _CountedInterval(int):
    """INTERVAL of a rule, which charges for each step of a scan: dateutil
    adds it to the date at every step (FREQ=WEEKLY multiplies it first)."""

    scan: _Scan
    work: float

    def __radd__(self, other: int) -> int:
        self.scan.charge(self.work)
        return int.__add__(self, other)

    def __mul__(self, other: int) -> int:
        self.scan.charge(self.work)
        return int.__mul__(self, other)


class _CountedTimes(tuple):
    """Times of day of a rule, which charge for each use: without BYSETPOS,
    dateutil goes through them for each day that matches, also before DTSTART
    and where an EXRULE takes the result."""

    scan: _Scan

    def __iter__(self) -> Iterator[Any]:
        self.scan.charge(len(self))
        return super().__iter__()


def _coarsen(rule: Any) -> Any:
    """Return the same rule with a coarser FREQ, up to DAILY, or ``rule``
    itself where there is none: dateutil steps through each minute of
    FREQ=MINUTELY;BYHOUR=9;BYMINUTE=0, but only through each day of the same
    rule with FREQ=DAILY."""
    rrule = vobject.icalendar.rrule
    # for each FREQ finer than DAILY, the BYxxx part of the unit it steps by
    unit_values = {rrule.HOURLY: rule._byhour, rrule.MINUTELY: rule._byminute,
                   rrule.SECONDLY: rule._bysecond}
    # INTERVAL and BYSETPOS count in periods of FREQ. A value that is out of
    # range never matches, but is an error in the coarser rule.
    if (rule._interval != 1 or rule._bysetpos or
            not all(0 <= value < (24 if unit == rrule.HOURLY else 60)
                    for unit, values in unit_values.items() for value in values or ())):
        return rule
    freq = rule._freq
    while unit_values.get(freq):
        freq -= 1
    return rule if freq == rule._freq else rule.replace(freq=freq)


def _count_work(rule: Any, scan: _Scan) -> None:
    """Make ``rule`` charge ``scan`` for what dateutil does to iterate it."""
    # dateutil looks through the BYxxx values for each day or time
    entries = sum(len(getattr(rule, name) or ()) for name in (
        "_bymonth", "_bymonthday", "_bynmonthday", "_byyearday", "_byweekno",
        "_byweekday", "_bynweekday", "_byeaster", "_byhour", "_byminute",
        "_bysecond"))
    interval = _CountedInterval(rule._interval)
    interval.scan = scan
    interval.work = _RRULE_PERIOD_WORK[rule._freq] * (
        1 + len(rule._bysetpos or ()) + entries // 16)
    if rule._timeset:
        rule._timeset = _CountedTimes(rule._timeset)
        rule._timeset.scan = scan
    else:  # FREQ=HOURLY and finer build the times of each period
        interval.work += (len(rule._byminute or ()) or 1) * len(rule._bysecond or ()) // 4
        if rule._byhour:
            # a step to an hour that is not in BYHOUR takes about a quarter:
            # charge the average of a day
            interval.work *= (1 + 3 * len(rule._byhour) / 24) / 4
    rule._interval = interval
    scan.charge(interval.work)  # the first period comes before any step


def scan_limited(rruleset: Any, start: Optional[date] = None) -> Iterator[date]:
    """Yield the occurrences of ``rruleset``, a new one of vobject, within
    the work budget, or raise ``RruleScanLimitError``. This changes
    ``rruleset``.

    With ``start`` (DTSTART), add it as ``getrruleset(addRDate=True)`` does,
    which would scan to the first occurrence of each rule without a limit.

    """
    scan = _Scan()
    rrules = getattr(rruleset, "_rrule", [])
    exrules = getattr(rruleset, "_exrule", [])
    for lines in (rrules, exrules):
        lines[:] = map(_coarsen, lines)
    for rule in rrules + exrules:
        if rule._interval < 1:
            raise RruleScanLimitError()  # with 0, dateutil would repeat the first period
        _count_work(rule, scan)
    if start is not None and rrules + getattr(rruleset, "_rdate", []):
        if not isinstance(start, datetime):
            start = datetime(start.year, start.month, start.day)
        # DTSTART may get added twice: a rule set yields it once
        if rruleset._rdate:
            rruleset.rdate(start)
        for rule in rrules:
            if next(iter(rule), start) != start:
                rruleset.rdate(start)
                if rule._count is not None:
                    rule._count -= 1
        scan.left = RRULE_SCAN_WORK  # what follows scans up to there again
    for value in rruleset:
        scan.left = min(RRULE_SCAN_WORK, scan.left + RRULE_SCAN_WORK_PER_OCCURRENCE)
        yield value


def _occurrences(component: vobject.base.Component) -> Iterator[date]:
    """Yield the occurrences of ``component``, DTSTART included, and stop
    with a warning when the work budget runs out."""
    start = getattr(component, "dtstart", None) or getattr(component, "due", None)
    try:
        yield from scan_limited(component.getrruleset(), start.value if start else None)
    except RruleScanLimitError:
        logger.warning("item/filter: recurrence rules in %s with UID %.200r take too much work, stopping their expansion",
                       component.name, getattr(getattr(component, "uid", None), "value", None))


RRULE_PROBE_YEARS: int = 400  # Gregorian calendar repeats every 400 years

_RRULE_WEEKDAYS: tuple = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
_RRULE_DATE_PARTS: tuple = ("BYMONTH", "BYMONTHDAY", "BYYEARDAY",
                            "BYWEEKNO", "BYDAY")


def _rrule_parts(rrule_value: str) -> dict:
    parts: dict = {}
    for chunk in rrule_value.split(";"):
        if not chunk:
            continue
        key, _, value = chunk.partition("=")
        parts[key.strip().upper()] = [v for v in value.split(",") if v]
    return parts


def _rrule_ints(values: list) -> list:
    return [int(v) for v in values]


def _rrule_weekdays(byday: list) -> list:
    # Strip ordinals ("-1FR" -> "FR"): this can only cause false negatives
    # of the probe, never a false rejection.
    result = []
    for day in byday:
        day = day.strip().upper()
        for weekday in _RRULE_WEEKDAYS:
            if day.endswith(weekday):
                result.append(weekday)
                break
    return result


def _rrule_weekno_matches(day: date, weeks: list) -> bool:
    """Whether dateutil matches ``day`` with BYWEEKNO ``weeks`` (WKST=MO)."""
    iso_year, iso_week, _ = day.isocalendar()
    if iso_year == day.year:
        # A negative week counts back from the last ISO week of the year,
        # which always contains December 28.
        year_weeks = date(iso_year, 12, 28).isocalendar()[1]
        return iso_week in {w if w > 0 else year_weeks + 1 + w for w in weeks}
    if iso_year > day.year:
        # dateutil matches the days of the next year's week 1 only for 1,
        # not for a negative week.
        return 1 in weeks
    # The days in the last week of the year before match -1, or that
    # week's number as dateutil counts it from the length of the day's
    # year, which differs from ISO for some years (e.g. 53 for 1994-01-01,
    # in ISO week 52 of 1993). When the year before starts on a Tuesday to
    # Thursday, dateutil counts it from that year instead, which gives the
    # same number for every day in such a last week.
    first_week_start = (7 - date(day.year, 1, 1).weekday()) % 7
    last_weeks = 52 + (365 + calendar.isleap(day.year) - first_week_start) % 7 // 4
    return -1 in weeks or last_weeks in weeks


def _rrule_date_matches(day: date, parts: dict) -> bool:
    if "BYMONTH" in parts and day.month not in _rrule_ints(parts["BYMONTH"]):
        return False
    if "BYMONTHDAY" in parts:
        month_days = calendar.monthrange(day.year, day.month)[1]
        allowed = {d if d > 0 else month_days + 1 + d
                   for d in _rrule_ints(parts["BYMONTHDAY"])}
        if day.day not in allowed:
            return False
    if "BYYEARDAY" in parts:
        year_days = 366 if calendar.isleap(day.year) else 365
        year_day = day.timetuple().tm_yday
        allowed = {d if d > 0 else year_days + 1 + d
                   for d in _rrule_ints(parts["BYYEARDAY"])}
        if year_day not in allowed:
            return False
    if "BYWEEKNO" in parts:
        # ISO week numbers assume WKST=MO; skip the probe for other WKST
        # (the occurrence cap remains the guard there).
        if (parts.get("WKST", ["MO"])[0].upper() == "MO"
                and not _rrule_weekno_matches(day, _rrule_ints(parts["BYWEEKNO"]))):
            return False
    if "BYDAY" in parts and _RRULE_WEEKDAYS[day.weekday()] not in _rrule_weekdays(parts["BYDAY"]):
        return False
    return True


def probe_rrule_satisfiable(rrule_value: str, dtstart: date) -> bool:
    """Check whether the date-level parts of a recurrence rule can match
    any date within 400 years of DTSTART.

    The Gregorian calendar repeats every 400 years, so scanning 400 years
    is a complete test for BYMONTH/BYMONTHDAY/BYYEARDAY/BYWEEKNO and
    non-ordinal BYDAY. Omitted INTERVAL/BYSETPOS can only cause false
    negatives of the probe, never a false rejection. Time-level parts
    (BYHOUR/BYMINUTE/BYSECOND) are irrelevant at date granularity.

    """
    parts = _rrule_parts(rrule_value)
    if not any(key in parts for key in _RRULE_DATE_PARTS):
        return True
    for offset in range(RRULE_PROBE_YEARS):
        year = dtstart.year + offset
        months = (_rrule_ints(parts["BYMONTH"]) if "BYMONTH" in parts
                  else range(1, 13))
        for month in months:
            if not 1 <= month <= 12:
                continue  # dateutil accepts such a BYMONTH and never matches it
            _, month_days = calendar.monthrange(year, month)
            for day_of_month in range(1, month_days + 1):
                if _rrule_date_matches(date(year, month, day_of_month), parts):
                    return True
    return False


def rrule_probe_start(component: vobject.base.Component) -> Optional[date]:
    """The date the recurrence rules of ``component`` start on, as in
    vobject: DTSTART, or DUE for a VTODO without DTSTART."""
    start = getattr(component, "dtstart", None)
    if start is None and component.name == "VTODO":
        start = getattr(component, "due", None)
    if start is None:
        return None
    value = start.value
    return value.date() if isinstance(value, datetime) else value


def unsatisfiable_rules(rules: Iterable[str], dtstart: date) -> Iterator[str]:
    """Yield those of ``rules`` that never match (see
    ``probe_rrule_satisfiable``). A rule the probe cannot evaluate
    (malformed, or probed past the year 9999) is not yielded."""
    for rule in rules:
        try:
            satisfiable = probe_rrule_satisfiable(rule, dtstart)
        except (ValueError, IndexError):
            satisfiable = True  # left to vobject and dateutil
        if not satisfiable:
            yield rule


def nonpositive_interval_rules(rules: Iterable[str]) -> Iterator[str]:
    """Yield those of ``rules`` whose INTERVAL part is zero or negative.

    RFC 5545 defines no behavior for such a rule and dateutil's generator
    never advances the period (dateutil issue #1441): expanding it either
    hangs (with UNTIL) or enumerates the same occurrence without end.
    A malformed INTERVAL value is left to vobject and dateutil.

    """
    for rule in rules:
        values = _rrule_parts(rule).get("INTERVAL")
        if not values:
            continue
        try:
            interval = int(values[0])
        except ValueError:
            continue  # left to vobject and dateutil
        if interval <= 0:
            yield rule


def comp_match(item: "item.Item", filter_: ET.Element, level: int = 0,
               max_occurrences: int = 0) -> bool:
    """Check whether the ``item`` matches the comp ``filter_``.

    If ``level`` is ``0``, the filter is applied on the
    item's collection. Otherwise, it's applied on the item.

    See rfc4791-9.7.1.

    """

    # TODO: Filtering VFREEBUSY is not implemented
    # HACK: the filters are tested separately against all components

    name = filter_.get("name", "").upper()
    if logger.isEnabledFor(logging.DEBUG):
        logger.trace("ITEM/FILTER/comp_match: name=%s level=%d", name, level)

    if level == 0:
        tag = item.name
    elif level == 1:
        tag = item.component_name
    elif level == 2:
        tag = item.component_name
    else:
        logger.warning(
            "Filters with %d levels of comp-filter are not supported", level)
        return True
    if not tag:
        return False
    if len(filter_) == 0:
        # Point #1 of rfc4791-9.7.1
        return name == tag
    if len(filter_) == 1:
        if filter_[0].tag == xmlutils.make_clark("C:is-not-defined"):
            # Point #2 of rfc4791-9.7.1
            return name != tag
    if (level < 2) and (name != tag):
        return False
    if ((level == 0 and name != "VCALENDAR") or
            (level == 1 and name not in ("VTODO", "VEVENT", "VJOURNAL")) or
            (level == 2 and name not in ("VALARM"))):
        logger.warning("Filtering %s is not supported", name)
        return True
    # Point #3 and #4 of rfc4791-9.7.1
    if level == 0:
        components = [item.vobject_item]
    elif level == 1:
        components = list(getattr(item.vobject_item, "%s_list" % tag.lower()))
    elif level == 2:
        # The filter is about the alarms, a component can have any number
        components = [
            alarm
            for comp in getattr(item.vobject_item, "%s_list" % tag.lower())
            for alarm in comp.contents.get(name.lower(), [])]
        if not components:
            return False
    for child in filter_:
        if child.tag == xmlutils.make_clark("C:prop-filter"):
            if logger.isEnabledFor(logging.DEBUG):
                logger.trace("ITEM/FILTER/comp_match: prop-filter level=%d", level)
            if not any(prop_match(comp, child, "C")
                       for comp in components):
                return False
        elif child.tag == xmlutils.make_clark("C:time-range"):
            if logger.isEnabledFor(logging.DEBUG):
                logger.trace("ITEM/FILTER/comp_match: time-range level=%d tag=%s", level, tag)
            if (level == 0) and (name == "VCALENDAR"):
                for name_try in ("VTODO", "VEVENT", "VJOURNAL"):
                    try:
                        if time_range_match(item.vobject_item, filter_[0], name_try, None, max_occurrences):
                            return True
                    except Exception:
                        continue
                return False
            if not time_range_match(item.vobject_item, filter_[0], tag, None, max_occurrences, alarms=level == 2):
                return False
        elif child.tag == xmlutils.make_clark("C:comp-filter"):
            if logger.isEnabledFor(logging.DEBUG):
                logger.trace("ITEM/FILTER/comp_match: comp-filter level=%d", level)
            if not comp_match(item, child, level=level + 1, max_occurrences=max_occurrences):
                return False
        else:
            raise ValueError("Unexpected %r in comp-filter" % child.tag)
    return True


def prop_match(vobject_item: vobject.base.Component,
               filter_: ET.Element, ns: str) -> bool:
    """Check whether the ``item`` matches the prop ``filter_``.

    See rfc4791-9.7.2 and rfc6352-10.5.1.

    """
    name = filter_.get("name", "").lower()
    if len(filter_) == 0:
        # Point #1 of rfc4791-9.7.2
        return name in vobject_item.contents
    if len(filter_) == 1:
        if filter_[0].tag == xmlutils.make_clark("%s:is-not-defined" % ns):
            # Point #2 of rfc4791-9.7.2
            return name not in vobject_item.contents
    if name not in vobject_item.contents:
        return False

    # Point #3 and #4 of rfc4791-9.7.2
    def match(child: ET.Element) -> bool:
        if ns == "C" and child.tag == xmlutils.make_clark("C:time-range"):
            return time_range_match(vobject_item, child, name, None)
        if child.tag == xmlutils.make_clark("%s:text-match" % ns):
            return text_match(vobject_item, child, name, ns)
        if child.tag == xmlutils.make_clark("%s:param-filter" % ns):
            return param_filter_match(vobject_item, child, name, ns)
        raise ValueError("Unexpected %r in prop-filter" % child.tag)

    matches = (match(child) for child in filter_)
    if ns == "CR" and filter_.get("test", "anyof") == "anyof":
        # rfc6352-10.5.1
        return any(matches)
    return all(matches)


def time_range_match(vobject_item: vobject.base.Component,
                     filter_: ET.Element, child_name: str, trigger: TRIGGER,
                     max_occurrences: int = 0, alarms: bool = False) -> bool:
    """Check whether the component/property ``child_name`` of
       ``vobject_item`` matches the time-range ``filter_``.

    If ``alarms`` is set, ``trigger`` is ignored and the triggers of all
    VALARMs in each visited component are checked instead.

    """
    # supporting since 3.5.4 now optional trigger (either absolute or relative offset)

    if not filter_.get("start") and not filter_.get("end"):
        return False

    start, end = parse_time_range(filter_)
    matched = False
    triggers = [trigger]

    def component_fn(component: vobject.base.Component) -> bool:
        nonlocal triggers
        # rfc4791-7.8.5
        triggers = [
            alarm.trigger.value if hasattr(alarm, "trigger") else None
            for alarm in component.contents.get("valarm", [])]
        return bool(triggers)

    def range_fn(range_start: datetime, range_end: datetime,
                 is_recurrence: bool) -> bool:
        # Another alarm can still match when one is past the time range
        done = [trigger_fn(value, range_start, range_end, is_recurrence)
                for value in triggers]
        return matched or all(done)

    def trigger_fn(trigger: TRIGGER, range_start: datetime,
                   range_end: datetime, is_recurrence: bool) -> bool:
        nonlocal matched
        if trigger is not None:
            # if trigger is given, only check range_start
            # rfc4791-9.9: start <= trigger-time and end > trigger-time
            if isinstance(trigger, timedelta):
                # trigger is a offset, apply to range_start
                try:
                    trigger_time = range_start + trigger
                except OverflowError:
                    # e.g. a todo without any date starts at DATETIME_MIN
                    return False
                if start <= trigger_time and trigger_time < end:
                    matched = True
                    return True
                else:
                    return False
            elif isinstance(trigger, datetime):
                # trigger is absolute, use instead of range_start
                trigger = date_to_datetime(trigger)
                if start <= trigger and trigger < end:
                    matched = True
                    return True
                else:
                    return False
            else:
                logger.warning("item/filter/time_range_match/range_fn: unsupported data format of provided trigger=%r", trigger)
                return True
        if start < range_end and range_start < end:
            matched = True
            return True
        if end < range_start and not is_recurrence:
            return True
        return False

    def infinity_fn(start: datetime) -> bool:
        return False

    if logger.isEnabledFor(logging.DEBUG):
        logger.trace("ITEM/FILTER/time_range_match: start=(%s) end=(%s) child_name=%s", start, end, child_name)
    visit_time_ranges(vobject_item, child_name, range_fn, infinity_fn,
                      component_fn if alarms else None,
                      max_occurrences=max_occurrences)
    return matched


def visit_time_ranges(vobject_item: vobject.base.Component, child_name: str,
                      range_fn: Callable[[datetime, datetime, bool], bool],
                      infinity_fn: Callable[[datetime], bool],
                      component_fn: Optional[Callable[[vobject.base.Component], Optional[bool]]] = None,
                      max_occurrences: int = 0) -> None:
    """Visit all time ranges in the component/property ``child_name`` of
    `vobject_item`` with visitors ``range_fn`` and ``infinity_fn``.

    ``range_fn`` gets called for every time_range with ``start`` and ``end``
    datetimes and ``is_recurrence`` as arguments. If the function returns True,
    the operation is cancelled.

    ``infinity_fn`` gets called when an infinite recurrence rule is detected
    with ``start`` datetime as argument. If the function returns True, the
    operation is cancelled.

    ``component_fn``, if given, is called for each VEVENT, VTODO or VJOURNAL
    before its occurrences are visited. If it returns False, that component is
    skipped.

    ``max_occurrences`` bounds how many occurrences of a single recurrence
    rule are enumerated (``0`` means no bound). This keeps one query from
    doing unbounded work on an infinite rule whose DTSTART is far before
    the queried range.

    See rfc4791-9.9.

    """

    # HACK: According to rfc5545-3.8.4.4 a recurrence that is rescheduled
    # with Recurrence ID affects the recurrence itself and all following
    # recurrences too. This is not respected and client don't seem to bother
    # either.

    if logger.isEnabledFor(logging.DEBUG):
        logger.trace("ITEM/FILTER/visit_time_ranges: child_name=%s", child_name)

    def getrruleset(child: vobject.base.Component, ignore: Sequence[date]
                    ) -> Tuple[Iterable[date], bool]:
        # Skip expansion for rules with INTERVAL <= 0: dateutil's
        # generator never advances the period (dateutil issue #1441), so
        # expansion either hangs (with UNTIL) or enumerates the same
        # occurrence without end. vobject merges every RRULE and EXRULE
        # line into one set, and dateutil scans each of them.
        nonpositive_interval = next(nonpositive_interval_rules(
            [rrule.value for rrule in child.contents.get("rrule", [])] +
            [exrule.value for exrule in child.contents.get("exrule", [])]), None)
        if nonpositive_interval is not None:
            logger.warning("item/filter: recurrence rule %r has INTERVAL <= 0 (never advances), skipping expansion",
                           nonpositive_interval)
            return (), False
        # Skip expansion entirely for rules whose date-level parts can
        # never match (see probe_rrule_satisfiable): the generator yields
        # nothing, so the occurrence cap in _capped_iter never trips,
        # while dateutil internally scans toward the far future.
        dtstart_probe = rrule_probe_start(child)
        if dtstart_probe is not None:
            # a line the probe cannot evaluate is left to dateutil
            unsatisfiable = next(unsatisfiable_rules(
                [rrule.value for rrule in child.contents.get("rrule", [])], dtstart_probe), None)
            if unsatisfiable is not None:
                logger.warning("item/filter: unsatisfiable recurrence rule %r (no occurrence within %d years of its start), skipping expansion",
                               unsatisfiable, RRULE_PROBE_YEARS)
                return (), False
        infinite = False
        for rrule in child.contents.get("rrule", []):
            if (";UNTIL=" not in rrule.value.upper() and
                    ";COUNT=" not in rrule.value.upper()):
                infinite = True
                break
        dtstarts: Iterator[date] = filter(
            lambda dtstart: dtstart not in ignore, _occurrences(child))
        if infinite:
            first = next(dtstarts, None)
            if first is not None:
                if infinity_fn(date_to_datetime(first)):
                    return (), True
                dtstarts = chain((first,), dtstarts)
        return _capped_iter(dtstarts, max_occurrences), False

    def get_children(components: Iterable[vobject.base.Component]) -> Iterator[
                         Tuple[vobject.base.Component, bool, List[date]]]:
        main = None
        rec_main = None
        recurrences = []
        recurrence_components = []
        for comp in components:
            if hasattr(comp, "recurrence_id") and comp.recurrence_id.value:
                recurrences.append(comp.recurrence_id.value)
                if comp.rruleset:
                    if comp.rruleset._len is None:
                        logger.warning("Ignore empty RRULESET in item at RECURRENCE-ID with value '%s' and UID '%s'", comp.recurrence_id.value, comp.uid.value)
                    else:
                        # Prevent possible infinite loop
                        raise ValueError("Overwritten recurrence with RRULESET")
                rec_main = comp
                recurrence_components.append(comp)
            else:
                if main is not None:
                    raise ValueError("Multiple main components. Got comp: {}".format(comp))
                main = comp
        if main is None and len(recurrences) == 1:
            # A lone override is the event. Do not also visit it as a
            # recurrence of a master that is not in the item.
            main = rec_main
            recurrence_components = []
        if main is None:
            raise ValueError("Main component missing")
        for comp in recurrence_components:
            yield comp, True, []
        yield main, False, recurrences

    # Comments give the lines in the tables of the specification
    if child_name == "VEVENT":
        for child, is_recurrence, recurrences in get_children(
                vobject_item.vevent_list):
            if component_fn is not None and component_fn(child) is False:
                continue

            # TODO: check if there's a timezone
            try:
                dtstart = child.dtstart.value
            except AttributeError:
                raise AttributeError("missing DTSTART")

            if child.rruleset:
                dtstarts, infinity = getrruleset(child, recurrences)
                if infinity:
                    return
            else:
                dtstarts = (dtstart,)

            dtend = getattr(child, "dtend", None)
            if dtend is not None:
                dtend = dtend.value

                # Ensure that both datetime.datetime objects have a timezone or
                # both do not have one before doing calculations. This is required
                # as the library does not support performing mathematical operations
                # on timezone-aware and timezone-naive objects. See #1847
                if hasattr(dtstart, 'tzinfo') and hasattr(dtend, 'tzinfo'):
                    if dtstart.tzinfo is None and dtend.tzinfo is not None:
                        dtstart_orig = dtstart
                        dtstart = date_to_datetime(dtstart, dtend.astimezone().tzinfo)
                        if logger.isEnabledFor(logging.DEBUG):
                            logger.trace("ITEM/FILTER/get_children: overtake missing tzinfo on dtstart from dtend: '%s' -> '%s'", dtstart_orig, dtstart)
                    elif dtstart.tzinfo is not None and dtend.tzinfo is None:
                        dtend_orig = dtend
                        dtend = date_to_datetime(dtend, dtstart.astimezone().tzinfo)
                        if logger.isEnabledFor(logging.DEBUG):
                            logger.trace("ITEM/FILTER/get_children: overtake missing tzinfo on dtend from dtstart: '%s' -> '%s'", dtend_orig, dtend)

                original_duration = (dtend - dtstart).total_seconds()
                dtend = date_to_datetime(dtend)

            duration = getattr(child, "duration", None)
            if duration is not None:
                original_duration = duration = duration.value

            for dtstart in dtstarts:
                dtstart_is_datetime = isinstance(dtstart, datetime)
                dtstart = date_to_datetime(dtstart)

                if dtend is not None:
                    # Line 1
                    dtend = add_capped(dtstart, timedelta(seconds=original_duration))
                    if range_fn(dtstart, dtend, is_recurrence):
                        return
                elif duration is not None:
                    if duration.total_seconds() > 0:
                        # Line 2
                        if range_fn(dtstart, add_capped(dtstart, duration), is_recurrence):
                            return
                    else:
                        # Line 3
                        if range_fn(dtstart, add_capped(dtstart, SECOND), is_recurrence):
                            return
                elif dtstart_is_datetime:
                    # Line 4
                    if range_fn(dtstart, add_capped(dtstart, SECOND), is_recurrence):
                        return
                else:
                    # Line 5
                    if range_fn(dtstart, add_capped(dtstart, DAY), is_recurrence):
                        return

    elif child_name == "VTODO":
        for child, is_recurrence, recurrences in get_children(
                vobject_item.vtodo_list):
            if component_fn is not None and component_fn(child) is False:
                continue

            dtstart = getattr(child, "dtstart", None)
            duration = getattr(child, "duration", None)
            due = getattr(child, "due", None)
            completed = getattr(child, "completed", None)
            created = getattr(child, "created", None)

            if dtstart is not None:
                dtstart = date_to_datetime(dtstart.value)
            if duration is not None:
                duration = duration.value
            if due is not None:
                due = date_to_datetime(due.value)
                if dtstart is not None:
                    original_duration = (due - dtstart).total_seconds()
            if completed is not None:
                completed = date_to_datetime(completed.value)
            if created is not None:
                created = date_to_datetime(created.value)

            if child.rruleset:
                reference_dates, infinity = getrruleset(child, recurrences)
                if infinity:
                    return
            else:
                if dtstart is not None:
                    reference_dates = (dtstart,)
                elif due is not None:
                    reference_dates = (due,)
                elif completed is not None:
                    reference_dates = (completed,)
                elif created is not None:
                    reference_dates = (created,)
                else:
                    # Line 8
                    if range_fn(DATETIME_MIN, DATETIME_MAX, is_recurrence):
                        return
                    reference_dates = ()

            for reference_date in reference_dates:
                reference_date = date_to_datetime(reference_date)

                if dtstart is not None and duration is not None:
                    # Line 1
                    if range_fn(reference_date,
                                add_capped(reference_date, duration + SECOND),
                                is_recurrence):
                        return
                    if range_fn(add_capped(reference_date, duration - SECOND),
                                add_capped(reference_date, duration + SECOND),
                                is_recurrence):
                        return
                elif dtstart is not None and due is not None:
                    # Line 2
                    due = add_capped(reference_date, timedelta(seconds=original_duration))
                    if (range_fn(reference_date, due, is_recurrence) or
                            range_fn(reference_date,
                                     add_capped(reference_date, SECOND), is_recurrence) or
                            range_fn(due - SECOND, due, is_recurrence) or
                            range_fn(due - SECOND, add_capped(reference_date, SECOND),
                                     is_recurrence)):
                        return
                elif dtstart is not None:
                    if range_fn(reference_date, add_capped(reference_date, SECOND),
                                is_recurrence):
                        return
                elif due is not None:
                    # Line 4
                    if range_fn(reference_date - SECOND, reference_date,
                                is_recurrence):
                        return
                elif completed is not None and created is not None:
                    # Line 5
                    # The condition is satisfied by every time range which
                    # intersects the closed interval between CREATED and
                    # COMPLETED (in either order).
                    if range_fn(min(created, completed) - SECOND,
                                add_capped(max(created, completed), SECOND),
                                is_recurrence):
                        return
                elif completed is not None:
                    # Line 6
                    if range_fn(reference_date - SECOND,
                                add_capped(reference_date, SECOND), is_recurrence):
                        return
                elif created is not None:
                    # Line 7
                    if range_fn(reference_date, DATETIME_MAX, is_recurrence):
                        return

    elif child_name == "VJOURNAL":
        for child, is_recurrence, recurrences in get_children(
                vobject_item.vjournal_list):
            if component_fn is not None and component_fn(child) is False:
                continue

            dtstart = getattr(child, "dtstart", None)

            if dtstart is not None:
                dtstart = dtstart.value
                if child.rruleset:
                    dtstarts, infinity = getrruleset(child, recurrences)
                    if infinity:
                        return
                else:
                    dtstarts = (dtstart,)

                for dtstart in dtstarts:
                    dtstart_is_datetime = isinstance(dtstart, datetime)
                    dtstart = date_to_datetime(dtstart)

                    if dtstart_is_datetime:
                        # Line 1
                        if range_fn(dtstart, add_capped(dtstart, SECOND), is_recurrence):
                            return
                    else:
                        # Line 2
                        if range_fn(dtstart, add_capped(dtstart, DAY), is_recurrence):
                            return

    else:
        # Match a property
        if logger.isEnabledFor(logging.DEBUG):
            logger.trace("ITEM/FILTER/get_children: child_name=%s property match", child_name)
        child = getattr(vobject_item, child_name.lower())
        if isinstance(child.value, date):
            child_is_datetime = isinstance(child.value, datetime)
            child = date_to_datetime(child.value)
            if child_is_datetime:
                range_fn(child, child + SECOND, False)
            else:
                range_fn(child, child + DAY, False)


def text_match(vobject_item: vobject.base.Component,
               filter_: ET.Element, child_name: str, ns: str,
               attrib_name: Optional[str] = None) -> bool:
    """Check whether the ``item`` matches the text-match ``filter_``.

    See rfc4791-9.7.5.

    """
    # "i;octet" compares the texts exactly (rfc4790-9.3), it is REQUIRED
    # for CalDAV servers (rfc4791-7.5). Other collations are not supported,
    # but the default ones needed for DAV servers are actually pretty
    # useless. Texts are lowered to be case-insensitive, almost as the
    # "i;ascii-casemap" and "i;unicode-casemap" values.
    case_sensitive = filter_.get("collation") == "i;octet"
    text = next(filter_.itertext(), "")
    if not case_sensitive:
        text = text.lower()
    match_type = "contains"
    if ns == "CR":
        match_type = filter_.get("match-type", match_type)

    def match(value: str) -> bool:
        if not isinstance(value, str):
            # Some properties (e.g. N and ADR in vCard) are parsed by vobject
            # into structured objects instead of plain strings. Use their text
            # representation so text-match doesn't crash with AttributeError.
            value = str(value)
        if not case_sensitive:
            value = value.lower()
        if match_type == "equals":
            return value == text
        if match_type == "contains":
            return text in value
        if match_type == "starts-with":
            return value.startswith(text)
        if match_type == "ends-with":
            return value.endswith(text)
        raise ValueError("Unexpected text-match match-type: %r" % match_type)

    children = getattr(vobject_item, "%s_list" % child_name, [])
    if attrib_name is not None:
        condition = any(
            match(attrib) for child in children
            for attrib in child.params.get(attrib_name, []))
    else:
        res = []
        for child in children:
            # Some filters such as CATEGORIES provide a list in child.value
            if type(child.value) is list:
                for value in child.value:
                    res.append(match(value))
            else:
                res.append(match(child.value))
        condition = any(res)
    if filter_.get("negate-condition") == "yes":
        return not condition
    return condition


def param_filter_match(vobject_item: vobject.base.Component,
                       filter_: ET.Element, parent_name: str, ns: str) -> bool:
    """Check whether the ``item`` matches the param-filter ``filter_``.

    See rfc4791-9.7.3.

    """
    name = filter_.get("name", "").upper()
    children = getattr(vobject_item, "%s_list" % parent_name, [])
    condition = any(name in child.params for child in children)
    if len(filter_) > 0:
        if filter_[0].tag == xmlutils.make_clark("%s:text-match" % ns):
            return condition and text_match(
                vobject_item, filter_[0], parent_name, ns, name)
        if filter_[0].tag == xmlutils.make_clark("%s:is-not-defined" % ns):
            return not condition
    return condition


def simplify_prefilters(filters: Iterable[ET.Element], collection_tag: str
                        ) -> Tuple[Optional[str], int, int, bool]:
    """Creates a simplified condition from ``filters``.

    Returns a tuple (``tag``, ``start``, ``end``, ``simple``) where ``tag`` is
    a string or None (match all) and ``start`` and ``end`` are POSIX
    timestamps (as int). ``simple`` is a bool that indicates that ``filters``
    and the simplified condition are identical.

    """
    flat_filters = list(chain.from_iterable(filters))
    simple = len(flat_filters) <= 1
    if logger.isEnabledFor(logging.DEBUG):
        logger.trace("ITEM/FILTER/simplify_prefilters: collection_tag=%s", collection_tag)
    for col_filter in flat_filters:
        if collection_tag != "VCALENDAR":
            simple = False
            break
        if (col_filter.tag != xmlutils.make_clark("C:comp-filter") or
                col_filter.get("name", "").upper() != "VCALENDAR"):
            simple = False
            continue
        simple &= len(col_filter) <= 1
        for comp_filter in col_filter:
            if logger.isEnabledFor(logging.DEBUG):
                logger.trace("ITEM/FILTER/simplify_prefilters: filter.tag=%s simple=%s", comp_filter.tag, simple)
            if comp_filter.tag == xmlutils.make_clark("C:time-range") and simple is True:
                # time-filter found on level 0
                start, end = time_range_timestamps(comp_filter)
                if logger.isEnabledFor(logging.DEBUG):
                    logger.trace("ITEM/FILTER/simplify_prefilters: found time-filter on level 0 start=%r(%d) end=%r(%d) simple=%s", format_ut(start), start, format_ut(end), end, simple)
                return None, start, end, simple
            if comp_filter.tag != xmlutils.make_clark("C:comp-filter"):
                if logger.isEnabledFor(logging.DEBUG):
                    logger.trace("ITEM/FILTER/simplify_prefilters: no comp-filter on level 0")
                simple = False
                continue
            tag = comp_filter.get("name", "").upper()
            if comp_filter.find(
                    xmlutils.make_clark("C:is-not-defined")) is not None:
                simple = False
                continue
            simple &= len(comp_filter) <= 1
            for time_filter in comp_filter:
                if tag not in ("VTODO", "VEVENT", "VJOURNAL"):
                    simple = False
                    break
                if time_filter.tag != xmlutils.make_clark("C:time-range"):
                    simple = False
                    continue
                start, end = time_range_timestamps(time_filter)
                if logger.isEnabledFor(logging.DEBUG):
                    logger.trace("ITEM/FILTER/simplify_prefilters: found time-filter on level 1 tag=%s start=%d end=%d simple=%s", tag, start, end, simple)
                return tag, start, end, simple
            return tag, TIMESTAMP_MIN, TIMESTAMP_MAX, simple
    return None, TIMESTAMP_MIN, TIMESTAMP_MAX, simple
