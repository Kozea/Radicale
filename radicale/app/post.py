# This file is part of Radicale - CalDAV and CardDAV server
# Copyright © 2008 Nicolas Kandel
# Copyright © 2008 Pascal Halter
# Copyright © 2008-2017 Guillaume Ayoub
# Copyright © 2017-2021 Unrud <unrud@outlook.com>
# Copyright © 2020-2020 Tom Hacohen <tom@stosb.com>
# Copyright © 2025-2026 Peter Bieringer <pb@bieringer.de>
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

import posixpath
import socket
from http import client
from typing import Iterable, List, Optional, Tuple
from xml.etree import ElementTree as ET

import vobject

from radicale import httputils
from radicale import item as radicale_item
from radicale import pathutils, rights, storage, types, xmlutils
from radicale.app.base import ApplicationBase
from radicale.hook import HookNotificationItem, HookNotificationItemTypes
from radicale.hook.email.scheduling import (apply_partstat, owner_addresses,
                                            parse_event, parse_schedule_reply)
from radicale.log import logger
from radicale.push import http_date
from radicale.push import xml as push_xml

OUTBOX_PREFIX = "/.outbox/"


class ApplicationPartPost(ApplicationBase):

    def do_POST(self, environ: types.WSGIEnviron, base_prefix: str,
                path: str, user: str, user_groups: set, request_info: dict) -> types.WSGIResponse:
        """Manage POST request."""
        if path == "/.web" or path.startswith("/.web/"):
            return self._web.post(environ, base_prefix, path, user, user_groups, request_info)
        elif path == "/.sharing" or path.startswith("/.sharing/"):
            return self._sharing.post(environ, base_prefix, path, user, user_groups, request_info)
        elif path.startswith(OUTBOX_PREFIX):
            return self._post_schedule_outbox(
                environ, base_prefix, path, user, user_groups, request_info)
        elif self._push.enabled:
            return self._push_register(
                environ, base_prefix, path, user, user_groups, request_info)
        return httputils.METHOD_NOT_ALLOWED

    def _push_error(self, name: str, request_info: dict
                    ) -> types.WSGIResponse:
        """A 403 with the precondition ``name`` (draft, section 3.1.3)."""
        root = ET.Element(xmlutils.make_clark("D:error"))
        ET.SubElement(root, "{%s}%s" % (push_xml.NS, name))
        headers = {"Content-Type": "text/xml; charset=%s" % self._encoding}
        return (client.FORBIDDEN, headers,
                self._xml_response(root, request_info), None)

    def _push_register(self, environ: types.WSGIEnviron, base_prefix: str,
                       path: str, user: str, user_groups: set,
                       request_info: dict) -> types.WSGIResponse:
        """Manage a ``push-register`` POST (WebDAV-Push, section 3.1)."""
        try:
            xml_content = self._read_xml_request_body(environ, request_info)
        except RuntimeError as e:
            logger.warning(
                "Bad POST request on %r: %s", path, e)
            return httputils.BAD_REQUEST
        except socket.timeout:
            logger.debug("Client timed out", exc_info=True)
            return httputils.REQUEST_TIMEOUT
        if xml_content is None or xml_content.tag != (
                "{%s}push-register" % push_xml.NS):
            return httputils.METHOD_NOT_ALLOWED
        if not user:
            return httputils.NOT_ALLOWED
        # The same rule as the push properties of PROPFIND.
        with self._storage.acquire_lock("r", user):
            collection = next(iter(self._storage.discover(path)), None)
            if (self._push.capable_kind(collection) is None or
                    not isinstance(collection, storage.BaseCollection) or
                    not rights.intersect(
                        self._rights.authorization(
                            user, user_groups,
                            pathutils.unstrip_path(collection.path, True)),
                        "r" if collection.tag else "R")):
                return self._push_error("push-not-available", request_info)
            collection_path = collection.path
        try:
            request = push_xml.parse_push_register(xml_content)
        except push_xml.InvalidSubscription as e:
            logger.info("Refused a push registration on %r: %s", path, e)
            return self._push_error("invalid-subscription", request_info)
        except push_xml.NoSupportedTrigger:
            return self._push_error("no-supported-trigger", request_info)
        try:
            result = self._push.register(
                user, user_groups, collection_path, request, base_prefix)
        except push_xml.InvalidSubscription as e:
            logger.info("Refused a push registration on %r: %s", path, e)
            return self._push_error("invalid-subscription", request_info)
        except Exception:
            # Push must never crash a request.
            logger.error("Cannot store a push registration on %r", path,
                         exc_info=True)
            return self._push_error("push-not-available", request_info)
        return result.status, {
            "Location": result.location,
            "Expires": http_date(result.expires)}, None, None

    def _itip_identities(self, user: str) -> List[str]:
        """The iTIP addresses ``user`` owns.

        The single place that reads the two identity settings
        (``itip_owner_map`` and ``itip_organizer_is_username``), so
        poster identities and organizer addresses follow one rule.
        """
        return owner_addresses(
            user,
            self.configuration.get("hook", "itip_owner_map"),
            self.configuration.get("hook", "itip_organizer_is_username"))

    def _find_principals_by_address(self, email: str) -> List[str]:
        """All usernames whose iTIP identities include ``email``.

        The evidence is the same as for the email hook: the
        ``itip_owner_map`` entries and ``itip_organizer_is_username``.
        Top-level collections are scanned; instance counts are
        small enough that a reverse index is not worth keeping.
        Several users can answer to one address (a shared alias
        mapped twice); the caller must refuse to pick one.
        """
        found = []
        for collection in self._storage.discover("/", "1", None, set()):
            if not isinstance(collection, storage.BaseCollection):
                continue
            if not collection.is_principal:
                continue
            if email in self._itip_identities(collection.path):
                found.append(collection.path)
        return found

    def _organizer_calendars(self, organizer_user: str) -> Iterable[storage.BaseCollection]:
        """The VCALENDAR collections owned by ``organizer_user``.

        A collection's owner is its first path segment: the user's
        home ``/alice/…`` covers the usual layout, and a calendar
        placed directly at top level by a permissive rights file is
        covered by the same test. Nested calendars below the
        principal are the children yielded at depth 1.
        """
        for collection in self._storage.discover("/", "1", None, set()):
            if not isinstance(collection, storage.BaseCollection):
                continue
            if collection.owner != organizer_user:
                continue
            if collection.tag == "VCALENDAR":
                yield collection
            elif collection.is_principal:
                for child in self._storage.discover(
                        "/%s/" % collection.path, "1", None, set()):
                    if (isinstance(child, storage.BaseCollection) and
                            child.tag == "VCALENDAR"):
                        yield child

    def _find_event_by_uid(
            self, organizer_user: str, uid: str) -> Tuple[
                Optional[storage.BaseCollection], Optional[str], Optional[str]]:
        """Locate one of the organizer's VEVENTs by UID.

        Returns ``(collection, href, serialized_item)``, or a tuple
        of Nones when no calendar of the organizer holds that UID.
        A copy of an event that they only attend does not count.
        A first-item-wins lookup: a UID that appears in two of the
        organizer's calendars is an invalid calendar state already
        rejected by the ``PUT`` UID check, so no tie-break is made.
        """
        identities = self._itip_identities(organizer_user)
        for collection in self._organizer_calendars(organizer_user):
            # The same fast path ``has_uid`` uses: Radicale names item
            # files after the UID (or its etag), so those hrefs are
            # deterministic; only custom hrefs need the full scan.
            candidates = [uid + ".ics",
                          radicale_item.get_etag(uid).strip('"') + ".ics"]
            hrefs = [href for href in candidates
                     if pathutils.is_safe_filesystem_path_component(href)]
            item = None
            for _, candidate in collection.get_multi(hrefs):
                if candidate is not None and candidate.uid == uid:
                    item = candidate
                    break
            # Only custom hrefs (clients that PUT under a name other
            # than the UID, as some Apple Calendar setups do) need the
            # full scan; the deterministic candidates above cover the
            # common case with two cache lookups. The scan costs no
            # more than the UID-conflict check a plain PUT performs
            # (``has_uid`` falls back to the same ``get_all()`` pass
            # under the same lock), so the outbox adds no cheaper
            # scanning channel than ``PUT`` already offers.
            if item is None:
                for candidate in collection.get_all():
                    if candidate.uid == uid:
                        item = candidate
                        break
            if item is not None:
                content = item.serialize()
                event = parse_event(content)
                if event and event.organizer_email in identities:
                    return collection, item.href, content
        return None, None, None

    def _post_schedule_outbox(self, environ: types.WSGIEnviron, base_prefix: str,
                              path: str, user: str, user_groups: set,
                              request_info: dict) -> types.WSGIResponse:
        """Apply an iTIP METHOD:REPLY posted to a schedule outbox.

        A pragmatic subset of RFC 6638 (2.1 outbox discovery, 4
        incoming-message processing), opt-in through
        ``[hook] itip_outbox``): a user's clients post scheduling
        messages to the user's own outbox. This first step applies
        replies only:

        * Only authenticated as the outbox owner. Anonymous gets
          a 401 (the application turns this NOT_ALLOWED into 401
          for an empty user); a POST to someone else's outbox is a
          plain 403 -- an outbox is not a proxy for other users.
        * Only the poster's own participation changes. The poster
          must own at least one iTIP address (``itip_owner_map``
          or ``itip_organizer_is_username``), must not be denied
          entirely by the rights file, and only ATTENDEE lines whose
          address the poster owns are applied. A message speaking for
          attendees the poster is not gets those lines ignored, never
          applied. The exception is an account the operator lists in
          ``itip_outbox_relay_users``: it needs no address, and may
          answer for any attendee, one per message.
        * The organizer must be a local principal, and the mapping
          to it unambiguous: an ``itip_owner_map`` that gives one
          address to several users gets replies refused (403), not
          spread. Replies for organizers on other servers are
          refused; nothing is relayed off-server, so no SMTP is
          involved here. The stored event must have that principal
          as its organizer too.
        * The only field the outbox decides to change is the
          PARTSTAT parameter of a matching ATTENDEE line. The item
          is then stored through the normal re-serialized path (as
          for any ``PUT``). The write takes the organizer's storage
          lock — the organizer owns the event being changed, not the
          poster — and goes through ``collection.upload`` plus
          ``hook.notify``, so sync tokens and existing hooks behave
          as for any update. The email hook stays silent because a
          PARTSTAT-only change is not an event update in its diff
          (by design).

        Replies that parse to nothing usable (see
        ``parse_schedule_reply``) are rejected with 400 without
        touching any calendar.
        """
        if not self.configuration.get("hook", "itip_outbox"):
            return httputils.NOT_FOUND

        outbox_owner = path.removeprefix(OUTBOX_PREFIX).strip("/")
        if not user:
            logger.warning("Schedule outbox POST by an anonymous user to %r", path)
            return httputils.NOT_ALLOWED
        if outbox_owner != user:
            logger.warning("Schedule outbox POST by %r targets the outbox of %r",
                           user, outbox_owner)
            return httputils.NOT_ALLOWED

        identities = set(self._itip_identities(user))
        # A relay account passes on replies that came by email. The
        # operator trusts it to have checked the sender, so it needs
        # no iTIP address of its own.
        relay = user in self.configuration.get(
            "hook", "itip_outbox_relay_users")
        if not identities and not relay:
            logger.warning("Schedule outbox POST by %r who owns no iTIP address "
                           "(check [hook] itip_owner_map or "
                           "itip_outbox_relay_users)", user)
            return httputils.NOT_ALLOWED
        # A user whom the [rights] file denies entirely must not gain
        # a write channel through the outbox: the poster needs at
        # least some access to its own principal. This is deliberately
        # not a check on the organizer's collection: the point of
        # server-side scheduling is that an attendee answers an
        # invitation without holding rights on the organizer's
        # calendar. The blast radius of a reply is kept small by the
        # identity filter below, not by the rights file.
        if not rights.intersect(
                self._rights.authorization(user, user_groups,
                                           "/%s/" % user),
                "RrWw"):
            logger.warning("Schedule outbox POST by %r whom the rights file "
                           "denies entirely", user)
            return httputils.NOT_ALLOWED

        # A browser that is signed in here also sends the login along with
        # a form on another website. A form cannot have this content type.
        content_type = environ.get("CONTENT_TYPE", "")
        if content_type.split(";")[0].strip().lower() != "text/calendar":
            logger.warning("Schedule outbox POST by %r: content type %r is not "
                           "text/calendar", user, content_type)
            return httputils.bad_request("Content-type not supported")
        try:
            body = httputils.read_request_body(
                self.configuration, environ, request_info)
        except Exception:
            logger.warning("Schedule outbox POST by %r: unreadable request body",
                           user)
            return httputils.BAD_REQUEST
        reply = parse_schedule_reply(body)
        if reply is None:
            logger.warning("Schedule outbox POST by %r: not a single-VEVENT "
                           "METHOD:REPLY calendar object", user)
            return httputils.BAD_REQUEST
        if relay and not reply.single_attendee:
            # RFC 5546 3.2.3: a reply lists the attendee who replies.
            # With a second line, or a second address in the line, a
            # guest could add an answer for somebody else to their own
            # email.
            logger.warning("Schedule outbox POST by relay account %r: the reply "
                           "does not have exactly one ATTENDEE line with "
                           "nothing but a mailto: address", user)
            return httputils.NOT_ALLOWED

        organizer_users = self._find_principals_by_address(reply.organizer_email)
        if len(organizer_users) > 1:
            # One address mapped to several users (a shared team alias):
            # the reply cannot be attributed to one organizer, so it is
            # applied to none. Fail closed and tell the operator, who
            # owns the map, to disambiguate it.
            logger.warning("Schedule outbox POST by %r: organizer address %r "
                           "maps to several principals (%s), reply not "
                           "attributed", user, reply.organizer_email,
                           ", ".join(sorted(organizer_users)))
            return httputils.NOT_ALLOWED
        if not organizer_users:
            # An external organizer gets a client-side or email
            # round-trip; this outbox does not relay off-server.
            logger.warning("Schedule outbox POST by %r: organizer %r is not a "
                           "local principal, message not relayed",
                           user, reply.organizer_email)
            return httputils.NOT_FOUND
        organizer_user = organizer_users[0]

        # Everything the message claims about attendees the poster
        # does not own is dropped here, before anything is applied.
        # A relay account speaks for the attendee who sent the email.
        updates = [(email, partstat)
                   for email, partstat in sorted(reply.attendees.items())
                   if relay or email in identities]
        if not updates:
            logger.warning("Schedule outbox POST by %r: no ATTENDEE line of the "
                           "reply is owned by the poster", user)
            return httputils.NOT_ALLOWED

        organizer_path = "/%s/" % organizer_user
        dont_notify = self._push_dont_notify(environ, user)
        with self._hook_notifier(organizer_path) as notify, self._storage.acquire_lock(
                "w", organizer_user, path=organizer_path,
                request="POST", actor=user):
            collection, href, old_content = self._find_event_by_uid(
                organizer_user, reply.uid)
            if collection is None or href is None or old_content is None:
                logger.warning("Schedule outbox POST by %r: no event with UID %r "
                               "organized by %r",
                               user, reply.uid, organizer_user)
                return httputils.NOT_FOUND

            new_content, matched = apply_partstat(old_content, updates)
            if matched == 0:
                logger.warning("Schedule outbox POST by %r: event %r does not "
                               "list the replied attendee of %r",
                               user, reply.uid, organizer_user)
                return httputils.NOT_FOUND
            if new_content is None:
                # Every reported status is already stored: a repeated
                # reply succeeds without a second modification.
                logger.debug("Schedule outbox POST by %r: event %r already "
                             "carries the reported PARTSTAT", user, reply.uid)
                return client.NO_CONTENT, {}, None, None

            try:
                vobject_item, = vobject.readComponents(new_content)
                new_item = radicale_item.Item(
                    collection_path=collection.path,
                    vobject_item=vobject_item, href=href)
                new_item.prepare()
            except Exception:
                # The rewrite of a stored event must stay valid; if it
                # is not, the bug is here, not in the message.
                logger.error("Schedule outbox POST by %r: refusing rewritten "
                             "event %r", user, reply.uid, exc_info=True)
                return httputils.INTERNAL_SERVER_ERROR

            try:
                uploaded_item, replaced_item = collection.upload(href, new_item)
            except ValueError as e:
                logger.error("Schedule outbox POST by %r: upload of event %r "
                             "failed: %s", user, reply.uid, e, exc_info=True)
                return httputils.INTERNAL_SERVER_ERROR

            self._push_notify(dont_notify, "content", collection.path)

            if self._hook.enabled and replaced_item is not None:
                # Same notification a PUT of this item produces. The
                # iTIP email hook sends nothing for a PARTSTAT-only
                # change; other hook consumers see the update.
                hook_notification_item = HookNotificationItem(
                    notification_item_type=HookNotificationItemTypes.UPSERT,
                    path=posixpath.join("/", collection.path, href),
                    content=new_item.serialize(),
                    content_type=new_item.name,
                    uid=None,
                    old_content=replaced_item.serialize(),
                    new_content=new_item.serialize(),
                    actor=user,
                )
                notify(hook_notification_item)

        logger.info("Schedule outbox POST by %r: PARTSTAT of %s applied to "
                    "event %r of %r", user,
                    ", ".join(sorted(email for email, _ in updates)),
                    reply.uid, organizer_user)
        return client.NO_CONTENT, {}, None, None
