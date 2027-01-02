# This file is part of Radicale - CalDAV and CardDAV server
# Copyright © 2008 Nicolas Kandel
# Copyright © 2008 Pascal Halter
# Copyright © 2008-2017 Guillaume Ayoub
# Copyright © 2017-2020 Unrud <unrud@outlook.com>
# Copyright © 2020-2023 Tuna Celik <tuna@jakpark.com>
# Copyright © 2024-2027 Peter Bieringer <pb@bieringer.de>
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
import itertools
import logging
import posixpath
import re
import socket
import sys
from collections import Counter
from http import client
from types import TracebackType
from typing import (Dict, Iterator, List, Mapping, MutableMapping, Optional,
                    Tuple)

import vobject

import radicale.item as radicale_item
from radicale import (httputils, pathutils, rights, storage, types, utils,
                      xmlutils)
from radicale.app.base import Access, ApplicationBase
from radicale.hook import HookNotificationItem, HookNotificationItemTypes
from radicale.log import logger

# VCALENDAR and VSUBSCRIBED both use text/calendar. The first tag wins
# so an empty body creates a calendar. A subscribed collection is MKCOL.
_mimetype_tags: Dict[str, str] = {}
for _tag, _mimetype in xmlutils.MIMETYPES.items():
    if _mimetype not in _mimetype_tags:
        _mimetype_tags[_mimetype] = _tag
MIMETYPE_TAGS: Mapping[str, str] = _mimetype_tags

PRODID = u"-//Radicale//NONSGML Version " + utils.package_version("radicale") + "//EN"
_VTIMEZONE_BLOCK = re.compile(r"^BEGIN:VTIMEZONE\r\n.*?^END:VTIMEZONE\r\n",
                              re.MULTILINE | re.DOTALL)


def _retain_collection_timezones(
        calendar: vobject.base.Component, items: Tuple[radicale_item.Item, ...],
        collection_path: str, max_resource_size: int
        ) -> Tuple[radicale_item.Item, ...]:
    """Retain supplied definitions after the native split has been accepted.

    The native serialized items remain the fallback, including their size
    checks. Never change event lines or use a shorter zone to admit an item
    that failed preparation.
    """
    # Older vobject versions use a process-wide TZID registry. Retaining
    # different definitions for the same TZID across collections is unsafe
    # there. Leave the native prepared items untouched without scoped parsing.
    if not hasattr(vobject.icalendar.VCalendar2_0, "transformContext"):
        return items

    zones: Dict[str, List[vobject.base.Component]] = {}
    for zone in getattr(calendar, "vtimezone_list", []):
        tzid = getattr(zone, "tzid", None)
        if tzid is not None:
            zones.setdefault(tzid.value, []).append(zone)
    if not zones:
        return items

    definitions: Dict[str, Optional[str]] = {}
    candidates: Dict[str, List[Tuple[int, str]]] = {}
    unusable = set()
    for index, item in enumerate(items):
        text = item.serialize()
        blocks = Counter(_VTIMEZONE_BLOCK.findall(text))
        for generated in getattr(item.vobject_item, "vtimezone_list", []):
            tzid = getattr(generated, "tzid", None)
            if tzid is None or len(zones.get(tzid.value, [])) != 1:
                continue
            key = tzid.value
            if key not in definitions:
                zone = zones[key][0]
                try:
                    with vobject.icalendar.VCalendar2_0.transformContext(calendar):
                        definitions[key] = (zone.serialize()
                                            if zone.validate(raiseException=True)
                                            else None)
                except (ValueError, TypeError, AttributeError, OverflowError,
                        vobject.base.VObjectError):
                    definitions[key] = None
            original = definitions[key]
            if original is None:
                continue
            try:
                with vobject.icalendar.VCalendar2_0.transformContext(item.vobject_item):
                    generated_text = generated.serialize()
            except (ValueError, TypeError, AttributeError, OverflowError,
                    vobject.base.VObjectError):
                unusable.add(key)
                continue
            if blocks[generated_text] != 1:
                unusable.add(key)
                continue
            candidates.setdefault(key, []).append((index, generated_text))

    # Select each definition for all its resources or none. Bound the total
    # copied timezone data by the already prepared native output.
    plans: List[List[Tuple[str, str]]] = [[] for _ in items]
    sizes = [len(item.serialize()) for item in items]
    copy_budget = sum(sizes)
    copied_size = 0
    for key in sorted(candidates):
        original = definitions[key]
        assert original is not None
        entries = candidates[key]
        if key in unusable or len({index for index, _ in entries}) != len(entries):
            continue
        added = len(original) * len(entries)
        if copied_size + added > copy_budget or any(
                sizes[index] + len(original) - len(generated) > max_resource_size
                for index, generated in entries):
            continue
        copied_size += added
        for index, generated in entries:
            sizes[index] += len(original) - len(generated)
            plans[index].append((generated, original))

    result: List[radicale_item.Item] = []
    try:
        for item, replacements in zip(items, plans):
            if not replacements:
                result.append(item)
                continue
            text = item.serialize()
            replacement_map = dict(replacements)
            text = _VTIMEZONE_BLOCK.sub(
                lambda match: replacement_map.get(match.group(), match.group()), text)
            retained = radicale_item.Item(
                collection_path=collection_path, text=text)
            retained.prepare()
            if retained.uid != item.uid:
                return items
            result.append(retained)
    except (RuntimeError, ValueError, TypeError, AttributeError, OverflowError,
            vobject.base.VObjectError):
        return items
    return tuple(result)


def prepare(vobject_items: List[vobject.base.Component], path: str,
            content_type: str, permission: bool, parent_permission: bool, max_resource_size: int,
            max_vevent_rrule_occurrence: int,
            tag: Optional[str] = None,
            write_whole_collection: Optional[bool] = None) -> Tuple[
                Iterator[radicale_item.Item],  # items
                Optional[str],  # tag
                Optional[bool],  # write_whole_collection
                Optional[MutableMapping[str, str]],  # props
                Optional[Tuple[type, BaseException, Optional[TracebackType]]]]:
    if (write_whole_collection or permission and not parent_permission):
        write_whole_collection = True
        tag = radicale_item.predict_tag_of_whole_collection(
            vobject_items, MIMETYPE_TAGS.get(content_type))
        if not tag:
            raise ValueError("Can't determine collection tag")
        collection_path = pathutils.strip_path(path)
    elif (write_whole_collection is not None and not write_whole_collection or
          not permission and parent_permission):
        write_whole_collection = False
        if tag is None:
            tag = radicale_item.predict_tag_of_parent_collection(vobject_items)
        collection_path = posixpath.dirname(pathutils.strip_path(path))
    props: Optional[MutableMapping[str, str]] = None
    stored_exc_info = None
    items = []
    try:
        if tag and write_whole_collection is not None:
            radicale_item.check_and_sanitize_items(
                vobject_items,
                max_vevent_rrule_occurrence=max_vevent_rrule_occurrence,
                is_collection=write_whole_collection, tag=tag)
            if write_whole_collection and tag == "VCALENDAR":
                vobject_components: List[vobject.base.Component] = []
                vobject_item, = vobject_items
                for content in ("vevent", "vtodo", "vjournal"):
                    vobject_components.extend(
                        getattr(vobject_item, "%s_list" % content, []))
                vobject_components_by_uid = itertools.groupby(
                    sorted(vobject_components, key=radicale_item.get_uid),
                    radicale_item.get_uid)
                for _, components in vobject_components_by_uid:
                    vobject_collection = vobject.iCalendar()
                    for component in components:
                        vobject_collection.add(component)
                    vobject_collection.add(vobject.base.ContentLine("PRODID", [], PRODID))
                    item = radicale_item.Item(collection_path=collection_path,
                                              vobject_item=vobject_collection)
                    logger.debug("Prepare item with UID '%s'", item.uid)
                    try:
                        item.prepare()
                    except (RuntimeError, ValueError, AttributeError) as e:
                        if logger.isEnabledFor(logging.DEBUG):
                            if item._text is None:
                                content = vobject_item
                            else:
                                content = item._text
                            logger.warning("Problem during prepare item with UID '%s' (content below): %s\n%s", item.uid, e, utils.textwrap_str(content))
                        else:
                            logger.warning("Problem during prepare item with UID '%s' (content suppressed in this loglevel): %s", item.uid, e)
                        raise
                    size = len(item.serialize())
                    if (size > max_resource_size):
                        logger.warning("PUT request contains item with UID %r size %s > limit %s: %r", item.uid, utils.format_unit(size, binary=True), utils.format_unit(max_resource_size, binary=True), path)
                        # Use OverflowError as flag for max_resource_size
                        raise OverflowError
                    else:
                        logger.debug("PUT request contains item with UID %r size %s <= limit %s: %r", item.uid, utils.format_unit(size, binary=True), utils.format_unit(max_resource_size, binary=True), path)
                    items.append(item)
            elif write_whole_collection and tag == "VADDRESSBOOK":
                for vobject_item in vobject_items:
                    item = radicale_item.Item(collection_path=collection_path,
                                              vobject_item=vobject_item)
                    logger.debug("Prepare item with UID '%s'", item.uid)
                    try:
                        item.prepare()
                    except (RuntimeError, ValueError, AttributeError) as e:
                        if logger.isEnabledFor(logging.DEBUG):
                            if item._text is None:
                                content = vobject_item
                            else:
                                content = item._text
                            logger.warning("Problem during prepare item with UID '%s' (content below): %s\n%s", item.uid, e, utils.textwrap_str(content))
                        else:
                            logger.warning("Problem during prepare item with UID '%s' (content suppressed in this loglevel): %s", item.uid, e)
                        raise
                    size = len(item.serialize())
                    if (size > max_resource_size):
                        logger.warning("PUT request contains item with UID %r size %d > limit %d: %r", item.uid, size, max_resource_size, path)
                        # Use OverflowError as flag for max_resource_size
                        raise OverflowError
                    else:
                        logger.debug("PUT request contains item with UID %r size %d <= limit %d: %r", item.uid, size, max_resource_size, path)
                    items.append(item)
            elif not write_whole_collection:
                vobject_item, = vobject_items
                item = radicale_item.Item(collection_path=collection_path,
                                          vobject_item=vobject_item)
                item.prepare()
                size = len(item.serialize())
                if (size > max_resource_size):
                    logger.warning("PUT request contains item with UID %r size %d above limit %d: %r", item.uid, size, max_resource_size, path)
                    # Use OverflowError as flag for max_resource_size
                    raise OverflowError
                else:
                    logger.debug("PUT request contains item with UID %r size %d below limit %d: %r", item.uid, size, max_resource_size, path)
                items.append(item)

        if write_whole_collection:
            props = {}
            # prepare() already rejected an empty tag for a whole collection.
            assert tag
            props["tag"] = tag
            if tag == "VCALENDAR" and vobject_items:
                if hasattr(vobject_items[0], "x_wr_calname"):
                    calname = vobject_items[0].x_wr_calname.value
                    if calname:
                        props["D:displayname"] = calname
                if hasattr(vobject_items[0], "x_wr_caldesc"):
                    caldesc = vobject_items[0].x_wr_caldesc.value
                    if caldesc:
                        props["C:calendar-description"] = caldesc
            props = radicale_item.check_and_sanitize_props(props)
    except Exception:
        exc_info_or_none_tuple = sys.exc_info()
        assert exc_info_or_none_tuple[0] is not None
        stored_exc_info = exc_info_or_none_tuple

    # Use iterator for items and delete references to free memory early
    def items_iter() -> Iterator[radicale_item.Item]:
        while items:
            yield items.pop(0)
    return items_iter(), tag, write_whole_collection, props, stored_exc_info


class ApplicationPartPut(ApplicationBase):

    def do_PUT(self, environ: types.WSGIEnviron, base_prefix: str,
               path: str, user: str, user_groups: set[str], request_info: dict) -> types.WSGIResponse:
        """Manage PUT request."""
        actor = user
        permissions_filter = None
        if self._sharing._enabled:
            # Sharing by token or map (if enabled)
            share = self._sharing.sharing_collection_resolver(path, user, user_groups)
            if share:
                if path != share['PathMapped']:
                    # overwrite and run through extended permission check
                    path = share['PathMapped']
                    user = share['Owner']
                    user_groups = set([])
                    permissions_filter = share['Permissions']
                else:
                    if logger.isEnabledFor(logging.DEBUG):
                        logger.trace("PUT/shares: skip overlap mapping: path=%r", path)

        access = Access(self._rights, user, user_groups, path, permissions_filter)
        if not access.check("w"):
            return httputils.NOT_ALLOWED
        try:
            content = httputils.read_request_body(self.configuration, environ, request_info)
        except RuntimeError as e:
            logger.warning("Bad PUT request on %r (read_request_body): %s", path, e, exc_info=True)
            return httputils.BAD_REQUEST
        except socket.timeout:
            logger.debug("Client timed out", exc_info=True)
            return httputils.REQUEST_TIMEOUT
        # Prepare before locking
        content_type = environ.get("CONTENT_TYPE", "").split(";",
                                                             maxsplit=1)[0]
        try:
            vobject_items = radicale_item.read_components(content or "")
        except Exception as e:
            logger.warning(
                "Bad PUT request on %r (read_components using vobject): %s", path, e, exc_info=True)
            if self._log_bad_put_request_content:
                if logger.isEnabledFor(logging.WARNING):
                    logger.warning("Bad PUT request content of %r:\n%s", path, utils.textwrap_str(content))
                if logger.isEnabledFor(logging.DEBUG):
                    logger.debug("Request content (sha256sum): %s", utils.sha256_str(content))
                    logger.debug("Request content (hexdump/lines):\n%s", utils.hexdump_lines(content))
            else:
                logger.debug("Bad PUT request content: suppressed by config/option [logging] bad_put_request_content")
            return httputils.BAD_REQUEST
        (prepared_items, prepared_tag, prepared_write_whole_collection,
         prepared_props, prepared_exc_info) = prepare(
             vobject_items, path, content_type,
             bool(rights.intersect(access.permissions, "Ww")),
             bool(rights.intersect(access.parent_permissions, "w")),
             self._max_resource_size,
             self._max_vevent_rrule_occurrence,
             )

        dont_notify = self._push_dont_notify(environ, actor)
        with self._hook_notifier(path) as notify, self._storage.acquire_lock("w", user, path=path, request="PUT", actor=actor):
            item = next(iter(self._storage.discover(path)), None)
            parent_item = next(iter(
                self._storage.discover(access.parent_path)), None)
            if not isinstance(parent_item, storage.BaseCollection):
                return httputils.CONFLICT

            write_whole_collection = (
                isinstance(item, storage.BaseCollection) or
                not parent_item.tag)

            if write_whole_collection:
                tag = prepared_tag
            else:
                tag = parent_item.tag

            if write_whole_collection:
                if ("w" if tag else "W") not in access.permissions:
                    if not parent_item.tag:
                        logger.warning("Not a collection (check .Radicale.props): %r", parent_item.path)
                    return httputils.NOT_ALLOWED
                if not self._permit_overwrite_collection:
                    if ("O") not in access.permissions:
                        logger.info("overwrite of collection is prevented by config/option [rights] permit_overwrite_collection and not explicit allowed by permssion 'O': %r", path)
                        return httputils.NOT_ALLOWED
                else:
                    if ("o") in access.permissions:
                        logger.info("overwrite of collection is allowed by config/option [rights] permit_overwrite_collection but explicit forbidden by permission 'o': %r", path)
                        return httputils.NOT_ALLOWED
            elif "w" not in access.parent_permissions:
                return httputils.NOT_ALLOWED

            etag = environ.get("HTTP_IF_MATCH", "")
            if item and not etag and self._strict_preconditions:
                logger.warning("Precondition failed for %r: existing item, no If-Match header, strict mode enabled", path)
                return httputils.PRECONDITION_FAILED
            if not item and etag:
                # Etag asked but no item found: item has been removed
                logger.warning("Precondition failed on PUT request for %r (HTTP_IF_MATCH: %s, item not existing)", path, etag)
                return httputils.PRECONDITION_FAILED
            if item and etag and etag not in ("*", item.etag):
                # Etag asked but item not matching: item has changed
                # ("*" matches any existing item, RFC 9110 section 13.1.1)
                logger.warning("Precondition failed on PUT request for %r (HTTP_IF_MATCH: %s, item has different etag: %s)", path, etag, item.etag)
                return httputils.PRECONDITION_FAILED
            if item and etag:
                logger.debug("Precondition passed on PUT request for %r (HTTP_IF_MATCH: %s, item has etag: %s)", path, etag, item.etag)

            match = environ.get("HTTP_IF_NONE_MATCH", "") == "*"
            if item and match:
                # Creation asked but item found: item can't be replaced
                logger.warning("Precondition failed on PUT request for %r (HTTP_IF_NONE_MATCH: *, creation requested but item found with etag: %s)", path, item.etag)
                return httputils.PRECONDITION_FAILED
            if match:
                logger.debug("Precondition passed on PUT request for %r (HTTP_IF_NONE_MATCH: *)", path)

            if (tag != prepared_tag or
                    prepared_write_whole_collection != write_whole_collection):
                (prepared_items, prepared_tag, prepared_write_whole_collection,
                 prepared_props, prepared_exc_info) = prepare(
                     vobject_items, path, content_type,
                     bool(rights.intersect(access.permissions, "Ww")),
                     bool(rights.intersect(access.parent_permissions, "w")),
                     self._max_resource_size,
                     self._max_vevent_rrule_occurrence,
                     tag, write_whole_collection)
            props = prepared_props
            if prepared_exc_info:
                # Use OverflowError as flag for max_resource_size
                if prepared_exc_info[0] == OverflowError:
                    return httputils.PRECONDITION_FAILED
                else:
                    logger.warning(
                        "Bad PUT request on %r (prepare): %s", path, prepared_exc_info[1],
                        exc_info=prepared_exc_info)
                    return httputils.BAD_REQUEST

            if write_whole_collection:
                created = not item
                try:
                    # create_collection consumes its items iterator. Keep the
                    # prepared items so the hook can still report each one.
                    stored_items = tuple(prepared_items)
                    if prepared_tag == "VCALENDAR":
                        try:
                            stored_items = _retain_collection_timezones(
                                vobject_items[0], stored_items,
                                pathutils.strip_path(path), self._max_resource_size)
                        except Exception:
                            # The native items have already been accepted.
                            logger.warning("Could not retain supplied timezones for %r", path,
                                           exc_info=True)
                    col, replaced_items, new_item_hrefs = self._storage.create_collection(
                        href=path,
                        items=stored_items,
                        props=props)
                    # Only run the hook if the hook is enabled
                    if self._hook.enabled:
                        for item in stored_items:
                            # Try to grab the previously-existing item by href
                            existing_item = replaced_items.get(item.href, None)  # type: ignore
                            if existing_item:
                                hook_notification_item = HookNotificationItem(
                                    notification_item_type=HookNotificationItemTypes.UPSERT,
                                    path=access.path,
                                    content=item.serialize(),
                                    content_type=item.name,
                                    uid=None,
                                    old_content=existing_item.serialize(),
                                    new_content=item.serialize(),
                                    actor=actor,
                                )
                            else:  # We assume the item is new because it was not in the replaced_items
                                hook_notification_item = HookNotificationItem(
                                    notification_item_type=HookNotificationItemTypes.UPSERT,
                                    path=access.path,
                                    content=item.serialize(),
                                    content_type=item.name,
                                    uid=None,
                                    old_content=None,
                                    new_content=item.serialize(),
                                    actor=actor,
                                )
                            notify(hook_notification_item)
                except ValueError as e:
                    logger.warning(
                        "Bad PUT request on %r (create_collection): %s", path, e, exc_info=True)
                    return httputils.BAD_REQUEST
                self._push_notify(dont_notify, "content", path)
                if created:
                    self._push_notify(dont_notify, "content",
                                      pathutils.parent_path(path))
            else:
                assert not isinstance(item, storage.BaseCollection)
                prepared_item, = prepared_items
                if (item and item.uid != prepared_item.uid or
                        not item and parent_item.has_uid(prepared_item.uid)):
                    request_info["status"] = client.CONFLICT
                    return self._webdav_error_response(
                        client.CONFLICT, "%s:no-uid-conflict" % (
                            "C" if tag == "VCALENDAR" else "CR"), request_info)

                href = posixpath.basename(pathutils.strip_path(path))
                try:
                    uploaded_item, replaced_item = parent_item.upload(href, prepared_item)
                    etag = uploaded_item.etag
                    if self._hook.enabled:
                        hook_notification_item = HookNotificationItem(
                            notification_item_type=HookNotificationItemTypes.UPSERT,
                            path=access.path,
                            content=prepared_item.serialize(),
                            content_type=prepared_item.name,
                            uid=None,
                            old_content=replaced_item.serialize() if replaced_item else None,
                            new_content=prepared_item.serialize(),
                            actor=actor,
                        )
                        notify(hook_notification_item)
                except ValueError as e:
                    # return better matching HTTP result in case errno is provided and catched
                    errno_match = re.search("\\[Errno ([0-9]+)\\]", str(e))
                    if errno_match:
                        logger.error(
                            "Failed PUT request on %r (upload): %s", path, e, exc_info=False)
                        errno_e = int(errno_match.group(1))
                        if errno_e == errno.ENOSPC:
                            return httputils.INSUFFICIENT_STORAGE
                        elif errno_e in [errno.EPERM, errno.EACCES]:
                            return httputils.FORBIDDEN
                        else:
                            return httputils.INTERNAL_SERVER_ERROR
                    else:
                        logger.warning(
                            "Bad PUT request on %r (upload): %s", path, e, exc_info=True)
                        return httputils.BAD_REQUEST
                self._push_notify(dont_notify, "content", parent_item.path)
                if (item and item.uid == prepared_item.uid):
                    logger.debug("PUT request updated existing item %r", path)
                    headers = {"ETag": etag}
                    return client.NO_CONTENT, headers, None, None

            headers = {"ETag": etag}
            return client.CREATED, headers, None, None
