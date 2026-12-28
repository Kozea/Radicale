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

"""Tests for the opt-in RFC 6638 schedule outbox ([hook] itip_outbox).

Unit tests cover the REPLY parsing and PARTSTAT application helpers;
end-to-end tests drive two users (Jeff the organizer, Bob the
attendee) through a real POST to ``/.outbox/``.
"""

import logging
import os
from typing import List, Optional

import pytest

import radicale
from radicale.hook.email.scheduling import apply_partstat, parse_schedule_reply
from radicale.tests import BaseTest

JEFF = "jeff@example.com"
BOB = "bob@example.com"
CAROL = "carol@example.com"
UID = "outbox-event-1"


def _organizer_event(partstat: Optional[str] = None) -> str:
    """Jeff's event, one plain VEVENT with Bob as an attendee."""
    attendee_params = "ROLE=REQ-PARTICIPANT;RSVP=TRUE"
    if partstat is not None:
        attendee_params = "PARTSTAT=%s;%s" % (partstat, attendee_params)
    return "\n".join([
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Test//EN",
        "BEGIN:VEVENT", "UID:%s" % UID, "DTSTAMP:20261030T120000Z",
        "DTSTART:20261113T200000Z", "DTEND:20261113T220000Z",
        "SUMMARY:Pizza Party",
        "ORGANIZER;CN=Jeff:mailto:%s" % JEFF,
        "ATTENDEE;CN=Bob;%s:mailto:%s" % (attendee_params, BOB),
        "SEQUENCE:1",
        "END:VEVENT", "END:VCALENDAR"]) + "\n"


def _reply(attendees: List, method: str = "REPLY",
           organizer: str = JEFF, uid: str = UID,
           recurrence_id: bool = False) -> str:
    """An iTIP message from the attendee side."""
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Test//EN",
             "METHOD:%s" % method]
    lines += ["BEGIN:VEVENT", "UID:%s" % uid, "DTSTAMP:20261030T130000Z",
              "DTSTART:20261113T200000Z", "DTEND:20261113T220000Z",
              "SUMMARY:Pizza Party",
              "ORGANIZER:mailto:%s" % organizer]
    if recurrence_id:
        lines.append("RECURRENCE-ID:20261113T200000Z")
    for email, partstat in attendees:
        if partstat is None:
            lines.append("ATTENDEE:mailto:%s" % email)
        else:
            lines.append("ATTENDEE;PARTSTAT=%s:mailto:%s" % (partstat, email))
    lines += ["END:VEVENT", "END:VCALENDAR"]
    return "\n".join(lines) + "\n"


class TestParseScheduleReply:
    def test_plain_reply_parses(self):
        reply = parse_schedule_reply(_reply([(BOB, "ACCEPTED")]))
        assert reply is not None
        assert reply.uid == UID
        assert reply.organizer_email == JEFF
        assert reply.attendees == {BOB: "ACCEPTED"}

    def test_missing_partstat_defaults_to_needs_action(self):
        reply = parse_schedule_reply(_reply([(BOB, None)]))
        assert reply is not None
        assert reply.attendees == {BOB: "NEEDS-ACTION"}

    def test_lower_case_method_and_partstat_parse(self):
        body = _reply([(BOB, "accepted")]).replace(
            "METHOD:REPLY", "METHOD:reply")
        reply = parse_schedule_reply(body)
        assert reply is not None
        assert reply.attendees == {BOB: "ACCEPTED"}

    def test_other_methods_are_rejected(self):
        for method in ("REQUEST", "CANCEL", "PUBLISH", "COUNTER"):
            assert parse_schedule_reply(_reply([(BOB, "ACCEPTED")],
                                               method=method)) is None

    def test_no_method_is_rejected(self):
        assert parse_schedule_reply(_organizer_event()) is None

    def test_recurrence_override_is_rejected(self):
        assert parse_schedule_reply(
            _reply([(BOB, "ACCEPTED")], recurrence_id=True)) is None

    def test_multi_vevent_is_rejected(self):
        body = _reply([(BOB, "ACCEPTED")]).replace(
            "END:VEVENT",
            "END:VEVENT\nBEGIN:VEVENT\nUID:%s\n"
            "RECURRENCE-ID:20261114T200000Z\nDTSTAMP:20261030T130000Z\n"
            "DTSTART:20261114T200000Z\nEND:VEVENT" % UID)
        assert parse_schedule_reply(body) is None

    def test_anything_after_the_calendar_is_rejected(self):
        reply = _reply([(BOB, "ACCEPTED")])
        assert parse_schedule_reply(reply + "\n\n") is not None
        for rest in (_reply([(BOB, "DECLINED")]), "Sent from my phone\n"):
            assert parse_schedule_reply(reply + rest) is None

    def test_missing_organizer_or_uid_is_rejected(self):
        body = _reply([(BOB, "ACCEPTED")]).replace(
            "ORGANIZER:mailto:%s\n" % JEFF, "")
        assert parse_schedule_reply(body) is None
        body = _reply([(BOB, "ACCEPTED")]).replace("UID:%s\n" % UID, "")
        assert parse_schedule_reply(body) is None

    def test_unknown_partstat_rejects_the_message(self):
        assert parse_schedule_reply(_reply([(BOB, "MAYBE")])) is None

    def test_garbage_is_rejected(self):
        assert parse_schedule_reply("not an ics file") is None
        assert parse_schedule_reply("") is None
        assert parse_schedule_reply(None) is None


class TestApplyPartstat:
    def test_matching_attendee_line_gets_the_value(self):
        new_ics, matched = apply_partstat(
            _organizer_event(), [(BOB, "ACCEPTED")])
        assert matched == 1
        assert new_ics is not None
        assert "PARTSTAT=ACCEPTED" in new_ics
        # Only PARTSTAT was added; the rest of the line survives.
        assert "ROLE=REQ-PARTICIPANT" in new_ics
        assert "RSVP=TRUE" in new_ics
        assert "SUMMARY:Pizza Party" in new_ics

    def test_existing_value_is_replaced(self):
        new_ics, matched = apply_partstat(
            _organizer_event(partstat="TENTATIVE"), [(BOB, "DECLINED")])
        assert matched == 1
        assert new_ics is not None
        assert "PARTSTAT=DECLINED" in new_ics
        assert "TENTATIVE" not in new_ics

    def test_already_equal_is_a_no_op_but_counts_matched(self):
        new_ics, matched = apply_partstat(
            _organizer_event(partstat="ACCEPTED"), [(BOB, "ACCEPTED")])
        assert matched == 1
        assert new_ics is None

    def test_unlisted_attendee_matches_nothing(self):
        new_ics, matched = apply_partstat(
            _organizer_event(), [(CAROL, "ACCEPTED")])
        assert matched == 0
        assert new_ics is None

    def test_organizer_copy_is_not_touched_beyond_matching_lines(self):
        # Jeff is not in the updates; his ORGANIZER line must not
        # gain anything, and Bob's status is the only change.
        new_ics, matched = apply_partstat(
            _organizer_event(), [(BOB, "DECLINED")])
        assert matched == 1
        assert new_ics is not None
        assert "ORGANIZER;CN=Jeff:mailto:%s" % JEFF in new_ics


class ScheduleOutboxBase(BaseTest):
    """Two users with their own homes; Jeff organizes, Bob attends."""

    def setup_method(self) -> None:
        BaseTest.setup_method(self)
        rights_file_path = os.path.join(self.colpath, "rights")
        with open(rights_file_path, "w") as f:
            f.write("[allow all]\nuser: .*\ncollection: .*\npermissions: RrWw")
        self.configure({
            "rights": {"file": rights_file_path, "type": "from_file"}})
        self.configure({"auth": {"type": "none"}})

    def _configure(self, *, outbox=True, hook_email=False):
        hook = {"type": "email" if hook_email else "none",
                "dryrun": "True",
                "itip_owner_map": '{"jeff": "jeff@example.com", '
                                  '"bob": "bob@example.com"}',
                "itip_outbox": str(outbox)}
        if hook_email:
            hook.update({"itip_enabled": "True",
                         "from_email": "calendar@example.com"})
        self.configure({"hook": hook})

    def _seed_event(self) -> None:
        self.mkcalendar("/jeff/calendar.ics/", login="jeff:password")
        self.put("/jeff/calendar.ics/event1.ics", _organizer_event(),
                 login="jeff:password")

    def _stored_event(self) -> str:
        return self.request("GET", "/jeff/calendar.ics/event1.ics",
                            login="jeff:password")[2]

    def _sync_token(self) -> str:
        _, responses = self.propfind(
            "/jeff/calendar.ics/",
            '<?xml version="1.0"?><propfind xmlns="DAV:">'
            '<prop><sync-token/></prop></propfind>', login="jeff:password")
        response = responses["/jeff/calendar.ics/"]
        assert not isinstance(response, int)
        status, prop = response["D:sync-token"]
        assert status == 200
        assert prop.text is not None
        return prop.text

    def _post(self, body: str, login: Optional[str], check: int = 204):
        return self.request("POST", "/.outbox/%s/" % (
            login.split(":")[0] if login else ""), body, check=check,
            login=login, content_type="text/calendar")


class TestScheduleOutbox(ScheduleOutboxBase):
    def test_accepted_reply_updates_the_organizers_event(self):
        self._configure()
        self._seed_event()
        self._post(_reply([(BOB, "ACCEPTED")]), login="bob:password")
        stored = self._stored_event()
        assert "PARTSTAT=ACCEPTED" in stored

    def test_declined_reply(self):
        self._configure()
        self._seed_event()
        self._post(_reply([(BOB, "DECLINED")]), login="bob:password")
        assert "PARTSTAT=DECLINED" in self._stored_event()

    def test_repeated_reply_is_a_silent_no_op(self):
        self._configure()
        self._seed_event()
        self._post(_reply([(BOB, "ACCEPTED")]), login="bob:password")
        _, headers, _ = self.request("GET", "/jeff/calendar.ics/event1.ics",
                                     login="jeff:password")
        first_etag = headers["ETag"]
        token_after_first = self._sync_token()
        # Same reply again: still 204 …
        self._post(_reply([(BOB, "ACCEPTED")]), login="bob:password")
        _, headers, _ = self.request("GET", "/jeff/calendar.ics/event1.ics",
                                     login="jeff:password")
        assert headers["ETag"] == first_etag
        # … and nothing was written at all: the collection's sync
        # token only advances on a real change (upload), so an
        # unchanged token proves the reply performed no modification
        # (a byte-identical re-upload would have advanced it).
        assert self._sync_token() == token_after_first

    def test_reply_with_edited_summary_still_finds_the_event_by_uid(self):
        # The reply is matched by UID, not by body equality; clients
        # routinely paraphrase the summary when they answer.
        self._configure()
        self._seed_event()
        reply = _reply([(BOB, "TENTATIVE")]).replace(
            "SUMMARY:Pizza Party", "SUMMARY:Pizza Party?")
        self._post(reply, login="bob:password")
        assert "PARTSTAT=TENTATIVE" in self._stored_event()

    def test_only_the_posters_own_lines_are_applied(self):
        # Bob posts a reply that also speaks for Carol. Carol's line
        # is not even in the event; Bob's must apply, Carol's must
        # never be written anywhere.
        self._configure()
        self._seed_event()
        self._post(_reply([(BOB, "ACCEPTED"), (CAROL, "ACCEPTED")]),
                   login="bob:password")
        stored = self._stored_event()
        assert "PARTSTAT=ACCEPTED" in stored
        assert CAROL not in stored

    def test_poster_cannot_rewrite_an_attendee_who_is_on_the_event(self):
        # The strict form of the previous test: Carol IS an attendee
        # of the event, so only the identity filter (not a missing
        # line) can keep Bob's message from changing her status.
        self._configure()
        self.mkcalendar("/jeff/calendar.ics/", login="jeff:password")
        carol_line = ("ATTENDEE;CN=Carol;ROLE=REQ-PARTICIPANT;"
                      "RSVP=TRUE:mailto:%s\n" % CAROL)
        event = _organizer_event().replace("SEQUENCE:1",
                                           carol_line + "SEQUENCE:1")
        self.put("/jeff/calendar.ics/event1.ics", event,
                 login="jeff:password")
        self._post(_reply([(BOB, "ACCEPTED"), (CAROL, "ACCEPTED")]),
                   login="bob:password")
        stored = self._stored_event()
        # Folded lines (75-octet limit) would split an address.
        stored = stored.replace("\r\n ", "").replace("\n ", "")
        bob_lines = [line for line in stored.splitlines()
                     if "bob@example.com" in line]
        carol_lines = [line for line in stored.splitlines()
                       if "carol@example.com" in line]
        assert len(bob_lines) == 1 and "PARTSTAT=ACCEPTED" in bob_lines[0]
        assert len(carol_lines) == 1 and "PARTSTAT" not in carol_lines[0]

    def test_anonymous_post_is_rejected(self):
        self._configure()
        self._seed_event()
        self._post(_reply([(BOB, "ACCEPTED")]), login=None, check=401)
        assert "PARTSTAT=ACCEPTED" not in self._stored_event()

    def test_posting_to_another_users_outbox_is_rejected(self):
        self._configure()
        self._seed_event()
        self.request("POST", "/.outbox/jeff/",
                     _reply([(BOB, "ACCEPTED")]), check=403,
                     login="bob:password", content_type="text/calendar")
        assert "PARTSTAT" not in self._stored_event()

    def test_poster_without_an_itip_address_is_rejected(self):
        # carol has no itip_owner_map entry: no identity to reply with.
        self._configure()
        self._seed_event()
        self._post(_reply([(CAROL, "ACCEPTED")]), login="carol:password",
                   check=403)
        assert "PARTSTAT" not in self._stored_event()

    def test_reply_for_someone_else_is_rejected(self):
        # Bob is on the event; he may not apply his own reply as Carol.
        # Here the poster's identity (bob@example.com) is not in the
        # message at all: everything in it belongs to somebody else.
        self._configure()
        self._seed_event()
        self._post(_reply([(CAROL, "ACCEPTED")]), login="bob:password",
                   check=403)
        assert "PARTSTAT" not in self._stored_event()

    def test_poster_denied_by_rights_is_rejected(self):
        # A rights file that names only jeff and carol denies bob any
        # access to his own principal; such a user must not gain a
        # write channel through the outbox.
        self._configure()
        self._seed_event()
        rights_file_path = os.path.join(self.colpath, "rights2")
        with open(rights_file_path, "w") as f:
            f.write("[allow some]\nuser: (jeff|carol)\n"
                    "collection: .*\npermissions: RrWw")
        self.configure({"rights": {"file": rights_file_path,
                                   "type": "from_file"}})
        self._post(_reply([(BOB, "ACCEPTED")]), login="bob:password",
                   check=403)
        assert "PARTSTAT" not in self._stored_event()

    def test_ambiguous_organizer_mapping_is_rejected(self):
        # jeff and org2 both map to the same organizer address: a
        # reply addressed to that address cannot be attributed, so it
        # must be applied to neither user's calendar.
        self._configure()
        self.configure({"hook": {
            "type": "none",
            "itip_owner_map": ('{"jeff": "team@example.com", '
                               '"org2": "team@example.com", '
                               '"bob": "bob@example.com"}'),
            "itip_outbox": "True"}})
        self.mkcalendar("/jeff/calendar.ics/", login="jeff:password")
        event = _organizer_event().replace("mailto:%s" % JEFF,
                                           "mailto:team@example.com")
        self.put("/jeff/calendar.ics/event1.ics", event,
                 login="jeff:password")
        # org2's principal exists and claims the same address.
        self.mkcalendar("/org2/calendar.ics/", login="org2:password")
        reply = _reply([(BOB, "ACCEPTED")]).replace(
            "mailto:%s" % JEFF, "mailto:team@example.com")
        self._post(reply, login="bob:password", check=403)
        assert "PARTSTAT" not in self._stored_event()

    def test_external_organizer_is_not_relayed(self):
        self._configure()
        self._seed_event()
        self._post(_reply([(BOB, "ACCEPTED")], organizer="someone@else.org"),
                   login="bob:password", check=404)
        assert "PARTSTAT" not in self._stored_event()

    def test_unknown_uid_is_rejected(self):
        self._configure()
        self._seed_event()
        self._post(_reply([(BOB, "ACCEPTED")], uid="not-in-any-calendar"),
                   login="bob:password", check=404)

    def test_attendee_not_on_the_event_is_rejected(self):
        self._configure()
        self._seed_event()
        # Carol owns her address (add her to the map) but is not on
        # Jeff's event.
        self.configure({"hook": {
            "type": "none",
            "itip_owner_map": ('{"jeff": "jeff@example.com", '
                               '"bob": "bob@example.com", '
                               '"carol": "carol@example.com"}'),
            "itip_outbox": "True"}})
        self.mkcalendar("/carol/calendar.ics/", login="carol:password")
        self._post(_reply([(CAROL, "ACCEPTED")]), login="carol:password",
                   check=404)

    def test_request_method_is_rejected(self):
        self._configure()
        self._seed_event()
        self._post(_reply([(BOB, "ACCEPTED")], method="REQUEST"),
                   login="bob:password", check=400)
        assert "PARTSTAT" not in self._stored_event()

    def test_garbage_body_is_rejected(self):
        self._configure()
        self._seed_event()
        self._post("not an ics file", login="bob:password", check=400)

    def test_disabled_outbox_is_not_found(self):
        self._configure(outbox=False)
        self._seed_event()
        self._post(_reply([(BOB, "ACCEPTED")]), login="bob:password",
                   check=404)
        assert "PARTSTAT" not in self._stored_event()

    def test_reply_sends_no_scheduling_email(self, caplog):
        # The organizer's event changed, but only in PARTSTAT: the
        # iTIP email hook must stay quiet (its diff ignores it).
        if radicale.log.logger.getEffectiveLevel() > logging.INFO:
            pytest.skip("requires loglevel INFO")
        caplog.set_level(logging.INFO)
        self._configure(hook_email=True)
        self._seed_event()
        # Creating the event notified Bob (dry-run log); clear and
        # check that the reply adds nothing.
        caplog.clear()
        self._post(_reply([(BOB, "ACCEPTED")]), login="bob:password")
        # The generic "received notification_item" dry-run line does
        # appear (the hook saw an update); no scheduling email may
        # be planned for any recipient.
        assert [m for m in caplog.messages
                if "DRY-RUN send_scheduling_email / to_addresses" in m] == []

    def test_organizer_answered_their_own_event(self):
        # Jeff replies for himself is odd but harmless: he owns an
        # identity but is not an attendee of his own event line.
        self._configure()
        self._seed_event()
        self._post(_reply([(JEFF, "ACCEPTED")]), login="jeff:password",
                   check=404)


class TestScheduleOutboxDiscovery(BaseTest):
    """schedule-outbox-URL on the user's own principal, opt-in."""

    PROPFIND = """<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
  <prop><C:schedule-outbox-URL/></prop>
</propfind>"""

    def setup_method(self) -> None:
        BaseTest.setup_method(self)
        rights_file_path = os.path.join(self.colpath, "rights")
        with open(rights_file_path, "w") as f:
            f.write("[allow all]\nuser: .*\ncollection: .*\npermissions: RrWw")
        self.configure({
            "rights": {"file": rights_file_path, "type": "from_file"}})
        self.configure({"auth": {"type": "none"}})
        self.configure({"hook": {
            "type": "none",
            "itip_owner_map": '{"jeff": "jeff@example.com"}',
            "itip_outbox": "True"}})

    def _outbox_property(self, path: str, user: str):
        _, responses = self.propfind(path, self.PROPFIND,
                                     login="%s:password" % user)
        response = responses[path]
        assert not isinstance(response, int)
        return response.get("C:schedule-outbox-URL")

    def test_own_principal_advertises_the_outbox(self):
        status, prop = self._outbox_property("/jeff/", "jeff")
        assert status == 200
        assert [href.text for href in prop] == ["/.outbox/jeff/"]

    def test_other_users_principal_gets_404(self):
        # Bob's principal, looked at by Bob, is fine; by Jeff, 404.
        self._outbox_property("/bob/", "bob")
        status, _ = self._outbox_property("/bob/", "jeff")
        assert status == 404

    def test_disabled_option_gives_404(self):
        self.configure({"hook": {
            "type": "none",
            "itip_owner_map": '{"jeff": "jeff@example.com"}',
            "itip_outbox": "False"}})
        status, _ = self._outbox_property("/jeff/", "jeff")
        assert status == 404

    def test_allprop_omits_the_property(self):
        # RFC 6638 2.1.1: schedule-outbox-URL should not come back
        # from an allprop PROPFIND; only an explicit request gets it
        # (test_own_principal_advertises_the_outbox).
        _, responses = self.propfind("/jeff/", login="jeff:password")
        response = responses["/jeff/"]
        assert not isinstance(response, int)
        assert not any("schedule-outbox-URL" in tag for tag in response)
