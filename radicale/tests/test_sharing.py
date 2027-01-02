# This file is part of Radicale - CalDAV and CardDAV server
# Copyright © 2026-2026 Peter Bieringer <pb@bieringer.de>
# Copyright © 2026-2026 Max Berger <max@berger.name>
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
Radicale tests related to sharing.

"""

import csv
import datetime
import json
import logging
import os
import pickle
import re
import shutil
import sys
import tempfile
import urllib
from time import sleep
from typing import Dict, Tuple, Union, cast

import pytest
import vobject

import radicale.tests.custom.storage_simple_sync
from radicale import pathutils, sharing, storage, xmlutils
from radicale.item import Item
from radicale.tests import BaseTest
from radicale.tests.helpers import (busy_event_uid, compare_dict,
                                    find_hook_json_in_list, get_file_content)


def _supported_report_name(supported):
    report = supported.find(xmlutils.make_clark("D:report"))
    assert report is not None
    return xmlutils.make_human_tag(list(report)[0].tag)


class TestSharingApiSanity(BaseTest):
    """Tests with sharing."""

    htpasswd_file_path: str

    # Setup
    def setup_method(self) -> None:
        BaseTest.setup_method(self)
        self.htpasswd_file_path = os.path.join(self.colpath, ".htpasswd")
        self.htgroup_file_path = os.path.join(self.colpath, ".htgroup")
        encoding: str = self.configuration.get("encoding", "stock")
        htpasswd = ["owner:ownerpw", "user:userpw",
                    "owner1:owner1pw", "user1:user1pw",
                    "owner@domain.example:owner@pw", "user@domain.example:user@pw",
                    "owner.surename@domain.example:owner@pw", "user.surename@domain.example:user@pw",
                    "owner-surename@domain.example:owner@pw", "user-surename@domain.example:user@pw",
                    "owner_surename@domain.example:owner@pw", "user_surename@domain.example:user@pw",
                    "user1@domain.example:user1@pw", "user2@domain.example:user2@pw",
                    "user3:user3pw", "user4:user4",
                    "user1@domain.tld:user1@pw", "user2@domain.tld:user2@pw",
                    "us😀er:user😀pw",
                    "owner2:owner2pw", "user2:user2pw"]
        htgroup = ["group1:user1",
                   "group2:user2",
                   "group3:user3",
                   "group4:user4",
                   "group12:user1 user2",
                   "group13:user1 user3",
                   "group23:user2 user3",
                   "group101:user1@domain.example",
                   "group102:user2@domain.example",
                   "group112:user1@domain.example user2@domain.example",
                   ]
        htpasswd_content = "\n".join(htpasswd)
        htgroup_content = "\n".join(htgroup)
        with open(self.htpasswd_file_path, "w", encoding=encoding) as f:
            f.write(htpasswd_content)
        with open(self.htgroup_file_path, "w", encoding=encoding) as f:
            f.write(htgroup_content)

    # Helper functions
    def _sharing_api(self, sharing_type: str, action: str, check: int, login: Union[str, None], data: str, content_type: str, accept: Union[str, None], x_forwarded_for: Union[str, None] = None) -> Tuple[int, Dict[str, str], str]:
        path_base = "/.sharing/v1/" + sharing_type + "/"
        _, headers, answer = self.request("POST", path_base + action, check=check, login=login, data=data, content_type=content_type, accept=accept, x_forwarded_for=x_forwarded_for)
        logging.info("received answer:\n%s", "\n".join(answer.splitlines()))
        return _, headers, answer

    def _sharing_api_json(self, sharing_type: str, action: str, check: int, login: Union[str, None], json_dict: dict, accept: Union[str, None] = None, x_forwarded_for: Union[str, None] = None) -> Tuple[int, Dict[str, str], str]:
        data = json.dumps(json_dict)
        content_type = "application/json"
        if accept is None:
            accept = "application/json"
        _, headers, answer = self._sharing_api(sharing_type, action, check, login, data, content_type, accept, x_forwarded_for=x_forwarded_for)
        return _, headers, answer

    # Test functions
    def test_sharing_api_base_none(self) -> None:
        """test 'none' sharing database type"""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "none",
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"}
                        })

        path_base = "/owner/calendar.ics/"
        event = get_file_content("event1.ics")
        path = path_base + "/event1.ics"
        path_token = "/.token/v1/01234567890123456789012345678901234567890123"

        logging.info("\n*** prepare")
        self.mkcalendar(path_base, login="owner:ownerpw")
        self.put(path, event, login="owner:ownerpw")
        self.get(path, login="user:userpw", check=403)
        self.get(path_token, login="user:userpw", check=403)

    def test_sharing_api_base_csv_custom(self) -> None:
        self.database_path = os.path.join(self.colpath, "collection-db/test.csv")
        self.configure({"sharing": {
                                    "type": "csv",
                                    "database_path": self.database_path,
                                    "collection_by_map": "True",
                                    "collection_by_token": "False"}
                        })

    def test_sharing_api_base_no_auth_basic(self) -> None:
        """POST request at '/.sharing' without authentication."""
        # disabled
        for path in ["/.sharing", "/.sharing/"]:
            _, headers, _ = self.request("POST", path, check=404)

        path = "/.sharing/"

        # no database is active
        logging.info("\n*** check API hook base: map=True token=False")
        self.configure({"sharing": {
                                    "collection_by_map": "True",
                                    "collection_by_token": "False"}
                        })
        _, headers, _ = self.request("POST", path, check=404)

        logging.info("\n*** check API hook base: map=False token=True")
        self.configure({"sharing": {
                                    "collection_by_map": "False",
                                    "collection_by_token": "True"}
                        })
        _, headers, _ = self.request("POST", path, check=404)

        logging.info("\n*** check API hook base: map=True token=True")
        self.configure({"sharing": {
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"}
                        })
        _, headers, _ = self.request("POST", path, check=404)

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            # no database is active
            logging.info("\n*** check API hook base: map=True token=False")
            self.configure({"sharing": {
                                        "collection_by_map": "True",
                                        "collection_by_token": "False"}
                            })
            _, headers, _ = self.request("POST", path, check=401)

            logging.info("\n*** check API hook base: map=False token=True")
            self.configure({"sharing": {
                                        "collection_by_map": "False",
                                        "collection_by_token": "True"}
                            })
            _, headers, _ = self.request("POST", path, check=401)

            logging.info("\n*** check API hook base: map=True token=True")
            self.configure({"sharing": {
                                        "collection_by_map": "True",
                                        "collection_by_token": "True"}
                            })
            _, headers, _ = self.request("POST", path, check=401)

    def test_sharing_api_base_no_auth_delay(self) -> None:
        delay = .3
        delay_min = delay * 0.9  # no random jitter during test
        delay_max = delay + 0.2  # no random jitter during test
        if sys.platform == "darwin" or sys.platform == "win32":  # no reliable sleep times
            delay_max = delay_max * 2

        for path in ["/.sharing", "/.sharing/"]:
            time_begin = datetime.datetime.now()
            _, headers, _ = self.request("POST", path, check=404)
            time_end = datetime.datetime.now()
            time_delta = (time_end - time_begin).total_seconds()
            assert time_delta < delay_min  # 404 should have no delay

        path = "/.sharing/"

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            # no database is active
            logging.info("\n*** check API hook base: map=True token=False (incl. delay)")
            self.configure({"sharing": {
                                        "collection_by_map": "True",
                                        "collection_by_token": "False"},
                            "auth": {"delay": delay}})
            time_begin = datetime.datetime.now()
            _, headers, _ = self.request("POST", path, check=401)
            time_end = datetime.datetime.now()
            time_delta = (time_end - time_begin).total_seconds()
            assert time_delta > delay_min
            assert time_delta < delay_max

    def test_sharing_api_base_with_auth(self) -> None:
        """POST request at '/.sharing' with authentication."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            for path in ["/.sharing/", "/.sharing/v9/"]:
                logging.info("\n*** check invalid API URI: %r", path)
                _, headers, _ = self.request("POST", path, check=404, login="owner:ownerpw")

            # path with valid API but no hook
            for path in ["/.sharing/v1/"]:
                logging.info("\n*** check valid API URI without hook: %r", path)
                _, headers, _ = self.request("POST", path, check=404, login="owner:ownerpw")

            # path with valid API and hook but not enabled "map"
            self.configure({"sharing": {
                                        "collection_by_map": "False",
                                        "collection_by_token": "True"}
                            })
            sharetype = "map"
            for action in sharing.API_HOOKS_V1:
                path = "/.sharing/v1/" + sharetype + "/" + action
                logging.info("\n*** check valid API URI hook (but not enabled): %r", path)
                _, headers, _ = self.request("POST", path, check=404, login="owner:ownerpw")

            # path with valid API and hook but not enabled "token"
            self.configure({"sharing": {
                                        "collection_by_map": "True",
                                        "collection_by_token": "False",
                                        "permit_create_map": "False",
                                        "permit_create_token": "False"}
                            })
            sharetype = "token"
            for action in sharing.API_HOOKS_V1:
                path = "/.sharing/v1/" + sharetype + "/" + action
                logging.info("\n*** check valid API URI hook (but not enabled): %r", path)
                _, headers, _ = self.request("POST", path, check=404, login="owner:ownerpw")

            # check info hook
            logging.info("\n*** check API hook: info/all (text)")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("all", "info", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")
            assert "Status='success'" in answer
            assert "PermittedCreateCollectionByMap=False" in answer
            assert "PermittedCreateCollectionByToken=False" in answer
            assert "FeatureEnabledCollectionByMap=True" in answer
            assert "FeatureEnabledCollectionByToken=False" in answer

            logging.info("\n*** check API hook: info/all (json)")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("all", "info", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['FeatureEnabledCollectionByMap'] is True, f'FeatureEnabledCollectionByMap {db_type}'
            assert answer_dict['FeatureEnabledCollectionByToken'] is False, f'FeatureEnabledCollectionByToken {db_type}'
            assert answer_dict['PermittedCreateCollectionByMap'] is False, f'PermittedCreateCollectionByMap {db_type}'
            assert answer_dict['PermittedCreateCollectionByToken'] is False, f'PermittedCreateCollectionByToken {db_type}'

            logging.info("\n*** check API hook: info/map")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "info", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['FeatureEnabledCollectionByMap'] is True
            assert 'FeatureEnabledCollectionByToken' not in answer_dict
            assert 'PermittedCreateCollectionByToken' not in answer_dict

            logging.info("\n*** check API hook: info/token -> 404 (not enabled)")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("token", "info", check=404, login="owner:ownerpw", json_dict=json_dict)

            # path with valid API and hook and all enabled
            self.configure({"sharing": {
                                        "collection_by_map": "True",
                                        "collection_by_token": "True"}
                            })
            for sharetype in sharing.SHARE_TYPES:
                path = "/.sharing/v1/" + sharetype + "/" + action
                # invalid API
                logging.info("\n*** check hook -> 404 (invalid)")
                _, headers, _ = self.request("POST", path + "NA", check=404, login="owner:ownerpw")
                #  valid API
                logging.info("\n*** check hook -> 400 (valid but no data)")
                _, headers, _ = self.request("POST", path, check=400, login="owner:ownerpw")

            logging.info("\n*** check API hook: info/token -> 200")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("token", "info", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['FeatureEnabledCollectionByToken'] is True
            assert 'FeatureEnabledCollectionByMap' not in answer_dict
            assert 'PermittedCreateCollectionByMap' not in answer_dict

            # When turning on permission to create
            self.configure({"sharing": {
                                        "collection_by_map": "True",
                                        "collection_by_token": "True",
                                        "permit_create_map": "True",
                                        "permit_properties_overlay": "True",
                                        "permit_create_token": "True"}
                            })
            logging.info("\n*** check API hook: info/all")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("all", "info", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['FeatureEnabledCollectionByMap'] is True, f'FeatureEnabledCollectionByMap {db_type}'
            assert answer_dict['FeatureEnabledCollectionByToken'] is True, f'FeatureEnabledCollectionByToken {db_type}'
            assert answer_dict['PermittedCreateCollectionByMap'] is True, f'PermittedCreateCollectionByMap {db_type}'
            assert answer_dict['PermittedCreateCollectionByToken'] is True, f'PermittedCreateCollectionByToken {db_type}'
            assert answer_dict['SupportedConversions'] == list(sharing.CONVERSIONS_WHITELIST)
            assert answer_dict['PermittedPropertiesOverlay'] is True
            assert answer_dict['SupportedPropertiesOverlay'] == list(sharing.OVERLAY_PROPERTIES_WHITELIST_VCF) + list(sharing.OVERLAY_PROPERTIES_WHITELIST_ICS)
            assert answer_dict['SupportedActions'] == sharing.ACTIONS_WHITELIST_INFO

            logging.info("\n*** check API hook: info/all (2)")
            self.configure({"sharing": {"permit_properties_overlay": "False"}})
            json_dict = {}
            _, headers, answer = self._sharing_api_json("all", "info", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['PermittedPropertiesOverlay'] is False

    def test_sharing_api_list_with_auth(self) -> None:
        """POST/list with authentication."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "true",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        self.mkcalendar("/owner/collectionL1/", login="owner:ownerpw")
        self.mkcalendar("/owner/collectionL2/", login="owner:ownerpw")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            action = "list"
            for sharing_type in sharing.SHARE_TYPES:
                logging.info("\n*** list (without json) -> should fail")
                path = "/.sharing/v1/" + sharing_type + "/" + action
                _, headers, _ = self.request("POST", path, check=400, login="owner:ownerpw")

                logging.info("\n*** list (json->csv)")
                json_dict = {}
                _, headers, answer = self._sharing_api_json(sharing_type, "list", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/csv")
                assert "Status='not-found'" not in answer
                assert "Lines=0" not in answer

                logging.info("\n*** list (json->text)")
                json_dict = {}
                _, headers, answer = self._sharing_api_json(sharing_type, "list", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")
                assert "Status='not-found'" in answer
                assert "Lines=0" in answer

                logging.info("\n*** list (json->json)")
                json_dict = {}
                _, headers, answer = self._sharing_api_json(sharing_type, "list", check=200, login="owner:ownerpw", json_dict=json_dict)
                answer_dict = json.loads(answer)
                assert answer_dict['Status'] == "not-found"
                assert answer_dict['Lines'] == 0

            logging.info("\n*** create a token -> 200")
            json_dict = {}
            json_dict['PathMapped'] = "/owner/collectionL1/"
            _, headers, answer = self._sharing_api_json("token", "create", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")
            assert "Status='success'" in answer
            assert "PathOrToken='" in answer
            # extract token
            match = re.search("PathOrToken='(.+)'", answer)
            if match:
                token = match.group(1)
                logging.info("received token %r", token)
            else:
                assert False

            logging.info("\n*** create a map -> 200")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = "/owner/collectionL2/"
            json_dict['PathOrToken'] = "/user/collectionL2-shared-by-owner/"
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** list/all (json->csv)")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("all", "list", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/csv")
            assert "Status=" not in answer
            assert "Line=" not in answer
            assert "ShareType" in answer
            assert "token" in answer
            assert "map" in answer

            logging.info("\n*** list/all (json->text)")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("all", "list", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")
            assert "Status='success'" in answer
            assert "Lines=2" in answer
            assert "Fields=" in answer
            assert "Content[0]=" in answer
            assert "Content[1]=" in answer

            logging.info("\n*** delete token -> 200")
            json_dict = {}
            json_dict['PathOrToken'] = token
            _, headers, answer = self._sharing_api_json("token", "delete", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")
            assert "Status='success'" in answer

            logging.info("\n*** delete share -> 200")
            json_dict = {}
            json_dict['PathOrToken'] = "/user/collectionL2-shared-by-owner/"
            json_dict['PathMapped'] = "/owner/collectionL2/"
            _, headers, answer = self._sharing_api_json("map", "delete", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")
            assert "Status='success'" in answer

    def test_sharing_api_token_basic(self) -> None:
        """share-by-token API tests."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        path_base1 = "/owner/collection1.ics/"
        path_base2 = "/owner/collection2.ics/"

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            logging.info("\n*** create token without PathMapped (json) -> 400")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("token", "create", 400, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** create token#1 without existing collection (json->text) -> 404")
            json_dict = {}
            json_dict['PathMapped'] = path_base1
            _, headers, answer = self._sharing_api_json("token", "create", check=404, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")

            logging.info("\n*** create collection*")
            self.mkcalendar(path_base1, login="owner:ownerpw")
            self.mkcalendar(path_base2, login="owner:ownerpw")

            logging.info("\n*** create token#1 with existing collection (json->text) but no trailing / -> 400")
            json_dict = {}
            json_dict['PathMapped'] = path_base1.rstrip('/')
            _, headers, answer = self._sharing_api_json("token", "create", check=400, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")

            logging.info("\n*** create token#1 with existing collection (json->text) -> 200")
            json_dict = {}
            json_dict['PathMapped'] = path_base1
            _, headers, answer = self._sharing_api_json("token", "create", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")
            assert "Status='success'" in answer
            assert "PathOrToken='" in answer
            # extract token
            match = re.search("PathOrToken='(.+)'", answer)
            if match:
                token1 = match.group(1)
                logging.info("received token %r", token1)
            else:
                assert False

            logging.info("\n*** create token#2 (json->text)")
            json_dict = {'PathMapped': path_base2}
            _, headers, answer = self._sharing_api_json("token", "create", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")
            assert "Status='success'" in answer
            assert "Token=" in answer
            # extract token
            match = re.search("Token='(.+)'", answer)
            if match:
                token2 = match.group(1)
                logging.info("received token %r", token2)
            else:
                assert False

            logging.info("\n*** lookup token#1 (json->text)")
            json_dict = {}
            json_dict["PathOrToken"] = token1
            _, headers, answer = self._sharing_api_json("token", "list", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")
            assert "Status='success'" in answer
            assert "Lines=1" in answer
            assert path_base1 in answer

            logging.info("\n*** lookup token#2 (json->text")
            json_dict = {'PathOrToken': token2}
            _, headers, answer = self._sharing_api_json("token", "list", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")
            assert "Status='success'" in answer
            assert "Lines=1" in answer
            assert path_base2 in answer

            logging.info("\n*** lookup token#2 (json->json)")
            json_dict = {'PathOrToken': token2}
            _, headers, answer = self._sharing_api_json("token", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert answer_dict['Content'][0]['PathMapped'] == path_base2

            logging.info("\n*** lookup tokens (json->text)")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("token", "list", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")
            assert "Status='success'" in answer
            assert "Lines=2" in answer
            assert path_base1 in answer
            assert path_base2 in answer

            logging.info("\n*** lookup tokens (json->csv)")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("token", "list", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/csv")
            assert "Status='success'" not in answer
            assert "Lines=2" not in answer
            assert ";".join(sharing.DB_FIELDS_V1) in answer
            assert path_base1 in answer
            assert path_base2 in answer

            logging.info("\n*** delete collection of #1 (fail, still in use)")
            self.delete(path_base1, login="owner:ownerpw", check=409)

            logging.info("\n*** delete token#1 (json->text)")
            json_dict = {}
            json_dict["PathOrToken"] = token1
            _, headers, answer = self._sharing_api_json("token", "delete", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")
            assert "Status='success'" in answer

            logging.info("\n*** lookup token#1 (json->text) -> should not be there anymore")
            json_dict = {}
            json_dict["PathOrToken"] = token1
            _, headers, answer = self._sharing_api_json("token", "list", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")
            assert "Status='not-found'" in answer
            assert "Lines=0" in answer

            logging.info("\n*** lookup tokens (json->text) -> still one should be there")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("token", "list", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")
            assert "Status='success'" in answer
            assert "Lines=1" in answer

            logging.info("\n*** disable token#2 as owner (json->text)")
            json_dict = {}
            json_dict["PathOrToken"] = token2
            _, headers, answer = self._sharing_api_json("token", "disable", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")
            assert "Status='success'" in answer

            logging.info("\n*** lookup token#2 (json->json) -> check for not enabled")
            json_dict = {'PathOrToken': token2}
            _, headers, answer = self._sharing_api_json("token", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert answer_dict['Content'][0]['EnabledByOwner'] is False

            logging.info("\n*** enable token#2 as owner (json->json)")
            json_dict = {}
            json_dict['PathOrToken'] = token2
            _, headers, answer = self._sharing_api_json("token", "enable", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** lookup token#2 (json->text) -> check for enabled")
            json_dict = {}
            json_dict['PathOrToken'] = token2
            _, headers, answer = self._sharing_api_json("token", "list", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")
            assert "Status='success'" in answer
            assert "Lines=1" in answer
            assert "True;True;True;True" in answer

            logging.info("\n*** hide token#2 (json->text)")
            json_dict = {}
            json_dict['PathOrToken'] = token2
            _, headers, answer = self._sharing_api_json("token", "hide", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")
            assert "Status='success'" in answer

            logging.info("\n*** lookup token#2 (json->text) -> check for hidden")
            json_dict = {}
            json_dict['PathOrToken'] = token2
            _, headers, answer = self._sharing_api_json("token", "list", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")
            assert "Status='success'" in answer
            assert "Lines=1" in answer
            assert "True;True;True;True" in answer

            logging.info("\n*** unhide token#2 (json->json)")
            json_dict = {}
            json_dict['PathOrToken'] = token2
            _, headers, answer = self._sharing_api_json("token", "unhide", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** lookup token#2 (json->json) -> check for not hidden")
            json_dict = {}
            json_dict['PathOrToken'] = token2
            _, headers, answer = self._sharing_api_json("token", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert answer_dict['Content'][0]['HiddenByOwner'] is False

            logging.info("\n*** delete collection of #2 (fail, still in use)")
            self.delete(path_base2, login="owner:ownerpw", check=409)

            logging.info("\n*** delete token#2 (json->json)")
            json_dict = {}
            json_dict['PathOrToken'] = token2
            _, headers, answer = self._sharing_api_json("token", "delete", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** lookup token#2 (json->json) -> should not be there anymore")
            json_dict = {}
            json_dict['PathOrToken'] = token2
            _, headers, answer = self._sharing_api_json("token", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "not-found"
            assert answer_dict['Lines'] == 0

            logging.info("\n*** delete collection")
            self.delete(path_base1, login="owner:ownerpw")
            self.delete(path_base2, login="owner:ownerpw")

    def test_sharing_api_token_usage_proxy(self) -> None:
        """share-by-token API tests simulating a reverse proxy - real usage."""
        script_name = "/radicale"

        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "True",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "server": {"script_name": script_name},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        path_base = "/owner/calendar.ics/"
        event = get_file_content("event1.ics")
        path = path_base + "/event1.ics"

        logging.info("\n*** prepare")
        self.mkcalendar(path_base, login="owner:ownerpw")
        self.put(path, event, login="owner:ownerpw")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            logging.info("\n*** test access to collection")
            _, headers, answer = self.request("GET", path_base, check=200, login="owner:ownerpw")
            assert "UID:event" in answer

            logging.info("\n*** test access to item")
            _, headers, answer = self.request("GET", path, check=200, login="owner:ownerpw")
            assert "UID:event" in answer

            logging.info("\n*** create token")
            json_dict = {}
            json_dict["PathMapped"] = path_base
            json_dict["Enabled"] = True
            json_dict["Hidden"] = False
            _, headers, answer = self._sharing_api_json("token", "create", check=200, login="owner:ownerpw", json_dict=json_dict, x_forwarded_for="127.0.0.2")
            answer_dict = json.loads(answer)
            assert "Status" in answer_dict
            assert "PathOrToken" in answer_dict
            Token = answer_dict["PathOrToken"]
            logging.debug("Token: %r", Token)
            assert Token.startswith(script_name) is True
            path_shared = Token

            # check PROPFIND item as owner without proxy
            logging.info("\n*** PROPFIND item as owner via proxy -> calendar")
            response = self._propfind_allprop(path_shared, login="owner:ownerpw", x_forwarded_for="127.0.0.2")
            logging.debug("response: %r", response)
            assert "CR:supported-address-data" not in response
            assert "C:supported-calendar-component-set" in response
            assert "D:current-user-privilege-set" in response

            # check PROPFIND item as owner without proxy
            logging.info("\n*** PROPFIND item as owner -> calendar")
            response = self._propfind_allprop(path_shared.removeprefix(script_name), login="owner:ownerpw")
            logging.debug("response: %r", response)
            assert "CR:supported-address-data" not in response
            assert "C:supported-calendar-component-set" in response
            assert "D:current-user-privilege-set" in response

    def test_sharing_api_token_usage_basic(self) -> None:
        """share-by-token API tests - real usage."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        path_base = "/owner/calendar.ics/"
        path_base2 = "/owner/calendar2.ics/"

        logging.info("\n*** prepare")
        self.mkcalendar(path_base, login="owner:ownerpw")
        event = get_file_content("event1.ics")
        path = path_base + "/event1.ics"
        self.put(path, event, login="owner:ownerpw")

        self.mkcalendar(path_base2, login="owner:ownerpw")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            logging.info("\n*** test access to collection")
            _, headers, answer = self.request("GET", path_base, check=200, login="owner:ownerpw")
            assert "UID:event" in answer

            logging.info("\n*** test access to item")
            _, headers, answer = self.request("GET", path, check=200, login="owner:ownerpw")
            assert "UID:event" in answer

            logging.info("\n*** create token (json->text)")
            json_dict = {}
            json_dict["PathMapped"] = path_base
            _, headers, answer = self._sharing_api_json("token", "create", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")
            assert "Status='success'" in answer
            assert "PathOrToken=" in answer
            # extract token
            match = re.search("PathOrToken='(.+)'", answer)
            if match:
                token = match.group(1)
                logging.info("received token %r", token)
            else:
                assert False

            logging.info("\n*** create token#2 (json->text)")
            json_dict = {}
            json_dict["PathMapped"] = path_base2
            _, headers, answer = self._sharing_api_json("token", "create", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")
            assert "Status='success'" in answer
            assert "PathOrToken=" in answer
            # extract token
            match = re.search("PathOrToken='(.+)'", answer)
            if match:
                token2 = match.group(1)
                logging.info("received token %r", token2)
            else:
                assert False

            logging.info("\n*** enable token (json->text)")
            json_dict = {}
            json_dict["PathOrToken"] = token
            _, headers, answer = self._sharing_api_json("token", "enable", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")
            assert "Status='success'" in answer

            logging.info("\n*** GET item using token")
            self.get(token + "event1.ics", check=200)

            # check REPORT
            logging.info("\n*** REPORT collection via token -> ok")
            _, responses = self.report(token, """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop xmlns:D="DAV:">
        <D:getetag />
    </D:prop>
</C:calendar-query>""")
            assert len(responses) == 1
            logging.info("response: %r", responses)
            response = responses[token + "event1.ics"]
            assert isinstance(response, dict)
            status, prop = response["D:getetag"]
            assert status == 200 and prop.text

            logging.info("\n*** PUT item using token -> 403 (read-only)")
            event2 = get_file_content("event2.ics")
            self.put(token + "event2.ics", event2, check=403)

            logging.info("\n*** update token for rwp")
            json_dict = {}
            json_dict['PathOrToken'] = token
            json_dict['Permissions'] = "rwp"
            _, headers, answer = self._sharing_api_json("token", "update", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['ApiVersion'] == 1
            assert answer_dict['Status'] == "success"

            logging.info("\n*** PUT item using token -> 201")
            event2 = get_file_content("event2.ics")
            self.put(token + "event2.ics", event2, check=201)

            logging.info("\n*** fetch collection using invalid token")
            _, headers, answer = self.request("GET", "/.token/v1/invalidtoken/", check=403)

            logging.info("\n*** fetch collection using token")
            _, headers, answer = self.request("GET", token, check=200)
            assert "UID:event" in answer
            assert "UID:event2" in answer

            logging.info("\n*** DELETE item using token -> 200")
            self.delete(token + "event2.ics", check=200)

            logging.info("\n*** disable token (json->text)")
            json_dict = {}
            json_dict["PathOrToken"] = token
            _, headers, answer = self._sharing_api_json("token", "disable", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")
            assert "Status='success'" in answer

            logging.info("\n*** fetch collection using disabled token")
            _, headers, answer = self.request("GET", token, check=403)

            logging.info("\n*** enable token (json->text)")
            json_dict = {}
            json_dict["PathOrToken"] = token
            _, headers, answer = self._sharing_api_json("token", "enable", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")
            assert "Status='success'" in answer

            logging.info("\n*** fetch collection using token")
            _, headers, answer = self.request("GET", token, check=200)
            assert "UID:event" in answer

            logging.info("\n*** delete token#2 (json->json)")
            json_dict = {}
            json_dict['PathOrToken'] = token2
            _, headers, answer = self._sharing_api_json("token", "delete", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['ApiVersion'] == 1
            assert answer_dict['Status'] == "success"

            logging.info("\n*** delete token (json->json)")
            json_dict = {'PathOrToken': token}
            _, headers, answer = self._sharing_api_json("token", "delete", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['ApiVersion'] == 1
            assert answer_dict['Status'] == "success"

            logging.info("\n*** delete token (json->text) -> no longer available")
            json_dict = {}
            json_dict["PathOrToken"] = token
            _, headers, answer = self._sharing_api_json("token", "delete", check=404, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")

            logging.info("\n*** fetch collection using deleted token")
            _, headers, answer = self.request("GET", token, check=403)

    def test_sharing_api_token_usage_delay(self) -> None:
        """share-by-token API tests - real usage."""
        delay = .3
        delay_min = delay * 0.9  # no random jitter during test
        delay_max = delay + 0.2  # no random jitter during test
        if sys.platform == "darwin" or sys.platform == "win32":  # no reliable sleep times
            delay_max = delay_max * 2

        self.configure({"auth": {"type": "htpasswd",
                                 "delay": delay,
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        path_base = "/owner/calendar.ics/"

        logging.info("\n*** prepare")
        self.mkcalendar(path_base, login="owner:ownerpw")
        event = get_file_content("event1.ics")
        path = path_base + "/event1.ics"
        self.put(path, event, login="owner:ownerpw")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            logging.info("\n*** create token")
            json_dict = {}
            json_dict["PathMapped"] = path_base
            json_dict["Enabled"] = True
            _, headers, answer = self._sharing_api_json("token", "create", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")
            assert "Status='success'" in answer
            assert "PathOrToken=" in answer
            # extract token
            match = re.search("PathOrToken='(.+)'", answer)
            if match:
                token = match.group(1)
                logging.info("received token %r", token)
            else:
                assert False

            logging.info("\n*** fetch collection using invalid token")
            time_begin = datetime.datetime.now()
            _, headers, answer = self.request("GET", "/.token/v1/invalidtoken/", check=403)
            time_end = datetime.datetime.now()
            time_delta = (time_end - time_begin).total_seconds()
            assert time_delta > delay_min
            assert time_delta < delay_max

            logging.info("\n*** fetch collection using token")
            time_begin = datetime.datetime.now()
            _, headers, answer = self.request("GET", token, check=200)
            time_end = datetime.datetime.now()
            time_delta = (time_end - time_begin).total_seconds()
            assert time_delta < delay_min  # no delay
            assert "UID:event" in answer

            logging.info("\n*** disable token (json->text)")
            json_dict = {}
            json_dict["PathOrToken"] = token
            _, headers, answer = self._sharing_api_json("token", "disable", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")
            assert "Status='success'" in answer

            logging.info("\n*** fetch collection using disabled token")
            time_begin = datetime.datetime.now()
            _, headers, answer = self.request("GET", token, check=403)
            time_end = datetime.datetime.now()
            time_delta = (time_end - time_begin).total_seconds()
            assert time_delta > delay_min
            assert time_delta < delay_max

            logging.info("\n*** delete token (json->json)")
            json_dict = {'PathOrToken': token}
            _, headers, answer = self._sharing_api_json("token", "delete", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['ApiVersion'] == 1
            assert answer_dict['Status'] == "success"

            logging.info("\n*** fetch collection using deleted token with delay")
            time_begin = datetime.datetime.now()
            _, headers, answer = self.request("GET", token, check=403)
            time_end = datetime.datetime.now()
            time_delta = (time_end - time_begin).total_seconds()
            assert time_delta > delay_min
            assert time_delta < delay_max

    def test_sharing_api_map_basic(self) -> None:
        """share-by-map API basic tests."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        path_owner = "/owner/calendar.ics/"
        path_user = "/user/calendar-owner.ics/"
        path_user2 = "/user/calendar-owner2.ics/"
        self.mkcalendar(path_owner, login="owner:ownerpw")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            self.configure({"sharing": {"permit_create_map": "False"}})

            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            logging.info("\n*** create map without PathMapped (json) -> 400")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "create", 400, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** create map without PathMapped but User (json) -> 400")
            json_dict = {'User': "user"}
            _, headers, answer = self._sharing_api_json("map", "create", 400, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** create map without PathMapped but User and PathOrToken (json) -> 400")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathOrToken'] = path_user
            _, headers, answer = self._sharing_api_json("map", "create", 400, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** create map with PathMapped, User, PathOrToken without trailing / (json) -> 400")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathOrToken'] = path_user
            json_dict['PathMapped'] = path_owner.rstrip('/')
            _, headers, answer = self._sharing_api_json("map", "create", 400, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** create map with PathMapped without trailing /, User, PathOrToken (json) -> 400")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathOrToken'] = path_user.rstrip('/')
            json_dict['PathMapped'] = path_owner
            _, headers, answer = self._sharing_api_json("map", "create", 400, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** create map with PathMapped, User, PathOrToken - not permitted (as not supported) (json) -> 403")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathOrToken'] = path_user
            json_dict['PathMapped'] = path_owner
            _, headers, answer = self._sharing_api_json("map", "create", 403, login="owner:ownerpw", json_dict=json_dict)

            self.configure({"sharing": {"permit_create_map": "True"}})

            logging.info("\n*** create map with PathMapped, User, PathOrToken (json) -> 200")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathOrToken'] = path_user
            json_dict['PathMapped'] = path_owner
            _, headers, answer = self._sharing_api_json("map", "create", 200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** create map with PathMapped, User, PathOrToken2 (json) -> 409")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathOrToken'] = path_user2
            json_dict['PathMapped'] = path_owner
            _, headers, answer = self._sharing_api_json("map", "create", 409, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** create map with PathMapped, User, PathOrToken=PathOwner (json) -> 409")
            json_dict = {}
            json_dict['User'] = "owner"
            json_dict['PathOrToken'] = path_owner
            json_dict['PathMapped'] = path_owner
            _, headers, answer = self._sharing_api_json("map", "create", 409, login="owner:ownerpw", json_dict=json_dict)

    def test_sharing_api_map_basic_email(self) -> None:
        """share-by-map API basic tests."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        for (owner, user) in [
                ("owner@domain.example", "user@domain.example"),
                ("owner.surename@domain.example", "user.surename@domain.example"),
                ("owner-surename@domain.example", "user-surename@domain.example"),
                ("owner_surename@domain.example", "user_surename@domain.example"),
                ]:

            path_owner = "/" + owner + "/calendar.ics/"
            path_user_base = "/" + user + "/"
            path_user = path_user_base + "calendar-owner.ics/"
            self.mkcalendar(path_owner, login=owner + ":owner@pw")

            for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
                self.configure({"sharing": {"permit_create_map": "True"}})

                logging.info("\n*** test: %s", db_type)
                self.configure({"sharing": {"type": db_type}})

                logging.info("\n*** create map with PathMapped, User, PathOrToken (json) -> 200")
                json_dict = {}
                json_dict['User'] = user
                json_dict['PathOrToken'] = path_user
                json_dict['PathMapped'] = path_owner
                json_dict['Enabled'] = True
                json_dict['Hidden'] = False
                _, headers, answer = self._sharing_api_json("map", "create", 200, login=owner + ":owner@pw", json_dict=json_dict)

                logging.info("\n*** enable+unhide (json) -> 200")
                json_dict = {}
                json_dict['PathOrToken'] = path_user
                json_dict['Enabled'] = True
                json_dict['Hidden'] = False
                _, headers, answer = self._sharing_api_json("map", "update", 200, login=user + ":user@pw", json_dict=json_dict)

                # check PROPFIND as user
                logging.info("\n*** PROPFIND collection user -> ok")
                _, responses = self.propfind(path_user_base, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login=user + ":user@pw", HTTP_DEPTH="1")
                assert len(responses) == 2
                logging.info("response: %r", responses)
                response = responses[urllib.parse.quote(path_user)]
                assert isinstance(response, dict)

    def test_sharing_api_map_usage(self) -> None:
        """share-by-map API usage tests."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "permit_properties_overlay": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_header_on_debug": "True",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "False"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        file_item1 = "event1.ics"
        file_item2 = "event2.ics"
        path_shared = "/user/calendarU-shared-by-owner.ics/"
        path_shared_item1 = os.path.join(path_shared, file_item1)
        path_shared_item2 = os.path.join(path_shared, file_item2)
        path_mapped = "/owner/calendarU.ics/"
        path_mapped_item1 = os.path.join(path_mapped, file_item1)
        path_mapped_item2 = os.path.join(path_mapped, file_item2)

        logging.info("\n*** prepare and test access")
        self.mkcalendar(path_mapped, login="owner:ownerpw")
        event = get_file_content(file_item1)
        self.put(path_mapped_item1, event, check=201, login="owner:ownerpw")
        event = get_file_content(file_item2)
        self.put(path_mapped_item2, event, check=201, login="owner:ownerpw")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            logging.info("\n*** test access to collection")
            _, headers, answer = self.request("GET", path_mapped, check=200, login="owner:ownerpw")
            assert "UID:event1" in answer
            assert "UID:event2" in answer

            logging.info("\n*** test access to item")
            _, headers, answer = self.request("GET", path_mapped_item1, check=200, login="owner:ownerpw")
            assert "UID:event1" in answer

            logging.info("\n*** create map with PathMapped and User and invalid PathOrToken (json)")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = "-" + path_shared
            json_dict['Properties'] = {"D:displayname": "Test"}
            _, headers, answer = self._sharing_api_json("map", "create", check=400, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** create map with PathMapped and User and PathOrToken (json)")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared
            json_dict['Properties'] = {"D:displayname": "Test"}
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** lookup map without filter (json->json)")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert answer_dict['Content'][0]['PathOrToken'] == path_shared
            assert answer_dict['Content'][0]['PathMapped'] == path_mapped
            assert answer_dict['Content'][0]['ShareType'] == "map"
            assert answer_dict['Content'][0]['Owner'] == "owner"
            assert answer_dict['Content'][0]['User'] == "user"
            assert answer_dict['Content'][0]['EnabledByOwner'] is False
            assert answer_dict['Content'][0]['EnabledByUser'] is False
            assert answer_dict['Content'][0]['HiddenByOwner'] is True
            assert answer_dict['Content'][0]['HiddenByUser'] is True
            assert answer_dict['Content'][0]['Permissions'] == "r"
            assert answer_dict['Content'][0]['Properties'] == {"D:displayname": "Test"}

            logging.info("\n*** enable map by owner (json->json) -> 200")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** enable map by user (json->json)")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** fetch collection (without credentials)")
            _, headers, answer = self.request("GET", path_mapped, check=401)

            logging.info("\n*** fetch collection (with credentials) as owner")
            _, headers, answer = self.request("GET", path_mapped, check=200, login="owner:ownerpw")
            assert "UID:event" in answer
            assert 'Content-Disposition' in headers
            # fallback title
            assert 'Calendar.ics' in headers['Content-Disposition']

            logging.info("\n*** fetch item (with credentials) as owner")
            _, headers, answer = self.request("GET", path_mapped_item1, check=200, login="owner:ownerpw")
            assert "UID:event" in answer

            logging.info("\n*** fetch collection (with credentials) as user")
            _, headers, answer = self.request("GET", path_mapped, check=403, login="user:userpw")

            logging.info("\n*** fetch collection via map (with credentials) as user")
            _, headers, answer = self.request("GET", path_shared, check=200, login="user:userpw")
            assert "UID:event1" in answer
            assert "UID:event2" in answer
            assert 'Content-Disposition' in headers
            # title from Properties
            assert 'Test.ics' in headers['Content-Disposition']

            logging.info("\n*** fetch item via map (with credentials) as user")
            _, headers, answer = self.request("GET", path_shared_item1, check=200, login="user:userpw")
            # only requested event has to be in the answer
            assert "UID:event1" in answer
            assert "UID:event2" not in answer

            logging.info("\n*** fetch item via map (with credentials) as user")
            _, headers, answer = self.request("GET", path_shared_item2, check=200, login="user:userpw")
            # only requested event has to be in the answer
            assert "UID:event2" in answer
            assert "UID:event1" not in answer

            logging.info("\n*** disable map by owner (json->json)")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "disable", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** fetch collection via map (with credentials) as user -> n/a")
            _, headers, answer = self.request("GET", path_shared, check=404, login="user:userpw")

            logging.info("\n*** enable map by owner (json->json)")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** fetch collection via map (with credentials) as user")
            _, headers, answer = self.request("GET", path_shared, check=200, login="user:userpw")

            logging.info("\n*** disable map by user (json->json)")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "disable", check=200, login="user:userpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** fetch collection via map (with credentials) as user -> n/a")
            _, headers, answer = self.request("GET", path_shared, check=404, login="user:userpw")

            logging.info("\n*** delete map by user (json->json) -> fail")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "delete", check=403, login="user:userpw", json_dict=json_dict)

            logging.info("\n*** update map by user related to user flags (json->json)")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared
            json_dict['Enabled'] = True
            json_dict['Hidden'] = True
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="user:userpw", json_dict=json_dict)

            logging.info("\n*** list as user and check user flags (json->json)")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user:userpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert answer_dict['Content'][0]['EnabledByUser'] is True
            assert answer_dict['Content'][0]['HiddenByUser'] is True

            logging.info("\n*** update map by user related to user flags (json->json)")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared
            json_dict['Enabled'] = False
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="user:userpw", json_dict=json_dict)

            logging.info("\n*** list as user and check EnabledByUser==False (json->json)")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user:userpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert answer_dict['Content'][0]['EnabledByUser'] is False

            logging.info("\n*** update map by owner related to owner flags (json->json)")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared
            json_dict['Enabled'] = False
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** list as user and check owner flags (json->json)")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user:userpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert answer_dict['Content'][0]['EnabledByOwner'] is False
            assert answer_dict['Content'][0]['HiddenByOwner'] is False

            logging.info("\n*** update map by owner related to owner flag Enabled->True (json->json)")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared
            json_dict['Enabled'] = True
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** list as user and check owner flags (json->json)")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user:userpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert answer_dict['Content'][0]['EnabledByOwner'] is True

            logging.info("\n*** update map by owner related to Properties -> 200")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared
            json_dict['Properties'] = {"ICAL:calendar-color": "#CCCCCC"}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** list as user and check Properties (json->json)")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user:userpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert answer_dict['Content'][0]['Properties']["ICAL:calendar-color"] == "#CCCCCC"

            logging.info("\n*** update map by user related to Properties -> 200")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared
            json_dict['Properties'] = {"ICAL:calendar-color": "#DDDDDD"}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="user:userpw", json_dict=json_dict)

            logging.info("\n*** list as user and check Properties (json->json)")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user:userpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert answer_dict['Content'][0]['Properties']["ICAL:calendar-color"] == "#DDDDDD"

            logging.info("\n*** delete map by owner (json->json) -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "delete", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

    def test_sharing_api_map_update_delete_permissions(self) -> None:
        """share-by-map API usage tests."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "permit_properties_overlay": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "request_content_on_debug": "False"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            path_shared = "/user/calendarUP-shared-by-owner-" + db_type + ".ics/"
            path_shared2 = "/user/calendarUP-shared-by-owner2-" + db_type + ".ics/"
            path_mapped = "/owner/calendarUP-" + db_type + ".ics/"
            path_mapped2 = "/owner/calendarUP2-" + db_type + ".ics/"
            path_mapped_o2 = "/owner2/calendarUP3-" + db_type + ".ics/"

            logging.info("\n*** prepare and test access")
            self.mkcalendar(path_mapped, login="owner:ownerpw")
            self.mkcalendar(path_mapped2, login="owner:ownerpw")
            self.mkcalendar(path_mapped_o2, login="owner2:owner2pw")

            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            logging.info("\n*** create map with PathMapped and User and PathOrToken (json)")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** update map by owner: User (json->json) not permitted (as not supported) -> 403")
            json_dict = {}
            json_dict['User'] = "owner"
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "update", check=403, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** update map by owner: PathMapped (json->json) not permitted (as not supported) -> 403")
            json_dict = {}
            json_dict['PathMapped'] = path_mapped2
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "update", check=403, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** update map by owner: PathOrToken (json->json) -> 404 (is primary key, therefore not found)")
            json_dict = {}
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared2
            _, headers, answer = self._sharing_api_json("map", "update", check=404, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** update map by owner: PathMapped(owner2) (json->json) -> 403")
            json_dict = {}
            json_dict['PathMapped'] = path_mapped_o2
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "update", check=403, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** update map by owner: PathOrToken (json->json) -> 404")
            json_dict = {}
            json_dict['PathOrToken'] = path_mapped
            _, headers, answer = self._sharing_api_json("map", "update", check=404, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** update map by owner: Permissions without PathOrToken (json->json) -> 400")
            json_dict = {}
            json_dict['Permissions'] = "rw"
            _, headers, answer = self._sharing_api_json("map", "update", check=400, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** update map by owner: Permissions (json->json) -> 200")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared
            json_dict['Permissions'] = "rw"
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** update map by owner: Enabled (json->json) -> 200")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared
            json_dict['Enabled'] = True
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** update map by owner: Hidden (json->json) -> 200")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** update map by owner: Properties (json->json) -> 200")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared
            json_dict['Properties'] = {}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** update map by user: Enabled user-mispatch (json->json) -> 403")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared
            json_dict['Enabled'] = True
            _, headers, answer = self._sharing_api_json("map", "update", check=403, login="user1:user1pw", json_dict=json_dict)

            logging.info("\n*** update map by owner: User (json->json) -> 200")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** update map by user: User (same) (json->json) -> 403")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "update", check=403, login="user:userpw", json_dict=json_dict)

            logging.info("\n*** update map by user: PathMapped (json->json) -> 403")
            json_dict = {}
            json_dict['PathMapped'] = path_shared
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "update", check=403, login="user:userpw", json_dict=json_dict)

            logging.info("\n*** update map by user: PathOrToken (json->json) -> 404")
            json_dict = {}
            json_dict['PathOrToken'] = path_mapped
            _, headers, answer = self._sharing_api_json("map", "update", check=404, login="user:userpw", json_dict=json_dict)

            logging.info("\n*** update map by user: Permissions (json->json) -> 403")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared
            json_dict['Permissions'] = "rw"
            _, headers, answer = self._sharing_api_json("map", "update", check=403, login="user:userpw", json_dict=json_dict)

            logging.info("\n*** update map by user: Enabled (json->json) -> 200")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared
            json_dict['Enabled'] = True
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="user:userpw", json_dict=json_dict)

            logging.info("\n*** update map by user: Hidden (json->json) -> 200")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="user:userpw", json_dict=json_dict)

            logging.info("\n*** update map by user: Properties (json->json) -> 200")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared
            json_dict['Properties'] = {}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="user:userpw", json_dict=json_dict)

            logging.info("\n*** delete map by user (json->json) -> 403")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "delete", check=403, login="user:userpw", json_dict=json_dict)

            logging.info("\n*** delete map by owner (json->json) -> ok")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "delete", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** delete map by owner 2nd time (json->json) -> 404")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "delete", check=404, login="owner:ownerpw", json_dict=json_dict)

    def test_sharing_api_map_usercheck(self) -> None:
        """share-by-map API usage tests related to usercheck."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            path_share1 = "/user1/calendar-shared-by-owner1-" + db_type + ".ics/"
            path_mapped1 = "/owner1/calendar1-" + db_type + ".ics/"
            path_share2 = "/user2/calendar-shared-by-owner2-" + db_type + ".ics/"
            path_mapped2 = "/owner2/calendar2-" + db_type + ".ics/"

            logging.info("\n*** prepare")
            self.mkcalendar(path_mapped1, login="%s:%s" % ("owner1", "owner1pw"))
            event = get_file_content("event1.ics")
            path = path_mapped1 + "/event1.ics"
            self.put(path, event, login="%s:%s" % ("owner1", "owner1pw"))

            self.mkcalendar(path_mapped2, login="%s:%s" % ("owner2", "owner2pw"))
            event = get_file_content("event1.ics")
            path = path_mapped2 + "/event1.ics"
            self.put(path, event, login="%s:%s" % ("owner2", "owner2pw"))

            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            logging.info("\n*** create map user1/owner1 as owner(wrong owner) -> fail")
            json_dict = {}
            json_dict['User'] = "user1"
            json_dict['PathMapped'] = path_mapped1
            json_dict['PathOrToken'] = path_share1
            _, headers, answer = self._sharing_api_json("map", "create", check=403, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** create map user1/owner1:r -> ok")
            json_dict = {}
            json_dict['User'] = "user1"
            json_dict['PathMapped'] = path_mapped1
            json_dict['PathOrToken'] = path_share1
            json_dict['Permissions'] = "r"
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** create map user1/owner1 (repeat) -> fail")
            json_dict = {}
            json_dict['User'] = "user1"
            json_dict['PathMapped'] = path_mapped1
            json_dict['PathOrToken'] = path_share1
            _, headers, answer = self._sharing_api_json("map", "create", check=409, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create map user2/owner2:rw -> ok")
            json_dict = {}
            json_dict['User'] = "user2"
            json_dict['PathMapped'] = path_mapped2
            json_dict['PathOrToken'] = path_share2
            json_dict['Permissions'] = "rw"
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner2:owner2pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** create map user2/owner1 -> 409 (conflict)")
            json_dict = {}
            json_dict['User'] = "user2"
            json_dict['PathMapped'] = path_mapped2
            json_dict['PathOrToken'] = path_share1
            _, headers, answer = self._sharing_api_json("map", "create", check=409, login="owner2:owner2pw", json_dict=json_dict)

            logging.info("\n*** delete map user1 -> ok")
            json_dict = {}
            json_dict['User'] = "user1"
            json_dict['PathMapped'] = path_mapped1
            json_dict['PathOrToken'] = path_share1
            _, headers, answer = self._sharing_api_json("map", "delete", check=200, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** delete map user2 -> ok")
            json_dict = {}
            json_dict['User'] = "user2"
            json_dict['PathMapped'] = path_mapped2
            json_dict['PathOrToken'] = path_share2
            _, headers, answer = self._sharing_api_json("map", "delete", check=200, login="owner2:owner2pw", json_dict=json_dict)

    def test_sharing_api_map_permissions(self) -> None:
        """share-by-map API usage tests related to permissions."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "request_content_on_debug": "False"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            path_shared_r = "/user/calendar-shared-by-owner-r-" + db_type + ".ics/"
            path_shared_w = "/user1/calendar-shared-by-owner-w-" + db_type + ".ics/"
            path_shared_rw = "/user2/calendar-shared-by-owner-rw-" + db_type + ".ics/"
            path_mapped = "/owner/calendar-" + db_type + ".ics/"

            logging.info("\n*** prepare and test access")
            self.mkcalendar(path_mapped, login="owner:ownerpw")
            event = get_file_content("event1.ics")
            path = path_mapped + "/event1.ics"
            self.put(path, event, login="owner:ownerpw")

            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            # check
            logging.info("\n*** fetch event as owner (init) -> ok")
            _, headers, answer = self.request("GET", path_mapped + "event1.ics", check=200, login="owner:ownerpw")

            # create maps
            logging.info("\n*** create map user/owner:r -> 400 (Enabled is not boolean)")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = "True"
            _, headers, answer = self._sharing_api_json("map", "create", check=400, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** create map user/owner:r -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** create map user1/owner:w -> ok")
            json_dict = {}
            json_dict['User'] = "user1"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_w
            json_dict['Permissions'] = "w"
            json_dict['Enabled'] = True
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** create map user2/owner:rw -> ok")
            json_dict = {}
            json_dict['User'] = "user2"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_rw
            json_dict['Permissions'] = "rw"
            json_dict['Enabled'] = True
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            # list created maps
            logging.info("\n*** list (json->text)")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/csv")

            # check permissions, no map is enabled by user -> 404
            logging.info("\n*** fetch collection via map:r -> n/a")
            _, headers, answer = self.request("GET", path_shared_r, check=404, login="user:userpw")

            logging.info("\n*** fetch collection via map:w -> n/a")
            _, headers, answer = self.request("GET", path_shared_w, check=404, login="user1:user1pw")

            logging.info("\n*** fetch collection via map:rw -> n/a")
            _, headers, answer = self.request("GET", path_shared_rw, check=404, login="user2:user2pw")

            # enable maps by user
            logging.info("\n*** enable map by user:r")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)

            logging.info("\n*** enable map by user1:w")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared_w
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user1:user1pw", json_dict=json_dict)

            logging.info("\n*** enable map by user2:rw")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared_rw
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user2:user2pw", json_dict=json_dict)

            # list adjusted maps
            logging.info("\n*** list (json->text)")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/csv")

            # check permissions, no map is enabled by user -> 404
            logging.info("\n*** fetch collection via map:r -> ok")
            _, headers, answer = self.request("GET", path_shared_r, check=200, login="user:userpw")

            logging.info("\n*** fetch collection via map:w -> fail")
            _, headers, answer = self.request("GET", path_shared_w, check=403, login="user1:user1pw")

            logging.info("\n*** fetch collection via map:rw -> ok")
            _, headers, answer = self.request("GET", path_shared_rw, check=200, login="user2:user2pw")

            # list adjusted maps
            logging.info("\n*** list (json->text)")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/csv")

            # PUT
            logging.info("\n*** put to collection by user via map:r -> fail")
            event = get_file_content("event2.ics")
            path = path_shared_r + "/event2.ics"
            self.put(path, event, check=403, login="user:userpw")

            logging.info("\n*** put to collection by user1 via map:w -> ok")
            event = get_file_content("event2.ics")
            path = path_shared_w + "event2.ics"
            self.put(path, event, check=201, login="user1:user1pw")

            # check result
            logging.info("\n*** fetch event via map:r -> ok")
            _, headers, answer = self.request("GET", path_shared_r + "event2.ics", check=200, login="user:userpw")

            logging.info("\n*** fetch event as owner -> ok")
            _, headers, answer = self.request("GET", path_mapped + "event2.ics", check=200, login="owner:ownerpw")

            logging.info("\n*** put to collection by user2 via map:rw -> ok")
            event = get_file_content("event3.ics")
            path = path_shared_rw + "event3.ics"
            self.put(path, event, check=201, login="user2:user2pw")

            # check result
            logging.info("\n*** fetch event via map:r -> ok")
            _, headers, answer = self.request("GET", path_shared_r + "event2.ics", check=200, login="user:userpw")

            logging.info("\n*** fetch event via map:r -> ok")
            _, headers, answer = self.request("GET", path_shared_r + "event3.ics", check=200, login="user:userpw")

            logging.info("\n*** fetch event via map:rw -> ok")
            _, headers, answer = self.request("GET", path_shared_rw + "event2.ics", check=200, login="user2:user2pw")

            logging.info("\n*** fetch event via map:rw -> ok")
            _, headers, answer = self.request("GET", path_shared_rw + "event3.ics", check=200, login="user2:user2pw")

            logging.info("\n*** fetch event as owner -> ok")
            _, headers, answer = self.request("GET", path_mapped + "event1.ics", check=200, login="owner:ownerpw")

            logging.info("\n*** fetch event as owner -> ok")
            _, headers, answer = self.request("GET", path_mapped + "event2.ics", check=200, login="owner:ownerpw")

            logging.info("\n*** fetch event as owner -> ok")
            _, headers, answer = self.request("GET", path_mapped + "event3.ics", check=200, login="owner:ownerpw")

            # DELETE
            logging.info("\n*** DELETE from collection by user via map:r -> fail")
            _, headers, answer = self.request("DELETE", path_shared_r + "event1.ics", check=403, login="user:userpw")

            logging.info("\n*** DELETE from collection by user via map:rw -> ok")
            _, headers, answer = self.request("DELETE", path_shared_rw + "event2.ics", check=200, login="user2:user2pw")

            logging.info("\n*** DELETE from collection by user via map:w -> ok")
            _, headers, answer = self.request("DELETE", path_shared_w + "event3.ics", check=200, login="user1:user1pw")

            # check results
            logging.info("\n*** fetch event as owner -> ok")
            _, headers, answer = self.request("GET", path_mapped + "event1.ics", check=200, login="owner:ownerpw")

            logging.info("\n*** fetch event as owner -> fail")
            _, headers, answer = self.request("GET", path_mapped + "event2.ics", check=404, login="owner:ownerpw")

            logging.info("\n*** fetch event as owner -> fail")
            _, headers, answer = self.request("GET", path_mapped + "event3.ics", check=404, login="owner:ownerpw")

            # DELETE collection
            logging.info("\n*** delete collection by user2 via map:rw -> fail")
            _, responses = self.delete(path_shared_rw, check=403, login="user2:user2pw")

            logging.info("\n*** delete collection without trailing / by user2 via map:w -> fail")
            _, responses = self.delete(path_shared_rw.removesuffix('/'), check=403, login="user2:user2pw")

            logging.info("\n*** delete collection by owner -> fail (still in use)")
            _, responses = self.delete(path_mapped, check=409, login="owner:ownerpw")

            logging.info("\n*** delete map user/owner:r -> ok")
            json_dict = {}
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "delete", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** delete map user1/owner:w -> ok")
            json_dict = {}
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_w
            _, headers, answer = self._sharing_api_json("map", "delete", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** delete map user2/owner:rw -> ok")
            json_dict = {}
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_rw
            _, headers, answer = self._sharing_api_json("map", "delete", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** delete collection by owner -> ok (no longer in use)")
            _, responses = self.delete(path_mapped, check=200, login="owner:ownerpw")

    def test_sharing_api_token_freebusy(self) -> None:
        """share-by-token reads free-busy, and view=freebusy skips the query."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "rights": {"type": "owner_only"}})
        path_cal = "/owner/cal-token-fb/"
        path_book = "/owner/book-token-fb/"
        path_shared = "/user/cal-token-fb/"
        self.mkcalendar(path_cal, login="owner:ownerpw")
        self.create_addressbook(path_book, login="owner:ownerpw")
        event = """\
BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Radicale//EN
BEGIN:VEVENT
UID:hidden-secret
SUMMARY:Hidden title
DESCRIPTION:Hidden details
DTSTART:20130901T160000Z
DTEND:20130901T170000Z
END:VEVENT
END:VCALENDAR
"""
        card = """\
BEGIN:VCARD
VERSION:3.0
UID:contact-secret
FN:Hidden Person
N:Person;Hidden;;;
END:VCARD
"""
        self.put(path_cal + "event.ics", event, login="owner:ownerpw")
        self.put(path_book + "contact.vcf", card, login="owner:ownerpw")
        inside = datetime.datetime.now(datetime.timezone.utc).replace(
            hour=12, minute=0, second=0, microsecond=0)
        inside_end = inside + datetime.timedelta(hours=1)
        inside_start_text = inside.strftime("%Y%m%dT%H%M%SZ")
        inside_end_text = inside_end.strftime("%Y%m%dT%H%M%SZ")
        inside_event = """\
BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Radicale//EN
BEGIN:VEVENT
UID:inside-secret
SUMMARY:Inside secret
DTSTART:%s
DTEND:%s
END:VEVENT
END:VCALENDAR
""" % (inside_start_text, inside_end_text)
        self.put(path_cal + "inside.ics", inside_event, login="owner:ownerpw")
        busy = "FREEBUSY;FBTYPE=BUSY:20130901T160000Z/20130901T170000Z"
        window = "start=20130901T000000Z&end=20130902T000000Z"
        event_secrets = ("Hidden title", "Hidden details", "hidden-secret",
                         "Inside secret", "inside-secret",
                         "SUMMARY", "UID", "BEGIN:VEVENT")
        freebusy_query = """\
<?xml version="1.0" encoding="utf-8" ?>
<C:free-busy-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <C:time-range start="20130901T000000Z" end="20130902T000000Z"/>
</C:free-busy-query>"""
        calendar_query = """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop>
        <D:getetag />
        <C:calendar-data />
    </D:prop>
    <C:filter>
        <C:comp-filter name="VCALENDAR">
            <C:comp-filter name="VEVENT" />
        </C:comp-filter>
    </C:filter>
</C:calendar-query>"""

        def assert_freebusy(answer: str, headers: Union[dict, None] = None,
                            period: str = busy) -> None:
            if headers is not None:
                assert headers["Content-Type"].startswith("text/calendar")
                assert "-freebusy.ics" in headers["Content-Disposition"]
            assert answer.count("BEGIN:VFREEBUSY") == 1
            assert period in answer
            for secret in event_secrets:
                assert secret not in answer

        def assert_busy_event(answer: str, headers: Union[dict, None],
                              start: str, end: str) -> None:
            if headers is not None:
                assert headers["Content-Type"].startswith("text/calendar")
                assert "-busy.ics" in headers["Content-Disposition"]
            vcalendar = vobject.readOne(answer)
            components = vcalendar.contents["vevent"]
            assert len(components) == 1
            component = components[0]
            assert component.summary.value == "Busy"
            assert component.uid.value == busy_event_uid(
                "owner/cal-token-fb", start, end, "BUSY")
            assert component.dtstart.value.strftime("%Y%m%dT%H%M%SZ") == start
            assert component.dtend.value.strftime("%Y%m%dT%H%M%SZ") == end
            for secret in ("Hidden title", "Hidden details", "hidden-secret",
                           "Inside secret", "inside-secret",
                           "FREEBUSY", "VFREEBUSY"):
                assert secret not in answer

        def make_token(permissions: str, actions: Union[dict, None] = None,
                       path: str = path_cal) -> str:
            json_dict: dict = {
                "PathMapped": path,
                "Permissions": permissions,
                "Enabled": True,
            }
            if actions is not None:
                json_dict["Actions"] = actions
            _, _headers, answer = self._sharing_api_json(
                "token", "create", check=200, login="owner:ownerpw",
                json_dict=json_dict)
            parsed = json.loads(answer)
            assert parsed["Status"] == "success"
            return parsed["PathOrToken"]

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            _, _headers, answer = self._sharing_api_json(
                "all", "info", check=200, login="owner:ownerpw", json_dict={})
            assert json.loads(answer)["SupportedActions"]["config"]["view"] == "str"

            _, _headers, answer = self._sharing_api_json(
                "token", "create", check=400, login="owner:ownerpw", json_dict={
                    "PathMapped": path_cal,
                    "Permissions": "f",
                    "Enabled": True,
                    "Actions": {"config": {"view": "calendar"}}})
            assert "hidden-secret" not in answer

            token_f = make_token("f")
            _status, _headers, answer = self.request("GET", token_f, check=403)
            for secret in event_secrets:
                assert secret not in answer
            _status, headers, answer = self.request(
                "GET", token_f, check=200,
                QUERY_STRING="view=freebusy&" + window)
            assert_busy_event(answer, headers,
                              "20130901T160000Z", "20130901T170000Z")
            _status, headers, answer = self.request(
                "GET", token_f, check=200,
                QUERY_STRING="view=freebusy&format=vfreebusy&" + window)
            assert_freebusy(answer, headers)
            _status, headers, answer = self.request(
                "HEAD", token_f, check=200,
                QUERY_STRING="view=freebusy&" + window)
            assert answer == ""
            assert headers["Content-Type"].startswith("text/calendar")
            assert headers["ETag"].startswith('"') and headers["ETag"].endswith('"')
            _status, _headers, answer = self.request(
                "GET", token_f + "event.ics", check=403,
                QUERY_STRING="view=freebusy&" + window)
            for secret in event_secrets:
                assert secret not in answer
            _status, headers, answer = self.request(
                "REPORT", token_f, freebusy_query, check=200)
            assert headers["Content-Type"].startswith("text/calendar")
            assert busy in answer
            for secret in event_secrets:
                assert secret not in answer
            _status, _headers, answer = self.request(
                "REPORT", token_f, calendar_query, check=403)
            for secret in event_secrets:
                assert secret not in answer
            self.put(token_f + "new.ics", event, check=403)
            self.get(path_cal + "new.ics", check=404, login="owner:ownerpw")

            token_read = make_token("rp")
            _status, _headers, answer = self.request("GET", token_read, check=200)
            assert "Hidden title" in answer
            assert "hidden-secret" in answer

            token_view = make_token("rp", {"config": {"view": "freebusy"}})
            _status, headers, answer = self.request("GET", token_view, check=200)
            assert_busy_event(answer, headers,
                              inside_start_text, inside_end_text)
            assert busy not in answer
            assert "20130901T160000Z" not in answer
            _status, headers, answer = self.request("HEAD", token_view, check=200)
            assert answer == ""
            assert headers["Content-Type"].startswith("text/calendar")
            assert "Last-Modified" not in headers
            _status, headers, answer = self.request(
                "GET", token_view, check=200, QUERY_STRING=window)
            assert_busy_event(answer, headers,
                              "20130901T160000Z", "20130901T170000Z")
            _status, headers, answer = self.request(
                "GET", token_view, check=200,
                QUERY_STRING="view=freebusy&format=vfreebusy&" + window)
            assert_freebusy(answer, headers)
            _status, _headers, answer = self.request(
                "GET", token_view, check=400, QUERY_STRING="view=other")
            for secret in event_secrets:
                assert secret not in answer
            _status, _headers, answer = self.request(
                "GET", token_view + "event.ics", check=403)
            for secret in event_secrets:
                assert secret not in answer
            self.request(
                "PUT", token_view + "new.ics", event, check=405,
                QUERY_STRING="view=freebusy")
            self.put(token_view + "new.ics", event, check=403)
            self.get(path_cal + "new.ics", check=404, login="owner:ownerpw")
            _status, _headers, answer = self.request(
                "REPORT", token_view, calendar_query, check=207)
            assert "Hidden title" in answer
            _status, answer = self.get(path_cal, login="owner:ownerpw")
            assert "Hidden title" in answer

            _, _headers, answer = self._sharing_api_json(
                "token", "update", check=200, login="owner:ownerpw", json_dict={
                    "PathOrToken": token_view,
                    "Actions": {"config": {"view": sharing.SHARING_ACTIONS_DELETE_VALUE}}})
            assert json.loads(answer)["Status"] == "success"
            _status, _headers, answer = self.request("GET", token_view, check=200)
            assert "Hidden title" in answer

            token_f_view = make_token("f", {"config": {"view": "freebusy"}})
            _status, headers, answer = self.request("GET", token_f_view, check=200)
            assert_busy_event(answer, headers,
                              inside_start_text, inside_end_text)
            assert busy not in answer

            token_book = make_token(
                "r", {"config": {"view": "freebusy"}}, path_book)
            _status, _headers, answer = self.request("GET", token_book, check=403)
            assert "Hidden Person" not in answer
            assert "contact-secret" not in answer
            assert "BEGIN:VCARD" not in answer

            _, _headers, answer = self._sharing_api_json(
                "map", "create", check=200, login="owner:ownerpw", json_dict={
                    "User": "user",
                    "PathMapped": path_cal,
                    "PathOrToken": path_shared,
                    "Permissions": "rp",
                    "Enabled": True,
                    "Hidden": False,
                    "Actions": {"config": {"view": "freebusy"}}})
            assert json.loads(answer)["Status"] == "success"
            self._sharing_api_json(
                "map", "enable", check=200, login="user:userpw",
                json_dict={"PathOrToken": path_shared})
            self._sharing_api_json(
                "map", "unhide", check=200, login="user:userpw",
                json_dict={"PathOrToken": path_shared})
            _status, _headers, answer = self.request(
                "GET", path_shared, check=200, login="user:userpw")
            assert "Hidden title" in answer
            assert "hidden-secret" in answer

    def test_sharing_api_token_freebusy_vevent(self) -> None:
        """Token format=vevent is busy VEVENTs and leaks nothing with only f."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "rights": {"type": "owner_only"}})
        path_cal = "/owner/cal-token-fb-vevent/"
        path_shared = "/user/cal-token-fb-vevent/"
        collection_path = "owner/cal-token-fb-vevent"
        self.mkcalendar(path_cal, login="owner:ownerpw")
        event = """\
BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Radicale//EN
BEGIN:VEVENT
UID:hidden-secret
SUMMARY:Hidden title
DESCRIPTION:Hidden details
LOCATION:Hidden place
ORGANIZER:mailto:hidden@example.com
ATTENDEE:mailto:hidden@example.com
CLASS:PRIVATE
DTSTART:20130901T160000Z
DTEND:20130901T170000Z
END:VEVENT
END:VCALENDAR
"""
        self.put(path_cal + "event.ics", event, login="owner:ownerpw")
        inside = datetime.datetime.now(datetime.timezone.utc).replace(
            hour=12, minute=0, second=0, microsecond=0)
        inside_end = inside + datetime.timedelta(hours=1)
        inside_start_text = inside.strftime("%Y%m%dT%H%M%SZ")
        inside_end_text = inside_end.strftime("%Y%m%dT%H%M%SZ")
        inside_event = """\
BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Radicale//EN
BEGIN:VEVENT
UID:inside-secret
SUMMARY:Inside secret
DESCRIPTION:Inside details
DTSTART:%s
DTEND:%s
END:VEVENT
END:VCALENDAR
""" % (inside_start_text, inside_end_text)
        self.put(path_cal + "inside.ics", inside_event, login="owner:ownerpw")
        window = "start=20130901T000000Z&end=20130902T000000Z"
        historic_uid = busy_event_uid(
            collection_path, "20130901T160000Z", "20130901T170000Z", "BUSY")
        inside_uid = busy_event_uid(
            collection_path, inside_start_text, inside_end_text, "BUSY")
        secrets = (
            "Hidden title", "Hidden details", "Hidden place",
            "hidden@example.com", "hidden-secret",
            "Inside secret", "Inside details", "inside-secret",
            "DESCRIPTION", "LOCATION", "ORGANIZER", "ATTENDEE",
            "PRIVATE", "FREEBUSY", "VFREEBUSY")

        def assert_busy(answer: str, headers: Union[dict, None],
                        uid: str, start: str, end: str) -> None:
            if headers is not None:
                assert headers["Content-Type"].startswith("text/calendar")
                assert "-busy.ics" in headers["Content-Disposition"]
                assert "-freebusy.ics" not in headers["Content-Disposition"]
            vcalendar = vobject.readOne(answer)
            assert "vfreebusy" not in vcalendar.contents
            components = vcalendar.contents["vevent"]
            assert len(components) == 1
            component = components[0]
            assert component.summary.value == "Busy"
            assert component.uid.value == uid
            assert component.transp.value == "OPAQUE"
            assert component.getChildValue("class") == "PUBLIC"
            assert component.dtstart.value.strftime("%Y%m%dT%H%M%SZ") == start
            assert component.dtend.value.strftime("%Y%m%dT%H%M%SZ") == end
            for secret in secrets:
                assert secret not in answer

        def make_token(permissions: str, actions: Union[dict, None] = None) -> str:
            json_dict: dict = {
                "PathMapped": path_cal,
                "Permissions": permissions,
                "Enabled": True,
            }
            if actions is not None:
                json_dict["Actions"] = actions
            _, _headers, answer = self._sharing_api_json(
                "token", "create", check=200, login="owner:ownerpw",
                json_dict=json_dict)
            parsed = json.loads(answer)
            assert parsed["Status"] == "success"
            return parsed["PathOrToken"]

        calendar_query = """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop>
        <D:getetag />
        <C:calendar-data />
    </D:prop>
    <C:filter>
        <C:comp-filter name="VCALENDAR">
            <C:comp-filter name="VEVENT" />
        </C:comp-filter>
    </C:filter>
</C:calendar-query>"""

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test vevent free-busy: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            _, _headers, answer = self._sharing_api_json(
                "all", "info", check=200, login="owner:ownerpw", json_dict={})
            assert json.loads(answer)["SupportedActions"]["config"]["format"] == "str"

            _, _headers, answer = self._sharing_api_json(
                "token", "create", check=400, login="owner:ownerpw", json_dict={
                    "PathMapped": path_cal,
                    "Permissions": "f",
                    "Enabled": True,
                    "Actions": {"config": {"format": "calendar"}}})
            for secret in secrets:
                assert secret not in answer

            token_f = make_token("f")
            _status, _headers, answer = self.request("GET", token_f, check=403)
            for secret in secrets:
                assert secret not in answer
            _status, headers, answer = self.request(
                "GET", token_f, check=200,
                QUERY_STRING="view=freebusy&format=vevent&" + window)
            assert_busy(answer, headers, historic_uid,
                        "20130901T160000Z", "20130901T170000Z")
            assert inside_uid not in answer
            _status, headers_again, answer_again = self.request(
                "GET", token_f, check=200,
                QUERY_STRING="view=freebusy&format=vevent&" + window)
            assert answer_again == answer
            assert headers_again["ETag"] == headers["ETag"]
            _status, head_headers, head_answer = self.request(
                "HEAD", token_f, check=200,
                QUERY_STRING="view=freebusy&format=vevent&" + window)
            assert head_answer == ""
            assert head_headers["ETag"] == headers["ETag"]
            _status, _headers, plain = self.request(
                "GET", token_f, check=200,
                QUERY_STRING="view=freebusy&" + window)
            assert plain == answer
            _status, _headers, answer = self.request(
                "GET", token_f + "event.ics", check=403,
                QUERY_STRING="view=freebusy&format=vevent&" + window)
            for secret in ("Hidden title", "hidden-secret"):
                assert secret not in answer
            _status, _headers, answer = self.request(
                "REPORT", token_f, calendar_query, check=403)
            for secret in ("Hidden title", "hidden-secret"):
                assert secret not in answer
            self.put(token_f + "new.ics", event, check=403)
            self.get(path_cal + "new.ics", check=404, login="owner:ownerpw")

            token_view = make_token(
                "f", {"config": {"view": "freebusy", "format": "vevent"}})
            _status, headers, answer = self.request("GET", token_view, check=200)
            assert_busy(answer, headers, inside_uid,
                        inside_start_text, inside_end_text)
            assert historic_uid not in answer
            assert "20130901T160000Z" not in answer
            _status, headers, answer = self.request(
                "GET", token_view, check=200, QUERY_STRING=window)
            assert_busy(answer, headers, historic_uid,
                        "20130901T160000Z", "20130901T170000Z")
            _status, headers, answer = self.request(
                "GET", token_view, check=200,
                QUERY_STRING="view=freebusy&" + window)
            assert_busy(answer, headers, historic_uid,
                        "20130901T160000Z", "20130901T170000Z")
            _status, headers, answer = self.request(
                "GET", token_view, check=200,
                QUERY_STRING="format=vfreebusy&" + window)
            assert headers["Content-Type"].startswith("text/calendar")
            assert "-freebusy.ics" in headers["Content-Disposition"]
            assert answer.count("BEGIN:VFREEBUSY") == 1
            assert "BEGIN:VEVENT" not in answer
            assert "FREEBUSY;FBTYPE=BUSY:20130901T160000Z/20130901T170000Z" in answer
            for secret in ("Hidden title", "hidden-secret"):
                assert secret not in answer
            _status, _headers, answer = self.request(
                "GET", token_view, check=400, QUERY_STRING="view=other")
            for secret in secrets:
                assert secret not in answer
            _status, _headers, answer = self.request(
                "GET", token_view, check=400, QUERY_STRING="format=calendar")
            for secret in secrets:
                assert secret not in answer
            self.request(
                "PUT", token_view + "new.ics", event, check=405,
                QUERY_STRING="view=freebusy&format=vevent")
            self.get(path_cal + "new.ics", check=404, login="owner:ownerpw")

            _, _headers, answer = self._sharing_api_json(
                "token", "update", check=200, login="owner:ownerpw", json_dict={
                    "PathOrToken": token_view,
                    "Actions": {"config": {
                        "format": sharing.SHARING_ACTIONS_DELETE_VALUE}}})
            assert json.loads(answer)["Status"] == "success"
            _status, headers, answer = self.request("GET", token_view, check=200)
            assert_busy(answer, headers, inside_uid,
                        inside_start_text, inside_end_text)

            token_format = make_token("rp", {"config": {"format": "vevent"}})
            _status, _headers, answer = self.request("GET", token_format, check=200)
            assert "Hidden title" in answer
            assert "hidden-secret" in answer
            _status, headers, answer = self.request(
                "GET", token_format, check=200,
                QUERY_STRING="view=freebusy&" + window)
            assert_busy(answer, headers, historic_uid,
                        "20130901T160000Z", "20130901T170000Z")

            _, _headers, answer = self._sharing_api_json(
                "map", "create", check=200, login="owner:ownerpw", json_dict={
                    "User": "user",
                    "PathMapped": path_cal,
                    "PathOrToken": path_shared,
                    "Permissions": "f",
                    "Enabled": True,
                    "Hidden": False,
                    "Actions": {"config": {
                        "view": "freebusy", "format": "vevent"}}})
            assert json.loads(answer)["Status"] == "success"
            self._sharing_api_json(
                "map", "enable", check=200, login="user:userpw",
                json_dict={"PathOrToken": path_shared})
            self._sharing_api_json(
                "map", "unhide", check=200, login="user:userpw",
                json_dict={"PathOrToken": path_shared})
            _status, _headers, answer = self.request(
                "GET", path_shared, check=403, login="user:userpw")
            for secret in ("Hidden title", "hidden-secret", "Inside secret"):
                assert secret not in answer
            _status, headers, answer = self.request(
                "GET", path_shared, check=200, login="user:userpw",
                QUERY_STRING="view=freebusy&format=vevent&" + window)
            assert_busy(answer, headers, historic_uid,
                        "20130901T160000Z", "20130901T170000Z")

    def test_sharing_api_map_freebusy(self) -> None:
        """An f share lists free-busy for calendars and not for address books."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "collection_by_map": "True"},
                        "rights": {"type": "owner_only"}})
        path_cal = "/owner/cal-f/"
        path_cal_shared = "/user/cal-f/"
        path_wf = "/owner/cal-wf/"
        path_wf_shared = "/user/cal-wf/"
        path_book = "/owner/book-f/"
        path_book_shared = "/user/book-f/"
        self.mkcalendar(path_cal, login="owner:ownerpw")
        self.mkcalendar(path_wf, login="owner:ownerpw")
        self.create_addressbook(path_book, login="owner:ownerpw")
        event = """\
BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Radicale//EN
BEGIN:VEVENT
UID:hidden-secret
SUMMARY:Hidden title
DTSTART:20130901T160000Z
DTEND:20130901T170000Z
END:VEVENT
END:VCALENDAR
"""
        card = """\
BEGIN:VCARD
VERSION:3.0
UID:contact-secret
FN:Hidden Person
N:Person;Hidden;;;
END:VCARD
"""
        self.put(path_cal + "event.ics", event, login="owner:ownerpw")
        self.put(path_book + "contact.vcf", card, login="owner:ownerpw")
        for path_mapped, path_shared, permissions in (
                (path_cal, path_cal_shared, "f"),
                (path_wf, path_wf_shared, "wf"),
                (path_book, path_book_shared, "f")):
            _, _headers, answer = self._sharing_api_json(
                "map", "create", check=200, login="owner:ownerpw", json_dict={
                    "User": "user",
                    "PathMapped": path_mapped,
                    "PathOrToken": path_shared,
                    "Permissions": permissions,
                    "Enabled": True,
                    "Hidden": False})
            assert json.loads(answer)["Status"] == "success"
            self._sharing_api_json(
                "map", "enable", check=200, login="user:userpw",
                json_dict={"PathOrToken": path_shared})
            self._sharing_api_json(
                "map", "unhide", check=200, login="user:userpw",
                json_dict={"PathOrToken": path_shared})

        propfind_body = """\
<?xml version="1.0" encoding="utf-8" ?>
<D:propfind xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop>
        <D:current-user-privilege-set />
        <D:supported-report-set />
    </D:prop>
</D:propfind>"""
        _status, responses = self.propfind(
            "/user/", propfind_body, login="user:userpw", HTTP_DEPTH="1")
        assert path_cal_shared in responses
        assert path_wf_shared in responses
        assert path_book_shared in responses

        def listed(path: str) -> tuple:
            response = responses[path]
            assert not isinstance(response, int)
            status, privileges_prop = response["D:current-user-privilege-set"]
            assert status == 200
            privileges = [
                xmlutils.make_human_tag(node.findall("*")[0].tag)
                for node in privileges_prop.findall(xmlutils.make_clark("D:privilege"))]
            status, reports_prop = response["D:supported-report-set"]
            assert status == 200
            reports = []
            for supported in reports_prop.findall(xmlutils.make_clark("D:supported-report")):
                reports.append(_supported_report_name(supported))
            return privileges, reports

        assert listed(path_cal_shared) == (
            ["C:read-free-busy"], ["C:free-busy-query"])
        assert listed(path_wf_shared) == (
            ["C:read-free-busy", "D:write-content"], ["C:free-busy-query"])
        assert listed(path_book_shared) == ([], [])

        status, _headers, answer = self.request(
            "GET", path_cal_shared, check=403, login="user:userpw")
        assert "Hidden title" not in answer
        assert "hidden-secret" not in answer
        status, _headers, answer = self.request(
            "PROPFIND", path_cal_shared, propfind_body, check=403,
            login="user:userpw", HTTP_DEPTH="1")
        assert "Hidden title" not in answer
        assert path_cal + "event.ics" not in answer
        self.propfind(path_book_shared, propfind_body, check=403, login="user:userpw")
        _status, direct = self.propfind(
            path_cal_shared, propfind_body, login="user:userpw")
        response = direct[path_cal_shared]
        assert not isinstance(response, int)
        _status, privileges_prop = response["D:current-user-privilege-set"]
        privileges = [
            xmlutils.make_human_tag(node.findall("*")[0].tag)
            for node in privileges_prop.findall(xmlutils.make_clark("D:privilege"))]
        assert privileges == ["C:read-free-busy"]
        self.put(path_cal_shared + "new.ics", event, check=403, login="user:userpw")
        self.get(path_cal + "new.ics", check=404, login="owner:ownerpw")
        status, _headers, answer = self.request(
            "PROPFIND", "/user/", propfind_body, login="user:userpw",
            HTTP_DEPTH="1", check=207)
        assert "Hidden title" not in answer
        assert "Hidden Person" not in answer
        assert "contact-secret" not in answer

        freebusy_query = """\
<?xml version="1.0" encoding="utf-8" ?>
<C:free-busy-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <C:time-range start="20130901T000000Z" end="20130902T000000Z"/>
</C:free-busy-query>"""
        status, headers, answer = self.request(
            "REPORT", path_cal_shared, freebusy_query, check=200, login="user:userpw")
        assert headers["Content-Type"].startswith("text/calendar")
        assert "FREEBUSY;FBTYPE=BUSY:20130901T160000Z/20130901T170000Z" in answer
        assert "Hidden title" not in answer
        assert "hidden-secret" not in answer
        status, _headers, answer = self.request(
            "REPORT", path_book_shared, freebusy_query, check=403, login="user:userpw")
        assert "Hidden Person" not in answer
        assert "BEGIN:VFREEBUSY" not in answer

        self.put(path_wf_shared + "event.ics", event, login="user:userpw")
        _status, responses = self.propfind(
            path_wf_shared, propfind_body, login="user:userpw")
        assert listed(path_wf_shared) == (
            ["C:read-free-busy", "D:write-content"], ["C:free-busy-query"])

    def test_sharing_api_map_report_access(self) -> None:
        """share-by-map API usage tests related to report."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        path_shared = "/user/calendar2-shared-by-owner.ics/"
        path_mapped = "/owner/calendar2.ics/"
        path_shared_item = os.path.join(path_shared, "event1.ics")
        path_mapped_item = os.path.join(path_mapped, "event1.ics")

        logging.info("\n*** prepare and test access")
        self.mkcalendar(path_mapped, login="owner:ownerpw")
        event = get_file_content("event1.ics")
        self.put(path_mapped_item, event, login="owner:ownerpw")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            # check GET
            logging.info("\n*** GET event as owner (init) -> ok")
            _, headers, answer = self.request("GET", path_mapped + "event1.ics", check=200, login="owner:ownerpw")

            # check REPORT as owner
            logging.info("\n*** REPORT collection owner -> ok")
            _, responses = self.report(path_mapped, """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop xmlns:D="DAV:">
        <D:getetag />
    </D:prop>
</C:calendar-query>""", login="owner:ownerpw")
            assert len(responses) == 1
            logging.info("response: %r", responses)
            response = responses[path_mapped_item]
            assert isinstance(response, dict)
            status, prop = response["D:getetag"]
            assert status == 200 and prop.text

            # create map
            logging.info("\n*** create map user/owner -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            # check REPORT as user
            logging.info("\n*** REPORT collection user -> 404")
            _, responses = self.report(path_shared, """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop xmlns:D="DAV:">
        <D:getetag />
    </D:prop>
</C:calendar-query>""", login="user:userpw", check=404)

            # enable map by user
            logging.info("\n*** enable map by user")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)

            # check GET as user
            logging.info("\n*** GET collection user -> ok")
            _, headers, answer = self.request("GET", path_shared, check=200, login="user:userpw")

            # check REPORT as user
            logging.info("\n*** REPORT collection user -> ok")
            _, responses = self.report(path_shared, """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop xmlns:D="DAV:">
        <D:getetag />
    </D:prop>
</C:calendar-query>""", login="user:userpw")
            assert len(responses) == 1
            logging.info("response: %r", responses)
            response = responses[path_shared_item]
            assert isinstance(response, dict)
            status, prop = response["D:getetag"]
            assert status == 200 and prop.text

            # check GET as user without trailing /
            logging.info("\n*** GET collection user (without trailing /) -> ok")
            _, headers, answer = self.request("GET", path_shared.removesuffix("/"), check=200, login="user:userpw")

            # check REPORT as user without trailing /
            logging.info("\n*** REPORT collection user (without trailing /) -> ok")
            _, responses = self.report(path_shared.removesuffix("/"), """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop xmlns:D="DAV:">
        <D:getetag />
    </D:prop>
</C:calendar-query>""", login="user:userpw")
            assert len(responses) == 1
            logging.info("response: %r", responses)
            response = responses[path_shared_item]
            assert isinstance(response, dict)
            status, prop = response["D:getetag"]
            assert status == 200 and prop.text

    def test_sharing_api_map_hidden(self) -> None:
        """share-by-map API usage tests related to report checking hidden."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        path_user_base = "/user/"
        path_mapped_base = "/owner/"
        path_user = path_user_base + "calendarRH.ics/"
        path_mapped = path_mapped_base + "calendarRH.ics/"
        path_mapped2 = path_mapped_base + "calendarRH2.ics/"
        path_shared = path_user_base + "calendarRH-shared-by-owner.ics/"
        path_mapped_item = os.path.join(path_mapped, "event1.ics")
        path_user_item = os.path.join(path_user, "event2.ics")

        logging.info("\n*** prepare and test access")
        self.mkcalendar(path_mapped, login="owner:ownerpw")
        event = get_file_content("event1.ics")
        self.put(path_mapped_item, event, login="owner:ownerpw")

        self.mkcalendar(path_mapped2, login="owner:ownerpw")

        self.mkcalendar(path_user, login="user:userpw")
        event = get_file_content("event2.ics")
        self.put(path_user_item, event, login="user:userpw")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            # check GET
            logging.info("\n*** GET event1 as owner -> 200")
            _, headers, answer = self.request("GET", path_mapped_item, check=200, login="owner:ownerpw")

            logging.info("\n*** GET event2 as user -> 200")
            _, headers, answer = self.request("GET", path_user_item, check=200, login="user:userpw")

            logging.info("\n*** GET collections as user -> 403")
            _, headers, answer = self.request("GET", path_user_base, check=403, login="user:userpw")

            # check PROPFIND as user
            logging.info("\n*** PROPFIND collection user -> ok")
            _, responses = self.propfind(path_user_base, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="user:userpw", HTTP_DEPTH="1")
            assert len(responses) == 2
            logging.info("response: %r", responses)
            response = responses[path_user]
            assert isinstance(response, dict)

            # create map
            logging.info("\n*** create map user/owner -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            # check PROPFIND as owner
            logging.info("\n*** PROPFIND collection owner -> ok")
            _, responses = self.propfind(path_mapped_base, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="owner:ownerpw", HTTP_DEPTH="1")
            assert len(responses) == 3
            logging.info("response: %r", responses)
            response = responses[path_mapped]
            assert isinstance(response, dict)
            response = responses[path_mapped2]
            assert isinstance(response, dict)

            # check PROPFIND as user
            logging.info("\n*** PROPFIND collection user -> ok")
            _, responses = self.propfind(path_user_base, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="user:userpw", HTTP_DEPTH="1")
            assert len(responses) == 2
            logging.info("response: %r", responses)
            response = responses[path_user]
            assert isinstance(response, dict)

            # enable map by user
            logging.info("\n*** enable map by user")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)

            # check PROPFIND as user
            logging.info("\n*** PROPFIND collection user -> ok")
            _, responses = self.propfind(path_user_base, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="user:userpw", HTTP_DEPTH="1")
            assert len(responses) == 2
            logging.info("response: %r", responses)
            response = responses[path_user]
            assert isinstance(response, dict)

            # unhide map by user
            logging.info("\n*** unhide map by user")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "unhide", check=200, login="user:userpw", json_dict=json_dict)

            # check PROPFIND as user
            logging.info("\n*** PROPFIND collection user -> ok (now 3 items)")
            _, responses = self.propfind(path_user_base, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="user:userpw", HTTP_DEPTH="1")
            assert len(responses) == 3
            logging.info("response: %r", responses)
            response = responses[path_user]
            assert isinstance(response, dict)
            response = responses[path_shared]
            assert isinstance(response, dict)

    def test_sharing_api_map_propfind_base(self) -> None:
        """share-by-map API usage tests related to propfind."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        path_shared = "/user/calendar-shared-by-owner.ics/"
        path_mapped = "/owner/calendar.ics/"

        logging.info("\n*** prepare and test access")
        self.mkcalendar(path_mapped, login="owner:ownerpw")
        event = get_file_content("event1.ics")
        path = os.path.join(path_mapped, "event1.ics")
        self.put(path, event, login="owner:ownerpw")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            # check GET
            logging.info("\n*** GET event as owner (init) -> ok")
            _, headers, answer = self.request("GET", path_mapped + "event1.ics", check=200, login="owner:ownerpw")

            # check PROPFIND as owner
            logging.info("\n*** PROPFIND collection owner -> ok")
            _, responses = self.propfind(path_mapped, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <prop>
        <current-user-principal />
    </prop>
</propfind>""", login="owner:ownerpw")
            logging.info("response: %r", responses)
            response = responses[path_mapped]
            assert not isinstance(response, int) and len(response) == 1
            status, prop = response["D:current-user-principal"]
            assert status == 200 and len(prop) == 1
            element = prop.find(xmlutils.make_clark("D:href"))
            assert element is not None and element.text == "/owner/"

            # create map
            logging.info("\n*** create map user/owner -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            # check PROPFIND as user
            logging.info("\n*** PROPFIND collection user -> 404")
            _, responses = self.propfind(path_shared, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <prop>
        <current-user-principal />
    </prop>
</propfind>""", login="user:userpw", check=404)

            # enable map by user
            logging.info("\n*** enable map by user")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)

            # check PROPFIND as user
            logging.info("\n*** PROPFIND collection user -> ok")
            _, responses = self.propfind(path_shared, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <prop>
        <current-user-principal />
        <owner />
    </prop>
</propfind>""", login="user:userpw", check=207)
            logging.info("response: %r", responses)
            response = responses[path_shared]
            assert not isinstance(response, int) and len(response) == 2
            status, prop = response["D:current-user-principal"]
            assert status == 200 and len(prop) == 1
            element = prop.find(xmlutils.make_clark("D:href"))
            assert element is not None and element.text == "/user/"
            status, prop = response["D:owner"]
            assert status == 200 and len(prop) == 0

    def test_sharing_api_map_proppatch_acl(self) -> None:
        """share-by-map API usage tests related to report."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        path_mapped = "/owner/calendarPP.ics/"
        path_shared_r = "/user/calendarPP-shared-by-owner-r.ics/"
        path_shared_w = "/user1/calendarPP-shared-by-owner-w.ics/"
        path_shared_rw = "/user2/calendarPP-shared-by-owner-rw.ics/"

        logging.info("\n*** prepare and test access")
        self.mkcalendar(path_mapped, login="owner:ownerpw")
        event = get_file_content("event1.ics")
        path = os.path.join(path_mapped, "event1.ics")
        self.put(path, event, login="owner:ownerpw")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            # check GET
            logging.info("\n*** GET event as owner (init) -> ok")
            _, headers, answer = self.request("GET", path_mapped + "event1.ics", check=200, login="owner:ownerpw")

            # check PROPFIND as owner
            logging.info("\n*** PROPFIND collection owner -> ok")
            _, responses = self.propfind(path_mapped, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <prop>
        <current-user-principal />
    </prop>
</propfind>""", login="owner:ownerpw")
            logging.info("response: %r", responses)
            response = responses[path_mapped]
            assert not isinstance(response, int) and len(response) == 1
            status, prop = response["D:current-user-principal"]
            assert status == 200 and len(prop) == 1
            element = prop.find(xmlutils.make_clark("D:href"))
            assert element is not None and element.text == "/owner/"

            # check PROPPATCH as owner
            logging.info("\n*** PROPPATCH collection owner -> ok")
            proppatch = get_file_content("proppatch_set_calendar_color.xml")
            _, responses = self.proppatch(path_mapped, proppatch, login="owner:ownerpw")
            logging.info("response: %r", responses)
            response = responses[path_mapped]
            assert not isinstance(response, int) and len(response) == 1
            status, prop = response["ICAL:calendar-color"]
            assert status == 200 and not prop.text

            # check PROPPATCH as user
            logging.info("\n*** PROPPATCH collection as user -> 404")
            proppatch = get_file_content("proppatch_remove_calendar_color.xml")
            _, responses = self.proppatch(path_shared_r, proppatch, login="user:userpw", check=404)
            _, responses = self.proppatch(path_shared_w, proppatch, login="user1:user1pw", check=404)
            _, responses = self.proppatch(path_shared_rw, proppatch, login="user2:user2pw", check=404)

            # create map
            logging.info("\n*** create map user/owner:r -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** create map user1/owner:w -> ok")
            json_dict = {}
            json_dict['User'] = "user1"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_w
            json_dict['Permissions'] = "w"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** create map user2/owner:rw -> ok")
            json_dict = {}
            json_dict['User'] = "user2"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_rw
            json_dict['Permissions'] = "rw"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            # check PROPPATCH as user
            logging.info("\n*** PROPPATCH collection as user -> 403")
            proppatch = get_file_content("proppatch_set_calendar_color.xml")
            _, responses = self.proppatch(path_shared_r, proppatch, login="user:userpw", check=404)
            _, responses = self.proppatch(path_shared_w, proppatch, login="user1:user1pw", check=404)
            _, responses = self.proppatch(path_shared_rw, proppatch, login="user2:user2pw", check=404)

            # enable map by user
            logging.info("\n*** enable map by user")
            json_dict = {}
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)

            logging.info("\n*** enable map by user1")
            json_dict = {}
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_w
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user1:user1pw", json_dict=json_dict)

            logging.info("\n*** enable map by user2")
            json_dict = {}
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_rw
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user2:user2pw", json_dict=json_dict)

            # check PROPPATCH as user
            proppatch = get_file_content("proppatch_remove_calendar_color.xml")
            logging.info("\n*** PROPPATCH collection as user:r -> 403")
            _, responses = self.proppatch(path_shared_r, proppatch, login="user:userpw", check=403)

            logging.info("\n*** PROPPATCH collection as user:w -> ok")
            _, responses = self.proppatch(path_shared_w, proppatch, login="user1:user1pw")
            logging.info("response: %r", responses)

            logging.info("\n*** PROPPATCH collection as user:rw -> ok")
            _, responses = self.proppatch(path_shared_rw, proppatch, login="user2:user2pw")
            logging.info("response: %r", responses)

            # check PROPFIND as owner
            logging.info("\n*** PROPFIND collection owner -> ok")
            _, responses = self.propfind(path_mapped, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <prop>
        <current-user-principal />
    </prop>
</propfind>""", login="owner:ownerpw")
            logging.info("response: %r", responses)
            response = responses[path_mapped]
            assert not isinstance(response, int) and len(response) == 1
            status, prop = response["D:current-user-principal"]
            assert status == 200 and len(prop) == 1
            element = prop.find(xmlutils.make_clark("D:href"))
            assert element is not None and element.text == "/owner/"
            assert "ICAL:calendar-color" not in response

    def test_sharing_api_map_move(self) -> None:
        """share-by-map API usage tests related to MOVE."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        path_user = "/user/calendarM.ics/"
        path_mapped1 = "/owner/calendar1M.ics/"
        path_mapped1r = "/owner/calendar1MR.ics/"
        path_mapped2 = "/owner/calendar2M.ics/"
        path_shared1_r = "/user/calendar1M-shared-by-owner-r.ics/"
        path_shared1_rw = "/user/calendar1M-shared-by-owner-rw.ics/"
        path_shared2_rw = "/user/calendar2M-shared-by-owner-rw.ics/"

        logging.info("\n*** prepare and test access")
        self.mkcalendar(path_mapped1, login="owner:ownerpw")
        event = get_file_content("event1.ics")
        self.put(os.path.join(path_mapped1, "event1.ics"), event, login="owner:ownerpw")

        self.mkcalendar(path_mapped1r, login="owner:ownerpw")

        self.mkcalendar(path_mapped2, login="owner:ownerpw")
        event = get_file_content("event2.ics")
        self.put(os.path.join(path_mapped2, "event2.ics"), event, login="owner:ownerpw")

        self.mkcalendar(path_user, login="user:userpw")
        event = get_file_content("event3.ics")
        self.put(os.path.join(path_user, "event3.ics"), event, login="user:userpw")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            # check GET as owner
            logging.info("\n*** GET mapped1/event1 as owner (init) -> ok")
            _, headers, answer = self.request("GET", os.path.join(path_mapped1, "event1.ics"), check=200, login="owner:ownerpw")

            logging.info("\n*** GET mapped2/event2 as owner (init) -> ok")
            _, headers, answer = self.request("GET", os.path.join(path_mapped2, "event2.ics"), check=200, login="owner:ownerpw")

            # check MOVE as owner
            logging.info("\n*** MOVE event1 to mapped2 as owner -> ok")
            self.request("MOVE", os.path.join(path_mapped1, "event1.ics"), check=201,
                         login="owner:ownerpw",
                         HTTP_DESTINATION="http://127.0.0.1/"+os.path.join(path_mapped2, "event1.ics"))

            logging.info("\n*** GET mapped2/event1 as owner (after move) -> ok")
            _, headers, answer = self.request("GET", os.path.join(path_mapped2, "event1.ics"), check=200, login="owner:ownerpw")

            # check GET as user
            logging.info("\n*** GET event1 as user -> 404")
            _, headers, answer = self.request("GET", os.path.join(path_shared1_r, "event1.ics"), check=404, login="user:userpw")

            logging.info("\n*** GET event2 as user -> 404")
            _, headers, answer = self.request("GET", os.path.join(path_shared2_rw, "event2.ics"), check=404, login="user:userpw")

            # create map
            logging.info("\n*** create map user/owner:r -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped1r
            json_dict['PathOrToken'] = path_shared1_r
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** create map user/owner:rw -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped1
            json_dict['PathOrToken'] = path_shared1_rw
            json_dict['Permissions'] = "rw"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** create map user/owner:rw -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped2
            json_dict['PathOrToken'] = path_shared2_rw
            json_dict['Permissions'] = "rw"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            # check MOVE as user
            logging.info("\n*** MOVE event1 of shared1 to shared2 as user -> 404 (not enabled)")
            self.request("MOVE", os.path.join(path_shared1_r, "event1.ics"), check=404,
                         login="user:userpw",
                         HTTP_DESTINATION="http://127.0.0.1/"+os.path.join(path_shared2_rw, "event1.ics"))

            logging.info("\n*** MOVE event1 of shared2 to shared1 as user -> 404 (not enabled)")
            self.request("MOVE", os.path.join(path_shared2_rw, "event1.ics"), check=404,
                         login="user:userpw",
                         HTTP_DESTINATION="http://127.0.0.1/"+os.path.join(path_shared1_r, "event1.ics"))

            # enable map by user
            logging.info("\n*** enable map shared1_r by user")
            json_dict = {}
            json_dict['PathMapped'] = path_mapped1r
            json_dict['PathOrToken'] = path_shared1_r
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)

            logging.info("\n*** enable map shared1_rw by user")
            json_dict = {}
            json_dict['PathMapped'] = path_mapped1
            json_dict['PathOrToken'] = path_shared1_rw
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)

            logging.info("\n*** enable map shared2_rw by user")
            json_dict = {}
            json_dict['PathMapped'] = path_mapped2
            json_dict['PathOrToken'] = path_shared2_rw
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)

            # check GET as user
            logging.info("\n*** GET event1 as user -> 404")
            _, headers, answer = self.request("GET", os.path.join(path_shared1_r, "event1.ics"), check=404, login="user:userpw")

            logging.info("\n*** GET event1 as user -> 404")
            _, headers, answer = self.request("GET", os.path.join(path_shared1_rw, "event1.ics"), check=404, login="user:userpw")

            logging.info("\n*** GET event1 as user -> ok")
            _, headers, answer = self.request("GET", os.path.join(path_shared2_rw, "event1.ics"), check=200, login="user:userpw")

            # check MOVE as user between shares
            logging.info("\n*** MOVE event1 of shared1_r to shared2_rw as user -> 403 (not permitted to move from r)")
            self.request("MOVE", os.path.join(path_shared1_r, "event1.ics"), check=403,
                         login="user:userpw",
                         HTTP_DESTINATION="http://127.0.0.1/"+os.path.join(path_shared2_rw, "event1.ics"))

            logging.info("\n*** MOVE event1 of shared2_rw to shared1_r as user -> 403 (not permitted to move to r)")
            self.request("MOVE", os.path.join(path_shared2_rw, "event1.ics"), check=403,
                         login="user:userpw",
                         HTTP_DESTINATION="http://127.0.0.1/"+os.path.join(path_shared1_r, "event1.ics"))

            logging.info("\n*** MOVE event1 of shared1_rw to shared2_rw as user -> 404 (already moved by owner)")
            self.request("MOVE", os.path.join(path_shared1_rw, "event1.ics"), check=404,
                         login="user:userpw",
                         HTTP_DESTINATION="http://127.0.0.1/"+os.path.join(path_shared2_rw, "event1.ics"))

            logging.info("\n*** MOVE event1 of shared2_rw to shared1_rw as user -> 201")
            self.request("MOVE", os.path.join(path_shared2_rw, "event1.ics"), check=201,
                         login="user:userpw",
                         HTTP_DESTINATION="http://127.0.0.1/"+os.path.join(path_shared1_rw, "event1.ics"))

            # check GET as user
            logging.info("\n*** GET event1 from r as user -> 404")
            _, headers, answer = self.request("GET", os.path.join(path_shared1_r, "event1.ics"), check=404, login="user:userpw")

            logging.info("\n*** GET event1 from 1/rw as user -> ok")
            _, headers, answer = self.request("GET", os.path.join(path_shared1_rw, "event1.ics"), check=200, login="user:userpw")

            logging.info("\n*** GET event1 from 2/rw as user -> 404")
            _, headers, answer = self.request("GET", os.path.join(path_shared2_rw, "event1.ics"), check=404, login="user:userpw")

            # check MOVE as user between shares and own calendar
            logging.info("\n*** GET event3 as user -> 200")
            _, headers, answer = self.request("GET", os.path.join(path_user, "event3.ics"), check=200, login="user:userpw")

            logging.info("\n*** GET event3 as user from shared2_rw -> 404")
            _, headers, answer = self.request("GET", os.path.join(path_shared2_rw, "event3.ics"), check=404, login="user:userpw")

            logging.info("\n*** MOVE event3 of own to shared2_rw as user -> 201")
            self.request("MOVE", os.path.join(path_user, "event3.ics"), check=201,
                         login="user:userpw",
                         HTTP_DESTINATION="http://127.0.0.1/"+os.path.join(path_shared2_rw, "event3.ics"))

            logging.info("\n*** GET event3 as user from shared2_rw -> 200")
            _, headers, answer = self.request("GET", os.path.join(path_shared2_rw, "event3.ics"), check=200, login="user:userpw")

            logging.info("\n*** GET event3 as user -> 404")
            _, headers, answer = self.request("GET", os.path.join(path_user, "event3.ics"), check=404, login="user:userpw")

            logging.info("\n*** MOVE event3 to own from shared2_rw as user -> 201")
            self.request("MOVE", os.path.join(path_shared2_rw, "event3.ics"), check=201,
                         login="user:userpw",
                         HTTP_DESTINATION="http://127.0.0.1/"+os.path.join(path_user, "event3.ics"))

    def test_sharing_api_map_move_collection(self) -> None:
        """A shared collection can not be moved by the user it is shared to."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "collection_by_map": "True"},
                        "rights": {"type": "owner_only"}})
        path_owner = "/owner/calendar.ics/"
        path_shared = "/user/calendar-shared.ics/"
        self.mkcalendar(path_owner, login="owner:ownerpw")
        self.put(path_owner + "event1.ics", get_file_content("event1.ics"),
                 login="owner:ownerpw")
        json_dict = {'User': "user", 'PathMapped': path_owner,
                     'PathOrToken': path_shared, 'Permissions': "rw",
                     'Enabled': True, 'Hidden': False}
        self._sharing_api_json("map", "create", check=200,
                               login="owner:ownerpw", json_dict=json_dict)
        json_dict = {'PathMapped': path_owner, 'PathOrToken': path_shared}
        self._sharing_api_json("map", "enable", check=200,
                               login="user:userpw", json_dict=json_dict)
        self.request("MOVE", path_shared, check=403, login="user:userpw",
                     HTTP_DESTINATION="http://127.0.0.1/user/stolen.ics/")
        self.get("/user/stolen.ics/", check=404, login="user:userpw")
        self.get(path_owner + "event1.ics", login="owner:ownerpw")

    def test_sharing_api_update(self) -> None:
        """sharing API usage tests related to update."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "False",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            path_mapped1 = "/owner/calendar1U-" + db_type + ".ics/"
            path_mapped2 = "/owner/calendar2U-" + db_type + ".ics/"
            path_shared1 = "/user/calendar1U-shared-by-owner-" + db_type + ".ics/"

            logging.info("\n*** prepare and test access")
            self.mkcalendar(path_mapped1, login="owner:ownerpw")
            event = get_file_content("event1.ics")
            self.put(os.path.join(path_mapped1, "event1.ics"), event, login="owner:ownerpw")

            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            # check GET as owner
            logging.info("\n*** GET mapped1 as owner (init) -> 200")
            _, headers, answer = self.request("GET", path_mapped1, check=200, login="owner:ownerpw")

            logging.info("\n*** GET shared1 as user (init) -> 404")
            _, headers, answer = self.request("GET", path_shared1, check=404, login="user:userpw")

            logging.info("\n*** create map user/owner:w -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped1
            json_dict['PathOrToken'] = path_shared1
            json_dict['Permissions'] = "w"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** GET shared1 as user (still not enabled by user) -> 404")
            _, headers, answer = self.request("GET", path_shared1, check=404, login="user:userpw")

            # enable map by user
            logging.info("\n*** enable map shared1 by user")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped1
            json_dict['PathOrToken'] = path_shared1
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)

            logging.info("\n*** list/all (json->text)")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")
            assert "Status='success'" in answer
            assert "Lines=1" in answer

            logging.info("\n*** list/all (json->csv)")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/csv")
            assert "Status='success'" not in answer
            assert "Lines=1" not in answer

            # read collection
            logging.info("\n*** GET shared1 as user (no read permissions set by owner) -> 403")
            _, headers, answer = self.request("GET", path_shared1, check=403, login="user:userpw")

            # update map
            logging.info("\n*** update map user/owner:r -> ok")
            json_dict = {}
            json_dict['PathMapped'] = path_mapped1
            json_dict['PathOrToken'] = path_shared1
            json_dict['Permissions'] = "r"
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** list/all (json->csv)")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/csv")
            assert "Status='success'" not in answer
            assert "Lines=1" not in answer

            # read collection
            logging.info("\n*** GET shared1 as user (read permissions set by owner) -> 200")
            _, headers, answer = self.request("GET", path_shared1, check=200, login="user:userpw")

            # update map
            logging.info("\n*** update map user/owner:path_mapped2 not permitted (as not supported) -> 403")
            json_dict = {}
            json_dict['PathMapped'] = path_mapped2
            json_dict['PathOrToken'] = path_shared1
            _, headers, answer = self._sharing_api_json("map", "update", check=403, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** create mapped2 collection")
            self.mkcalendar(path_mapped2, login="owner:ownerpw")
            event = get_file_content("event2.ics")
            self.put(os.path.join(path_mapped2, "event2.ics"), event, login="owner:ownerpw")

            # read collection
            logging.info("\n*** GET shared1 as user (path now matching) -> 200")
            _, headers, answer = self.request("GET", path_shared1, check=200, login="user:userpw")

            # cleanup
            logging.info("\n*** delete collection -> 409 (still in use)")
            self.delete(path_mapped1, login="owner:ownerpw", check=409)

            # delete map
            logging.info("\n*** delete map user/owner:path_mapped2 -> ok")
            json_dict = {}
            json_dict['PathMapped'] = path_mapped2
            json_dict['PathOrToken'] = path_shared1
            _, headers, answer = self._sharing_api_json("map", "delete", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            # cleanup
            logging.info("\n*** delete collection -> 200")
            self.delete(path_mapped2, login="owner:ownerpw")

    def test_sharing_api_list_filter(self) -> None:
        """sharing API usage tests related to update."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "False",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})
        json_dict: dict

        path_user1 = "/user1/calendarLFu1.ics/"
        path_user2 = "/user2/calendarLFu2.ics/"
        path_user1_shared1 = "/user1/calendarLFo1-shared.ics/"
        path_user1_shared2 = "/user1/calendarLFo2-shared.ics/"
        path_user2_shared1 = "/user2/calendarLFo1-shared.ics/"
        path_owner1 = "/owner1/calendarLFo1.ics/"
        path_owner2 = "/owner2/calendarLFo2.ics/"

        logging.info("\n*** prepare")
        self.mkcalendar(path_owner1, login="owner1:owner1pw")
        self.mkcalendar(path_owner2, login="owner2:owner2pw")
        self.mkcalendar(path_user1, login="user1:user1pw")
        self.mkcalendar(path_user2, login="user2:user2pw")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            # list current
            logging.info("\n*** list owner1 -> empty")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner1:owner1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "not-found"

            logging.info("\n*** list owner2 -> empty")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner2:owner2pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "not-found"

            logging.info("\n*** list user1 -> empty")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user1:user1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "not-found"

            logging.info("\n*** list user2 -> empty")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user2:user2pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "not-found"

            # create map#1
            logging.info("\n*** create map user1/owner1 -> ok")
            json_dict = {}
            json_dict['User'] = "user1"
            json_dict['PathMapped'] = path_owner1
            json_dict['PathOrToken'] = path_user1_shared1
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** list owner1")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner1:owner1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1

            logging.info("\n*** list user1")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user1:user1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1

            # create map#2
            logging.info("\n*** create map user1/owner2 -> ok")
            json_dict = {}
            json_dict['User'] = "user1"
            json_dict['PathMapped'] = path_owner2
            json_dict['PathOrToken'] = path_user1_shared2
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner2:owner2pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** list user1 -> 2 entries")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user1:user1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 2

            # create map#3
            logging.info("\n*** create map user2/owner1 -> ok")
            json_dict = {}
            json_dict['User'] = "user2"
            json_dict['PathMapped'] = path_owner1
            json_dict['PathOrToken'] = path_user2_shared1
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** list owner1 -> 2 entries")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner1:owner1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 2

            logging.info("\n*** list user1 filter for PathMapped -> 1 entries")
            json_dict = {}
            json_dict['PathMapped'] = path_owner1
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user1:user1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1

            logging.info("\n*** list user1 filter for PathShared -> 1 entries")
            json_dict = {}
            json_dict['PathOrToken'] = path_user1_shared1
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user1:user1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1

    def test_sharing_api_create_conflict(self) -> None:
        """sharing API usage tests related to conflicts."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "False",
                                    "rights_rule_doesnt_match_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        rights_file_path = os.path.join(self.colpath, "rights")
        with open(rights_file_path, "w") as f:
            f.write("""\
[user1]
user: user1
collection: {user}(/.*)?
permissions: RrWw
[user2]
user: user2
collection: {user}(/.*)?
permissions: RrWwl
[default]
user: .+
collection: {user}(/.*)?
permissions: RrWw
[default-collection]
user: .+
collection: .+
permissions: RrWw
""")
        self.configure({"rights": {"file": rights_file_path}})

        json_dict: dict

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            path_user1 = "/user1/calendarCCu1" + db_type + ".ics/"
            path_user2 = "/user2/calendarCCu2" + db_type + ".ics/"
            path_user1_shared1 = "/user1/calendarCCo1-shared" + db_type + ".ics/"
            path_user2_shared1 = "/user2/calendarCCo1-shared" + db_type + ".ics/"
            path_owner1 = "/owner1/calendarCCo1" + db_type + ".ics/"
            path_owner2 = "/owner2/calendarCCo2" + db_type + ".ics/"

            logging.info("\n*** prepare")
            self.mkcalendar(path_owner1, login="owner1:owner1pw")
            self.mkcalendar(path_owner2, login="owner2:owner2pw")
            self.mkcalendar(path_user1, login="user1:user1pw")
            self.mkcalendar(path_user2, login="user2:user2pw")

            # create calendar a 2nd time
            logging.info("\n*** mkcalendar user2 -> conflict")
            self.mkcalendar(path_user2, login="user2:user2pw", check=409)

            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            # owner_only
            self.configure({"rights": {"type": "owner_only"}})

            # create map
            logging.info("\n*** create map user1/owner1 -> ok")
            json_dict = {}
            json_dict['User'] = "user1"
            json_dict['PathMapped'] = path_owner1
            json_dict['PathOrToken'] = path_user1_shared1
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** mkcalendar as user1 for user1/shared1 -> conflict")
            self.mkcalendar(path_user1_shared1, login="user1:user1pw", check=409)

            # create map
            logging.info("\n*** create map user2/owner1 -> ok")
            json_dict = {}
            json_dict['User'] = "user2"
            json_dict['PathMapped'] = path_owner1
            json_dict['PathOrToken'] = path_user2_shared1
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** mkcol as user2 for user2/shared1 -> conflict")
            self.mkcalendar(path_user2_shared1, login="user2:user2pw", check=409)

            # create map
            logging.info("\n*** create map user2/owner2 -> 409")
            json_dict = {}
            json_dict['User'] = "user2"
            json_dict['PathMapped'] = path_owner1
            json_dict['PathOrToken'] = path_user2
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=409, login="owner1:owner1pw", json_dict=json_dict)

            # from_file
            self.configure({"rights": {"type": "from_file"}})

            logging.info("\n*** mkcalendar as user2 for user2/shared1 with rights from file -> backmapped, not permitted (r/o share)")
            self.mkcalendar(path_user2_shared1, login="user2:user2pw", check=409)

            logging.info("\n*** mkcol as user2 for user2/shared1 with rights from file -> backmapped, not permitted (r/o share)")
            self.mkcol(path_user2_shared1, login="user2:user2pw", check=409)

            logging.info("\n*** mkcalendar as user1 for user2/shared1 with rights from file -> permitted as back-mapped via share")
            self.mkcalendar(path_user2_shared1, login="user1:user1pw", check=201)

            logging.info("\n*** mkcalendar as user2 for user1/shared1 with rights from file -> permitted as back-mapped via share")
            self.mkcol(path_user1_shared1, login="user2:user2pw", check=201)

            logging.info("\n*** proppatch as user1 for user1/shared1 with rights from file -> permitted")
            self._proppatch_calendar_color(path_user1_shared1, login="user1:user1pw", color="#AAAAAA")

            logging.info("\n*** proppatch as user2 for user2/shared1 with rights from file -> not permitted")
            self._proppatch_calendar_color(path_user2_shared1, login="user2:user2pw", color="#AAAAAA", check=403)

    def test_sharing_api_permissions_global(self) -> None:
        """sharing API usage tests related to global permissions."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "False",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})
        json_dict: dict

        path_user1 = "/user1/calendarPGu1.ics/"
        path_owner1 = "/owner1/calendarPGo1.ics/"

        logging.info("\n*** prepare")
        self.mkcalendar(path_owner1, login="owner1:owner1pw")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            # create map
            json_dict = {}
            json_dict['User'] = "user1"
            json_dict['PathMapped'] = path_owner1
            json_dict['PathOrToken'] = path_user1

            logging.info("\n*** create map user1/owner1 but globally disabled -> 403")
            self.configure({"sharing": {"permit_create_map": "False"}})
            _, headers, answer = self._sharing_api_json("map", "create", check=403, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create map user1/owner1 but globally enabled -> 200")
            self.configure({"sharing": {"permit_create_map": "True"}})
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)

            # create token
            json_dict = {}
            json_dict['User'] = "user1"
            json_dict['PathMapped'] = path_owner1

            logging.info("\n*** create token owner1 but globally disabled -> 403")
            self.configure({"sharing": {"permit_create_token": "False"}})
            _, headers, answer = self._sharing_api_json("token", "create", check=403, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create token owner1 but globally enabled -> 200")
            self.configure({"sharing": {"permit_create_token": "True"}})
            _, headers, answer = self._sharing_api_json("token", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)

    @pytest.mark.skipif(not pathutils.path_is_collision_free_case_sensitive(tempfile.mkdtemp()), reason="TEMP is not case sensitive")
    def test_sharing_api_permissions_rights(self) -> None:
        """sharing API usage tests related to rights permissions."""
        rights_file_path = os.path.join(self.colpath, "rights")
        with open(rights_file_path, "w") as f:
            f.write("""\
[default-collection]
user: .+
collection: {user}
permissions: RrWw
[owner1-T]
user: owner1
collection: {user}/cal-T(/.*)?
permissions: RrWwT
[owner1-t]
user: owner1
collection: {user}/cal-t(/.*)?
permissions: RrWwt
[owner1-M]
user: owner1
collection: {user}/cal-M(/.*)?
permissions: RrWwM
[owner1-m]
user: owner1
collection: {user}/cal-m(/.*)?
permissions: RrWwm
[owner1-P]
user: owner1
collection: {user}/cal-P(/.*)?
permissions: RrWwP
[owner1-p]
user: owner1
collection: {user}/cal-p(/.*)?
permissions: RrWwp
[default]
user: .+
collection: {user}(/.*)?
permissions: RrWw""")

        self.configure({"rights": {"file": rights_file_path}})
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "rights_rule_doesnt_match_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "from_file"}})

        json_dict: dict

        path_user1 = "/user1/calendarPGu1.ics/"
        path_owner1_T = "/owner1/cal-T/"
        path_owner1_t = "/owner1/cal-t/"
        path_owner1_M = "/owner1/cal-M/"
        path_owner1_m = "/owner1/cal-m/"
        path_owner1_P = "/owner1/cal-P/"
        path_owner1_p = "/owner1/cal-p/"

        logging.info("\n*** prepare")
        self.mkcalendar(path_owner1_T, login="owner1:owner1pw")
        self.mkcalendar(path_owner1_t, login="owner1:owner1pw")
        self.mkcalendar(path_owner1_M, login="owner1:owner1pw")
        self.mkcalendar(path_owner1_m, login="owner1:owner1pw")
        self.mkcalendar(path_owner1_P, login="owner1:owner1pw")
        self.mkcalendar(path_owner1_p, login="owner1:owner1pw")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            # create map
            json_dict = {}
            json_dict['User'] = "user1"
            json_dict['PathOrToken'] = path_user1

            logging.info("\n*** create map user1/owner1, globally disabled")
            self.configure({"sharing": {"permit_create_map": "False"}})

            logging.info("\n*** create map user1/owner1, globally disabled / granted M -> 200")
            json_dict['PathMapped'] = path_owner1_M
            json_dict['PathOrToken'] = path_user1.replace(".ics", "M" + db_type + ".ics")
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** delete map user1/owner1, globally disabled / granted M -> 200")
            json_dict['PathMapped'] = path_owner1_M
            json_dict['PathOrToken'] = path_user1.replace(".ics", "M" + db_type + ".ics")
            _, headers, answer = self._sharing_api_json("map", "delete", check=200, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create map user1/owner1, globally disabled / ignore m -> 403")
            json_dict['PathMapped'] = path_owner1_m
            json_dict['PathOrToken'] = path_user1.replace(".ics", "m" + db_type + ".ics")
            _, headers, answer = self._sharing_api_json("map", "create", check=403, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create map user1/owner1, globally enabled")
            self.configure({"sharing": {"permit_create_map": "True"}})

            logging.info("\n*** create map user1/owner1, globally enabled / not granted m -> 403")
            json_dict['PathMapped'] = path_owner1_m
            json_dict['PathOrToken'] = path_user1.replace(".ics", "eM-uc" + db_type + ".ics")
            _, headers, answer = self._sharing_api_json("map", "create", check=403, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create map user1/owner1, globally enabled / ignore M -> 200")
            json_dict['PathMapped'] = path_owner1_M
            json_dict['PathOrToken'] = path_user1.replace(".ics", "M" + db_type + ".ics")
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)

            # create token
            json_dict = {}

            logging.info("\n*** create token owner1, globally disabled")
            self.configure({"sharing": {"permit_create_token": "False"}})

            logging.info("\n*** create token owner1, globally disabled / granted T -> 200")
            json_dict['PathMapped'] = path_owner1_T
            _, headers, answer = self._sharing_api_json("token", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create token owner1, globally disabled / ignore t -> 403")
            json_dict['PathMapped'] = path_owner1_t
            _, headers, answer = self._sharing_api_json("token", "create", check=403, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create token owner1, globally enabled")
            self.configure({"sharing": {"permit_create_token": "True"}})

            logging.info("\n*** create token owner1, globally enabled / ignore T -> 200")
            json_dict['PathMapped'] = path_owner1_T
            _, headers, answer = self._sharing_api_json("token", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create token owner1, globally enabled / not granted t -> 403")
            json_dict['PathMapped'] = path_owner1_t
            _, headers, answer = self._sharing_api_json("token", "create", check=403, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** check PROPFIND privileges list on collections directly: RADICALE:share-token T (permit=True)")
            privileges_T = self._propfind_privileges(path_owner1_T, login="owner1:owner1pw")
            assert "RADICALE:share-token" in privileges_T

            logging.info("\n*** check PROPFIND privileges list on collections directly: RADICALE:share-token t (permit=True)")
            privileges_t = self._propfind_privileges(path_owner1_t, login="owner1:owner1pw")
            assert "RADICALE:share-token" not in privileges_t

            logging.info("\n*** check PROPFIND privileges list on collections directly: RADICALE:share-token * (permit=True)")
            privileges_p = self._propfind_privileges(path_owner1_p, login="owner1:owner1pw")
            assert "RADICALE:share-token" in privileges_p

            logging.info("\n*** check PROPFIND privileges list on collections directly: RADICALE:share-map M (permit=True)")
            privileges_M = self._propfind_privileges(path_owner1_M, login="owner1:owner1pw")
            assert "RADICALE:share-map" in privileges_M

            logging.info("\n*** check PROPFIND privileges list on collections directly: RADICALE:share-map m (permit=True)")
            privileges_m = self._propfind_privileges(path_owner1_m, login="owner1:owner1pw")
            assert "RADICALE:share-map" not in privileges_m

            logging.info("\n*** check PROPFIND privileges list on collections directly: RADICALE:share-map * (permit=True)")
            privileges_t = self._propfind_privileges(path_owner1_t, login="owner1:owner1pw")
            assert "RADICALE:share-map" in privileges_t

            self.configure({"sharing": {"permit_create_token": "False", "permit_create_map": "False"}})

            logging.info("\n*** check PROPFIND privileges list on collections directly: RADICALE:share-token T (permit=False)")
            privileges_T = self._propfind_privileges(path_owner1_T, login="owner1:owner1pw")
            assert "RADICALE:share-token" in privileges_T

            logging.info("\n*** check PROPFIND privileges list on collections directly: RADICALE:share-token t (permit=False)")
            privileges_t = self._propfind_privileges(path_owner1_t, login="owner1:owner1pw")
            assert "RADICALE:share-token" not in privileges_t

            logging.info("\n*** check PROPFIND privileges list on collections directly: RADICALE:share-token * (permit=False)")
            privileges_t = self._propfind_privileges(path_owner1_t, login="owner1:owner1pw")
            assert "RADICALE:share-token" not in privileges_t

            logging.info("\n*** check PROPFIND privileges list on collections directly: RADICALE:share-map M (permit=False)")
            privileges_M = self._propfind_privileges(path_owner1_M, login="owner1:owner1pw")
            assert "RADICALE:share-map" in privileges_M

            logging.info("\n*** check PROPFIND privileges list on collections directly: RADICALE:share-map m (permit=False)")
            privileges_m = self._propfind_privileges(path_owner1_m, login="owner1:owner1pw")
            assert "RADICALE:share-map" not in privileges_m

            logging.info("\n*** check PROPFIND privileges list on collections directly: RADICALE:share-map * (permit=False)")
            privileges_t = self._propfind_privileges(path_owner1_t, login="owner1:owner1pw")
            assert "RADICALE:share-map" not in privileges_t

            # continue
            self.configure({"sharing": {"permit_create_token": "True", "permit_create_map": "True"}})

            logging.info("\n*** check PROPFIND privileges list on collections directly by owner")
            privileges_P = self._propfind_privileges(path_owner1_P, login="owner1:owner1pw")
            assert "D:write-properties" in privileges_P

            privileges_p = self._propfind_privileges(path_owner1_p, login="owner1:owner1pw")
            assert "D:write-properties" in privileges_p

            logging.info("\n*** check PROPFIND privileges list on collections directly by user")

            logging.info("\n*** create map user1/owner1 P -> 200")
            path_share = path_user1.replace(".ics", "P" + db_type + ".ics")
            json_dict = {}
            json_dict['PathMapped'] = path_owner1_P
            json_dict['Hidden'] = False
            json_dict['Enabled'] = True
            json_dict['User'] = "user1"
            json_dict['Permissions'] = "r"
            json_dict['PathOrToken'] = path_share
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user1:user1pw", json_dict=json_dict)
            _, headers, answer = self._sharing_api_json("map", "unhide", check=200, login="user1:user1pw", json_dict=json_dict)

            logging.info("\n*** check PROPFIND privileges list on collections directly by user: rights=P r (permit_properties_overlay=False)")
            self.configure({"sharing": {"permit_properties_overlay": "False"}})
            privileges_P = self._propfind_privileges(path_share, login="user1:user1pw")
            assert "D:write-properties" in privileges_P

            logging.info("\n*** check PROPFIND privileges list on collections directly by user: r (permit_properties_overlay=True)")
            self.configure({"sharing": {"permit_properties_overlay": "True"}})
            privileges_P = self._propfind_privileges(path_share, login="user1:user1pw")
            assert "D:write-properties" in privileges_P

            logging.info("\n*** update map with illegal combination pP")
            json_dict = {}
            json_dict['PathMapped'] = path_owner1_P
            json_dict['PathOrToken'] = path_share
            json_dict['User'] = "user1"
            json_dict['Permissions'] = "rpP"
            _, headers, answer = self._sharing_api_json("map", "update", check=400, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** update map with illegal combination eE")
            json_dict = {}
            json_dict['PathMapped'] = path_owner1_P
            json_dict['PathOrToken'] = path_share
            json_dict['User'] = "user1"
            json_dict['Permissions'] = "reE"
            _, headers, answer = self._sharing_api_json("map", "update", check=400, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** update map with only p")
            json_dict = {}
            json_dict['PathMapped'] = path_owner1_P
            json_dict['PathOrToken'] = path_share
            json_dict['User'] = "user1"
            json_dict['Permissions'] = "rp"
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** check PROPFIND privileges list on collections directly by user: rights=P rp (permit_properties_overlay=False)")
            self.configure({"sharing": {"permit_properties_overlay": "False"}})
            privileges_P = self._propfind_privileges(path_share, login="user1:user1pw")
            assert "D:write-properties" not in privileges_P

            logging.info("\n*** check PROPFIND privileges list on collections directly by user: rights=P rp (permit_properties_overlay=True)")
            self.configure({"sharing": {"permit_properties_overlay": "True"}})
            privileges_P = self._propfind_privileges(path_share, login="user1:user1pw")
            assert "D:write-properties" not in privileges_P

            json_dict = {}
            json_dict['PathMapped'] = path_owner1_P
            json_dict['PathOrToken'] = path_share
            json_dict['User'] = "user1"
            _, headers, answer = self._sharing_api_json("map", "delete", check=200, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create map user1/owner1 p -> 200")
            path_share = path_user1.replace(".ics", "p" + db_type + ".ics")
            json_dict = {}
            json_dict['PathMapped'] = path_owner1_p
            json_dict['Hidden'] = False
            json_dict['Enabled'] = True
            json_dict['User'] = "user1"
            json_dict['Permissions'] = "r"
            json_dict['PathOrToken'] = path_share
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user1:user1pw", json_dict=json_dict)
            _, headers, answer = self._sharing_api_json("map", "unhide", check=200, login="user1:user1pw", json_dict=json_dict)

            logging.info("\n*** check PROPFIND privileges list on collections directly by user: rights=p r (permit_properties_overlay=False)")
            self.configure({"sharing": {"permit_properties_overlay": "False"}})
            privileges_p = self._propfind_privileges(path_share, login="user1:user1pw")
            assert "D:write-properties" not in privileges_p

            logging.info("\n*** check PROPFIND privileges list on collections directly by user: rights=p r (permit_properties_overlay=True)")
            self.configure({"sharing": {"permit_properties_overlay": "True"}})
            privileges_p = self._propfind_privileges(path_share, login="user1:user1pw")
            assert "D:write-properties" not in privileges_p

            json_dict = {}
            json_dict['PathMapped'] = path_owner1_p
            json_dict['PathOrToken'] = path_share
            json_dict['User'] = "user1"
            json_dict['Permissions'] = "rP"
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** check PROPFIND privileges list on collections directly by user: rights=p rP (permit_properties_overlay=False)")
            self.configure({"sharing": {"permit_properties_overlay": "False"}})
            privileges_P = self._propfind_privileges(path_share, login="user1:user1pw")
            assert "D:write-properties" in privileges_P

            logging.info("\n*** check PROPFIND privileges list on collections directly by user: rights=p rP (permit_properties_overlay=True)")
            self.configure({"sharing": {"permit_properties_overlay": "True"}})
            privileges_P = self._propfind_privileges(path_share, login="user1:user1pw")
            assert "D:write-properties" in privileges_P

    def test_sharing_api_permissions_dedicated_rights(self) -> None:
        """sharing API usage tests related to dedicated rights permissions."""
        rights_file_path = os.path.join(self.colpath, "rights")
        with open(rights_file_path, "w") as f:
            f.write("""\
[default-collection]
user: .+
collection: {user}
permissions: RrWw
[owner1-r]
user: owner1
collection: {user}/cal-r(/.*)?
permissions: r
[owner1-w]
user: owner1
collection: {user}/cal-w(/.*)?
permissions: w
[owner1-rw]
user: owner1
collection: {user}/cal-rw(/.*)?
permissions: rw
[owner1-i]
user: owner1
collection: {user}/cal-i(/.*)?
permissions: i
""")

        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "rights_rule_doesnt_match_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {
                                    "type": "owner_only", # for preparation
                                    "file": rights_file_path,
                        },
                        })

        json_dict: dict

        path_user1_r = "/user1/owner-cal-r.ics/"
        path_user1_w = "/user1/owner-cal-w.ics/"
        path_user1_i = "/user1/owner-cal-i.ics/"
        path_user1_wnr = "/user1/owner-cal-wnr.ics/"
        path_user2_r = "/user2/owner-cal-r.ics/"
        path_user2_w = "/user2/owner-cal-w.ics/"
        path_user2_rnw = "/user2/owner-cal-rnw.ics/"
        path_owner1_r = "/owner1/cal-r/"
        path_owner1_w = "/owner1/cal-w/"
        path_owner1_rw = "/owner1/cal-rw/"
        path_owner1_i = "/owner1/cal-i/"

        logging.info("\n*** prepare")
        self.mkcalendar(path_owner1_r, login="owner1:owner1pw")
        self.mkcalendar(path_owner1_w, login="owner1:owner1pw")
        self.mkcalendar(path_owner1_rw, login="owner1:owner1pw")
        self.mkcalendar(path_owner1_i, login="owner1:owner1pw")

        # activate rights file
        self.configure({"rights": {"type": "from_file"}})

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            # create map checks
            json_dict = {}

            logging.info("\n*** create map owner1->user1 r->r -> 200")
            json_dict['PathMapped'] = path_owner1_r
            json_dict['PathOrToken'] = path_user1_r.replace(".ics", "-" + db_type + ".ics")
            json_dict['Permissions'] = "r"
            json_dict['User'] = "user1"
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create map owner1->user2 w->r -> 403")
            json_dict['PathMapped'] = path_owner1_w
            json_dict['PathOrToken'] = path_user2_r.replace(".ics", "-" + db_type + ".ics")
            json_dict['Permissions'] = "r"
            json_dict['User'] = "user2"
            _, headers, answer = self._sharing_api_json("map", "create", check=403, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create map owner1->user2 w->w -> 200")
            json_dict['PathMapped'] = path_owner1_w
            json_dict['PathOrToken'] = path_user2_w.replace(".ics", "-" + db_type + ".ics")
            json_dict['Permissions'] = "w"
            json_dict['User'] = "user2"
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create map owner1->user2 rw->r -> 200")
            json_dict['PathMapped'] = path_owner1_rw
            json_dict['PathOrToken'] = path_user2_rnw.replace(".ics", "-" + db_type + ".ics")
            json_dict['Permissions'] = "r"
            json_dict['User'] = "user2"
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create map owner1->user1 rw->w -> 200")
            json_dict['PathMapped'] = path_owner1_rw
            json_dict['PathOrToken'] = path_user1_wnr.replace(".ics", "-" + db_type + ".ics")
            json_dict['Permissions'] = "w"
            json_dict['User'] = "user1"
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create map owner1->user1 i->r -> 403")
            json_dict['PathMapped'] = path_owner1_i
            json_dict['PathOrToken'] = path_user1_r.replace(".ics", "-" + db_type + ".ics")
            json_dict['Permissions'] = "r"
            json_dict['User'] = "user1"
            _, headers, answer = self._sharing_api_json("map", "create", check=403, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create map owner1->user1 i->w -> 403")
            json_dict['PathMapped'] = path_owner1_i
            json_dict['PathOrToken'] = path_user1_w.replace(".ics", "-" + db_type + ".ics")
            json_dict['Permissions'] = "w"
            json_dict['User'] = "user1"
            _, headers, answer = self._sharing_api_json("map", "create", check=403, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create map owner1->user1 i->i -> 200")
            json_dict['PathMapped'] = path_owner1_i
            json_dict['PathOrToken'] = path_user1_i.replace(".ics", "-" + db_type + ".ics")
            json_dict['Permissions'] = "i"
            json_dict['User'] = "user1"
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** update map owner1->user1 i->r -> 403")
            json_dict['Permissions'] = "r"
            _, headers, answer = self._sharing_api_json("map", "update", check=403, login="owner1:owner1pw", json_dict=json_dict)

    def test_sharing_api_permissions_changed_rights(self) -> None:
        """sharing API usage tests related to dedicated rights permissions."""
        rights_file_path = os.path.join(self.colpath, "rights")
        # rights with flipped/reduced permissions compared to owner_only
        with open(rights_file_path, "w") as f:
            f.write("""\
[default-collection]
user: .+
collection: {user}
permissions: RrWw
[owner1-r]
user: owner1
collection: {user}/cal-r(/.*)?
permissions: w
[owner1-w]
user: owner1
collection: {user}/cal-w(/.*)?
permissions: r
[owner1-rnw]
user: owner1
collection: {user}/cal-rnw(/.*)?
permissions: w
[owner1-wnr]
user: owner1
collection: {user}/cal-wnr(/.*)?
permissions: r
""")

        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "rights_rule_doesnt_match_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {
                                    "type": "owner_only", # for preparation
                                    "file": rights_file_path,
                        },
                        })

        json_dict: dict

        path_user1_r = "/user1/owner-cal-r.ics/"
        path_user1_w = "/user1/owner-cal-w.ics/"
        path_user1_rnw = "/user1/owner-cal-rnw.ics/"
        path_user1_wnr = "/user1/owner-cal-wnr.ics/"
        path_owner1_r = "/owner1/cal-r/"
        path_owner1_w = "/owner1/cal-w/"
        path_owner1_rnw = "/owner1/cal-rnw/"
        path_owner1_wnr = "/owner1/cal-wnr/"

        logging.info("\n*** prepare")
        self.mkcalendar(path_owner1_r, login="owner1:owner1pw")
        self.mkcalendar(path_owner1_w, login="owner1:owner1pw")
        self.mkcalendar(path_owner1_rnw, login="owner1:owner1pw")
        self.mkcalendar(path_owner1_wnr, login="owner1:owner1pw")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            self.configure({"rights": {"type": "owner_only"}})

            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            # create map checks
            json_dict = {}

            logging.info("\n*** create map owner1->user1 r->r -> 200")
            json_dict['PathMapped'] = path_owner1_r
            json_dict['PathOrToken'] = path_user1_r.replace(".ics", "-" + db_type + ".ics")
            json_dict['Permissions'] = "r"
            json_dict['User'] = "user1"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user1:user1pw", json_dict=json_dict)
            _, headers, answer = self._sharing_api_json("map", "unhide", check=200, login="user1:user1pw", json_dict=json_dict)

            logging.info("\n*** create map owner1->user1 w->w -> 200")
            json_dict['PathMapped'] = path_owner1_w
            json_dict['PathOrToken'] = path_user1_w.replace(".ics", "-" + db_type + ".ics")
            json_dict['Permissions'] = "w"
            json_dict['User'] = "user1"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user1:user1pw", json_dict=json_dict)
            _, headers, answer = self._sharing_api_json("map", "unhide", check=200, login="user1:user1pw", json_dict=json_dict)

            logging.info("\n*** create map owner1->user1 rw->r -> 200")
            json_dict['PathMapped'] = path_owner1_rnw
            json_dict['PathOrToken'] = path_user1_rnw.replace(".ics", "-" + db_type + ".ics")
            json_dict['Permissions'] = "r"
            json_dict['User'] = "user1"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user1:user1pw", json_dict=json_dict)
            _, headers, answer = self._sharing_api_json("map", "unhide", check=200, login="user1:user1pw", json_dict=json_dict)

            logging.info("\n*** create map owner1->user1 rw->w -> 200")
            json_dict['PathMapped'] = path_owner1_wnr
            json_dict['PathOrToken'] = path_user1_wnr.replace(".ics", "-" + db_type + ".ics")
            json_dict['Permissions'] = "w"
            json_dict['User'] = "user1"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user1:user1pw", json_dict=json_dict)
            _, headers, answer = self._sharing_api_json("map", "unhide", check=200, login="user1:user1pw", json_dict=json_dict)

            logging.info("\n*** PROPFIND/privileges item as owner (r/owner_only)")
            privileges_list = self._propfind_privileges(path_owner1_r, login="owner1:owner1pw")
            assert "D:read" in privileges_list
            assert "D:write-content" in privileges_list
            assert "D:write-properties" in privileges_list
            assert "D:write" in privileges_list
            assert "D:all" in privileges_list

            # activate rights file
            self.configure({"rights": {"type": "from_file"}})

            logging.info("\n*** PROPFIND/privileges item as owner (r/rights_from_file)")
            privileges_list = self._propfind_privileges(path_owner1_r, login="owner1:owner1pw", check=403)

            logging.info("\n*** PROPFIND/privileges item as user1 (r/rights from sharing)")
            privileges_list = self._propfind_privileges(path_user1_r.replace(".ics", "-" + db_type + ".ics"), login="user1:user1pw", check=403)

            logging.info("\n*** PROPFIND/privileges item as owner (w/rights_from_file)")
            privileges_list = self._propfind_privileges(path_owner1_w, login="owner1:owner1pw", check=207)

            logging.info("\n*** PROPFIND/privileges item as user1 (w/rights from sharing)")
            privileges_list = self._propfind_privileges(path_user1_w.replace(".ics", "-" + db_type + ".ics"), login="user1:user1pw", check=403)

    def test_sharing_api_permissions_group_rights(self) -> None:
        """sharing API usage tests related to dedicated group permissions."""
        rights_file_path = os.path.join(self.colpath, "rights")
        with open(rights_file_path, "w") as f:
            f.write("""\
[group-editors]
groups = editors
collection = {user}/cal(/.*)?
permissions = RrWw

[owner1-readonly]
user = owner1
collection = owner1(/.*)?
permissions = RrM

[user1-readonly]
user = user1
collection = user1(/.*)?
permissions = Rr
""")

        htgroup_file_path_owner_user = os.path.join(self.colpath, ".htgroup_owner_user")
        with open(htgroup_file_path_owner_user, "w") as f:
            f.write("""\
editors:owner1 user1
""")

        htgroup_file_path_owner = os.path.join(self.colpath, ".htgroup_owner")
        with open(htgroup_file_path_owner, "w") as f:
            f.write("""\
editors:owner1
""")

        htgroup_file_path_user = os.path.join(self.colpath, ".htgroup_user")
        with open(htgroup_file_path_user, "w") as f:
            f.write("""\
editors:user1
""")

        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "group": {"type": "htgroup",
                                  "htgroup_filename": htgroup_file_path_owner_user},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "rights_rule_doesnt_match_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {
                                    "type": "owner_only", # for preparation
                                    "file": rights_file_path,
                        },
                        })

        json_dict: dict

        path_owner1 = "/owner1/cal/"
        path_user1 = "/user1/shared/"

        logging.info("\n*** prepare")
        self.mkcalendar(path_owner1, login="owner1:owner1pw")

        # activate rights file
        self.configure({"rights": {"type": "from_file"}})

        event = get_file_content("event1.ics")
        path = os.path.join(path_owner1, "event1.ics")
        self.put(path, event, login="owner1:owner1pw")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            path_user1_shared = path_user1.replace("shared/", "shared-" + db_type + "/")

            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            self.configure({"group": {"htgroup_filename": htgroup_file_path_owner_user}})

            # create map checks
            json_dict = {}

            logging.info("\n*** create map owner1->user1 rw -> 200")
            json_dict['PathMapped'] = path_owner1
            json_dict['PathOrToken'] = path_user1_shared
            json_dict['Permissions'] = "rw"
            json_dict['User'] = "user1"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user1:user1pw", json_dict=json_dict)
            _, headers, answer = self._sharing_api_json("map", "unhide", check=200, login="user1:user1pw", json_dict=json_dict)

            logging.info("\n*** put as user1 (member of group, but share, not inheriting group permissions) -> 403")
            event = get_file_content("event2.ics")
            path = os.path.join(path_user1_shared, "event2.ics")
            self.put(path, event, login="user1:user1pw", check=403)

            self.configure({"group": {"htgroup_filename": htgroup_file_path_owner}})

            logging.info("\n*** put as user1 (no longer member of group) -> 403")
            event = get_file_content("event3.ics")
            path = os.path.join(path_user1_shared, "event3.ics")
            self.put(path, event, login="user1:user1pw", check=403)

            logging.info("\n*** put as owner1 (member of group) -> 201")
            event = get_file_content("event3.ics")
            path = os.path.join(path_owner1, "event3.ics")
            self.put(path, event, login="owner1:owner1pw", check=201)
            self.delete(path, login="owner1:owner1pw", check=200)

            self.configure({"group": {"htgroup_filename": htgroup_file_path_user}})

            logging.info("\n*** put as owner1 (no longer member of group) -> 403")
            event = get_file_content("event3.ics")
            path = os.path.join(path_owner1, "event3.ics")
            self.put(path, event, login="owner1:owner1pw", check=403)

    def test_sharing_api_permissions_map_update(self) -> None:
        """sharing API: changing User or PathMapped of a map needs the create permission."""
        rights_file_path = os.path.join(self.colpath, "rights")
        with open(rights_file_path, "w") as f:
            f.write("""\
[default-collection]
user: .+
collection: {user}
permissions: RrWw
[owner1-share]
user: owner1
collection: {user}/cal-share-[^/]+(/.*)?
permissions: RrWwM
[default]
user: .+
collection: {user}(/.*)?
permissions: RrWw""")

        self.configure({"rights": {"file": rights_file_path}})
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": "False",
                                    "collection_by_map": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "from_file"}})

        json_dict: dict

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            path_share = "/owner1/cal-share-" + db_type + "/"
            path_private = "/owner1/cal-private-" + db_type + "/"
            path_user1 = "/user1/cal-owner1-" + db_type + ".ics/"
            self.mkcalendar(path_share, login="owner1:owner1pw")
            self.mkcalendar(path_private, login="owner1:owner1pw")

            logging.info("\n*** create map user1/owner1, granted M -> 200")
            json_dict = {}
            json_dict['User'] = "user1"
            json_dict['PathMapped'] = path_share
            json_dict['PathOrToken'] = path_user1
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** update map PathMapped to collection without M -> 403")
            json_dict = {}
            json_dict['PathOrToken'] = path_user1
            json_dict['PathMapped'] = path_private
            _, headers, answer = self._sharing_api_json("map", "update", check=403, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** update map User, granted M (not supported) -> 403")
            json_dict = {}
            json_dict['PathOrToken'] = path_user1
            json_dict['User'] = "user3"
            _, headers, answer = self._sharing_api_json("map", "update", check=403, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** update map User, globally enabled -> 200")
            self.configure({"sharing": {"permit_create_map": "True"}})
            json_dict = {}
            json_dict['PathOrToken'] = path_user1
            json_dict['User'] = "user1"
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner1:owner1pw", json_dict=json_dict)
            self.configure({"sharing": {"permit_create_map": "False"}})

    @pytest.mark.skipif(not pathutils.path_is_collision_free_case_sensitive(tempfile.mkdtemp()), reason="TEMP is not case sensitive")
    def test_sharing_api_permissions_map_group(self) -> None:
        """sharing API usage tests related to permit_create_map_for_group."""
        rights_file_path = os.path.join(self.colpath, "rights")
        with open(rights_file_path, "w") as f:
            f.write("""\
[default-collection]
user: .+
collection: {user}
permissions: RrWw
[owner1]
user: owner1
collection: {user}/abook-default-[^/]+(/.*)?
permissions: RrWw
[owner1-G]
user: owner1
collection: {user}/abook-G-[^/]+(/.*)?
permissions: RrWwG
[owner1-g]
user: owner1
collection: {user}/abook-g-[^/]+(/.*)?
permissions: RrWwg
""")

        self.configure({"rights": {"file": rights_file_path}})
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": "True",
                                    "collection_by_map": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "from_file"}})

        json_dict: dict

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)

            path_abook = "/owner1/abook-default-" + db_type + "/"
            path_abook2 = "/owner1/abook-default2-" + db_type + "/"
            path_abook_G = "/owner1/abook-G-" + db_type + "/"
            path_abook_g = "/owner1/abook-g-" + db_type + "/"
            path_user = "/{user}/abook-default-" + db_type + "/"
            path_user_G = "/{user}/abook-G-" + db_type + "/"
            path_user_g = "/{user}/abook-g-" + db_type + "/"
            path_user1 = "/user1/abook-user1-" + db_type + "/"

            logging.info("\n*** prepare")
            for path in [path_abook, path_abook_G, path_abook_g]:
                self.create_addressbook(path, login="owner1:owner1pw")

            self.configure({"sharing": {"permit_create_map_for_group": "False"}})

            logging.info("\n*** create map owner1/:group1 -> 403")
            json_dict = {}
            json_dict['User'] = ":group1"
            json_dict['PathMapped'] = path_abook
            json_dict['PathOrToken'] = path_user
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=403, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create map owner1/:group1 permitted by rights -> 200")
            json_dict = {}
            json_dict['User'] = ":group1"
            json_dict['PathMapped'] = path_abook_G
            json_dict['PathOrToken'] = path_user_G
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** update map owner1/:group1->user1 rejected (not supported) -> 403")
            json_dict = {}
            json_dict['User'] = "user1"
            json_dict['PathMapped'] = path_abook_G
            json_dict['PathOrToken'] = path_user_G
            _, headers, answer = self._sharing_api_json("map", "update", check=403, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create map owner1/:group1 denied by rights -> 403")
            json_dict = {}
            json_dict['User'] = ":group1"
            json_dict['PathMapped'] = path_abook_g
            json_dict['PathOrToken'] = path_user_g
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=403, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create map owner1/user1 -> 200")
            json_dict = {}
            json_dict['User'] = "user1"
            json_dict['PathMapped'] = path_abook
            json_dict['PathOrToken'] = path_user1
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** update map owner1/user1 to group (not supported) -> 403")
            json_dict = {}
            json_dict['User'] = ":group1"
            json_dict['PathMapped'] = path_abook
            json_dict['PathOrToken'] = path_user1
            _, headers, answer = self._sharing_api_json("map", "update", check=403, login="owner1:owner1pw", json_dict=json_dict)

            self.configure({"sharing": {"permit_create_map_for_group": "True"}})

            logging.info("\n*** create map owner1/:group1 -> 200")
            json_dict = {}
            json_dict['User'] = ":group1"
            json_dict['PathMapped'] = path_abook
            json_dict['PathOrToken'] = path_user
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** update map owner1/:group1->:group2 (supported) -> 200")
            json_dict = {}
            json_dict['User'] = ":group2"
            json_dict['PathMapped'] = path_abook
            json_dict['PathOrToken'] = path_user
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** update map owner1/:group1->:group2,group3 (supported) -> 200")
            json_dict = {}
            json_dict['User'] = ":group2,group3"
            json_dict['PathMapped'] = path_abook
            json_dict['PathOrToken'] = path_user
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** update map owner1/:group2 path_abook->path_abook2 -> 403")
            json_dict = {}
            json_dict['User'] = ":group2"
            json_dict['PathMapped'] = path_abook2
            json_dict['PathOrToken'] = path_user
            _, headers, answer = self._sharing_api_json("map", "update", check=403, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create map owner1/:group1 denied by rights -> 403")
            json_dict = {}
            json_dict['User'] = ":group1"
            json_dict['PathMapped'] = path_abook_g
            json_dict['PathOrToken'] = path_user_g
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=403, login="owner1:owner1pw", json_dict=json_dict)

    @pytest.mark.skipif(not pathutils.path_is_collision_free_case_sensitive(tempfile.mkdtemp()), reason="TEMP is not case sensitive")
    def test_sharing_api_permissions_map_self(self) -> None:
        """sharing API usage tests related to permit_create_map = self."""
        rights_file_path = os.path.join(self.colpath, "rights")
        with open(rights_file_path, "w") as f:
            f.write("""\
[default-collection]
user: .+
collection: {user}
permissions: RrWw
[owner1-M]
user: owner1
collection: {user}/abook-M-[^/]+(/.*)?
permissions: RrWwM
[owner1-m]
user: owner1
collection: {user}/abook-m-[^/]+(/.*)?
permissions: RrWwm
[owner1-S]
user: owner1
collection: {user}/abook-S-[^/]+(/.*)?
permissions: RrWwS
[owner1-read-user1]
user: owner1
collection: user1/shared-[^/]+
permissions: r
[default]
user: .+
collection: {user}(/.*)?
permissions: RrWw""")

        self.configure({"rights": {"file": rights_file_path}})
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": "self",
                                    "collection_by_map": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "from_file"}})

        json_dict: dict

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type,
                                        "permit_create_map": "self"}})

            path_abook = "/owner1/abook-" + db_type + "/"
            path_abook2 = "/owner1/abook2-" + db_type + "/"
            path_abook_M = "/owner1/abook-M-" + db_type + "/"
            path_abook_m = "/owner1/abook-m-" + db_type + "/"
            path_abook_S = "/owner1/abook-S-" + db_type + "/"
            path_self = "/owner1/bday-" + db_type + ".ics/"
            path_self2 = "/owner1/bday2-" + db_type + ".ics/"
            path_self_m = "/owner1/bday-m-" + db_type + ".ics/"
            path_self_S = "/owner1/bday-S-" + db_type + ".ics/"
            path_user1 = "/user1/bday-owner1-" + db_type + ".ics/"
            path_user1_M = "/user1/bday-owner1-M-" + db_type + ".ics/"
            path_user1_S = "/user1/bday-owner1-S-" + db_type + ".ics/"

            logging.info("\n*** prepare")
            for path in [path_abook, path_abook2, path_abook_M, path_abook_m, path_abook_S]:
                self.create_addressbook(path, login="owner1:owner1pw")
            self.put(path_abook + "contact2-with-bday.vcf", get_file_content("contact2-with-bday.vcf"), login="owner1:owner1pw")

            logging.info("\n*** check API hook: info/map")
            _, headers, answer = self._sharing_api_json("map", "info", check=200, login="owner1:owner1pw", json_dict={})
            answer_dict = json.loads(answer)
            assert answer_dict['PermittedCreateCollectionByMap'] is False
            assert answer_dict['PermittedCreateCollectionByMapOnlySelf'] is True

            logging.info("\n*** check PROPFIND privileges: RADICALE:share-map-self (permit_create_map=self)")
            privileges = self._propfind_privileges(path_abook, login="owner1:owner1pw")
            assert "RADICALE:share-map-self" in privileges
            assert "RADICALE:share-map" not in privileges
            privileges_M = self._propfind_privileges(path_abook_M, login="owner1:owner1pw")
            assert "RADICALE:share-map" in privileges_M
            assert "RADICALE:share-map-self" not in privileges_M
            privileges_m = self._propfind_privileges(path_abook_m, login="owner1:owner1pw")
            assert "RADICALE:share-map" not in privileges_m
            assert "RADICALE:share-map-self" not in privileges_m

            logging.info("\n*** create map(bday) user1/owner1, only self -> 403")
            json_dict = {}
            json_dict['User'] = "user1"
            json_dict['PathMapped'] = path_abook
            json_dict['PathOrToken'] = path_user1
            json_dict['Conversion'] = "bday"
            _, headers, answer = self._sharing_api_json("map", "create", check=403, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create map(bday) owner1/owner1, only self -> 200")
            json_dict = {}
            json_dict['User'] = "owner1"
            json_dict['PathMapped'] = path_abook
            json_dict['PathOrToken'] = path_self
            json_dict['Conversion'] = "bday"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** GET bday collection as owner1 -> ok")
            _, answer = self.get(path_self, login="owner1:owner1pw")
            assert "BEGIN:VCALENDAR" in answer
            assert "BDAY" in answer

            logging.info("\n*** update map(bday) owner1 -> user1, only self -> 403")
            json_dict = {}
            json_dict['PathOrToken'] = path_self
            json_dict['User'] = "user1"
            _, headers, answer = self._sharing_api_json("map", "update", check=403, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** GET bday collection as user1 -> not visible")
            self.request("GET", path_self, check=403, login="user1:user1pw")

            logging.info("\n*** update map(bday) PathMapped to collection denied by m, only self -> 403")
            json_dict = {}
            json_dict['PathOrToken'] = path_self
            json_dict['PathMapped'] = path_abook_m
            _, headers, answer = self._sharing_api_json("map", "update", check=403, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create map(bday) group/owner1, only self -> 403")
            json_dict = {}
            json_dict['User'] = ":group1"
            json_dict['PathMapped'] = path_abook
            json_dict['PathOrToken'] = "/{user}/bday-group-" + db_type + ".ics/"
            json_dict['Conversion'] = "bday"
            _, headers, answer = self._sharing_api_json("map", "create", check=403, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create map(bday) owner1/owner1 outside own folder, only self -> 403")
            json_dict = {}
            json_dict['User'] = "owner1"
            json_dict['PathMapped'] = path_abook2
            json_dict['PathOrToken'] = "/user1/shared-bday-" + db_type + ".ics/"
            json_dict['Conversion'] = "bday"
            _, headers, answer = self._sharing_api_json("map", "create", check=403, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create map(bday) owner1/owner1, only self / denied m -> 403")
            json_dict = {}
            json_dict['User'] = "owner1"
            json_dict['PathMapped'] = path_abook_m
            json_dict['PathOrToken'] = path_self_m
            json_dict['Conversion'] = "bday"
            _, headers, answer = self._sharing_api_json("map", "create", check=403, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create map(bday) user1/owner1, only self / granted M -> 200")
            json_dict = {}
            json_dict['User'] = "user1"
            json_dict['PathMapped'] = path_abook_M
            json_dict['PathOrToken'] = path_user1_M
            json_dict['Conversion'] = "bday"
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create map(bday) owner1/owner1, permit_create_map=False -> 403")
            self.configure({"sharing": {"permit_create_map": "False"}})
            privileges = self._propfind_privileges(path_abook2, login="owner1:owner1pw")
            assert "RADICALE:share-map-self" not in privileges
            json_dict = {}
            json_dict['User'] = "owner1"
            json_dict['PathMapped'] = path_abook2
            json_dict['PathOrToken'] = path_self2
            json_dict['Conversion'] = "bday"
            _, headers, answer = self._sharing_api_json("map", "create", check=403, login="owner1:owner1pw", json_dict=json_dict)

            for permit_create_map in ["False", "True"]:
                logging.info("\n*** permit_create_map=%s / limited to self by S", permit_create_map)
                self.configure({"sharing": {"permit_create_map": permit_create_map}})
                privileges_S = self._propfind_privileges(path_abook_S, login="owner1:owner1pw")
                assert "RADICALE:share-map-self" in privileges_S
                assert "RADICALE:share-map" not in privileges_S

                logging.info("\n*** create map(bday) user1/owner1, permit_create_map=%s / limited to self by S -> 403", permit_create_map)
                json_dict = {}
                json_dict['User'] = "user1"
                json_dict['PathMapped'] = path_abook_S
                json_dict['PathOrToken'] = path_user1_S
                json_dict['Conversion'] = "bday"
                _, headers, answer = self._sharing_api_json("map", "create", check=403, login="owner1:owner1pw", json_dict=json_dict)

                logging.info("\n*** create map(bday) owner1/owner1, permit_create_map=%s / limited to self by S -> 200", permit_create_map)
                json_dict = {}
                json_dict['User'] = "owner1"
                json_dict['PathMapped'] = path_abook_S
                json_dict['PathOrToken'] = path_self_S
                json_dict['Conversion'] = "bday"
                _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)

                logging.info("\n*** delete map(bday) owner1/owner1 -> 200")
                json_dict = {}
                json_dict['PathOrToken'] = path_self_S
                _, headers, answer = self._sharing_api_json("map", "delete", check=200, login="owner1:owner1pw", json_dict=json_dict)

    def test_sharing_api_permissions_default(self) -> None:
        """sharing API usage tests related to global permissions."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        path_owner1 = "/owner1/calendarPGo1.ics/"
        path_owner1 = "/owner1/calendarPGo1.ics/"
        path_owner2 = "/owner2/calendarPGo1.ics/"
        path_owner1_rw = "/owner1/calendarPGo1rw.ics/"
        path_owner1_RrWw = "/owner1/calendarPGo1RrWw.ics/"
        path_user1_r = "/user1/calendarPGu1-r.ics/"
        path_user1_rw = "/user1/calendarPGu1-rw.ics/"
        path_user1_RrWw = "/user1/calendarPGu1-RrWw.ics/"

        logging.info("\n*** prepare")
        self.mkcalendar(path_owner1, login="owner1:owner1pw")
        self.mkcalendar(path_owner1_rw, login="owner1:owner1pw")
        self.mkcalendar(path_owner1_RrWw, login="owner1:owner1pw")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            # create map
            self.configure({"sharing": {"default_permissions_create_map": "r"}})

            logging.info("\n*** create map user1/owner1 with path of owner 2-> 403")
            json_dict = {}
            json_dict['User'] = "user1"
            json_dict['PathMapped'] = path_owner2
            json_dict['PathOrToken'] = path_user1_r
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=403, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create map user1/owner1 r -> 200")
            json_dict = {}
            json_dict['User'] = "user1"
            json_dict['PathMapped'] = path_owner1
            json_dict['PathOrToken'] = path_user1_r
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)

            # enable map by user
            logging.info("\n*** enable map by user1")
            json_dict = {}
            json_dict['PathOrToken'] = path_user1_r
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user1:user1pw", json_dict=json_dict)

            logging.info("\n*** list (json->json)")
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner1:owner1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert answer_dict['Content'][0]['Permissions'] == "r"

            # check PROPFIND/privileges item as user
            logging.info("\n*** PROPFIND/privileges item as user")
            privileges_list = self._propfind_privileges(path_user1_r, login="user1:user1pw")
            assert "D:read" in privileges_list
            assert "D:write-content" not in privileges_list
            assert "D:write-properties" not in privileges_list
            assert "D:write" not in privileges_list
            assert "D:all" not in privileges_list

            logging.info("\n*** create map user1/owner1 rw -> 200")
            json_dict = {}
            json_dict['User'] = "user1"
            json_dict['PathMapped'] = path_owner1_rw
            json_dict['PathOrToken'] = path_user1_rw
            json_dict['Permissions'] = "rw"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** list (json->json)")
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner1:owner1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert answer_dict['Content'][0]['Permissions'] == "rw"

            # enable map by user
            logging.info("\n*** enable map by user1")
            json_dict = {}
            json_dict['PathOrToken'] = path_user1_rw
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user1:user1pw", json_dict=json_dict)

            # check PROPFIND/privileges item as user
            logging.info("\n*** PROPFIND/privileges item as user (rw, no P)")
            privileges_list = self._propfind_privileges(path_user1_rw, login="user1:user1pw")
            assert "D:read" in privileges_list
            assert "D:write-content" in privileges_list
            assert "D:write-properties" not in privileges_list
            assert "D:write" not in privileges_list
            assert "D:all" not in privileges_list

            logging.info("\n*** create map user1/owner1 rwP-> 200")
            json_dict = {}
            json_dict['PathMapped'] = path_owner1_rw
            json_dict['PathOrToken'] = path_user1_rw
            json_dict['Permissions'] = "rwP"
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** PROPFIND/privileges item as user (rwP)")
            privileges_list = self._propfind_privileges(path_user1_rw, login="user1:user1pw")
            assert "D:read" in privileges_list
            assert "D:write-content" in privileges_list
            assert "D:write-properties" in privileges_list
            assert "D:write" in privileges_list
            assert "D:all" not in privileges_list

            logging.info("\n*** create map user1/owner1 with adjusted default permissions -> 200")
            self.configure({"sharing": {"default_permissions_create_map": "RrWw"}})
            json_dict = {}
            json_dict['User'] = "user1"
            json_dict['PathMapped'] = path_owner1_RrWw
            json_dict['PathOrToken'] = path_user1_RrWw
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** list (json->json)")
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner1:owner1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert answer_dict['Content'][0]['Permissions'] == "RrWw"

            # create token
            self.configure({"sharing": {"default_permissions_create_token": "r"}})

            json_dict = {}
            json_dict['PathMapped'] = path_owner1

            logging.info("\n*** create token user1/owner1 r -> 200")
            _, headers, answer = self._sharing_api_json("token", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            Token = answer_dict['PathOrToken']

            logging.info("\n*** list (json->json)")
            json_dict['PathOrToken'] = Token
            _, headers, answer = self._sharing_api_json("token", "list", check=200, login="owner1:owner1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert answer_dict['Content'][0]['Permissions'] == "r"

            logging.info("\n*** create token user1/owner1 rw -> 200")
            json_dict['Permissions'] = "rw"
            del json_dict['PathOrToken']
            _, headers, answer = self._sharing_api_json("token", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            Token = answer_dict['PathOrToken']

            logging.info("\n*** list (json->json)")
            del json_dict['Permissions']
            json_dict['PathOrToken'] = Token
            _, headers, answer = self._sharing_api_json("token", "list", check=200, login="owner1:owner1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert answer_dict['Content'][0]['Permissions'] == "rw"

            logging.info("\n*** create token user1/owner1 with adjusted default permissions -> 200")
            self.configure({"sharing": {"default_permissions_create_token": "RrWw"}})
            del json_dict['PathOrToken']
            _, headers, answer = self._sharing_api_json("token", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            Token = answer_dict['PathOrToken']

            logging.info("\n*** list (json->json)")
            json_dict['PathOrToken'] = Token
            _, headers, answer = self._sharing_api_json("token", "list", check=200, login="owner1:owner1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert answer_dict['Content'][0]['Permissions'] == "RrWw"

    def test_sharing_api_map_report_base(self) -> None:
        """share-by-map API usage tests related to report."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "permit_properties_overlay": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        path_mapped = "/owner/abook1.vcf/"
        path_shared_r = "/user/abook-shared-by-owner.vcf/"

        logging.info("\n*** prepare and test access")
        self.create_addressbook(path_mapped, login="owner:ownerpw")
        contact = get_file_content("contact1.vcf")
        path_mapped_item = path_mapped + "contact.vcf"
        path_shared_item = path_shared_r + "contact.vcf"
        self.put(path_mapped_item, contact, login="owner:ownerpw")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            # create map
            logging.info("\n*** create map user/owner:r -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            # enable map by user
            logging.info("\n*** enable map by user")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)

            # check REPORT as owner
            logging.info("\n*** REPORT collection owner -> ok")
            _, responses = self.report(path_mapped, """\
<?xml version="1.0"?>
<CR:addressbook-multiget xmlns="DAV:" xmlns:CR="urn:ietf:params:xml:ns:carddav">
   <prop>
     <getetag />
     <CR:address-data />
   </prop>
   <href>""" + path_mapped_item + """</href>
</CR:addressbook-multiget>""", login="owner:ownerpw")
            assert len(responses) == 1
            logging.info("response: %r", responses)
            response = responses[path_mapped_item]
            assert isinstance(response, dict)
            status, prop = response["D:getetag"]
            assert status == 200 and prop.text

            # check REPORT as user
            logging.info("\n*** REPORT collection user -> ok")
            _, responses = self.report(path_shared_r, """\
<?xml version="1.0"?>
<CR:addressbook-multiget xmlns="DAV:" xmlns:CR="urn:ietf:params:xml:ns:carddav">
   <prop>
     <getetag />
     <CR:address-data />
   </prop>
   <href>""" + path_shared_r + """</href>
</CR:addressbook-multiget>""", login="user:userpw")
            assert len(responses) == 1
            logging.info("response: %r", responses)
            response = responses[path_shared_item]
            assert isinstance(response, dict)
            status, prop = response["D:getetag"]
            assert status == 200 and prop.text

    def test_sharing_api_map_propfind_overlay_api_base(self, caplog) -> None:
        """share-by-map API usage tests related to proppatch."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "permit_properties_overlay": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        path_mapped = "/owner/calendarPFO.ics/"
        path_shared_r = "/user/calendarPFO-shared-by-owner-r.ics/"

        logging.info("\n*** prepare and test access")
        self.mkcalendar(path_mapped, login="owner:ownerpw")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            # check PROPFIND as owner
            logging.info("\n*** PROPFIND collection owner -> ok")
            _, responses = self.propfind(path_mapped, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <prop>
        <current-user-principal />
    </prop>
</propfind>""", login="owner:ownerpw")
            logging.info("response: %r", responses)
            response = responses[path_mapped]
            assert not isinstance(response, int) and len(response) == 1
            status, prop = response["D:current-user-principal"]
            assert status == 200 and len(prop) == 1
            element = prop.find(xmlutils.make_clark("D:href"))
            assert element is not None and element.text == "/owner/"

            # execute PROPPATCH as owner
            logging.info("\n*** PROPPATCH collection owner -> ok")
            _, responses = self.proppatch(path_mapped, """\
<?xml version="1.0" encoding="utf-8"?>
<D:propertyupdate xmlns:D="DAV:">
  <D:set>
    <D:prop>
      <I:calendar-color xmlns:I="http://apple.com/ns/ical/">#AAAAAA</I:calendar-color>
      <C:calendar-description xmlns:C="urn:ietf:params:xml:ns:caldav">ICAL-OWNER</C:calendar-description>
    </D:prop>
  </D:set>
</D:propertyupdate>""", login="owner:ownerpw")
            logging.info("response: %r", responses)
            response = responses[path_mapped]
            assert not isinstance(response, int) and len(response) == 2
            status, prop = response["ICAL:calendar-color"]
            assert status == 200 and not prop.text
            status, prop = response["C:calendar-description"]
            assert status == 200 and not prop.text

            # verify PROPPATCH by owner
            logging.info("\n*** PROPFIND collection owner -> ok")
            propfind_calendar_color = get_file_content("propfind_multiple.xml")
            _, responses = self.propfind(path_mapped, propfind_calendar_color, login="owner:ownerpw")
            logging.info("response: %r", responses)
            response = responses[path_mapped]
            assert not isinstance(response, int)
            status, prop = response["C:calendar-description"]
            logging.debug("calendar-description: %r", prop.text)
            assert status == 200 and prop.text == "ICAL-OWNER"
            status, prop = response["ICAL:calendar-color"]
            logging.debug("calendar-color: %r", prop.text)
            assert status == 200 and prop.text == "#AAAAAA"

            # create map
            logging.info("\n*** create map user/owner:r -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            # enable map by user
            logging.info("\n*** enable map by user")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)

            # verify PROPFIND as user
            logging.info("\n*** PROPFIND collection owner -> ok")
            propfind_calendar_color = get_file_content("propfind_multiple.xml")
            _, responses = self.propfind(path_mapped, propfind_calendar_color, login="owner:ownerpw")
            logging.info("response: %r", responses)
            response = responses[path_mapped]
            assert not isinstance(response, int)
            status, prop = response["C:calendar-description"]
            logging.debug("calendar-description: %r", prop.text)
            assert status == 200 and prop.text == "ICAL-OWNER"
            status, prop = response["ICAL:calendar-color"]
            logging.debug("calendar-color: %r", prop.text)
            assert status == 200 and prop.text == "#AAAAAA"

            # update map by user
            logging.info("\n*** update map by user (json) ICS with VCF properties -> 400")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Properties'] = {"CR:addressbook-description": "ICAL-USER", "INF:addressbook-color": "#BBBBBB"}
            _, headers, answer = self._sharing_api_json("map", "update", check=400, login="user:userpw", json_dict=json_dict)

            logging.info("\n*** update map by user (json) -> ok")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Properties'] = {"C:calendar-description": "ICAL-USER", "ICAL:calendar-color": "#BBBBBB"}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="user:userpw", json_dict=json_dict)

            logging.info("\n*** list (json->json)")
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1

            logging.info("\n*** list (json->csv)")
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/csv")

            logging.info("\n*** list (json->txt)")
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")

            # verify overlay as user
            logging.info("\n*** PROPFIND collection user (overlay) -> ok")
            propfind_calendar_color = get_file_content("propfind_multiple.xml")
            _, responses = self.propfind(path_shared_r, propfind_calendar_color, login="user:userpw")
            logging.info("response: %r", responses)
            response = responses[path_shared_r]
            assert not isinstance(response, int)
            status, prop = response["C:calendar-description"]
            logging.debug("calendar-description: %r", prop.text)
            assert status == 200 and prop.text == "ICAL-USER"
            status, prop = response["ICAL:calendar-color"]
            logging.debug("calendar-color: %r", prop.text)
            assert status == 200 and prop.text == "#BBBBBB"

            # verify overlay not visible by owner
            logging.info("\n*** PROPFIND collection owner -> ok")
            propfind_calendar_color = get_file_content("propfind_multiple.xml")
            _, responses = self.propfind(path_mapped, propfind_calendar_color, login="owner:ownerpw")
            logging.info("response: %r", responses)
            response = responses[path_mapped]
            assert not isinstance(response, int)
            status, prop = response["C:calendar-description"]
            logging.debug("calendar-description: %r", prop.text)
            assert status == 200 and prop.text == "ICAL-OWNER"
            status, prop = response["ICAL:calendar-color"]
            logging.debug("calendar-color: %r", prop.text)
            assert status == 200 and prop.text == "#AAAAAA"

            # update map by user
            logging.info("\n*** update map by user (json)")
            json_dict = {}
            json_dict["PathOrToken"] = path_shared_r
            json_dict["Properties"] = {'C:calendar-description': 'ICAL-USER-NEW', 'ICAL:calendar-color': '#CCCCCC'}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="user:userpw", json_dict=json_dict, accept="text/plain")
            assert "Status='success'" in answer

            # verify overlay as user
            logging.info("\n*** PROPFIND collection user (overlay) -> ok")
            propfind_calendar_color = get_file_content("propfind_multiple.xml")
            _, responses = self.propfind(path_shared_r, propfind_calendar_color, login="user:userpw")
            logging.info("response: %r", responses)
            response = responses[path_shared_r]
            assert not isinstance(response, int)
            status, prop = response["C:calendar-description"]
            logging.debug("calendar-description: %r", prop.text)
            assert status == 200 and prop.text == "ICAL-USER-NEW"
            status, prop = response["ICAL:calendar-color"]
            logging.debug("calendar-color: %r", prop.text)
            assert status == 200 and prop.text == "#CCCCCC"

            # update map by user
            logging.info("\n*** update properties with buggy ones by user (json)")
            json_dict = {}
            json_dict["User"] = "user"
            json_dict["PathOrToken"] = path_shared_r
            json_dict["Properties"] = {'BUGGYENTRY': 'BUGGYVALUE'}
            _, headers, answer = self._sharing_api_json("map", "update", check=400, login="user:userpw", json_dict=json_dict, accept="text/plain")

            # execute PROPPATCH as user
            logging.info("\n*** PROPPATCH collection as user with risky char 'single quote' for CSV -> ok")
            _, responses = self.proppatch(path_shared_r, """\
<?xml version="1.0" encoding="utf-8"?>
<D:propertyupdate xmlns:D="DAV:">
  <D:set>
    <D:prop>
      <C:calendar-description xmlns:C="urn:ietf:params:xml:ns:caldav">ICAL-OWNER-'-APOSTROPH</C:calendar-description>
    </D:prop>
  </D:set>
</D:propertyupdate>""", login="user:userpw")
            logging.info("response: %r", responses)
            response = responses[path_shared_r]
            assert not isinstance(response, int) and len(response) == 1
            status, prop = response["C:calendar-description"]
            assert status == 200 and not prop.text

            # verify overlay as user
            logging.info("\n*** PROPFIND collection user (overlay) -> ok")
            description = self._propfind_calendar_description(path_shared_r, login="user:userpw")
            assert description == "ICAL-OWNER-'-APOSTROPH"

            if db_type == "csv":
                db_path = os.path.join(self.colpath, "collection-db", "sharing.csv")
                db = open(db_path, "r")
                csv_raw = db.read()
                db.close()
                logging.debug("* Raw CSV:\n%s", csv_raw)

            # reload database by trigger restart with configure
            logging.info("\n*** reload database_type: %s", db_type)
            caplog.clear()
            self.configure({"sharing": {"type": db_type}})
            # A rejected map update is HTTP 400 and is logged at error.
            unexpected = [
                line for line in caplog.text.splitlines()
                if "ERROR" in line and "/.sharing/v1/map/update" not in line]
            assert unexpected == []

            # verify overlay as user
            logging.info("\n*** PROPFIND collection user (overlay) -> ok")
            description = self._propfind_calendar_description(path_shared_r, login="user:userpw")
            assert description == "ICAL-OWNER-'-APOSTROPH"

            # execute PROPPATCH as user
            logging.info("\n*** PROPPATCH collection as user with risky char 'double quote' for CSV -> ok")
            _, responses = self.proppatch(path_shared_r, """\
<?xml version="1.0" encoding="utf-8"?>
<D:propertyupdate xmlns:D="DAV:">
  <D:set>
    <D:prop>
      <C:calendar-description xmlns:C="urn:ietf:params:xml:ns:caldav">ICAL-OWNER-"-APOSTROPH</C:calendar-description>
    </D:prop>
  </D:set>
</D:propertyupdate>""", login="user:userpw")
            logging.info("response: %r", responses)
            response = responses[path_shared_r]
            assert not isinstance(response, int) and len(response) == 1
            status, prop = response["C:calendar-description"]
            assert status == 200 and not prop.text

            # verify overlay as user
            logging.info("\n*** PROPFIND collection user (overlay) -> ok")
            description = self._propfind_calendar_description(path_shared_r, login="user:userpw")
            assert description == 'ICAL-OWNER-"-APOSTROPH'

            if db_type == "csv":
                db_path = os.path.join(self.colpath, "collection-db", "sharing.csv")
                db = open(db_path, "r")
                csv_raw = db.read()
                db.close()
                logging.debug("* Raw CSV:\n%s", csv_raw)

            # reload database by trigger restart with configure
            logging.info("\n*** reload database_type: %s", db_type)
            self.configure({"sharing": {"type": db_type}})
            # A rejected map update is HTTP 400 and is logged at error.
            unexpected = [
                line for line in caplog.text.splitlines()
                if "ERROR" in line and "/.sharing/v1/map/update" not in line]
            assert unexpected == []

            # verify overlay as user
            logging.info("\n*** PROPFIND collection user (overlay) -> ok")
            description = self._propfind_calendar_description(path_shared_r, login="user:userpw")
            assert description == 'ICAL-OWNER-"-APOSTROPH'

            # execute PROPPATCH as user
            logging.info("\n*** PROPPATCH collection as user with risky char 'single+double quote' for CSV -> ok")
            _, responses = self.proppatch(path_shared_r, """\
<?xml version="1.0" encoding="utf-8"?>
<D:propertyupdate xmlns:D="DAV:">
  <D:set>
    <D:prop>
      <C:calendar-description xmlns:C="urn:ietf:params:xml:ns:caldav">ICAL-OWNER-"+'-APOSTROPH</C:calendar-description>
    </D:prop>
  </D:set>
</D:propertyupdate>""", login="user:userpw")
            logging.info("response: %r", responses)
            response = responses[path_shared_r]
            assert not isinstance(response, int) and len(response) == 1
            status, prop = response["C:calendar-description"]
            assert status == 200 and not prop.text

            # verify overlay as user
            logging.info("\n*** PROPFIND collection user (overlay) -> ok")
            description = self._propfind_calendar_description(path_shared_r, login="user:userpw")
            assert description == 'ICAL-OWNER-"+\'-APOSTROPH'

            if db_type == "csv":
                db_path = os.path.join(self.colpath, "collection-db", "sharing.csv")
                db = open(db_path, "r")
                csv_raw = db.read()
                db.close()
                logging.debug("* Raw CSV:\n%s", csv_raw)

            # reload database by trigger restart with configure
            logging.info("\n*** reload database_type: %s", db_type)
            self.configure({"sharing": {"type": db_type}})
            # A rejected map update is HTTP 400 and is logged at error.
            unexpected = [
                line for line in caplog.text.splitlines()
                if "ERROR" in line and "/.sharing/v1/map/update" not in line]
            assert unexpected == []

            # verify overlay as user
            logging.info("\n*** PROPFIND collection user (overlay) -> ok")
            description = self._propfind_calendar_description(path_shared_r, login="user:userpw")
            assert description == 'ICAL-OWNER-"+\'-APOSTROPH'

            # execute PROPPATCH as user
            logging.info("\n*** PROPPATCH collection as user with risky char 'comma' for CSV -> ok")
            _, responses = self.proppatch(path_shared_r, """\
<?xml version="1.0" encoding="utf-8"?>
<D:propertyupdate xmlns:D="DAV:">
  <D:set>
    <D:prop>
      <C:calendar-description xmlns:C="urn:ietf:params:xml:ns:caldav">ICAL-OWNER-,-APOSTROPH</C:calendar-description>
    </D:prop>
  </D:set>
</D:propertyupdate>""", login="user:userpw")
            logging.info("response: %r", responses)
            response = responses[path_shared_r]
            assert not isinstance(response, int) and len(response) == 1
            status, prop = response["C:calendar-description"]
            assert status == 200 and not prop.text

            # verify overlay as user
            logging.info("\n*** PROPFIND collection user (overlay) -> ok")
            description = self._propfind_calendar_description(path_shared_r, login="user:userpw")
            assert description == 'ICAL-OWNER-,-APOSTROPH'

            if db_type == "csv":
                db_path = os.path.join(self.colpath, "collection-db", "sharing.csv")
                db = open(db_path, "r")
                csv_raw = db.read()
                db.close()
                logging.debug("* Raw CSV:\n%s", csv_raw)

            # reload database by trigger restart with configure
            logging.info("\n*** reload database_type: %s", db_type)
            self.configure({"sharing": {"type": db_type}})
            # A rejected map update is HTTP 400 and is logged at error.
            unexpected = [
                line for line in caplog.text.splitlines()
                if "ERROR" in line and "/.sharing/v1/map/update" not in line]
            assert unexpected == []

            # verify overlay as user
            logging.info("\n*** PROPFIND collection user (overlay) -> ok")
            description = self._propfind_calendar_description(path_shared_r, login="user:userpw")
            assert description == 'ICAL-OWNER-,-APOSTROPH'

            # execute PROPPATCH as user
            logging.info("\n*** PROPPATCH collection as user with risky char 'semicolon' for CSV -> ok")
            _, responses = self.proppatch(path_shared_r, """\
<?xml version="1.0" encoding="utf-8"?>
<D:propertyupdate xmlns:D="DAV:">
  <D:set>
    <D:prop>
      <C:calendar-description xmlns:C="urn:ietf:params:xml:ns:caldav">ICAL-OWNER-;-APOSTROPH</C:calendar-description>
    </D:prop>
  </D:set>
</D:propertyupdate>""", login="user:userpw")
            logging.info("response: %r", responses)
            response = responses[path_shared_r]
            assert not isinstance(response, int) and len(response) == 1
            status, prop = response["C:calendar-description"]
            assert status == 200 and not prop.text

            # verify overlay as user
            logging.info("\n*** PROPFIND collection user (overlay) -> ok")
            description = self._propfind_calendar_description(path_shared_r, login="user:userpw")
            assert description == 'ICAL-OWNER-;-APOSTROPH'

            if db_type == "csv":
                db_path = os.path.join(self.colpath, "collection-db", "sharing.csv")
                db = open(db_path, "r")
                csv_raw = db.read()
                db.close()
                logging.debug("* Raw CSV:\n%s", csv_raw)

            # reload database by trigger restart with configure
            logging.info("\n*** reload database_type: %s", db_type)
            self.configure({"sharing": {"type": db_type}})
            # A rejected map update is HTTP 400 and is logged at error.
            unexpected = [
                line for line in caplog.text.splitlines()
                if "ERROR" in line and "/.sharing/v1/map/update" not in line]
            assert unexpected == []

            # verify overlay as user
            logging.info("\n*** PROPFIND collection user (overlay) -> ok")
            description = self._propfind_calendar_description(path_shared_r, login="user:userpw")
            assert description == 'ICAL-OWNER-;-APOSTROPH'

    def test_sharing_api_map_propfind_overlay_api_delete(self) -> None:
        """share-by-map API usage tests related to proppatch."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "permit_properties_overlay": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        path_mapped = "/owner/calendarPFD.ics/"
        path_shared_r = "/user/calendarPFD-shared-by-owner-r.ics/"

        logging.info("\n*** prepare and test access")
        self.mkcalendar(path_mapped, login="owner:ownerpw")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            # check PROPFIND as owner
            logging.info("\n*** PROPFIND collection owner -> ok")
            _, responses = self.propfind(path_mapped, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <prop>
        <current-user-principal />
    </prop>
</propfind>""", login="owner:ownerpw")
            logging.info("response: %r", responses)
            response = responses[path_mapped]
            assert not isinstance(response, int) and len(response) == 1
            status, prop = response["D:current-user-principal"]
            assert status == 200 and len(prop) == 1
            element = prop.find(xmlutils.make_clark("D:href"))
            assert element is not None and element.text == "/owner/"

            # create map
            logging.info("\n*** create map user/owner:r -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            # enable map by user
            logging.info("\n*** enable map by user")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)

            # set properties by user
            logging.info("\n*** set properties by user (json)")
            json_dict = {}
            json_dict["PathOrToken"] = path_shared_r
            json_dict["Properties"] = {'ICAL:calendar-color': '#CCCCCC'}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="user:userpw", json_dict=json_dict)

            # check that properties are existing in map
            logging.info("\n*** list and check for properties (json->json)")
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user:userpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert answer_dict['Content'][0]['Properties']['ICAL:calendar-color'] == '#CCCCCC'

            # verify overlay as user
            logging.info("\n*** PROPFIND collection user (overlay) -> ok")
            propfind_calendar_color = get_file_content("propfind_calendar_color.xml")
            _, responses = self.propfind(path_shared_r, propfind_calendar_color, login="user:userpw")
            logging.info("response: %r", responses)
            response = responses[path_shared_r]
            assert not isinstance(response, int)
            status, prop = response["ICAL:calendar-color"]
            logging.debug("calendar-color: %r", prop.text)
            assert status == 200 and prop.text == "#CCCCCC"

            # clear properties by user
            logging.info("\n*** clear properties by user (json)")
            json_dict = {}
            json_dict["PathOrToken"] = path_shared_r
            json_dict["Properties"] = {}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="user:userpw", json_dict=json_dict)

            # check that properties are cleared
            logging.info("\n*** list and check for cleared properties (json->json)")
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user:userpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert answer_dict['Content'][0]['Properties'] is not None

            # verify overlay as user
            logging.info("\n*** PROPFIND collection user (overlay no longer exists) -> ok")
            propfind_calendar_color = get_file_content("propfind_calendar_color.xml")
            _, responses = self.propfind(path_shared_r, propfind_calendar_color, login="user:userpw")
            logging.info("response: %r", responses)
            response = responses[path_shared_r]
            assert not isinstance(response, int)
            status, prop = response["ICAL:calendar-color"]
            logging.debug("calendar-color: %r", prop.text)
            assert status == 404

    def test_sharing_api_map_propfind_overlay_api_permissions(self) -> None:
        """share-by-map API usage tests related to proppatch."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        path_mapped = "/owner/calendarPFOAP.ics/"
        path_shared_r = "/user/calendarPFOAP-shared-by-owner-r.ics/"

        logging.info("\n*** prepare and test access")
        self.mkcalendar(path_mapped, login="owner:ownerpw")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            # check PROPFIND as owner
            logging.info("\n*** PROPFIND collection owner -> ok")
            _, responses = self.propfind(path_mapped, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <prop>
        <current-user-principal />
    </prop>
</propfind>""", login="owner:ownerpw")
            logging.info("response: %r", responses)
            response = responses[path_mapped]
            assert not isinstance(response, int) and len(response) == 1
            status, prop = response["D:current-user-principal"]
            assert status == 200 and len(prop) == 1
            element = prop.find(xmlutils.make_clark("D:href"))
            assert element is not None and element.text == "/owner/"

            # execute PROPPATCH as owner
            logging.info("\n*** PROPPATCH collection owner -> ok")
            self._proppatch_calendar_color(path_mapped, login="owner:ownerpw", color="#AAAAAA")

            # verify PROPPATCH by owner
            logging.info("\n*** PROPFIND collection owner (verify collection change) -> ok")
            color = self._propfind_calendar_color(path_mapped, login="owner:ownerpw")
            assert color == "#AAAAAA"

            # create map
            logging.info("\n*** create map user/owner:r -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** list (json->json) db=" + db_type)
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert answer_dict['Content'][0]['Permissions'] == "r"

            # enable map by user
            logging.info("\n*** enable map by user")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)

            logging.info("\n*** list after enable (json->json) db=" + db_type)
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert answer_dict['Content'][0]['Permissions'] == "r"

            # verify overlay as user
            logging.info("\n*** PROPFIND collection user (overlay, color back to owner) -> ok")
            color = self._propfind_calendar_color(path_shared_r, login="user:userpw")
            assert color == "#AAAAAA"

            self.configure({"sharing": {"permit_properties_overlay": False}})

            # update map by user
            logging.info("\n*** update map by user (json) -> 403 (no overlay permitted)")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Properties'] = {"ICAL:calendar-color": "#BBBBBB"}
            _, headers, answer = self._sharing_api_json("map", "update", check=403, login="user:userpw", json_dict=json_dict)

            self.configure({"sharing": {"permit_properties_overlay": True}})

            logging.info("\n*** update map by user (json) -> 200 (overlay permitted)")
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="user:userpw", json_dict=json_dict)

            # verify overlay as user
            logging.info("\n*** PROPFIND collection user (overlay) -> ok")
            color = self._propfind_calendar_color(path_shared_r, login="user:userpw")
            assert color == "#BBBBBB"

            # one property have to be visible
            logging.info("\n*** list check for one property (json->json)")
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert 'ICAL:calendar-color' in answer_dict['Content'][0]['Properties']
            assert answer_dict['Content'][0]['Properties']['ICAL:calendar-color'] == "#BBBBBB"

            # update map by owner
            logging.info("\n*** update map by owner (disable property overlay)")
            json_dict = {}
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Permissions'] = "rp"
            json_dict['User'] = "user"
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** list after update by owner (json->json) db=" + db_type)
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert answer_dict['Content'][0]['Permissions'] == "rp"

            logging.info("\n*** update map by user (json) -> 403 (no overlay permitted by share permissions)")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Properties'] = {"ICAL:calendar-color": "#CCCCCC"}
            _, headers, answer = self._sharing_api_json("map", "update", check=403, login="user:userpw", json_dict=json_dict)

            # one property have to be visible
            logging.info("\n*** list check for one property (json->json)")
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert 'ICAL:calendar-color' in answer_dict['Content'][0]['Properties']
            assert answer_dict['Content'][0]['Properties']['ICAL:calendar-color'] == "#BBBBBB"

            # verify overlay as user
            logging.info("\n*** PROPFIND collection user (overlay) -> ok")
            color = self._propfind_calendar_color(path_shared_r, login="user:userpw")
            assert color == "#BBBBBB"

            # update map by owner
            logging.info("\n*** update map by owner (disable property overlay)")
            json_dict = {}
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Permissions'] = "rP"
            json_dict['User'] = "user"
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            # one property have to be visible
            logging.info("\n*** list check for one property (json->json)")
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert 'ICAL:calendar-color' in answer_dict['Content'][0]['Properties']
            assert answer_dict['Content'][0]['Properties']['ICAL:calendar-color'] == "#BBBBBB"

            logging.info("\n*** update map by user (json) -> 200 (overlay permitted by share permissions)")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Properties'] = {"ICAL:calendar-color": "#CCCCCC"}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="user:userpw", json_dict=json_dict)

            # verify overlay as user
            logging.info("\n*** PROPFIND collection user (overlay) -> ok")
            color = self._propfind_calendar_color(path_shared_r, login="user:userpw")
            assert color == "#CCCCCC"

            self.configure({"sharing": {"permit_properties_overlay": True}})

            # update map by owner
            logging.info("\n*** update map by owner (disable property overlay)")
            json_dict = {}
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Permissions'] = "rp"
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            # one property have to be visible
            logging.info("\n*** list check for one property (json->json)")
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert 'ICAL:calendar-color' in answer_dict['Content'][0]['Properties']
            assert answer_dict['Content'][0]['Properties']['ICAL:calendar-color'] == "#CCCCCC"

            logging.info("\n*** update map by user (json) -> 403 (overlay permitted but denied by share permissions)")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Properties'] = {"ICAL:calendar-color": "#EEEEEE"}
            _, headers, answer = self._sharing_api_json("map", "update", check=403, login="user:userpw", json_dict=json_dict)

    def test_sharing_api_map_propfind_overlay_proppatch(self) -> None:
        """share-by-map API usage tests related to proppatch."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": "True",
                                    "permit_create_token": "True",
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            path_mapped = "/owner/calendarPFP-" + db_type + ".ics/"
            path_shared_r = "/user/calendarPFP-shared-by-owner-r-" + db_type + ".ics/"
            self.mkcalendar(path_mapped, login="owner:ownerpw")

            # check PROPFIND as owner
            logging.info("\n*** PROPFIND collection owner -> ok")
            _, responses = self.propfind(path_mapped, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <prop>
        <current-user-principal />
    </prop>
</propfind>""", login="owner:ownerpw")
            logging.info("response: %r", responses)
            response = responses[path_mapped]
            assert not isinstance(response, int) and len(response) == 1
            status, prop = response["D:current-user-principal"]
            assert status == 200 and len(prop) == 1
            element = prop.find(xmlutils.make_clark("D:href"))
            assert element is not None and element.text == "/owner/"

            # execute PROPPATCH as owner
            logging.info("\n*** PROPPATCH collection owner -> ok")
            self._proppatch_calendar_color(path_mapped, login="owner:ownerpw", color="#AAAAAA")

            # verify PROPPATCH by owner
            logging.info("\n*** PROPFIND collection owner (verify collection change) -> ok")
            color = self._propfind_calendar_color(path_mapped, login="owner:ownerpw")
            assert color == "#AAAAAA"

            # create map
            logging.info("\n*** create map user/owner:rP -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Permissions'] = "rP"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            # enable map by user
            logging.info("\n*** enable map by user")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)

            # check PROPFIND/privileges item as user
            logging.info("\n*** PROPFIND/privileges item as user -> calendar")
            privileges_list = self._propfind_privileges(path_shared_r, login="user:userpw")
            assert "D:read" in privileges_list
            assert "D:write-content" not in privileges_list
            assert "D:write-properties" in privileges_list
            assert "D:write" not in privileges_list
            assert "D:all" not in privileges_list

            # verify PROPPATCH as user
            logging.info("\n*** PROPFIND collection user -> color #AAAAAA")
            color = self._propfind_calendar_color(path_shared_r, login="user:userpw")
            assert color == "#AAAAAA"

            # execute PROPPATCH as user
            logging.info("\n*** PROPPATCH collection user -> ok")
            self._proppatch_calendar_color(path_shared_r, login="user:userpw", color="#BBBBBB")

            logging.info("\n*** list (json->json)")
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1

            logging.info("\n*** list (json->csv)")
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/csv")

            logging.info("\n*** list (json->txt)")
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict, accept="text/plain")

            # verify overlay as user
            logging.info("\n*** PROPFIND collection user (overlay) -> ok")
            color = self._propfind_calendar_color(path_shared_r, login="user:userpw")
            assert color == "#BBBBBB"

            # verify overlay not visible by owner
            logging.info("\n*** PROPFIND collection owner (no collection change) -> ok")
            color = self._propfind_calendar_color(path_mapped, login="owner:ownerpw")
            assert color == "#AAAAAA"

            # execute PROPPATCH as user (delete color)
            logging.info("\n*** PROPPATCH collection user (delete color) -> ok")
            self._proppatch_calendar_color_remove(path_shared_r, login="user:userpw")

            # verify overlay as user
            logging.info("\n*** PROPFIND collection user (overlay, color back to owner) -> ok")
            color = self._propfind_calendar_color(path_shared_r, login="user:userpw")
            assert color == "#AAAAAA"

            # update map by owner
            logging.info("\n*** update map by owner (disable property overlay)")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Permissions'] = "rwe"
            json_dict['User'] = "user"
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            # execute PROPPATCH as user
            logging.info("\n*** PROPPATCH collection user (set color/collection) -> ok")
            self._proppatch_calendar_color(path_shared_r, login="user:userpw", color="#DDDDDD")

            # verify overlay as user
            logging.info("\n*** PROPFIND collection user (collection color changed) -> ok")
            color = self._propfind_calendar_color(path_shared_r, login="user:userpw")
            assert color == "#DDDDDD"

            # verify overlay visible by owner
            logging.info("\n*** PROPFIND collection owner (visible change by user) -> ok")
            color = self._propfind_calendar_color(path_mapped, login="owner:ownerpw")
            assert color == "#DDDDDD"

            # update map by owner
            logging.info("\n*** update map by owner (enable property overlay)")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Permissions'] = "rwE"
            json_dict['User'] = "user"
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            # execute PROPPATCH as user
            logging.info("\n*** PROPPATCH collection user (set color rw, enforce overlay enabled by default) -> ok")
            self._proppatch_calendar_color(path_shared_r, login="user:userpw", color="#EEEEEE")

            # verify overlay visible by owner
            logging.info("\n*** PROPFIND collection owner (invisible change by user) -> ok")
            color = self._propfind_calendar_color(path_mapped, login="owner:ownerpw")
            assert color == "#DDDDDD"

            # verify overlay as user
            logging.info("\n*** PROPFIND collection user (overlay: color) -> ok")
            color = self._propfind_calendar_color(path_shared_r, login="user:userpw")
            assert color == "#EEEEEE"

            # update map by owner
            logging.info("\n*** update map by owner (enable property overlay)")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Permissions'] = "rwe"
            json_dict['User'] = "user"
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            # execute PROPPATCH as user
            logging.info("\n*** PROPPATCH collection user (set color rwe, enforce overlay enabled by default) -> ok")
            self._proppatch_calendar_color(path_shared_r, login="user:userpw", color="#EEEE00")

            # verify overlay visible by owner
            logging.info("\n*** PROPFIND collection owner (visible change) -> ok")
            color = self._propfind_calendar_color(path_mapped, login="owner:ownerpw")
            assert color == "#EEEE00"

            self.configure({"sharing": {"enforce_properties_overlay": False}})

            # update map by owner
            logging.info("\n*** update map by owner (enable property overlay)")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Permissions'] = "rw"
            json_dict['User'] = "user"
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** PROPPATCH collection user (set color rwe but enforce disabled) -> ok")
            self._proppatch_calendar_color(path_shared_r, login="user:userpw", color="#FFFFFF")

            # verify visible by owner
            logging.info("\n*** PROPFIND collection owner (visible change) -> ok")
            color = self._propfind_calendar_color(path_mapped, login="owner:ownerpw")
            assert color == "#FFFFFF"

    def test_sharing_api_map_propfind_overlay_partial(self) -> None:
        """share-by-map API usage tests related to partial overlay."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "permit_properties_overlay": "True",
                                    "enforce_properties_overlay": "True",
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            path_mapped = "/owner/calendarPFP-" + db_type + ".ics/"
            path_shared_r = "/user/calendarPFP-shared-by-owner-r-" + db_type + ".ics/"
            self.mkcalendar(path_mapped, login="owner:ownerpw")

            # check PROPFIND as owner
            logging.info("\n*** PROPFIND collection owner -> ok")
            _, responses = self.propfind(path_mapped, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <prop>
        <current-user-principal />
    </prop>
</propfind>""", login="owner:ownerpw")
            logging.info("response: %r", responses)
            response = responses[path_mapped]
            assert not isinstance(response, int) and len(response) == 1
            status, prop = response["D:current-user-principal"]
            assert status == 200 and len(prop) == 1
            element = prop.find(xmlutils.make_clark("D:href"))
            assert element is not None and element.text == "/owner/"

            # execute PROPPATCH color as owner
            logging.info("\n*** PROPPATCH color collection owner -> ok")
            self._proppatch_calendar_color(path_mapped, login="owner:ownerpw", color="#AAAAAA")

            # verify PROPPATCH color by owner
            logging.info("\n*** PROPFIND color collection owner (verify collection change) -> ok")
            color = self._propfind_calendar_color(path_mapped, login="owner:ownerpw")
            assert color == "#AAAAAA"

            # execute PROPPATCH description as owner
            logging.info("\n*** PROPPATCH description collection owner -> ok")
            self._proppatch_calendar_description(path_mapped, login="owner:ownerpw", description="OWNER")

            # verify PROPPATCH description by owner
            logging.info("\n*** PROPFIND description collection owner (verify collection change) -> ok")
            description = self._propfind_calendar_description(path_mapped, login="owner:ownerpw")
            assert description == "OWNER"

            # create map
            logging.info("\n*** create map user/owner:rP -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Permissions'] = "rP"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            # enable map by user
            logging.info("\n*** enable map by user")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)

            # verify PROPPATCH as user
            logging.info("\n*** PROPFIND color collection user -> #AAAAAA")
            color = self._propfind_calendar_color(path_shared_r, login="user:userpw")
            assert color == "#AAAAAA"

            logging.info("\n*** PROPFIND description collection collection user -> ok")
            description = self._propfind_calendar_description(path_shared_r, login="user:userpw")
            assert description == "OWNER"

            # execute PROPPATCH color as user
            logging.info("\n*** PROPPATCH color collection user -> ok")
            self._proppatch_calendar_color(path_shared_r, login="user:userpw", color="#BBBBBB")

            # one property has to be visible
            logging.info("\n*** list (json->json)")
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert 'ICAL:calendar-color' in answer_dict['Content'][0]['Properties']
            assert answer_dict['Content'][0]['Properties']['ICAL:calendar-color'] == "#BBBBBB"

            # execute PROPPATCH description as user
            logging.info("\n*** PROPPATCH description collection user -> ok")
            self._proppatch_calendar_description(path_shared_r, login="user:userpw", description="USER")

            # both properties have to be visible
            logging.info("\n*** list check for both properties (json->json)")
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert 'ICAL:calendar-color' in answer_dict['Content'][0]['Properties']
            assert answer_dict['Content'][0]['Properties']['ICAL:calendar-color'] == "#BBBBBB"
            assert 'C:calendar-description' in answer_dict['Content'][0]['Properties']
            assert answer_dict['Content'][0]['Properties']['C:calendar-description'] == "USER"

            # verify PROPPATCH as user
            logging.info("\n*** PROPFIND color collection user -> #BBBBBB")
            color = self._propfind_calendar_color(path_shared_r, login="user:userpw")
            assert color == "#BBBBBB"

            logging.info("\n*** PROPFIND description collection collection user -> ok")
            description = self._propfind_calendar_description(path_shared_r, login="user:userpw")
            assert description == "USER"

            # execute PROPPATCH DELETE description as user
            logging.info("\n*** PROPPATCH DELETE description collection user -> ok")
            self._proppatch_calendar_description_remove(path_shared_r, login="user:userpw")

            # one property has to survive
            logging.info("\n*** list check for still one property (json->json)")
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert 'ICAL:calendar-color' in answer_dict['Content'][0]['Properties']
            assert answer_dict['Content'][0]['Properties']['ICAL:calendar-color'] == "#BBBBBB"

            # set properties by user using API
            logging.info("\n*** set properties by user color overwrite (json)")
            json_dict = {}
            json_dict["PathOrToken"] = path_shared_r
            json_dict["Properties"] = {'ICAL:calendar-color': '#CCCCCC'}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="user:userpw", json_dict=json_dict)

            # one property has to survive
            logging.info("\n*** list check for still one property (json->json)")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert 'ICAL:calendar-color' in answer_dict['Content'][0]['Properties']
            assert answer_dict['Content'][0]['Properties']['ICAL:calendar-color'] == "#CCCCCC"
            assert 'C:calendar-description' not in answer_dict['Content'][0]['Properties']

            # set property by user using API
            logging.info("\n*** set properties by user description extension (json)")
            json_dict = {}
            json_dict["PathOrToken"] = path_shared_r
            json_dict["Properties"] = {'C:calendar-description': 'USER-OWNER'}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="user:userpw", json_dict=json_dict)

            # both properties have to be visible
            logging.info("\n*** list check for both properties (json->json)")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert 'ICAL:calendar-color' in answer_dict['Content'][0]['Properties']
            assert answer_dict['Content'][0]['Properties']['ICAL:calendar-color'] == "#CCCCCC"
            assert 'C:calendar-description' in answer_dict['Content'][0]['Properties']
            assert answer_dict['Content'][0]['Properties']['C:calendar-description'] == "USER-OWNER"

            # delete property by user using API
            logging.info("\n*** delete property by user color (json)")
            json_dict = {}
            json_dict["PathOrToken"] = path_shared_r
            json_dict["Properties"] = {'ICAL:calendar-color': ''}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="user:userpw", json_dict=json_dict)

            # only one property has to be visible
            logging.info("\n*** list check for single properties (json->json)")
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert 'ICAL:calendar-color' not in answer_dict['Content'][0]['Properties']
            assert 'C:calendar-description' in answer_dict['Content'][0]['Properties']
            assert answer_dict['Content'][0]['Properties']['C:calendar-description'] == "USER-OWNER"

            # clear all propertie by user using API
            logging.info("\n*** delete property by user color (json)")
            json_dict = {}
            json_dict["PathOrToken"] = path_shared_r
            json_dict["Properties"] = {}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="user:userpw", json_dict=json_dict)

            # no property has to be visible
            logging.info("\n*** list check empty properties (json->json)")
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert 'ICAL:calendar-color' not in answer_dict['Content'][0]['Properties']
            assert 'C:calendar-description' not in answer_dict['Content'][0]['Properties']

            # set properties by user using API
            logging.info("\n*** set properties by user (json)")
            json_dict = {}
            json_dict["PathOrToken"] = path_shared_r
            json_dict["Properties"] = {'C:calendar-description': 'USER-OWNER', 'ICAL:calendar-color': '#DDDDDD'}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="user:userpw", json_dict=json_dict)

            # both properties have to be visible
            logging.info("\n*** list check for both properties (json->json)")
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert 'ICAL:calendar-color' in answer_dict['Content'][0]['Properties']
            assert 'C:calendar-description' in answer_dict['Content'][0]['Properties']

            # delete on property by user using API
            logging.info("\n*** delete property by user color (json)")
            json_dict = {}
            json_dict["PathOrToken"] = path_shared_r
            json_dict["Properties"] = {'C:calendar-description': ''}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="user:userpw", json_dict=json_dict)

            # one property have to be visible
            logging.info("\n*** list check for one property (json->json)")
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert 'ICAL:calendar-color' in answer_dict['Content'][0]['Properties']
            assert 'C:calendar-description' not in answer_dict['Content'][0]['Properties']

            # delete all properties by user using API
            logging.info("\n*** delete all properties by user (json)")
            json_dict = {}
            json_dict["PathOrToken"] = path_shared_r
            json_dict["Properties"] = {}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="user:userpw", json_dict=json_dict)

            # no property has to be visible
            logging.info("\n*** list check empty properties (json->json)")
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            assert 'ICAL:calendar-color' not in answer_dict['Content'][0]['Properties']
            assert 'C:calendar-description' not in answer_dict['Content'][0]['Properties']

    def test_sharing_api_map_vcf_bday_basic(self) -> None:
        """share-by-map with conversion=bday basic tests."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_properties_overlay": "True",
                                    "enforce_properties_overlay": "True",
                                    "collection_by_map": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "response_header_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            path_mapped = "/owner/adressbook-" + db_type + ".vcf/"
            path_shared_r = "/user/calendar-bday-abook-shared-by-owner-r-" + db_type + ".ics/"
            self.create_addressbook(path_mapped, login="owner:ownerpw")

            # set color
            self._proppatch_calendar_color(path_mapped, login="owner:ownerpw", color="#AACCFF")

            contact = get_file_content("contact1.vcf")
            path = path_mapped + "/contact1.vcf"
            self.put(path, contact, login="owner:ownerpw")

            contact = get_file_content("contact2-with-bday.vcf")
            path = path_mapped + "/contact2-with-bday.vcf"
            self.put(path, contact, login="owner:ownerpw")

            contact = get_file_content("contact3-with-bday.vcf")
            path = path_mapped + "/contact3-with-bday.vcf"
            self.put(path, contact, login="owner:ownerpw")

            # check PROPFIND as owner
            logging.info("\n*** PROPFIND collection owner -> ok")
            _, responses = self.propfind(path_mapped, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
<propname />
</propfind>""", login="owner:ownerpw")
            logging.info("response: %r", responses)
            response = responses[path_mapped]
            assert not isinstance(response, int)
            assert "CR:supported-address-data" in response

            # execute GET as owner
            logging.info("\n*** GET VCF collection owner -> ok")
            _, headers, answer = self.request("GET", path_mapped, login="owner:ownerpw")
            assert "contact1" in answer
            assert "contact2" in answer
            # title from fallback
            assert 'Content-Disposition' in headers
            assert 'Address%20book.vcf' in headers['Content-Disposition']

            # create map with unsupported permissions
            logging.info("\n*** create map(bday) user/owner:r -> fail")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Conversion'] = "bday"
            json_dict['Permissions'] = "rw"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=400, login="owner:ownerpw", json_dict=json_dict)

            # create map
            logging.info("\n*** create map(bday) user/owner:r -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Conversion'] = "bday"
            json_dict['Permissions'] = "rP"
            json_dict['Enabled'] = True
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            # update map with (denied) conversion change
            logging.info("\n*** update map(bday), try to change Conversion -> fail")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Conversion'] = "none"
            _, headers, answer = self._sharing_api_json("map", "update", check=400, login="owner:ownerpw", json_dict=json_dict)

            # update map with same conversion
            logging.info("\n*** update map(bday) with equal Conversion -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Conversion'] = "bday"
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            # enable map by user
            logging.info("\n*** enable map(bday) by user")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)

            # list by user
            logging.info("\n*** list by user")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user:userpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1
            row = answer_dict['Content'][0]
            assert row['ShareType'] == "map"
            assert row['Conversion'] == "bday"

            # check PROPFIND collection as user
            logging.info("\n*** PROPFIND collection as user -> calendar")
            response = self._propfind_allprop(path_shared_r, login="user:userpw")
            logging.debug("response: %r", response)
            assert "CR:supported-address-data" not in response
            assert "D:sync-token" not in response
            assert "C:supported-calendar-component-set" in response
            assert "D:current-user-privilege-set" in response
            assert "D:displayname" in response
            status, prop = response["D:displayname"]
            assert status == 200
            assert prop.text is not None
            assert "(BDAY)" in prop.text

            logging.info("\n*** PROPFIND collection as user (color) -> same as abook")
            color = self._propfind_calendar_color(path_shared_r, login="user:userpw")
            assert color == "#AACCFF"

            logging.info("\n*** PROPFIND collection as user (calendar-description) -> not set")
            description = self._propfind_calendar_description(path_shared_r, login="user:userpw")
            assert description is None

            logging.info("\n*** update map(bday) user/owner:r with not supported elements -> 403")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Properties'] = {"CR:addressbook-description": "owner-test-abook1-bday"}
            _, headers, answer = self._sharing_api_json("map", "update", check=400, login="owner:ownerpw", json_dict=json_dict)
            json_dict['Properties'] = {"INF:addressbook-color": "#001122"}
            _, headers, answer = self._sharing_api_json("map", "update", check=400, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** update map(bday) user/owner:r -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Properties'] = {"D:displayname": "Test-BDAY", "ICAL:calendar-color": "#BBDDAAA", "C:calendar-description": "Test-BDAY-DESC"}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            # check PROPFIND collection as user
            logging.info("\n*** PROPFIND collection as user -> check display name without BDAY")
            response = self._propfind_allprop(path_shared_r, login="user:userpw")
            logging.debug("response: %r", response)
            assert "D:displayname" in response
            status, prop = response["D:displayname"]
            assert status == 200
            assert prop.text is not None
            assert "(BDAY)" not in prop.text
            assert prop.text == "Test-BDAY"

            logging.info("\n*** PROPFIND collection as user (calendar-description)")
            description = self._propfind_calendar_description(path_shared_r, login="user:userpw")
            assert description == "Test-BDAY-DESC"

            logging.info("\n*** PROPFIND collection as user (calendar-color)")
            color = self._propfind_calendar_color(path_shared_r, login="user:userpw")
            assert color == "#BBDDAAA"

            logging.info("\n*** PROPPATCH collection as user (calendar-color)")
            self._proppatch_calendar_color(path_shared_r, login="user:userpw", color="#BBCCFF")

            logging.info("\n*** PROPFIND collection as user (calendar-color)-> by-user-changed color")
            color = self._propfind_calendar_color(path_shared_r, login="user:userpw")
            assert color == "#BBCCFF"

            logging.info("\n*** PROPFIND item as user -> calendar")
            response = self._propfind_allprop(path_shared_r + "contact2-with-bday.ics", login="user:userpw")
            logging.debug("response: %r", response)
            assert "CR:supported-address-data" not in response
            assert "D:sync-token" not in response
            assert "D:current-user-privilege-set" in response

            logging.info("\n*** PROPFIND item as user with unsupported bday conversion -> not found")
            response = self._propfind_allprop(path_shared_r + "contact1.ics", login="user:userpw", check=404)

            # check PROPFIND/privileges collection as user
            logging.info("\n*** PROPFIND/privileges collection as user -> calendar")
            privileges_list = self._propfind_privileges(path_shared_r, login="user:userpw")
            assert "D:read" in privileges_list
            assert "D:write-content" not in privileges_list
            assert "D:write-properties" in privileges_list
            assert "D:write" not in privileges_list
            assert "D:all" not in privileges_list

            # verify content as user
            logging.info("\n*** GET collection user -> ok")
            _, headers, answer = self.request("GET", path_shared_r, login="user:userpw")
            assert "BEGIN:VCARD" not in answer
            assert "BEGIN:VCALENDAR" in answer
            assert "RRULE:FREQ=YEARLY" in answer
            assert "DTSTART;VALUE=DATE:19700101" in answer
            assert "DTEND;VALUE=DATE:19700102" in answer
            assert "TRANSP:TRANSPARENT" in answer
            assert "DESCRIPTION:BDAY=1970-01-01" in answer
            assert "CATEGORIES:Birthday" in answer
            # content type must be adjusted
            assert 'Content-Type' in headers
            assert 'text/calendar' in headers['Content-Type']
            # title from Properties
            assert 'Content-Disposition' in headers
            assert 'Test-BDAY.ics' in headers['Content-Disposition']

            # verify report as user
            logging.info("\n*** REPORT collection user -> ok")
            _, responses = self.report(path_shared_r, """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop xmlns:D="DAV:">
        <D:getetag/>
    </D:prop>
</C:calendar-query>""", login="user:userpw")
            logging.debug("responses: %r", responses)
            assert path_shared_r + "contact2-with-bday.ics" in responses
            assert path_shared_r + "contact3-with-bday.ics" in responses
            assert path_shared_r + "contact1.ics" not in responses

            # get elements as user
            logging.info("\n*** REPORT collection entries user -> ok")
            _, responses = self.report(path_shared_r, """\
<?xml version="1.0"?>
<C:calendar-multiget xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
   <prop>
     <getetag />
     <C:calendar-data />
   </prop>
   <href>""" + path_shared_r + "contact2-with-bday.ics" + """</href>
   <href>""" + path_shared_r + "contact3-with-bday.ics" + """</href>
</C:calendar-multiget>""", login="user:userpw")
            logging.debug("responses: %r", responses)
            assert path_shared_r + "contact2-with-bday.ics" in responses
            assert path_shared_r + "contact3-with-bday.ics" in responses
            assert path_shared_r + "contact1.ics" not in responses

            # verify content as user
            logging.info("\n*** GET item (vcf) as user -> 404")
            _, headers, answer = self.request("GET", path_shared_r + "contact2-with-bday.vcf", login="user:userpw", check=404)

            # verify content as user
            logging.info("\n*** GET item (ics) as user -> ok")
            _, headers, answer = self.request("GET", path_shared_r + "contact2-with-bday.ics", login="user:userpw")
            logging.debug("resonse: %r", answer)
            assert "BEGIN:VCARD" not in answer
            assert "BEGIN:VCALENDAR" in answer
            assert "RRULE:FREQ=YEARLY" in answer
            assert "DTSTART;VALUE=DATE:19700101" in answer
            assert "DTEND;VALUE=DATE:19700102" in answer
            assert "TRANSP:TRANSPARENT" in answer
            assert "DESCRIPTION:BDAY=1970-01-01" in answer
            assert "CATEGORIES:Birthday" in answer
            assert "CLASS:PRIVATE" in answer
            assert "STATUS:CONFIRMED" in answer
            # content type must be adjusted
            assert 'Content-Type' in headers
            assert 'text/calendar' in headers['Content-Type']
            # title from Properties
            assert 'Content-Disposition' not in headers

            # get a single item which is not exsting on conversion
            logging.info("\n*** GET item as  user -> ok")
            _, headers, answer = self.request("GET", path_shared_r + "contact1.ics", login="user:userpw", check=404)

            # timerange filter elements as user
            logging.info("\n*** REPORT collection entries with timerange user -> ok")
            _, responses = self.report(path_shared_r, """\
<?xml version="1.0"?>
 <C:calendar-query xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
   <prop>
     <getcontenttype />
     <getetag />
     <C:calendar-data />
   </prop>
   <C:filter>
     <C:comp-filter name="VCALENDAR">
       <C:comp-filter name="VEVENT">
         <C:time-range start="20251124T000000Z" end="20260715T000000Z" />
       </C:comp-filter>
     </C:comp-filter>
   </C:filter>
</C:calendar-query>""", login="user:userpw")
            logging.debug("responses: %r", responses)
            assert path_shared_r + "contact2-with-bday.ics" in responses
            assert path_shared_r + "contact3-with-bday.ics" in responses
            assert path_shared_r + "contact1.ics" not in responses

            logging.info("\n*** PROPFIND collection entries user -> ok")
            _, responses = self.propfind(path_shared_r, """\
<?xml version="1.0"?>
 <propfind xmlns="DAV:">
   <prop>
     <getcontenttype />
     <resourcetype />
     <getetag />
   </prop>
</propfind>""", login="user:userpw", HTTP_DEPTH="1")
            logging.debug("responses: %r", responses)
            assert path_shared_r + "contact2-with-bday.ics" in responses
            assert path_shared_r + "contact3-with-bday.ics" in responses
            assert path_shared_r + "contact1.ics" not in responses
            response = responses[path_shared_r + "contact2-with-bday.ics"]
            assert not isinstance(response, int)
            status, prop = response["D:getcontenttype"]
            assert "text/calendar" in str(prop.text)

            # delete item as user
            logging.info("\n*** DELETE item as  user -> 403")
            _, responses = self.delete(path_shared_r + "contact2-with-bday.ics", login="user:userpw", check=403)

    def test_sharing_api_map_vcf_bday_template(self) -> None:
        """share-by-map with conversion=bday template tests."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_properties_overlay": "True",
                                    "enforce_properties_overlay": "True",
                                    "collection_by_map": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "response_header_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            path_mapped = "/owner/adressbook-" + db_type + ".vcf/"
            path_shared_r = "/user/calendar-bday-abook-shared-by-owner-r-" + db_type + ".ics/"
            self.create_addressbook(path_mapped, login="owner:ownerpw")

            contact2 = get_file_content("contact2-with-bday.vcf")
            path2 = path_mapped + "/contact2-with-bday.vcf"
            path_shared_2 = path_shared_r + "/contact2-with-bday.ics"
            self.put(path2, contact2, login="owner:ownerpw")

            contact3 = get_file_content("contact3-with-bday.vcf")
            path3 = path_mapped + "/contact3-with-bday.vcf"
            path_shared_3 = path_shared_r + "/contact3-with-bday.ics"
            self.put(path3, contact3, login="owner:ownerpw")

            # create map
            logging.info("\n*** create map(bday) user/owner:r -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Conversion'] = "bday"
            json_dict['Permissions'] = "rP"
            json_dict['Enabled'] = True
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            json_dict['Properties'] = {"D:displayname": "Test-BDAY"}
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            # enable map by user
            logging.info("\n*** enable map(bday) by user")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)

            self.configure({"sharing": {
                "conversion_bday_summary_template": "[{fn}|{n:f} {n:g} {n:a}|{nickname}] (BDAY)",
                "conversion_bday_description_template": "BDAY={year}-{month}-{day}",
                "conversion_bday_alarm_trigger_template": "-15H;BDAY tomorrow$9H;BDAY today",
                }})

            # verify content as user
            logging.info("\n*** GET collection user format:default -> ok")
            _, headers, answer = self.request("GET", path_shared_2, login="user:userpw")
            assert "SUMMARY:Test-FN (BDAY)" in answer

            self.configure({"sharing": {"conversion_bday_summary_template": "[{fn}|{n:f} {n:g} {n:a}|{nickname}] (Birthday)"}})
            logging.info("\n*** GET collection user format with fn+Birthday -> ok")
            _, headers, answer = self.request("GET", path_shared_2, login="user:userpw")
            assert "SUMMARY:Test-FN (Birthday)" in answer

            self.configure({"sharing": {"conversion_bday_summary_template": "[{n:f} {n:g} {n:a}|{fn}|{nickname}] (Birthday)"}})
            logging.info("\n*** GET collection user format:n -> ok")
            _, headers, answer = self.request("GET", path_shared_2, login="user:userpw")
            assert "SUMMARY:FamilyTest GivenTest AdditionalsTest (Birthday)" in answer

            self.configure({"sharing": {"conversion_bday_summary_template": "[{nickname}|{n:f} {n:g} {n:a}|{fn}] (Birthday)"}})
            logging.info("\n*** GET collection user format:nickname -> ok")
            _, headers, answer = self.request("GET", path_shared_2, login="user:userpw")
            assert "SUMMARY:Test-NICKNAME (Birthday)" in answer

            self.configure({"sharing": {"conversion_bday_summary_template": "{nickname} (Birthday)"}})
            logging.info("\n*** GET collection user format:nickname not resolvable -> ok")
            _, headers, answer = self.request("GET", path_shared_3, login="user:userpw")
            assert "SUMMARY:!nickname! (Birthday)" in answer

            self.configure({"sharing": {"conversion_bday_summary_template": "[{nickname}|{nickname}|{fn}] (Birthday)"}})
            logging.info("\n*** GET collection user format:nickname with fn fallback -> ok")
            _, headers, answer = self.request("GET", path_shared_3, login="user:userpw")
            assert "SUMMARY:Test-FN-C3 (Birthday)" in answer

            self.configure({"sharing": {"conversion_bday_summary_template": "[{nickname}|{nickname}|{n:g} {n:f}] (Birthday)"}})
            logging.info("\n*** GET collection user format:nickname with n fallback -> ok")
            _, headers, answer = self.request("GET", path_shared_3, login="user:userpw")
            assert "SUMMARY:Given3Test Family3Test (Birthday)" in answer

            self.configure({"sharing": {"conversion_bday_summary_template": "[{nickname}|{nickname}|{n:f}, {n:g}] (Birthday)"}})
            logging.info("\n*** GET collection user format:nickname with n fallback -> ok")
            _, headers, answer = self.request("GET", path_shared_3, login="user:userpw")
            assert "SUMMARY:Family3Test\\, Given3Test (Birthday)" in answer

            self.configure({"sharing": {"conversion_bday_summary_template": "[{nickname}|{nickname}|{n:f} {n:g} {n:a}] (Birthday)"}})
            logging.info("\n*** GET collection user format:nickname with n fallback -> ok")
            _, headers, answer = self.request("GET", path_shared_3, login="user:userpw")
            assert "SUMMARY:Family3Test Given3Test !n:a! (Birthday)" in answer
            assert "DESCRIPTION:BDAY=1990-01-01" in answer

            self.configure({"sharing": {"conversion_bday_description_template": "Birthday={year}{month}{day}"}})
            logging.info("\n*** GET collection user format: description -> ok")
            _, headers, answer = self.request("GET", path_shared_3, login="user:userpw")
            assert "DESCRIPTION:Birthday=19900101" in answer

            self.configure({"sharing": {"conversion_bday_description_template": "year={year} month={month} day={day}\nfn='{fn}'\nn:g='{n:g}'\nn:f='{n:f}'\nn:a='{n:a}'"}})
            logging.info("\n*** GET collection user format: description -> ok")
            _, headers, answer = self.request("GET", path_shared_3, login="user:userpw")
            assert "DESCRIPTION:year=1990 month=01 day=01" in answer
            assert "DESCRIPTION:BDAY tomorrow" in answer
            assert "DESCRIPTION:BDAY today" in answer
            assert "TRIGGER:-PT15H" in answer
            assert "TRIGGER:PT9H" in answer

            self.configure({"sharing": {"conversion_bday_alarm_trigger_template": "-12H;Birthday tomorrow of {fn}$12H;Birthday today of {n:g} {n:f}"}})
            logging.info("\n*** GET collection user format: description -> ok")
            _, headers, answer = self.request("GET", path_shared_3, login="user:userpw")
            assert "DESCRIPTION:Birthday tomorrow of Test-FN-C3" in answer
            assert "DESCRIPTION:Birthday today of Given3Test Family3Test" in answer
            assert "TRIGGER:-PT12H" in answer
            assert "TRIGGER:PT12H" in answer

            self.configure({"sharing": {"conversion_bday_categories": "Birthday,Geburtstag"}})
            logging.info("\n*** GET collection user format: description -> ok")
            _, headers, answer = self.request("GET", path_shared_3, login="user:userpw")
            assert "DESCRIPTION:Birthday tomorrow of Test-FN-C3" in answer
            assert "DESCRIPTION:Birthday today of Given3Test Family3Test" in answer
            assert "CATEGORIES:Birthday,Geburtstag" in answer

            self.configure({
                "sharing": {"conversion_bday_description_template": "",
                            "conversion_bday_alarm_trigger_template": "",
                            }
                })
            logging.info("\n*** GET collection user format: no description -> ok")
            _, headers, answer = self.request("GET", path_shared_3, login="user:userpw")
            assert "DESCRIPTION" not in answer

            logging.info("\n*** configuration test: conversion_bday_summary_template not supported")
            try:
                self.configure({"sharing": {
                    "conversion_bday_description_template": "year={year} month={month} day={day}\nfn='{fn}'\nn:g='{n:g}'\nn:f='{n:f}'\nn:a='{notsupported}'",
                    }})
            except RuntimeError:
                pass
            else:
                raise

            logging.info("\n*** configuration test: conversion_bday_description_template not supported")
            try:
                self.configure({"sharing": {
                    "conversion_bday_summary_template": "[{nickname}|{nickname}|{n:f} {n:g} {n:a}] {notsupportedplaceholder}",
                    }})
            except RuntimeError:
                pass
            else:
                raise

            logging.info("\n*** configuration test: conversion_bday_summary_template empty")
            try:
                self.configure({"sharing": {
                    "conversion_bday_summary_template": "",
                    }})
            except RuntimeError:
                pass
            else:
                raise

            logging.info("\n*** configuration test: conversion_bday_description_template empty")
            try:
                self.configure({"sharing": {
                    "conversion_bday_description_template": "",
                    }})
            except RuntimeError:
                pass
            else:
                pass

            logging.info("\n*** configuration test: conversion_bday_alarm_trigger_template not supported")
            try:
                self.configure({"sharing": {
                    "conversion_bday_alarm_trigger_template": "-12T;Birthday tomorrow of {fn}"
                    }})
            except RuntimeError:
                pass
            else:
                raise

            logging.info("\n*** configuration test: conversion_bday_alarm_trigger_template not supported")
            try:
                self.configure({"sharing": {
                    "conversion_bday_alarm_trigger_template": "BROKEN;Birthday tomorrow of {fn}"
                    }})
            except RuntimeError:
                pass
            else:
                raise

            logging.info("\n*** configuration test: conversion_bday_alarm_trigger_template not supported")
            try:
                self.configure({"sharing": {
                    "conversion_bday_alarm_trigger_template": "-+BROKEN;Birthday tomorrow of {fn}"
                    }})
            except RuntimeError:
                pass
            else:
                raise

            logging.info("\n*** configuration test: conversion_bday_alarm_trigger_template not supported")
            try:
                self.configure({"sharing": {
                    "conversion_bday_alarm_trigger_template": "+0;Birthday tomorrow of {fn}"
                    }})
            except RuntimeError:
                pass
            else:
                raise

            logging.info("\n*** configuration test: conversion_bday_alarm_trigger_template not supported")
            try:
                self.configure({"sharing": {
                    "conversion_bday_alarm_trigger_template": "-12H"
                    }})
            except RuntimeError:
                pass
            else:
                raise

            logging.info("\n*** configuration test: conversion_bday_alarm_trigger_template not supported")
            try:
                self.configure({"sharing": {
                    "conversion_bday_alarm_trigger_template": "-12H;"
                    }})
            except RuntimeError:
                pass
            else:
                raise

            # update template
            logging.info("\n*** update map(bday) user/owner:r with invalid config -> 400")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Actions'] = {"config": {
                "conversion_bday_alarm_trigger_template": "-12H;"
                }}
            _, headers, answer = self._sharing_api_json("map", "update", check=400, login="owner:ownerpw", json_dict=json_dict)

            self.configure({
                "sharing": {"conversion_bday_description_template": sharing.SHARING_BDAY_DESCRIPTION_TEMPLATE_DEFAULT,
                            "conversion_bday_alarm_trigger_template": "",
                            }
                })

            # update template
            logging.info("\n*** update map(bday) user/owner:r with valid description template -> 200")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Actions'] = {"config": {
                "conversion_bday_summary_template": "{fn} ({year})",
                "conversion_bday_description_template": "Birthday={year}-{month}-{day}"
                }}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** GET collection user format: description -> ok")
            _, headers, answer = self.request("GET", path_shared_3, login="user:userpw")
            assert "DESCRIPTION:Birthday=1990-01-01" in answer
            assert "SUMMARY:Test-FN-C3 (1990)" in answer

            # update template
            logging.info("\n*** update map(bday) user/owner:r with valid empty description template -> 200")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Actions'] = {"config": {
                "conversion_bday_description_template": ""
                }}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** GET collection user format: description -> ok")
            _, headers, answer = self.request("GET", path_shared_3, login="user:userpw")
            assert "DESCRIPTION:Birthday=" not in answer
            assert "DESCRIPTION:BDAY=" not in answer
            assert "SUMMARY:Test-FN-C3 (1990)" in answer

            # update template
            logging.info("\n*** update map(bday) user/owner:r DEL description template -> 200")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Actions'] = {"config": {
                "conversion_bday_description_template": sharing.SHARING_ACTIONS_DELETE_VALUE
                }}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** GET collection user format: description -> ok")
            _, headers, answer = self.request("GET", path_shared_3, login="user:userpw")
            assert "DESCRIPTION:Birthday=" not in answer
            assert "DESCRIPTION:BDAY=" in answer
            assert "SUMMARY:Test-FN-C3 (1990)" in answer

            # update template
            logging.info("\n*** update map(bday) user/owner:r DEL summary template -> 200")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Actions'] = {"config": {
                "conversion_bday_summary_template": sharing.SHARING_ACTIONS_DELETE_VALUE
                }}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** GET collection user format: description -> ok")
            _, headers, answer = self.request("GET", path_shared_3, login="user:userpw")
            assert "DESCRIPTION:Birthday=" not in answer
            assert "DESCRIPTION:BDAY=" in answer
            assert "SUMMARY:Family3Test Given3Test !n:a! (Birthday)" in answer

            # update template
            logging.info("\n*** update map(bday) user/owner:r with valid age max -> 200")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Actions'] = {"config": {
                "conversion_bday_age_max": 5,
                "conversion_bday_summary_template": "{fn} ({year}/[{age}|MAX-in-the-past])",
                }}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** GET collection user format: summary with age:5 -> ok")
            _, headers, answer = self.request("GET", path_shared_3, login="user:userpw")
            assert "Test-FN-C3 (1990/MAX-in-the-past)" in answer
            assert "Test-FN-C3 (1990/0)" not in answer
            assert "Test-FN-C3 (1990/5)" not in answer
            assert "Test-FN-C3 (1990/6)" not in answer

            # update template
            logging.info("\n*** update map(bday) user/owner:r with valid age max -> 200")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Actions'] = {"config": {
                "conversion_bday_age_max": sharing.SHARING_ACTIONS_DELETE_VALUE
                }}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** GET collection user format: summary with age default -> ok")
            _, headers, answer = self.request("GET", path_shared_3, login="user:userpw")
            assert "Test-FN-C3 (1990/0)" in answer
            assert "Test-FN-C3 (1990/5)" in answer
            assert "Test-FN-C3 (1990/6)" in answer

    def test_sharing_api_map_vcf_bday_change_template(self) -> None:
        """share-by-map with conversion=bday change template tests."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_properties_overlay": "True",
                                    "enforce_properties_overlay": "True",
                                    "collection_by_map": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "response_header_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            path_mapped = "/owner/adressbook-" + db_type + ".vcf/"
            path_shared_r = "/user/calendar-bday-abook-shared-by-owner-r-" + db_type + ".ics/"
            self.create_addressbook(path_mapped, login="owner:ownerpw")

            contact2 = get_file_content("contact2-with-bday.vcf")
            path2 = path_mapped + "/contact2-with-bday.vcf"
            path_shared_2 = path_shared_r + "/contact2-with-bday.ics"
            self.put(path2, contact2, login="owner:ownerpw")

            # create map
            logging.info("\n*** create map(bday) user/owner:r -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Conversion'] = "bday"
            json_dict['Permissions'] = "rP"
            json_dict['Enabled'] = True
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            json_dict['Properties'] = {"D:displayname": "Test-BDAY"}
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            # enable map by user
            logging.info("\n*** enable map(bday) by user")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)

            self.configure({"sharing": {
                "conversion_bday_summary_template": "[{fn}|{n:f} {n:g} {n:a}|{nickname}] ({year}) (BDAY)",
                "conversion_bday_description_template": "BDAY={year}-{month}-{day}",
                }})

            logging.info("\n*** GET collection owner -> ok")
            _, headers, answer = self.request("GET", path_mapped, login="owner:ownerpw")
            etag_collection_vcf = headers['ETag']

            # verify content as user
            logging.info("\n*** GET item user format:default -> ok")
            _, headers, answer = self.request("GET", path_shared_2, login="user:userpw")
            assert "SUMMARY:Test-FN (1970) (BDAY)" in answer
            assert "X-RADICALE-NAME:contact2-with-bday.ics" in answer
            etag1 = headers['ETag']
            assert etag1.startswith('"bda0')

            logging.info("\n*** GET collection user format:default -> ok")
            _, headers, answer = self.request("GET", path_shared_r, login="user:userpw")
            assert "SUMMARY:Test-FN (1970) (BDAY)" in answer
            etag1_collection_ics = headers['ETag']
            assert etag1_collection_ics.startswith('"bda0')

            logging.info("\n*** GET item user format:default (2nd time) -> ok")
            _, headers, answer = self.request("GET", path_shared_2, login="user:userpw")
            assert "SUMMARY:Test-FN (1970) (BDAY)" in answer
            assert "X-RADICALE-NAME:contact2-with-bday.ics" in answer
            etag2 = headers['ETag']
            assert etag2.startswith('"bda0')

            logging.info("\n*** GET collection user format:default (2nd time after 2 seconds sleep) -> ok")
            sleep(2)
            _, headers, answer = self.request("GET", path_shared_r, login="user:userpw")
            etag2_collection_ics = headers['ETag']
            assert etag2_collection_ics.startswith('"bda0')

            # compare etag (have to be equal)
            assert etag2 == etag1
            assert etag2_collection_ics == etag1_collection_ics

            # change template
            self.configure({"sharing": {
                "conversion_bday_summary_template": "[{fn}|{n:f} {n:g} {n:a}|{nickname}] ({year}) (BDAYTEST)",
                "conversion_bday_description_template": "BDAYTEST={year}-{month}-{day}",
                }})

            logging.info("\n*** GET item user format:default (template changed) -> ok")
            _, headers, answer = self.request("GET", path_shared_2, login="user:userpw")
            assert "SUMMARY:Test-FN (1970) (BDAYTEST)" in answer
            assert "X-RADICALE-NAME:contact2-with-bday.ics" in answer
            etag3 = headers['ETag']
            assert etag3.startswith('"bda0')

            logging.info("\n*** GET collection user (template changed) -> ok")
            _, headers, answer = self.request("GET", path_shared_r, login="user:userpw")
            assert "SUMMARY:Test-FN (1970) (BDAYTEST)" in answer
            assert "X-RADICALE-NAME:contact2-with-bday.ics" in answer
            etag3_collection_ics = headers['ETag']
            assert etag3_collection_ics.startswith('"bda0')

            # compare etag (may not be equal)
            logging.info("\n*** GET item (ics) user  ETag: comparison")
            logging.info("\n** GET item (ics) user  ETag: %s (template orig)", etag2)
            logging.info("\n** GET item (ics) user  ETag: %s (template mod )", etag3)
            assert etag3 != etag2
            assert etag3[49:] == etag2[49:]

            logging.info("\n*** GET collection (ics) user  ETag: comparison")
            logging.info("\n** GET collection (ics) user  ETag: %s (template orig)", etag2_collection_ics)
            logging.info("\n** GET collection (ics) user  ETag: %s (template mod )", etag3_collection_ics)
            assert etag3_collection_ics != etag2_collection_ics
            assert etag3_collection_ics[49:] == etag2_collection_ics[49:]

            logging.info("\n*** GET collection (ics) user vs (vcf) owner ETag: comparison")
            logging.info("\n** GET collection (ics) user  ETag: %s (template orig)", etag2_collection_ics)
            logging.info("\n** GET collection (vcf) owner ETag: %s (vcf)", etag_collection_vcf)
            assert etag2_collection_ics != etag_collection_vcf
            assert etag2_collection_ics[49:] == etag_collection_vcf[49:]

            logging.info("\n*** GET collection (ics) user vs (vcf) owner ETag: comparison")
            logging.info("\n** GET collection (ics) user  ETag: %s (template mod)", etag3_collection_ics)
            logging.info("\n** GET collection (vcf) owner ETag: %s (vcf)", etag_collection_vcf)
            assert etag3_collection_ics != etag_collection_vcf
            assert etag3_collection_ics[49:] == etag_collection_vcf[49:]

    def test_sharing_bday_conversion_empty_fn(self) -> None:
        """BDAY-to-ICS conversion of a VCARD with an empty FN property.

        vCard mandates FN, but some clients emit it empty. The fallback for
        an empty ``{fn}`` must be assigned to the ``{fn}`` placeholder, not to
        ``{nickname}``: otherwise a present NICKNAME gets clobbered with the
        ``!fn!`` marker and the ``{fn}`` fallback never triggers.
        """
        vcard = vobject.readOne(
            "BEGIN:VCARD\r\n"
            "VERSION:3.0\r\n"
            "UID:contact-empty-fn\r\n"
            "N:FamilyTest;GivenTest;;;\r\n"
            "FN:\r\n"
            "NICKNAME:Test-NICKNAME\r\n"
            "BDAY:1990-05-06\r\n"
            "END:VCARD\r\n")

        class _StubCollection:
            path = "test"

        item = Item(collection=cast(storage.BaseCollection, _StubCollection()),
                    vobject_item=vcard, href="contact-empty-fn.vcf")
        converted = item.convert_vcf_to_ics(ShareActions={"config": {
            "conversion_bday_summary_template": "{nickname} (BDAY)",
            "conversion_bday_description_template": "[{fn}|no-fn]"}})
        assert converted is not None
        serialized = converted.serialize()
        # NICKNAME must survive, not be overwritten by the '!fn!' marker
        assert "SUMMARY:Test-NICKNAME (BDAY)" in serialized
        # empty {fn} must expose the '!fn!' marker so the fallback resolves
        assert "DESCRIPTION:no-fn" in serialized

    def test_sharing_bday_conversion_issue_2224(self) -> None:
        """BDAY-to-ICS conversion of a VCARD reported in issue 2224.
        """
        vcard = vobject.readOne(get_file_content("contact_issue2224.vcf"))

        class _StubCollection:
            path = "test"

        item = Item(collection=cast(storage.BaseCollection, _StubCollection()),
                    vobject_item=vcard, href="contact_issue2224.vcf")
        converted = item.convert_vcf_to_ics(ShareActions={"config": {
            "conversion_bday_summary_template": "[{n:f} {n:g}|{fn}|{nickname}] ({year}) (BDAY)",
            "conversion_bday_description_template": "BDAY={year}-{month}-{day}"}})
        assert converted is not None

    def test_sharing_api_map_vcf_bday_age_template(self) -> None:
        """share-by-map with conversion=bday template tests with age."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_properties_overlay": "True",
                                    "enforce_properties_overlay": "True",
                                    "collection_by_map": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "response_header_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            path_mapped = "/owner/adressbook-" + db_type + ".vcf/"
            path_shared_r = "/user/calendar-bday-abook-shared-by-owner-r-" + db_type + ".ics/"
            self.create_addressbook(path_mapped, login="owner:ownerpw")

            contact2 = get_file_content("contact2-with-bday.vcf")
            path2 = path_mapped + "/contact2-with-bday.vcf"
            path_shared_2 = path_shared_r + "/contact2-with-bday.ics"
            self.put(path2, contact2, login="owner:ownerpw")

            # create map
            logging.info("\n*** create map(bday) user/owner:r -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Conversion'] = "bday"
            json_dict['Permissions'] = "rP"
            json_dict['Enabled'] = True
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            json_dict['Properties'] = {"D:displayname": "Test-BDAY"}
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            # enable map by user
            logging.info("\n*** enable map(bday) by user")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)

            self.configure({"sharing": {
                "conversion_bday_summary_template": "[{fn}|{n:f} {n:g} {n:a}|{nickname}] (BDAY)",
                "conversion_bday_description_template": "BDAY={year}-{month}-{day}",
                }})

            logging.info("\n*** configuration test: conversion_bday_age_max < 0")
            try:
                self.configure({"sharing": {
                    "conversion_bday_age_max": -1,
                    }})
            except RuntimeError:
                pass
            else:
                raise

            logging.info("\n*** configuration test: conversion_bday_age_max > MAX")
            try:
                self.configure({"sharing": {
                    "conversion_bday_age_max": (sharing.SHARING_BDAY_AGE_MAX_LIMIT + 1),
                    }})
            except RuntimeError:
                pass
            else:
                raise

            # verify content as user
            logging.info("\n*** GET collection user format:default -> ok")
            _, headers, answer = self.request("GET", path_shared_2, login="user:userpw")
            assert "SUMMARY:Test-FN (BDAY)" in answer

            self.configure({"sharing": {
                "conversion_bday_summary_template": "[{fn}|{n:f} {n:g} {n:a}|{nickname}] ([{age}. |]Birthday)",
                "conversion_bday_age_max": 99,
                }})
            logging.info("\n*** GET collection user format:text (summary) (age:99) -> ok")
            _, headers, answer = self.request("GET", path_shared_2, login="user:userpw")
            assert "SUMMARY:Test-FN (0. Birthday)" in answer
            assert "SUMMARY:Test-FN (1. Birthday)" in answer
            assert "SUMMARY:Test-FN (99. Birthday)" in answer
            assert "SUMMARY:Test-FN (100. Birthday)" not in answer

            logging.info("\n*** GET collection user format:text (no trigger) (age:99) -> ok")
            self.configure({"sharing": {
                "conversion_bday_summary_template": "[{fn}|{n:f} {n:g} {n:a}|{nickname}] (BDAY)",
                "conversion_bday_description_template": "AGE={age}",
                }})
            _, headers, answer = self.request("GET", path_shared_2, login="user:userpw")
            assert "SUMMARY:Test-FN (BDAY)" in answer
            assert "DESCRIPTION:AGE=0" in answer
            assert "DESCRIPTION:AGE=1" in answer
            assert "DESCRIPTION:AGE=99" in answer
            assert "DESCRIPTION:AGE=100" not in answer

            logging.info("\n*** GET collection user format:text (with trigger) -> ok")
            self.configure({"sharing": {
                "conversion_bday_summary_template": "[{fn}|{n:f} {n:g} {n:a}|{nickname}] (BDAY)",
                "conversion_bday_description_template": "BDAY={year}-{month}-{day}",
                "conversion_bday_alarm_trigger_template": "-15H;alarm {fn} [{age}. |]birthday",
                }})
            _, headers, answer = self.request("GET", path_shared_2, login="user:userpw")
            assert "SUMMARY:Test-FN (BDAY)" in answer
            assert "DESCRIPTION:BDAY=1970-01-01" in answer
            assert "DESCRIPTION:alarm Test-FN 0. birthday" in answer
            assert "DESCRIPTION:alarm Test-FN 1. birthday" in answer
            assert "DESCRIPTION:alarm Test-FN 99. birthday" in answer
            assert "DESCRIPTION:alarm Test-FN 100. birthday" not in answer

            # update template
            logging.info("\n*** update map(bday) user/owner:r (age:98) -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Actions'] = {"config": {
                "conversion_bday_age_max": 98,
                }}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** GET collection user format:text (age:98) -> ok")
            _, headers, answer = self.request("GET", path_shared_2, login="user:userpw")
            assert "SUMMARY:Test-FN (BDAY)" in answer
            assert "DESCRIPTION:BDAY=1970-01-01" in answer
            assert "DESCRIPTION:alarm Test-FN 0. birthday" in answer
            assert "DESCRIPTION:alarm Test-FN 1. birthday" in answer
            assert "DESCRIPTION:alarm Test-FN 98. birthday" in answer
            assert "DESCRIPTION:alarm Test-FN 99. birthday" not in answer
            assert "DESCRIPTION:alarm Test-FN 100. birthday" not in answer

            logging.info("\n*** GET collection user limit age (age:98) -> ok")
            self.configure({"sharing": {
                "conversion_bday_summary_template": "[{fn}|{n:f} {n:g} {n:a}|{nickname}] (BDAY)",
                "conversion_bday_description_template": "AGE=[{age}|MAX-in-the-past]",
                "conversion_bday_alarm_trigger_template": "",
                }})
            _, headers, answer = self.request("GET", path_shared_2, login="user:userpw")
            assert "SUMMARY:Test-FN (BDAY)" in answer
            assert "DESCRIPTION:AGE=0" in answer
            assert "DESCRIPTION:AGE=1" in answer
            assert "DESCRIPTION:AGE=98" in answer
            assert "DESCRIPTION:AGE=99" not in answer
            assert "DESCRIPTION:AGE=100" not in answer

            # get elements as user
            logging.info("\n*** REPORT collection entries user with expand+timerange filter -> ok")
            _, responses = self.report(path_shared_r, """\
<?xml version="1.0"?>
<C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
   <D:prop>
     <C:calendar-data>
         <C:expand start="20140701T000000Z" end="20150630T000000Z" />
     </C:calendar-data>
   </D:prop>
   <C:filter>
     <C:comp-filter name="VCALENDAR">
        <C:comp-filter name="VEVENT">
          <C:time-range start="20140701T000000Z" end="20150630T000000Z"/>
        </C:comp-filter>
     </C:comp-filter>
   </C:filter>
</C:calendar-query>""", login="user:userpw")
            logging.debug("responses: %r", responses)
            assert path_shared_r + "contact2-with-bday.ics" in responses
            assert type(responses) is dict
            assert type(responses[path_shared_r + "contact2-with-bday.ics"]) is dict
            assert type(responses[path_shared_r + "contact2-with-bday.ics"]['C:calendar-data']) is tuple
            status, element = responses[path_shared_r + "contact2-with-bday.ics"]['C:calendar-data']
            logging.debug("responses (calendar data): %r", element.text)
            assert "DESCRIPTION:AGE=44" not in element.text
            assert "DESCRIPTION:AGE=45" in element.text
            assert "DESCRIPTION:AGE=46" not in element.text
            assert "RECURRENCE-ID:20140101" not in element.text
            assert "RECURRENCE-ID:20150101" in element.text
            assert "RECURRENCE-ID:20160101" not in element.text

            # update template
            logging.info("\n*** update map(bday) user/owner:r (age:5) -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Actions'] = {"config": {
                "conversion_bday_age_max": 5,
                }}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** GET collection user format:text (age:5) -> ok")
            _, headers, answer = self.request("GET", path_shared_2, login="user:userpw")
            assert "SUMMARY:Test-FN (BDAY)" in answer
            assert "DESCRIPTION:AGE=MAX-in-the-past" in answer
            assert "DESCRIPTION:alarm Test-FN 0. birthday" not in answer
            assert "DESCRIPTION:alarm Test-FN 1. birthday" not in answer
            assert "DESCRIPTION:alarm Test-FN 98. birthday" not in answer
            assert "DESCRIPTION:alarm Test-FN 99. birthday" not in answer
            assert "DESCRIPTION:alarm Test-FN 100. birthday" not in answer

            logging.info("\n*** GET collection user limit age (age:5) -> ok")
            self.configure({"sharing": {
                "conversion_bday_summary_template": "[{fn}|{n:f} {n:g} {n:a}|{nickname}] (BDAY)",
                "conversion_bday_description_template": "AGE=[{age}|MAX-in-the-past]",
                "conversion_bday_alarm_trigger_template": "",
                }})
            _, headers, answer = self.request("GET", path_shared_2, login="user:userpw")
            assert "SUMMARY:Test-FN (BDAY)" in answer
            assert "DESCRIPTION:AGE=MAX-in-the-past" in answer
            assert "DESCRIPTION:AGE=0" not in answer
            assert "DESCRIPTION:AGE=1" not in answer
            assert "DESCRIPTION:AGE=98" not in answer
            assert "DESCRIPTION:AGE=99" not in answer
            assert "DESCRIPTION:AGE=100" not in answer

            # update template with invalid data test
            logging.info("\n*** update map(bday) user/owner:r -> age_max not negative")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Actions'] = {"config": {
                "conversion_bday_age_max": -1,
                }}
            _, headers, answer = self._sharing_api_json("map", "update", check=400, login="owner:ownerpw", json_dict=json_dict)

            # update template with invalid data test
            logging.info("\n*** update map(bday) user/owner:r -> age_max exceeds MAX")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Actions'] = {"config": {
                "conversion_bday_age_max": (sharing.SHARING_BDAY_AGE_MAX_LIMIT + 1),
                }}
            _, headers, answer = self._sharing_api_json("map", "update", check=400, login="owner:ownerpw", json_dict=json_dict)

            # update template with valid data test
            logging.info("\n*** update map(bday) user/owner:r -> age_max ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Actions'] = {"config": {
                "conversion_bday_age_max": 0,
                }}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            # update template with valid data test
            logging.info("\n*** update map(bday) user/owner:r -> age_max < MAX")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Actions'] = {"config": {
                "conversion_bday_age_max": sharing.SHARING_BDAY_AGE_MAX_LIMIT,
                }}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** update map(bday) user/owner:r -> unsupported level 1")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Actions'] = {"level1": {
                "level2": "test",
                }}
            _, headers, answer = self._sharing_api_json("map", "update", check=400, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** update map(bday) user/owner:r -> unsupported level 2")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Actions'] = {"config": {
                "level2": "test",
                }}
            _, headers, answer = self._sharing_api_json("map", "update", check=400, login="owner:ownerpw", json_dict=json_dict)

    def test_sharing_api_map_vcf_no_year_bday_age_template(self) -> None:
        """share-by-map with conversion=bday template tests with age and VCF without year."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_properties_overlay": "True",
                                    "enforce_properties_overlay": "True",
                                    "collection_by_map": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "response_header_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            path_mapped = "/owner/adressbook-" + db_type + ".vcf/"
            path_shared_r = "/user/calendar-bday-abook-shared-by-owner-r-" + db_type + ".ics/"
            self.create_addressbook(path_mapped, login="owner:ownerpw")

            contact2 = get_file_content("contact4-with-bday-no-year.vcf")
            path2 = path_mapped + "/contact4-with-bday-no-year.vcf"
            path_shared_2 = path_shared_r + "/contact4-with-bday-no-year.ics"
            self.put(path2, contact2, login="owner:ownerpw")

            # create map
            logging.info("\n*** create map(bday) user/owner:r -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Conversion'] = "bday"
            json_dict['Permissions'] = "rP"
            json_dict['Enabled'] = True
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            json_dict['Properties'] = {"D:displayname": "Test-BDAY"}
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            # enable map by user
            logging.info("\n*** enable map(bday) by user")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)

            self.configure({"sharing": {
                "conversion_bday_summary_template": "[{fn}|{n:f} {n:g} {n:a}|{nickname}] (BDAY)",
                "conversion_bday_description_template": "BDAY={year}-{month}-{day}",
                }})

            # verify content as user
            logging.info("\n*** GET collection user format:default -> ok")
            _, headers, answer = self.request("GET", path_shared_2, login="user:userpw")
            assert "SUMMARY:Test bday without year Thunderbird CardBook (BDAY)" in answer

            self.configure({"sharing": {
                "conversion_bday_summary_template": "[{fn}|{n:f} {n:g} {n:a}|{nickname}] ([{age}. |]Birthday)",
                }})
            logging.info("\n*** GET collection user format:text -> ok")
            _, headers, answer = self.request("GET", path_shared_2, login="user:userpw")
            assert "(0. Birthday)" not in answer

            self.configure({"sharing": {
                "conversion_bday_summary_template": "[{fn}|{n:f} {n:g} {n:a}|{nickname}] (BDAY)",
                "conversion_bday_description_template": "AGE={age}  BDAY={year}-{month}-{day}",
                }})
            logging.info("\n*** GET collection user format:text -> ok")
            _, headers, answer = self.request("GET", path_shared_2, login="user:userpw")
            assert "SUMMARY:Test bday without year Thunderbird CardBook (BDAY)" in answer
            assert "DESCRIPTION:AGE=0" not in answer
            assert "DESCRIPTION:AGE=??" in answer

            self.configure({"sharing": {
                "conversion_bday_summary_template": "[{fn}|{n:f} {n:g} {n:a}|{nickname}] (BDAY)",
                "conversion_bday_description_template": "BDAY={year}-{month}-{day}",
                "conversion_bday_alarm_trigger_template": "-15H;alarm {fn} [{age}. |]birthday",
                }})
            logging.info("\n*** GET collection user format:text -> ok")
            _, headers, answer = self.request("GET", path_shared_2, login="user:userpw")
            assert "SUMMARY:Test bday without year Thunderbird CardBook (BDAY)" in answer
            assert "DESCRIPTION:BDAY=????-01-01" in answer
            assert "DESCRIPTION:alarm Test bday without year Thunderbird CardBook 0. birthday" not in answer
            assert "DESCRIPTION:alarm Test bday without year Thunderbird CardBook ??. birthday" in answer

    def test_sharing_api_map_vcf_bday_per_share_template(self) -> None:
        """share-by-map with conversion=bday template per share tests."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_properties_overlay": "True",
                                    "enforce_properties_overlay": "True",
                                    "collection_by_map": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "response_header_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            path_mapped_2 = "/owner/adressbook2-" + db_type + ".vcf/"
            path_mapped_3 = "/owner/adressbook3-" + db_type + ".vcf/"

            path_shared_2r = "/user/calendar-bday-abook2-shared-by-owner-r-" + db_type + ".ics/"
            path_shared_3r = "/user/calendar-bday-abook3-shared-by-owner-r-" + db_type + ".ics/"

            self.create_addressbook(path_mapped_2, login="owner:ownerpw")
            self.create_addressbook(path_mapped_3, login="owner:ownerpw")

            contact2 = get_file_content("contact2-with-bday.vcf")
            path2 = path_mapped_2 + "/contact2-with-bday.vcf"
            path_shared_2 = path_shared_2r + "/contact2-with-bday.ics"
            self.put(path2, contact2, login="owner:ownerpw")

            contact3 = get_file_content("contact3-with-bday.vcf")
            path3 = path_mapped_3 + "/contact3-with-bday.vcf"
            path_shared_3 = path_shared_3r + "/contact3-with-bday.ics"
            self.put(path3, contact3, login="owner:ownerpw")

            # create map
            logging.info("\n*** create map(bday) user/owner:r -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped_2
            json_dict['PathOrToken'] = path_shared_2r
            json_dict['Conversion'] = "bday"
            json_dict['Permissions'] = "rP"
            json_dict['Enabled'] = True
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            json_dict['Properties'] = {"D:displayname": "Test-BDAY2"}
            json_dict['Actions'] = {"config": {
                "conversion_bday_summary_template": "{fn} (BDAY2)",
                "conversion_bday_description_template": "BDAY2={year}-{month}-{day}",
                }}
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            logging.info("\n*** create map(bday) user/owner:r -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped_3
            json_dict['PathOrToken'] = path_shared_3r
            json_dict['Conversion'] = "bday"
            json_dict['Permissions'] = "rP"
            json_dict['Enabled'] = True
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            json_dict['Properties'] = {"D:displayname": "Test-Birthday3"}
            json_dict['Actions'] = {"config": {
                "conversion_bday_summary_template": "{fn} (Birthday3)",
                "conversion_bday_description_template": "Birthday3={year}-{month}-{day}",
                }}
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            # enable map by user
            logging.info("\n*** enable map(bday) by user")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped_2
            json_dict['PathOrToken'] = path_shared_2r
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)

            logging.info("\n*** enable map(bday) by user")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped_3
            json_dict['PathOrToken'] = path_shared_3r
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)

            # verify content as user
            logging.info("\n*** GET collection user template 2 -> ok")
            _, headers, answer = self.request("GET", path_shared_2, login="user:userpw")
            assert "SUMMARY:Test-FN (BDAY2)" in answer

            logging.info("\n*** GET collection user template 3 -> ok")
            _, headers, answer = self.request("GET", path_shared_3, login="user:userpw")
            assert "SUMMARY:Test-FN-C3 (Birthday3)" in answer

            # update template
            logging.info("\n*** update map(bday) user/owner:r -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped_2
            json_dict['PathOrToken'] = path_shared_2r
            json_dict['Actions'] = {"config": {
                "conversion_bday_summary_template": "{fn} (BDAY2x)",
                "conversion_bday_description_template": "BDAY2x={year}-{month}-{day}",
                }}
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            # verify content as user
            logging.info("\n*** GET collection user template 2 -> ok")
            _, headers, answer = self.request("GET", path_shared_2, login="user:userpw")
            assert "SUMMARY:Test-FN (BDAY2x)" in answer

            # update template
            logging.info("\n*** update map(bday) user/owner:r with wrong Action -> problem")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped_2
            json_dict['PathOrToken'] = path_shared_2r
            json_dict['Actions'] = {"config": {
                "conversion_bday_summary_template_UNSUPPORTED": "{fn} (BDAY2x)",
                "conversion_bday_description_template_UNSUPPORTED": "BDAY2x={year}-{month}-{day}",
                }}
            _, headers, answer = self._sharing_api_json("map", "update", check=400, login="owner:ownerpw", json_dict=json_dict)

    def test_sharing_api_map_vcf_bday_complex(self) -> None:
        """share-by-map with conversion=bday complex tests."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_properties_overlay": "True",
                                    "enforce_properties_overlay": "True",
                                    "collection_by_map": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            path_mapped = "/owner/adressbook-" + db_type + ".vcf/"
            path_user = "/user/"
            path_shared_bday = path_user + "calendar-bday-abook-shared-by-owner-r-" + db_type + ".ics/"
            path_shared_map = path_user + "abook-shared-by-owner-r-" + db_type + ".vcf/"
            self.create_addressbook(path_mapped, login="owner:ownerpw")

            contact = get_file_content("contact1.vcf")
            path = path_mapped + "/contact1.vcf"
            self.put(path, contact, login="owner:ownerpw")

            contact = get_file_content("contact2-with-bday.vcf")
            path = path_mapped + "/contact2-with-bday.vcf"
            self.put(path, contact, login="owner:ownerpw")

            contact = get_file_content("contact3-with-bday.vcf")
            path = path_mapped + "/contact3-with-bday.vcf"
            self.put(path, contact, login="owner:ownerpw")

            # check PROPFIND as owner
            logging.info("\n*** PROPFIND collection owner -> ok")
            _, responses = self.propfind(path_mapped, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
<propname />
</propfind>""", login="owner:ownerpw")
            logging.info("response: %r", responses)
            response = responses[path_mapped]
            assert not isinstance(response, int)
            assert "CR:supported-address-data" in response

            # execute GET as owner
            logging.info("\n*** GET VCF collection owner -> ok")
            _, answer = self.get(path_mapped, login="owner:ownerpw")
            assert "contact1" in answer
            assert "contact2" in answer

            # create bday
            logging.info("\n*** create map(bday) user/owner:r -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_bday
            json_dict['Conversion'] = "bday"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            # enable bday by user
            logging.info("\n*** enable map(bday) by user")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_bday
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)

            # unhide bday by user
            logging.info("\n*** unhide map(bday) by user")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_bday
            _, headers, answer = self._sharing_api_json("map", "unhide", check=200, login="user:userpw", json_dict=json_dict)

            # create map
            logging.info("\n*** create map user/owner:r -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_map
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            # enable map by user
            logging.info("\n*** enable map by user")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_map
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)

            # unhide map by user
            logging.info("\n*** unhide map by user")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_map
            _, headers, answer = self._sharing_api_json("map", "unhide", check=200, login="user:userpw", json_dict=json_dict)

            # check PROPFIND item as user
            logging.info("\n*** PROPFIND all as user")
            _, responses = self.propfind(path_user, """\
<?xml version="1.0"?>
<propfind xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:CR="urn:ietf:params:xml:ns:carddav" xmlns:CS="http://calendarserver.org/ns/" xmlns:ICAL="http://apple.com/ns/ical/" xmlns:RADICALE="http://radicale.org/ns/" xmlns:ns3="http://inf-it.com/ns/ab/">
  <prop>
    <resourcetype />
    <RADICALE:displayname />
    <ICAL:calendar-color />
    <ns3:addressbook-color />
    <C:calendar-description />
    <C:supported-calendar-component-set />
    <CR:addressbook-description />
    <CS:source />
    <RADICALE:getcontentcount />
    <getcontentlength />
  </prop>
</propfind>""", login="user:userpw", HTTP_DEPTH="1")
            logging.debug("responses: %r", responses)
            response = responses[path_shared_map]
            assert not isinstance(response, int)
            logging.debug("response %r: %r", path_shared_map, response)
            assert "C:supported-calendar-component-set" in response
            response = responses[path_shared_bday]
            assert not isinstance(response, int)
            logging.debug("response %r: %r", path_shared_bday, response)
            assert "C:supported-calendar-component-set" in response

            # check PROPFIND item as user
            logging.info("\n*** PROPFIND all as user (reduced)")
            _, responses = self.propfind(path_user, """\
<?xml version="1.0"?>
<propfind xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:CR="urn:ietf:params:xml:ns:carddav" xmlns:CS="http://calendarserver.org/ns/" xmlns:ICAL="http://apple.com/ns/ical/" xmlns:RADICALE="http://radicale.org/ns/" xmlns:ns3="http://inf-it.com/ns/ab/">
  <prop>
    <resourcetype />
    <C:calendar-description />
    <CR:addressbook-description />
    <RADICALE:getcontentcount />
    <getcontentlength />
  </prop>
</propfind>""", login="user:userpw", HTTP_DEPTH="1")
            # logging.debug("responses: %r", responses)
            response = responses[path_shared_bday]
            assert not isinstance(response, int)
            logging.debug("response %r: %r", path_shared_bday, response)
            assert "D:getcontentlength" in response
            assert "RADICALE:getcontentcount" in response
            status, prop = response["D:getcontentlength"]
            assert int(str(prop.text)) > 600
            status, prop = response["RADICALE:getcontentcount"]
            assert int(str(prop.text)) == 2

    def test_sharing_api_map_vcf_bday_self(self) -> None:
        """share-by-map with conversion=bday to self tests (without and with simulated proxy)."""
        script_name = "/radicale"

        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_properties_overlay": "True",
                                    "enforce_properties_overlay": "True",
                                    "collection_by_map": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_header_on_debug": "True",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "server": {"script_name": script_name},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        path_owner = "/owner/"

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            path_mapped = path_owner + "abook-" + db_type + ".vcf/"
            path_shared = path_owner + "cal-bday-abook-" + db_type + ".ics/"
            self.create_addressbook(path_mapped, login="owner:ownerpw")

            contact = get_file_content("contact1.vcf")
            path = path_mapped + "/contact1.vcf"
            self.put(path, contact, login="owner:ownerpw")

            contact = get_file_content("contact2-with-bday.vcf")
            path = path_mapped + "/contact2-with-bday.vcf"
            self.put(path, contact, login="owner:ownerpw")

            contact = get_file_content("contact3-with-bday.vcf")
            path = path_mapped + "/contact3-with-bday.vcf"
            self.put(path, contact, login="owner:ownerpw")

            # check PROPFIND as owner
            logging.info("\n*** PROPFIND collection owner -> ok")
            _, responses = self.propfind(path_mapped, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
<propname />
</propfind>""", login="owner:ownerpw")
            logging.info("response: %r", responses)
            response = responses[path_mapped]
            assert not isinstance(response, int)
            assert "CR:supported-address-data" in response

            logging.info("\n*** PROPFIND collection owner via proxy -> ok")
            _, responses = self.propfind(script_name + path_mapped, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
<propname />
</propfind>""", login="owner:ownerpw", x_forwarded_for="127.0.0.2")
            logging.info("response: %r", responses)
            response = responses[script_name + path_mapped]
            assert not isinstance(response, int)
            assert "CR:supported-address-data" in response

            # execute GET as owner
            logging.info("\n*** GET VCF collection owner -> ok")
            _, answer = self.get(path_mapped, login="owner:ownerpw")
            assert "contact1" in answer
            assert "contact2" in answer
            assert "Family3Test" in answer

            # create map
            logging.info("\n*** create bday owner to itself -> ok")
            json_dict = {}
            json_dict['User'] = "owner"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared
            json_dict['Conversion'] = "bday"
            json_dict['Enabled'] = False
            json_dict['Hidden'] = True
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)

            # check PROPFIND item as owner
            logging.info("\n*** PROPFIND all as owner")
            _, responses = self.propfind(path_owner, """\
<?xml version="1.0"?>
<propfind xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:CR="urn:ietf:params:xml:ns:carddav" xmlns:CS="http://calendarserver.org/ns/" xmlns:ICAL="http://apple.com/ns/ical/" xmlns:RADICALE="http://radicale.org/ns/" xmlns:ns3="http://inf-it.com/ns/ab/">
  <prop>
    <resourcetype />
    <RADICALE:displayname />
    <ICAL:calendar-color />
    <ns3:addressbook-color />
    <C:calendar-description />
    <C:supported-calendar-component-set />
    <CR:addressbook-description />
    <CS:source />
    <RADICALE:getcontentcount />
    <getcontentlength />
  </prop>
</propfind>""", login="owner:ownerpw", HTTP_DEPTH="1")
            # logging.debug("responses: %r", responses)
            response = responses[path_mapped]
            assert not isinstance(response, int)
            logging.debug("response %r: %r", path_mapped, response)
            assert "C:supported-calendar-component-set" in response
            assert path_shared not in responses
            assert "D:resourcetype" in response
            status, resourcetype = response["D:resourcetype"]
            resourcetypes = resourcetype.find(xmlutils.make_clark("CR:addressbook"))
            assert resourcetypes is not None
            assert "{urn:ietf:params:xml:ns:carddav}addressbook" in resourcetypes.tag
            assert "{urn:ietf:params:xml:ns:caldav}calendar" not in resourcetypes.tag

            logging.info("\n*** PROPFIND all as owner via proxy")
            _, responses = self.propfind(script_name + path_owner, """\
<?xml version="1.0"?>
<propfind xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:CR="urn:ietf:params:xml:ns:carddav" xmlns:CS="http://calendarserver.org/ns/" xmlns:ICAL="http://apple.com/ns/ical/" xmlns:RADICALE="http://radicale.org/ns/" xmlns:ns3="http://inf-it.com/ns/ab/">
  <prop>
    <resourcetype />
    <RADICALE:displayname />
    <ICAL:calendar-color />
    <ns3:addressbook-color />
    <C:calendar-description />
    <C:supported-calendar-component-set />
    <CR:addressbook-description />
    <CS:source />
    <RADICALE:getcontentcount />
    <getcontentlength />
  </prop>
</propfind>""", login="owner:ownerpw", HTTP_DEPTH="1", x_forwarded_for="127.0.0.2")
            # logging.debug("responses: %r", responses)
            response = responses[script_name + path_mapped]
            assert not isinstance(response, int)
            logging.debug("response %r: %r", path_mapped, response)
            assert "C:supported-calendar-component-set" in response
            assert path_shared not in responses
            assert "D:resourcetype" in response
            status, resourcetype = response["D:resourcetype"]
            resourcetypes = resourcetype.find(xmlutils.make_clark("CR:addressbook"))
            assert resourcetypes is not None
            assert "{urn:ietf:params:xml:ns:carddav}addressbook" in resourcetypes.tag
            assert "{urn:ietf:params:xml:ns:caldav}calendar" not in resourcetypes.tag

            # enable + unhide
            logging.info("\n*** enable+unhide bday owner to itself -> ok")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            # check PROPFIND item as owner
            logging.info("\n*** PROPFIND item as owner")
            _, responses = self.propfind(path_owner, """\
<?xml version="1.0"?>
<propfind xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:CR="urn:ietf:params:xml:ns:carddav" xmlns:CS="http://calendarserver.org/ns/" xmlns:ICAL="http://apple.com/ns/ical/" xmlns:RADICALE="http://radicale.org/ns/" xmlns:ns3="http://inf-it.com/ns/ab/">
  <prop>
    <resourcetype />
    <RADICALE:displayname />
    <ICAL:calendar-color />
    <ns3:addressbook-color />
    <C:calendar-description />
    <C:supported-calendar-component-set />
    <CR:addressbook-description />
    <CS:source />
    <RADICALE:getcontentcount />
    <getcontentlength />
  </prop>
</propfind>""", login="owner:ownerpw", HTTP_DEPTH="1")
            # logging.debug("responses: %r", responses)
            response = responses[path_shared]
            assert not isinstance(response, int)
            logging.debug("response %r: %r", path_mapped, response)
            assert "C:supported-calendar-component-set" in response
            assert path_shared in responses
            status, resourcetype = response["D:resourcetype"]
            resourcetypes = resourcetype.find(xmlutils.make_clark("C:calendar"))
            assert resourcetypes is not None
            assert "{urn:ietf:params:xml:ns:carddav}addressbook" not in resourcetypes.tag
            assert "{urn:ietf:params:xml:ns:caldav}calendar" in resourcetypes.tag
            status, sup_cal_comp_set = response["C:supported-calendar-component-set"]
            sup_cal_comp_sets = sup_cal_comp_set.findall(xmlutils.make_clark("C:comp"))
            comp_attr = []
            for comp in sup_cal_comp_sets:
                comp_attr.append(comp.attrib)
                logging.debug("comp: %r", comp.attrib)
            assert {'name': 'VEVENT'} in comp_attr
            assert {'name': 'VTODO'} not in comp_attr
            assert {'name': 'VJOURNAL'} not in comp_attr

            # check PROPFIND item as owner via proxy
            logging.info("\n*** PROPFIND collection as owner via proxy")
            _, responses = self.propfind(script_name + path_owner, """\
<?xml version="1.0"?>
<propfind xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:CR="urn:ietf:params:xml:ns:carddav" xmlns:CS="http://calendarserver.org/ns/" xmlns:ICAL="http://apple.com/ns/ical/" xmlns:RADICALE="http://radicale.org/ns/" xmlns:ns3="http://inf-it.com/ns/ab/">
  <prop>
    <resourcetype />
    <RADICALE:displayname />
    <ICAL:calendar-color />
    <ns3:addressbook-color />
    <C:calendar-description />
    <C:supported-calendar-component-set />
    <CR:addressbook-description />
    <CS:source />
    <RADICALE:getcontentcount />
    <getcontentlength />
  </prop>
</propfind>""", login="owner:ownerpw", HTTP_DEPTH="1", x_forwarded_for="127.0.0.2")
            # logging.debug("responses: %r", responses)
            response = responses[script_name + path_shared]
            assert not isinstance(response, int)
            logging.debug("response %r: %r", path_mapped, response)
            assert "C:supported-calendar-component-set" in response
            assert script_name + path_shared in responses
            status, resourcetype = response["D:resourcetype"]
            resourcetypes = resourcetype.find(xmlutils.make_clark("C:calendar"))
            assert resourcetypes is not None
            assert "{urn:ietf:params:xml:ns:carddav}addressbook" not in resourcetypes.tag
            assert "{urn:ietf:params:xml:ns:caldav}calendar" in resourcetypes.tag
            status, sup_cal_comp_set = response["C:supported-calendar-component-set"]
            sup_cal_comp_sets = sup_cal_comp_set.findall(xmlutils.make_clark("C:comp"))
            comp_attr = []
            for comp in sup_cal_comp_sets:
                comp_attr.append(comp.attrib)
                logging.debug("comp: %r", comp.attrib)
            assert {'name': 'VEVENT'} in comp_attr
            assert {'name': 'VTODO'} not in comp_attr
            assert {'name': 'VJOURNAL'} not in comp_attr

            # check PROPFIND collection as owner
            logging.info("\n*** PROPFIND collection as owner -> calendar")
            response = self._propfind_allprop(path_shared, login="owner:ownerpw")
            logging.debug("response: %r", response)
            assert "CR:supported-address-data" not in response
            assert "D:sync-token" not in response
            assert "C:supported-calendar-component-set" in response
            assert "D:current-user-privilege-set" in response

            # check PROPFIND collection as owner via proxy
            logging.info("\n*** PROPFIND collection as owner via proxy -> calendar")
            response = self._propfind_allprop(script_name + path_shared, login="owner:ownerpw", x_forwarded_for="127.0.0.2")
            logging.debug("response: %r", response)
            assert "CR:supported-address-data" not in response
            assert "D:sync-token" not in response
            assert "C:supported-calendar-component-set" in response
            assert "D:current-user-privilege-set" in response

            # verify content as owner
            logging.info("\n*** GET collection owner -> ok")
            _, headers, answer = self.request("GET", path_shared, login="owner:ownerpw")
            assert 'Content-Type' in headers
            assert 'text/calendar' in headers['Content-Type']
            # title from default
            assert 'Content-Disposition' in headers
            assert 'Calendar.ics' in headers['Content-Disposition']

            # verify content as owner via proxy
            logging.info("\n*** GET collection owner via proxy -> ok")
            _, headers, answer = self.request("GET", script_name + path_shared, login="owner:ownerpw", x_forwarded_for="127.0.0.2")
            assert 'Content-Type' in headers
            assert 'text/calendar' in headers['Content-Type']
            # title from default
            assert 'Content-Disposition' in headers
            assert 'Calendar.ics' in headers['Content-Disposition']

            # verify report as owner
            logging.info("\n*** REPORT collection owner -> ok")
            _, responses = self.report(path_shared, """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop xmlns:D="DAV:">
        <D:getetag/>
    </D:prop>
</C:calendar-query>""", login="owner:ownerpw")
            logging.debug("responses: %r", responses)
            assert path_shared + "contact2-with-bday.ics" in responses
            assert path_shared + "contact3-with-bday.ics" in responses
            assert path_shared + "contact1.ics" not in responses

            # verify report as owner via proxy
            logging.info("\n*** REPORT collection owner -> ok")
            _, responses = self.report(script_name + path_shared, """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop xmlns:D="DAV:">
        <D:getetag/>
    </D:prop>
</C:calendar-query>""", login="owner:ownerpw", x_forwarded_for="127.0.0.2")
            logging.debug("responses: %r", responses)
            assert script_name + path_shared + "contact2-with-bday.ics" in responses
            assert script_name + path_shared + "contact3-with-bday.ics" in responses
            assert script_name + path_shared + "contact1.ics" not in responses

    def test_sharing_api_token_vcf_bday(self) -> None:
        """share-by-bday to a token tests."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "conversion_bday_summary_template": "{fn} (BDAY)",
                                    "permit_create_token": True,
                                    "permit_properties_overlay": "True",
                                    "enforce_properties_overlay": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_header_on_debug": "True",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})
            self.configure({"sharing": {"permit_properties_overlay": "True"}})

            path_mapped = "/owner/adressbook-" + db_type + ".vcf/"
            self.create_addressbook(path_mapped, login="owner:ownerpw")

            contact = get_file_content("contact1.vcf")
            path = path_mapped + "/contact1.vcf"
            self.put(path, contact, login="owner:ownerpw")

            contact = get_file_content("contact2-with-bday.vcf")
            path = path_mapped + "/contact2-with-bday.vcf"
            self.put(path, contact, login="owner:ownerpw")

            contact = get_file_content("contact3-with-bday.vcf")
            path = path_mapped + "/contact3-with-bday.vcf"
            self.put(path, contact, login="owner:ownerpw")

            # check PROPFIND as owner
            logging.info("\n*** PROPFIND collection owner -> ok")
            _, responses = self.propfind(path_mapped, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
<propname />
</propfind>""", login="owner:ownerpw")
            logging.info("response: %r", responses)
            response = responses[path_mapped]
            assert not isinstance(response, int)
            assert "CR:supported-address-data" in response

            # execute GET as owner
            logging.info("\n*** GET VCF collection owner -> ok")
            _, answer = self.get(path_mapped, login="owner:ownerpw")
            assert "contact1" in answer
            assert "contact2" in answer
            assert "Family3Test" in answer

            # create map
            logging.info("\n*** create token with bday conversion (default permissions) -> ok")
            json_dict = {}
            json_dict['User'] = "owner"
            json_dict['PathMapped'] = path_mapped
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            json_dict['Conversion'] = "bday"
            _, headers, answer = self._sharing_api_json("token", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert "Status" in answer_dict
            assert "PathOrToken" in answer_dict
            Token = answer_dict["PathOrToken"]
            path_shared = Token

            # execute GET with token
            logging.info("\n*** GET bday with token")
            _, answer = self.get(path_shared)
            assert "VCARD" not in answer
            assert "Test-FN-C3 (BDAY)" in answer  # contact2
            assert "Test-FN (BDAY)" in answer  # contact1

            # verify content as owner
            logging.info("\n*** GET collection owner -> ok")
            _, headers, answer = self.request("GET", path_shared)
            assert 'Content-Type' in headers
            assert 'text/calendar' in headers['Content-Type']
            # title from default
            assert 'Content-Disposition' in headers
            assert 'Calendar.ics' in headers['Content-Disposition']

            # create map of ics with conversion -> fail
            logging.info("\n*** create token with bday conversion but unsupported permissions -> fail")
            json_dict = {}
            json_dict['User'] = "owner"
            json_dict['PathMapped'] = path_mapped
            json_dict['Enabled'] = True
            json_dict['Permissions'] = "rw"
            json_dict['Hidden'] = False
            json_dict['Conversion'] = "bday"
            _, headers, answer = self._sharing_api_json("token", "create", check=400, login="owner:ownerpw", json_dict=json_dict)

            # check PROPFIND item with token
            logging.info("\n*** PROPFIND item with token -> calendar")
            response = self._propfind_allprop(path_shared)
            logging.debug("response: %r", response)
            assert "CR:supported-address-data" not in response
            assert "D:sync-token" not in response
            assert "C:supported-calendar-component-set" in response
            assert "D:current-user-privilege-set" in response
            status, props = response["D:current-user-privilege-set"]
            privileges = props.findall(xmlutils.make_clark("D:privilege"))
            assert len(privileges) >= 1
            privileges_list = [xmlutils.make_human_tag(privilege.findall("*")[0].tag) for privilege in privileges]
            assert "D:read" in privileges_list
            assert "D:write-content" not in privileges_list
            assert "D:write-properties" not in privileges_list
            assert "D:write" not in privileges_list
            assert "D:all" not in privileges_list

            # execute PROPPATCH color as user
            logging.info("\n*** PROPPATCH color collection with token -> permission denied")
            color = "#BBBBBB"
            _, responses = self.proppatch(path=path_shared, data="""\
<?xml version="1.0" encoding="utf-8"?>
<D:propertyupdate xmlns:D="DAV:">
<D:set>
<D:prop>
  <I:calendar-color xmlns:I="http://apple.com/ns/ical/">""" + color + """</I:calendar-color>
</D:prop>
</D:set>
</D:propertyupdate>""", check=403)

            # update map
            logging.info("\n*** update token with bday conversion ("r" permissions) -> ok")
            json_dict = {}
            json_dict['User'] = "owner"
            json_dict['PathOrToken'] = path_shared
            json_dict['Permissions'] = "r"
            _, headers, answer = self._sharing_api_json("token", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** PROPFIND item with token -> calendar")
            response = self._propfind_allprop(path_shared)
            logging.debug("response: %r", response)
            status, props = response["D:current-user-privilege-set"]
            privileges = props.findall(xmlutils.make_clark("D:privilege"))
            assert len(privileges) >= 1
            privileges_list = [xmlutils.make_human_tag(privilege.findall("*")[0].tag) for privilege in privileges]
            assert "D:read" in privileges_list
            assert "D:write-content" not in privileges_list
            assert "D:write-properties" in privileges_list
            assert "D:write" not in privileges_list
            assert "D:all" not in privileges_list

            # execute PROPPATCH color as user
            logging.info("\n*** PROPPATCH color collection with token -> ok")
            color = "#BBBBBB"
            _, responses = self.proppatch(path=path_shared, data="""\
<?xml version="1.0" encoding="utf-8"?>
<D:propertyupdate xmlns:D="DAV:">
<D:set>
<D:prop>
  <I:calendar-color xmlns:I="http://apple.com/ns/ical/">""" + color + """</I:calendar-color>
</D:prop>
</D:set>
</D:propertyupdate>""", check=207)

            self.configure({"sharing": {"permit_properties_overlay": "False"}})

            logging.info("\n*** PROPFIND item with token (r) -> calendar")
            response = self._propfind_allprop(path_shared)
            logging.debug("response: %r", response)
            status, props = response["D:current-user-privilege-set"]
            privileges = props.findall(xmlutils.make_clark("D:privilege"))
            assert len(privileges) >= 1
            privileges_list = [xmlutils.make_human_tag(privilege.findall("*")[0].tag) for privilege in privileges]
            assert "D:read" in privileges_list
            assert "D:write-content" not in privileges_list
            assert "D:write-properties" not in privileges_list
            assert "D:write" not in privileges_list
            assert "D:all" not in privileges_list

            # execute PROPPATCH color as user
            logging.info("\n*** PROPPATCH color collection with token -> ok")
            color = "#BBBBBB"
            _, responses = self.proppatch(path=path_shared, data="""\
<?xml version="1.0" encoding="utf-8"?>
<D:propertyupdate xmlns:D="DAV:">
<D:set>
<D:prop>
  <I:calendar-color xmlns:I="http://apple.com/ns/ical/">""" + color + """</I:calendar-color>
</D:prop>
</D:set>
</D:propertyupdate>""", check=403)

            # update map to "rP"
            logging.info("\n*** update token with bday conversion ('rP' permissions) -> ok")
            json_dict = {}
            json_dict['User'] = "owner"
            json_dict['PathOrToken'] = path_shared
            json_dict['Permissions'] = "rP"
            _, headers, answer = self._sharing_api_json("token", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** PROPFIND item with token -> calendar")
            response = self._propfind_allprop(path_shared)
            logging.debug("response: %r", response)
            status, props = response["D:current-user-privilege-set"]
            privileges = props.findall(xmlutils.make_clark("D:privilege"))
            assert len(privileges) >= 1
            privileges_list = [xmlutils.make_human_tag(privilege.findall("*")[0].tag) for privilege in privileges]
            assert "D:read" in privileges_list
            assert "D:write-content" not in privileges_list
            assert "D:write-properties" in privileges_list
            assert "D:write" not in privileges_list
            assert "D:all" not in privileges_list

            # update map to "rPl"
            logging.info("\n*** update token with bday conversion ('rPl' permissions) -> ok")
            json_dict = {}
            json_dict['User'] = "owner"
            json_dict['PathOrToken'] = path_shared
            json_dict['Permissions'] = "rPl"
            _, headers, answer = self._sharing_api_json("token", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** PROPFIND item with token -> calendar")
            response = self._propfind_allprop(path_shared)
            logging.debug("response: %r", response)
            status, props = response["D:current-user-privilege-set"]
            privileges = props.findall(xmlutils.make_clark("D:privilege"))
            assert len(privileges) >= 1
            privileges_list = [xmlutils.make_human_tag(privilege.findall("*")[0].tag) for privilege in privileges]
            assert "D:read" in privileges_list
            assert "D:write-content" not in privileges_list
            assert "D:write-properties" not in privileges_list
            assert "D:write" not in privileges_list
            assert "D:all" not in privileges_list

            # update map to "rP"
            logging.info("\n*** update token with bday conversion ('rP' permissions) -> ok")
            json_dict = {}
            json_dict['User'] = "owner"
            json_dict['PathOrToken'] = path_shared
            json_dict['Permissions'] = "rP"
            _, headers, answer = self._sharing_api_json("token", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            # execute PROPPATCH color as user
            logging.info("\n*** PROPPATCH color collection with token -> ok")
            color = "#BBBBBB"
            _, responses = self.proppatch(path=path_shared, data="""\
<?xml version="1.0" encoding="utf-8"?>
<D:propertyupdate xmlns:D="DAV:">
<D:set>
<D:prop>
  <I:calendar-color xmlns:I="http://apple.com/ns/ical/">""" + color + """</I:calendar-color>
</D:prop>
</D:set>
</D:propertyupdate>""", check=207)

            # update map to "rPe"
            logging.info("\n*** update token with bday conversion ('rPe' permissions) -> not supported")
            json_dict = {}
            json_dict['User'] = "owner"
            json_dict['PathOrToken'] = path_shared
            json_dict['Permissions'] = "rPe"
            _, headers, answer = self._sharing_api_json("token", "update", check=400, login="owner:ownerpw", json_dict=json_dict)

            # update map to "rPE"
            logging.info("\n*** update token with bday conversion ('rPE' permissions) -> not supported")
            json_dict = {}
            json_dict['User'] = "owner"
            json_dict['PathOrToken'] = path_shared
            json_dict['Permissions'] = "rPE"
            _, headers, answer = self._sharing_api_json("token", "update", check=400, login="owner:ownerpw", json_dict=json_dict)

            # update map Conversion
            logging.info("\n*** update token remove Conversion -> not supported")
            json_dict = {}
            json_dict['User'] = "owner"
            json_dict['PathOrToken'] = path_shared
            json_dict['Conversion'] = ""
            _, headers, answer = self._sharing_api_json("token", "update", check=400, login="owner:ownerpw", json_dict=json_dict)

    def test_sharing_api_token_ics_bday(self) -> None:
        """share-by-token ics with bday conversion (has to fail)."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_token": True,
                                    "permit_properties_overlay": "True",
                                    "enforce_properties_overlay": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_header_on_debug": "True",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            path_mapped = "/owner/calendar-" + db_type + ".ics/"
            self.mkcalendar(path_mapped, login="owner:ownerpw")

            # create map
            logging.info("\n*** create token of calendar with bday conversion -> fail")
            json_dict = {}
            json_dict['User'] = "owner"
            json_dict['PathMapped'] = path_mapped
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            json_dict['Conversion'] = "bday"
            _, headers, answer = self._sharing_api_json("token", "create", check=400, login="owner:ownerpw", json_dict=json_dict)

    def test_sharing_api_map_properies_overlay_unicode(self) -> None:
        """share-by-map API usage tests related to properties overlay using unicode."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": "True",
                                    "permit_create_token": "True",
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            path_mapped = "/owner/calendarPFP-" + db_type + ".ics/"
            path_shared_r = "/user/calendarPFP-shared-by-owner-r-" + db_type + ".ics/"
            self.mkcalendar(path_mapped, login="owner:ownerpw")

            # check PROPFIND as owner
            logging.info("\n*** PROPFIND collection owner -> ok")
            _, responses = self.propfind(path_mapped, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <prop>
        <current-user-principal />
    </prop>
</propfind>""", login="owner:ownerpw")
            logging.info("response: %r", responses)
            response = responses[path_mapped]
            assert not isinstance(response, int) and len(response) == 1
            status, prop = response["D:current-user-principal"]
            assert status == 200 and len(prop) == 1
            element = prop.find(xmlutils.make_clark("D:href"))
            assert element is not None and element.text == "/owner/"

            description_owner = "Test-Uni😀code-Single'Quote-UmÄlaut-Double\"Quote"
            description_user = 'Test-Uni😁code-Single\'Quote-Sßz-Double"quote'

            # execute PROPPATCH as owner
            logging.info("\n*** PROPPATCH collection owner -> ok")
            self._proppatch_calendar_description(path_mapped, login="owner:ownerpw", description=description_owner)

            # verify PROPPATCH by owner
            logging.info("\n*** PROPFIND collection owner (verify collection change) -> ok")
            description = self._propfind_calendar_description(path_mapped, login="owner:ownerpw")
            assert description == description_owner

            # create map
            logging.info("\n*** create map user/owner:rP -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Permissions'] = "rP"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            # enable map by user
            logging.info("\n*** enable map by user")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)

            # verify PROPFIND as user
            logging.info("\n*** PROPFIND collection user")
            description = self._propfind_calendar_description(path_shared_r, login="user:userpw")
            assert description == description_owner

            # execute PROPPATCH as user
            logging.info("\n*** PROPPATCH collection user -> ok")
            self._proppatch_calendar_description(path_shared_r, login="user:userpw", description=description_user)
            self._proppatch_calendar_color(path_shared_r, login="user:userpw", color="#FFFFFF")

            logging.info("\n*** list (json->json)")
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"
            assert answer_dict['Lines'] == 1

            # verify overlay as user
            logging.info("\n*** PROPFIND collection user (overlay) -> ok")
            description = self._propfind_calendar_description(path_shared_r, login="user:userpw")
            assert description == description_user

            # verify overlay not visible by owner
            logging.info("\n*** PROPFIND collection owner (no collection change) -> ok")
            description = self._propfind_calendar_description(path_mapped, login="owner:ownerpw")
            assert description == description_owner

            # check properties file
            collection_props_path = os.path.join(self.colpath, "collection-root", path_mapped.removeprefix('/'), ".Radicale.props")
            logging.info("collection_props path: %r", collection_props_path)
            with open(collection_props_path) as f:
                props = json.load(f)
            logging.info("collection_props: %r", props)
            assert props['C:calendar-description'] == description_owner

            # reconfigure to trigger restart and reparsing of database
            self.configure({"auth": {"type": "htpasswd"}})

            # verify overlay as user
            logging.info("\n*** PROPFIND collection user (overlay) -> ok")
            description = self._propfind_calendar_description(path_shared_r, login="user:userpw")
            assert description == description_user

    @pytest.mark.skipif(not pathutils.path_supports_unicode(tempfile.mkdtemp()), reason="TEMP is not supporting unicode")
    def test_sharing_api_map_user_unicode(self) -> None:
        """share-by-map API usage tests related to properties overlay using unicode."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": "True",
                                    "permit_create_token": "True",
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            path_mapped = "/owner/calendarPFP-" + db_type + ".ics/"
            path_shared_r = "/us😀er/calendarPFP-shared-by-owner-r-" + db_type + ".ics/"
            self.mkcalendar(path_mapped, login="owner:ownerpw")

            # create map
            logging.info("\n*** create map user/owner:rP -> ok")
            json_dict = {}
            json_dict['User'] = "us😀er"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Permissions'] = "rP"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            # enable map by user
            logging.info("\n*** enable map by user")
            json_dict = {}
            json_dict['User'] = "us😀er"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="us😀er:user😀pw", json_dict=json_dict)

    @pytest.mark.skipif(not pathutils.path_supports_unicode(tempfile.mkdtemp()), reason="TEMP is not supporting unicode")
    def test_sharing_api_map_path_unicode(self) -> None:
        """share-by-map API usage tests related to properties overlay using unicode."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": "True",
                                    "permit_create_token": "True",
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            path_mapped = "/owner/calendar😀PFP-" + db_type + ".ics/"
            path_shared_r = "/user/calendar😁PFP-shared-by-owner-r-" + db_type + ".ics/"
            self.mkcalendar(path_mapped, login="owner:ownerpw")

            # create map
            logging.info("\n*** create map user/owner:rP -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Permissions'] = "rP"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "success"

            # enable map by user
            logging.info("\n*** enable map by user")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict=json_dict)

    def test_sharing_api_map_strict_user_unicode(self) -> None:
        """share-by-map API usage tests related to properties overlay using unicode in user."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": "True",
                                    "permit_create_token": "True",
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "server": {"validate_user_value": "strict"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            path_mapped = "/owner/calendarPFP-" + db_type + ".ics/"
            path_shared_r = "/user/calendarPFP-shared-by-owner-r-" + db_type + ".ics/"
            self.mkcalendar(path_mapped, login="owner:ownerpw")

            # create map
            logging.info("\n*** create map user/owner:rP -> failed")
            json_dict = {}
            json_dict['User'] = "us😁er"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Permissions'] = "rP"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=400, login="owner:ownerpw", json_dict=json_dict)

    def test_sharing_api_map_strict_path_unicode(self) -> None:
        """share-by-map API usage tests related to properties overlay using unicode in user."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": "True",
                                    "permit_create_token": "True",
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "server": {"validate_path_value": "strict"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            logging.info("\n*** create collection, already rejected in early state")
            path_mapped = "/owner/calendar😀PFP-" + db_type + ".ics/"
            path_shared_r = "/user/calendarPFP-shared-by-owner-r-" + db_type + ".ics/"
            self.mkcalendar(path_mapped, login="owner:ownerpw", check=400)

            logging.info("\n*** create collection")
            path_mapped = "/owner/calendarPFP-" + db_type + ".ics/"
            path_shared_r = "/user/calendar😁PFP-shared-by-owner-r-" + db_type + ".ics/"
            self.mkcalendar(path_mapped, login="owner:ownerpw")

            # create map
            logging.info("\n*** create map user/owner:rP -> ok")
            json_dict = {}
            json_dict['User'] = "user"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Permissions'] = "rP"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=400, login="owner:ownerpw", json_dict=json_dict)

    def test_sharing_api_map_user_group_by_realm(self) -> None:
        """share-by-map API usage tests related user group by realm."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": "True",
                                    "permit_create_map_for_group": "True",
                                    "permit_create_token": "False",
                                    "collection_by_map": "True",
                                    "collection_by_token": "False"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            path_mapped = "/owner/calendarPFP-" + db_type + ".ics/"
            path_mapped2 = "/owner/calendarPFP2-" + db_type + ".ics/"
            path_shared_r = "/{user}/calendarPFP-shared-by-owner-r-" + db_type + ".ics/"
            path_shared2_r = "/{user}/calendarPFP2-shared-by-owner-r-" + db_type + ".ics/"
            path_shared_r_base = "/{user}/"
            self.mkcalendar(path_mapped, login="owner:ownerpw")
            self.mkcalendar(path_mapped2, login="owner:ownerpw")

            # create map
            logging.info("\n*** create map @domain/owner:r -> success")
            json_dict = {}
            json_dict['User'] = "@domain.example"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)

            # create map
            logging.info("\n*** create map @domain/owner:r -> success")
            json_dict = {}
            json_dict['User'] = "@domain.example"
            json_dict['PathMapped'] = path_mapped2
            json_dict['PathOrToken'] = path_shared2_r
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)

            # update map with invalid user
            logging.info("\n*** update map @domain,@domain2/owner:r -> 400")
            json_dict = {}
            json_dict['User'] = "@domain.example,@domain.tld"
            json_dict['PathMapped'] = path_mapped2
            json_dict['PathOrToken'] = path_shared2_r
            _, headers, answer = self._sharing_api_json("map", "update", check=400, login="owner:ownerpw", json_dict=json_dict)

            # update map with flag permissions
            logging.info("\n*** update map @domain/owner:ru -> 400")
            json_dict = {}
            json_dict['User'] = "@domain.example"
            json_dict['PathMapped'] = path_mapped2
            json_dict['PathOrToken'] = path_shared2_r
            json_dict['Permissions'] = "ru"
            _, headers, answer = self._sharing_api_json("map", "update", check=400, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** update map @domain/owner:rU -> 400")
            json_dict = {}
            json_dict['User'] = "@domain.example"
            json_dict['PathMapped'] = path_mapped2
            json_dict['PathOrToken'] = path_shared2_r
            json_dict['Permissions'] = "rU"
            _, headers, answer = self._sharing_api_json("map", "update", check=400, login="owner:ownerpw", json_dict=json_dict)

            # verify sharing API/list as owner
            logging.info("\n*** API list owner")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] != "not-found"
            assert answer_dict['Lines'] == 2
            assert answer_dict['Content'][0]['PathOrToken'] in [path_shared_r, path_shared2_r]
            assert answer_dict['Content'][1]['PathOrToken'] in [path_shared_r, path_shared2_r]
            for permission in ["e", "p", "u", "r"]:
                assert permission in answer_dict['Content'][0]['Permissions']
                assert permission in answer_dict['Content'][1]['Permissions']

            # verify PROPFIND as user1
            logging.info("\n*** PROPFIND collection user1@domain.example")
            path_shared_r_user = path_shared_r.replace("{user}", "user1@domain.example")
            path_shared2_r_user = path_shared2_r.replace("{user}", "user1@domain.example")
            _, responses = self.propfind(path_shared_r_user, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="user1@domain.example:user1@pw")
            assert path_shared_r_user.replace('@', '%40') in responses

            # verify sharing API/list as user1
            logging.info("\n*** API list user1@domain.example")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user1@domain.example:user1@pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] != "not-found"
            assert answer_dict['Lines'] == 2
            assert answer_dict['Content'][0]['PathOrToken'] in [path_shared_r_user, path_shared2_r_user]
            assert answer_dict['Content'][1]['PathOrToken'] in [path_shared_r_user, path_shared2_r_user]
            for permission in ["e", "p", "U", "r"]:
                assert permission in answer_dict['Content'][0]['Permissions']
                assert permission in answer_dict['Content'][1]['Permissions']
            for permission in ["u", "w"]:
                assert permission not in answer_dict['Content'][0]['Permissions']
                assert permission not in answer_dict['Content'][1]['Permissions']

            # verify sharing API/disable as user1
            logging.info("\n*** disable map @domain/user1 -> 403")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared_r_user
            _, headers, answer = self._sharing_api_json("map", "disable", check=403, login="user1@domain.example:user1@pw", json_dict=json_dict)

            # verify sharing API/update as user1
            logging.info("\n*** disable map @domain/user1 via 'update' -> 403")
            json_dict = {}
            json_dict['Enabled'] = False
            json_dict['PathOrToken'] = path_shared_r_user
            _, headers, answer = self._sharing_api_json("map", "update", check=403, login="user1@domain.example:user1@pw", json_dict=json_dict)

            # adjust permissions
            logging.info("\n*** update map @domain/owner:rw -> 200")
            json_dict = {}
            json_dict['User'] = "@domain.example"
            json_dict['PathMapped'] = path_mapped
            json_dict['PathOrToken'] = path_shared_r
            json_dict['Permissions'] = "rw"
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            json_dict = {}
            json_dict['User'] = "@domain.example"
            json_dict['PathMapped'] = path_mapped2
            json_dict['PathOrToken'] = path_shared2_r
            json_dict['Permissions'] = "rw"
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            # verify PROPFIND as user2
            logging.info("\n*** PROPFIND collection user2@domain.example")
            path_shared_r_user = path_shared_r.replace("{user}", "user2@domain.example")
            path_shared2_r_user = path_shared2_r.replace("{user}", "user2@domain.example")
            _, responses = self.propfind(path_shared_r_user, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="user2@domain.example:user2@pw")
            assert path_shared_r_user.replace('@', '%40') in responses

            # verify sharing API/list as user2
            logging.info("\n*** API list user2@domain.example")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user2@domain.example:user2@pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] != "not-found"
            assert answer_dict['Lines'] == 2
            assert answer_dict['Content'][0]['PathOrToken'] in [path_shared_r_user, path_shared2_r_user]
            assert answer_dict['Content'][1]['PathOrToken'] in [path_shared_r_user, path_shared2_r_user]
            for permission in ["e", "p", "U", "r", "w"]:
                assert permission in answer_dict['Content'][0]['Permissions']
                assert permission in answer_dict['Content'][1]['Permissions']
            for permission in ["u"]:
                assert permission not in answer_dict['Content'][0]['Permissions']
                assert permission not in answer_dict['Content'][1]['Permissions']

            # verify PROPFIND as user1
            logging.info("\n*** PROPFIND collection user1@domain.tld")
            path_shared_r_user = path_shared_r.replace("{user}", "user1@domain.tld")
            _, responses = self.propfind(path_shared_r_user, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="user1@domain.tld:user1@pw", check=404)

            # verify sharing API/list as user1
            logging.info("\n*** API list user1@domain.tld")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user1@domain.tld:user1@pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "not-found"
            assert answer_dict['Lines'] == 0

            # verify PROPFIND as user2
            logging.info("\n*** PROPFIND collection user2@domain.tld")
            path_shared_r_user = path_shared_r.replace("{user}", "user2@domain.tld")
            _, responses = self.propfind(path_shared_r_user, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="user2@domain.tld:user2@pw", check=404)

            # verify sharing API/list as user2
            logging.info("\n*** API list user2@domain.tld")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user2@domain.tld:user2@pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] == "not-found"
            assert answer_dict['Lines'] == 0

            # verify PROPFIND as user1 in list
            logging.info("\n*** PROPFIND collection DEPTH=1 user1@domain.example")
            path_shared_r_base_user = path_shared_r_base.replace("{user}", "user1@domain.example")
            path_shared_r_user = path_shared_r.replace("{user}", "user1@domain.example")
            path_shared2_r_user = path_shared_r.replace("{user}", "user1@domain.example")
            _, responses = self.propfind(path_shared_r_base_user, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="user1@domain.example:user1@pw", HTTP_DEPTH="1")
            assert path_shared_r_base_user.replace('@', '%40') in responses
            assert path_shared_r_user.replace('@', '%40') in responses
            assert path_shared2_r_user.replace('@', '%40') in responses

            # execute PROPPATCH as user
            logging.info("\n*** PROPPATCH collection user1@domain.example -> forbidden")
            self._proppatch_calendar_color(path_shared_r_user, login="user1@domain.example:user1@pw", color="#FFFFFF", check=403)

            # verify PROPFIND as user1 not in list
            logging.info("\n*** PROPFIND collection DEPTH=1 user1@domain.tld")
            path_shared_r_base_user = path_shared_r_base.replace("{user}", "user1@domain.tld")
            path_shared_r_user = path_shared_r.replace("{user}", "user1@domain.tld")
            _, responses = self.propfind(path_shared_r_base_user, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="user1@domain.tld:user1@pw", HTTP_DEPTH="1")
            assert path_shared_r_base_user.replace('@', '%40') in responses
            assert path_shared_r_user.replace('@', '%40') not in responses

            logging.info("\n*** PROPPATCH collection user1@domain.tld -> not found")
            self._proppatch_calendar_color(path_shared_r_user, login="user1@domain.tld:user1@pw", color="#FFFFFF", check=404)

    def test_sharing_api_map_user_group_by_local_with_htgroup(self) -> None:
        """share-by-map API usage tests related user group by local with htgroup."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "group": {"type": "htgroup",
                                  "htgroup_filename": self.htgroup_file_path},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": "True",
                                    "permit_create_map_for_group": "True",
                                    "permit_create_token": "False",
                                    "collection_by_map": "True",
                                    "collection_by_token": "False"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            path_mapped1 = "/owner/calendarUGBL1-" + db_type + ".ics/"
            path_mapped2 = "/owner/calendarUGBL2-" + db_type + ".ics/"
            path_mapped3 = "/owner/calendarUGBL3-" + db_type + ".ics/"
            path_mapped4 = "/owner/abookUGBL4-" + db_type + ".vcf/"
            path_shared1_r = "/{user}/calendarUGBL1-shared-by-owner-r-" + db_type + ".ics/"
            path_shared2_r = "/{user}/calendarUGBL2-shared-by-owner-r-" + db_type + ".ics/"
            path_shared3_r = "/{user}/calendarUGBL3-shared-by-owner-r-" + db_type + ".ics/"
            path_shared4_r = "/{user}/abookUGBL4-shared-by-owner-r-" + db_type + ".vcf/"
            path_shared_r_base = "/{user}/"
            self.mkcalendar(path_mapped1, login="owner:ownerpw")
            self.mkcalendar(path_mapped2, login="owner:ownerpw")
            self.mkcalendar(path_mapped3, login="owner:ownerpw")
            self.create_addressbook(path_mapped4, login="owner:ownerpw")

            # create map
            logging.info("\n*** create map :group1/owner -> 400 (unsupported permissions)")
            json_dict = {}
            json_dict['User'] = ":group1"
            json_dict['PathMapped'] = path_mapped1
            json_dict['PathOrToken'] = path_shared1_r
            json_dict['Permissions'] = "rP"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=400, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** create map :group1/owner -> 400 (unsupported permissions)")
            json_dict = {}
            json_dict['User'] = ":group1"
            json_dict['PathMapped'] = path_mapped1
            json_dict['PathOrToken'] = path_shared1_r
            json_dict['Permissions'] = "rE"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=400, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** create map :group1/owner -> 400 (unsupported permissions)")
            json_dict = {}
            json_dict['User'] = ":group1"
            json_dict['PathMapped'] = path_mapped1
            json_dict['PathOrToken'] = path_shared1_r
            json_dict['Permissions'] = "rEP"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=400, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** create map :group1/owner -> success")
            json_dict = {}
            json_dict['User'] = ":group1"
            json_dict['PathMapped'] = path_mapped1
            json_dict['PathOrToken'] = path_shared1_r
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** create map :group2/owner -> success")
            json_dict = {}
            json_dict['User'] = ":group2"
            json_dict['PathMapped'] = path_mapped2
            json_dict['PathOrToken'] = path_shared2_r
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** create map :group1,group2/owner -> success")
            json_dict = {}
            json_dict['User'] = ":group1,group2"
            json_dict['PathMapped'] = path_mapped3
            json_dict['PathOrToken'] = path_shared3_r
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** create map :group3/owner -> success")
            json_dict = {}
            json_dict['User'] = ":group3"
            json_dict['PathMapped'] = path_mapped4
            json_dict['PathOrToken'] = path_shared4_r
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            json_dict['Conversion'] = "bday"
            json_dict['Actions'] = {'config': {'conversion_bday_age_max': 99}}
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)

            # verify sharing API/list as owner
            logging.info("\n*** API list owner")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] != "not-found"
            assert answer_dict['Lines'] == 4

            # verify PROPFIND as user1
            logging.info("\n*** PROPFIND collection DEPTH=1 user1")
            path_shared_r_base_user = path_shared_r_base.replace("{user}", "user1")
            path_shared1_r_user = path_shared1_r.replace("{user}", "user1")
            path_shared2_r_user = path_shared2_r.replace("{user}", "user1")
            path_shared3_r_user = path_shared3_r.replace("{user}", "user1")
            _, responses = self.propfind(path_shared_r_base_user, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="user1:user1pw", HTTP_DEPTH="1")
            assert path_shared_r_base_user in responses
            assert path_shared1_r_user in responses
            assert path_shared2_r_user not in responses
            assert path_shared3_r_user in responses

            # verify sharing API/list as user1
            logging.info("\n*** API list user1")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user1:user1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] != "not-found"
            assert answer_dict['Lines'] == 2
            assert answer_dict['Content'][0]['PathOrToken'] in [path_shared1_r_user, path_shared3_r_user]
            assert answer_dict['Content'][1]['PathOrToken'] in [path_shared3_r_user, path_shared1_r_user]

            # verify sharing API/disable as user1
            logging.info("\n*** disable map user1 -> 403")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared1_r_user
            _, headers, answer = self._sharing_api_json("map", "disable", check=403, login="user1:user1pw", json_dict=json_dict)

            # verify sharing API/update as user1
            logging.info("\n*** disable map user1 using 'update' -> 403")
            json_dict = {}
            json_dict['Enabled'] = False
            json_dict['PathOrToken'] = path_shared1_r_user
            _, headers, answer = self._sharing_api_json("map", "update", check=403, login="user1:user1pw", json_dict=json_dict)

            # verify PROPFIND as user2
            logging.info("\n*** PROPFIND collection DEPTH=1 user2")
            path_shared_r_base_user = path_shared_r_base.replace("{user}", "user2")
            path_shared1_r_user = path_shared1_r.replace("{user}", "user2")
            path_shared2_r_user = path_shared2_r.replace("{user}", "user2")
            path_shared3_r_user = path_shared3_r.replace("{user}", "user2")
            _, responses = self.propfind(path_shared_r_base_user, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="user2:user2pw", HTTP_DEPTH="1")
            assert path_shared_r_base_user in responses
            assert path_shared1_r_user not in responses
            assert path_shared2_r_user in responses
            assert path_shared3_r_user in responses

            # verify sharing API/list as user2
            logging.info("\n*** API list user2")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user2:user2pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] != "not-found"
            assert answer_dict['Lines'] == 2
            assert answer_dict['Content'][0]['PathOrToken'] in [path_shared2_r_user, path_shared3_r_user]
            assert answer_dict['Content'][1]['PathOrToken'] in [path_shared3_r_user, path_shared2_r_user]

            # verify sharing API/list as user3
            path_shared4_r_user = path_shared4_r.replace("{user}", "user3")
            logging.info("\n*** API list user3")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user3:user3pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] != "not-found"
            assert answer_dict['Lines'] == 1
            assert answer_dict['Content'][0]['PathOrToken'] in [path_shared4_r_user]

            # try upload item as user1 -> fail (w permission missing)
            logging.info("\n*** PUT to shared1 as user1 -> 403")
            path_shared1_r_user = path_shared1_r.replace("{user}", "user1")
            event = get_file_content("event1.ics")
            self.put(path_shared1_r_user, event, login="user1:user1pw", check=403)

            # update permissions
            logging.info("\n*** update map :group1/owner -> success")
            json_dict = {}
            json_dict['PathMapped'] = path_mapped1
            json_dict['PathOrToken'] = path_shared1_r
            json_dict['Permissions'] = "rw"
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** update map :group3/owner -> success")
            json_dict = {}
            json_dict['PathMapped'] = path_mapped3
            json_dict['PathOrToken'] = path_shared3_r
            json_dict['Permissions'] = "rw"
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            # upload item as user1 -> success
            logging.info("\n*** PUT to shared1 as user1 -> 201")
            path_shared1_r_user = path_shared1_r.replace("{user}", "user1")
            event = get_file_content("event1.ics")
            self.put(path_shared1_r_user, event, login="user1:user1pw")

            # propfind as user1 -> success
            logging.info("\n*** PROPFIND collection user1")
            path_shared1_r_user = path_shared1_r.replace("{user}", "user1")
            _, responses = self.propfind(path_shared1_r_user, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="user1:user1pw")
            assert path_shared1_r_user in responses

            # report as user1 -> success
            logging.info("\n*** REPORT collection user1")
            path_shared1_r_user = path_shared1_r.replace("{user}", "user1")
            item_shared1_r_user = path_shared1_r.replace("{user}", "user1") + "event1.ics"
            _, responses = self.report(path_shared1_r_user, """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop xmlns:D="DAV:">
        <D:getetag />
    </D:prop>
</C:calendar-query>""", login="user1:user1pw")
            assert item_shared1_r_user in responses

            # report as user2 -> success
            logging.info("\n*** REPORT collection user2")
            path_shared1_r_user = path_shared1_r.replace("{user}", "user2")
            item_shared1_r_user = path_shared1_r.replace("{user}", "user2") + "event1.ics"
            _, responses = self.report(path_shared1_r_user, """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop xmlns:D="DAV:">
        <D:getetag />
    </D:prop>
</C:calendar-query>""", login="user2:user2pw", check=404)

            # get item as user1 -> success
            logging.info("\n*** GET from shared1 as user1")
            item_shared1_r_user = path_shared1_r.replace("{user}", "user1") + "event1.ics"
            self.get(item_shared1_r_user, login="user1:user1pw")

            # get item as user2 -> 404
            logging.info("\n*** GET from shared3 as user2")
            item_shared3_r_user = path_shared1_r.replace("{user}", "user2") + "event1.ics"
            self.get(item_shared3_r_user, login="user2:user2pw", check=404)

            # move item as user1 -> success
            logging.info("\n*** MOVE item shared1 to shared3 as user1")
            item_shared1_r_user = path_shared1_r.replace("{user}", "user1") + "event1.ics"
            item_shared3_r_user = path_shared3_r.replace("{user}", "user1") + "event1.ics"
            self.request("MOVE", item_shared1_r_user, login="user1:user1pw", HTTP_DESTINATION="http://127.0.0.1"+item_shared3_r_user, check=201)

            # get item as user2 -> 200
            logging.info("\n*** GET from shared3 as user2")
            item_shared3_r_user = path_shared3_r.replace("{user}", "user2") + "event1.ics"
            self.get(item_shared3_r_user, login="user2:user2pw")

            # delete item as user1 -> 404
            logging.info("\n*** DELETE from shared1 as user1 -> 404")
            item_shared1_r_user = path_shared1_r.replace("{user}", "user1") + "event1.ics"
            self.delete(item_shared1_r_user, login="user1:user1pw", check=404)

            # delete item as user1
            logging.info("\n*** DELETE from shared3 as user1 -> 200")
            item_shared3_r_user = path_shared3_r.replace("{user}", "user1") + "event1.ics"
            self.delete(item_shared3_r_user, login="user1:user1pw")

            # try proppatch -> 403
            logging.info("\n*** PROPPATCH shared3 as user1 -> 403")
            path_shared3_r_user = path_shared3_r.replace("{user}", "user1")
            self._proppatch_calendar_color(path_shared3_r_user, login="user1:user1pw", color="#FFFFFF", check=403)

    def test_sharing_api_map_user_group_incl_self_by_local(self) -> None:
        """share-by-map API usage tests related user group by local incl self."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "group": {"type": "htgroup",
                                  "htgroup_filename": self.htgroup_file_path},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": "True",
                                    "permit_create_map_for_group": "True",
                                    "permit_create_token": "False",
                                    "collection_by_map": "True",
                                    "collection_by_token": "False"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            path_mapped1 = "/user1/calendarU1-" + db_type + ".ics/"
            path_shared1_r = "/{user}/calendarU1-shared-by-user1-r-" + db_type + ".ics/"
            path_shared_r_base = "/{user}/"
            self.mkcalendar(path_mapped1, login="user1:user1pw")

            path_mapped_addressbook = "/user1/addressbook-" + db_type + ".vcf/"
            path_shared_bday = "/{user}/bday-" + db_type + ".ics/"
            self.create_addressbook(path_mapped_addressbook, login="user1:user1pw")

            # create map
            logging.info("\n*** create map :group1/user1 -> success")
            json_dict = {}
            json_dict['User'] = ":group12"
            json_dict['PathMapped'] = path_mapped1
            json_dict['PathOrToken'] = path_shared1_r
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="user1:user1pw", json_dict=json_dict)

            # create map
            logging.info("\n*** create map(bday) :group1/user1 -> success")
            json_dict = {}
            json_dict['User'] = ":group12"
            json_dict['PathMapped'] = path_mapped_addressbook
            json_dict['PathOrToken'] = path_shared_bday
            json_dict['Conversion'] = "bday"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="user1:user1pw", json_dict=json_dict)

            # verify sharing API/list as user1
            logging.info("\n*** API list user1")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user1:user1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] != "not-found"
            assert answer_dict['Lines'] == 2

            # verify sharing API/list as user2
            logging.info("\n*** API list user2")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user2:user2pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] != "not-found"
            assert answer_dict['Lines'] == 2

            # verify PROPFIND as user1
            logging.info("\n*** PROPFIND collection DEPTH=1 user1 (self-shared suppressed)")
            path_shared_r_base_user = path_shared_r_base.replace("{user}", "user1")
            path_shared1_r_user = path_shared1_r.replace("{user}", "user1")
            path_shared_bday_user = path_shared_bday.replace("{user}", "user1")
            _, responses = self.propfind(path_shared_r_base_user, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="user1:user1pw", HTTP_DEPTH="1")
            assert path_shared_r_base_user in responses
            assert path_shared1_r_user not in responses
            assert path_mapped1 in responses
            assert path_mapped_addressbook in responses
            assert path_shared_bday_user in responses

            # verify PROPFIND as user2
            logging.info("\n*** PROPFIND collection DEPTH=1 user2")
            path_shared_r_base_user = path_shared_r_base.replace("{user}", "user2")
            path_shared1_r_user = path_shared1_r.replace("{user}", "user2")
            path_shared_bday_user = path_shared_bday.replace("{user}", "user2")
            _, responses = self.propfind(path_shared_r_base_user, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="user2:user2pw", HTTP_DEPTH="1")
            assert path_shared_r_base_user in responses
            assert path_shared1_r_user in responses
            assert path_mapped1 not in responses
            assert path_mapped_addressbook not in responses
            assert path_shared_bday_user in responses

    def test_sharing_api_map_user_group_incl_self_equal_name_bday_conflict_by_local(self) -> None:
        """share-by-map API usage tests related user group by local incl self."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "group": {"type": "htgroup",
                                  "htgroup_filename": self.htgroup_file_path},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": "True",
                                    "permit_create_map_for_group": "True",
                                    "permit_create_token": "False",
                                    "collection_by_map": "True",
                                    "collection_by_token": "False"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        path_mapped_contacts = "/user1/contactsGroup12.vcf/"
        path_shared_contacts = "/{user}/contactsGroup12.vcf/"
        path_shared_bday = "/{user}/bdayGroup12.ics/"
        path_shared_base = "/{user}/"
        self.create_addressbook(path_mapped_contacts, login="user1:user1pw")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            # create map
            logging.info("\n*** create map :group1/user1 -> success")
            json_dict = {}
            json_dict['User'] = ":group12"
            json_dict['PathMapped'] = path_mapped_contacts
            json_dict['PathOrToken'] = path_shared_contacts
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="user1:user1pw", json_dict=json_dict)

            json_dict = {}
            json_dict['User'] = ":group12"
            json_dict['PathMapped'] = path_mapped_contacts
            json_dict['PathOrToken'] = path_shared_bday
            json_dict['Conversion'] = "bday"
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="user1:user1pw", json_dict=json_dict)

            # verify sharing API/list as user1
            logging.info("\n*** API list user1")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user1:user1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] != "not-found"
            assert answer_dict['Lines'] == 2

            # verify sharing API/list as user2
            logging.info("\n*** API list user2")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user2:user2pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] != "not-found"
            assert answer_dict['Lines'] == 2

            # verify PROPFIND as user1
            logging.info("\n*** PROPFIND collection DEPTH=1 user1")
            path_shared_base_user = path_shared_base.replace("{user}", "user1")
            path_shared_contacts_user = path_shared_contacts.replace("{user}", "user1")
            path_shared_bday_user = path_shared_bday.replace("{user}", "user1")
            _, responses = self.propfind(path_shared_base_user, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="user1:user1pw", HTTP_DEPTH="1")
            assert path_shared_base_user in responses
            assert path_shared_contacts_user in responses
            assert path_shared_bday_user in responses

            # verify PROPFIND as user2
            logging.info("\n*** PROPFIND collection DEPTH=1 user2")
            path_shared_base_user = path_shared_base.replace("{user}", "user2")
            path_shared_contacts_user = path_shared_contacts.replace("{user}", "user2")
            path_shared_bday_user = path_shared_bday.replace("{user}", "user2")
            _, responses = self.propfind(path_shared_base_user, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="user2:user2pw", HTTP_DEPTH="1")
            assert path_shared_base_user in responses
            assert path_shared_contacts_user in responses
            assert path_shared_bday_user in responses

            logging.info("\n*** user2 extension (collision test)")
            path_user2_bday = "/user2/bdayGroup12.ics/"
            path_user2_contacts = "/user2/contactsGroup12.vcf/"
            logging.info("\n*** user2 extension, create addressbook (already shared) -> 409")
            self.create_addressbook(path_user2_contacts, login="user2:user2pw", check=409)
            logging.info("\n*** user2 extension, create calendar (already shared) -> 409")
            self.mkcalendar(path_user2_bday, login="user2:user2pw", check=409)

    def test_sharing_api_map_user_group_incl_self_equal_name_bday_overload_by_local(self) -> None:
        """share-by-map API usage tests related user group by local incl self."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "group": {"type": "htgroup",
                                  "htgroup_filename": self.htgroup_file_path},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": "True",
                                    "permit_create_map_for_group": "True",
                                    "permit_create_token": "False",
                                    "collection_by_map": "True",
                                    "collection_by_token": "False"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        path_mapped_contacts = "/user1/contactsGroup12.vcf/"
        path_shared_contacts = "/{user}/contactsGroup12.vcf/"
        path_shared_bday = "/{user}/bdayGroup12.ics/"
        path_shared_base = "/{user}/"
        self.create_addressbook(path_mapped_contacts, login="user1:user1pw")

        logging.info("\n*** user2 extension (overload in advance)")
        path_user2_bday = "/user2/bdayGroup12.ics/"
        path_user2_contacts = "/user2/contactsGroup12.vcf/"
        logging.info("\n*** user2 extension, create addressbook")
        self.create_addressbook(path_user2_contacts, login="user2:user2pw")
        logging.info("\n*** user2 extension, create calendar")
        self.mkcalendar(path_user2_bday, login="user2:user2pw")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            # create map
            logging.info("\n*** create map :group1/user1 -> success")
            json_dict = {}
            json_dict['User'] = ":group12"
            json_dict['PathMapped'] = path_mapped_contacts
            json_dict['PathOrToken'] = path_shared_contacts
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="user1:user1pw", json_dict=json_dict)

            json_dict = {}
            json_dict['User'] = ":group12"
            json_dict['PathMapped'] = path_mapped_contacts
            json_dict['PathOrToken'] = path_shared_bday
            json_dict['Conversion'] = "bday"
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="user1:user1pw", json_dict=json_dict)

            # verify sharing API/list as user1
            logging.info("\n*** API list user1")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user1:user1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] != "not-found"
            assert answer_dict['Lines'] == 2

            # verify sharing API/list as user2
            logging.info("\n*** API list user2")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user2:user2pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] != "not-found"
            assert answer_dict['Lines'] == 2

            # verify PROPFIND as user1
            logging.info("\n*** PROPFIND collection DEPTH=1 user1")
            path_shared_base_user = path_shared_base.replace("{user}", "user1")
            path_shared_contacts_user = path_shared_contacts.replace("{user}", "user1")
            path_shared_bday_user = path_shared_bday.replace("{user}", "user1")
            _, responses = self.propfind(path_shared_base_user, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="user1:user1pw", HTTP_DEPTH="1")
            assert path_shared_base_user in responses
            assert path_shared_contacts_user in responses
            assert path_shared_bday_user in responses

            # verify PROPFIND as user2
            logging.info("\n*** PROPFIND collection DEPTH=1 user2")
            path_shared_base_user = path_shared_base.replace("{user}", "user2")
            path_shared_contacts_user = path_shared_contacts.replace("{user}", "user2")
            path_shared_bday_user = path_shared_bday.replace("{user}", "user2")
            _, responses = self.propfind(path_shared_base_user, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="user2:user2pw", HTTP_DEPTH="1")
            assert path_shared_base_user in responses
            assert path_shared_contacts_user in responses
            assert path_shared_bday_user in responses

    def test_sharing_api_map_user_group_incl_self_equal_name_by_local(self) -> None:
        """share-by-map API usage tests related user group by local incl self."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "group": {"type": "htgroup",
                                  "htgroup_filename": self.htgroup_file_path},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": "True",
                                    "permit_create_map_for_group": "True",
                                    "permit_create_token": "False",
                                    "collection_by_map": "True",
                                    "collection_by_token": "False"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        path_mapped1 = "/user1/calendarGroup12.ics/"
        path_shared1_r = "/{user}/calendarGroup12.ics/"
        path_shared_r_base = "/{user}/"
        self.mkcalendar(path_mapped1, login="user1:user1pw")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            # create map
            logging.info("\n*** create map :group1/user1 -> success")
            json_dict = {}
            json_dict['User'] = ":group12"
            json_dict['PathMapped'] = path_mapped1
            json_dict['PathOrToken'] = path_shared1_r
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="user1:user1pw", json_dict=json_dict)

            # verify sharing API/list as user1
            logging.info("\n*** API list user1 (with placeholder)")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user1:user1pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] != "not-found"
            assert answer_dict['Lines'] == 1
            assert answer_dict['Content'][0]['PathOrToken'] == path_shared1_r

            # verify sharing API/list as user2
            logging.info("\n*** API list user2 (resolved placeholder)")
            path_shared1_r_user = path_shared1_r.replace("{user}", "user2")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user2:user2pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] != "not-found"
            assert answer_dict['Lines'] == 1
            assert answer_dict['Content'][0]['PathOrToken'] == path_shared1_r_user

            # verify PROPFIND as user1
            logging.info("\n*** PROPFIND collection DEPTH=1 user1")
            path_shared_r_base_user = path_shared_r_base.replace("{user}", "user1")
            path_shared1_r_user = path_shared1_r.replace("{user}", "user1")
            _, responses = self.propfind(path_shared_r_base_user, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="user1:user1pw", HTTP_DEPTH="1")
            assert path_shared_r_base_user in responses
            assert path_shared1_r_user in responses

            # verify PROPFIND as user1
            logging.info("\n*** PROPFIND collection DEPTH=1 user1 (extended)")
            path_shared_r_base_user = path_shared_r_base.replace("{user}", "user1")
            path_shared1_r_user = path_shared1_r.replace("{user}", "user1")
            privileges_list = self._propfind_privileges(path_shared1_r_user, login="user1:user1pw")
            assert "D:write" in privileges_list
            assert "D:read" in privileges_list

            # verify PROPFIND as user2
            logging.info("\n*** PROPFIND collection DEPTH=1 user2")
            path_shared_r_base_user = path_shared_r_base.replace("{user}", "user2")
            path_shared1_r_user = path_shared1_r.replace("{user}", "user2")
            _, responses = self.propfind(path_shared_r_base_user, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="user2:user2pw", HTTP_DEPTH="1")
            assert path_shared_r_base_user in responses
            assert path_shared1_r_user in responses

            # verify PROPFIND as user2
            logging.info("\n*** PROPFIND collection DEPTH=1 user2 (extended)")
            path_shared_r_base_user = path_shared_r_base.replace("{user}", "user2")
            path_shared1_r_user = path_shared1_r.replace("{user}", "user2")
            privileges_list = self._propfind_privileges(path_shared1_r_user, login="user2:user2pw")
            assert "D:write" not in privileges_list
            assert "D:read" in privileges_list

    def test_sharing_api_map_user_group_by_local_with_realm(self) -> None:
        """share-by-map API usage tests related user group by local with realm."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "group": {"type": "htgroup",
                                  "htgroup_filename": self.htgroup_file_path},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": "True",
                                    "permit_create_map_for_group": "True",
                                    "permit_create_token": "False",
                                    "collection_by_map": "True",
                                    "collection_by_token": "False"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            path_mapped1 = "/owner/calendarUGBLR1-" + db_type + ".ics/"
            path_mapped2 = "/owner/calendarUGBLR2-" + db_type + ".ics/"
            path_mapped3 = "/owner/calendarUGBLR3-" + db_type + ".ics/"
            path_mapped4 = "/owner/calendarUGBLR4-" + db_type + ".ics/"
            path_shared1_r = "/{user}/calendarUGBLR1-shared-by-owner-r-" + db_type + ".ics/"
            path_shared2_r = "/{user}/calendarUGBLR2-shared-by-owner-r-" + db_type + ".ics/"
            path_shared3_r = "/{user}/calendarUGBLR3-shared-by-owner-r-" + db_type + ".ics/"
            path_shared4_r = "/{user}/calendarUGBLR4-shared-by-owner-r-" + db_type + ".ics/"
            path_shared_r_base = "/{user}/"
            self.mkcalendar(path_mapped1, login="owner:ownerpw")
            self.mkcalendar(path_mapped2, login="owner:ownerpw")
            self.mkcalendar(path_mapped3, login="owner:ownerpw")
            self.mkcalendar(path_mapped4, login="owner:ownerpw")

            # create map
            logging.info("\n*** create map :group101/owner -> success")
            json_dict = {}
            json_dict['User'] = ":group101"
            json_dict['PathMapped'] = path_mapped1
            json_dict['PathOrToken'] = path_shared1_r
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** create map :group102/owner -> success")
            json_dict = {}
            json_dict['User'] = ":group102"
            json_dict['PathMapped'] = path_mapped2
            json_dict['PathOrToken'] = path_shared2_r
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** create map :group101,group102/owner -> success")
            json_dict = {}
            json_dict['User'] = ":group101,group102"
            json_dict['PathMapped'] = path_mapped3
            json_dict['PathOrToken'] = path_shared3_r
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** create map @domain.example/owner -> success")
            json_dict = {}
            json_dict['User'] = "@domain.example"
            json_dict['PathMapped'] = path_mapped4
            json_dict['PathOrToken'] = path_shared4_r
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)

            # verify sharing API/list as owner
            logging.info("\n*** API list owner")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] != "not-found"
            assert answer_dict['Lines'] == 4

            # verify PROPFIND as user1
            logging.info("\n*** PROPFIND collection DEPTH=1 user1@domain.example")
            path_shared_r_base_user = path_shared_r_base.replace("{user}", "user1@domain.example")
            path_shared1_r_user = path_shared1_r.replace("{user}", "user1@domain.example")
            path_shared2_r_user = path_shared2_r.replace("{user}", "user1@domain.example")
            path_shared3_r_user = path_shared3_r.replace("{user}", "user1@domain.example")
            path_shared4_r_user = path_shared4_r.replace("{user}", "user1@domain.example")
            _, responses = self.propfind(path_shared_r_base_user, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="user1@domain.example:user1@pw", HTTP_DEPTH="1")
            assert path_shared_r_base_user.replace('@', '%40') in responses
            assert path_shared1_r_user.replace('@', '%40') in responses
            assert path_shared2_r_user.replace('@', '%40') not in responses
            assert path_shared3_r_user.replace('@', '%40') in responses
            assert path_shared4_r_user.replace('@', '%40') in responses

            # verify sharing API/list as user1
            logging.info("\n*** API list user1")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user1@domain.example:user1@pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] != "not-found"
            assert answer_dict['Lines'] == 3
            assert answer_dict['Content'][0]['PathOrToken'] in [path_shared1_r_user, path_shared3_r_user, path_shared4_r_user]
            assert answer_dict['Content'][1]['PathOrToken'] in [path_shared3_r_user, path_shared1_r_user, path_shared4_r_user]
            assert answer_dict['Content'][2]['PathOrToken'] in [path_shared3_r_user, path_shared1_r_user, path_shared4_r_user]

            # verify PROPFIND as user2
            logging.info("\n*** PROPFIND collection DEPTH=1 user2")
            path_shared_r_base_user = path_shared_r_base.replace("{user}", "user2@domain.example")
            path_shared1_r_user = path_shared1_r.replace("{user}", "user2@domain.example")
            path_shared2_r_user = path_shared2_r.replace("{user}", "user2@domain.example")
            path_shared3_r_user = path_shared3_r.replace("{user}", "user2@domain.example")
            path_shared4_r_user = path_shared4_r.replace("{user}", "user2@domain.example")
            _, responses = self.propfind(path_shared_r_base_user, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="user2@domain.example:user2@pw", HTTP_DEPTH="1")
            assert path_shared_r_base_user.replace('@', '%40') in responses
            assert path_shared1_r_user.replace('@', '%40') not in responses
            assert path_shared2_r_user.replace('@', '%40') in responses
            assert path_shared3_r_user.replace('@', '%40') in responses
            assert path_shared4_r_user.replace('@', '%40') in responses

            # verify sharing API/list as user2
            logging.info("\n*** API list user2")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user2@domain.example:user2@pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] != "not-found"
            assert answer_dict['Lines'] == 3
            assert answer_dict['Content'][0]['PathOrToken'] in [path_shared2_r_user, path_shared3_r_user, path_shared4_r_user]
            assert answer_dict['Content'][1]['PathOrToken'] in [path_shared3_r_user, path_shared2_r_user, path_shared4_r_user]
            assert answer_dict['Content'][2]['PathOrToken'] in [path_shared3_r_user, path_shared2_r_user, path_shared4_r_user]

            # try upload item as user1 -> fail (w permission missing)
            logging.info("\n*** PUT to shared1 as user1 -> 403")
            path_shared1_r_user = path_shared1_r.replace("{user}", "user1@domain.example")
            event = get_file_content("event1.ics")
            self.put(path_shared1_r_user, event, login="user1@domain.example:user1@pw", check=403)

            # update permissions
            logging.info("\n*** update map :group101/owner -> success")
            json_dict = {}
            json_dict['PathMapped'] = path_mapped1
            json_dict['PathOrToken'] = path_shared1_r
            json_dict['Permissions'] = "rw"
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** update map @domain.example/owner -> success")
            json_dict = {}
            json_dict['PathMapped'] = path_mapped3
            json_dict['PathOrToken'] = path_shared3_r
            json_dict['Permissions'] = "rw"
            _, headers, answer = self._sharing_api_json("map", "update", check=200, login="owner:ownerpw", json_dict=json_dict)

            # upload item as user1 -> success
            logging.info("\n*** PUT to shared1 as user1 -> 201")
            path_shared1_r_user = path_shared1_r.replace("{user}", "user1@domain.example")
            event = get_file_content("event1.ics")
            self.put(path_shared1_r_user, event, login="user1@domain.example:user1@pw")

            # propfind as user1 -> success
            logging.info("\n*** PROPFIND collection user1")
            path_shared1_r_user = path_shared1_r.replace("{user}", "user1@domain.example")
            _, responses = self.propfind(path_shared1_r_user, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="user1@domain.example:user1@pw")
            assert path_shared1_r_user.replace('@', '%40') in responses

            # report as user1 -> success
            logging.info("\n*** REPORT collection user1")
            path_shared1_r_user = path_shared1_r.replace("{user}", "user1@domain.example")
            item_shared1_r_user = path_shared1_r.replace("{user}", "user1@domain.example") + "event1.ics"
            _, responses = self.report(path_shared1_r_user, """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop xmlns:D="DAV:">
        <D:getetag />
    </D:prop>
</C:calendar-query>""", login="user1@domain.example:user1@pw")
            assert item_shared1_r_user.replace('@', '%40') in responses

            # report as user2 -> success
            logging.info("\n*** REPORT collection user2")
            path_shared1_r_user = path_shared1_r.replace("{user}", "user2@domain.example")
            item_shared1_r_user = path_shared1_r.replace("{user}", "user2@domain.example") + "event1.ics"
            _, responses = self.report(path_shared1_r_user, """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop xmlns:D="DAV:">
        <D:getetag />
    </D:prop>
</C:calendar-query>""", login="user2@domain.example:user2@pw", check=404)

            # get item as user1 -> success
            logging.info("\n*** GET from shared1 as user1")
            item_shared1_r_user = path_shared1_r.replace("{user}", "user1@domain.example") + "event1.ics"
            self.get(item_shared1_r_user, login="user1@domain.example:user1@pw")

            # get item as user2 -> 404
            logging.info("\n*** GET from shared3 as user2")
            item_shared3_r_user = path_shared1_r.replace("{user}", "user2@domain.example") + "event1.ics"
            self.get(item_shared3_r_user, login="user2@domain.example:user2@pw", check=404)

            # move item as user1 -> success
            logging.info("\n*** MOVE item shared1 to shared3 as user1")
            item_shared1_r_user = path_shared1_r.replace("{user}", "user1@domain.example") + "event1.ics"
            item_shared3_r_user = path_shared3_r.replace("{user}", "user1@domain.example") + "event1.ics"
            self.request("MOVE", item_shared1_r_user, login="user1@domain.example:user1@pw", HTTP_DESTINATION="http://127.0.0.1"+item_shared3_r_user, check=201)

            # get item as user2 -> 200
            logging.info("\n*** GET from shared3 as user2")
            item_shared3_r_user = path_shared3_r.replace("{user}", "user2@domain.example") + "event1.ics"
            self.get(item_shared3_r_user, login="user2@domain.example:user2@pw")

            # delete item as user1 -> 404
            logging.info("\n*** DELETE from shared1 as user1 -> 404")
            item_shared1_r_user = path_shared1_r.replace("{user}", "user1@domain.example") + "event1.ics"
            self.delete(item_shared1_r_user, login="user1@domain.example:user1@pw", check=404)

            # delete item as user1
            logging.info("\n*** DELETE from shared3 as user1 -> 200")
            item_shared3_r_user = path_shared3_r.replace("{user}", "user1@domain.example") + "event1.ics"
            self.delete(item_shared3_r_user, login="user1@domain.example:user1@pw")

    def test_sharing_api_map_overlap_user_group_by_local_with_realm(self) -> None:
        """share-by-map API usage tests related user group by local with realm and overlap."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "group": {"type": "htgroup",
                                  "htgroup_filename": self.htgroup_file_path},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": "True",
                                    "permit_create_map_for_group": "True",
                                    "permit_create_token": "False",
                                    "collection_by_map": "True",
                                    "collection_by_token": "False"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            path_mapped1 = "/owner/calendarUGBLRO1-" + db_type + ".ics/"
            path_shared1_r = "/{user}/calendarUGBLRO1-shared-by-owner-r-" + db_type + ".ics/"
            path_shared1u_r = "/user1@domain.example/calendarUGBLRO1-shared-by-owner-r-" + db_type + ".ics/"
            path_shared_r_base = "/{user}/"
            self.mkcalendar(path_mapped1, login="owner:ownerpw")

            # verify PROPFIND collection as owner
            logging.info("\n*** PROPFIND collection owner")
            privileges_list = self._propfind_privileges(path_mapped1, login="owner:ownerpw")
            logging.debug("response: %r", privileges_list)
            assert "D:read" in privileges_list
            assert "D:write-content" in privileges_list
            assert "D:write-properties" in privileges_list
            assert "D:write" in privileges_list
            assert "D:all" in privileges_list

            # create map
            logging.info("\n*** create map :group101/owner -> success")
            json_dict = {}
            json_dict['User'] = ":group101"
            json_dict['PathMapped'] = path_mapped1
            json_dict['PathOrToken'] = path_shared1_r
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)

            # verify sharing API/list as user1
            logging.info("\n*** API list user1")
            path_shared1_r_user = path_shared1_r.replace("{user}", "user1@domain.example")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user1@domain.example:user1@pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] != "not-found"
            assert answer_dict['Lines'] == 1
            assert answer_dict['Content'][0]['PathOrToken'] in [path_shared1_r_user]
            assert "w" not in answer_dict['Content'][0]['Permissions']
            assert "U" in answer_dict['Content'][0]['Permissions']

            # verify PROPFIND list as user1
            logging.info("\n*** PROPFIND collection DEPTH=1 user1@domain.example")
            path_shared_r_base_user = path_shared_r_base.replace("{user}", "user1@domain.example")
            path_shared1_r_user = path_shared1_r.replace("{user}", "user1@domain.example")
            _, responses = self.propfind(path_shared_r_base_user, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="user1@domain.example:user1@pw", HTTP_DEPTH="1")
            assert path_shared_r_base_user.replace('@', '%40') in responses
            assert path_shared1_r_user.replace('@', '%40') in responses

            # verify PROPFIND collection as user1
            logging.info("\n*** PROPFIND collection user1@domain.example")
            privileges_list = self._propfind_privileges(path_shared1_r_user, login="user1@domain.example:user1@pw")
            logging.debug("response: %r", privileges_list)
            assert "D:read" in privileges_list
            assert "D:write-content" not in privileges_list
            assert "D:write-properties" not in privileges_list
            assert "D:write" not in privileges_list
            assert "D:all" not in privileges_list

            # create map
            logging.info("\n*** create map user1@domain.example/owner -> success")
            json_dict = {}
            json_dict['User'] = "user1@domain.example"
            json_dict['PathMapped'] = path_mapped1
            json_dict['PathOrToken'] = path_shared1u_r
            json_dict['Permissions'] = "rw"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict=json_dict)

            # accept map
            logging.info("\n*** accept map user1@domain.example/owner -> success")
            json_dict = {}
            json_dict['PathOrToken'] = path_shared1u_r
            _, headers, answer = self._sharing_api_json("map", "enable", check=200, login="user1@domain.example:user1@pw", json_dict=json_dict)

            json_dict = {}
            json_dict['PathOrToken'] = path_shared1u_r
            _, headers, answer = self._sharing_api_json("map", "unhide", check=200, login="user1@domain.example:user1@pw", json_dict=json_dict)

            # verify sharing API/list as user1
            logging.info("\n*** API list user1 (overwritten)")
            json_dict = {}
            _, headers, answer = self._sharing_api_json("map", "list", check=200, login="user1@domain.example:user1@pw", json_dict=json_dict)
            answer_dict = json.loads(answer)
            assert answer_dict['Status'] != "not-found"
            assert answer_dict['Lines'] == 1
            assert answer_dict['Content'][0]['PathOrToken'] in [path_shared1u_r]
            assert "w" in answer_dict['Content'][0]['Permissions']
            assert "U" not in answer_dict['Content'][0]['Permissions']

            # verify PROPFIND list as user1
            logging.info("\n*** PROPFIND collection DEPTH=1 user1@domain.example")
            path_shared_r_base_user = path_shared_r_base.replace("{user}", "user1@domain.example")
            path_shared1_r_user = path_shared1_r.replace("{user}", "user1@domain.example")
            _, responses = self.propfind(path_shared_r_base_user, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <calendar-home-set xmlns="urn:ietf:params:xml:ns:caldav" />
</propfind>""", login="user1@domain.example:user1@pw", HTTP_DEPTH="1")
            assert path_shared_r_base_user.replace('@', '%40') in responses
            assert path_shared1_r_user.replace('@', '%40') in responses

            # verify PROPFIND collection as user1
            logging.info("\n*** PROPFIND collection user1@domain.example")
            privileges_list = self._propfind_privileges(path_shared1_r_user, login="user1@domain.example:user1@pw")
            logging.debug("response: %r", privileges_list)
            assert "D:read" in privileges_list
            assert "D:write-content" in privileges_list
            assert "D:write-properties" not in privileges_list
            assert "D:write" not in privileges_list
            assert "D:all" not in privileges_list

    def test_sharing_api_map_collisions(self) -> None:
        """share-by-map API usage tests related to collisions."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "group": {"type": "htgroup",
                                  "htgroup_filename": self.htgroup_file_path},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": "True",
                                    "permit_create_map_for_group": "True",
                                    "permit_create_token": "False",
                                    "collection_by_map": "True",
                                    "collection_by_token": "False"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            path_mapped_o1 = "/owner1/calendarO1-" + db_type + ".ics/"
            path_mapped_o2 = "/owner2/calendarO2-" + db_type + ".ics/"
            path_shared_ug = "/{user}/calendarO-shared-by-owner-" + db_type + ".ics/"
            path_shared_u1 = "/user1/calendarO-shared-by-owner-" + db_type + ".ics/"
            self.mkcalendar(path_mapped_o1, login="owner1:owner1pw")
            self.mkcalendar(path_mapped_o2, login="owner2:owner2pw")

            # create direct maps with placeholder
            json_dict = {}
            json_dict['User'] = "user1"
            json_dict['PathMapped'] = path_mapped_o1
            json_dict['PathOrToken'] = path_shared_ug
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False

            logging.info("\n*** create map with placeholder user1/owner1 -> 403")
            json_dict['PathMapped'] = path_mapped_o1
            _, headers, answer = self._sharing_api_json("map", "create", check=403, login="owner1:owner1pw", json_dict=json_dict)

            # create shared-by-realm maps without placeholder
            json_dict = {}
            json_dict['User'] = "@domain.example"
            json_dict['PathOrToken'] = path_shared_u1
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False

            logging.info("\n*** create map without placeholder :group101/owner1 -> 200")
            json_dict['PathMapped'] = path_mapped_o1
            _, headers, answer = self._sharing_api_json("map", "create", check=403, login="owner1:owner1pw", json_dict=json_dict)

            # create direct maps
            json_dict = {}
            json_dict['User'] = "user1"
            json_dict['PathOrToken'] = path_shared_u1
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False

            logging.info("\n*** create map user1/owner -> 404")
            json_dict['PathMapped'] = path_mapped_o1
            _, headers, answer = self._sharing_api_json("map", "create", check=403, login="owner:ownerpw", json_dict=json_dict)

            logging.info("\n*** create map user1/owner1 -> 200")
            json_dict['PathMapped'] = path_mapped_o1
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)

            logging.info("\n*** create map user1/owner2 -> 409")
            json_dict['PathMapped'] = path_mapped_o2
            _, headers, answer = self._sharing_api_json("map", "create", check=409, login="owner2:owner2pw", json_dict=json_dict)

            # create shared-by-realm maps with placeholder
            json_dict = {}
            json_dict['User'] = "@domain.example"
            json_dict['PathOrToken'] = path_shared_ug
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False

            logging.info("\n*** create map :group101/owner1 -> 200")
            json_dict['PathMapped'] = path_mapped_o1
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)

            json_dict['PathMapped'] = path_mapped_o2
            _, headers, answer = self._sharing_api_json("map", "create", check=409, login="owner2:owner2pw", json_dict=json_dict)

            # create shared-by-group maps with placeholder
            json_dict = {}
            json_dict['User'] = ":group101"
            json_dict['PathOrToken'] = path_shared_ug
            json_dict['Permissions'] = "r"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False

            logging.info("\n*** create map :group101/owner1 -> 200")
            json_dict['PathMapped'] = path_mapped_o1
            _, headers, answer = self._sharing_api_json("map", "create", check=409, login="owner1:owner1pw", json_dict=json_dict)
            _, headers, answer = self._sharing_api_json("map", "delete", check=200, login="owner1:owner1pw", json_dict=json_dict)
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)

            json_dict['PathMapped'] = path_mapped_o2
            _, headers, answer = self._sharing_api_json("map", "create", check=409, login="owner2:owner2pw", json_dict=json_dict)

    def test_sharing_api_map_group_no_hide(self) -> None:
        """share-by-map API usage tests related to colisions."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "group": {"type": "htgroup",
                                  "htgroup_filename": self.htgroup_file_path},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": "True",
                                    "permit_create_token": "False",
                                    "collection_by_map": "True",
                                    "collection_by_token": "False"},
                        "logging": {"request_header_on_debug": "False",
                                    "response_content_on_debug": "True",
                                    "request_content_on_debug": "True"},
                        "rights": {"type": "owner_only"}})

        json_dict: dict

        logging.info("\n*** prepare and test access")

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** test: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            path_mapped_o1 = "/owner1/calendarO1-" + db_type + ".ics/"
            path_mapped_o2 = "/owner2/calendarO2-" + db_type + ".ics/"
            path_shared_ug = "/{user}/calendarO-shared-by-owner-" + db_type + ".ics/"
            path_self_u1 = "/user1/calendarO-shared-by-owner-" + db_type + ".ics/"
            self.mkcalendar(path_mapped_o1, login="owner1:owner1pw")
            self.mkcalendar(path_mapped_o2, login="owner2:owner2pw")
            self.mkcalendar(path_self_u1, login="user1:user1pw")

            # upload item as user1 -> ok
            logging.info("\n*** PUT to self as user1 -> 201")
            event = get_file_content("event1.ics")
            self.put(path_self_u1 + "event1.ics", event, login="user1:user1pw")

            # get item as user1 -> ok
            logging.info("\n*** GET from self as user1 -> 200")
            self.get(path_self_u1 + "event1.ics", login="user1:user1pw")

            # create shared-by-realm maps without placeholder
            json_dict = {}
            json_dict['User'] = ":group1"
            json_dict['PathOrToken'] = path_shared_ug
            json_dict['PathMapped'] = path_mapped_o1
            json_dict['Permissions'] = "rw"
            json_dict['Enabled'] = True
            json_dict['Hidden'] = False

            self.configure({"sharing": {"permit_create_map_for_group": "False"}})
            logging.info("\n*** create map with placeholder but globally not allowed :group1/owner1 -> 403")
            _, headers, answer = self._sharing_api_json("map", "create", check=403, login="owner1:owner1pw", json_dict=json_dict)

            self.configure({"sharing": {"permit_create_map_for_group": "True"}})
            logging.info("\n*** create map with placeholder :group1/owner1 -> 200")
            _, headers, answer = self._sharing_api_json("map", "create", check=200, login="owner1:owner1pw", json_dict=json_dict)

            # get item as user1 -> ok
            logging.info("\n*** GET from self as user1 -> 200")
            self.get(path_self_u1 + "event1.ics", login="user1:user1pw")

    def test_sharing_api_caldav_carddav_workflow(self) -> None:
        """Share a calendar by map and an address book by token, then use both."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "rights": {"type": "owner_only"}})

        path_calendar = "/owner/coverage-calendar.ics/"
        path_book = "/owner/coverage-contacts.vcf/"
        path_shared = "/user/coverage-calendar.ics/"
        self.mkcalendar(path_calendar, login="owner:ownerpw")
        self.create_addressbook(path_book, login="owner:ownerpw")
        for name in ("event1.ics", "todo1.ics", "journal1.ics"):
            self.put(path_calendar + name, get_file_content(name), login="owner:ownerpw")
        self.put(path_book + "contact1.vcf", get_file_content("contact1.vcf"), login="owner:ownerpw")

        calendar_query = """\
<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
    <D:prop>
        <D:getetag />
    </D:prop>
    <C:filter>
        <C:comp-filter name="VCALENDAR" />
    </C:filter>
</C:calendar-query>"""
        addressbook_query = """\
<?xml version="1.0" encoding="utf-8" ?>
<C:addressbook-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:carddav">
    <D:prop>
        <D:getetag />
    </D:prop>
    <C:filter>
        <C:prop-filter name="FN" />
    </C:filter>
</C:addressbook-query>"""

        for db_type in list(filter(lambda item: item != "none", sharing.INTERNAL_TYPES)):
            logging.info("\n*** workflow: %s", db_type)
            self.configure({"sharing": {"type": db_type}})

            _, _headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict={
                "User": "user",
                "PathMapped": path_calendar,
                "PathOrToken": path_shared,
                "Permissions": "r",
                "Enabled": True,
                "Hidden": False,
            })
            assert json.loads(answer)["Status"] == "success"
            self._sharing_api_json("map", "enable", check=200, login="user:userpw", json_dict={
                "PathOrToken": path_shared,
            })
            # HiddenByUser stays set until the recipient unhides the share.
            self._sharing_api_json("map", "unhide", check=200, login="user:userpw", json_dict={
                "PathOrToken": path_shared,
            })

            _, _headers, answer = self._sharing_api_json("token", "create", check=200, login="owner:ownerpw", json_dict={
                "PathMapped": path_book,
                "Permissions": "rwp",
                "Enabled": True,
                "Hidden": False,
            })
            token = json.loads(answer)["PathOrToken"]
            assert token.startswith("/.token/v1/")

            _, responses = self.propfind("/user/", """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <prop>
        <resourcetype />
    </prop>
</propfind>""", login="user:userpw", HTTP_DEPTH="1")
            assert path_shared in responses

            _, _headers, answer = self.request("GET", path_shared, check=200, login="user:userpw")
            assert "UID:event1" in answer
            assert "UID:todo" in answer
            assert "UID:journal1" in answer
            _, responses = self.report(path_shared, calendar_query, login="user:userpw")
            for name in ("event1.ics", "todo1.ics", "journal1.ics"):
                assert path_shared + name in responses
            self.put(path_shared + "event2.ics", get_file_content("event2.ics"), check=403, login="user:userpw")

            _, _headers, answer = self.request("GET", token + "contact1.vcf", check=200)
            assert "FN:Contact" in answer
            _, responses = self.report(token, addressbook_query)
            assert token + "contact1.vcf" in responses
            added_name = "contact-added-%s.vcf" % db_type
            added = """\
BEGIN:VCARD
VERSION:3.0
UID:contact-added-%s
FN:Added %s
N:Added;%s;;;
END:VCARD
""" % (db_type, db_type, db_type)
            self.put(token + added_name, added, check=201)
            _, _headers, answer = self.request("GET", path_book + added_name, check=200, login="owner:ownerpw")
            assert "UID:contact-added-%s" % db_type in answer

            _, _headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict={})
            listed = json.loads(answer)
            assert listed["Lines"] == 1
            assert listed["Content"][0]["PathOrToken"] == path_shared
            _, _headers, answer = self._sharing_api_json("token", "list", check=200, login="owner:ownerpw", json_dict={})
            listed = json.loads(answer)
            assert listed["Lines"] == 1
            assert listed["Content"][0]["PathOrToken"] == token

            if db_type == "files":
                map_dir = os.path.join(self.colpath, "collection-db", "files", "map")
                os.mkdir(os.path.join(map_dir, "ignored-dir"))
                with open(os.path.join(map_dir, "bad-version"), "wb") as handle:
                    pickle.dump(("9", {"ShareType": "map"}), handle)
                _, _headers, answer = self._sharing_api_json("map", "list", check=200, login="owner:ownerpw", json_dict={})
                assert json.loads(answer)["Lines"] == 1

            self._sharing_api_json("map", "delete", check=200, login="owner:ownerpw", json_dict={
                "User": "user",
                "PathMapped": path_calendar,
                "PathOrToken": path_shared,
            })
            self.request("GET", path_shared, check=404, login="user:userpw")
            self._sharing_api_json("token", "delete", check=200, login="owner:ownerpw", json_dict={
                "PathOrToken": token,
            })
            self.request("GET", token, check=403)

    def _sharing_csv_path(self) -> str:
        return os.path.join(self.colpath, "collection-db", "sharing.csv")

    def _sharing_csv_rows(self) -> list:
        with open(self._sharing_csv_path(), newline="", encoding="utf-8") as handle:
            return list(csv.reader(handle, delimiter=";"))

    def _write_sharing_csv_rows(self, rows: list) -> None:
        with open(self._sharing_csv_path(), "w", newline="", encoding="utf-8") as handle:
            csv.writer(handle, delimiter=";").writerows(rows)

    def _expect_sharing_disabled(self) -> None:
        self.configure({"sharing": {"type": "csv", "database_path": ""}})
        self._sharing_api_json("all", "info", check=404, login="owner:ownerpw", json_dict={})

    def test_sharing_db_files_custom(self) -> None:
        """A CSV sharing database with custom directory."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "files",
                                    "database_path": os.path.join(self.colpath, "custom-base-dir/custom-dir"),
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "rights": {"type": "owner_only"}})

    def test_sharing_db_csv_custom(self) -> None:
        """A CSV sharing database with custom file."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "database_path": os.path.join(self.colpath, "custom-base-dir/custom-dir/custom.csv"),
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "rights": {"type": "owner_only"}})

    def test_sharing_csv_rejects_corrupt_database(self) -> None:
        """A corrupt CSV sharing database disables sharing instead of crashing."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "database_path": "",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "rights": {"type": "owner_only"}})
        self._sharing_api_json("all", "info", check=200, login="owner:ownerpw", json_dict={})
        path_calendar = "/owner/corrupt-calendar.ics/"
        path_shared = "/user/corrupt-calendar.ics/"
        self.mkcalendar(path_calendar, login="owner:ownerpw")
        _, _headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict={
            "User": "user",
            "PathMapped": path_calendar,
            "PathOrToken": path_shared,
            "Permissions": "r",
            "Enabled": True,
            "Hidden": False,
        })
        assert json.loads(answer)["Status"] == "success"

        original = self._sharing_csv_rows()
        assert len(original) >= 2
        header = original[0]
        data = original[1]
        assert "EnabledByOwner" in header
        assert "TimestampCreated" in header
        assert "Properties" in header

        def disabled_copy() -> list:
            return [list(header), list(data)]

        bad_bool = disabled_copy()
        bad_bool[1][header.index("EnabledByOwner")] = "maybe"
        bad_int = disabled_copy()
        bad_int[1][header.index("TimestampCreated")] = "abc"
        bad_json = disabled_copy()
        bad_json[1][header.index("Properties")] = "{bad"
        duplicate = disabled_copy()
        duplicate.append(list(data))
        extra = disabled_copy()
        extra[1].append("oops")
        for rows in (bad_bool, bad_int, bad_json, duplicate, extra):
            self._write_sharing_csv_rows(rows)
            self._expect_sharing_disabled()

        os.remove(self._sharing_csv_path())
        os.mkdir(self._sharing_csv_path())
        self._expect_sharing_disabled()

        missing = os.path.join(self.colpath, "missing-parent", "nested", "sharing.csv")
        self.configure({"sharing": {"type": "csv", "database_path": missing}})
        self._sharing_api_json("all", "info", check=404, login="owner:ownerpw", json_dict={})

    @pytest.mark.skipif(not shutil.which("flock"), reason="flock command not found")
    @pytest.mark.skipif(radicale.log.logger.getEffectiveLevel() >= logging.INFO, reason="requires loglevel DEBUG")
    def test_sharing_csv_storage_hook(self, caplog) -> None:
        """CSV sharing database with storage hook."""
        caplog.set_level(logging.DEBUG)
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {
                                    "type": "csv",
                                    "database_path": "",
                                    "permit_create_map": True,
                                    "permit_create_token": True,
                                    "collection_by_map": "True",
                                    "collection_by_token": "True"},
                        "storage": {"hook": "echo \"hook-json {'user':'%(user)s', 'cwd':'%(cwd)s', 'path':'%(path)s', 'request':'%(request)s', 'to_path':'%(to_path)s', 'actor':'%(actor)s'}\""},
                        "rights": {"type": "owner_only"}})
        self._sharing_api_json("all", "info", check=200, login="owner:ownerpw", json_dict={})
        path_calendar = "/owner/calendar.ics/"
        path_shared = "/user/calendar-shared.ics/"
        self.mkcalendar(path_calendar, login="owner:ownerpw")

        # acting as owner
        logging.info("\n*** PUT as owner")
        event = get_file_content("event1.ics")
        path = "/owner/calendar.ics/event1.ics"
        caplog.clear()
        self.put(path, event, login="owner:ownerpw")
        s = find_hook_json_in_list(list(caplog.messages))
        logging.debug("** json to load: %r", s)
        d = json.loads(s)
        d_ref = {
                'user': 'owner',
                'cwd': self.colpath,
                'path': os.path.join(self.colpath, "collection-root/owner/calendar.ics/event1.ics"),
                'request': 'PUT',
                'to_path': '',
                'actor': 'owner',
        }
        compare_dict(d, d_ref)

        # acting as user
        _, _headers, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict={
            "User": "user",
            "PathMapped": path_calendar,
            "PathOrToken": path_shared,
            "Permissions": "rw",
            "Enabled": True,
            "Hidden": False,
        })
        assert json.loads(answer)["Status"] == "success"

        # accept the share as user
        _, _headers, answer = self._sharing_api_json("map", "update", check=200, login="user:userpw", json_dict={
            "PathOrToken": path_shared,
            "Enabled": True,
            "Hidden": False,
        })
        assert json.loads(answer)["Status"] == "success"

        logging.info("\n*** PUT as user")
        event = get_file_content("event2.ics")
        path = "/user/calendar-shared.ics/event2.ics"
        caplog.clear()
        self.put(path, event, login="user:userpw")
        s = find_hook_json_in_list(list(caplog.messages))
        logging.debug("** json to load: %r", s)
        d = json.loads(s)
        d_ref = {
                'user': 'owner',
                'cwd': self.colpath,
                'path': os.path.join(self.colpath, "collection-root/owner/calendar.ics/event2.ics"),
                'request': 'PUT',
                'to_path': '',
                'actor': 'user',
        }
        compare_dict(d, d_ref)

    def test_sharing_api_map_collection_deleted_on_fs(self) -> None:
        """share-by-map access after a shared collection was removed from the file system."""
        self.configure({"auth": {"type": "htpasswd",
                                 "htpasswd_filename": self.htpasswd_file_path,
                                 "htpasswd_encryption": "plain"},
                        "sharing": {"type": "csv",
                                    "permit_create_map": True,
                                    "collection_by_map": "True",
                                    # PROPPATCH must reach the collection, not the share overlay
                                    "enforce_properties_overlay": "False"},
                        "rights": {"type": "owner_only"}})
        path1 = "/owner/calendarD1.ics/"
        path2 = "/owner/calendarD2.ics/"
        shared1 = "/user/calendarD1-shared.ics/"
        shared2 = "/user/calendarD2-shared.ics/"
        dir1 = os.path.join(self.colpath, "collection-root", "owner", "calendarD1.ics")
        event1 = get_file_content("event1.ics")
        event2 = get_file_content("event2.ics")
        event3 = get_file_content("event3.ics")
        report = (
            '<C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">'
            '<D:prop><D:getetag/></D:prop>'
            '<C:filter><C:comp-filter name="VCALENDAR"/></C:filter>'
            '</C:calendar-query>')
        proppatch = (
            '<D:propertyupdate xmlns:D="DAV:" xmlns:I="http://apple.com/ns/ical/">'
            '<D:set><D:prop><I:calendar-color>#00ff00</I:calendar-color></D:prop></D:set>'
            '</D:propertyupdate>')

        dest = "http://127.0.0.1/"

        logging.info("\n*** as owner: create collections, items and rw shares")
        for path, shared in ((path1, shared1), (path2, shared2)):
            self.mkcalendar(path, login="owner:ownerpw")
            _, _, answer = self._sharing_api_json("map", "create", check=200, login="owner:ownerpw", json_dict={
                "User": "user", "PathMapped": path, "PathOrToken": shared,
                "Permissions": "rw", "Enabled": True, "Hidden": False})
            assert json.loads(answer)["Status"] == "success"
            _, _, answer = self._sharing_api_json("map", "update", check=200, login="user:userpw", json_dict={
                "PathOrToken": shared, "Enabled": True, "Hidden": False})
            assert json.loads(answer)["Status"] == "success"
        self.put(path1 + "itemA.ics", event1, login="owner:ownerpw")
        self.put(path2 + "itemB.ics", event2, login="owner:ownerpw")

        logging.info("\n*** as user: all methods on the shared collection work")
        self.propfind(shared1, check=207, HTTP_DEPTH="1", login="user:userpw")
        self.report(shared1, report, check=207, login="user:userpw")
        self.get(shared1, check=200, login="user:userpw")
        self.get(shared1 + "itemA.ics", check=200, login="user:userpw")
        self.put(shared1 + "itemC.ics", event3, check=201, login="user:userpw")
        self.proppatch(shared1, proppatch, check=207, login="user:userpw")
        self.delete(shared1 + "itemC.ics", check=200, login="user:userpw")

        logging.info("\n*** as user: swap itemA and itemB between the shares")
        self.request("MOVE", shared1 + "itemA.ics", check=201, login="user:userpw",
                     HTTP_DESTINATION=dest + shared2 + "itemA.ics")
        self.request("MOVE", shared2 + "itemB.ics", check=201, login="user:userpw",
                     HTTP_DESTINATION=dest + shared1 + "itemB.ics")
        self.get(shared2 + "itemA.ics", check=200, login="user:userpw")
        self.get(shared1 + "itemB.ics", check=200, login="user:userpw")

        logging.info("\n*** delete the first collection on the file system")
        shutil.rmtree(dir1)

        logging.info("\n*** as user: every method on the shared collection fails")
        self.propfind(shared1, check=404, HTTP_DEPTH="1", login="user:userpw")
        self.report(shared1, report, check=404, login="user:userpw")
        self.get(shared1, check=404, login="user:userpw")
        self.get(shared1 + "itemB.ics", check=404, login="user:userpw")
        # missing parent collection: 409 Conflict (RFC 4918, 9.7.1)
        self.put(shared1 + "itemC.ics", event3, check=409, login="user:userpw")
        # PROPPATCH reach the collection, not the share overlay
        self.proppatch(shared1, proppatch, check=404, login="user:userpw")

        self.configure({"sharing": {"enforce_properties_overlay": "True"}})
        # PROPPATCH reach the share overlay but needs also to be rejected
        self.proppatch(shared1, proppatch, check=404, login="user:userpw")

        self.delete(shared1 + "itemB.ics", check=404, login="user:userpw")
        self.request("MOVE", shared1 + "itemB.ics", check=404, login="user:userpw",
                     HTTP_DESTINATION=dest + shared2 + "itemB.ics")
        # missing destination parent collection: 409 Conflict, as for PUT
        self.request("MOVE", shared2 + "itemA.ics", check=409, login="user:userpw",
                     HTTP_DESTINATION=dest + shared1 + "itemA.ics")

        logging.info("\n*** the failed requests did not recreate the collection")
        assert not os.path.exists(dir1)

        logging.info("\n*** the second share keeps working")
        self.get(shared2 + "itemA.ics", check=200, login="user:userpw")
        self.put(shared2 + "itemC.ics", event3, check=201, login="user:userpw")
