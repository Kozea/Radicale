# This file is part of Radicale - CalDAV and CardDAV server
# Copyright © 2008 Nicolas Kandel
# Copyright © 2008 Pascal Halter
# Copyright © 2008-2017 Guillaume Ayoub
# Copyright © 2017-2021 Unrud <unrud@outlook.com>
# Copyright © 2024-2024 Pieter Hijma <pieterhijma@users.noreply.github.com>
# Copyright © 2024-2024 Ray <ray@react0r.com>
# Copyright © 2024-2025 Georgiy <metallerok@gmail.com>
# Copyright © 2024-2026 Peter Bieringer <pb@bieringer.de>
# Copyright © 2025-2025 David Greaves <david@dgreaves.com>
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

import contextlib
import copy
import datetime
import itertools
import logging
import posixpath
import socket
import uuid
import xml.etree.ElementTree as ET
from http import client
from typing import (Callable, Iterable, Iterator, List, Optional, Sequence,
                    Tuple, Union)
from urllib.parse import quote, unquote, urlparse

import vobject
import vobject.base
from vobject.base import ContentLine

import radicale.item as radicale_item
from radicale import httputils, pathutils, storage, types, utils, xmlutils
from radicale.app.base import Access, ApplicationBase
from radicale.item import filter as radicale_filter
from radicale.log import logger

DT_FORMAT_TIMESTAMP: str = '%Y%m%dT%H%M%SZ'
DT_FORMAT_FLOATING: str = '%Y%m%dT%H%M%S'
DT_FORMAT_DATE: str = '%Y%m%d'

FreeBusyPeriod = Tuple[datetime.datetime, datetime.datetime, str]


def _to_utc(value: datetime.datetime) -> datetime.datetime:
    if not isinstance(value, datetime.datetime):
        value = datetime.datetime.combine(value, datetime.datetime.min.time())
    if value.tzinfo is None:
        return value.replace(tzinfo=vobject.icalendar.utc)
    return value.astimezone(vobject.icalendar.utc)


def _merge_freebusy_periods(periods: List[FreeBusyPeriod]) -> List[FreeBusyPeriod]:
    grouped: dict = {}
    for start, end, fbtype in periods:
        grouped.setdefault(fbtype, []).append((start, end))
    merged: List[FreeBusyPeriod] = []
    for fbtype, ranges in grouped.items():
        ranges.sort()
        current_start, current_end = ranges[0]
        for start, end in ranges[1:]:
            if start <= current_end:
                if end > current_end:
                    current_end = end
            else:
                merged.append((current_start, current_end, fbtype))
                current_start, current_end = start, end
        merged.append((current_start, current_end, fbtype))
    merged.sort()
    return merged


def render_freebusy(periods: List[FreeBusyPeriod],
                    range_start: datetime.datetime,
                    range_end: datetime.datetime,
                    max_occurrence_size: int,
                    ) -> str:
    cal = vobject.iCalendar()
    vfb = cal.add('vfreebusy')
    vfb.add('dtstamp').value = _to_utc(datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0))
    vfb.add('dtstart').value = _to_utc(range_start)
    vfb.add('dtend').value = _to_utc(range_end)
    n_fb = 0
    n_fb_size = 0
    fb_size = 0
    for start, end, fbtype in _merge_freebusy_periods(periods):
        fb = vfb.add('freebusy')
        fb.value = [(_to_utc(start), _to_utc(end))]
        fb.params['FBTYPE'] = [fbtype]
        n_fb += 1
        if fb_size == 0:
            fb_size = len(fb.serialize())
        n_fb_size += fb_size
        if logger.isEnabledFor(logging.DEBUG):
            logger.trace("fb_size=%d n_fb=%d n_fb_size=%d", fb_size, n_fb, n_fb_size)
        if max_occurrence_size and n_fb_size > max_occurrence_size:
            raise ValueError("REPORT occurrences size {} reached limit of {} bytes after {} occurrencies"
                             .format(n_fb_size, max_occurrence_size, n_fb))
    return cal.serialize()


def _busy_event_uid(collection_path: str, start: datetime.datetime,
                    end: datetime.datetime, fbtype: str) -> str:
    """UUID from the stored collection path, UTC period, and FBTYPE.

    FBTYPE keeps a busy period and a tentative period that share the
    same start and end from colliding.

    """
    key = "%s\n%s\n%s\n%s" % (
        collection_path,
        _to_utc(start).strftime(DT_FORMAT_TIMESTAMP),
        _to_utc(end).strftime(DT_FORMAT_TIMESTAMP),
        fbtype)
    return str(uuid.UUID(utils.sha256_str(key)[:32]))


def render_busy_events(periods: List[FreeBusyPeriod],
                       collection_path: str,
                       max_occurrence_size: int,
                       ) -> str:
    """VCALENDAR with one VEVENT per merged busy period.

    ``FREE`` periods are omitted. Transparent events never reach
    ``periods``. Each UID and DTSTAMP depend only on the emitted period
    so a subscriber does not see a change when a source event is
    retitled or the document is fetched again. vobject fills a missing
    DTSTAMP with the current time.

    """
    n_vevents = 0
    n_vevents_size = 0
    vevent_size_busy = 0
    vevent_size_tentative = 0
    cal = vobject.iCalendar()
    for start, end, fbtype in _merge_freebusy_periods(periods):
        if fbtype == "FREE":
            continue
        start = _to_utc(start).replace(microsecond=0)
        end = _to_utc(end).replace(microsecond=0)
        vevent = cal.add('vevent')
        vevent.add('uid').value = _busy_event_uid(
            collection_path, start, end, fbtype)
        vevent.add('dtstamp').value = start
        vevent.add('dtstart').value = start
        vevent.add('dtend').value = end
        if fbtype == "BUSY-TENTATIVE":
            summary = "Tentative"
        else:
            summary = "Busy"
        vevent.add('summary').value = summary
        vevent.add('transp').value = "OPAQUE"
        vevent.add('class').value = "PUBLIC"
        n_vevents += 1
        if fbtype == "BUSY-TENTATIVE":
            if (vevent_size_tentative == 0):
                vevent_size_tentative = len(vevent.serialize())  # cached, assume equal all the time
            n_vevents_size += vevent_size_tentative
        else:
            if (vevent_size_busy == 0):
                vevent_size_busy = len(vevent.serialize())  # cached, assume equal all the time
            n_vevents_size += vevent_size_busy
        if logger.isEnabledFor(logging.DEBUG):
            logger.trace("vevent_size_tentative=%d vevent_size_busy=%d n_vevents=%d n_vevents_size=%d", vevent_size_tentative, vevent_size_busy, n_vevents, n_vevents_size)
        if max_occurrence_size and n_vevents_size > max_occurrence_size:
            raise ValueError("REPORT occurrences size {} reached limit of {} bytes after {} occurrencies"
                             .format(n_vevents_size, max_occurrence_size, n_vevents))
    return cal.serialize()


def _prop_text(prop: Optional[vobject.base.ContentLine]) -> str:
    if prop is None:
        return ""
    value = prop.value
    if not isinstance(value, str):
        value = str(value)
    return value.strip().upper()


def _fbtype_for_component(component: vobject.base.Component) -> Optional[str]:
    if _prop_text(getattr(component, "transp", None)) not in ("", "OPAQUE"):
        return None
    status = _prop_text(getattr(component, "status", None))
    if status in ("", "CONFIRMED"):
        return "BUSY"
    if status == "CANCELLED":
        return "FREE"
    if status == "TENTATIVE":
        return "BUSY-TENTATIVE"
    return "BUSY"


def freebusy_periods(item: radicale_item.Item,
                     range_start: datetime.datetime,
                     range_end: datetime.datetime,
                     max_occurrence: int) -> List[FreeBusyPeriod]:
    if item.component_name != 'VEVENT':
        return []
    range_start = _to_utc(range_start)
    range_end = _to_utc(range_end)
    holder: List[Optional[vobject.base.Component]] = [None]
    periods: List[FreeBusyPeriod] = []
    examined = 0

    def component_fn(component: vobject.base.Component) -> bool:
        holder[0] = component
        return _fbtype_for_component(component) is not None

    def range_fn(occurrence_start: datetime.datetime,
                 occurrence_end: datetime.datetime,
                 is_recurrence: bool) -> bool:
        nonlocal examined
        if radicale_filter.is_long_before(occurrence_end, range_start):
            return False
        occurrence_start = _to_utc(occurrence_start)
        occurrence_end = _to_utc(occurrence_end)
        if range_end < occurrence_start and not is_recurrence:
            return True
        if not (range_start < occurrence_end and occurrence_start < range_end):
            return False
        examined += 1
        if max_occurrence > 0 and examined >= max_occurrence:
            return True
        component = holder[0]
        if component is None:
            return False
        fbtype = _fbtype_for_component(component)
        if fbtype is None:
            return False
        start = occurrence_start
        end = occurrence_end
        if start < range_start:
            start = range_start
        if end > range_end:
            end = range_end
        if end <= start:
            return False
        periods.append((start, end, fbtype))
        return False

    def infinity_fn(occurrence_start: datetime.datetime) -> bool:
        return False

    radicale_filter.visit_time_ranges(
        item.vobject_item, "VEVENT", range_fn, infinity_fn, component_fn,
        max_occurrences=max_occurrence)
    if max_occurrence > 0 and examined >= max_occurrence:
        raise ValueError("FREEBUSY occurrences limit of {} hit"
                         .format(max_occurrence))
    return periods


def freebusy_collection_text(collection: storage.BaseCollection,
                             range_start: datetime.datetime,
                             range_end: datetime.datetime,
                             max_occurrence: int,
                             max_occurrence_size: int,
                             unlock_storage_fn: Callable[[], None],
                             time_range_element: Optional[ET.Element] = None,
                             output: str = "vfreebusy"
                             ) -> str:
    range_start = _to_utc(range_start)
    range_end = _to_utc(range_end)
    if time_range_element is None:
        time_range_element = ET.Element(
            xmlutils.make_clark("C:time-range"),
            attrib={"start": range_start.strftime(DT_FORMAT_TIMESTAMP),
                    "end": range_end.strftime(DT_FORMAT_TIMESTAMP)})

    # Build a single filter from the free busy query for retrieval
    # TODO: filter for VFREEBUSY in additional to VEVENT but
    # test_filter doesn't support that yet.
    vevent_cf_element = ET.Element(xmlutils.make_clark("C:comp-filter"),
                                   attrib={'name': 'VEVENT'})
    vevent_cf_element.append(time_range_element)
    vcalendar_cf_element = ET.Element(xmlutils.make_clark("C:comp-filter"),
                                      attrib={'name': 'VCALENDAR'})
    vcalendar_cf_element.append(vevent_cf_element)
    filter_element = ET.Element(xmlutils.make_clark("C:filter"))
    filter_element.append(vcalendar_cf_element)
    filters = (filter_element,)

    # First pull from storage
    retrieved_items = list(collection.get_filtered(filters))
    # !!! Don't access storage after this !!!
    unlock_storage_fn()

    periods: List[FreeBusyPeriod] = []
    collection_tag = collection.tag
    while retrieved_items:
        # Second filtering before evaluating occurrences.
        # ``item.vobject_item`` might be accessed during filtering.
        # Don't keep reference to ``item``, because VObject requires a lot of
        # memory.
        item, filter_matched = retrieved_items.pop(0)
        if not filter_matched:
            try:
                if not test_filter(collection_tag, item, filter_element, max_occurrence):
                    continue
            except ValueError as e:
                raise ValueError("Failed to free-busy filter item %r from %r: %s" %
                                 (item.href, collection.path, e)) from e
            except Exception as e:
                raise RuntimeError("Failed to free-busy filter item %r from %r: %s" %
                                   (item.href, collection.path, e)) from e

        periods.extend(freebusy_periods(
            item, range_start, range_end, max_occurrence))
    if output == "vevent":
        return render_busy_events(periods, collection.path, max_occurrence_size)
    if output == "vfreebusy":
        return render_freebusy(periods, range_start, range_end, max_occurrence_size)
    raise ValueError("unsupported free-busy format: %r" % output)


def free_busy_report(base_prefix: str, path: str, xml_request: Optional[ET.Element],
                     collection: storage.BaseCollection, encoding: str,
                     unlock_storage_fn: Callable[[], None],
                     max_occurrence: int,
                     max_occurrence_size: int,
                     ) -> Tuple[int, Union[ET.Element, str]]:
    # NOTE: this function returns both an Element and a string because
    # free-busy reports are an edge-case on the return type according
    # to the spec.

    multistatus = ET.Element(xmlutils.make_clark("D:multistatus"))
    if xml_request is None:
        return client.MULTI_STATUS, multistatus
    root = xml_request
    if (root.tag == xmlutils.make_clark("C:free-busy-query") and
            collection.tag != "VCALENDAR"):
        logger.warning("Invalid REPORT method %r on %r requested",
                       xmlutils.make_human_tag(root.tag), path)
        return client.FORBIDDEN, xmlutils.webdav_error("D:supported-report")

    time_range_element = root.find(xmlutils.make_clark("C:time-range"))
    assert isinstance(time_range_element, ET.Element)
    range_start, range_end = radicale_filter.parse_time_range(time_range_element)
    return (client.OK, freebusy_collection_text(
        collection, range_start, range_end, max_occurrence,
        max_occurrence_size,
        unlock_storage_fn, time_range_element))


def xml_report(base_prefix: str, path: str, xml_request: Optional[ET.Element],
               collection: storage.BaseCollection, encoding: str,
               unlock_storage_fn: Callable[[], None],
               max_occurrence: int = 0,
               max_occurrence_size: int = 0,
               user: str = "", request_info: dict = {},
               share: Union[dict, None] = None) -> Tuple[int, ET.Element]:
    """Read and answer REPORT requests that return XML.

    Read rfc3253-3.6 for info.

    """
    if logger.isEnabledFor(logging.DEBUG):
        logger.trace("REPORT/xml_report: base_prefix=%r path=%r max_occurrence=%d max_occurrence_size=%d", base_prefix, path, max_occurrence, max_occurrence_size)

    share_bday_automap = False
    if share and share['Conversion'] == "bday":
        share_bday_automap = True
    if logger.isEnabledFor(logging.DEBUG):
        logger.trace("REPORT/xml_report(1): share=%r", share)

    multistatus = ET.Element(xmlutils.make_clark("D:multistatus"))
    if xml_request is None:
        return client.MULTI_STATUS, multistatus
    root = xml_request
    if root.tag in (xmlutils.make_clark("D:principal-search-property-set"),
                    xmlutils.make_clark("D:principal-property-search"),
                    xmlutils.make_clark("D:expand-property")):
        # We don't support searching for principals or indirect retrieving of
        # properties, just return an empty result.
        # InfCloud asks for expand-property reports (even if we don't announce
        # support for them) and stops working if an error code is returned.
        logger.warning("Unsupported REPORT method %r on %r requested",
                       xmlutils.make_human_tag(root.tag), path)
        return client.MULTI_STATUS, multistatus
    if ((root.tag == xmlutils.make_clark("C:calendar-multiget") and collection.tag != "VCALENDAR" and not share_bday_automap) or
       (root.tag == xmlutils.make_clark("CR:addressbook-multiget") and collection.tag != "VADDRESSBOOK") or
       (root.tag == xmlutils.make_clark("D:sync-collection") and collection.tag not in ("VADDRESSBOOK", "VCALENDAR"))):
        logger.warning("Invalid REPORT method %r on %r requested",
                       xmlutils.make_human_tag(root.tag), path)
        return client.FORBIDDEN, xmlutils.webdav_error("D:supported-report")

    props: Union[ET.Element, List]
    if root.find(xmlutils.make_clark("D:prop")) is not None:
        props = root.find(xmlutils.make_clark("D:prop"))  # type: ignore[assignment]
    else:
        props = []

    hreferences: Iterable[str]
    if root.tag in (
            xmlutils.make_clark("C:calendar-multiget"),
            xmlutils.make_clark("CR:addressbook-multiget")):
        # Read rfc4791-7.9 for info
        hreferences = set()
        for href_element in root.findall(xmlutils.make_clark("D:href")):
            temp_url_path = urlparse(href_element.text).path
            assert isinstance(temp_url_path, str)
            href_path = pathutils.sanitize_path(unquote(temp_url_path))
            if (href_path + "/").startswith(base_prefix + "/"):
                hreferences.add(href_path[len(base_prefix):])
            else:
                logger.warning("Skipping invalid path %r in REPORT request on "
                               "%r", href_path, path)
    elif root.tag == xmlutils.make_clark("D:sync-collection"):
        old_sync_token_element = root.find(
            xmlutils.make_clark("D:sync-token"))
        old_sync_token = ""
        if old_sync_token_element is not None and old_sync_token_element.text:
            old_sync_token = old_sync_token_element.text.strip()
        logger.debug("Client provided sync token: %r", old_sync_token)
        try:
            sync_token, names = collection.sync(old_sync_token)
        except ValueError as e:
            # Invalid sync token
            remote_useragent_txt = ""
            if request_info["useragent"] != "":
                remote_useragent_txt = " using %r" % request_info["useragent"]
            logger.warning("Client provided invalid sync token for path %r (user %r from %s%s): %s",
                           path, user, request_info["host"], remote_useragent_txt, e, exc_info=True)
            # client.CONFLICT doesn't work with some clients (e.g. InfCloud)
            return (client.FORBIDDEN,
                    xmlutils.webdav_error("D:valid-sync-token"))
        hreferences = (pathutils.unstrip_path(
            posixpath.join(collection.path, n)) for n in names)
        # Append current sync token to response
        sync_token_element = ET.Element(xmlutils.make_clark("D:sync-token"))
        sync_token_element.text = sync_token
        multistatus.append(sync_token_element)
    else:
        hreferences = (path,)
    filters = (
        root.findall(xmlutils.make_clark("C:filter")) +
        root.findall(xmlutils.make_clark("CR:filter")))
    expand = root.find(".//" + xmlutils.make_clark("C:expand"))

    # if we have expand prop we use "filter (except time range) -> expand -> filter (only time range)" approach
    time_range_element = None
    main_filters = []
    for filter_ in filters:
        # extract time-range filter for processing after main filters
        # for expand request
        filter_copy = copy.deepcopy(filter_)

        if expand is not None:
            if logger.isEnabledFor(logging.DEBUG):
                logger.trace("REPORT/xml_report: expand")
            for comp_filter in filter_copy.findall(".//" + xmlutils.make_clark("C:comp-filter")):
                if comp_filter.get("name", "").upper() == "VCALENDAR":
                    continue
                time_range_element = comp_filter.find(xmlutils.make_clark("C:time-range"))
                if time_range_element is not None:
                    comp_filter.remove(time_range_element)

        main_filters.append(filter_copy)

    # Retrieve everything required for finishing the request.
    retrieved_items = list(retrieve_items(
        base_prefix, path, collection, hreferences, main_filters, multistatus, share))
    collection_tag = collection.tag
    # !!! Don't access storage after this !!!
    unlock_storage_fn()
    if share and share['Conversion'] == "bday":
        collection_tag = "VCALENDAR"
        # autoconvert
        retrieved_items_vcf_to_ics = []
        for item, flag in retrieved_items:
            item_ics = item.convert_vcf_to_ics(ShareActions=share['Actions'])
            if item_ics is None:
                continue
            else:
                pass
            item_ics.href = item.href
            retrieved_items_vcf_to_ics.append((item_ics, flag))
        retrieved_items = retrieved_items_vcf_to_ics
        if logger.isEnabledFor(logging.DEBUG):
            logger.trace("REPORT/retrieved_items: %r", retrieved_items)

    if logger.isEnabledFor(logging.DEBUG):
        logger.trace("REPORT/xml_report(2): share=%r", share)

    n_vevents = 0
    n_vevents_size = 0
    while retrieved_items:
        # ``item.vobject_item`` might be accessed during filtering.
        # Don't keep reference to ``item``, because VObject requires a lot of
        # memory.
        item, filters_matched = retrieved_items.pop(0)
        if filters and not filters_matched:
            item_href = item.href
            collection_path = collection.path
            if share:
                # backmap
                collection_path = share['PathOrToken'].removeprefix("/")
                if share['Conversion'] == "bday" and item_href is not None:
                    item_href = item_href.removesuffix(".vcf") + ".ics"
            try:
                if not all(test_filter(collection_tag, item, filter_, max_occurrence)
                           for filter_ in main_filters):
                    continue
            except ValueError as e:
                raise ValueError("Failed to filter item %r from %r: %s" %
                                 (item_href, collection_path, e)) from e
            except Exception as e:
                raise RuntimeError("Failed to filter item %r from %r: %s" %
                                   (item_href, collection_path, e)) from e

        found_props = []
        not_found_props = []

        for prop in props:
            element = ET.Element(prop.tag)
            if prop.tag == xmlutils.make_clark("D:getcontenttype"):
                element.text = xmlutils.get_content_type(item, encoding)
                found_props.append(element)
            elif prop.tag in (
                    xmlutils.make_clark("C:calendar-data"),
                    xmlutils.make_clark("D:getetag"),
                    xmlutils.make_clark("CR:address-data")):
                element.text = item.serialize()

                vevent_size: int = 0
                if (expand is not None) and item.component_name == 'VEVENT':
                    starts = expand.get('start')
                    ends = expand.get('end')

                    if (starts is None) or (ends is None):
                        return client.FORBIDDEN, \
                            xmlutils.webdav_error("C:expand")

                    start = datetime.datetime.strptime(
                        starts, DT_FORMAT_TIMESTAMP
                    ).replace(tzinfo=datetime.timezone.utc)
                    end = datetime.datetime.strptime(
                        ends, DT_FORMAT_TIMESTAMP
                    ).replace(tzinfo=datetime.timezone.utc)

                    time_range_start = None
                    time_range_end = None

                    if time_range_element is not None:
                        time_range_start, time_range_end = radicale_filter.parse_time_range(time_range_element)

                    (expanded_element, n_vev) = _expand(
                        element=element, item=copy.copy(item),
                        start=start, end=end,
                        time_range_start=time_range_start, time_range_end=time_range_end,
                        max_occurrence=max_occurrence,
                    )

                    if n_vev == 0:
                        logger.debug("No VEVENTs found after expansion for %r, skipping", item.href)
                        continue

                    n_vevents += n_vev
                    if prop.tag == xmlutils.make_clark("D:getetag"):
                        # n_vev == 0 already continued above.
                        if logger.isEnabledFor(logging.DEBUG):
                            logger.trace("REPORT/xml_report: getetag/expanded element")
                        element.text = item.etag
                        found_props.append(element)
                        if element.text is not None:
                            vevent_size = len(element.text)
                            n_vevents_size += vevent_size
                    else:
                        if logger.isEnabledFor(logging.DEBUG):
                            logger.trace("REPORT/xml_report: default")
                        found_props.append(expanded_element)
                        if expanded_element.text is not None:
                            vevent_size = len(expanded_element.text)
                            n_vevents_size += vevent_size
                else:
                    if prop.tag == xmlutils.make_clark("D:getetag"):
                        element.text = item.etag
                        found_props.append(element)
                        if element.text is not None:
                            vevent_size = len(element.text)
                            n_vevents_size += vevent_size
                    else:
                        found_props.append(element)
                        # Count the VEVENTs in the text already served (the
                        # cached one) instead of parsing every item with vobject
                        n_vevents += sum(
                            1 for line in (element.text or "").splitlines()
                            if line.upper() == "BEGIN:VEVENT")
                        vevent_size = len(element.text)
                        n_vevents_size += vevent_size
                # Avoid DoS with too many events
                if max_occurrence and n_vevents > max_occurrence:
                    raise ValueError("REPORT occurrences limit of {} hit"
                                     .format(max_occurrence))
                # Avoid DoS with too large response
                if logger.isEnabledFor(logging.DEBUG):
                    logger.trace("vevent_size=%d n_vevents=%d n_vevents_size=%d", vevent_size, n_vevents, n_vevents_size)
                if max_occurrence_size and n_vevents_size > max_occurrence_size:
                    raise ValueError("REPORT occurrences size {} reached limit of {} bytes after {} occurrencies"
                                     .format(n_vevents_size, max_occurrence_size, n_vevents))
            else:
                not_found_props.append(element)

        assert item.href
        uri = pathutils.unstrip_path(
            posixpath.join(collection.path, item.href))

        # A match with no DAV:prop is still a response. The href is the result.
        if found_props or not_found_props or len(props) == 0:
            multistatus.append(xml_item_response(
                base_prefix, uri, found_props=found_props,
                not_found_props=not_found_props, found_item=True, share=share))

    return client.MULTI_STATUS, multistatus


def _expand(
        element: ET.Element,
        item: radicale_item.Item,
        start: datetime.datetime,
        end: datetime.datetime,
        time_range_start: Optional[datetime.datetime] = None,
        time_range_end: Optional[datetime.datetime] = None,
        max_occurrence: int = 0,
        max_occurrence_size: int = 0,
) -> Tuple[ET.Element, int]:
    vevent_component: vobject.base.Component = copy.copy(item.vobject_item)
    logger.debug("Expanding event %s", item.href)
    if logger.isEnabledFor(logging.DEBUG):
        logger.trace("Expand range: %s to %s", start, end)
    if logger.isEnabledFor(logging.DEBUG):
        logger.trace("Time range: %s to %s", time_range_start, time_range_end)

    # Split the vevents included in the component into one that contains the
    # recurrence information and others that contain a recurrence id to
    # override instances.
    base_vevent, vevents_overridden = _split_overridden_vevents(vevent_component)

    dt_format = DT_FORMAT_TIMESTAMP
    all_day_event = False

    if type(base_vevent.dtstart.value) is datetime.date:
        # If an event comes to us with a dtstart specified as a date
        # then in the response we return the date, not datetime
        dt_format = DT_FORMAT_DATE
        all_day_event = True
        # In case of dates, we need to remove timezone information since
        # rruleset.between computes with datetimes without timezone information
        start = start.replace(tzinfo=None)
        end = end.replace(tzinfo=None)
        if time_range_start is not None and time_range_end is not None:
            time_range_start = time_range_start.replace(tzinfo=None)
            time_range_end = time_range_end.replace(tzinfo=None)

    for vevent in vevents_overridden:
        _strip_single_event(vevent, dt_format, all_day_event)

    duration = None
    if hasattr(base_vevent, "dtend"):
        duration = base_vevent.dtend.value - base_vevent.dtstart.value
    elif hasattr(base_vevent, "duration"):
        try:
            duration = base_vevent.duration.value
            if duration.total_seconds() <= 0:
                logger.warning("Invalid DURATION: %s", duration)
                duration = None
        except (AttributeError, TypeError) as e:
            logger.warning("Failed to parse DURATION: %s", e)
            duration = None
    if duration is None:
        # Without an end, an all-day event lasts a day. Any other is found at
        # its start, like in the time-range filter (rfc4791-9.9)
        duration = radicale_filter.DAY if all_day_event else radicale_filter.SECOND

    # Generate EXDATE to remove from expansion range
    exdates_set: set[datetime.datetime] = set()
    if hasattr(base_vevent, 'exdate'):
        exdates = base_vevent.exdate.value
        if not isinstance(exdates, list):
            exdates = [exdates]

        exdates_set = {
            _to_utc(exdate) if isinstance(exdate, datetime.datetime)
            else datetime.datetime.fromordinal(exdate.toordinal()).replace(tzinfo=None)
            for exdate in exdates
        }

        logger.debug("EXDATE values: %s", exdates_set)

    events_for_filtering = vevents_overridden

    rruleset = None
    if hasattr(base_vevent, 'rrule'):
        rruleset = base_vevent.getrruleset()
    else:
        # if event does not have rrule, only include base event
        events_for_filtering = [base_vevent]

    filtered_vevents = []
    if rruleset:
        # This function uses datetimes internally without timezone info for dates
        # and floating events (without timezone). As for the filter, the times of
        # the latter count as UTC
        if not all_day_event and base_vevent.dtstart.value.tzinfo is None:
            start = start.replace(tzinfo=None)
            end = end.replace(tzinfo=None)

        # A vobject rruleset is for the event dtstart.
        # Expanded over a given time range this will not include
        # events which started before the time range but are still
        # ongoing at the start of the range

        # To accomodate this, reduce the start time by the duration of
        # the event. If this introduces an extra reccurence point then
        # that event should be included as it is still ongoing. If no
        # extra point is generated then it was a no-op. An occurrence
        # exactly at the reduced start time ends when the range starts.
        try:
            rstart = start - duration if duration.total_seconds() > 0 else start
        except OverflowError:
            rstart = radicale_filter.DATETIME_MIN.replace(tzinfo=start.tzinfo)
        # rruleset.between() ignores its count argument and builds the
        # whole list first, so stop the iteration at the limit instead
        recurrences: list = []
        # drop those long before the range first: the comparisons after that
        # look up the UTC offset, which is slow for a VTIMEZONE
        occurrences = itertools.takewhile(
            lambda recurrence: recurrence <= end,
            itertools.dropwhile(lambda recurrence: radicale_filter.is_long_before(recurrence, rstart),
                                radicale_filter.scan_limited(rruleset)))
        try:
            # one by one, to keep those found before the work budget runs out
            for recurrence in itertools.islice(
                    (recurrence for recurrence in occurrences
                     if recurrence > rstart or recurrence >= start),
                    max_occurrence or None):
                recurrences.append(recurrence)
        except radicale_filter.RruleScanLimitError:
            logger.warning("Recurrence rules in %r take too much work, stopping their expansion", item.href)
        if max_occurrence and len(recurrences) >= max_occurrence:
            # this shouldn't be > and if it's == then assume a limit
            # was hit and ignore that maybe some would be filtered out
            # by EXDATE etc. This is anti-DoS, not precise limits
            raise ValueError("REPORT occurrences limit of {} hit"
                             .format(max_occurrence))

        _strip_component(vevent_component)
        _strip_single_event(base_vevent, dt_format, all_day_event)

        i_overridden = 0

        for recurrence_dt in recurrences:
            recurrence_utc = recurrence_dt if all_day_event else _to_utc(recurrence_dt)
            logger.debug("Processing recurrence: %s (all_day_event: %s)", recurrence_utc, all_day_event)

            # Apply time-range filter
            if time_range_start is not None and time_range_end is not None:
                dtstart = recurrence_utc
                # keep dtstart's timezone, or the lack of it, if the end is capped
                dtend = radicale_filter.add_capped(dtstart, duration).replace(tzinfo=dtstart.tzinfo)
                # Start includes the time, end does not
                if not (dtstart <= time_range_end and dtend > time_range_start):
                    logger.debug("Recurrence %s filtered out by time-range", recurrence_utc)
                    continue

            # Check exdate
            if recurrence_utc in exdates_set:
                logger.debug("Recurrence %s excluded by EXDATE", recurrence_utc)
                continue

            # Check for overridden instances
            i_overridden, vevent = _find_overridden(
                i_overridden,
                vevents_overridden,
                recurrence_utc,
                dt_format,
                all_day_event,
            )

            if not vevent:
                # Create new instance from recurrence
                vevent = base_vevent.duplicate(base_vevent)

                # For all day events, the system timezone may influence the
                # results, so use recurrence_dt. A floating event stays floating
                recurrence_id = recurrence_dt if recurrence_dt.tzinfo is None else recurrence_utc
                logger.debug("Creating new VEVENT with RECURRENCE-ID: %s", recurrence_id)

                vevent.recurrence_id = ContentLine(
                    name='RECURRENCE-ID',
                    value=recurrence_id, params={}
                )
                _convert_to_utc(vevent, 'recurrence_id', dt_format)
                suffix = ''
                if (dt_format == DT_FORMAT_DATE):
                    suffix = ';VALUE=DATE'
                else:
                    suffix = ''
                vevent.dtstart = ContentLine(
                    name='DTSTART' + suffix,
                    value=_format_datetime(recurrence_id, dt_format), params={}
                )
                # if there is a DTEND, override it. Duration does not need changing
                if hasattr(vevent, "dtend"):
                    vevent.dtend = ContentLine(
                        name='DTEND' + suffix,
                        value=_format_datetime(recurrence_id + duration, dt_format), params={}
                    )

            filtered_vevents.append(vevent)

    # Filter overridden and non-recurring events
    if time_range_start is not None and time_range_end is not None:
        for vevent in events_for_filtering:
            dtstart = vevent.dtstart.value

            # Handle string values for DTSTART/DTEND
            if isinstance(dtstart, str):
                try:
                    dtstart = _parse_datetime(dtstart, dt_format)
                    if all_day_event:
                        dtstart = dtstart.date()
                except ValueError as e:
                    logger.warning("Invalid DTSTART format: %s, error: %s", dtstart, e)
                    continue

            dtend = dtstart
            if isinstance(dtstart, datetime.date):
                dtend = radicale_filter.add_capped(
                    radicale_filter.date_to_datetime(dtstart), duration)

            logger.debug(
                "Filtering VEVENT with DTSTART: %s (type: %s), DTEND: %s (type: %s)",
                dtstart, type(dtstart), dtend, type(dtend))

            # Convert to datetime for comparison
            if all_day_event and isinstance(dtstart, datetime.date) and not isinstance(dtstart, datetime.datetime):
                dtstart = datetime.datetime.fromordinal(dtstart.toordinal()).replace(tzinfo=None)
                dtend = datetime.datetime.fromordinal(dtend.toordinal()).replace(tzinfo=None)
            elif not all_day_event and isinstance(dtstart, datetime.datetime) \
                    and isinstance(dtend, datetime.datetime):
                dtstart = _to_utc(dtstart)
                dtend = _to_utc(dtend)
            else:
                logger.warning("Unexpected DTSTART/DTEND type: dtstart=%s, dtend=%s", type(dtstart), type(dtend))
                continue

            if dtstart < time_range_end and dtend > time_range_start:
                if vevent not in filtered_vevents:  # Avoid duplicates
                    logger.debug("VEVENT passed time-range filter: %s", dtstart)
                    filtered_vevents.append(vevent)
            else:
                logger.debug("VEVENT filtered out: %s", dtstart)

    # Rebuild component

    if not filtered_vevents:
        element.text = ""
        return element, 0
    else:
        vevent_component.vevent_list = filtered_vevents
        logger.debug("lbt: vevent_component %s", vevent_component)

    element.text = vevent_component.serialize()

    return element, len(filtered_vevents)


def _format_datetime(value: datetime.datetime, dt_format: str) -> str:
    """Format ``value``, without the UTC suffix if it is floating."""
    if dt_format == DT_FORMAT_TIMESTAMP and value.tzinfo is None:
        dt_format = DT_FORMAT_FLOATING
    return value.strftime(dt_format)


def _parse_datetime(value: str, dt_format: str) -> datetime.datetime:
    """Parse the text returned by ``_format_datetime``."""
    if dt_format == DT_FORMAT_TIMESTAMP and not value.endswith("Z"):
        dt_format = DT_FORMAT_FLOATING
    return datetime.datetime.strptime(value, dt_format)


def _convert_timezone(
    vevent: vobject.icalendar.RecurringComponent,
    name_prop: str,
    name_content_line: str,
    all_day_event: bool = False
):
    prop = getattr(vevent, name_prop, None)
    if prop:
        if type(prop.value) is datetime.date:
            date_time = datetime.datetime.fromordinal(
                prop.value.toordinal()
            )
            if not all_day_event:
                date_time = date_time.replace(tzinfo=datetime.timezone.utc)
        elif prop.value.tzinfo is None:
            date_time = prop.value
        else:
            date_time = prop.value.astimezone(datetime.timezone.utc)

        setattr(vevent, name_prop, ContentLine(name=name_content_line, value=date_time, params=[]))


def _convert_to_utc(vevent: vobject.icalendar.RecurringComponent,
                    name_prop: str,
                    dt_format: str):
    prop = getattr(vevent, name_prop, None)
    if prop:
        setattr(vevent, name_prop, ContentLine(name=prop.name, value=_format_datetime(prop.value, dt_format), params=[]))


def _strip_single_event(
    vevent: vobject.icalendar.RecurringComponent,
    dt_format: str,
    all_day_event: bool = False,
) -> None:
    _convert_timezone(vevent, 'dtstart', 'DTSTART', all_day_event)
    _convert_timezone(vevent, 'dtend', 'DTEND', all_day_event)
    _convert_timezone(vevent, 'recurrence_id', 'RECURRENCE-ID', all_day_event)

    # There is something strange behaviour during serialization native datetime, so converting manually
    _convert_to_utc(vevent, 'dtstart', dt_format)
    _convert_to_utc(vevent, 'dtend', dt_format)
    _convert_to_utc(vevent, 'recurrence_id', dt_format)

    # Remove every recurrence-defining property independently: a single
    # try/except around the sequential delattr() calls stopped at the first
    # property that was absent, leaving the following ones (e.g. RDATE) on the
    # expanded single-occurrence instance.
    for prop in ('rrule', 'exdate', 'exrule', 'rdate'):
        try:
            delattr(vevent, prop)
        except AttributeError:
            pass


def _strip_component(vevent: vobject.base.Component) -> None:
    timezones_to_remove = []
    for component in vevent.components():
        if component.name == 'VTIMEZONE':
            timezones_to_remove.append(component)

    for timezone in timezones_to_remove:
        vevent.remove(timezone)


def _split_overridden_vevents(
        component: vobject.base.Component,
) -> Tuple[
    vobject.icalendar.RecurringComponent,
    List[vobject.icalendar.RecurringComponent]
]:
    vevent_recurrence = None
    vevents_overridden = []

    for vevent in component.vevent_list:
        if hasattr(vevent, 'recurrence_id'):
            vevents_overridden += [vevent]
        elif vevent_recurrence:
            raise ValueError(
                f"component with UID {vevent.uid} "
                f"has more than one vevent with recurrence information"
            )
        else:
            vevent_recurrence = vevent

    if vevent_recurrence:
        # RFC 5545 3.8.4.4: RECURRENCE-ID MUST have the same value type as DTSTART
        # in the recurring component.
        base_dtstart = vevent_recurrence.dtstart.value
        expected_type = datetime.date
        if isinstance(base_dtstart, datetime.datetime):
            expected_type = datetime.datetime

        for ov in vevents_overridden:
            rid = ov.recurrence_id.value
            if not isinstance(rid, expected_type):
                raise ValueError(
                    f"component with UID {vevent_recurrence.uid} has "
                    f"incompatible RECURRENCE-ID value type: base DTSTART is "
                    f"{type(base_dtstart).__name__}, but override RECURRENCE-ID is "
                    f"{type(rid).__name__} ({ov.recurrence_id.value!r})"
                )

        return (
            vevent_recurrence, sorted(
                vevents_overridden,
                key=lambda vevent: vevent.recurrence_id.value
            )
        )
    else:
        raise ValueError(
            f"component with UID {vevent.uid} "
            f"does not have a vevent without a recurrence_id"
        )


def _find_overridden(
        start: int,
        vevents: List[vobject.icalendar.RecurringComponent],
        dt: datetime.datetime,
        dt_format: str,
        all_day_event: bool,
) -> Tuple[int, Optional[vobject.icalendar.RecurringComponent]]:
    for i in range(start, len(vevents)):
        dt_event = _parse_datetime(vevents[i].recurrence_id.value, dt_format)
        if not all_day_event:
            dt_event = dt_event.replace(tzinfo=datetime.timezone.utc)
        if dt_event == dt:
            return (i + 1, vevents[i])
    return (start, None)


def xml_item_response(base_prefix: str, href: str,
                      found_props: Sequence[ET.Element] = (),
                      not_found_props: Sequence[ET.Element] = (),
                      found_item: bool = True, share: Union[dict, None] = None) -> ET.Element:

    response = ET.Element(xmlutils.make_clark("D:response"))

    if logger.isEnabledFor(logging.DEBUG):
        logger.trace("REPORT/xml_item_response: found=%s share=%r", found_item, share)

    share_bday_automap = False
    if share and share['Conversion'] == "bday":
        share_bday_automap = True

    href_element = ET.Element(xmlutils.make_clark("D:href"))
    href_element.text = xmlutils.make_href(base_prefix, href)
    if logger.isEnabledFor(logging.DEBUG):
        logger.trace("REPORT/xml_report: href=%r base_prefix=%r", href_element.text, base_prefix)
    if share:
        # backmap; quote so the encoded href and raw share path compare
        mapped = quote(share['PathMapped'])
        token = quote(str(share['PathOrToken']))
        if href_element.text.startswith(base_prefix + mapped):
            href_element.text = base_prefix + token + href_element.text.removeprefix(base_prefix + mapped)
        if share_bday_automap and href_element.text.endswith(".vcf"):
            href_element.text = href_element.text.removesuffix(".vcf") + ".ics"
        if logger.isEnabledFor(logging.DEBUG):
            logger.trace("REPORT/xml_report: href=%r (backmapped)", href_element.text)
    response.append(href_element)

    if found_item:
        for code, props in ((200, found_props), (404, not_found_props)):
            if props:
                propstat = ET.Element(xmlutils.make_clark("D:propstat"))
                status = ET.Element(xmlutils.make_clark("D:status"))
                status.text = xmlutils.make_response(code)
                prop_element = ET.Element(xmlutils.make_clark("D:prop"))
                for prop in props:
                    prop_element.append(prop)
                propstat.append(prop_element)
                propstat.append(status)
                response.append(propstat)
    else:
        status = ET.Element(xmlutils.make_clark("D:status"))
        status.text = xmlutils.make_response(404)
        response.append(status)

    return response


def retrieve_items(
        base_prefix: str, path: str, collection: storage.BaseCollection,
        hreferences: Iterable[str], filters: Sequence[ET.Element],
        multistatus: ET.Element, share: Union[dict, None]) -> Iterator[Tuple[radicale_item.Item, bool]]:
    """Retrieves all items that are referenced in ``hreferences`` from
       ``collection`` and adds 404 responses for missing and invalid items
       to ``multistatus``."""
    collection_requested = False

    def get_names(share: Union[dict, None]) -> Iterator[str]:
        """Extracts all names from references in ``hreferences`` and adds
           404 responses for invalid references to ``multistatus``.
           If the whole collections is referenced ``collection_requested``
           gets set to ``True``."""
        nonlocal collection_requested
        for hreference in hreferences:
            if logger.isEnabledFor(logging.DEBUG):
                logger.trace("REPORT/xml_report: hreference=%r", hreference)
            if share:
                # map back to owner
                if hreference.startswith(share['PathOrToken']):
                    hreference = str(share['PathMapped']) + hreference.removeprefix(share['PathOrToken'])
                if share['Conversion'] == "bday":
                    if hreference.endswith(".ics"):
                        hreference = hreference.removesuffix(".ics") + ".vcf"
                if logger.isEnabledFor(logging.DEBUG):
                    logger.trace("REPORT/xml_report: hreference=%r (backmapped)", hreference)
            try:
                name = pathutils.name_from_path(hreference, collection)
            except ValueError as e:
                logger.warning("Skipping invalid path %r in REPORT request on "
                               "%r: %s", hreference, path, e)
                response = xml_item_response(base_prefix, hreference,
                                             found_item=False, share=share)
                multistatus.append(response)
                continue
            if name:
                # Reference is an item
                yield name
            else:
                # Reference is a collection
                collection_requested = True

    for name, item in collection.get_multi(get_names(share)):
        if not item:
            uri = pathutils.unstrip_path(posixpath.join(collection.path, name))
            response = xml_item_response(base_prefix, uri, found_item=False, share=share)
            multistatus.append(response)
        else:
            yield item, False
    if collection_requested:
        if logger.isEnabledFor(logging.DEBUG):
            logger.trace("REPORT/retrieve_items: get_filtered")
        yield from collection.get_filtered(filters)


def test_filter(collection_tag: str, item: radicale_item.Item,
                filter_: ET.Element, max_occurrence: int = 0) -> bool:
    """Match an item against a filter."""
    if (collection_tag == "VCALENDAR" and
            filter_.tag != xmlutils.make_clark("C:%s" % filter_)):
        if len(filter_) == 0:
            return True
        if len(filter_) > 1:
            raise ValueError("Filter with %d children" % len(filter_))
        if filter_[0].tag != xmlutils.make_clark("C:comp-filter"):
            raise ValueError("Unexpected %r in filter" % filter_[0].tag)
        return radicale_filter.comp_match(item, filter_[0],
                                          max_occurrences=max_occurrence)
    if (collection_tag == "VADDRESSBOOK" and
            filter_.tag != xmlutils.make_clark("CR:%s" % filter_)):
        for child in filter_:
            if child.tag != xmlutils.make_clark("CR:prop-filter"):
                raise ValueError("Unexpected %r in filter" % child.tag)
        test = filter_.get("test", "anyof")
        if test == "anyof":
            return any(radicale_filter.prop_match(item.vobject_item, f, "CR")
                       for f in filter_)
        if test == "allof":
            return all(radicale_filter.prop_match(item.vobject_item, f, "CR")
                       for f in filter_)
        raise ValueError("Unsupported filter test: %r" % test)
    raise ValueError("Unsupported filter %r for %r" %
                     (filter_.tag, collection_tag))


class ApplicationPartReport(ApplicationBase):

    def do_REPORT(self, environ: types.WSGIEnviron, base_prefix: str,
                  path: str, user: str, user_groups: set[str], request_info: dict) -> types.WSGIResponse:
        """Manage REPORT request."""
        permissions_filter = None
        share = None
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
                        logger.trace("REPORT/shares: skip overlap mapping: path=%r", path)
        access = Access(self._rights, user, user_groups, path, permissions_filter)
        read_allowed = access.check("r")
        if not read_allowed and not access.allows_freebusy():
            return httputils.NOT_ALLOWED
        try:
            xml_content = self._read_xml_request_body(environ, request_info)
        except RuntimeError as e:
            logger.warning("Bad REPORT request on %r: %s", path, e,
                           exc_info=True)
            return httputils.BAD_REQUEST
        except socket.timeout:
            logger.debug("Client timed out", exc_info=True)
            return httputils.REQUEST_TIMEOUT
        with contextlib.ExitStack() as lock_stack:
            lock_stack.enter_context(self._storage.acquire_lock("r", user))
            item = next(iter(self._storage.discover(path)), None)
            if not item:
                return httputils.NOT_FOUND
            if isinstance(item, storage.BaseCollection):
                collection = item
            else:
                assert item.collection is not None
                collection = item.collection

            if xml_content is not None and \
               xml_content.tag == xmlutils.make_clark("C:free-busy-query"):
                if (isinstance(item, storage.BaseCollection) and
                        item.tag == "VCALENDAR"):
                    if not access.allows_freebusy(item):
                        return httputils.NOT_ALLOWED
                elif not read_allowed:
                    return httputils.NOT_ALLOWED
                if not isinstance(item, storage.BaseCollection):
                    logger.warning(
                        "Invalid free-busy-query REPORT on non-collection %r", path)
                    status = client.FORBIDDEN
                    xml_answer = xmlutils.webdav_error("D:supported-report")
                    headers = {"Content-Type": "text/xml; charset=%s" % self._encoding}
                    request_info["status"] = status
                    return (status, headers, self._xml_response(xml_answer, request_info),
                            xmlutils.pretty_xml(xml_content))
                max_occurrence = self.configuration.get("reporting", "max_freebusy_occurrence")
                max_occurrence_size = self.configuration.get("reporting", "max_freebusy_occurrence_size")
                try:
                    status, body = free_busy_report(
                        base_prefix, path, xml_content, collection, self._encoding,
                        lock_stack.close, max_occurrence, max_occurrence_size)
                except ValueError as e:
                    logger.warning(
                        "Bad REPORT request on %r: %s", path, e, exc_info=True)
                    return httputils.BAD_REQUEST
                if not isinstance(body, str):
                    headers = {"Content-Type": "text/xml; charset=%s" % self._encoding}
                    request_info["status"] = status
                    return (status, headers, self._xml_response(body, request_info),
                            xmlutils.pretty_xml(xml_content))
                headers = {"Content-Type": "text/calendar; charset=%s" % self._encoding}
                return status, headers, body, xmlutils.pretty_xml(xml_content)
            else:
                if not read_allowed or not access.check("r", item):
                    return httputils.NOT_ALLOWED
                max_occurrence = self.configuration.get("reporting", "max_expand_occurrence")
                max_occurrence_size = self.configuration.get("reporting", "max_expand_occurrence_size")
                try:
                    status, xml_answer = xml_report(
                        base_prefix, path, xml_content, collection, self._encoding,
                        lock_stack.close, max_occurrence, max_occurrence_size, user, request_info, share=share)
                except ValueError as e:
                    logger.warning(
                        "Bad REPORT request on %r: %s", path, e, exc_info=True)
                    return httputils.BAD_REQUEST
                headers = {"Content-Type": "text/xml; charset=%s" % self._encoding}
                request_info["status"] = status
                return status, headers, self._xml_response(xml_answer, request_info), xmlutils.pretty_xml(xml_content)
