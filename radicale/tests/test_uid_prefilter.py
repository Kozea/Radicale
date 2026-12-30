# This file is part of Radicale - CalDAV and CardDAV server
# Copyright © 2026 Christoph Haas <email@christoph-haas.de>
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

"""A look-up by UID is answered from the cached UID, not from every item.

Passing every item of a collection on to the caller's own filter test makes
it parse each of them, which is what makes a query for one UID cost as much
as the whole collection.  These tests pin that only the items the filters
could match are passed on, and that the filters are never read more
generously than they are written.
"""

import xml.etree.ElementTree as ET

from radicale import config
from radicale import item as radicale_item
from radicale import storage, xmlutils


def _storage(folder):
    configuration = config.load()
    configuration.update({
        "storage": {
            "filesystem_folder": str(folder),
            "filesystem_fsync": False,
        },
    }, "test", privileged=True)
    return storage.load(configuration)


def _event(uid, summary="Event"):
    text = (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n"
        "BEGIN:VEVENT\r\nUID:%s\r\nSUMMARY:%s\r\n"
        "DTSTART:20130901T160000Z\r\nDTEND:20130901T170000Z\r\n"
        "END:VEVENT\r\nEND:VCALENDAR\r\n" % (uid, summary))
    return radicale_item.Item(collection_path="", text=text)


def _calendar(storage_, uids):
    with storage_.acquire_lock("w"):
        return storage_.create_collection(
            "/user/cal/", items=[_event(uid) for uid in uids],
            props={"tag": "VCALENDAR"})[0]


def _element(tag, **attributes):
    return ET.Element(xmlutils.make_clark(tag), attributes)


def _uid_filter(text, **attributes):
    """A filter like the one a client sends to look an object up by UID."""
    filter_ = _element("C:filter")
    calendar = _element("C:comp-filter", name="VCALENDAR")
    events = _element("C:comp-filter", name="VEVENT")
    prop = _element("C:prop-filter", name="UID")
    match = _element("C:text-match", **attributes)
    match.text = text
    prop.append(match)
    events.append(prop)
    calendar.append(events)
    filter_.append(calendar)
    return filter_


def _uids_of(collection, filters):
    with collection._storage.acquire_lock("r"):
        return [item.uid for item, _matched in collection.get_filtered(filters)]


def test_a_uid_filter_passes_on_only_the_item_it_looks_for(tmp_path):
    """Every other item would be parsed by the caller for nothing."""
    storage_ = _storage(tmp_path)
    collection = _calendar(storage_, ["event%d" % i for i in range(20)])
    assert _uids_of(collection, (_uid_filter("event7"),)) == ["event7"]


def test_a_uid_filter_reads_the_text_as_a_substring(tmp_path):
    """The text-match asks for a substring, so a substring is what is kept.

    Matching on equality here would drop the item a filter had in mind.
    """
    storage_ = _storage(tmp_path)
    collection = _calendar(storage_, ["event0", "event1", "event10", "other"])
    assert sorted(_uids_of(
        collection, (_uid_filter("event1"),))) == ["event1", "event10"]


def test_a_uid_filter_that_finds_nothing_passes_nothing_on(tmp_path):
    storage_ = _storage(tmp_path)
    collection = _calendar(storage_, ["event%d" % i for i in range(20)])
    assert _uids_of(collection, (_uid_filter("nothing-like-this"),)) == []


def test_a_negated_uid_filter_is_left_alone(tmp_path):
    """A negated text-match matches what the prefilter would drop."""
    storage_ = _storage(tmp_path)
    collection = _calendar(storage_, ["event%d" % i for i in range(20)])
    assert len(_uids_of(
        collection, (_uid_filter("event7", **{"negate-condition": "yes"}),))) == 20


def test_a_second_match_in_the_same_filter_is_left_alone(tmp_path):
    """Two text-matches have to hold together; only one is known here."""
    storage_ = _storage(tmp_path)
    collection = _calendar(storage_, ["event%d" % i for i in range(20)])
    filter_ = _uid_filter("event7")
    prop = filter_[0][0][0]
    second = _element("C:text-match")
    second.text = "event"
    prop.append(second)
    assert len(_uids_of(collection, (filter_,))) == 20


def test_a_filter_on_another_property_is_left_alone(tmp_path):
    storage_ = _storage(tmp_path)
    collection = _calendar(storage_, ["event%d" % i for i in range(20)])
    filter_ = _uid_filter("anything")
    filter_[0][0][0].set("name", "SUMMARY")
    assert len(_uids_of(collection, (filter_,))) == 20


def test_a_uid_filter_that_asks_for_no_uid_is_left_alone(tmp_path):
    """An ``is-not-defined`` matches what a look-up would drop."""
    storage_ = _storage(tmp_path)
    collection = _calendar(storage_, ["event%d" % i for i in range(4)])
    filter_ = _uid_filter("event1")
    prop = filter_[0][0][0]
    prop.remove(prop[0])
    prop.append(_element("C:is-not-defined"))
    assert len(_uids_of(collection, (filter_,))) == 4
