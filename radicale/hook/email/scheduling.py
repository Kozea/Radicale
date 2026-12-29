# This file is part of Radicale - CalDAV and CardDAV server
# Copyright © 2026-2026 Contributors to Radicale
#
# This library is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
# This library is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
# If not, see <http://www.gnu.org/licenses/>.

"""Scheduling decisions for the email hook.

This is not a full CalDAV Scheduling implementation (RFC 6638):
no schedule inbox storage, no REQUEST auto-accept. It decides,
from the old and new events, which per-recipient iTIP
REQUEST/CANCEL messages a change requires, and builds those
messages as text/calendar parts listing only the recipient. The
inbound side (the opt-in schedule outbox, [hook] itip_outbox)
reuses this module's REPLY parsing helpers; applying the reply
happens in ``radicale.app.post``.

Supported: single-VEVENT events only. A single VEVENT may
define a recurring series with RRULE. Multi-VEVENT objects are
rejected with no messages; per-instance (RECURRENCE-ID)
changes are not supported.

Delivery is best-effort SMTP: this module plans messages only,
it does not queue, retry, or track delivery. An SMTP failure
loses the message, and a repeated save plans nothing.
"""

import functools
import json
import re
from dataclasses import dataclass
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formatdate
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import vobject
from dateutil.tz import tzutc

__all__ = [
    "AttendeeInfo",
    "EventInfo",
    "PARTSTAT_VALUES",
    "PlannedMessage",
    "ScheduleReply",
    "apply_partstat",
    "build_itip_ics",
    "build_itip_message",
    "check_ownership",
    "owner_addresses",
    "parse_owner_map",
    "parse_schedule_reply",
    "remove_alarms",
    "resolve_owner_identities",
    "username_email",
    "extract_email",
    "parse_event",
    "plan_messages",
]


def extract_email(value: Optional[str]) -> Optional[str]:
    """Extract a lower-cased email address from a calendar-user value."""
    if not value:
        return None
    value = value.strip().lower()
    match = re.search(r"mailto:([^;]+)", value)
    if match:
        return match.group(1)
    return value if "@" in value else None


def _organizer_email(value: Optional[str]) -> Optional[str]:
    """The address of an ORGANIZER: the whole value without "mailto:".

    The attendees get the value as it is. With anything else in it, it
    must not pass for the address of the user.
    """
    return value.strip().lower().removeprefix("mailto:") if value else None


def _content_lines(component, name: str):
    """All lines of a property, without components of the same name."""
    return [line for line in component.contents.get(name.lower(), [])
            if isinstance(line, vobject.base.ContentLine)]


def _first_value(component, name: str):
    lines = _content_lines(component, name)
    return lines[0].value if lines else None


def _first_param(component, name: str, param: str):
    lines = _content_lines(component, name)
    if not lines:
        return None
    params = lines[0].params or {}
    values = params.get(param, [])
    return values[0] if values else None


def _param_of(line, param: str):
    params = getattr(line, "params", {}) or {}
    values = params.get(param, [])
    return values[0] if values else None


@dataclass(frozen=True)
class AttendeeInfo:
    email: str
    name: Optional[str] = None
    schedule_agent: Optional[str] = None
    partstat: Optional[str] = None


@dataclass
class EventInfo:
    uid: Optional[str]
    sequence: int
    organizer_email: Optional[str]
    organizer_schedule_agent: Optional[str]
    attendees: Dict[str, AttendeeInfo]
    # Hashable summary of everything except attendees, SEQUENCE and
    # DTSTAMP. DTSTAMP changes on almost every client save and must
    # not, by itself, count as an event update; SEQUENCE is preserved
    # in outgoing messages but is likewise not treated as a content
    # change here, because clients bump it on attendee-only edits too.
    details: Tuple


def parse_event(ics: Optional[str]) -> Optional[EventInfo]:
    """Parse the master VEVENT of a calendar object, or None.

    The master is the first VEVENT without a RECURRENCE-ID. If
    every VEVENT has one, there is no master to diff, so return
    None rather than diffing an override as if it were the master.
    """
    if not ics:
        return None
    try:
        calendar = vobject.readOne(ics)
    except Exception:
        return None
    vevents = getattr(calendar, "vevent_list", None)
    if not vevents:
        try:
            vevents = [calendar.vevent]
        except Exception:
            return None
    event = None
    for candidate in vevents:
        if _first_value(candidate, "recurrence-id") is None:
            event = candidate
            break
    if event is None:
        return None
    organizer_value = _first_value(event, "organizer")
    sequence_value = _first_value(event, "sequence")
    try:
        sequence = int(sequence_value) if sequence_value is not None else 0
    except (TypeError, ValueError):
        sequence = 0
    attendees: Dict[str, AttendeeInfo] = {}
    for line in _content_lines(event, "attendee"):
        email = extract_email(line.value)
        if email and email not in attendees:
            attendees[email] = AttendeeInfo(
                email=email,
                name=_param_of(line, "CN"),
                schedule_agent=_param_of(line, "SCHEDULE-AGENT"),
                partstat=_param_of(line, "PARTSTAT"),
            )

    def raw(name: str):
        value = _first_value(event, name)
        return None if value is None else str(value)

    details = (
        raw("summary"),
        raw("description"),
        raw("location"),
        raw("dtstart"),
        raw("dtend"),
        raw("duration"),
        raw("status"),
        raw("rrule"),
        raw("rdate"),
        raw("exdate"),
        raw("recurrence-id"),
        organizer_value,
    )
    return EventInfo(
        uid=raw("uid"),
        sequence=sequence,
        organizer_email=_organizer_email(organizer_value),
        organizer_schedule_agent=_first_param(event, "organizer", "SCHEDULE-AGENT"),
        attendees=attendees,
        details=details,
    )


@dataclass(frozen=True)
class PlannedMessage:
    """One scheduling message the server should send, or none at all."""
    method: str  # "REQUEST" or "CANCEL"
    recipient_email: str
    recipient_name: Optional[str]
    # "created", "added", "removed", "updated" or "deleted".
    kind: str


def parse_owner_map(value: Optional[Union[str, Dict[str, Any]]]) -> Dict[str, str]:
    """Parse and validate ordered username regex-to-email template rules."""
    if value is None or value == "":
        return {}
    if isinstance(value, str):
        def reject_duplicate_keys(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
            result: Dict[str, Any] = {}
            for key, item in pairs:
                if key in result:
                    raise ValueError("duplicate key in itip_owner_map: %r" % key)
                result[key] = item
            return result

        try:
            value = json.loads(value, object_pairs_hook=reject_duplicate_keys)
        except (ValueError, TypeError) as e:
            raise ValueError("itip_owner_map must be a valid JSON object") from e
    if not isinstance(value, dict):
        raise ValueError("itip_owner_map must be a JSON object")
    result: Dict[str, str] = {}
    seen = set()
    for actor, email in value.items():
        if not isinstance(actor, str) or not isinstance(email, str):
            raise ValueError("itip_owner_map keys and values must be strings")
        normalized_actor = actor.strip()
        normalized_email = email.strip().lower()
        if not normalized_actor or not normalized_email:
            raise ValueError("malformed itip_owner_map entry: %r" % actor)
        if normalized_actor in seen:
            raise ValueError("duplicate actor in itip_owner_map: %r" % normalized_actor)
        seen.add(normalized_actor)
        _owner_rule(normalized_actor, normalized_email)
        result[normalized_actor] = normalized_email
    return result


@functools.lru_cache(maxsize=256)
def _owner_rule(pattern: str, template: str) -> re.Pattern:
    """Compile a rule and validate its numeric brace substitutions."""
    import string

    try:
        regex = re.compile(pattern)
        has_fields = False
        for _, field, spec, conversion in string.Formatter().parse(template):
            has_fields = has_fields or field is not None
            if field is not None and (
                    not field.isascii() or not field.isdecimal() or
                    int(field) > regex.groups or spec or conversion):
                raise ValueError("expected {0} through {%d}" % regex.groups)
        sample = template.format(*(["group"] * (regex.groups + 1)))
        if not has_fields and not _USERNAME_EMAIL.fullmatch(sample):
            raise ValueError("expected a single email address")
    except (re.error, ValueError, IndexError, KeyError) as e:
        raise ValueError("invalid itip_owner_map rule %r: %s" % (pattern, e)) from e
    return regex


def mapped_owner_email(actor: Optional[str],
                       owner_map: Optional[Dict[str, str]]) -> Optional[str]:
    """Expand the first full-string rule, failing closed on invalid output.

    ``Alice`` and ``alice `` are other users than ``alice``, so the
    name has to match as it is.
    """
    if not actor:
        return None
    for pattern, template in (owner_map or {}).items():
        match = _owner_rule(pattern, template).fullmatch(actor)
        if match:
            address = template.format(match.group(0), *(
                group or "" for group in match.groups())).lower()
            return address if _USERNAME_EMAIL.fullmatch(address) else None
    return None


# One "@" with a non-empty local part and domain, no whitespace.
_USERNAME_EMAIL = re.compile(r"[^@\s]+@[^@\s]+")


def username_email(actor: Optional[str]) -> Optional[str]:
    """The lower-cased email address an actor's username is, or None."""
    if not actor:
        return None
    actor = actor.lower()
    return actor if _USERNAME_EMAIL.fullmatch(actor) else None


def resolve_owner_identities(actor: Optional[str],
                             owner_map: Optional[Dict[str, str]],
                             organizer_is_username: bool = False) -> List[str]:
    """Resolve the owner identities for one actor.

    The mapped email for the actor counts. With
    ``organizer_is_username``, an actor whose username is an
    email address also owns that address. Any other actor gets
    no identities. The SMTP ``from_email`` is never evidence of
    ownership.
    """
    if not actor:
        return []
    identities: List[str] = []
    mapped = mapped_owner_email(actor, owner_map)
    if mapped:
        identities.append(mapped)
    if organizer_is_username:
        email = username_email(actor)
        if email and email not in identities:
            identities.append(email)
    return identities


@functools.lru_cache(maxsize=8)
def _cached_owner_map(text: str) -> Dict[str, str]:
    return parse_owner_map(text)


def owner_addresses(actor: Optional[str], owner_map_text: Optional[str],
                    organizer_is_username: bool = False) -> List[str]:
    """The organizer addresses an actor owns, for its principal.

    The same identities as resolve_owner_identities, from the
    ``itip_owner_map`` setting as written: the mapped address
    first, then the username with ``organizer_is_username``.
    A malformed map gives no mapped address here; the hook
    refuses to load with it.
    """
    try:
        owner_map = _cached_owner_map(owner_map_text or "")
    except ValueError:
        owner_map = {}
    return resolve_owner_identities(actor, owner_map, organizer_is_username)


def check_ownership(organizer_email: Optional[str],
                    owner_identities: Optional[Sequence[str]]) -> bool:
    """True only if an owner identity matches the organizer.

    Only a full email identity counts, matched exactly
    (case-insensitive). A bare username does not match. The
    SMTP ``from_email`` is never used here. No match means no
    messages may be sent: this is the guard against using an
    attendee copy to notify the organizer's other guests.
    """
    if not organizer_email or not owner_identities:
        return False
    organizer_email = organizer_email.strip().lower()
    for identity in owner_identities:
        if not identity:
            continue
        if identity.strip().lower() == organizer_email:
            return True
    return False


def _eligible(event: EventInfo, attendee: AttendeeInfo) -> bool:
    if attendee.email == event.organizer_email:
        return False
    # RFC 6638, section 3.2.1.1: only SERVER (the default, when the
    # parameter is absent) gets a scheduling message. CLIENT and
    # NONE both mean the server sends nothing to that attendee.
    agent = (attendee.schedule_agent or "").upper()
    return agent in ("", "SERVER")


def _vevent_count(ics: Optional[str]) -> int:
    """Number of VEVENTs in a calendar object, or 0 on parse failure."""
    if not ics:
        return 0
    try:
        calendar = vobject.readOne(ics)
    except Exception:
        return 0
    vevents = getattr(calendar, "vevent_list", None)
    if vevents:
        return len(vevents)
    try:
        calendar.vevent
        return 1
    except Exception:
        return 0


def plan_messages(old_ics: Optional[str], new_ics: Optional[str],
                  deleted: bool = False,
                  owner_identities: Optional[Sequence[str]] = None) -> List[PlannedMessage]:
    """Decide which scheduling messages an event change requires.

    ``old_ics`` is the event before the change (None for a new
    event), ``new_ics`` is the event after it. For
    ``deleted=True`` only ``old_ics`` is used and every eligible
    attendee gets a CANCEL. An empty list means nothing is sent:
    a repeated save, an unproved organizer, an unparseable
    previous event, or a rejected multi-VEVENT object. The
    caller logs the unproved-ownership and unparseable cases.
    """
    new_event = None if deleted else parse_event(new_ics)
    if deleted:
        old_event = parse_event(old_ics)
        if old_event is None:
            return []
        if _vevent_count(old_ics) > 1:
            return []
        if not check_ownership(old_event.organizer_email, owner_identities):
            return []
        return [PlannedMessage("CANCEL", a.email, a.name, "deleted")
                for a in old_event.attendees.values()
                if _eligible(old_event, a)]
    if new_event is None:
        return []
    if not check_ownership(new_event.organizer_email, owner_identities):
        return []
    if old_ics is None:
        if _vevent_count(new_ics) > 1:
            return []
        return [PlannedMessage("REQUEST", a.email, a.name, "created")
                for a in new_event.attendees.values()
                if _eligible(new_event, a)]
    old_event = parse_event(old_ics)
    if old_event is None:
        # Without a previous event there is nothing to diff against.
        return []
    # Do not infer changes across different events or organizers.
    if not old_event.uid or old_event.uid != new_event.uid:
        return []
    if old_event.organizer_email != new_event.organizer_email:
        return []
    # Multi-VEVENT objects are rejected, not approximated.
    if _vevent_count(old_ics) > 1 or _vevent_count(new_ics) > 1:
        return []
    planned: List[PlannedMessage] = []
    for email, attendee in new_event.attendees.items():
        if email not in old_event.attendees and _eligible(new_event, attendee):
            planned.append(PlannedMessage("REQUEST", email, attendee.name, "added"))
    for email, attendee in old_event.attendees.items():
        if email not in new_event.attendees and _eligible(old_event, attendee):
            planned.append(PlannedMessage("CANCEL", email, attendee.name, "removed"))
    if new_event.details != old_event.details:
        for email, attendee in new_event.attendees.items():
            if email in old_event.attendees and _eligible(new_event, attendee):
                planned.append(PlannedMessage("REQUEST", email, attendee.name, "updated"))
    return planned


def remove_alarms(calendar) -> bool:
    """Remove the reminders of the organizer, in place.

    They are not meant for the attendees, and can contain a text and
    an email address. Returns whether there were any.
    """
    alarms = [component.contents.pop("valarm", None)
              for component in calendar.components()]
    return any(alarms)


def _strip_scheduling_params(line) -> None:
    """Remove CalDAV server directives from a property line, in place."""
    params = getattr(line, "params", None)
    if not params:
        return
    for key in ("SCHEDULE-AGENT", "SCHEDULE-FORCE-SEND"):
        params.pop(key, None)


def build_itip_ics(source_ics: str, method: str, recipient_email: str,
                   sequence: Optional[int] = None) -> str:
    """Build a per-recipient iTIP calendar object.

    ``source_ics`` is the new event for REQUEST and the old event
    for CANCEL (a removed attendee is not in the new event). The
    result has METHOD set, the organizer preserved, and exactly
    one ATTENDEE (the recipient). ``SCHEDULE-AGENT`` and
    ``SCHEDULE-FORCE-SEND`` are stripped from ORGANIZER and
    ATTENDEE lines, an ``EMAIL`` from ORGANIZER lines, and the
    organizer's alarms are removed.

    A multi-VEVENT source raises ValueError, matching the
    planner's rejection; the builder enforces the restriction
    independently.

    Revision handling (RFC 5546, RFC 6638 section 3.2.5):
    DTSTAMP is set to generation time. For REQUEST, SEQUENCE is
    preserved from the source. For CANCEL, SEQUENCE is
    ``sequence`` if given, otherwise source SEQUENCE + 1. The
    hook passes max(old, new) + 1 for a removed attendee, so
    the CANCEL supersedes both event revisions. Live-client
    behaviour for out-of-order CANCELs is not yet verified.
    """
    if method not in ("REQUEST", "CANCEL"):
        raise ValueError("unsupported iTIP method: %r" % method)
    if _vevent_count(source_ics) > 1:
        raise ValueError("multi-VEVENT calendar objects are rejected")
    calendar = vobject.readOne(source_ics)
    remove_alarms(calendar)
    # vobject stores METHOD as a top-level property of VCALENDAR.
    if "method" in calendar.contents:
        calendar.contents["method"][0].value = method
    else:
        calendar.add("method").value = method
    vevents = getattr(calendar, "vevent_list", None) or [calendar.vevent]
    recipient = recipient_email.strip().lower()
    # vobject serializes DTSTAMP via dateutil's tzutc, not via
    # datetime.timezone.utc (which it cannot guess a TZID for).
    now = datetime.now(tzutc())
    found_recipient = False
    for event in vevents:
        # DTSTAMP: time this message is generated.
        dtstamp_lines = _content_lines(event, "dtstamp")
        if dtstamp_lines:
            dtstamp_lines[0].value = now
        # SEQUENCE: preserve for REQUEST; for CANCEL use the
        # explicit sequence if given, otherwise source + 1.
        if method == "CANCEL":
            sequence_lines = _content_lines(event, "sequence")
            target = sequence
            if target is None:
                try:
                    target = int(sequence_lines[0].value) + 1 if sequence_lines else 1
                except (TypeError, ValueError):
                    target = 1
            if sequence_lines:
                sequence_lines[0].value = target
            else:
                try:
                    # A newly added line uses text behavior, which
                    # serializes only a string. An int becomes "1".
                    event.add("sequence").value = str(target)
                except Exception:
                    pass
        # Strip server directives from the organizer line, and an EMAIL
        # that can differ from the address whose owner was checked.
        for line in _content_lines(event, "organizer"):
            _strip_scheduling_params(line)
            line.params.pop("EMAIL", None)
        # Filter attendees in this VEVENT to the recipient only.
        attendee_lines = _content_lines(event, "attendee")
        if not attendee_lines:
            continue
        kept = []
        for line in attendee_lines:
            if extract_email(line.value) == recipient:
                _strip_scheduling_params(line)
                kept.append(line)
                found_recipient = True
        if kept:
            event.contents["attendee"] = kept
        else:
            # This VEVENT lists other attendees but not the
            # recipient: drop its attendee list rather than
            # leaking it to the recipient.
            event.contents.pop("attendee", None)
    if not found_recipient:
        # The recipient was not an attendee of the source event
        # (should not happen for a planned message, but never invent
        # a recipient line with invented parameters).
        raise ValueError("recipient %r is not an attendee of the event" % recipient_email)
    return calendar.serialize()


# The participation statuses RFC 5546 lets a reply report for an
# attendee. Anything else in a reply makes the message unusable.
PARTSTAT_VALUES = frozenset(
    ("NEEDS-ACTION", "ACCEPTED", "DECLINED", "TENTATIVE", "DELEGATED"))


@dataclass(frozen=True)
class ScheduleReply:
    """The parts of an iTIP REPLY message the schedule outbox applies."""

    uid: str
    organizer_email: str
    # Lower-cased attendee address to reported PARTSTAT value.
    attendees: Dict[str, str]
    # Whether the whole message has just one ATTENDEE line, and its
    # value is only "mailto:" and the address. Lines that are not in
    # attendees count as well: repeated ones, those without an email
    # address, and those in other components.
    single_attendee: bool


def _single_vevent(calendar):
    """The only VEVENT of a parsed calendar object, or None.

    Two or more VEVENTs (a series with overrides) get None: the
    outbox refuses to guess which instance a reply is about, the
    same restriction the outbound builder already enforces.
    """
    vevents = getattr(calendar, "vevent_list", None)
    if not vevents:
        try:
            vevents = [calendar.vevent]
        except Exception:
            return None
    if len(vevents) != 1:
        return None
    return vevents[0]


def parse_schedule_reply(ics: Optional[str]) -> Optional[ScheduleReply]:
    """Parse a message posted to a schedule outbox, or None.

    Only an iTIP REPLY for one plain (non overriding) VEVENT
    parses. Anything else -- another method, no method, text after
    the VCALENDAR, a multi-VEVENT object, a RECURRENCE-ID override,
    a missing UID or ORGANIZER, an unknown PARTSTAT, or no usable
    ATTENDEE line -- returns None so the caller can reject the whole
    message without applying anything. An ATTENDEE line without a
    PARTSTAT parameter reports NEEDS-ACTION (RFC 5546 default).
    """
    if not ics:
        return None
    try:
        # No times are needed here. To convert one, vobject would expand
        # the rules of a VTIMEZONE without a limit.
        calendar, = vobject.readComponents(ics, transform=False)
    except Exception:
        return None
    method = _first_value(calendar, "method")
    if not method or method.strip().upper() != "REPLY":
        return None
    event = _single_vevent(calendar)
    if event is None:
        return None
    if _first_value(event, "recurrence-id") is not None:
        return None
    uid = _first_value(event, "uid")
    organizer_email = extract_email(_first_value(event, "organizer"))
    if not uid or not organizer_email:
        return None
    attendees: Dict[str, str] = {}
    for line in _content_lines(event, "attendee"):
        email = extract_email(line.value)
        if not email:
            continue
        partstat = _param_of(line, "PARTSTAT") or "NEEDS-ACTION"
        partstat = partstat.strip().upper()
        # Validate before de-duplicating: a bad value on any line,
        # even one repeating an address already parsed, rejects the
        # whole message.
        if partstat not in PARTSTAT_VALUES:
            return None
        if email in attendees:
            continue
        attendees[email] = partstat
    if not attendees:
        return None
    # This list grows while it is read, to reach components at any depth.
    components = [calendar]
    for component in components:
        components.extend(component.components())
    values = [line.value.lower() for component in components
              for line in component.lines() if line.name == "ATTENDEE"]
    return ScheduleReply(
        uid=str(uid).strip(),
        organizer_email=organizer_email,
        attendees=attendees,
        single_attendee=values == ["mailto:%s" % next(iter(attendees))])


def apply_partstat(ics: Optional[str],
                   updates: Sequence[Tuple[str, str]]
                   ) -> Tuple[Optional[str], int]:
    """Copy reported participation statuses into an organizer event.

    ``updates`` maps a lower-cased attendee address to a PARTSTAT
    value. Only the PARTSTAT parameter of an existing ATTENDEE
    line whose address matches is ever changed; nothing else in
    the stored event is touched, and no attendee line is added.

    Returns ``(new_ics, matched)``. ``matched`` counts the event
    ATTENDEE lines whose address is among the update addresses; 0
    means the event does not list those attendees. ``new_ics`` is
    None when there is nothing to write: nothing matched, or every
    matched line already carries the reported value (a repeated
    reply is then a no-op, not a second modification).

    When something is written, the whole calendar object goes
    through ``vobject.readOne`` and ``serialize()``, so the stored
    bytes may be normalized beyond the PARTSTAT parameter (line
    folding, parameter order). That is the same round trip every
    ``PUT`` performs on Radicale, so re-saving an already stored
    object is stable; the ETag can nevertheless change for reasons
    other than the PARTSTAT itself.
    """
    update_map = dict(updates)
    if not ics or not update_map:
        return None, 0
    try:
        calendar = vobject.readOne(ics)
    except Exception:
        return None, 0
    event = _single_vevent(calendar)
    if event is None:
        return None, 0
    matched = 0
    changed = False
    for line in _content_lines(event, "attendee"):
        email = extract_email(line.value)
        if email not in update_map:
            continue
        matched += 1
        wanted = update_map[email]
        current = _param_of(line, "PARTSTAT")
        current = current.strip().upper() if current else "NEEDS-ACTION"
        if current != wanted:
            if getattr(line, "params", None) is None:
                line.params = {}
            line.params["PARTSTAT"] = [wanted]
            changed = True
    if matched == 0 or not changed:
        return None, matched
    return calendar.serialize(), matched


def build_itip_message(from_email: str, to_email: str, subject: str,
                       body_text: str, itip_ics: str, method: str,
                       reply_to_email: Optional[str] = None) -> str:
    """Build an iMIP message: plain text plus a text/calendar part.

    The calendar part carries ``method=REQUEST`` (or CANCEL) so a
    receiving client can process it as an update to the existing
    event instead of importing a second, duplicate event.
    """
    message = MIMEMultipart("mixed")
    message["From"] = from_email
    message["To"] = to_email
    message["Subject"] = subject
    if reply_to_email:
        if "\r" in reply_to_email or "\n" in reply_to_email:
            raise ValueError("Reply-To must not contain CR or LF")
        message["Reply-To"] = reply_to_email
    message["Date"] = formatdate(localtime=True)
    message.attach(MIMEText(body_text, "plain"))
    calendar_part = MIMEText(itip_ics, "calendar", "utf-8")
    calendar_part.set_param("method", method)
    calendar_part.add_header("Content-Disposition",
                             'attachment; filename="event.ics"')
    message.attach(calendar_part)
    return message.as_string()
