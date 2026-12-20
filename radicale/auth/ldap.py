# This file is part of Radicale - CalDAV and CardDAV server
# Copyright © 2022-2024 Peter Varkoly
# Copyright © 2024-2026 Peter Bieringer <pb@bieringer.de>
# Copyright © 2024-2025 Peter Marschall <peter@adpm.de>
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
Authentication backend that checks credentials with a LDAP server.
 The following parameters are needed in the configuration:
   ldap_uri               URI to the LDAP server
   ldap_base              Base DN of the LDAP server
   ldap_reader_dn         DN of an LDAP user with read access to get the user accounts
   ldap_secret            Password of the 'ldap_reader_dn'
                          Better: use 'ldap_secret_file'!
   ldap_secret_file       Path of the file containing the password of the 'ldap_reader_dn'
   ldap_filter            Search filter to find the user DN to authenticate
 The following parameters control TLS connections:
   ldap_security          Encryption mode to be used,
                          one of: *none* | tls | starttls
   ldap_ssl_verify_mode   Certificate verification mode for tls and starttls;
                          one of: *REQUIRED* | OPTIONAL | NONE
   ldap_ssl_ca_file       Path to the CA file in PEM format to certify the server certificate
 The following parameters are optional:
   ldap_user_attribute    Attribute to be used as username after authentication, e.g. cn;
                          if not given, the name used to logon is used.
   ldap_groups_attribute  Attribute in the user entry to read the user's group memberships from,
                          e.g. memberof, groupMememberShip. This may even be a non-DN attribute!
   ldap_group_base        Base DN to search for groups;
                          only if it differs from 'ldap_base' and if 'ldap_group_members_attribute' is set
   ldap_group_filter      Search filter to search for groups having the user DN found as member;
                          only if 'ldap_group_members_attribute' is set
   ldap_group_members_attribute    Attribute in the group entries to read the group's members from,
                          e.g. member.
 The following parameters are for LDAP servers with oddities
   ldap_ignore_attribute_create_modify_timestamp
                          Ignore modifyTimestamp and createTimestamp attributes. Needed for Authentik LDAP server

"""
import errno
import math
import ssl
import urllib.parse
from typing import Optional, Tuple

from radicale import auth, config
from radicale.log import logger


class Auth(auth.BaseAuth):
    _ldap_uri: str
    _ldap_base: str
    _ldap_reader_dn: str
    _ldap_secret: str
    _ldap_filter: str
    _ldap_attributes: list[str] = []
    _ldap_user_attr: str
    _ldap_groups_attr: str
    _ldap_group_base: str
    _ldap_group_filter: str
    _ldap_group_members_attr: str
    _ldap_module_version: int = 3
    _ldap_security: str = "none"
    _ldap_ssl_verify_mode: str = "REQUIRED"
    _ldap_ssl_ca_file: str = ""

    def __init__(self, configuration: config.Configuration) -> None:
        super().__init__(configuration)
        try:
            import ldap3
            self.ldap3 = ldap3
        except ImportError:
            try:
                import ldap
                import ldap.filter
                self._ldap_module_version = 2
                self.ldap = ldap
            except ImportError as e:
                raise ModuleNotFoundError("LDAP authentication requires the ldap3 or ldap module") from e

        self._ldap_ignore_attribute_create_modify_timestamp = configuration.get("auth", "ldap_ignore_attribute_create_modify_timestamp")
        self._ldap_uri = configuration.get("auth", "ldap_uri")
        # ldap3 needs an integer here (it packs the value into a socket option
        # on non-Windows systems): whole seconds, rounded up
        self._ldap3_receive_timeout: Optional[int] = None
        if self._server_timeout is not None:
            self._ldap3_receive_timeout = math.ceil(self._server_timeout)
        self._ldap_base = configuration.get("auth", "ldap_base")
        self._ldap_reader_dn = configuration.get("auth", "ldap_reader_dn")
        self._ldap_secret = configuration.get("auth", "ldap_secret")
        self._ldap_filter = configuration.get("auth", "ldap_filter")
        self._ldap_user_attr = configuration.get("auth", "ldap_user_attribute")
        self._ldap_groups_attr = configuration.get("auth", "ldap_groups_attribute")
        self._ldap_group_base = configuration.get("auth", "ldap_group_base")
        self._ldap_group_filter = configuration.get("auth", "ldap_group_filter")
        self._ldap_group_members_attr = configuration.get("auth", "ldap_group_members_attribute")
        ldap_secret_file_path = configuration.get("auth", "ldap_secret_file")
        if ldap_secret_file_path:
            with open(ldap_secret_file_path, 'r') as file:
                self._ldap_secret = file.read().rstrip('\n')
        self._ldap_security = configuration.get("auth", "ldap_security")
        if self._ldap_security not in ("none", "tls", "starttls"):
            raise RuntimeError("Illegal value for config setting ´ldap_security'")
        self._ldap_ssl_ca_file = configuration.get("auth", "ldap_ssl_ca_file")
        self._ldap_ssl_verify_mode = configuration.get("auth", "ldap_ssl_verify_mode")
        if self._ldap_ssl_verify_mode not in ("NONE", "OPTIONAL", "REQUIRED"):
            raise RuntimeError("Illegal value for config setting ´ldap_ssl_verify_mode'")

        if self._ldap_uri.lower().startswith("ldaps://") and self._ldap_security not in ("tls", "starttls"):
            logger.info("Inferring 'ldap_security' = tls from 'ldap_uri' starting with 'ldaps://'")
            self._ldap_security = "tls"
        if self._ldap_uri.lower().startswith("ldapi://") and self._ldap_ssl_verify_mode != "NONE":
            logger.info("Lowering 'ldap_'ldap_ssl_verify_mode' to NONE for 'ldap_uri' starting with 'ldapi://'")
            self._ldap_ssl_verify_mode = "NONE"

        if self._ldap_ssl_ca_file == "" and self._ldap_ssl_verify_mode != "NONE" and self._ldap_security in ("tls", "starttls"):
            logger.warning("Certificate verification not possible: 'ldap_ssl_ca_file' not set")
        if self._ldap_ssl_ca_file and self._ldap_security not in ("tls", "starttls"):
            logger.warning("Config setting 'ldap_ssl_ca_file' useless without encrypted LDAP connection")

        logger.info("auth.ldap_uri               : %r", self._ldap_uri)
        logger.info("auth.server_timeout         : %s", self._server_timeout)
        logger.info("auth.ldap_base              : %r", self._ldap_base)
        logger.info("auth.ldap_reader_dn         : %r", self._ldap_reader_dn)
        logger.info("auth.ldap_filter            : %r", self._ldap_filter)
        if self._ldap_user_attr:
            logger.info("auth.ldap_user_attribute    : %r", self._ldap_user_attr)
        else:
            logger.info("auth.ldap_user_attribute    : (not provided)")
        if self._ldap_groups_attr:
            logger.info("auth.ldap_groups_attribute  : %r", self._ldap_groups_attr)
        else:
            logger.info("auth.ldap_groups_attribute  : (not provided)")
        if self._ldap_group_base:
            logger.info("auth.ldap_group_base        : %r", self._ldap_group_base)
        else:
            logger.info("auth.ldap_group_base        : (not provided, using ldap_base)")
            self._ldap_group_base = self._ldap_base
        if self._ldap_group_filter:
            logger.info("auth.ldap_group_filter      : %r", self._ldap_group_filter)
        else:
            logger.info("auth.ldap_group_filter      : (not provided)")
        if self._ldap_group_members_attr:
            logger.info("auth.ldap_group_members_attr: %r", self._ldap_group_members_attr)
        else:
            logger.info("auth.ldap_group_members_attr: (not provided)")
        if ldap_secret_file_path:
            logger.info("auth.ldap_secret_file_path  : %r", ldap_secret_file_path)
            if self._ldap_secret:
                logger.info("auth.ldap_secret            : (from file)")
        else:
            logger.info("auth.ldap_secret_file_path  : (not provided)")
            if self._ldap_secret:
                logger.info("auth.ldap_secret            : (from config)")
        if self._ldap_reader_dn and not self._ldap_secret:
            logger.error("auth.ldap_secret           : (not provided)")
            raise RuntimeError("LDAP authentication requires ldap_secret for ldap_reader_dn")
        logger.info("auth.ldap_security          : %s", self._ldap_security)
        logger.info("auth.ldap_ssl_verify_mode   : %s", self._ldap_ssl_verify_mode)
        if self._ldap_ssl_ca_file:
            logger.info("auth.ldap_ssl_ca_file       : %r", self._ldap_ssl_ca_file)
        else:
            logger.info("auth.ldap_ssl_ca_file       : (not provided)")
        if self._ldap_ignore_attribute_create_modify_timestamp:
            logger.info("auth.ldap_ignore_attribute_create_modify_timestamp applied (relevant for ldap3 only)")
        """Extend attributes to to be returned in the user query"""
        if self._ldap_groups_attr:
            self._ldap_attributes.append(self._ldap_groups_attr)
        if self._ldap_user_attr:
            self._ldap_attributes.append(self._ldap_user_attr)
        logger.info("ldap_attributes             : %r", self._ldap_attributes)

    def _timeout2(self, error: BaseException, step: str) -> Optional[TimeoutError]:
        """The exception to raise if the python-ldap ``error`` is a timeout of the server"""
        if isinstance(error, self.ldap.TIMEOUT):
            """no answer in time; python-ldap may report it without any text"""
            return self._server_timeout_error("LDAP server %s" % self._ldap_uri, step, error)
        if isinstance(error, self.ldap.SERVER_DOWN):
            """a connect that timed out is reported like any other failure to connect, apart from the error number"""
            info = error.args[0] if error.args else None
            if isinstance(info, dict) and info.get("errno") == errno.ETIMEDOUT:
                return self._server_timeout_error("LDAP server %s" % self._ldap_uri, "while connecting", error)
        return None

    def _login2(self, login: str, password: str) -> Tuple[str, set]:
        step = "while connecting"
        try:
            """Bind as reader dn"""
            logger.debug("_login2 %s, %s", self._ldap_uri, self._ldap_reader_dn)
            conn = self.ldap.initialize(self._ldap_uri)
            conn.protocol_version = self.ldap.VERSION3
            conn.set_option(self.ldap.OPT_REFERRALS, 0)
            if self._server_timeout is not None:
                conn.set_option(self.ldap.OPT_NETWORK_TIMEOUT, self._server_timeout)
                conn.set_option(self.ldap.OPT_TIMEOUT, self._server_timeout)

            if self._ldap_security in ("tls", "starttls"):
                """certificate validation mode"""
                verifyMode = {"NONE": self.ldap.OPT_X_TLS_NEVER,
                              "OPTIONAL": self.ldap.OPT_X_TLS_ALLOW,
                              "REQUIRED": self.ldap.OPT_X_TLS_DEMAND}
                conn.set_option(self.ldap.OPT_X_TLS_REQUIRE_CERT, verifyMode[self._ldap_ssl_verify_mode])
                """CA file to validate certificate against"""
                if self._ldap_ssl_ca_file:
                    conn.set_option(self.ldap.OPT_X_TLS_CACERTFILE, self._ldap_ssl_ca_file)
                """create TLS context- this must be the last TLS setting"""
                conn.set_option(self.ldap.OPT_X_TLS_NEWCTX, self.ldap.OPT_ON)

                if self._ldap_security == "starttls":
                    step = "during StartTLS"
                    conn.start_tls_s()

            step = "during the bind of the reader"
            conn.simple_bind_s(self._ldap_reader_dn, self._ldap_secret)
            """Search for the dn of user to authenticate"""
            step = "during the user search"
            escaped_login = self.ldap.filter.escape_filter_chars(login)
            logger.debug("_login2 login escaped for LDAP filters: %s", escaped_login)
            res = conn.search_s(
                self._ldap_base,
                self.ldap.SCOPE_SUBTREE,
                filterstr=self._ldap_filter.format(escaped_login),
                attrlist=self._ldap_attributes
            )
            if len(res) != 1:
                """User could not be found unambiguously"""
                logger.debug("_login2 no unique DN found for '%s'", login)
                return auth.NO_LOGIN_NO_GROUPS
            user_entry = res[0]
            user_dn = user_entry[0]
            logger.debug("_login2 found LDAP user DN %s", user_dn)

            if self._ldap_user_attr:
                # Attribute must be present exactly once; tolerate str values and
                # missing attributes (e.g. hidden by ACLs).
                attr_values = user_entry[1].get(self._ldap_user_attr) or []
                if len(attr_values) != 1:
                    logger.debug("_login2 ldap_user_attribute in DN '%s' does not contain exactly one value", user_dn)
                    return auth.NO_LOGIN_NO_GROUPS
                raw_value = attr_values[0]
                user_attr_value = (raw_value.decode("utf-8") if isinstance(raw_value, (bytes, bytearray)) else str(raw_value))
                wildcard_ldap_filter = self._ldap_filter.format('*')
                logger.debug("_login2 wildcard_ldap_filter = '%s'", wildcard_ldap_filter)
                res = conn.search_s(
                    self._ldap_base,
                    self.ldap.SCOPE_SUBTREE,
                    filterstr="(&{0}({1}={2}))".format(
                        wildcard_ldap_filter,
                        self.ldap.filter.escape_filter_chars(self._ldap_user_attr),
                        self.ldap.filter.escape_filter_chars(user_attr_value)),
                    attrlist=['1.1']
                )
                # Ignore search continuation references, which have a None DN.
                res_entries = [entry for entry in res if entry[0] is not None]
                if len(res_entries) != 1:
                    logger.debug("_login2 ldap_user_attr value '%s' does not uniquely identify DN '%s'", user_attr_value, user_dn)
                    return auth.NO_LOGIN_NO_GROUPS

            """Let's collect the groups of the user."""
            groupDNs = []
            if self._ldap_groups_attr:
                groupDNs = user_entry[1][self._ldap_groups_attr]

            """Search for all groups having the user_dn found as member."""
            if self._ldap_group_members_attr:
                step = "during the group search"
                groupDNs = []
                res = conn.search_s(
                    self._ldap_group_base,
                    self.ldap.SCOPE_SUBTREE,
                    filterstr="(&{0}({1}={2}))".format(
                        self._ldap_group_filter,
                        self._ldap_group_members_attr,
                        self.ldap.filter.escape_filter_chars(user_dn)),
                    attrlist=['1.1']
                )
                """Fill groupDNs with DNs of groups found"""
                if len(res) > 0:
                    groupDNs = []
                    for dn, entry in res:
                        groupDNs.append(dn)

        except Exception as e:
            timeout = self._timeout2(e, step)
            if timeout is not None:
                raise timeout from e
            raise RuntimeError(f"Invalid LDAP configuration:{e}")

        try:
            """Bind as user to authenticate"""
            conn.simple_bind_s(user_dn, password)
            if self._ldap_user_attr:
                if user_entry[1][self._ldap_user_attr]:
                    login = user_entry[1][self._ldap_user_attr][0]
                    if isinstance(login, bytes):
                        login = login.decode('utf-8')
                    logger.debug("_login2 user set to: '%s'", login)

            """Get RDNs of groups' DNs"""
            tmp = []
            for g in groupDNs:
                try:
                    rdns = self.ldap.dn.explode_dn(g, notypes=True)
                    tmp.append(rdns[0])
                except Exception:
                    if isinstance(g, bytes):
                        g = g.decode('utf-8')
                    tmp.append(g)
            ldap_groups = set(tmp)
            logger.debug("_login2 LDAP groups of user: %s", ",".join(ldap_groups))

            conn.unbind()
            logger.debug("_login2 %s successfully authenticated", login)
            return login, ldap_groups
        except Exception as e:
            timeout = self._timeout2(e, "during the bind of the user")
            if timeout is not None:
                raise timeout from e
            logger.error("_login2 LDAP bind for %s failed: %s", login, e)
            return auth.NO_LOGIN_NO_GROUPS

    def _raise_on_timeout3(self, error: BaseException, step: str) -> None:
        """Raise TimeoutError if the ldap3 ``error`` is a timeout of the server

        ldap3 raises an exception class that is derived from its own class
        and from the class of the socket error. If the server has several
        addresses, the errors per address are in the arguments of the one
        raised (as first element of a tuple per address, in other releases
        of ldap3 as third one).

        Without ``step`` (closing a connection) the timeout is passed on as
        ldap3 raised it.

        """
        if type(error) is TimeoutError:
            """already raised by this method for an inner step"""
            raise error
        errors: list = [error]
        if isinstance(error, self.ldap3.core.exceptions.LDAPSocketOpenError):
            if len(error.args) > 1 and isinstance(error.args[1], list):
                for entry in error.args[1]:
                    if isinstance(entry, tuple):
                        errors.extend(e for e in entry if isinstance(e, BaseException))
            if step:
                step = "while connecting"
        for e in errors:
            if isinstance(e, self.ldap3.core.exceptions.LDAPResponseTimeoutError) or auth.caused_by_timeout(e):
                if not step:
                    raise error
                raise self._server_timeout_error("LDAP server %s" % self._ldap_uri, step, error) from error

    def _login3(self, login: str, password: str) -> Tuple[str, set]:
        if self._ldap_ignore_attribute_create_modify_timestamp:
            self.ldap3.utils.config._ATTRIBUTES_EXCLUDED_FROM_CHECK.extend(['createTimestamp', 'modifyTimestamp'])

        """Connect the server"""
        try:
            logger.debug("_login3 %s, %s", self._ldap_uri, self._ldap_reader_dn)
            if self._ldap_security in ("tls", "starttls"):
                logger.debug("_login3 using encryption (reader)")
                verifyMode = {"NONE": ssl.CERT_NONE,
                              "OPTIONAL": ssl.CERT_OPTIONAL,
                              "REQUIRED": ssl.CERT_REQUIRED}
                # SNI is the bare hostname of the URI (no port). It has to be
                # passed to both constructors: the CA-file one replaces the first.
                sni = urllib.parse.urlparse(self._ldap_uri).hostname
                tls = self.ldap3.Tls(validate=verifyMode[self._ldap_ssl_verify_mode], sni=sni)
                if self._ldap_ssl_ca_file != "":
                    tls = self.ldap3.Tls(validate=verifyMode[self._ldap_ssl_verify_mode], ca_certs_file=self._ldap_ssl_ca_file, sni=sni)
                if self._ldap_security == "tls":
                    logger.debug("_login3 using ssl (reader)")
                    server = self.ldap3.Server(self._ldap_uri, use_ssl=True, tls=tls, connect_timeout=self._server_timeout)
                else:
                    server = self.ldap3.Server(self._ldap_uri, use_ssl=False, tls=tls, connect_timeout=self._server_timeout)
            else:
                logger.debug("_login3 not using encryption (reader)")
                server = self.ldap3.Server(self._ldap_uri, connect_timeout=self._server_timeout)
            conn = self.ldap3.Connection(server, self._ldap_reader_dn, password=self._ldap_secret, auto_bind=False, raise_exceptions=True, receive_timeout=self._ldap3_receive_timeout)
            if self._ldap_security == "starttls":
                logger.debug("_login3 using starttls (reader)")
                try:
                    started = conn.start_tls()
                except self.ldap3.core.exceptions.LDAPSocketOpenError as e:
                    self._raise_on_timeout3(e, "during StartTLS of the reader")
                    raise
                except Exception as e:
                    self._raise_on_timeout3(e, "during StartTLS of the reader")
                    # Any failure (also a StartTLS refusal by the server,
                    # which is not an LDAPStartTLSError) must not continue
                    # into bind() without TLS: the reader password would
                    # be sent in clear text.
                    raise RuntimeError(f"_login3 StartTLS Error: {e}")
                if not started:
                    raise RuntimeError("_login3 StartTLS Error: TLS not started")
        except TimeoutError:
            raise
        except self.ldap3.core.exceptions.LDAPSocketOpenError:
            raise RuntimeError("Unable to reach LDAP server")
        except RuntimeError:
            raise
        except Exception as e:
            # conn is still unset. Continuing into bind raised NameError.
            logger.debug("_login3 error 1 %s (reader)", e)
            raise RuntimeError("Unable to read from LDAP server") from e
        try:
            reader_bound = conn.bind(read_server_info=False)
        except Exception as e:
            self._raise_on_timeout3(e, "during the bind of the reader")
            raise
        if not reader_bound:
            logger.debug("_login3 cannot bind (reader)")
            raise RuntimeError("Unable to read from LDAP server")
        logger.debug("_login3 bind as %s", self._ldap_reader_dn)
        """Search the user dn"""
        escaped_login = self.ldap3.utils.conv.escape_filter_chars(login)
        logger.debug("_login3 login escaped for LDAP filters: %s", escaped_login)
        try:
            conn.search(
                search_base=self._ldap_base,
                search_filter=self._ldap_filter.format(escaped_login),
                search_scope=self.ldap3.SUBTREE,
                attributes=self._ldap_attributes
            )
        except Exception as e:
            self._raise_on_timeout3(e, "during the user search")
            logger.error("_login3 LDAP search for %s failed: %s", login, e)
            return auth.NO_LOGIN_NO_GROUPS
        if len(conn.entries) != 1:
            """User could not be found unambiguously"""
            logger.debug("_login3 no unique DN found for '%s'", login)
            return auth.NO_LOGIN_NO_GROUPS

        user_entry = conn.response[0]
        user_dn = user_entry['dn']
        logger.debug("_login3 found LDAP user DN %s", user_dn)

        if self._ldap_user_attr:
            # Attribute must be present exactly once; tolerate list or scalar
            # and missing attributes (e.g. hidden by ACLs).
            attr_value = user_entry["attributes"].get(self._ldap_user_attr)
            if attr_value is None:
                logger.debug("_login3 ldap_user_attribute missing in DN '%s'", user_dn)
                return auth.NO_LOGIN_NO_GROUPS
            attr_values = attr_value if isinstance(attr_value, list) else [attr_value]
            if len(attr_values) != 1:
                logger.debug("_login3 ldap_user_attribute in DN '%s' does not contain exactly one value", user_dn)
                return auth.NO_LOGIN_NO_GROUPS
            user_attr_value = str(attr_values[0])
            wildcard_ldap_filter = self._ldap_filter.format('*')
            try:
                conn.search(
                    search_base=self._ldap_base,
                    search_filter="(&{0}({1}={2}))".format(
                        wildcard_ldap_filter,
                        self.ldap3.utils.conv.escape_filter_chars(self._ldap_user_attr),
                        self.ldap3.utils.conv.escape_filter_chars(user_attr_value)),
                    search_scope=self.ldap3.SUBTREE,
                    attributes=['1.1']
                )
            except Exception as e:
                self._raise_on_timeout3(e, "during the user search")
                logger.error("_login3 LDAP search for %s=%s failed: %s", self._ldap_user_attr, user_attr_value, e)
                return auth.NO_LOGIN_NO_GROUPS
            # ldap3 already exposes only real entries via conn.entries;
            # a missing or non-unique attribute value is not a login.
            if len(conn.entries) != 1:
                logger.debug("_login3 ldap_user_attr value '%s' does not uniquely identify DN '%s'", user_attr_value, user_dn)
                return auth.NO_LOGIN_NO_GROUPS

        """Let's collect the groups of the user."""
        groupDNs = []
        if self._ldap_groups_attr:
            if user_entry['attributes'][self._ldap_groups_attr]:
                if isinstance(user_entry['attributes'][self._ldap_groups_attr], list):
                    groupDNs = user_entry['attributes'][self._ldap_groups_attr]
                else:
                    groupDNs.append(user_entry['attributes'][self._ldap_groups_attr])

        """Search for all groups having the user_dn found as member."""
        if self._ldap_group_members_attr:
            try:
                conn.search(
                    search_base=self._ldap_group_base,
                    search_filter="(&{0}({1}={2}))".format(
                        self._ldap_group_filter,
                        self._ldap_group_members_attr,
                        self.ldap3.utils.conv.escape_filter_chars(user_dn)),
                    search_scope=self.ldap3.SUBTREE,
                    attributes=['1.1']
                )
            except self.ldap3.core.exceptions.LDAPCommunicationError as e:
                """No usable answer from the server (e.g. timeout, lost connection): the groups are unknown, not empty"""
                self._raise_on_timeout3(e, "during the group search")
                raise
            except Exception as e:
                """LDAP search failed: consider it as non-fatal - only groups missing"""
                self._raise_on_timeout3(e, "during the group search")
                logger.debug("_ldap3: LDAP group search failed: %s", e)
            else:
                """Fill groupDNs with DNs of groups found"""
                groupDNs = []
                for group in conn.response:
                    groupDNs.append(group['dn'])

        """Close LDAP connection"""
        conn.unbind()

        step = "during StartTLS of the user"
        try:
            """Try to bind as the user itself"""
            try:
                conn = self.ldap3.Connection(server, user_dn, password=password, auto_bind=False, receive_timeout=self._ldap3_receive_timeout)
                if self._ldap_security == "starttls":
                    logger.debug("_login3 using starttls (user)")
                    if not conn.start_tls():
                        raise RuntimeError("_login3 StartTLS Error: TLS not started")
            except self.ldap3.core.exceptions.LDAPStartTLSError as e:
                """TLS could not be established: not a wrong password, tell the operator"""
                self._raise_on_timeout3(e, step)
                logger.error("_login3 LDAP StartTLS for %s failed: %s", login, e)
                return auth.NO_LOGIN_NO_GROUPS
            step = "during the bind of the user"
            if not conn.bind(read_server_info=False):
                logger.debug("_login3 user '%s' cannot be found", login)
                return auth.NO_LOGIN_NO_GROUPS

            """Get RDNs of groups' DNs"""
            tmp = []
            for g in groupDNs:
                try:
                    rdns = self.ldap3.utils.dn.parse_dn(g)
                    tmp.append(rdns[0][1])
                except Exception:
                    tmp.append(g)
            groups = set(tmp)
            logger.debug("_login3 LDAP groups of user: %s", ",".join(groups))

            if self._ldap_user_attr:
                if user_entry['attributes'][self._ldap_user_attr]:
                    if isinstance(user_entry['attributes'][self._ldap_user_attr], list):
                        login = user_entry['attributes'][self._ldap_user_attr][0]
                    else:
                        login = user_entry['attributes'][self._ldap_user_attr]
                    logger.debug("_login3 user set to: '%s'", login)
            """Close LDAP connection: like for the reader, the step is not named"""
            step = ""
            conn.unbind()
            logger.debug("_login3 %s successfully authenticated", login)
            return login, groups
        except self.ldap3.core.exceptions.LDAPCommunicationError as e:
            """No usable answer from the server (e.g. timeout, lost connection): not a wrong password, tell the operator"""
            self._raise_on_timeout3(e, step)
            logger.error("_login3 LDAP bind for %s failed: %s", login, e)
        except Exception as e:
            self._raise_on_timeout3(e, step)
            logger.debug("_login3 error 2 %s", e)
            pass
        return auth.NO_LOGIN_NO_GROUPS

    def _login_ext_with_groups(self, login: str, password: str, context: auth.AuthContext) -> Tuple[str, set]:
        """Validate credentials.
        In first step we make a connection to the LDAP server with the ldap_reader_dn credential.
        In next step the DN of the user to authenticate will be searched.
        In the last step the authentication of the user will be proceeded.
        """
        if not login:
            logger.warning("Login rejected for user+password by backend %r (requires non-empty user): %r", "ldap", login)
            return auth.NO_LOGIN_NO_GROUPS
        elif not password:
            logger.warning("Login rejected for user+password by backend %r (requires non-empty password): %r", "ldap", login)
            return auth.NO_LOGIN_NO_GROUPS

        if self._ldap_module_version == 2:
            return self._login2(login, password)
        return self._login3(login, password)
