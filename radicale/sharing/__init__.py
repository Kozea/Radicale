# This file is part of Radicale Server - Calendar Server
# Copyright © 2026-2027 Peter Bieringer <pb@bieringer.de>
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

import base64
import contextlib
import errno
import io
import json
import logging
import os
import re
import shutil
import socket
import uuid
from csv import DictWriter
from datetime import datetime
from http import client
from tempfile import TemporaryDirectory
from typing import IO, Any, Iterator, Optional, Sequence, Union

from radicale import (config, group, httputils, item, pathutils, rights,
                      storage, types, utils)
from radicale.log import logger

INTERNAL_TYPES: Sequence[str] = ("csv", "files", "none")

DB_FIELDS_V1: Sequence[str] = ('ShareType', 'PathOrToken', 'PathMapped', 'Conversion', 'Owner', 'User', 'Permissions', 'EnabledByOwner', 'EnabledByUser', 'HiddenByOwner', 'HiddenByUser', 'TimestampCreated', 'TimestampUpdated', 'Properties', 'Actions')
# ShareType:        <token|map>
# PathOrToken:      <path|token> [PrimaryKey]
# PathMapped:       <path>
# Owner:            <owner> (creator of database entry)
# User:             <user> (user of database entry)
# Permissions:      <radicale permission string>
# EnabledByOwner:   True|False (share status "invite/grant")
# EnabledByUser:    True|False (share status "accept") - check skipped of Owner==User
# HiddenByOwner:    True|False (share exposure controlled by owner)
# HiddenByUser:     True|False (share exposure controlled by user) - check skipped if Owner==User
# TimestampCreated: <unixtime> (when created)
# TimestampUpdated: <unixtime> (last update)
# Properties:       Overlay of collection properties in JSON
# Conversion:       none|bday
#                     bday: check VADDRESSBOOK VCARD(vcf) entries for BDAY and convert to VCALENDAR reoccuring VEVENT(ics)
# Actions:          Actions structure in JSON
#                     config.view = "freebusy" serves free/busy on token GET/HEAD
#                     config.format = "vevent" (default) or "vfreebusy"
#                       (one VEVENT per busy period when the request omits format)
#                     (future reserved for e.g. "filter", "filter_pre", "filter_post" or anything else, implemented on request)

DB_TYPES_V1: dict[str, type] = {
        "ShareType": str,
        "PathOrToken": str,
        "PathMapped": str,
        "Owner": str,
        "User": str,
        "Permissions": str,
        "EnabledByOwner": bool,
        "HiddenByOwner": bool,
        "EnabledByUser": bool,
        "HiddenByUser": bool,
        "TimestampCreated": int,
        "TimestampUpdated": int,
        "Properties": dict,
        "Conversion": str,
        "Actions": dict,
}

DB_FIELDS_V1_USER_PERMITTED: Sequence[str] = ('EnabledByUser', 'HiddenByUser', 'Properties')

SHARE_TYPES: Sequence[str] = ('token', 'map', 'all')
# token: share by secret token (does not require authentication)
# map  : share by mapping collection of one user to another as virtual
# all  : only supported for "list" and "info"

SHARE_TYPES_V1: Sequence[str] = ('token', 'map')

API_HOOKS_V1: Sequence[str] = ('list', 'create', 'delete', 'update', 'hide', 'unhide', 'enable', 'disable', 'info')
# list  : list sharings (optional filtered)
# create : create share by token or map
# delete : delete share
# update : update share
# hide   : hide share (by user or owner)
# unhide : unhide share (by user or owner)
# enable : hide share (by user or owner)
# disable: unhide share (by user or owner)
# info   : display support status and permissions

API_SHARE_TOGGLES_V1: Sequence[str] = ('hide', 'unhide', 'enable', 'disable')

API_TYPES_V1: dict[str, type] = {
        "ApiVersion": int,
        "Status": str,
        "Lines": int,
        "FeatureEnabledCollectionByMap": bool,
        "FeatureEnabledCollectionByToken": bool,
        "FeatureEnabledCollectionByBday": bool,
        "PermittedCreateCollectionByMap": bool,
        "PermittedCreateCollectionByMapOnlySelf": bool,
        "PermittedCreateCollectionByToken": bool,
        "PermittedCreateCollectionByBday": bool,
        "ShareType": str,
        "PathOrToken": str,
        "PathMapped": str,
        "Owner": str,
        "User": str,
        "Permissions": str,
        "Enabled": bool,
        "Hidden": bool,
        "Properties": dict,
        "Conversion": str,
        "Actions": dict,
        "SupportedConversions": list,
        "PermittedPropertiesOverlay": bool,
        "SupportedPropertiesOverlay": list,
        "SupportedActions": dict,
}


TOKEN_PATTERN_V1: str = "v1/[a-zA-Z0-9_\\-]{44}"

OVERLAY_PROPERTIES_WHITELIST_VCF: Sequence[str] = ("D:displayname", "CR:addressbook-description", "INF:addressbook-color")
OVERLAY_PROPERTIES_WHITELIST_ICS: Sequence[str] = ("D:displayname", "C:calendar-description", "ICAL:calendar-color", "ICAL:calendar-order")
OVERLAY_PROPERTIES_WHITELIST: dict[str, Sequence] = {
        "vcf": OVERLAY_PROPERTIES_WHITELIST_VCF,
        "ics": OVERLAY_PROPERTIES_WHITELIST_ICS}

SHARING_BDAY_AGE_MAX_LIMIT: int = 199  # maximum age to prevent unexpected DoS by config
SHARING_BDAY_AGE_MAX_DEFAULT: int = 99
SHARING_BDAY_SUMMARY_TEMPLATE_DEFAULT: str = "[{n:f} {n:g}|{fn}|{nickname}] ({year}) (BDAY)"
SHARING_BDAY_DESCRIPTION_TEMPLATE_DEFAULT: str = "BDAY={year}-{month}-{day}"
SHARING_BDAY_CATEGORIES_DEFAULT: str = 'Birthday'
SHARING_ACTIONS_DELETE_VALUE: str = '#DEL#'

SHARING_SEPARATOR_REALM: str = '@'
SHARING_SEPARATOR_GROUP: str = ':'


def check_bday_max_age(data: Any) -> int:
    value = int(data)
    if value < 0:
        raise ValueError("value is negative: %d" % value)
    if value > SHARING_BDAY_AGE_MAX_LIMIT:
        raise ValueError("value exceeds maximum (%d): %d" % (SHARING_BDAY_AGE_MAX_LIMIT, value))
    return value


def check_template(data: Any) -> str:
    placeholder_mapping: dict = {}
    for placeholder in item.VCF_TO_ICS_SUPPORTED_PLACEHOLDERS:
        placeholder_mapping["{" + placeholder + "}"] = '!' + placeholder + '!'

    result = item.replace_placeholders(data, placeholder_mapping)
    if logger.isEnabledFor(logging.DEBUG):
        logger.trace("replace placeholders result: %r -> %r", data, result)
    pattern = re.compile('.*{.*}.*')
    if pattern.search(result):
        raise ValueError("template contains unsupported placeholder {..}: %r" % result)
    return data


def check_template_not_empty(data: Any) -> str:
    result = check_template(data)
    if result == "":
        raise ValueError("template not allowed to be empty")
    return data


def permission_check(required: str, permitted) -> bool:
    for permission in required:
        if permission not in "RWrw":
            # skip
            continue
        if (permission not in permitted):
            return False
    return True


FREEBUSY_VIEW_FORMATS: Sequence[str] = ("vfreebusy", "vevent")


def check_freebusy_view(data: Any) -> str:
    if not isinstance(data, str) or data != "freebusy":
        raise ValueError("unsupported view: %r" % data)
    return data


def check_freebusy_format(data: Any) -> str:
    if not isinstance(data, str) or data not in FREEBUSY_VIEW_FORMATS:
        raise ValueError("unsupported free-busy format: %r" % data)
    return data


def check_template_alarm_trigger(data: Any) -> str:
    if data is not None and data != '':
        for entry in data.split('$'):
            try:
                (trigger, alarm_description) = entry.split(';')
            except ValueError:
                raise ValueError("alarm trigger template misses <trigger>;<alarm description>")

            if trigger is not None and trigger != '':
                td = item.trigger_to_timedelta(trigger)
                if td is None:
                    raise ValueError("alarm trigger template contains unsupported trigger: %r" % trigger)
            else:
                raise ValueError("alarm trigger template misses trigger")

            if alarm_description is not None and alarm_description != '':
                try:
                    check_template_not_empty(alarm_description)
                except Exception as e:
                    raise e
            else:
                raise ValueError("alarm trigger template misses description")
    return data


# dict for validation of API request: create/update
ACTIONS_WHITELIST: dict = {
        'config': {
            'conversion_bday_summary_template': check_template_not_empty,
            'conversion_bday_description_template': check_template,
            'conversion_bday_alarm_trigger_template': check_template_alarm_trigger,
            'conversion_bday_categories': str,
            'conversion_bday_age_max': check_bday_max_age,
            'view': check_freebusy_view,
            'format': check_freebusy_format,
            },
        }

# dict for displaying API request: info
ACTIONS_WHITELIST_INFO: dict = {
        'config': {
            'conversion_bday_summary_template': "str",
            'conversion_bday_description_template': "str",
            'conversion_bday_alarm_trigger_template': "str",
            'conversion_bday_categories': "str",
            'conversion_bday_age_max': "int",
            'view': "str",
            'format': "str",
            },
        }

CONVERSIONS_WHITELIST: Sequence[str] = ("bday", "none")


def load(configuration: "config.Configuration") -> "BaseSharing":
    """Load the sharing database module chosen in configuration."""
    return utils.load_plugin(INTERNAL_TYPES, "sharing", "Sharing", BaseSharing, configuration)


class BaseSharing:

    _storage: storage.BaseStorage
    _rights: rights.BaseRights
    _enabled: bool = False
    _encoding: str
    default_permissions_create_token: str
    default_permissions_create_map: str
    sharing_db_type: str

    def __init__(self, configuration: "config.Configuration") -> None:
        """Initialize Sharing.

        ``configuration`` see ``radicale.config`` module.
        The ``configuration`` must not change during the lifetime of
        this object, it is kept as an internal reference.

        """
        self.configuration = configuration
        self._rights = rights.load(configuration)
        self._storage = storage.load(configuration)
        self._group = group.load(configuration)
        self._encoding = configuration.get("encoding", "stock")
        self._validate_user_value = configuration.get("server", "validate_user_value")
        self._validate_path_value = configuration.get("server", "validate_path_value")
        # Sharing
        self.sharing_collection_by_map = configuration.get("sharing", "collection_by_map")
        self.sharing_collection_by_token = configuration.get("sharing", "collection_by_token")
        self.permit_create_token = configuration.get("sharing", "permit_create_token")
        self.permit_create_map = configuration.get("sharing", "permit_create_map")
        self.permit_create_map_for_group: bool = configuration.get("sharing", "permit_create_map_for_group")
        self.default_permissions_create_token = configuration.get("sharing", "default_permissions_create_token")
        self.default_permissions_create_map = configuration.get("sharing", "default_permissions_create_map")
        self.permit_properties_overlay = configuration.get("sharing", "permit_properties_overlay")
        self.enforce_properties_overlay = configuration.get("sharing", "enforce_properties_overlay")
        self.conversion_bday_summary_template = configuration.get("sharing", "conversion_bday_summary_template")
        self.conversion_bday_description_template = configuration.get("sharing", "conversion_bday_description_template")
        self.conversion_bday_alarm_trigger_template = configuration.get("sharing", "conversion_bday_alarm_trigger_template")
        self.conversion_bday_categories = configuration.get("sharing", "conversion_bday_categories")
        self.conversion_bday_age_max = configuration.get("sharing", "conversion_bday_age_max")

        logger.info("sharing.collection_by_map  : %s", self.sharing_collection_by_map)
        logger.info("sharing.collection_by_token: %s", self.sharing_collection_by_token)
        logger.info("sharing.permit_create_token: %s", self.permit_create_token)
        logger.info("sharing.permit_create_map  : %s", self.permit_create_map)
        logger.info("sharing.default_permissions_create_token: %r", self.default_permissions_create_token)
        logger.info("sharing.default_permissions_create_map  : %r", self.default_permissions_create_map)
        logger.info("sharing.permit_properties_overlay: %s", self.permit_properties_overlay)
        logger.info("sharing.enforce_properties_overlay: %s", self.enforce_properties_overlay)
        logger.info("sharing.conversion_bday_summary_template: %r", self.conversion_bday_summary_template)
        logger.info("sharing.conversion_bday_description_template: %r", self.conversion_bday_description_template)
        logger.info("sharing.conversion_bday_alarm_trigger_template: %r", self.conversion_bday_alarm_trigger_template)
        logger.info("sharing.conversion_bday_categories: %r", self.conversion_bday_categories)
        logger.info("sharing.conversion_bday_age_max: %s", self.conversion_bday_age_max)

        # database tasks
        self.sharing_db_type = configuration.get("sharing", "type")
        logger.info("sharing.database_type: %s", self.sharing_db_type)

        if ((self.sharing_collection_by_map is False) and (self.sharing_collection_by_token is False)):
            logger.info("sharing disabled as no feature is enabled")
            self._enabled = False
            return
        else:
            self._enabled = True

        if not self._init_db():
            return

    def _init_db(self) -> bool:
        """Initialize Sharing Database
        """
        try:
            if self.database_init() is False:
                logger.warning("sharing disabled as no database is active")
                self._enabled = False
                return False
        except Exception as e:
            logger.error("sharing database cannot be initialized: %r", e)
            exit(1)
        database_info = self.database_get_info()
        if database_info:
            logger.info("sharing database info: %r", database_info)
        else:
            logger.info("sharing database info: (not provided)")
        return True

    # *** overloadable database functions ***
    def database_init(self) -> bool:
        """ initialize db """
        return False

    def database_get_info(self) -> Union[dict, None]:
        """ retrieve db information """
        return None

    def database_verify(self) -> bool:
        """ verify db information """
        return False

    def database_list_sharing(self,
                              OwnerOrUser: Union[str, None] = None,
                              ShareType: Union[str, None] = None,
                              PathOrToken: Union[str, None] = None,
                              PathMapped: Union[str, None] = None,
                              User: Union[str, None] = None,
                              EnabledByOwner: Union[bool, None] = None,
                              EnabledByUser: Union[bool, None] = None,
                              HiddenByOwner: Union[bool, None] = None,
                              HiddenByUser: Union[bool, None] = None,
                              Conversion: Union[str, None] = None,
                              ) -> list[dict]:
        """ retrieve sharing """
        return []

    def database_get_sharing(self,
                             ShareType: str,
                             PathOrToken: str,
                             OnlyEnabled: bool = True,
                             User: Union[str, None] = None) -> Union[dict, None]:
        """ retrieve sharing target and attributes by map """
        return {"status": "not-implemented"}

    def database_create_sharing(self,
                                ShareType: str,
                                PathOrToken: str, PathMapped: str,
                                Conversion: str,
                                Owner: str, User: str,
                                Permissions: str = "r",
                                EnabledByOwner: bool = False, EnabledByUser: bool = False,
                                HiddenByOwner:  bool = True, HiddenByUser:  bool = True,
                                Timestamp: int = 0,
                                Properties: Union[dict, None] = None,
                                Actions: Union[dict, None] = None,
                                ) -> dict:
        """ create sharing """
        return {"status": "not-implemented"}

    def database_update_sharing(self,
                                ShareType: str,
                                PathOrToken: str,
                                OwnerOrUser: Union[str, None] = None,
                                User: Union[str, None] = None,
                                PathMapped: Union[str, None] = None,
                                Permissions: Union[str, None] = None,
                                EnabledByOwner: Union[bool, None] = None,
                                EnabledByUser:  Union[bool, None] = None,
                                HiddenByOwner:  Union[bool, None] = None,
                                HiddenByUser:   Union[bool, None] = None,
                                Timestamp: int = 0,
                                Properties: Union[dict, None] = None,
                                Conversion: Union[str, None] = None,
                                Actions: Union[dict, None] = None,
                                ) -> dict:
        """ update sharing """
        return {"status": "not-implemented"}

    def database_delete_sharing(self,
                                ShareType: str,
                                PathOrToken: str,
                                User: str) -> dict:
        """ delete sharing """
        return {"status": "not-implemented"}

    @contextlib.contextmanager
    def _atomic_write(self, path: str, mode: str = "w",
                      newline: Optional[str] = None) -> Iterator[IO[Any]]:
        """Write a database file so that a crash leaves the old or the new one."""
        # keep a symlink and replace the file it points to
        path = os.path.realpath(path)
        exists = os.path.exists(path)
        if exists and not os.access(path, os.W_OK):
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), path)
        parent_dir, name = os.path.split(path)
        # Do not use mkstemp because it creates with permissions 0o600
        with TemporaryDirectory(
                prefix=".Radicale.tmp-", dir=parent_dir) as tmp_dir:
            tmp_path = os.path.join(tmp_dir, name)
            with open(tmp_path, mode, newline=newline,
                      encoding=None if "b" in mode else self._encoding) as tmp:
                if exists:
                    # not possible on e.g. VFAT or NTFS, where files have no
                    # permissions of their own
                    with contextlib.suppress(OSError):
                        shutil.copymode(path, tmp_path)
                yield tmp
                tmp.flush()
                if self.configuration.get("storage", "filesystem_fsync"):
                    pathutils.fsync(tmp.fileno())
            os.replace(tmp_path, path)

    # *** functions called by cli ***
    def verify(self) -> bool:
        """ verify database """
        logger.info("sharing database verification begin")

        if not self._init_db():
            return False

        logger.info("sharing database verification call: %s", self.sharing_db_type)
        result = self.database_verify()
        if result is not True:
            logger.error("sharing database verification call -> PROBLEM: %s", self.sharing_db_type)
            return False
        else:
            pass
        logger.info("sharing database verification call -> OK: %s", self.sharing_db_type)
        # check all entries
        logger.info("sharing database verification content start")
        with self._storage.acquire_lock("r"):
            for entry in self.database_list_sharing():
                logger.debug("analyze: %r", entry)

                # check type
                for fieldname in entry:
                    if fieldname not in DB_TYPES_V1:
                        logger.error("sharing database row error, unsupported fieldname found: %r", fieldname)
                        return False
                    if type(entry[fieldname]) is not DB_TYPES_V1[fieldname]:
                        logger.error("sharing database entry type error fieldname=%r is %r should %r entry=%r", fieldname, type(fieldname), DB_TYPES_V1[fieldname], entry)
                        return False

                if entry['ShareType'] not in SHARE_TYPES_V1:
                    logger.error("ShareType not supported: %r", entry['ShareType'])
                    return False
                elif not entry['PathMapped'].endswith("/"):
                    logger.error("PathMapped not ending with '/': %r", entry['PathMapped'])
                    return False
                elif entry['ShareType'] == "map":
                    if not entry['PathOrToken'].endswith("/"):
                        logger.error("PathOrToken not ending with '/': %r", entry['PathOrToken'])
                        return False
                else:
                    pass

                # permissions
                try:
                    # test
                    config.rights_permission(entry['Permissions'])
                except ValueError:
                    logger.error("Permissions contain invalid entry: %r", entry['Permissions'])
                    return False

                # check PathMapped exists
                with self._storage.acquire_lock("r", path=entry['PathMapped']):
                    item = next(iter(self._storage.discover(entry['PathMapped'])), None)
                    if not item:
                        logger.error("PathMapped is not existing: %r", entry['PathMapped'])
                        return False
                    else:
                        logger.debug("PathMapped exists(ok): %r", entry['PathMapped'])

        logger.info("sharing database verification content successful")
        return True

    # *** sharing functions called by request methods ***
    # list sharings
    def sharing_collection_list(self,
                                User: Union[str, None] = None,
                                Enabled: Union[bool, None] = None,
                                Hidden: Union[bool, None] = None,
                                Conversion: Union[str, None] = None,
                                user_groups: set = set([])
                                ) -> list[dict]:
        """ returning dict with shared collections by filter(User/Enabled/Hidden) or None if not found"""
        sharing_collection_list = []

        if not self.sharing_collection_by_map:
            if logger.isEnabledFor(logging.DEBUG):
                logger.trace("sharing/map: not active")
        else:
            user_lookup = User
            if User and user_groups is not None and len(user_groups) > 0:
                user_lookup = User + SHARING_SEPARATOR_GROUP + ",".join(user_groups)

            # retrieve collections depending on filter
            sharing_collection_list += self.database_list_sharing(
                ShareType="map",
                OwnerOrUser=user_lookup,
                User=user_lookup,
                EnabledByOwner=Enabled,
                EnabledByUser=Enabled,
                HiddenByOwner=Hidden,
                HiddenByUser=Hidden,
                Conversion=Conversion,
                )

        return sharing_collection_list

    # resolves a path to a share
    def sharing_collection_resolver(self, path: str, user: str, user_groups: set) -> Union[dict, None]:
        """ returning dict with PathMapped, Owner, Permissions or None if not found"""
        if logger.isEnabledFor(logging.DEBUG):
            logger.trace("sharing/resolver: lookup path=%r user=%r", path, user)
        share = None

        if path == "/":
            # not supported
            return None

        if self.sharing_collection_by_token:
            share = self.sharing_collection_by_token_resolver(path)
            if share is not None and 'error' in share:
                return None
        else:
            if logger.isEnabledFor(logging.DEBUG):
                logger.trace("sharing/token: not active")

        if self.sharing_collection_by_map:
            if share is None:
                share = self.sharing_collection_by_map_resolver(path, user, user_groups)
                if share is not None:
                    if 'error' in share:
                        return None
                    # do not overwrite existing path by resolved share
                    with self._storage.acquire_lock("r", user, path=path):
                        item = next(iter(self._storage.discover(path)), None)
                    if item is not None:
                        logger.notice("sharing/resolver: lookup path=%r user=%r already exists (skip)", path, user)
                        return None

        else:
            if logger.isEnabledFor(logging.DEBUG):
                logger.trace("sharing/map: not active")

        if share is not None:
            if share['Conversion'] == "bday":
                # autogenerate Actions if not existing
                if share['Actions'] is None or 'config' not in share['Actions']:
                    share['Actions'] = {
                            'config_default': {
                                'conversion_bday_summary_template': self.conversion_bday_summary_template,
                                'conversion_bday_description_template': self.conversion_bday_description_template,
                                'conversion_bday_alarm_trigger_template': self.conversion_bday_alarm_trigger_template,
                                'conversion_bday_categories': self.conversion_bday_categories,
                                'conversion_bday_age_max': self.conversion_bday_age_max,
                                },
                             }
                else:
                    if 'config' in share['Actions']:
                        if 'conversion_bday_summary_template' in share['Actions']['config']:
                            # nothing to do
                            pass
                        else:
                            if 'config_default' not in share['Actions']:
                                share['Actions'].update({'config_default': {}})
                            share['Actions']['config_default'].update(
                                {'conversion_bday_summary_template': self.conversion_bday_summary_template}
                                )

                        if 'conversion_bday_description_template' in share['Actions']['config']:
                            # nothing to do
                            pass
                        else:
                            if 'config_default' not in share['Actions']:
                                share['Actions'].update({'config_default': {}})
                            share['Actions']['config_default'].update(
                                {'conversion_bday_description_template': self.conversion_bday_description_template}
                                )

                        if 'conversion_bday_alarm_trigger_template' in share['Actions']['config']:
                            # nothing to do
                            pass
                        else:
                            if 'config_default' not in share['Actions']:
                                share['Actions'].update({'config_default': {}})
                            share['Actions']['config_default'].update(
                                {'conversion_bday_alarm_trigger_template': self.conversion_bday_alarm_trigger_template}
                                )

                        if 'conversion_bday_categories' in share['Actions']['config']:
                            # nothing to do
                            pass
                        else:
                            if 'config_default' not in share['Actions']:
                                share['Actions'].update({'config_default': {}})
                            share['Actions']['config_default'].update(
                                {'conversion_bday_categories': self.conversion_bday_categories}
                                )

                        if 'conversion_bday_age_max' in share['Actions']['config']:
                            # nothing to do
                            pass
                        else:
                            if 'config_default' not in share['Actions']:
                                share['Actions'].update({'config_default': {}})
                            share['Actions']['config_default'].update(
                                {'conversion_bday_age_max': self.conversion_bday_age_max}
                                )

                logger.debug("sharing/%s: resolved path %r->%r, user %r->%r, Permissions=%r Conversion=%r Actions=%r", share['ShareType'], share['PathOrToken'], share['PathMapped'], user, share['Owner'], share['Permissions'], share['Conversion'], share['Actions'])

        return share

    # adjust a share
    def sharing_collection_update(self, ShareType: str, PathOrToken: str, OwnerOrUser: str, Properties: dict) -> None:
        logger.info("sharing/collection/update: ShareType=%r PathOrToken=%r OwnerOrUser=%r Properties=%r", ShareType, PathOrToken, OwnerOrUser, Properties)
        # Filter properies for permitted ones
        properties_filtered: dict = {}
        for prop in Properties:
            if prop in OVERLAY_PROPERTIES_WHITELIST_ICS or prop in OVERLAY_PROPERTIES_WHITELIST_VCF:
                properties_filtered[prop] = Properties[prop]
            else:
                if logger.isEnabledFor(logging.DEBUG):
                    logger.trace("sharing/collection_update: silent discard unsupported property: %r", prop)

        self.database_update_sharing(ShareType=ShareType,
                                     PathOrToken=PathOrToken,
                                     OwnerOrUser=OwnerOrUser,
                                     Properties=properties_filtered)

    # *** internal sharing functions ***
    # resolves a token "path" to a share
    #   dict: share
    #   None: not supported
    #   False: supported but not found
    def sharing_collection_by_token_resolver(self, path) -> Union[dict, None]:
        """ returning dict with PathMapped, Owner, Permissions or None if invalid"""
        if self.sharing_collection_by_token:
            if logger.isEnabledFor(logging.DEBUG):
                logger.trace("sharing/token/resolver: check path: %r", path)
            if path.startswith("/.token/"):
                pattern = re.compile('^(/\\.token/' + TOKEN_PATTERN_V1 + '/)')
                match = pattern.match(path)
                if not match:
                    logger.notice("sharing/token/resolver: unsupported token: %r", path)
                    return {'error': 'token-not-supported'}
                else:
                    # TODO add token validity checks
                    if logger.isEnabledFor(logging.DEBUG):
                        logger.trace("sharing/token/resolver: supported token: %r", path)
                    result = self.database_get_sharing(
                            ShareType="token",
                            OnlyEnabled=False,
                            PathOrToken=match[1])

                    if result is None:
                        if logger.isEnabledFor(logging.DEBUG):
                            logger.trace("sharing/token/resolver: supported token not found: %r", path)
                        return {'error': 'token-not-found'}

                    if result['EnabledByOwner'] is not True:
                        logger.info("sharing/%s: resolved path %r->%r, User=%r not enabled by owner", "token", path, result['PathMapped'], result['Owner'])
                        return {'error': 'token-not-enabled'}

                    path_suffix = path.removeprefix(match[1])
                    if path_suffix:
                        result['PathMapped'] = result['PathMapped'] + path_suffix

                    logger.info("sharing/%s: resolved %r->%r, User=%r, Permissions=%r Conversion=%r", "token", path, result['PathMapped'], result['Owner'], result['Permissions'], result['Conversion'])
                    return result
            else:
                if logger.isEnabledFor(logging.DEBUG):
                    logger.trace("sharing/token/resolver: no supported prefix found in path: %r", path)
                return None
        else:
            if logger.isEnabledFor(logging.DEBUG):
                logger.trace("sharing/token: not active")
            return None

    # resolves a map "path" to a share
    def sharing_collection_by_map_resolver(self, path: str, user: str, user_groups: set) -> Union[dict, None]:
        """ returning dict with PathMapped, Owner, Permissions or None if invalid"""
        if self.sharing_collection_by_map:
            if user_groups is not None and len(user_groups) > 0:
                user += SHARING_SEPARATOR_GROUP + ','.join(user_groups)
            if logger.isEnabledFor(logging.DEBUG):
                logger.trace("sharing/map/resolver: check path=%r user=%r", path, user)
            # check collection path
            result = self.database_get_sharing(
                ShareType="map",
                PathOrToken=path,
                OnlyEnabled=False,
                User=user)

            if not result:
                # assume item path, fallback to parent path
                parent_path = pathutils.parent_path(path)
                if logger.isEnabledFor(logging.DEBUG):
                    logger.trace("sharing/map/resolver: check parent path: %r", parent_path)
                result = self.database_get_sharing(
                        ShareType="map",
                        PathOrToken=parent_path,
                        OnlyEnabled=False,
                        User=user)
                if result:
                    if result['Conversion'] == "bday" and not path.endswith(".ics"):
                        return None
                    result['PathMapped'] = path.replace(parent_path, result['PathMapped'])
                    if logger.isEnabledFor(logging.DEBUG):
                        logger.trace("sharing/map/resolver: PathMapped=%r Permissions=%r by parent_path=%r", result['PathMapped'], result['Permissions'], parent_path)

            if not result and not path.endswith("/"):
                # assume collection path with missing trailing /
                path_with_trailing_slash = path + "/"
                if logger.isEnabledFor(logging.DEBUG):
                    logger.trace("sharing/map/resolver: check path having '/' appended: %r", path_with_trailing_slash)
                result = self.database_get_sharing(
                        ShareType="map",
                        PathOrToken=path_with_trailing_slash,
                        OnlyEnabled=False,
                        User=user)
                if result:
                    path = path_with_trailing_slash
                    if logger.isEnabledFor(logging.DEBUG):
                        logger.trace("sharing/map/resolver: PathMapped=%r Permissions=%r by path_with_trailing_slash=%r", result['PathMapped'], result['Permissions'], path_with_trailing_slash)

            if result:
                if result['EnabledByOwner'] is not True:
                    logger.info("sharing/%s: resolved path %r->%r, user %r->%r not enabled by owner", "map", path, result['PathMapped'], user, result['Owner'])
                    return {'error': 'map-not-enabled'}
                if result['EnabledByUser'] is not True:
                    logger.info("sharing/%s: resolved path %r->%r, user %r->%r not enabled by user", "map", path, result['PathMapped'], user, result['Owner'])
                    return {'error': 'map-not-enabled'}

                if result['Conversion'] == "bday" and result['PathMapped'].endswith(".ics"):
                    result['PathMapped'] = result['PathMapped'].removesuffix(".ics") + ".vcf"

                result['PathOrToken'] = path

                logger.info("sharing/%s: resolved path %r->%r, user %r->%r, Permissions=%r Conversion=%r", "map", result['PathOrToken'], result['PathMapped'], user, result['Owner'], result['Permissions'], result['Conversion'])
                return result

            if logger.isEnabledFor(logging.DEBUG):
                logger.trace("sharing/map/resolver: not found")
            return None
        else:
            if logger.isEnabledFor(logging.DEBUG):
                logger.trace("sharing/map: not active")
            return None

    def map_create_level(self, permissions: str) -> str:
        """Level of map-based sharing ("true", "self" or "false") for a collection with these rights permissions."""
        if "M" in permissions:
            return "true"
        if "S" in permissions:
            return "self"
        if "m" in permissions:
            return "false"
        return self.permit_create_map

    def _map_create_permitted(self, permissions: str, owner: str, User: str, PathOrToken: str) -> bool:
        """Whether owner may map a collection with these rights permissions to User at PathOrToken."""
        level = self.map_create_level(permissions)
        if level == "self":
            # to self only: share for the owner, in the owner's own folder
            return User == owner and PathOrToken.startswith("/" + owner + "/")
        return level == "true"

    # *** POST API ***
    def post(self, environ: types.WSGIEnviron, base_prefix: str, path: str, user: str, user_groups: set, request_info: dict) -> types.WSGIResponse:
        # Late import to avoid circular dependency in config
        from radicale.app import base as app_base
        from radicale.app.base import Access

        """POST request.

        ``base_prefix`` is sanitized and never ends with "/".

        ``path`` is sanitized and always starts with "/.sharing"

        ``user`` is empty for anonymous users.

        Request (JSON):
            action: (token|map)/list
                PathOrToken: <path|token> (optional for filter)

            action: (token|map)/create
                PathMapped: <path> (mandatory)
                Permissions: <Permissions> (default: r)

                token -> returns <token>

                map
                    PathOrToken: <path> (mandatory)
                    User: <target_user> (mandatory)
                    Conversion: None|bday (optional)

            action: (token|map)/update

            action: (token|map)/(delete|disable|enable|hide|unhide)
                PathOrToken: <path|token> (mandatory)

                token

                map
                    PathMapped: <path> (mandatory)
                    User: <target_user>

        Response: output format depending on ACCEPT header
            action: list
                by user-owned filtered sharing list in CSV/JSON/TEXT

            actions: (other)
                Status in JSON/TEXT (TEXT can be parsed by shell)

        """
        # initial log prefix
        api_info = "sharing/API/POST"

        if not self._enabled:
            # API is not enabled
            logger.warning("%s: API is not enabled", api_info)
            return httputils.NOT_FOUND

        if user == "":
            # anonymous users are not allowed
            return httputils.NOT_ALLOWED

        # supported API version check
        if not path.startswith("/.sharing/v1/"):
            logger.warning("%s: leading part of path not matching supported API version", api_info)
            return httputils.NOT_FOUND

        # split into ShareType and action
        ShareType_action = path.removeprefix("/.sharing/v1/")
        match = re.search('([a-z]+)/([a-z]+)$', ShareType_action)
        if not match:
            if logger.isEnabledFor(logging.DEBUG):
                logger.trace("sharing/API: ShareType/action not extractable: %r", ShareType_action)
            return httputils.NOT_FOUND
        else:
            ShareType = match.group(1)
            action = match.group(2)

        # append ShareType
        api_info = api_info + "/" + ShareType

        # check for valid ShareTypes
        if ShareType not in SHARE_TYPES:
            if logger.isEnabledFor(logging.DEBUG):
                logger.trace("sharing/API: ShareType not whitelisted: %r", ShareType)
            return httputils.NOT_FOUND

        # check for enabled ShareTypes
        if not self.sharing_collection_by_token and ShareType == "token":
            # API "token" is not enabled
            logger.warning("%s: not enabled by config (collection_by_token)", api_info)
            return httputils.NOT_FOUND

        if not self.sharing_collection_by_map and ShareType == "map":
            # API "map" is not enabled
            logger.warning("%s: not enabled by config (collection_by_map)", api_info)
            return httputils.NOT_FOUND

        # check for valid API hooks
        if action not in API_HOOKS_V1:
            if logger.isEnabledFor(logging.DEBUG):
                logger.trace("sharing/API: action not whitelisted: %r", action)
            return httputils.NOT_FOUND

        # append action
        api_info = api_info + "/" + action

        if logger.isEnabledFor(logging.DEBUG):
            logger.trace("sharing/API: called by authenticated user: %r", user)
        # read POST data
        try:
            request_body = httputils.read_request_body(self.configuration, environ, request_info)
        except RuntimeError as e:
            logger.warning("Bad POST request on %r (read_request_body): %s", path, e, exc_info=True)
            return httputils.bad_request("Failed read POST request body")
        except socket.timeout:
            logger.debug("Client timed out", exc_info=True)
            return httputils.REQUEST_TIMEOUT

        # parse body by content type, ignoring its parameters: a browser
        # lets another website send "text/plain; application/json" without
        # asking the server first, but not "application/json"
        content_type = environ.get("CONTENT_TYPE", "")
        media_type = content_type.split(";")[0].strip().lower()
        if media_type == 'application/json':
            input_format = "json"
            output_format = "json" # default
            try:
                request_data = json.loads(request_body)
            except json.JSONDecodeError:
                return httputils.bad_request("Invalid JSON")
            for key in ["Enabled", "Hidden"]:
                # convert JSON boolean
                if key in request_data:
                    if type(request_data[key]) is not bool:
                        logger.warning("%s: unsupported (non-boolean) %s: %s", api_info, key, request_data[key])
                        return httputils.bad_request("Invalid non-boolean value for " + key + ": " + request_data[key])
            if logger.isEnabledFor(logging.DEBUG):
                logger.trace("%s (json): %r", api_info, str(request_data))
        else:
            if logger.isEnabledFor(logging.DEBUG):
                logger.trace("%s: no supported content-type: %r", api_info, content_type)
            return httputils.bad_request("Content-type not supported")

        # check for requested output type
        accept = environ.get("HTTP_ACCEPT", "")
        if 'application/json' in accept:
            output_format = "json"
        elif 'text/csv' in accept:
            output_format = "csv"
        elif 'text/plain' in accept:
            output_format = "plain"
        else:
            # default from input type
            pass

        # json and plain are accepted for every action. csv is list-only.
        # Anything else cannot be selected: Accept and the content type
        # only assign those three formats.
        if output_format == "csv" and action != "list":
            return httputils.bad_request("CSV output format is only allowed for list action")

        # extend log prefix
        api_info = api_info + "(" + input_format + "->" + output_format + ")"

        # parameters default
        PathOrToken: Union[str, None] = None
        PathMapped:  Union[str, None] = None
        User:        Union[str, None] = None
        Permissions: Union[str, None] = None  # no permissions by default
        Enabled:     Union[bool, None] = None
        Hidden:      Union[bool, None] = None
        Properties:  Union[dict, None] = None
        Conversion:  Union[str, None] = None
        Actions:     Union[dict, None] = None  # reserved so far

        # parameters sanity check
        for key in request_data:
            if key == "Permissions":
                for permission in request_data[key]:
                    if permission not in rights.INTERNAL_PERMISSIONS:
                        return httputils.bad_request("Invalid value for Permissions")
                if "p" in request_data[key] and "P" in request_data[key]:
                    return httputils.bad_request("Invalid combination of Permissions (P+p)")
                if "e" in request_data[key] and "E" in request_data[key]:
                    return httputils.bad_request("Invalid combination of Permissions (E+e)")
            elif key == "PathOrToken":
                if not isinstance(request_data[key], str):
                    logger.warning("%s: invalid %r: %r", api_info, key, request_data[key])
                    return httputils.bad_request("Invalid value for PathOrToken")
                if ShareType == "token":
                    if not re.search('^/.token/' + TOKEN_PATTERN_V1 + '/$', request_data[key]):
                        logger.warning("%s: unsupported %s", api_info, key)
                        return httputils.bad_request("Invalid value for PathOrToken")
                else:
                    if not app_base._check_path_format(self._storage, request_data[key], self._validate_path_value):
                        logger.warning("%s: invalid %r: %r (not compliant to %r)", api_info, key, request_data[key], self._validate_path_value)
                        return httputils.bad_request("Invalid value for PathOrToken")
                    if not request_data[key].endswith("/"):
                        return httputils.bad_request("PathOrToken not ending with /")
                    elif not request_data[key].startswith("/"):
                        return httputils.bad_request("PathOrToken not starting with /")
            elif key == "PathMapped":
                if not app_base._check_path_format(self._storage, request_data[key], self._validate_path_value):
                    logger.warning("%s: invalid %r: %r (not compliant to %r)", api_info, key, request_data[key], self._validate_path_value)
                    return httputils.bad_request("Invalid value for PathMapped")
                elif not request_data[key].endswith("/"):
                    return httputils.bad_request("PathMapped not ending with /")
                elif not request_data[key].startswith("/"):
                    return httputils.bad_request("PathMapped not starting with /")
            elif key == "User":
                if not app_base._check_user_format(self._storage, request_data[key], self._validate_user_value, enforceUser=False, urldecode_username=False):
                    logger.warning("%s: invalid %r: %r (not compliant to %r)", api_info, key, request_data[key], self._validate_user_value)
                    return httputils.bad_request("Invalid value for User")

        # check for optional parameters
        if 'PathMapped' in request_data:
            # used by create or list(filter)
            if base_prefix:
                PathMapped = request_data['PathMapped'].removeprefix(base_prefix)
                logger.debug("%s: remove base_prefix PathMapped=%r->%r", api_info, request_data['PathMapped'], PathMapped)
            else:
                PathMapped = request_data['PathMapped']

        if 'PathOrToken' not in request_data:
            if action == 'info':
                # ignored
                pass
            elif action not in ['list', 'create']:
                logger.warning("%s: missing PathOrToken", api_info)
                return httputils.bad_request("Missing PathOrToken")
            else:
                # PathOrToken is optional
                pass
        else:
            if action == "create" and ShareType == "token":
                # not supported
                logger.warning("%s: PathOrToken found but not supported", api_info)
                return httputils.bad_request("PathOrToken not supported")
            PathOrToken = request_data['PathOrToken']

        if 'Permissions' in request_data:
            Permissions = request_data['Permissions']

        if 'Properties' in request_data and request_data['Properties'] is not None:
            if not isinstance(request_data['Properties'], dict):
                return httputils.bad_request("Invalid value for Properties")
            # verify against whitelist
            for entry in request_data['Properties']:
                if entry not in OVERLAY_PROPERTIES_WHITELIST_ICS and entry not in OVERLAY_PROPERTIES_WHITELIST_VCF:
                    return httputils.bad_request("Property not supported to overlay: %r" % entry)
            Properties = request_data['Properties']

        if 'Conversion' in request_data:
            Conversion = request_data['Conversion']
            # verify against whitelist
            if Conversion not in CONVERSIONS_WHITELIST:
                return httputils.bad_request("Conversion is not supported: %r" % Conversion)

        if 'Actions' in request_data and request_data['Actions'] is not None:
            if not isinstance(request_data['Actions'], dict):
                return httputils.bad_request("Invalid value for Actions")
            valid = True  # default
            hint = ""
            for level1 in request_data['Actions']:
                if level1 in ACTIONS_WHITELIST:
                    for level2 in request_data['Actions'][level1]:
                        if level2 in ACTIONS_WHITELIST[level1]:
                            if callable(ACTIONS_WHITELIST[level1][level2]) and request_data['Actions'][level1][level2] != SHARING_ACTIONS_DELETE_VALUE:
                                try:
                                    value = ACTIONS_WHITELIST[level1][level2](request_data['Actions'][level1][level2])  # noqa: F841 (assigned but never used)
                                except ValueError:
                                    hint = "'" + level1 + "': {'" + level2 + "'} is not supported"
                                    valid = False
                                    break
                            pass
                        else:
                            hint = "'" + level1 + "': {'" + level2 + "'} is not supported"
                            valid = False
                            break
                else:
                    hint = "'" + level1 + "' is not supported"
                    valid = False
                    break
            if not valid:
                return httputils.bad_request("Actions format not valid: " + hint)
            Actions = request_data['Actions']

        if 'Enabled' in request_data:
            Enabled = request_data['Enabled']
        else:
            Enabled = None

        if 'Hidden' in request_data:
            Hidden = request_data['Hidden']
        else:
            Hidden = None

        if 'User' in request_data:
            User = request_data['User']
        else:
            User = None

        property_whitelist: Union[str, None] = None
        answer: dict = {}
        result: dict = {}
        result_array: list[dict]
        answer['ApiVersion'] = 1
        Timestamp = int((datetime.now() - datetime(1970, 1, 1)).total_seconds())

        if not self.sharing_collection_by_map and not self.sharing_collection_by_token:
            if not action == 'info':
                # API is not enabled
                logger.warning("%s: API is not enabled", api_info)
                return httputils.NOT_FOUND

        user_lookup = user
        user_with_group_or_realm: bool = False
        if user:
            if user_groups is not None and len(user_groups) > 0:
                user_lookup = user + SHARING_SEPARATOR_GROUP + ",".join(user_groups)
                user_with_group_or_realm = True
            if SHARING_SEPARATOR_REALM in user_lookup:
                user_with_group_or_realm = True

        # action: list
        if action == "list":
            if logger.isEnabledFor(logging.DEBUG):
                logger.trace("%s: start", api_info)

            if PathOrToken is not None:
                if logger.isEnabledFor(logging.DEBUG):
                    logger.trace("%s: filter: %r", api_info, PathOrToken)

            if ShareType != "all":
                result_array = self.database_list_sharing(
                        ShareType=ShareType,
                        OwnerOrUser=user_lookup,
                        PathMapped=PathMapped,
                        PathOrToken=PathOrToken,
                        Conversion=Conversion,
                        )
            else:
                result_array = self.database_list_sharing(
                        OwnerOrUser=user_lookup,
                        PathMapped=PathMapped,
                        PathOrToken=PathOrToken,
                        Conversion=Conversion,
                        )

            answer['Lines'] = len(result_array)
            if len(result_array) == 0:
                answer['Status'] = "not-found"
            else:
                answer['Status'] = "success"
            answer['Content'] = result_array

            logger.info("%s: %s", api_info, answer['Status'])

        # action: create
        elif action == "create":
            if logger.isEnabledFor(logging.DEBUG):
                logger.trace("%s: start", api_info)

            if PathMapped is None:
                logger.warning("%s: missing PathMapped", api_info)
                return httputils.bad_request("Missing PathMapped")

            if Permissions is None:
                if ShareType == "token":
                    Permissions = self.default_permissions_create_token
                elif ShareType == "map":
                    Permissions = self.default_permissions_create_map
                else:
                    # default
                    Permissions = "r"
            else:
                Permissions = str(Permissions)
                if Conversion == "bday":
                    # bday is read-only and not supporting "Ee"
                    if rights.intersect(Permissions, "Eew"):
                        logger.warning("%s: PathMapped=%r Permissions=%r not supported for Conversion=%r", api_info, PathMapped, Permissions, Conversion)
                        return httputils.bad_request("Permissions are not supported for conversion: %r" % Permissions)

            # check access permissions against requested ones
            access = Access(self._rights, user, user_groups, PathMapped, None)
            if access is None:
                logger.warning("%s: access to PathMapped=%r not allowed for owner %r (no permissions found)", api_info, PathMapped, user)
                return httputils.NOT_ALLOWED
            elif not permission_check(Permissions, access.permissions):
                logger.warning("%s: access to PathMapped=%r having permission %r with requested Permission=%r not allowed for owner %r", api_info, PathMapped, access.permissions, Permissions, user)
                return httputils.NOT_ALLOWED

            if Conversion is None:
                Conversion = "none"

            # check whether collection exists
            property_whitelist = None
            with self._storage.acquire_lock("r", user, path=PathMapped):
                item = next(iter(self._storage.discover(PathMapped)), None)
                if not item:
                    logger.warning("%s: cannot find PathMapped=%r", api_info, PathMapped)
                    return httputils.NOT_FOUND
                if not isinstance(item, storage.BaseCollection):
                    logger.warning("%s: PathMapped=%r is not a collection", api_info, PathMapped)
                    return httputils.bad_request("PathMapped is not a collection")
                if item.tag == "VADDRESSBOOK":
                    property_whitelist = "vcf"
                elif item.tag == "VCALENDAR":
                    property_whitelist = "ics"
                if Conversion == "bday":
                    if item.tag != "VADDRESSBOOK":
                        logger.warning("%s: PathMapped=%r is not a VADDRESSBOOK collection (mandatory for Conversion=%r)", api_info, PathMapped, Conversion)
                        return httputils.bad_request("Conversion is not supported for collection type")
                    property_whitelist = "ics"

            # check properties against dedicated whitelist
            if Properties is not None and property_whitelist is not None:
                for entry in Properties:
                    if entry not in OVERLAY_PROPERTIES_WHITELIST[property_whitelist]:
                        return httputils.bad_request("Property not supported to overlay for %r: %r" % (property_whitelist, entry))

            if Enabled is None:
                Enabled = False # security by default

            if Hidden is None:
                Hidden = True # security by default

            # create token share with security-by-default for User
            EnabledByUser: bool = False
            HiddenByUser: bool = True

            if user == User:
                # create token share with same flags
                EnabledByUser = Enabled
                HiddenByUser = Hidden

            if ShareType == "token":
                if self.permit_create_token is False:
                    if "T" not in access.permissions:
                        logger.warning("%s: access to PathMapped=%r not allowed for owner %r (permit=False and missing permission 'T')", api_info, PathMapped, user)
                        return httputils.NOT_ALLOWED
                else:
                    if "t" in access.permissions:
                        logger.warning("%s: access to PathMapped=%r not allowed for owner %r (permit=True but explicit denied by permission 't')", api_info, PathMapped, user)
                        return httputils.NOT_ALLOWED

                if User is not None:
                    # user is optional on tokens, otherwise it's the owner itself
                    User = str(User)
                else:
                    User = user

                # v1: create uuid token with 2x 16 bytes + separator = 264 bit with base64 encoding resulting in 56 chars without '=' padding
                token = "/.token/v1/" + str(base64.urlsafe_b64encode(uuid.uuid4().bytes + b"\0" + uuid.uuid4().bytes), 'utf-8') + "/"

                if logger.isEnabledFor(logging.DEBUG):
                    logger.trace("%s: %r (Permissions=%r token=%r)", api_info, PathMapped, Permissions, token)

                result = self.database_create_sharing(
                        ShareType=ShareType,
                        PathOrToken=token,
                        PathMapped=PathMapped,
                        Owner=user,
                        User=User,
                        Permissions=Permissions,
                        EnabledByOwner=Enabled,
                        EnabledByUser=EnabledByUser,
                        HiddenByOwner=Hidden,
                        HiddenByUser=HiddenByUser,
                        Timestamp=Timestamp,
                        Properties=Properties,
                        Conversion=Conversion,
                        Actions=Actions,
                        )

                if logger.isEnabledFor(logging.DEBUG):
                    logger.trace("%s: result=%r", api_info, result)

            elif ShareType == "map":
                # check preconditions
                if PathOrToken is None:
                    return httputils.bad_request("Missing PathOrToken")
                else:
                    PathOrToken = str(PathOrToken)

                # retrieve existing share
                share = self.database_get_sharing(ShareType=ShareType, PathOrToken=PathOrToken, OnlyEnabled=False)
                if share is not None:
                    logger.warning("%s: share already exists PathOrToken=%r", api_info, PathOrToken)
                    return httputils.CONFLICT

                if User is None:
                    return httputils.bad_request("Missing User")
                else:
                    User = str(User)

                # lookup existing shares with requested PathMapped for same User and same Conversion
                shares = self.database_list_sharing(ShareType=ShareType, PathMapped=PathMapped, User=User, Conversion=Conversion)
                if len(shares) > 0:
                    logger.warning("%s: share already exists with PathMapped=%r User=%r Conversion=%r", api_info, PathMapped, User, Conversion)
                    return httputils.CONFLICT

                if not self._map_create_permitted(access.permissions, user, User, PathOrToken):
                    logger.warning("%s: access to PathMapped=%r not allowed for owner %r (level=%s permissions=%r User=%r)", api_info, PathMapped, user, self.map_create_level(access.permissions), access.permissions, User)
                    return httputils.NOT_ALLOWED

                if User.startswith(SHARING_SEPARATOR_GROUP) or User.startswith(SHARING_SEPARATOR_REALM):
                    if self.permit_create_map_for_group is False:
                        if "G" not in access.permissions:
                            logger.warning("%s: create share for group not allowed for owner %r (PathMapped=%r User=%r, permit=False and missing permission 'G')", api_info, user, PathOrToken, User)
                            return httputils.NOT_ALLOWED
                    else:
                        if "g" in access.permissions:
                            logger.warning("%s: create share for group not allowed for owner %r (PathMapped=%r User=%r, permit=True but explicit denied by permission 'g')", api_info, user, PathOrToken, User)
                            return httputils.NOT_ALLOWED
                    if PathOrToken.startswith("/{user}/"):
                        # placeholder exists
                        pass
                    else:
                        logger.warning("%s: PathOrToken=%r has to start with placeholder for 'user' using group User=%r", api_info, PathOrToken, User)
                        return httputils.NOT_ALLOWED
                else:
                    if PathOrToken.startswith("/{user}/"):
                        # placeholder exists
                        logger.warning("%s: PathOrToken=%r starts with placeholder for 'user' without group User=%r", api_info, PathOrToken, User)
                        return httputils.NOT_ALLOWED
                    access = Access(self._rights, User, user_groups, PathOrToken)
                    if not access.check("r"):
                        logger.warning("%s: access to PathOrToken=%r not allowed for User=%r", api_info, PathOrToken, User)
                        return httputils.NOT_ALLOWED

                # check whether share is already existing as real collection
                with self._storage.acquire_lock("r", User, path=PathOrToken):
                    item = next(iter(self._storage.discover(PathOrToken)), None)
                    if not item:
                        pass
                    else:
                        logger.warning("%s: PathOrToken=%r already exists as real collection for User=%r", api_info, PathOrToken, User)
                        return httputils.CONFLICT

                if User.startswith(SHARING_SEPARATOR_GROUP) or User.startswith(SHARING_SEPARATOR_REALM):
                    # enforce user toggles for groups
                    HiddenByUser = False
                    EnabledByUser = True
                    if rights.intersect(Permissions, "EP"):
                        logger.warning("%s: PathMapped=%r Permissions=%r not supported for share-by-group/realm", api_info, PathMapped, Permissions)
                        return httputils.bad_request("Permissions are not supported for conversion: %r" % Permissions)
                    Permissions = rights.add(Permissions, "epu")  # enforce permissions for group including flag

                if logger.isEnabledFor(logging.DEBUG):
                    logger.trace("%s: %r (Permissions=%r PathOrToken=%r Owner=%r User=%r)", api_info, PathMapped, Permissions, PathOrToken, user, User)

                result = self.database_create_sharing(
                        ShareType=ShareType,
                        PathOrToken=PathOrToken,
                        PathMapped=PathMapped,
                        Owner=user,
                        User=User,
                        Permissions=Permissions,
                        EnabledByOwner=Enabled,
                        EnabledByUser=EnabledByUser,
                        HiddenByOwner=Hidden,
                        HiddenByUser=HiddenByUser,
                        Timestamp=Timestamp,
                        Properties=Properties,
                        Conversion=Conversion,
                        Actions=Actions,
                        )

            else:
                logger.warning("%s: unsupported for ShareType=%r", api_info, ShareType)
                return httputils.bad_request("Invalid share type")
            if logger.isEnabledFor(logging.DEBUG):
                logger.trace("%s: result=%r", api_info, result)
            # result handling
            if result['status'] == "conflict":
                return httputils.CONFLICT
            elif result['status'] == "error":
                return httputils.INTERNAL_SERVER_ERROR
            elif result['status'] == "success":
                answer['Status'] = "success"
            else:
                logger.warning("%s: %r by user %r not successful", api_info, PathMapped, request_data['User'])
                return httputils.bad_request("Internal Error")

            if ShareType == "token":
                PathOrToken = token
                if base_prefix:
                    answer['PathOrToken'] = base_prefix + token
                else:
                    answer['PathOrToken'] = token

            logger.notice("%s success: PathMapped=%r Permissions=%r PathOrToken=%r", api_info, PathMapped, Permissions, PathOrToken)

        # action: update
        elif action == "update":
            if logger.isEnabledFor(logging.DEBUG):
                logger.trace("%s: start", api_info)

            if ShareType not in SHARE_TYPES_V1:
                logger.warning("%s: unsupported for ShareType=%r", api_info, ShareType)
                return httputils.bad_request("Invalid share type")

            if PathOrToken is None:
                return httputils.bad_request("Missing PathOrToken")

            PathOrToken = str(PathOrToken)

            # retrieve existing share
            share = self.database_get_sharing(ShareType=ShareType, PathOrToken=PathOrToken, OnlyEnabled=False)
            if share is None:
                if user_with_group_or_realm:
                    # retry with user (resolving share-by-group/realm)
                    if logger.isEnabledFor(logging.DEBUG):
                        logger.trace("%s: no share found, retry with user to resolve shared-by-group/realm", api_info)
                    share = self.database_get_sharing(ShareType=ShareType, PathOrToken=PathOrToken, User=user_lookup, OnlyEnabled=False)
                    if share is None:
                        return httputils.NOT_FOUND
                    else:
                        # update not supported on shared-by-group/realm
                        logger.warning("%s: %r by user %r not supported for shared-by-group/realm", api_info, PathOrToken, user_lookup)
                        return httputils.NOT_ALLOWED
                else:
                    return httputils.NOT_FOUND

            # check storage
            property_whitelist = None
            if share['PathMapped'] is None:
                return httputils.NOT_FOUND
            with self._storage.acquire_lock("r", user, path=share['PathMapped']):
                item = next(iter(self._storage.discover(share['PathMapped'])), None)
                if not item:
                    logger.warning("%s: cannot find PathMapped=%r", api_info, share['PathMapped'])
                    return httputils.NOT_FOUND
                if not isinstance(item, storage.BaseCollection):
                    logger.warning("%s: PathMapped=%r is not a collection", api_info, share['PathMapped'])
                    return httputils.bad_request("PathMapped is not a collection")
                if item.tag == "VADDRESSBOOK":
                    property_whitelist = "vcf"
                elif item.tag == "VCALENDAR":
                    property_whitelist = "ics"
                if share['Conversion'] == "bday":
                    property_whitelist = "ics"

            if 'Properties' in request_data:
                # check properties against dedicated whitelist
                if Properties is not None and property_whitelist is not None:
                    for entry in Properties:
                        if entry not in OVERLAY_PROPERTIES_WHITELIST[property_whitelist]:
                            return httputils.bad_request("Property not supported to overlay for %r: %r" % (property_whitelist, entry))
                if Properties is None:
                    # clear properties
                    Properties = {}
                elif Properties == {}:
                    # empty, nothing to do
                    pass
                elif share['Properties'] is not None:
                    # replace properties
                    for prop in share['Properties']:
                        if logger.isEnabledFor(logging.DEBUG):
                            logger.trace("%s: check for existing property %r", api_info, prop)
                        if prop not in Properties:
                            # overtake
                            if logger.isEnabledFor(logging.DEBUG):
                                logger.trace("%s: overtake property %r", api_info, prop)
                            Properties[prop] = share['Properties'][prop]
                        elif Properties[prop] == '':
                            # unset, do nothing
                            if logger.isEnabledFor(logging.DEBUG):
                                logger.trace("%s: clear property %r", api_info, prop)
                            del Properties[prop]

            if 'Actions' in request_data:
                if Actions is None:
                    # clear actions
                    Actions = {}
                elif Actions == {}:
                    # empty, nothing to do
                    pass
                elif share['Actions'] is not None:
                    # replace properties
                    for level1 in share['Actions']:
                        if level1 not in Actions:
                            Actions[level1] = {}  # initialize level1
                        for level2 in share['Actions'][level1]:
                            if logger.isEnabledFor(logging.DEBUG):
                                logger.trace("%s: check for existing Actions entry %r->%r", api_info, level1, level2)
                            if level2 not in Actions[level1]:
                                if logger.isEnabledFor(logging.DEBUG):
                                    logger.trace("%s: overtake Actions entry %r->%r", api_info, level1, level2)
                                Actions[level1][level2] = share['Actions'][level1][level2]
                            elif Actions[level1][level2] == SHARING_ACTIONS_DELETE_VALUE:
                                # unset, do nothing
                                if logger.isEnabledFor(logging.DEBUG):
                                    logger.trace("%s: delete Actions entry %r->%r", api_info, level1, level2)
                                del Actions[level1][level2]
                        if len(Actions[level1]) == 0:
                            if logger.isEnabledFor(logging.DEBUG):
                                logger.trace("%s: delete Actions entry %r", api_info, level1)
                            # unset level1
                            del Actions[level1]

            if Permissions is not None and share['Conversion'] is not None:
                Permissions = str(Permissions)
                if share['Conversion'] == "bday":
                    # bday is read-only and not supporting "Ee"
                    if rights.intersect(Permissions, "Eew"):
                        logger.warning("%s: PathMapped=%r Permissions=%r not supported for Conversion=%r", api_info, PathMapped, Permissions, Conversion)
                        return httputils.bad_request("Permissions are not supported for conversion: %r" % Permissions)

            if Conversion is not None and share['Conversion'] is not None:
                if Conversion != share['Conversion']:
                    logger.warning("%s: PathMapped=%r change of Conversion %r -> %r is not supported", api_info, PathMapped, share['Conversion'], Conversion)
                    return httputils.bad_request("Change of conversion is not supported")

            if (User is not None and (User.startswith(SHARING_SEPARATOR_GROUP) or User.startswith(SHARING_SEPARATOR_REALM))) or (share['User'].startswith(SHARING_SEPARATOR_GROUP) or share['User'].startswith(SHARING_SEPARATOR_REALM)):
                # enforce user permissions for groups
                if Permissions is not None:
                    if rights.intersect(Permissions, "EP"):
                        logger.warning("%s: PathMapped=%r Permissions=%r not supported for share-by-group/realm", api_info, PathMapped, Permissions)
                        return httputils.bad_request("Permissions are not supported for share-by-group/realm: %r" % Permissions)
                    Permissions = rights.add(Permissions, "epu")  # enforce permissions for group

            if user == share['Owner']:
                if PathMapped is not None and PathMapped != share['PathMapped']:
                    # changing the target collection is not permitted
                    logger.error("%s: change PathMapped=%r->%r PathOrToken=%r User=%r not permitted on 'update'", api_info, share['PathMapped'], PathMapped, share['PathOrToken'], User)
                    return httputils.NOT_ALLOWED

                # check access permissions against requested ones
                access = Access(self._rights, user, user_groups, share['PathMapped'], None)
                if access is None:
                    logger.warning("%s: access to PathMapped=%r not allowed for owner %r (no permissions found)", api_info, share['PathMapped'], user)
                    return httputils.NOT_ALLOWED
                elif (Permissions is not None) and (not permission_check(Permissions, access.permissions)):
                    logger.warning("%s: access to PathMapped=%r having permission %r with requested Permission=%r not allowed for owner %r", api_info, share['PathMapped'], access.permissions, Permissions, user)
                    return httputils.NOT_ALLOWED

                if ShareType == "map":
                    if User is not None and User != share['User']:
                        if share['PathOrToken'].startswith("/{user}/") and (User.startswith(SHARING_SEPARATOR_GROUP) or User.startswith(SHARING_SEPARATOR_REALM)):
                            # changing the group is permitted
                            logger.info("%s: change PathMapped=%r PathOrToken=%r User=%r->%r (group share) permitted on 'update'", api_info, share['PathMapped'], share['PathOrToken'], share['User'], User)
                        else:
                            # changing the user is not permitted
                            logger.error("%s: change PathMapped=%r PathOrToken=%r User=%r->%r not permitted on 'update'", api_info, share['PathMapped'], share['PathOrToken'], share['User'], User)
                            return httputils.NOT_ALLOWED

                if user == share['User']:
                    # self-owned share
                    result = self.database_update_sharing(
                           ShareType=ShareType,
                           PathMapped=PathMapped,
                           Permissions=Permissions,
                           EnabledByOwner=Enabled,
                           EnabledByUser=Enabled,
                           HiddenByOwner=Hidden,
                           HiddenByUser=Hidden,
                           PathOrToken=PathOrToken,
                           OwnerOrUser=user,
                           User=User,
                           Timestamp=Timestamp,
                           Properties=Properties,
                           Conversion=Conversion,
                           Actions=Actions,
                           )
                else:
                    result = self.database_update_sharing(
                           ShareType=ShareType,
                           PathMapped=PathMapped,
                           Permissions=Permissions,
                           EnabledByOwner=Enabled,
                           HiddenByOwner=Hidden,
                           PathOrToken=PathOrToken,
                           OwnerOrUser=user,
                           User=User,
                           Timestamp=Timestamp,
                           Properties=Properties,
                           Conversion=Conversion,
                           Actions=Actions,
                           )

            elif user == share['User']:
                # User is only allowed to update Properties
                if PathMapped is not None or Permissions is not None or User is not None:
                    logger.warning("%s: access to %r not allowed for user %r to adjust anything beside: %s", api_info, PathOrToken, user, " ".join(DB_FIELDS_V1_USER_PERMITTED))
                    return httputils.NOT_ALLOWED
                if 'Properties' in request_data:
                    if logger.isEnabledFor(logging.DEBUG):
                        logger.trace("sharing/API/update: permit_properties_overlay=%s Permissions=%r", self.permit_properties_overlay, share['Permissions'])
                    if self.permit_properties_overlay:
                        if share['Permissions'] is not None and "p" in str(share['Permissions']):
                            logger.warning("%s: %r properties overlay permitted by option, but denied by permission 'p'", api_info, PathOrToken)
                            return httputils.NOT_ALLOWED
                        else:
                            logger.info("%s: %r properties overlay permitted by option", api_info, PathOrToken)
                    else:
                        if share['Permissions'] is not None and "P" in str(share['Permissions']):
                            logger.info("%s: %r properties overlay denied by option, but granted by permission 'P'", api_info, PathOrToken)
                        else:
                            logger.warning("%s: %r properties overlay denied by option", api_info, PathOrToken)
                            return httputils.NOT_ALLOWED
                        return httputils.NOT_ALLOWED

                # limited update as user
                result = self.database_update_sharing(
                       ShareType=ShareType,
                       PathOrToken=str(PathOrToken),  # verification above that it is not None
                       EnabledByUser=Enabled,
                       HiddenByUser=Hidden,
                       Timestamp=Timestamp,
                       Properties=Properties)

            else:
                # neither owner nor user matches
                logger.warning("%s: sharing of %r not permitted for user %r", api_info, PathOrToken, user)
                return httputils.NOT_ALLOWED

            # result handling
            if result['status'] == "not-found":
                return httputils.NOT_FOUND
            elif result['status'] == "permission-denied":
                return httputils.NOT_ALLOWED
            elif result['status'] == "success":
                answer['Status'] = "success"
                pass
            else:
                logger.warning("%s: %r not successful", api_info, request_data['PathOrToken'])
                return httputils.bad_request("Internal Error")

            logger.notice("%s success: PathMapped=%r PathOrToken=%r", api_info, PathMapped, PathOrToken)

        # action: delete
        elif action == "delete":
            if logger.isEnabledFor(logging.DEBUG):
                logger.trace("%s: start", api_info)

            if ShareType not in SHARE_TYPES_V1:
                logger.warning("%s: unsupported for ShareType=%r", api_info, ShareType)
                return httputils.bad_request("Invalid share type")

            if PathOrToken is None:
                return httputils.bad_request("Missing PathOrToken")

            PathOrToken = str(PathOrToken)

            # check whether share exists
            share = self.database_get_sharing(ShareType=ShareType, PathOrToken=PathOrToken, OnlyEnabled=False)
            if share is None:
                return httputils.NOT_FOUND

            if user == share['Owner']:
                result = self.database_delete_sharing(
                       ShareType=ShareType,
                       PathOrToken=PathOrToken,
                       User=share['Owner']) # verification above that it is not None
            else:
                # only owner is permitted to delete a share
                logger.warning("%s: %r not permitted for user %r", api_info, PathOrToken, user)
                return httputils.NOT_ALLOWED

            # result handling
            if result['status'] == "not-found":
                return httputils.NOT_FOUND
            elif result['status'] == "permission-denied":
                return httputils.NOT_ALLOWED
            elif result['status'] == "success":
                answer['Status'] = "success"
                pass
            else:
                logger.warning("%s: %r by user %r not successful", api_info, request_data['PathOrToken'], request_data['User'])
                return httputils.bad_request("Internal Error")

            logger.notice("%s success: PathMapped=%r PathOrToken=%r", api_info, PathMapped, PathOrToken)

        # action: info
        elif action == "info":
            logger.info("%s: success", api_info)
            answer['Status'] = "success"
            if ShareType in ["all", "map"]:
                answer['FeatureEnabledCollectionByMap'] = self.sharing_collection_by_map
                answer['PermittedCreateCollectionByMap'] = self.permit_create_map == "true"
                answer['PermittedCreateCollectionByMapOnlySelf'] = self.permit_create_map == "self"
            if ShareType in ["all", "token"]:
                answer['FeatureEnabledCollectionByToken'] = self.sharing_collection_by_token
                answer['PermittedCreateCollectionByToken'] = self.permit_create_token
            answer['SupportedConversions'] = CONVERSIONS_WHITELIST
            answer['PermittedPropertiesOverlay'] = self.permit_properties_overlay
            answer['SupportedPropertiesOverlay'] = list(OVERLAY_PROPERTIES_WHITELIST_VCF) + list(OVERLAY_PROPERTIES_WHITELIST_ICS)
            answer['SupportedActions'] = ACTIONS_WHITELIST_INFO

        # action: TOGGLE
        elif action in API_SHARE_TOGGLES_V1:
            if logger.isEnabledFor(logging.DEBUG):
                logger.trace(api_info)

            if ShareType not in SHARE_TYPES_V1:
                logger.warning("%s: unsupported for ShareType=%r", api_info, ShareType)
                return httputils.bad_request("Invalid share type")

            if PathOrToken is None:
                return httputils.bad_request("Missing PathOrToken")

            PathOrToken = str(PathOrToken)

            share = self.database_get_sharing(ShareType=ShareType, PathOrToken=PathOrToken, OnlyEnabled=False)
            if share is None:
                if user_with_group_or_realm:
                    # retry with user (resolving share-by-group/realm)
                    if logger.isEnabledFor(logging.DEBUG):
                        logger.trace("%s: no share found, retry with user to resolve shared-by-group/realm", api_info)
                    share = self.database_get_sharing(ShareType=ShareType, PathOrToken=PathOrToken, User=user_lookup, OnlyEnabled=False)
                    if share is None:
                        return httputils.NOT_FOUND
                    else:
                        # update not supported on shared-by-group/realm
                        logger.warning("%s: %r by user %r not supported for shared-by-group/realm", api_info, PathOrToken, user_lookup)
                        return httputils.NOT_ALLOWED
                else:
                    return httputils.NOT_FOUND

            Enabled = None
            Hidden = None

            if action == "disable":
                Enabled = False
            elif action == "enable":
                Enabled = True
            elif action == "hide":
                Hidden = True
            elif action == "unhide":
                Hidden = False

            if user == share['Owner']:
                if user == share['User']:
                    # user is Owner and User
                    result = self.database_update_sharing(
                           ShareType=ShareType,
                           PathOrToken=PathOrToken,
                           EnabledByOwner=Enabled,
                           EnabledByUser=Enabled,
                           HiddenByOwner=Hidden,
                           HiddenByUser=Hidden,
                           Timestamp=Timestamp)
                else:
                    result = self.database_update_sharing(
                           ShareType=ShareType,
                           PathOrToken=PathOrToken,
                           EnabledByOwner=Enabled,
                           HiddenByOwner=Hidden,
                           Timestamp=Timestamp)

            elif user == share['User']:
                result = self.database_update_sharing(
                       ShareType=ShareType,
                       PathOrToken=str(PathOrToken),  # verification above that it is not None
                       EnabledByUser=Enabled,
                       HiddenByUser=Hidden,
                       Timestamp=Timestamp)

            else:
                # neither owner nor user matches
                logger.warning("%s: %r by user %r not permitted", api_info, PathOrToken, user)
                return httputils.NOT_ALLOWED

            if result:
                if result['status'] == "not-found":
                    return httputils.NOT_FOUND
                elif result['status'] == "permission-denied":
                    return httputils.NOT_ALLOWED
                elif result['status'] == "success":
                    answer['Status'] = "success"
                else:
                    logger.warning("%s: %r by user %s not successful", api_info, request_data['PathOrToken'], user)
                    return httputils.bad_request("Internal Error")
            else:
                logger.warning("%s: %r by user %s not successful", api_info, request_data['PathOrToken'], user)
                return httputils.bad_request("Internal Error")

            logger.notice("%s success: PathMapped=%r PathOrToken=%r", api_info, PathMapped, PathOrToken)

        else:
            # default
            logger.warning("%s: unsupported action=%r", api_info, action)
            return httputils.bad_request("Invalid action")

        # output handler
        if logger.isEnabledFor(logging.DEBUG):
            logger.trace("sharing/API/POST output format: %r", output_format)
        if logger.isEnabledFor(logging.DEBUG):
            logger.trace("sharing/API/POST answer: %r", answer)
        if output_format == "csv" or output_format == "plain":
            answer_array = []
            if output_format == "plain":
                for key in answer:
                    if key != 'Content':
                        if API_TYPES_V1[key] is bool or API_TYPES_V1[key] is int:
                            answer_array.append(key + '=' + str(answer[key]))
                        elif API_TYPES_V1[key] is list:
                            answer_array.append(key + '=(' + str(" ".join(answer[key])) + ')')
                        else:
                            answer_array.append(key + "='" + str(answer[key]) + "'")
            if 'Content' in answer and answer['Content'] is not None:
                csv = io.StringIO()
                writer = DictWriter(csv, fieldnames=DB_FIELDS_V1, delimiter=';')
                writer.writeheader()
                for entry in answer['Content']:
                    # TODO: Argument 1 to "writerow" of "DictWriter" has incompatible type "str"; expected "Mapping[str, Any]"  [arg-type]
                    writer.writerow(entry)  # type: ignore[arg-type]
                if output_format == "csv":
                    answer_array.append(csv.getvalue())
                else:
                    index = 0
                    for line in csv.getvalue().splitlines():
                        # create a shell array with content lines
                        if index == 0:
                            answer_array.append('Fields="' + line + '"')
                        else:
                            answer_array.append('Content[' + str(index - 1) + ']="' + line.replace('"', '\\"') + '"')
                        index += 1
            headers = {
                "Content-Type": "text/csv"
            }
            return client.OK, headers, "\n".join(answer_array), None
        elif output_format == "json":
            answer_raw = json.dumps(answer)
            headers = {
                "Content-Type": "text/json"
            }
            return client.OK, headers, answer_raw, None
        else:
            # should not be reached
            return httputils.bad_request("Invalid output format")

        return httputils.METHOD_NOT_ALLOWED
