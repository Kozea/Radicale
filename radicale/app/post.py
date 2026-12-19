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

import socket
from http import client
from xml.etree import ElementTree as ET

from radicale import httputils, pathutils, rights, storage, types, xmlutils
from radicale.app.base import ApplicationBase
from radicale.log import logger
from radicale.push import http_date
from radicale.push import xml as push_xml


class ApplicationPartPost(ApplicationBase):

    def do_POST(self, environ: types.WSGIEnviron, base_prefix: str,
                path: str, user: str, user_groups: set, request_info: dict) -> types.WSGIResponse:
        """Manage POST request."""
        if path == "/.web" or path.startswith("/.web/"):
            return self._web.post(environ, base_prefix, path, user, user_groups, request_info)
        elif path == "/.sharing" or path.startswith("/.sharing/"):
            return self._sharing.post(environ, base_prefix, path, user, user_groups, request_info)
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
