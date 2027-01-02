# This file is part of Radicale - CalDAV and CardDAV server
# Copyright © 2025-2025 Peter Bieringer <pb@bieringer.de>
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
Radicale tests related to hook 'email'

"""

import json
import logging
import os
import re
import socket
import threading
from datetime import datetime, timedelta
from email import message_from_string
from email.header import decode_header, make_header
from typing import Any, cast

import pytest

import radicale
from radicale.tests import BaseTest
from radicale.tests.helpers import get_file_content


class TestHooks(BaseTest):
    """Tests with hooks."""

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
        self.configure({"auth": {"type": "none"}})
        self.configure({"hook": {"type": "email",
                                 "dryrun": "True"}})

    def _future_date_timestamp(self) -> str:
        """Return a date timestamp for a future date."""
        future_date = datetime.now() + timedelta(days=1)
        return future_date.strftime("%Y%m%dT%H%M%S")

    def _future_date(self) -> str:
        """Return a date for a future date."""
        future_date = datetime.now() + timedelta(days=1)
        return future_date.strftime("%Y%m%d")

    def _past_date_timestamp(self) -> str:
        past_date = datetime.now() - timedelta(days=1)
        return past_date.strftime("%Y%m%dT%H%M%S")

    def _past_date(self) -> str:
        past_date = datetime.now() - timedelta(days=1)
        return past_date.strftime("%Y%m%d")

    def _replace_end_date_in_event(self, event: str, new_date: str) -> str:
        """Replace the end date in an event string."""
        return re.sub(r"DTEND;TZID=Europe/Paris:\d{8}T\d{6}",
                      f"DTEND;TZID=Europe/Paris:{new_date}", event)

    def _replace_end_onlydate_in_event(self, event: str, new_date: str) -> str:
        """Replace the end date in an event string."""
        return re.sub(r"DTEND;VALUE=DATE:\d{8}",
                      f"DTEND;VALUE=DATE:{new_date}", event)

    @pytest.mark.skipif(radicale.log.logger.getEffectiveLevel() > logging.INFO, reason="requires loglevel INFO")
    def test_add_event_with_future_end_date(self, caplog) -> None:
        caplog.set_level(logging.INFO)
        """Add an event."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        event = self._replace_end_date_in_event(event, self._future_date_timestamp())
        path = "/calendar.ics/event1.ics"
        self.put(path, event)
        _, headers, answer = self.request("GET", path, check=200)
        assert "ETag" in headers
        assert headers["Content-Type"] == "text/calendar; charset=utf-8"
        assert "VEVENT" in answer
        assert "Event" in answer
        assert "UID:event" in answer

        logs = caplog.messages
        # Should have a log saying the notification item was received
        assert len([log for log in logs if "received notification_item: {'type': 'upsert'," in log]) == 1
        # Should NOT have a log saying that no email is sent (email won't actually be sent due to dryrun)
        assert len([log for log in logs if "New event detected, sending notifications to all attendees: 'event1'" in log]) == 1

    def test_add_event_with_past_end_date(self, caplog) -> None:
        caplog.set_level(logging.WARNING)
        """Add an event."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        event = self._replace_end_date_in_event(event, self._past_date_timestamp())
        path = "/calendar.ics/event1.ics"
        self.put(path, event)
        _, headers, answer = self.request("GET", path, check=200)
        assert "ETag" in headers
        assert headers["Content-Type"] == "text/calendar; charset=utf-8"
        assert "VEVENT" in answer
        assert "Event" in answer
        assert "UID:event" in answer

        logs = caplog.messages
        # Should have a log saying the notification item was received
        assert len([log for log in logs if "received notification_item: {'type': 'upsert'," in log]) == 1
        # Should have a log saying that no email is sent due to past end date
        assert len([log for log in logs if "Event end time is in the past, skipping notification for event: 'event1'" in log]) == 1

    @pytest.mark.skipif(radicale.log.logger.getEffectiveLevel() > logging.INFO, reason="requires loglevel INFO")
    def test_delete_event_with_future_end_date(self, caplog) -> None:
        caplog.set_level(logging.INFO)
        """Delete an event."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        event = self._replace_end_date_in_event(event, self._future_date_timestamp())
        path = "/calendar.ics/event1.ics"
        self.put(path, event)
        _, responses = self.delete(path)
        assert responses[path] == 200
        _, answer = self.get("/calendar.ics/")
        assert "VEVENT" not in answer

        logs = caplog.messages
        # Should have a log saying the notification item was received
        assert len([log for log in logs if "received notification_item: {'type': 'delete'," in log]) == 1
        # Should NOT have a log saying that no email is sent (email won't actually be sent due to dryrun)
        assert len([log for log in logs if "New event detected, sending notifications to all attendees: 'event1'" in log]) == 1

    def test_delete_event_with_past_end_date(self, caplog) -> None:
        caplog.set_level(logging.WARNING)
        """Delete an event."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        event = self._replace_end_date_in_event(event, self._past_date_timestamp())
        path = "/calendar.ics/event1.ics"
        self.put(path, event)
        _, responses = self.delete(path)
        assert responses[path] == 200
        _, answer = self.get("/calendar.ics/")
        assert "VEVENT" not in answer

        logs = caplog.messages
        # Should have a log saying the notification item was received
        assert len([log for log in logs if "received notification_item: {'type': 'delete'," in log]) == 1
        # Should have a log saying that no email is sent due to past end date
        assert len([log for log in logs if "Event end time is in the past, skipping notification for event: 'event1'" in log]) == 1

    @pytest.mark.skipif(radicale.log.logger.getEffectiveLevel() > logging.INFO, reason="requires loglevel INFO")
    def test_delete_event_with_future_end_onlydate(self, caplog) -> None:
        caplog.set_level(logging.INFO)
        """Delete an event."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_issue1917_1.ics")
        event = self._replace_end_onlydate_in_event(event, self._future_date())
        path = "/calendar.ics/event1.ics"
        self.put(path, event)
        _, responses = self.delete(path)
        assert responses[path] == 200
        _, answer = self.get("/calendar.ics/")
        assert "VEVENT" not in answer

        logs = caplog.messages
        # Should have a log saying the notification item was received
        assert len([log for log in logs if "received notification_item: {'type': 'delete'," in log]) == 1
        # Should NOT have a log saying that no email is sent (email won't actually be sent due to dryrun)
        assert len([log for log in logs if "New event detected, sending notifications to all attendees: 'event1'" in log]) == 1

    def test_delete_event_with_past_onlyend_date(self, caplog) -> None:
        caplog.set_level(logging.WARNING)
        """Delete an event."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event_issue1917_1.ics")
        event = self._replace_end_onlydate_in_event(event, self._past_date())
        path = "/calendar.ics/event1.ics"
        self.put(path, event)
        _, responses = self.delete(path)
        assert responses[path] == 200
        _, answer = self.get("/calendar.ics/")
        assert "VEVENT" not in answer

        logs = caplog.messages
        # Should have a log saying the notification item was received
        assert len([log for log in logs if "received notification_item: {'type': 'delete'," in log]) == 1
        # Should have a log saying that no email is sent due to past end date
        assert len([log for log in logs if "Event end time is in the past, skipping notification for event: 'event1'" in log]) == 1

    @pytest.mark.skipif(radicale.log.logger.getEffectiveLevel() > logging.INFO, reason="requires loglevel INFO")
    def test_add_event_with_future_mass1_end_date(self, caplog) -> None:
        self.configure({"hook": {"type": "email",
                                 "mass_email": "True",
                                 "dryrun": "True"}})

        caplog.set_level(logging.INFO)
        """Add an event."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1.ics")
        event = self._replace_end_date_in_event(event, self._future_date_timestamp())
        path = "/calendar.ics/event1.ics"
        self.put(path, event)
        _, headers, answer = self.request("GET", path, check=200)
        assert "ETag" in headers
        assert headers["Content-Type"] == "text/calendar; charset=utf-8"
        assert "VEVENT" in answer
        assert "Event" in answer
        assert "UID:event" in answer

        logs = caplog.messages
        # Should have a log saying the notification item was received
        assert len([log for log in logs if "received notification_item: {'type': 'upsert'," in log]) == 1
        # Should NOT have a log saying that no email is sent (email won't actually be sent due to dryrun)
        assert len([log for log in logs if "New event detected, sending notifications to all attendees: 'event1'" in log]) == 1
        assert len([log for log in logs if "Hello everyone" in log]) == 1

    @pytest.mark.skipif(radicale.log.logger.getEffectiveLevel() > logging.INFO, reason="requires loglevel INFO")
    def test_add_event_with_future_mass2_end_date(self, caplog) -> None:
        self.configure({"hook": {"type": "email",
                                 "mass_email": "True",
                                 "dryrun": "True"}})

        caplog.set_level(logging.INFO)
        """Add an event."""
        self.mkcalendar("/calendar.ics/")
        event = get_file_content("event1a1.ics")
        event = self._replace_end_date_in_event(event, self._future_date_timestamp())
        path = "/calendar.ics/event1.ics"
        self.put(path, event)
        _, headers, answer = self.request("GET", path, check=200)
        assert "ETag" in headers
        assert headers["Content-Type"] == "text/calendar; charset=utf-8"
        assert "VEVENT" in answer
        assert "Event" in answer
        assert "UID:event" in answer

        logs = caplog.messages
        # Should have a log saying the notification item was received
        assert len([log for log in logs if "received notification_item: {'type': 'upsert'," in log]) == 1
        # Should NOT have a log saying that no email is sent (email won't actually be sent due to dryrun)
        assert len([log for log in logs if "New event detected, sending notifications to all attendees: 'event1'" in log]) == 1
        assert len([log for log in logs if "Hello everyone" in log]) == 0

    def test_itip_owner_reply_to_config(self) -> None:
        from radicale.hook.email import Hook

        self.configure({"hook": {"type": "email", "dryrun": "True"}})
        hook = Hook(self.configuration)
        assert hook.email_config.itip_owner_reply_to is False

        self.configure({"hook": {"type": "email", "dryrun": "True",
                                 "itip_owner_reply_to": "True"}})
        hook = Hook(self.configuration)
        assert hook.email_config.itip_owner_reply_to is True

    def test_smtp_password_file(self) -> None:
        from radicale.hook.email import Hook

        secret = os.path.join(self.colpath, "smtp_password")
        self.configure({
            "hook": {
                "type": "email",
                "smtp_server": "localhost",
                "smtp_password": "inline-secret",
                "smtp_password_file": secret,
                "dryrun": "True",
            }
        })
        hook = Hook(self.configuration)
        assert hook.email_config.password == "inline-secret"
        with open(secret, "w") as f:
            f.write("file-secret\n")
        hook = Hook(self.configuration)
        assert hook.email_config.password == "file-secret"

    def test_smtp_port_config(self) -> None:
        # check for invalid port
        logging.info("Try invalid port: 0")
        try:
            self.configure({
                "hook": {
                    "type": "email",
                    "smtp_server": "localhost",
                    "smtp_port": 0,
                    "smtp_password": "inline-secret",
                    "dryrun": "True",
                }
            })
        except RuntimeError as e:
            logging.info("Exception: %s", str(e))
        else:
            raise

        # check for invalid port
        logging.info("Try invalid port: 65535")
        try:
            self.configure({
                "hook": {
                    "type": "email",
                    "smtp_server": "localhost",
                    "smtp_port": 65535,
                    "smtp_password": "inline-secret",
                    "dryrun": "True",
                }
            })
        except RuntimeError as e:
            logging.info("Exception: %s", str(e))
        else:
            raise

        # check for valid port
        logging.info("Try valid port")
        self.configure({
            "hook": {
                "type": "email",
                "smtp_server": "localhost",
                "smtp_port": 25,
                "smtp_password": "inline-secret",
                "dryrun": "True",
            }
        })

    def _install_fake_smtp(self, monkeypatch, boom=False):
        import smtplib

        import radicale.hook.email as email_hook

        fail = boom

        class FakeSMTP:
            created = []
            messages = []

            def __init__(self, host=None, port=None, context=None, timeout=None):
                self.host = host
                self.port = port
                self.timeout = timeout
                self.context = context
                self.starttls_context = None
                FakeSMTP.created.append(self)

            def ehlo(self):
                return (250, b"ok")

            def starttls(self, context=None, **kwargs):
                self.starttls_context = context
                return (220, b"ready")

            def login(self, user=None, password=None):
                return (235, b"ok")

            def sendmail(self, from_addr, to_addrs, msg):
                if fail:
                    raise smtplib.SMTPException("send failed")
                FakeSMTP.messages.append((from_addr, list(to_addrs), msg))
                return {}

            def quit(self):
                return (221, b"bye")

        FakeSMTP.created = []
        FakeSMTP.messages = []
        monkeypatch.setattr(email_hook.smtplib, "SMTP", FakeSMTP)
        monkeypatch.setattr(email_hook.smtplib, "SMTP_SSL", FakeSMTP)
        return FakeSMTP

    def _email_hook(self, security="none", verify_mode="REQUIRED", dryrun="False"):
        self.configure({
            # Push logs errors without hard links (VFAT); some tests count them.
            "push": {"enabled": "false"},
            "hook": {
                "type": "email",
                "dryrun": dryrun,
                "smtp_server": "127.0.0.1",
                "smtp_port": "2525",
                "smtp_security": security,
                "smtp_ssl_verify_mode": verify_mode,
                "from_email": "calendar@example.com",
                "mass_email": "False",
            }})

    def _future_event(self, summary="Event") -> str:
        event = get_file_content("event1.ics")
        event = self._replace_end_date_in_event(event, self._future_date_timestamp())
        return event.replace("SUMMARY:Event", "SUMMARY:" + summary, 1)

    def test_send_includes_attendee_and_subject(self, monkeypatch) -> None:
        fake = self._install_fake_smtp(monkeypatch)
        self._email_hook()
        self.mkcalendar("/calendar.ics/")
        self.put("/calendar.ics/event1.ics", self._future_event())
        assert fake.messages
        for _sender, recipients, message in fake.messages:
            assert "You have been added to an event" in message
        recipients = [address for _sender, addresses, _message in fake.messages for address in addresses]
        assert "janedoe@example.com" in recipients
        assert "johndoe@example.com" in recipients
        sent = cast(Any, self.application._hook).email_config._send_email(
            "subject line", "body", [type("A", (), {"email": "janedoe@example.com"})()])
        assert sent is True

    def test_change_with_a_share_link_sends_nothing(self, monkeypatch) -> None:
        fake = self._install_fake_smtp(monkeypatch)
        self._email_hook()
        htpasswd_file_path = os.path.join(self.colpath, "htpasswd")
        with open(htpasswd_file_path, "w") as f:
            f.write("jane:secret")
        self.configure({
            "auth": {"type": "htpasswd", "htpasswd_encryption": "plain",
                     "htpasswd_filename": htpasswd_file_path},
            "sharing": {"type": "csv", "collection_by_token": "True",
                        "permit_create_token": "True"}})
        self.mkcalendar("/calendar.ics/", login="jane:secret")
        _, _, answer = self.request(
            "POST", "/.sharing/v1/token/create", check=200, login="jane:secret",
            data=json.dumps({"PathMapped": "/calendar.ics/", "Enabled": True,
                             "Permissions": "rw"}),
            content_type="application/json", accept="application/json")
        link = json.loads(answer)["PathOrToken"]
        event = self._future_event()
        self.put(link + "/event1.ics", event)
        assert "UID:event" in self.get("/calendar.ics/event1.ics")[1]
        assert fake.messages == []
        self.put("/calendar.ics/event2.ics",
                 event.replace("UID:event", "UID:other"), login="jane:secret")
        assert fake.messages

    def test_configurable_subject_templates(self, monkeypatch) -> None:
        fake = self._install_fake_smtp(monkeypatch)
        self._email_hook()
        self.configure({"hook": {
            "new_or_added_to_event_subject": "Added: $event_title",
            "deleted_or_removed_from_event_subject": "Deleted: $event_title",
            "updated_event_subject": "Updated: $event_title"}})
        self.mkcalendar("/calendar.ics/")
        path = "/calendar.ics/event1.ics"
        self.put(path, self._future_event())
        messages = [message for _sender, _recipients, message in fake.messages]
        assert any("Subject: Added: Event" in message for message in messages)
        self.request("PUT", path, self._future_event("EventMoved"), check=204)
        messages = [message for _sender, _recipients, message in fake.messages]
        assert any("Subject: Updated: EventMoved" in message for message in messages)
        self.request("DELETE", path, check=200)
        messages = [message for _sender, _recipients, message in fake.messages]
        assert any("Subject: Deleted: EventMoved" in message for message in messages)
        # The fixed English subjects must no longer be used once configured
        assert not any("You have been added to an event" in message for message in messages)
        assert not any("An event you were invited to has been deleted" in message for message in messages)
        assert not any("An event you are invited to has been updated" in message for message in messages)

    def test_non_ascii_subject_template(self, monkeypatch) -> None:
        fake = self._install_fake_smtp(monkeypatch)
        self._email_hook()
        self.configure({"hook": {"new_or_added_to_event_subject": "Afegit: $event_title"}})
        self.mkcalendar("/calendar.ics/")
        self.put("/calendar.ics/event1.ics", self._future_event("Reunió"))
        assert fake.messages
        _sender, _recipients, message = fake.messages[0]
        subject = str(make_header(decode_header(
            message_from_string(message)["Subject"])))
        assert subject == "Afegit: Reunió"

    def test_subject_with_line_breaks(self, monkeypatch) -> None:
        fake = self._install_fake_smtp(monkeypatch)
        self._email_hook()
        self.configure({"hook": {"new_or_added_to_event_subject": "Added: $event_title"}})
        self.mkcalendar("/calendar.ics/")
        self.put("/calendar.ics/event1.ics",
                 self._future_event("One\\nTwo\\n\\nBcc: x@example.com"))
        assert fake.messages
        for _sender, _recipients, message in fake.messages:
            parsed = message_from_string(message)
            assert parsed["Subject"] == "Added: One Two  Bcc: x@example.com"
            assert "Bcc" not in parsed

    def test_line_break_in_uid_is_quoted_in_log(self, monkeypatch, caplog) -> None:
        self._install_fake_smtp(monkeypatch, boom=True)
        self._email_hook()
        self.mkcalendar("/calendar.ics/")
        path = "/calendar.ics/event1.ics"
        event = self._future_event().replace("UID:event", "UID:event\\nforged")
        self.put(path, event)
        # One attendee is replaced, and the other one gets an update.
        self.put(path, event.replace("janedoe@", "jim@").replace(
            "SUMMARY:Event", "SUMMARY:Moved"), check=204)
        self.delete(path)
        assert [message for message in caplog.messages
                if message.startswith("Failed to send some")] == [
            "Failed to send some or all %s email notifications for event: "
            "'event\\nforged1'" % change
            for change in ("added", "added", "deleted", "updated", "deleted")]
        assert not any("\nforged" in message for message in caplog.messages)

    def test_smtp_exception_returns_false(self, monkeypatch) -> None:
        self._install_fake_smtp(monkeypatch, boom=True)
        self._email_hook()
        sent = cast(Any, self.application._hook).email_config._send_email(
            "subject line", "body", [type("A", (), {"email": "janedoe@example.com"})()])
        assert sent is False

    def _put_with_smtp_server(self, port: int, caplog) -> None:
        """Upload two events with two attendees each. Only one error may be
           logged, and the request must not fail"""
        self._email_hook()
        self.configure({"hook": {"smtp_port": str(port)}})
        event = self._future_event()
        start, end = event.index("BEGIN:VEVENT"), event.index("END:VCALENDAR")
        other = event[start:end].replace("UID:event", "UID:other")
        self.put("/calendar.ics/", event[:end] + other + event[end:])
        assert self.get("/calendar.ics/")[1].count("BEGIN:VEVENT") == 2
        errors = [record.getMessage() for record in caplog.records
                  if record.levelno >= logging.ERROR]
        assert len(errors) == 1 and errors[0].startswith("Hook failed")

    def test_unreachable_smtp_server_is_logged(self, caplog) -> None:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        # Nothing uses this port any more, so the connection is refused.
        self._put_with_smtp_server(port, caplog)

    def test_smtp_server_that_does_not_answer(self, monkeypatch, caplog) -> None:
        import smtplib

        timeouts = []

        class SMTP(smtplib.SMTP):
            def __init__(self, timeout=None, **kwargs):
                timeouts.append(timeout)
                # The test does not wait that long.
                super().__init__(timeout=0.2, **kwargs)

        monkeypatch.setattr(smtplib, "SMTP", SMTP)
        with socket.create_server(("127.0.0.1", 0)) as server:
            self._put_with_smtp_server(server.getsockname()[1], caplog)
        # It only tried once, and not for every attendee and event.
        assert timeouts == [60]

    def test_failure_for_one_attendee_does_not_affect_others(self, monkeypatch) -> None:
        import smtplib

        fake = self._install_fake_smtp(monkeypatch)
        send = fake.sendmail

        def sendmail(self, from_addr, to_addrs, msg):
            if to_addrs == ["gone@example.com"]:
                raise smtplib.SMTPRecipientsRefused({to_addrs[0]: (550, b"")})
            if to_addrs == ["closed@example.com"]:
                raise smtplib.SMTPServerDisconnected("closed")
            for address in to_addrs:
                address.encode("ascii")  # like smtplib
            return send(self, from_addr, to_addrs, msg)

        monkeypatch.setattr(fake, "sendmail", sendmail)
        self._email_hook()
        self.mkcalendar("/calendar.ics/")
        attendees = "".join("ATTENDEE:mailto:%s\n" % address for address in [
            "gone@example.com", "closed@example.com", "m\u00fcller@example.com",
            "last@example.com"])
        self.put("/calendar.ics/event1.ics", self._future_event().replace(
            "SUMMARY:", attendees + "SUMMARY:", 1))
        assert ["last@example.com"] in [
            recipients for _, recipients, _ in fake.messages]

    def test_empty_smtp_security_raises(self) -> None:
        self._email_hook(security="")
        with pytest.raises(ValueError, match="SMTP security type cannot be empty"):
            cast(Any, self.application._hook).email_config._send_email(
                "subject line", "body", [type("A", (), {"email": "janedoe@example.com"})()])

    def test_starttls_and_tls_verify_mode(self, monkeypatch) -> None:
        import ssl

        expected = {
            "REQUIRED": ssl.CERT_REQUIRED,
            "OPTIONAL": ssl.CERT_OPTIONAL,
            "NONE": ssl.CERT_NONE,
        }
        for security in ("starttls", "tls"):
            for mode, verify in expected.items():
                fake = self._install_fake_smtp(monkeypatch)
                self._email_hook(security=security, verify_mode=mode)
                self.mkcalendar("/calendar.ics/", check=None)
                self.put("/calendar.ics/event1.ics",
                         self._future_event(summary="Mode " + mode + " " + security),
                         check=None)
                assert fake.created
                contexts = []
                for client in fake.created:
                    if client.starttls_context is not None:
                        contexts.append(client.starttls_context)
                    if client.context is not None:
                        contexts.append(client.context)
                assert contexts
                assert all(context.verify_mode == verify for context in contexts)
                # Every type of connection has the time limit.
                assert {client.timeout for client in fake.created} == {60}

    def test_storage_is_not_locked_while_sending(self, monkeypatch) -> None:
        fake = self._install_fake_smtp(monkeypatch)
        send = fake.sendmail
        locks = []

        def sendmail(self_, *args, **kwargs):
            locks.append(cast(Any, self.application._storage)._lock.locked)
            return send(self_, *args, **kwargs)

        monkeypatch.setattr(fake, "sendmail", sendmail)
        self._email_hook()
        self.mkcalendar("/calendar.ics/")
        self.put("/calendar.ics/event1.ics", self._future_event())
        assert locks == ["", ""]

    def test_order_of_emails_for_two_quick_changes(self, monkeypatch) -> None:
        fake = self._install_fake_smtp(monkeypatch)
        send = fake.sendmail
        deletion = threading.Thread(target=self.delete, args=["/jane/calendar.ics/"])
        other = threading.Thread(target=self.put, args=[
            "/bob/calendar.ics/event1.ics", self._future_event("Bob")])

        def sendmail(self_, *args, **kwargs):
            if deletion.ident is None:
                # While the first email is sent, Jane deletes the calendar
                # with the event, and Bob adds an event to another calendar.
                deletion.start()
                other.start()
                other.join(10)
                deletion.join(0.2)
            return send(self_, *args, **kwargs)

        monkeypatch.setattr(fake, "sendmail", sendmail)
        self._email_hook()
        self.configure({"hook": {
            "new_or_added_to_event_subject": "$event_title added",
            "deleted_or_removed_from_event_subject": "$event_title deleted"}})
        for user in ("jane", "bob"):
            self.mkcol("/%s/" % user)
            self.mkcalendar("/%s/calendar.ics/" % user)
        self.put("/jane/calendar.ics/event1.ics", self._future_event("Jane"))
        deletion.join(10)
        other.join(10)
        # Every event has two attendees. The emails of Bob do not wait for
        # those of Jane, but the deletion of the calendar does.
        assert [message_from_string(message)["Subject"]
                for _, _, message in fake.messages] == [
            "Bob added", "Bob added", "Jane added", "Jane added",
            "Jane deleted", "Jane deleted"]

    def test_event_update_uses_updated_template(self, monkeypatch) -> None:
        fake = self._install_fake_smtp(monkeypatch)
        self._email_hook()
        self.mkcalendar("/calendar.ics/")
        self.put("/calendar.ics/event1.ics", self._future_event())
        fake.messages.clear()
        self.put("/calendar.ics/event1.ics", self._future_event(summary="Event moved"), check=None)
        assert fake.messages
        assert any("An event you are invited to has been updated" in message
                   for _sender, _recipients, message in fake.messages)
        recipients = [address for _sender, addresses, _message in fake.messages for address in addresses]
        assert "janedoe@example.com" in recipients

    def test_update_of_event_with_duration(self, monkeypatch) -> None:
        fake = self._install_fake_smtp(monkeypatch)
        self._email_hook()
        self.mkcalendar("/calendar.ics/")
        event = re.sub("DTEND.*", "DURATION:PT1H", self._future_event())
        self.put("/calendar.ics/event1.ics", event)
        self.put("/calendar.ics/event1.ics", event, check=204)
        assert not any("has been updated" in message for _, _, message in fake.messages)
        self.put("/calendar.ics/event1.ics",
                 event.replace("DURATION:PT1H", "DURATION:PT2H"), check=204)
        assert any("has been updated" in message for _, _, message in fake.messages)

    def test_non_calendar_item_sends_nothing(self, monkeypatch) -> None:
        fake = self._install_fake_smtp(monkeypatch)
        self._email_hook()
        self.create_addressbook("/contacts.vcf/")
        self.put("/contacts.vcf/contact1.vcf", get_file_content("contact1.vcf"))
        assert fake.messages == []
        assert fake.created == []
