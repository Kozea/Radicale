# This file is part of Radicale - CalDAV and CardDAV server
# Copyright © 2008 Nicolas Kandel
# Copyright © 2008 Pascal Halter
# Copyright © 2008-2017 Guillaume Ayoub
# Copyright © 2017-2023 Unrud <unrud@outlook.com>
# Copyright © 2023-2027 Peter Bieringer <pb@bieringer.de>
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

import errno
import logging
import posixpath
import re
from http import client
from urllib.parse import unquote, urlparse

from radicale import httputils, pathutils, storage, types, utils
from radicale.app import base as app_base
from radicale.app.base import Access, ApplicationBase
from radicale.log import logger


class ApplicationPartMove(ApplicationBase):

    def do_MOVE(self, environ: types.WSGIEnviron, base_prefix: str,
                path: str, user: str, user_groups: set[str], request_info: dict) -> types.WSGIResponse:
        """Manage MOVE request."""
        actor = user
        raw_dest = environ.get("HTTP_DESTINATION", "")

        # Decode URL-encoded characters (e.g. %40 -> @) before parsing
        raw_dest_decoded = unquote(raw_dest)
        to_url = urlparse(raw_dest_decoded)

        # Only check netloc for absolute URLs
        if to_url.netloc:
            to_netloc_with_port = to_url.netloc
            if to_url.port is None:
                to_netloc_with_port += (":443" if to_url.scheme == "https"
                                        else ":80")
            if to_netloc_with_port != utils.get_server_netloc(environ, force_port=True):
                logger.info("Unsupported destination address: %r", raw_dest)
                # Remote destination server, not supported
                return httputils.REMOTE_DESTINATION

        to_user = user
        to_user_groups = user_groups
        to_permissions_filter = None
        permissions_filter = None
        shared = False
        if self._sharing._enabled:
            # Sharing by token or map (if enabled)
            share = self._sharing.sharing_collection_resolver(path, user, user_groups)
            if share:
                if path != share['PathMapped']:
                    shared = True
                    # overwrite and run through extended permission check
                    path = share['PathMapped']
                    user = share['Owner']
                    user_groups = set([])
                    permissions_filter = share['Permissions']
                else:
                    if logger.isEnabledFor(logging.DEBUG):
                        logger.trace("MOVE/shares: skip overlap mapping: path=%r", path)
        access = Access(self._rights, user, user_groups, path, permissions_filter)
        if not access.check("w"):
            return httputils.NOT_ALLOWED
        if (("f" in access.permissions or "f" in access.parent_permissions) and
                "r" not in access.permissions and
                "r" not in access.parent_permissions):
            return httputils.NOT_ALLOWED
        to_path = pathutils.sanitize_path(to_url.path)
        if logger.isEnabledFor(logging.DEBUG):
            logger.trace("check to_path %r for compliance to %r", to_path, self._validate_path_value)
        if not app_base._check_path_format(self._storage, to_path, self._validate_path_value):
            logger.warning("request contains invalid path: %r (not compliant to %r)", to_path, self._validate_path_value)
            return httputils.BAD_REQUEST
        if not (to_path + "/").startswith(base_prefix + "/"):
            logger.warning("Destination %r from MOVE request on %r doesn't "
                           "start with base prefix", to_path, path)
            return httputils.NOT_ALLOWED
        to_path = to_path[len(base_prefix):]
        if self._sharing._enabled:
            # Sharing by token or map (if enabled)
            share = self._sharing.sharing_collection_resolver(to_path, to_user, to_user_groups)
            if share:
                shared = True
                # overwrite and run through extended permission check
                to_path = share['PathMapped']
                to_user = share['Owner']
                to_user_groups = set([])
                to_permissions_filter = share['Permissions']
        to_access = Access(self._rights, to_user, to_user_groups, to_path, to_permissions_filter)
        if not to_access.check("w"):
            logger.notice("MOVE request %r -> %r: missing write permission", path, to_path)
            return httputils.NOT_ALLOWED

        dont_notify = self._push_dont_notify(environ, actor)
        with self._storage.acquire_lock("w", user, path=path, request="MOVE", to_path=to_path, actor=actor):
            item = next(iter(self._storage.discover(path)), None)
            if not item:
                return httputils.NOT_FOUND
            if (not access.check("w", item) or
                    not to_access.check("w", item)):
                return httputils.NOT_ALLOWED
            if isinstance(item, storage.BaseCollection):
                answer = self._move_collection(item, path, to_path, access,
                                               shared)
                if answer[0] == client.CREATED:
                    self._push_notify(
                        dont_notify, "content", path,
                        pathutils.parent_path(path),
                        pathutils.parent_path(to_path))
                return answer

            to_item = next(iter(self._storage.discover(to_path)), None)
            if isinstance(to_item, storage.BaseCollection):
                return httputils.FORBIDDEN
            to_parent_path = pathutils.parent_path(to_path)
            to_collection = next(iter(
                self._storage.discover(to_parent_path)), None)
            if not to_collection:
                logger.error("MOVE request %r -> %r: target is not a collection", path, to_path)
                return httputils.CONFLICT
            assert isinstance(to_collection, storage.BaseCollection)
            assert item.collection is not None
            collection_tag = item.collection.tag
            if not collection_tag or collection_tag != to_collection.tag:
                return httputils.FORBIDDEN
            if to_item and environ.get("HTTP_OVERWRITE", "F") != "T":
                return httputils.PRECONDITION_FAILED
            if (to_item and item.uid != to_item.uid or
                    not to_item and
                    to_collection.path != item.collection.path and
                    to_collection.has_uid(item.uid)):
                return self._webdav_error_response(
                    client.CONFLICT, "%s:no-uid-conflict" % (
                        "C" if collection_tag == "VCALENDAR" else "CR"), request_info)
            to_href = posixpath.basename(pathutils.strip_path(to_path))
            try:
                self._storage.move(item, to_collection, to_href)
            except ValueError as e:
                # return better matching HTTP result in case errno is provided and catched
                errno_match = re.search("\\[Errno ([0-9]+)\\]", str(e))
                if errno_match:
                    logger.error(
                        "Failed MOVE request on %r: %s", path, e, exc_info=True)
                    errno_e = int(errno_match.group(1))
                    if errno_e == errno.ENOSPC:
                        return httputils.INSUFFICIENT_STORAGE
                    elif errno_e in [errno.EPERM, errno.EACCES]:
                        return httputils.FORBIDDEN
                    else:
                        return httputils.INTERNAL_SERVER_ERROR
                else:
                    logger.warning(
                        "Bad MOVE request on %r: %s", path, e, exc_info=True)
                    return httputils.BAD_REQUEST
            self._push_notify(dont_notify, "content",
                              item.collection.path, to_collection.path)
            return client.NO_CONTENT if to_item else client.CREATED, {}, None, None

    def _move_collection(self, collection: storage.BaseCollection, path: str,
                         to_path: str, access: Access,
                         shared: bool) -> types.WSGIResponse:
        """Rename or move a calendar/addressbook (lock already held)."""
        if not collection.tag:
            # Only calendars and addressbooks, not principals or folders
            return httputils.METHOD_NOT_ALLOWED
        if shared:
            # Would hand the owner's collection over to the sharing user
            return httputils.NOT_ALLOWED
        # The source path disappears, so the rules of DELETE apply
        if self._permit_delete_collection:
            if access.check("d", collection):
                return httputils.NOT_ALLOWED
        elif not access.check("D", collection):
            return httputils.NOT_ALLOWED
        if next(iter(self._storage.discover(to_path)), None):
            return httputils.PRECONDITION_FAILED
        to_parent = next(iter(
            self._storage.discover(pathutils.parent_path(to_path))), None)
        if not to_parent:
            return httputils.CONFLICT
        if (not isinstance(to_parent, storage.BaseCollection) or
                to_parent.tag):
            return httputils.FORBIDDEN
        try:
            self._storage.move_collection(collection, to_path)
        except ValueError as e:
            logger.warning(
                "Bad MOVE request on %r: %s", path, e, exc_info=True)
            return httputils.BAD_REQUEST
        return client.CREATED, {}, None, None
