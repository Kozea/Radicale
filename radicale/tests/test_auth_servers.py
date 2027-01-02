# This file is part of Radicale - CalDAV and CardDAV server
# Copyright © 2026-2026 oliviasculley <olivia@sculley.dev>
# Copyright © 2026-2026 Peter Bieringer <pb@bieringer.de>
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

"""Mocked LDAP, IMAP, OAuth2 and PAM authentication servers.

Covers Kozea/Radicale issue 2259.
"""

import contextlib
import datetime
import errno
import imaplib
import logging
import os
import re
import socket
import ssl
import sys
import threading
import time
import types
from functools import partial
from typing import Any, Iterator, Optional, Union
from unittest.mock import patch
from urllib.parse import quote

import pytest

from radicale import auth, xmlutils
from radicale.auth import ldap as ldap_auth
from radicale.tests import BaseTest

skip_ldap3 = False
try:
    import ldap3
except ModuleNotFoundError:
    skip_ldap3 = True
    pass

if skip_ldap3:
    starttls_failures = []
else:
    starttls_failures = [
        ldap3.core.exceptions.LDAPStartTLSError("reader tls"),
        # A server refusing StartTLS is raised by Connection.extended() as an
        # LDAPOperationResult subclass, not as LDAPStartTLSError.
        ldap3.core.exceptions.LDAPProtocolErrorResult(
            result=2, description="protocolError"),
        ldap3.core.exceptions.LDAPUnavailableCriticalExtensionResult(
            result=12, description="unavailableCriticalExtension"),
        OSError("connection reset during handshake"),
    ]

if skip_ldap3:
    communication_errors = []
else:
    communication_errors = [
        ldap3.core.exceptions.LDAPSocketReceiveError("error receiving data: connection reset"),
        ldap3.core.exceptions.LDAPSocketSendError("socket sending error"),
        ldap3.core.exceptions.LDAPSessionTerminatedByServerError("session terminated by server"),
        ldap3.core.exceptions.LDAPSocketOpenError("unable to open socket"),
        # a server with two addresses that both refuse: ldap3 puts the errors
        # per address into the arguments, depending on its release as
        # (error, address) or as (time, class, error, address)
        ldap3.core.exceptions.LDAPSocketOpenError("unable to open socket", [
            (ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused"), ("::1", 389, 0, 0)),
            (ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused"), ("127.0.0.1", 389)),
        ]),
        ldap3.core.exceptions.LDAPSocketOpenError("unable to open socket", [
            (datetime.datetime(2026, 1, 1), ConnectionRefusedError,
             ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused"), ("::1", 389, 0, 0)),
            (datetime.datetime(2026, 1, 1), ConnectionRefusedError,
             ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused"), ("127.0.0.1", 389)),
        ]),
    ]


def _ldap3_error(cls: Any, cause: BaseException, text: str) -> BaseException:
    """What ldap3 raises for a socket error: an exception class derived from
    its own class and from the class of the socket error."""
    return ldap3.core.exceptions.communication_exception_factory(cls, cause)(text)


if skip_ldap3:
    ldap3_timeouts = []
else:
    ldap3_timeouts = [
        _ldap3_error(ldap3.core.exceptions.LDAPSocketReceiveError,
                     socket.timeout("timed out"), "error receiving data: timed out"),
        _ldap3_error(ldap3.core.exceptions.LDAPSocketSendError,
                     socket.timeout("timed out"), "socket sending errortimed out"),
        _ldap3_error(ldap3.core.exceptions.LDAPSocketOpenError,
                     socket.timeout("timed out"), "socket connection error while opening: timed out"),
        # a server with two addresses: one refuses, the other does not answer
        ldap3.core.exceptions.LDAPSocketOpenError("unable to open socket", [
            (_ldap3_error(ldap3.core.exceptions.LDAPSocketOpenError,
                          ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused"),
                          "socket connection error while opening: Connection refused"), ("::1", 389, 0, 0)),
            (_ldap3_error(ldap3.core.exceptions.LDAPSocketOpenError,
                          socket.timeout("timed out"),
                          "socket connection error while opening: timed out"), ("127.0.0.1", 389)),
        ]),
        # the same as ldap3 releases report it that keep (time, class, error, address)
        ldap3.core.exceptions.LDAPSocketOpenError("unable to open socket", [
            (datetime.datetime(2026, 1, 1), ConnectionRefusedError,
             ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused"), ("::1", 389, 0, 0)),
            (datetime.datetime(2026, 1, 1), socket.timeout,
             socket.timeout("timed out"), ("127.0.0.1", 389)),
        ]),
        ldap3.core.exceptions.LDAPResponseTimeoutError("no response from server"),
        # two addresses in the other order: a timeout among them counts
        ldap3.core.exceptions.LDAPSocketOpenError("unable to open socket", [
            (_ldap3_error(ldap3.core.exceptions.LDAPSocketOpenError,
                          socket.timeout("timed out"),
                          "socket connection error while opening: timed out"), ("::1", 389, 0, 0)),
            (_ldap3_error(ldap3.core.exceptions.LDAPSocketOpenError,
                          ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused"),
                          "socket connection error while opening: Connection refused"), ("127.0.0.1", 389)),
        ]),
        ldap3.core.exceptions.LDAPSocketOpenError("unable to open socket", [
            (datetime.datetime(2026, 1, 1), socket.timeout,
             socket.timeout("timed out"), ("::1", 389, 0, 0)),
            (datetime.datetime(2026, 1, 1), ConnectionRefusedError,
             ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused"), ("127.0.0.1", 389)),
        ]),
    ]

if skip_ldap3:
    answered_errors = []
else:
    answered_errors = [
        ldap3.core.exceptions.LDAPNoSuchObjectResult(
            result=32, description="noSuchObject"),
        ldap3.core.exceptions.LDAPInvalidFilterError("malformed filter"),
    ]

# Presence check for test_ldap2_login. That test skips when python-ldap
# is not installed. The test installs its own ldap module and does not
# use this import.
skip_ldap = False
try:
    import ldap  # noqa: F401
except ImportError:
    # A missing libldap raises ImportError, not ModuleNotFoundError.
    # ModuleNotFoundError is a subclass, so a missing package still skips.
    skip_ldap = True
    pass

skip_pam = False
try:
    import pam
except ModuleNotFoundError:
    skip_pam = True
    pass

has_requests = True
try:
    import requests  # noqa: F401
except ModuleNotFoundError:
    has_requests = False
    pass


def _principal(test: BaseTest, login: str, check: int = 207, *,
               path: str = "/") -> str:
    _, responses = test.propfind(path, """\
<?xml version="1.0" encoding="utf-8"?>
<propfind xmlns="DAV:">
    <prop>
        <current-user-principal />
    </prop>
</propfind>""", login=login, check=check)
    if check != 207:
        return ""
    response = responses[path]
    assert not isinstance(response, int)
    status, prop = response["D:current-user-principal"]
    assert status == 200
    href = prop.find(xmlutils.make_clark("D:href"))
    assert href is not None and href.text
    return href.text


OWNER_DN = "uid=owner,ou=people,dc=example,dc=com"


class _MockLdap:
    """In-memory directory served by the ldap3 MOCK_SYNC strategy."""

    reader_dn = "cn=reader,dc=example,dc=com"
    reader_password = "reader-secret"

    def __init__(self, schema: Any = None) -> None:
        self.connection = ldap3.Connection
        self.server = ldap3.Server("mock", get_info=schema)
        self.servers: list = []
        self._seed = self.connection(self.server, client_strategy=ldap3.MOCK_SYNC)
        self.add(self.reader_dn, userPassword=self.reader_password)

    def add(self, dn: str, **attributes: Any) -> None:
        assert self._seed.strategy.add_entry(dn, attributes)

    def _server(self, uri: str, **kwargs: Any) -> Any:
        self.servers.append(kwargs)
        return self.server

    @contextlib.contextmanager
    def patch(self) -> Iterator[Any]:
        connection = partial(self.connection, client_strategy=ldap3.MOCK_SYNC)
        with patch.multiple(ldap3, Server=self._server, Connection=connection), \
                patch.object(self.connection, "start_tls", autospec=True) as start_tls:
            yield start_tls

    def patch_method(self, name: str, side_effect: Any) -> Any:
        return patch.object(self.connection, name, autospec=True, side_effect=side_effect)


def _raise_for_reader(error: BaseException) -> Any:
    def side_effect(conn: Any, *args: Any, **kwargs: Any) -> bool:
        if conn.user == _MockLdap.reader_dn:
            raise error
        return True
    return side_effect


def _raise_for_user(error: BaseException) -> Any:
    def side_effect(conn: Any, *args: Any, **kwargs: Any) -> Any:
        if conn.user != _MockLdap.reader_dn:
            raise error
        return True
    return side_effect


class _Ldap2State:
    def __init__(self) -> None:
        self.reader_dn = "cn=reader,dc=example,dc=com"
        self.reader_password = "reader-secret"
        self.user_filter = "(cn={0})"
        self.group_members_attr = ""
        self.user_results: list = []
        self.group_results: list = []
        self.passwords: dict = {}
        self.duplicate = False
        self.search_error = False
        self.group_search_error = False
        # "starttls", "reader bind", "search", "group search" or "user bind"
        self.timeout_at = ""
        self.reader_bind_error: Optional[BaseException] = None
        self.connections: list = []


def _install_ldap2(state: _Ldap2State) -> types.ModuleType:
    ldap_mod: Any = types.ModuleType("ldap")
    filt: Any = types.ModuleType("ldap.filter")
    dn_mod: Any = types.ModuleType("ldap.dn")

    def escape(value: str) -> str:
        return (value.replace("\\", "\\5c").replace("(", "\\28")
                .replace(")", "\\29").replace("*", "\\2a"))

    def explode_dn(dn: Union[str, bytes], notypes: bool = True) -> list:
        if isinstance(dn, bytes) or dn == "BAD":
            raise Exception("bad dn")
        return [str(dn).split(",")[0].split("=", 1)[1]]

    class InvalidCredentials(Exception):
        pass

    class Timeout(Exception):
        pass

    class ServerDown(Exception):
        pass

    class Conn:
        def __init__(self) -> None:
            self.protocol_version = None
            self.options: dict = {}
            self.started_tls = False
            self.unbound = False
            state.connections.append(self)

        def set_option(self, key: int, value: object) -> None:
            self.options[key] = value

        def start_tls_s(self) -> None:
            if state.timeout_at == "starttls":
                raise Timeout()
            self.started_tls = True

        def simple_bind_s(self, dn: str, secret: str) -> None:
            # python-ldap applies the certificate options only after a new TLS context.
            if (ldap_mod.OPT_X_TLS_REQUIRE_CERT in self.options and
                    ldap_mod.OPT_X_TLS_NEWCTX not in self.options):
                raise RuntimeError("TLS context was not created")
            if state.timeout_at == ("reader bind" if dn == state.reader_dn else "user bind"):
                # python-ldap raises it without any text
                raise Timeout()
            if dn == state.reader_dn:
                if state.reader_bind_error is not None:
                    raise state.reader_bind_error
                if secret != state.reader_password:
                    raise Exception("reader bind failed")
                return
            if state.passwords.get(dn) != secret:
                raise InvalidCredentials("bad password")

        def search_s(self, base: str, scope: int, filterstr: str = "", attrlist: Optional[list] = None) -> list:
            if state.group_members_attr and ("(%s=" % state.group_members_attr) in filterstr:
                if state.timeout_at == "group search":
                    raise Timeout()
                if state.group_search_error:
                    raise Exception("group search failed")
                return list(state.group_results)
            if state.timeout_at == "search":
                raise Timeout()
            if state.search_error:
                raise Exception("search failed")
            # Split "(&(...)(...))" into terms; values are escaped, so no
            # nested parentheses can occur.
            if filterstr.startswith("(&") and filterstr.endswith(")"):
                terms = re.findall(r"\([^()]*\)", filterstr[2:-1])
            else:
                terms = [filterstr]
            wildcard = state.user_filter.format("*")
            results = []
            for login, entry in state.user_results:
                matched = []
                for term in terms:
                    if term == wildcard:
                        # The wildcard part of the uniqueness check: any user matches.
                        matched.append(True)
                    elif term == state.user_filter.format(escape(login)):
                        matched.append(True)  # the original login filter term
                    else:
                        m = re.fullmatch(r"\(([^=()]+)=([^()]*)\)", term)
                        if not m:
                            matched.append(False)
                            break
                        attr, value = m.groups()
                        dn, attrs = entry
                        values = attrs.get(attr, [])
                        matched.append(any(escape(v.decode() if isinstance(v, bytes) else v) == value for v in values))
                if matched and all(matched):
                    results.append(entry)
            if state.duplicate and results:
                results.append(results[0])
            return results

        def unbind(self) -> None:
            self.unbound = True

    filt.escape_filter_chars = escape
    dn_mod.explode_dn = explode_dn
    ldap_mod.filter = filt
    ldap_mod.dn = dn_mod
    ldap_mod.VERSION3 = 3
    ldap_mod.OPT_REFERRALS = 0
    ldap_mod.OPT_NETWORK_TIMEOUT = 20
    ldap_mod.OPT_TIMEOUT = 21
    ldap_mod.SCOPE_SUBTREE = 2
    ldap_mod.OPT_X_TLS_NEVER = 0
    ldap_mod.OPT_X_TLS_ALLOW = 1
    ldap_mod.OPT_X_TLS_DEMAND = 2
    ldap_mod.OPT_X_TLS_REQUIRE_CERT = 10
    ldap_mod.OPT_X_TLS_CACERTFILE = 11
    ldap_mod.OPT_X_TLS_NEWCTX = 12
    ldap_mod.OPT_ON = 1
    ldap_mod.INVALID_CREDENTIALS = InvalidCredentials
    ldap_mod.TIMEOUT = Timeout
    ldap_mod.SERVER_DOWN = ServerDown
    ldap_mod.initialize = lambda uri: Conn()
    return ldap_mod


class _ImapBox:
    current: "Optional[_ImapBox]" = None

    def __init__(self) -> None:
        self.connections: list = []
        self.capabilities: tuple = ("AUTH=PLAIN",)
        self.auth_error: Optional[BaseException] = None
        self.connect_error: Optional[BaseException] = None
        self.starttls_error: Optional[BaseException] = None
        self.logout_error: Optional[BaseException] = None


class _FakeIMAP:
    # The plugin catches imaplib.IMAP4.error. Patching IMAP4 must keep that class.
    error = imaplib.IMAP4.error

    def __init__(self, host: str, port: int, ssl_context: object = None,
                 timeout: Optional[float] = None) -> None:
        box = _ImapBox.current
        assert box is not None
        if box.connect_error is not None:
            raise box.connect_error
        self.host = host
        self.port = port
        self.timeout = timeout
        self.ssl_context = ssl_context
        self.capabilities = box.capabilities
        self.auth_calls: list = []
        self.login_calls: list = []
        self.starttls_called = False
        self.logout_called = False
        self.shutdown_called = False
        self.secure = ssl_context is not None
        box.connections.append(self)

    def starttls(self, context: object) -> None:
        box = _ImapBox.current
        assert box is not None
        self.starttls_called = True
        self.ssl_context = context
        if box.starttls_error is not None:
            raise box.starttls_error

    def authenticate(self, mechanism: str, authobject: Any) -> None:
        box = _ImapBox.current
        assert box is not None
        payload = authobject(None)
        self.auth_calls.append((mechanism, payload))
        if box.auth_error is not None:
            raise box.auth_error

    def login(self, user: str, password: str) -> None:
        box = _ImapBox.current
        assert box is not None
        self.login_calls.append((user, password))
        if box.auth_error is not None:
            raise box.auth_error

    def logout(self) -> None:
        box = _ImapBox.current
        assert box is not None
        self.logout_called = True
        if box.logout_error is not None:
            raise box.logout_error

    def shutdown(self) -> None:
        self.shutdown_called = True


class _ScriptedServer:
    """A server on the loopback interface that answers as far as its
    ``handle()`` does and then leaves the client waiting."""

    def __init__(self) -> None:
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(5)
        self._listener.settimeout(0.05)
        self.port: int = self._listener.getsockname()[1]
        self._closed = False
        self._connections: list = []
        self._threads = [threading.Thread(target=self._accept, daemon=True)]
        self._threads[0].start()

    def _accept(self) -> None:
        while not self._closed:
            try:
                connection, _ = self._listener.accept()
            except OSError:
                continue
            connection.settimeout(None)
            self._connections.append(connection)
            thread = threading.Thread(target=self._serve, args=(connection,), daemon=True)
            self._threads.append(thread)
            thread.start()

    def _serve(self, connection: socket.socket) -> None:
        try:
            with connection.makefile("rb") as stream:
                self.handle(connection, stream)
        except (OSError, ValueError):
            pass

    def handle(self, connection: socket.socket, stream: Any) -> None:
        raise NotImplementedError

    def __enter__(self) -> Any:
        return self

    def __exit__(self, *args: Any) -> None:
        self._closed = True
        self._threads[0].join()
        self._listener.close()
        for connection in self._connections:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            connection.close()
        for thread in self._threads[1:]:
            thread.join(10)


class _ImapServer(_ScriptedServer):
    """Speaks enough IMAP for a login. The command ``silent_at`` and the
    ones after it get no answer."""

    def __init__(self, capabilities: str) -> None:
        self.capabilities = capabilities.encode()
        self.silent_at = ""
        super().__init__()

    def handle(self, connection: socket.socket, stream: Any) -> None:
        connection.sendall(b"* OK ready\r\n")
        while True:
            line = stream.readline()
            if not line:
                return
            tag, command = line.split()[:2]
            if command.decode() == self.silent_at:
                stream.read()
                return
            if command == b"CAPABILITY":
                connection.sendall(b"* CAPABILITY IMAP4rev1 STARTTLS " + self.capabilities + b"\r\n")
            elif command == b"AUTHENTICATE":
                connection.sendall(b"+ \r\n")
                stream.readline()
            elif command == b"LOGOUT":
                connection.sendall(b"* BYE\r\n")
            connection.sendall(tag + b" OK done\r\n")


class _HttpServer(_ScriptedServer):
    """Reads a request, sends ``reply`` and then nothing more."""

    token = (b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
             b"Content-Length: 23\r\nConnection: close\r\n\r\n"
             b'{"access_token": "tok"}')

    def __init__(self, reply: bytes) -> None:
        self.reply = reply
        super().__init__()

    def handle(self, connection: socket.socket, stream: Any) -> None:
        connection.recv(65536)
        connection.sendall(self.reply)
        stream.read()


def _ber(tag: int, content: bytes) -> bytes:
    assert len(content) < 128
    return bytes([tag, len(content)]) + content


class _LdapServer(_ScriptedServer):
    """Answers ``answers`` LDAP requests with success and then no more. The
    first search of a connection finds the entry ``OWNER_DN`` (without
    attributes), the other ones find nothing."""

    def __init__(self, answers: int) -> None:
        self.answers = answers
        super().__init__()

    def handle(self, connection: socket.socket, stream: Any) -> None:
        success = _ber(0x0a, b"\x00") + _ber(0x04, b"") + _ber(0x04, b"")
        searches = 0
        while True:
            # LDAPMessage: a sequence of the message id and the operation
            head = stream.read(2)
            if len(head) < 2:
                return
            length = head[1]
            if length & 0x80:
                length = int.from_bytes(stream.read(length & 0x7f), "big")
            message = stream.read(length)
            # the message id is an integer of message[1] bytes
            message_id, operation = message[:2 + message[1]], message[2 + message[1]]
            if operation == 0x42:  # unbind
                return
            if self.answers <= 0:
                continue
            self.answers -= 1
            if operation == 0x60:  # bind
                connection.sendall(_ber(0x30, message_id + _ber(0x61, success)))
            elif operation == 0x63:  # search
                searches += 1
                if searches == 1:
                    entry = _ber(0x04, OWNER_DN.encode()) + _ber(0x30, b"")
                    connection.sendall(_ber(0x30, message_id + _ber(0x64, entry)))
                connection.sendall(_ber(0x30, message_id + _ber(0x65, success)))


class TestAuthServers(BaseTest):
    """Authentication against mocked external servers."""

    def _backend_timeout(self, caplog: Any, monkeypatch: Any, backend: str,
                         step: str, login: str = "owner") -> None:
        """A login has to end as error of the backend (500), logged once
        at error level as a timeout at ``step`` (the other error line is the
        one of the response), without the padding of a failed login."""
        padded: list = []
        monkeypatch.setattr(auth.BaseAuth, "_sleep_for_constant_exec_time",
                            lambda *args, **kwargs: padded.append(args))
        caplog.set_level(logging.ERROR)
        caplog.clear()
        _principal(self, login + ":secret", check=500)
        errors = [record.getMessage() for record in caplog.records
                  if record.levelno >= logging.ERROR]
        assert len(errors) == 2
        assert errors[0].startswith(
            "auth/login permanent error of backend %r: %r TimeoutError(" % (backend, login))
        assert "did not answer in time %s (server_timeout = " % step in errors[0]
        # not wrapped a second time on its way through the handlers
        assert errors[0].count("did not answer in time") == 1
        assert errors[1].startswith("PROPFIND response status for '/'")
        assert not padded

    def _configure_ldap3(self, **auth: str) -> None:
        # The backend appends to a class-level list. Give each server a fresh one.
        ldap_auth.Auth._ldap_attributes = []
        config = {
            "type": "ldap",
            "delay": "0.001",
            "ldap_uri": "ldap://ldap.example",
            "ldap_base": "ou=people,dc=example,dc=com",
            "ldap_reader_dn": _MockLdap.reader_dn,
            "ldap_secret": _MockLdap.reader_password,
            "ldap_filter": "(uid={0})",
        }
        config.update(auth)
        self.configure({"auth": config, "group": {"type": "from_auth"}})

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    def test_ldap_rejects_bad_config(self) -> None:
        ldap_auth.Auth._ldap_attributes = []
        # configure() keeps earlier values, so each attempt resets the others.
        with pytest.raises(RuntimeError, match="ldap_security"):
            self.configure({"auth": {"type": "ldap", "ldap_security": "bogus",
                                     "ldap_ssl_verify_mode": "REQUIRED"}})
        with pytest.raises(RuntimeError, match="ldap_ssl_verify_mode"):
            self.configure({"auth": {"type": "ldap", "ldap_security": "none",
                                     "ldap_ssl_verify_mode": "SOMETIMES"}})
        with pytest.raises(RuntimeError, match="ldap_secret"):
            self.configure({"auth": {"type": "ldap", "ldap_security": "none",
                                     "ldap_ssl_verify_mode": "REQUIRED",
                                     "ldap_reader_dn": "cn=reader",
                                     "ldap_secret": "",
                                     "ldap_secret_file": ""}})
        secret = os.path.join(self.colpath, "empty.secret")
        with open(secret, "w", encoding="utf-8") as handle:
            handle.write("\n")
        # A non-empty configured secret must not hide a file that rstrips to empty.
        with pytest.raises(RuntimeError, match="ldap_secret"):
            self.configure({"auth": {"type": "ldap", "ldap_security": "none",
                                     "ldap_ssl_verify_mode": "REQUIRED",
                                     "ldap_reader_dn": "cn=reader",
                                     "ldap_secret": "not-from-file",
                                     "ldap_secret_file": secret}})

    def test_ldap_missing_module(self) -> None:
        try:
            with patch.dict(sys.modules, {"ldap3": None, "ldap": None}):
                self.configure({"auth": {"type": "ldap"}})
        except ModuleNotFoundError:
            logging.info("Module 'ldap' or 'ldap3' not found (ok)")
        else:
            logging.info("Module 'ldap' or 'ldap3' found (ok)")
            raise

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    def test_ldap3_login_groups_user_attribute_and_escape(self) -> None:
        directory = _MockLdap()
        directory.add(OWNER_DN, uid="Owner", cn="owner", userPassword="secret", memberOf=[
            "cn=family,ou=groups,dc=example,dc=com",
            "cn=staff,ou=groups,dc=example,dc=com",
        ])
        directory.add("uid=ab,ou=people,dc=example,dc=com", uid="a(b)", cn="a(b)", userPassword="secret")
        self._configure_ldap3(ldap_user_attribute="cn", ldap_groups_attribute="memberOf")
        with directory.patch():
            assert _principal(self, "Owner:secret") == "/owner/"
            auth_any: Any = self.application._auth
            user, user_groups = auth_any._login_ext_with_groups("owner", "secret", None)
            assert "staff" in user_groups
            assert "family" in user_groups
            assert directory.servers[0] == {"connect_timeout": 30.0}
            assert _principal(self, "a(b):secret") == quote("/a(b)/")
            assert _principal(self, "a*:secret", check=401) == ""

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    def test_ldap3_login_groups_user_attribute_invalid_user_format(self) -> None:
        directory = _MockLdap()
        directory.add(OWNER_DN, uid="owner", cn="Forename Surename", userPassword="secret", memberOf=[
            "cn=family,ou=groups,dc=example,dc=com",
            "cn=staff,ou=groups,dc=example,dc=com",
        ])
        self._configure_ldap3(ldap_user_attribute="cn", ldap_groups_attribute="memberOf", ldap_filter="(uid={0})")
        with directory.patch():
            assert _principal(self, "owner:secret") == "/Forename%20Surename/"

        self.configure({"server": {"validate_user_value": "strict"}})
        with directory.patch():
            assert _principal(self, "owner:secret", check=401) == ""

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    @pytest.mark.parametrize("cache_logins", [False, True])
    def test_ldap3_login_cache_preserves_mapped_identity_and_groups(
            self, monkeypatch, cache_logins) -> None:
        directory = _MockLdap()
        directory.add(
            OWNER_DN,
            uid="OwnerAlias",
            cn="owner",
            userPassword="secret",
            memberOf=[
                "cn=family,ou=groups,dc=example,dc=com",
                "cn=staff,ou=groups,dc=example,dc=com",
            ],
        )
        directory.add(
            "uid=ab,ou=people,dc=example,dc=com",
            uid="a(b)",
            cn="a(b)",
            userPassword="secret",
        )
        self._configure_ldap3(
            ldap_user_attribute="cn",
            ldap_groups_attribute="memberOf",
            lc_username="False",
            uc_username="False",
            cache_logins=str(cache_logins),
            cache_successful_logins_max_count="10",
            cache_failed_logins_max_count="10",
            cache_successful_logins_expiry="60",
            cache_failed_logins_expiry="60",
        )

        calendar_path = "/owner/private/"
        storage = self.application._storage
        with storage.acquire_lock("w"):
            storage.create_collection("/owner/")
            storage.create_collection(calendar_path, props={"tag": "VCALENDAR"})

        auth_any: Any = self.application._auth
        verify = auth_any._login_ext_with_groups
        login = auth_any.login
        backend_calls = []
        returned_identities = []

        def record_verification(login_name, password, context):
            backend_calls.append(login_name)
            return verify(login_name, password, context)

        def record_login(login_name, password, context):
            result = login(login_name, password, context)
            returned_identities.append(
                (result[0], set(result[1])))
            return result

        monkeypatch.setattr(
            auth_any, "_login_ext_with_groups", record_verification)
        monkeypatch.setattr(auth_any, "login", record_login)

        with directory.patch():
            # Fresh request: authenticate "OwnerAlias", expose mapped "owner".
            assert _principal(self, "OwnerAlias:secret", path=calendar_path) == "/owner/"
            assert returned_identities == [
                ("owner", {"family", "staff"}),
            ]
            assert backend_calls == ["OwnerAlias"]

            # Same request again: mapping and groups must be preserved.
            assert _principal(self, "OwnerAlias:secret", path=calendar_path) == "/owner/"
            assert returned_identities == [
                ("owner", {"family", "staff"}),
                ("owner", {"family", "staff"}),
            ]
            assert backend_calls == (
                ["OwnerAlias"] if cache_logins else ["OwnerAlias", "OwnerAlias"])

            with storage.acquire_lock("r"):
                assert next(iter(storage.discover("/OwnerAlias/")), None) is None

            assert directory.servers[0] == {"connect_timeout": 30.0}

            # Retain the original LDAP filter-escaping checks.
            assert _principal(self, "a(b):secret") == quote("/a(b)/")
            assert _principal(self, "a*:secret", check=401) == ""

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    def test_ldap3_scalar_attributes_and_group_search(self) -> None:
        directory = _MockLdap(ldap3.OFFLINE_SLAPD_2_4)
        directory.add(OWNER_DN, objectClass="inetOrgPerson", uid="alias", cn="owner", sn="owner",
                      displayName="owner", employeeNumber="ignored", userPassword="secret")
        for name, member in (("family", OWNER_DN), ("other", "uid=other,ou=people,dc=example,dc=com")):
            directory.add("cn=%s,ou=groups,dc=example,dc=com" % name, objectClass="groupOfNames",
                          cn=name, member=member)
        self._configure_ldap3(
            ldap_user_attribute="displayName",
            ldap_groups_attribute="employeeNumber",
            ldap_group_members_attribute="member",
            ldap_group_filter="(objectClass=groupOfNames)",
            ldap_group_base="ou=groups,dc=example,dc=com")
        with directory.patch():
            assert _principal(self, "alias:secret") == "/owner/"
            auth_any: Any = self.application._auth
            user, user_groups = auth_any._login_ext_with_groups("alias", "secret", None)
            assert user_groups == {"family"}

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    def test_ldap3_group_search_failure_keeps_attribute_groups(self) -> None:
        directory = _MockLdap(ldap3.OFFLINE_SLAPD_2_4)
        directory.add(OWNER_DN, objectClass="inetOrgPerson", uid="owner", cn="owner", sn="owner",
                      employeeNumber="staff", userPassword="secret")
        search = directory.connection.search

        def failing_group_search(conn: Any, **kwargs: Any) -> Any:
            if "(member=" in kwargs["search_filter"]:
                raise RuntimeError("group lookup down")
            return search(conn, **kwargs)

        self._configure_ldap3(ldap_groups_attribute="employeeNumber",
                              ldap_group_members_attribute="member",
                              ldap_group_filter="(objectClass=groupOfNames)")
        with directory.patch(), directory.patch_method("search", failing_group_search):
            assert _principal(self, "owner:secret") == "/owner/"
            auth_any: Any = self.application._auth
            user, user_groups = auth_any._login_ext_with_groups("owner", "secret", None)
            assert "staff" in user_groups

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    def test_ldap3_tls_modes_secret_file_and_quirks(self) -> None:
        secret = os.path.join(self.colpath, "ldap.secret")
        with open(secret, "w", encoding="utf-8") as handle:
            handle.write("reader-secret\n")
        ca_file = os.path.join(self.colpath, "ca.pem")
        with open(ca_file, "w", encoding="utf-8") as handle:
            handle.write("not a certificate\n")
        directory = _MockLdap()
        directory.add(OWNER_DN, uid="owner", userPassword="secret")

        self._configure_ldap3(ldap_secret="", ldap_secret_file=secret,
                              ldap_security="tls", ldap_ssl_ca_file=ca_file,
                              ldap_ignore_attribute_create_modify_timestamp="true")
        excluded = ldap3.utils.config._ATTRIBUTES_EXCLUDED_FROM_CHECK
        before = len(excluded)
        try:
            with directory.patch() as start_tls:
                assert _principal(self, "owner:secret") == "/owner/"
            assert directory.servers[-1]["use_ssl"] is True
            assert directory.servers[-1]["tls"].ca_certs_file == ca_file
            assert directory.servers[-1]["tls"].validate == ssl.CERT_REQUIRED
            assert not start_tls.called
            assert "createTimestamp" in excluded
            assert "modifyTimestamp" in excluded
        finally:
            del excluded[before:]

        self._configure_ldap3(ldap_security="starttls", ldap_ssl_verify_mode="OPTIONAL")
        with directory.patch() as start_tls:
            assert _principal(self, "owner:secret") == "/owner/"
        assert directory.servers[-1]["use_ssl"] is False
        assert directory.servers[-1]["tls"].validate == ssl.CERT_OPTIONAL
        assert [call.args[0].user for call in start_tls.call_args_list] == [_MockLdap.reader_dn, OWNER_DN]

        self._configure_ldap3(ldap_uri="ldaps://ldap.example", ldap_security="none",
                              ldap_ssl_verify_mode="NONE")
        with directory.patch():
            assert _principal(self, "owner:secret") == "/owner/"
        assert directory.servers[-1]["use_ssl"] is True

        self._configure_ldap3(ldap_uri="ldapi:///", ldap_ssl_verify_mode="REQUIRED")
        auth_any: Any = self.application._auth
        assert auth_any._ldap_ssl_verify_mode == "NONE"
        # No group base was configured, so the user base is used.
        assert auth_any._ldap_group_base == "ou=people,dc=example,dc=com"
        with directory.patch():
            assert _principal(self, "owner:secret") == "/owner/"

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    def test_ldap3_sni_is_the_hostname_when_the_uri_has_a_port(self) -> None:
        """SNI is the hostname when the LDAP URI has a custom port.

        ldap3.Tls records ``sni``. The mock Server keeps that object, so this
        fails if the port is included or if the argument is dropped.
        """
        directory = _MockLdap()
        directory.add(OWNER_DN, uid="owner", userPassword="secret")
        # No CA file, so the constructor without ca_certs_file runs.
        self._configure_ldap3(
            ldap_uri="ldaps://lldap.example.com:6360",
            ldap_security="tls",
            ldap_ssl_verify_mode="NONE",
            ldap_ssl_ca_file="")
        with directory.patch():
            assert _principal(self, "owner:secret") == "/owner/"
        assert directory.servers
        for kwargs in directory.servers:
            assert kwargs["use_ssl"] is True
            assert kwargs["tls"].sni == "lldap.example.com"

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    def test_ldap3_sni_is_the_hostname_when_a_ca_file_is_set(self) -> None:
        """SNI stays the hostname when a CA file is configured.

        A CA file selects the ldap3.Tls constructor that also takes
        ca_certs_file. The mock Server keeps that object. The hostname
        and the CA file have to be on the same object, including when
        the URI uses a port other than 636.
        """
        ca_file = os.path.join(self.colpath, "ca.pem")
        with open(ca_file, "w", encoding="utf-8") as handle:
            handle.write("not a certificate\n")
        directory = _MockLdap()
        directory.add(OWNER_DN, uid="owner", userPassword="secret")
        self._configure_ldap3(
            ldap_uri="ldaps://lldap.example.com:6360",
            ldap_security="tls",
            ldap_ssl_verify_mode="REQUIRED",
            ldap_ssl_ca_file=ca_file)
        with directory.patch():
            assert _principal(self, "owner:secret") == "/owner/"
        assert directory.servers
        for kwargs in directory.servers:
            assert kwargs["use_ssl"] is True
            assert kwargs["tls"].ca_certs_file == ca_file
            assert kwargs["tls"].sni == "lldap.example.com"

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    def test_ldap3_certificate_warnings(self, caplog) -> None:
        caplog.set_level(logging.WARNING)
        self._configure_ldap3(ldap_security="tls", ldap_ssl_ca_file="")
        assert "Certificate verification not possible" in caplog.text
        caplog.clear()
        self._configure_ldap3(ldap_security="none",
                              ldap_ssl_ca_file=os.path.join(self.colpath, "ca.pem"))
        assert "useless without encrypted" in caplog.text

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    def test_ldap3_login_failures(self, caplog) -> None:
        caplog.set_level(logging.ERROR)
        directory = _MockLdap()
        directory.add(OWNER_DN, uid="owner", userPassword="secret")
        directory.add("uid=twin,ou=people,dc=example,dc=com", uid="twin", userPassword="secret")
        directory.add("uid=twin,ou=staff,ou=people,dc=example,dc=com", uid="twin", userPassword="secret")
        self._configure_ldap3()
        with directory.patch() as start_tls:
            assert _principal(self, "twin:secret", check=401) == ""
            assert _principal(self, "missing:secret", check=401) == ""
            assert _principal(self, "owner:wrong", check=401) == ""

            with directory.patch_method("search", RuntimeError("search down")):
                assert _principal(self, "owner:secret", check=401) == ""
            assert caplog.messages.count("_login3 LDAP search for owner failed: search down") == 1

            with directory.patch_method("unbind", _raise_for_user(RuntimeError("unbind failed"))):
                assert _principal(self, "owner:secret", check=401) == ""

            with patch.object(ldap3, "Connection", side_effect=ldap3.core.exceptions.LDAPSocketOpenError("down")):
                _principal(self, "owner:secret", check=500)
            assert "Unable to reach LDAP server" in caplog.text

            self._configure_ldap3(ldap_security="starttls")
            start_tls.side_effect = _raise_for_user(ldap3.core.exceptions.LDAPStartTLSError("user tls"))
            assert _principal(self, "owner:secret", check=401) == ""

            # The reader connection raises on bind, so the "Unable to read" branch is unreachable.
            self._configure_ldap3(ldap_secret="wrong")
            _principal(self, "owner:secret", check=500)
            assert "invalidCredentials" in caplog.text

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    @pytest.mark.parametrize("failure", starttls_failures)
    def test_ldap3_reader_starttls_failure_is_fatal(self, caplog, failure) -> None:
        """A failed reader StartTLS must not continue into bind() without TLS."""
        caplog.set_level(logging.DEBUG)
        directory = _MockLdap()
        directory.add(OWNER_DN, uid="owner", userPassword="secret")
        self._configure_ldap3(ldap_security="starttls")
        with directory.patch() as start_tls, \
                patch.object(directory.connection, "bind", autospec=True) as bind:
            start_tls.side_effect = _raise_for_reader(failure)
            _principal(self, "owner:secret", check=500)
            assert not any(call.args[0].user == _MockLdap.reader_dn
                           for call in bind.call_args_list)
        assert "StartTLS" in caplog.text

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    def test_ldap3_reader_starttls_not_started_is_fatal(self, caplog) -> None:
        """start_tls() returning False (TLS not started) is not a success."""
        caplog.set_level(logging.ERROR)
        directory = _MockLdap()
        directory.add(OWNER_DN, uid="owner", userPassword="secret")
        self._configure_ldap3(ldap_security="starttls")
        with directory.patch() as start_tls, \
                patch.object(directory.connection, "bind", autospec=True) as bind:
            start_tls.return_value = False
            _principal(self, "owner:secret", check=500)
            bind.assert_not_called()
        assert "StartTLS Error" in caplog.text

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    def test_ldap3_user_starttls_not_started_is_not_a_login(self) -> None:
        """start_tls() returning False for the user bind must not send the password."""
        directory = _MockLdap()
        directory.add(OWNER_DN, uid="owner", userPassword="secret")
        self._configure_ldap3(ldap_security="starttls")
        with directory.patch() as start_tls:
            def side_effect(conn: Any, *args: Any, **kwargs: Any) -> bool:
                return conn.user == _MockLdap.reader_dn
            start_tls.side_effect = side_effect
            assert _principal(self, "owner:secret", check=401) == ""

    @pytest.mark.skipif(skip_ldap is True, reason="Cannot import LDAP module 'ldap'")
    def test_ldap2_login(self, caplog) -> None:
        caplog.set_level(logging.ERROR)
        state = _Ldap2State()
        user_dn = "uid=owner,ou=people,dc=example,dc=com"
        state.passwords[user_dn] = "secret"
        state.user_results = [("owner", (user_dn, {
            "cn": [b"carol"],
            "memberOf": [b"cn=family,ou=groups,dc=example,dc=com",
                         "cn=staff,ou=groups,dc=example,dc=com", "BAD"],
        }))]
        ldap_mod = _install_ldap2(state)
        ldap_auth.Auth._ldap_attributes = []
        modules = {"ldap3": None, "ldap": ldap_mod, "ldap.filter": ldap_mod.filter, "ldap.dn": ldap_mod.dn}
        with patch.dict(sys.modules, modules):
            self.configure({"auth": {
                "type": "ldap",
                "delay": "0.001",
                "ldap_uri": "ldap://ldap.example",
                "ldap_base": "ou=people,dc=example,dc=com",
                "ldap_reader_dn": state.reader_dn,
                "ldap_secret": state.reader_password,
                "ldap_security": "tls",
                "ldap_ssl_verify_mode": "OPTIONAL",
                "ldap_ssl_ca_file": os.path.join(self.colpath, "ca.pem"),
                "ldap_user_attribute": "cn",
                "ldap_groups_attribute": "memberOf",
            }})
        auth_any: Any = self.application._auth
        assert _principal(self, "owner:secret") == "/carol/"
        user, user_groups = auth_any._login_ext_with_groups("owner", "secret", None)
        assert user == "carol"
        assert user_groups == {"staff", "BAD", "cn=family,ou=groups,dc=example,dc=com"}
        conn = state.connections[-1]
        assert conn.started_tls is False
        assert conn.options[ldap_mod.OPT_X_TLS_REQUIRE_CERT] == ldap_mod.OPT_X_TLS_ALLOW
        assert conn.options[ldap_mod.OPT_X_TLS_CACERTFILE] == os.path.join(self.colpath, "ca.pem")
        assert conn.options[ldap_mod.OPT_NETWORK_TIMEOUT] == 30.0
        assert conn.options[ldap_mod.OPT_TIMEOUT] == 30.0
        assert conn.unbound is True

        state.connections.clear()
        with patch.dict(sys.modules, modules):
            self.configure({"auth": {
                "type": "ldap",
                "delay": "0.001",
                "ldap_reader_dn": state.reader_dn,
                "ldap_secret": state.reader_password,
                "ldap_security": "starttls",
                "ldap_group_members_attribute": "member",
                "ldap_group_filter": "(objectClass=groupOfNames)",
                "ldap_group_base": "ou=groups,dc=example,dc=com",
            }})
        state.group_members_attr = "member"
        state.group_results = [
            ("cn=family,ou=groups,dc=example,dc=com", {}),
            ("cn=staff,ou=groups,dc=example,dc=com", {}),
        ]
        state.user_results[0][1][1]["cn"] = ["carol"]
        assert _principal(self, "owner:secret") == "/carol/"
        assert state.connections[-1].started_tls is True
        auth_any = self.application._auth
        user, user_groups = auth_any._login_ext_with_groups("owner", "secret", None)
        assert user == "carol"
        assert user_groups == {"family", "staff"}

        assert _principal(self, "owner:wrong", check=401) == ""
        assert caplog.messages.count("_login2 LDAP bind for owner failed: bad password") == 1
        state.duplicate = True
        assert _principal(self, "owner:secret", check=401) == ""
        state.duplicate = False
        state.search_error = True
        _principal(self, "owner:secret", check=500)
        assert "Invalid LDAP configuration" in caplog.text
        state.search_error = False
        state.group_search_error = True
        _principal(self, "owner:secret", check=500)

    def _configure_imap(self, box: _ImapBox, **auth: str) -> None:
        _ImapBox.current = box
        config = {"type": "imap", "delay": "0.001", "imap_host": "imap.example"}
        config.update(auth)
        self.configure({"auth": config})

    def test_imap_host_config(self) -> None:
        box = _ImapBox()

        # check for invalid port
        logging.info("Try invalid port: 0")
        try:
            self._configure_imap(box, imap_security="starttls", imap_host="imap.example:0",
                                 imap_append_domain="example.com")
        except RuntimeError as e:
            logging.info("Exception: %s", str(e))
        else:
            raise

        # check for invalid port
        logging.info("Try invalid port: 65535")
        try:
            self._configure_imap(box, imap_security="starttls", imap_host="imap.example:65535",
                                 imap_append_domain="example.com")
        except RuntimeError as e:
            logging.info("Exception: %s", str(e))
        else:
            raise

        logging.info("Try valid port")
        self._configure_imap(box, imap_security="starttls", imap_host="imap.example:1143",
                             imap_append_domain="example.com")

        # A bracketed host with no port is what the ']' branch exists for.
        self._configure_imap(box, imap_security="tls", imap_host="[::1]")
        auth_any: Any = self.application._auth
        assert auth_any._host == "::1"
        assert auth_any._port == 993
        # The port after ']' is concatenated back onto the bracketed address.
        self._configure_imap(box, imap_security="starttls", imap_host="[::1]:1143")
        auth_any = self.application._auth
        assert auth_any._host == "::1"
        assert auth_any._port == 1143

        with pytest.raises(RuntimeError, match="unsupported IMAP security"):
            self._configure_imap(box, imap_security="bogus")

    def test_imap_plain_tls_and_login_mechanism(self, caplog) -> None:
        box = _ImapBox()
        self._configure_imap(box, imap_security="tls", imap_append_domain="example.com")
        with patch("radicale.auth.imap.imaplib.IMAP4_SSL", _FakeIMAP), \
                patch("radicale.auth.imap.imaplib.IMAP4", _FakeIMAP):
            assert _principal(self, "owner:secret") == "/owner/"
        conn = box.connections[-1]
        assert conn.secure is True
        assert conn.port == 993
        assert conn.auth_calls == [("PLAIN", b"owner@example.com\x00owner@example.com\x00secret")]
        assert conn.logout_called is True

        box = _ImapBox()
        box.capabilities = ("AUTH=LOGIN",)
        self._configure_imap(box, imap_security="starttls", imap_host="imap.example:1143",
                             imap_append_domain="example.com")
        with patch("radicale.auth.imap.imaplib.IMAP4_SSL", _FakeIMAP), \
                patch("radicale.auth.imap.imaplib.IMAP4", _FakeIMAP):
            assert _principal(self, "owner:secret") == "/owner/"
        conn = box.connections[-1]
        assert conn.secure is False
        assert conn.port == 1143
        assert conn.starttls_called is True
        assert conn.login_calls == [("owner@example.com", "secret")]
        assert conn.logout_called is True

        box = _ImapBox()
        box.capabilities = ("AUTH=PLAIN",)
        caplog.set_level(logging.WARNING)
        self._configure_imap(box, imap_security="none", imap_append_domain="")
        assert "INSECURE" in caplog.text
        with patch("radicale.auth.imap.imaplib.IMAP4_SSL", _FakeIMAP), \
                patch("radicale.auth.imap.imaplib.IMAP4", _FakeIMAP):
            assert _principal(self, "owner:secret") == "/owner/"
        assert box.connections[-1].port == 143
        assert box.connections[-1].secure is False
        assert box.connections[-1].auth_calls == [("PLAIN", b"owner\x00owner\x00secret")]

    def test_imap_failures(self, caplog) -> None:
        caplog.set_level(logging.WARNING)
        box = _ImapBox()
        box.capabilities = ("IMAP4rev1",)
        self._configure_imap(box, imap_security="tls", imap_host="imap.example:1993")
        with patch("radicale.auth.imap.imaplib.IMAP4_SSL", _FakeIMAP), \
                patch("radicale.auth.imap.imaplib.IMAP4", _FakeIMAP):
            assert _principal(self, "owner:secret", check=401) == ""
        assert box.connections[-1].port == 1993
        assert box.connections[-1].auth_calls == []

        box = _ImapBox()
        box.auth_error = imaplib.IMAP4.error("no")
        self._configure_imap(box, imap_security="tls")
        with patch("radicale.auth.imap.imaplib.IMAP4_SSL", _FakeIMAP), \
                patch("radicale.auth.imap.imaplib.IMAP4", _FakeIMAP):
            assert _principal(self, "owner:secret", check=401) == ""
        assert caplog.messages.count("IMAP authentication failed for user 'owner': no") == 1
        assert box.connections[-1].shutdown_called

        box = _ImapBox()
        box.connect_error = OSError("down")
        self._configure_imap(box, imap_security="starttls")
        with patch("radicale.auth.imap.imaplib.IMAP4_SSL", _FakeIMAP), \
                patch("radicale.auth.imap.imaplib.IMAP4", _FakeIMAP):
            assert _principal(self, "owner:secret", check=401) == ""
        assert caplog.messages.count("Failed to communicate with IMAP server imap.example:143: down") == 1

        box = _ImapBox()
        box.connect_error = imaplib.IMAP4.error("banner")
        self._configure_imap(box, imap_security="none")
        with patch("radicale.auth.imap.imaplib.IMAP4_SSL", _FakeIMAP), \
                patch("radicale.auth.imap.imaplib.IMAP4", _FakeIMAP):
            assert _principal(self, "owner:secret", check=401) == ""
        assert caplog.messages.count("Failed to communicate with IMAP server imap.example:143: banner") == 1

        box = _ImapBox()
        box.starttls_error = imaplib.IMAP4.error("tls")
        self._configure_imap(box, imap_security="starttls")
        with patch("radicale.auth.imap.imaplib.IMAP4_SSL", _FakeIMAP), \
                patch("radicale.auth.imap.imaplib.IMAP4", _FakeIMAP):
            assert _principal(self, "owner:secret", check=401) == ""
        assert caplog.messages.count("Failed to communicate with IMAP server imap.example:143: tls") == 1

        box = _ImapBox()
        box.logout_error = imaplib.IMAP4.error("bye")
        self._configure_imap(box, imap_security="tls")
        with patch("radicale.auth.imap.imaplib.IMAP4_SSL", _FakeIMAP), \
                patch("radicale.auth.imap.imaplib.IMAP4", _FakeIMAP):
            assert _principal(self, "owner:secret", check=401) == ""
        assert caplog.messages.count("Failed to communicate with IMAP server imap.example:993: bye") == 1
        assert box.connections[-1].auth_calls

    @pytest.mark.skipif(has_requests is False, reason="No 'requests' module installed")
    def test_oauth2(self, caplog) -> None:
        caplog.set_level(logging.WARNING)
        with pytest.raises(RuntimeError, match="OAuth2 token endpoint"):
            self.configure({"auth": {"type": "oauth2", "oauth2_token_endpoint": ""}})

        calls: list = []

        def fake_post(url, data=None, headers=None, timeout=None):
            calls.append((url, dict(data), dict(headers), timeout))
            mode = calls[-1][1]["username"]
            if mode == "down":
                raise OSError("unreachable")
            if mode == "denied":
                return _OauthResponse(401, {})
            if mode == "token401":
                return _OauthResponse(401, {"access_token": "tok"})
            if mode == "empty":
                return _OauthResponse(200, {"token_type": "bearer"})
            return _OauthResponse(200, {"access_token": "tok"})

        endpoint = "https://auth.example/token"
        with patch("radicale.auth.oauth2.requests.post", fake_post):
            self.configure({"auth": {"type": "oauth2", "delay": "0.001",
                                     "oauth2_token_endpoint": endpoint,
                                     "oauth2_client_id": "radicale",
                                     "oauth2_client_secret": "secret"}})
            assert _principal(self, "owner:secret") == "/owner/"
            assert _principal(self, "empty:secret", check=401) == ""
            assert _principal(self, "denied:secret", check=401) == ""
            assert _principal(self, "token401:secret", check=401) == ""
            assert _principal(self, "down:secret", check=401) == ""
            assert caplog.messages.count(
                "Failed to authenticate against OAuth2 server %s: unreachable" % endpoint) == 1
            self.configure({"auth": {"oauth2_client_secret": ""}})
            assert _principal(self, "owner:secret") == "/owner/"

        url, data, headers, timeout = calls[0]
        assert url == endpoint
        assert timeout == 30.0
        assert data["username"] == "owner"
        assert data["password"] == "secret"
        assert data["grant_type"] == "password"
        assert data["client_id"] == "radicale"
        assert data["client_secret"] == "secret"
        assert headers["Content-Type"] == "application/x-www-form-urlencoded"
        assert "client_secret" not in calls[-1][1]

    def test_imap_server_timeout_config(self) -> None:
        """``server_timeout`` reaches the IMAP client, ``0`` means no timeout."""
        box = _ImapBox()
        with patch("radicale.auth.imap.imaplib.IMAP4_SSL", _FakeIMAP), \
                patch("radicale.auth.imap.imaplib.IMAP4", _FakeIMAP):
            for security in ("tls", "starttls", "none"):
                self._configure_imap(box, imap_security=security, server_timeout="2.5")
                assert _principal(self, "owner:secret") == "/owner/"
                assert box.connections[-1].timeout == 2.5
                self._configure_imap(box, imap_security=security, server_timeout="0")
                assert _principal(self, "owner:secret") == "/owner/"
                assert box.connections[-1].timeout is None

    @pytest.mark.skipif(has_requests is False, reason="No 'requests' module installed")
    def test_oauth2_server_timeout_config(self) -> None:
        """``server_timeout`` reaches the OAuth2 request, ``0`` means no timeout."""
        timeouts: list = []

        def fake_post(url, data=None, headers=None, timeout=None):
            timeouts.append(timeout)
            return _OauthResponse(200, {"access_token": "tok"})

        with patch("radicale.auth.oauth2.requests.post", fake_post):
            for value in ("2.5", "0"):
                self.configure({"auth": {"type": "oauth2", "delay": "0.001",
                                         "oauth2_token_endpoint": "https://auth.example/token",
                                         "server_timeout": value}})
                assert _principal(self, "owner:secret") == "/owner/"
        assert timeouts == [2.5, None]

    def _directory_with_failing_group_search(self, error: BaseException) -> Any:
        directory = _MockLdap(ldap3.OFFLINE_SLAPD_2_4)
        directory.add(OWNER_DN, objectClass="inetOrgPerson", uid="owner", cn="owner", sn="owner",
                      userPassword="secret")
        search = directory.connection.search

        def failing_group_search(conn: Any, **kwargs: Any) -> Any:
            if "(member=" in kwargs["search_filter"]:
                raise error
            return search(conn, **kwargs)

        self._configure_ldap3(ldap_group_members_attribute="member",
                              ldap_group_filter="(objectClass=groupOfNames)")
        self.configure({"server": {"delay_on_error": "0"}})
        return directory, directory.patch_method("search", failing_group_search)

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    @pytest.mark.parametrize("error", communication_errors)
    def test_ldap3_group_search_without_answer_is_not_a_login_without_groups(self, caplog, error) -> None:
        """A group search that gets no answer (e.g. lost connection) fails
        the request instead of dropping the groups."""
        caplog.set_level(logging.ERROR)
        directory, failing_search = self._directory_with_failing_group_search(error)
        with directory.patch(), failing_search:
            assert _principal(self, "owner:secret", check=500) == ""
        assert str(error) in caplog.text

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    @pytest.mark.parametrize("error", answered_errors)
    def test_ldap3_group_search_other_error_keeps_login(self, error) -> None:
        """A group search error that is not a communication error still only costs the groups."""
        directory, failing_search = self._directory_with_failing_group_search(error)
        with directory.patch(), failing_search:
            assert _principal(self, "owner:secret") == "/owner/"

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    @pytest.mark.parametrize("method, at, step", [
        ("start_tls", "reader", "during StartTLS of the reader"),
        ("bind", "reader", "during the bind of the reader"),
        ("search", "(uid=owner)", "during the user search"),
        ("search", "(&(uid=*)(cn=owner))", "during the user search"),
        ("search", "(&(objectClass=groupOfNames)(member=%s))" % OWNER_DN, "during the group search"),
        ("start_tls", "user", "during StartTLS of the user"),
        ("bind", "user", "during the bind of the user")])
    def test_ldap3_timeout_is_a_backend_error(self, caplog, monkeypatch, method, at, step) -> None:
        """A timeout at any step of the login is an error of the backend
        (500), not a failed login: it is not cached, the next login with the
        same credentials asks the server again."""
        directory = _MockLdap(ldap3.OFFLINE_SLAPD_2_4)
        directory.add(OWNER_DN, objectClass="inetOrgPerson", uid="owner", cn="owner", sn="owner",
                      userPassword="secret")
        original = getattr(directory.connection, method)
        silent = [True]

        def may_time_out(conn: Any, *args: Any, **kwargs: Any) -> Any:
            if method == "search":
                hit = kwargs["search_filter"] == at
            else:
                hit = (conn.user == _MockLdap.reader_dn) is (at == "reader")
            if hit and silent:
                raise ldap3_timeouts[0]
            return True if method == "start_tls" else original(conn, *args, **kwargs)

        self._configure_ldap3(ldap_security="starttls", ldap_user_attribute="cn",
                              ldap_group_members_attribute="member",
                              ldap_group_filter="(objectClass=groupOfNames)",
                              cache_logins="True", cache_failed_logins_expiry="60")
        self.configure({"server": {"delay_on_error": "0"}})
        with contextlib.ExitStack() as stack:
            start_tls = stack.enter_context(directory.patch())
            if method == "start_tls":
                start_tls.side_effect = may_time_out
            else:
                stack.enter_context(directory.patch_method(method, may_time_out))
            self._backend_timeout(caplog, monkeypatch, "ldap", step)
            silent.clear()
            assert _principal(self, "owner:secret") == "/owner/"

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    @pytest.mark.parametrize("error", ldap3_timeouts)
    def test_ldap3_timeout_kinds(self, caplog, monkeypatch, error) -> None:
        """What ldap3 raises for a timeout while connecting (also with
        several addresses), sending and receiving is told apart from other
        communication errors (``communication_errors``)."""
        directory = _MockLdap()
        directory.add(OWNER_DN, uid="owner", cn="owner", userPassword="secret")
        self._configure_ldap3()
        self.configure({"server": {"delay_on_error": "0"}})
        connecting = isinstance(error, ldap3.core.exceptions.LDAPSocketOpenError)
        with directory.patch(), self._user_bind_raises(directory, error):
            self._backend_timeout(caplog, monkeypatch, "ldap",
                                  "while connecting" if connecting else "during the bind of the user")

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    def test_ldap3_group_search_response_timeout_is_a_backend_error(self, caplog, monkeypatch) -> None:
        """``LDAPResponseTimeoutError`` is no communication error for ldap3:
        at the group search it must not only cost the groups."""
        error = ldap3.core.exceptions.LDAPResponseTimeoutError("no response from server")
        assert not isinstance(error, ldap3.core.exceptions.LDAPCommunicationError)
        directory, failing_search = self._directory_with_failing_group_search(error)
        with directory.patch(), failing_search:
            self._backend_timeout(caplog, monkeypatch, "ldap", "during the group search")

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    def test_ldap3_reader_starttls_connect_timeout_is_a_backend_error(self, caplog, monkeypatch) -> None:
        """StartTLS of the reader opens the connection: a connect that times
        out there is a timeout while connecting, not "Unable to reach LDAP
        server"."""
        directory = _MockLdap()
        directory.add(OWNER_DN, uid="owner", cn="owner", userPassword="secret")
        self._configure_ldap3(ldap_security="starttls")
        self.configure({"server": {"delay_on_error": "0"}})
        with directory.patch() as start_tls:
            start_tls.side_effect = _raise_for_reader(ldap3_timeouts[2])
            self._backend_timeout(caplog, monkeypatch, "ldap", "while connecting")
        assert "Unable to reach LDAP server" not in caplog.text

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    def test_ldap3_user_unbind_timeout_is_passed_on(self, caplog) -> None:
        """A timeout while the connection of the user is closed, after the
        password was accepted, is passed on as ldap3 raises it, like the one
        of the reader's connection: an error of the backend (500) that does
        not name a step, least of all the bind."""
        caplog.set_level(logging.ERROR)
        directory = _MockLdap()
        directory.add(OWNER_DN, uid="owner", cn="owner", userPassword="secret")
        self._configure_ldap3()
        self.configure({"server": {"delay_on_error": "0"}})
        for who in (_raise_for_reader, _raise_for_user):
            caplog.clear()
            with directory.patch(), directory.patch_method("unbind", who(ldap3_timeouts[1])):
                _principal(self, "owner:secret", check=500)
            errors = [message for message in caplog.messages if "permanent error of backend" in message]
            assert len(errors) == 1
            assert errors[0].startswith(
                "auth/login permanent error of backend 'ldap': 'owner' LDAPSocketSendError(")
            assert "did not answer in time" not in caplog.text
            assert "_login3" not in caplog.text

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    def test_ldap3_user_starttls_handshake_timeout_is_a_backend_error(self, caplog, monkeypatch) -> None:
        """A timeout in the TLS handshake of the user's connection, as ldap3
        raises it, is an error of the backend."""
        directory = _MockLdap()
        directory.add(OWNER_DN, uid="owner", cn="owner", userPassword="secret")
        self._configure_ldap3(ldap_security="starttls")
        self.configure({"server": {"delay_on_error": "0"}})
        error = ldap3.core.exceptions.start_tls_exception_factory(
            socket.timeout("The handshake operation timed out"))(
                "wrap socket error: The handshake operation timed out")
        with directory.patch() as start_tls:
            start_tls.side_effect = _raise_for_user(error)
            self._backend_timeout(caplog, monkeypatch, "ldap", "during StartTLS of the user")

    def _user_bind_raises(self, directory: Any, error: BaseException) -> Any:
        bind = directory.connection.bind

        def failing_user_bind(conn: Any, **kwargs: Any) -> Any:
            if conn.user != _MockLdap.reader_dn:
                raise error
            return bind(conn, **kwargs)

        return directory.patch_method("bind", failing_user_bind)

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    @pytest.mark.parametrize("error", communication_errors)
    def test_ldap3_user_bind_without_answer_is_a_failed_login(self, caplog, error) -> None:
        """A communication error at the user's own bind that is not a timeout
        (e.g. a lost connection) stays a failed login (401) and names the
        reason in an error line."""
        caplog.set_level(logging.ERROR)
        directory = _MockLdap()
        directory.add(OWNER_DN, uid="owner", cn="owner", userPassword="secret")
        self._configure_ldap3()
        with directory.patch(), self._user_bind_raises(directory, error):
            assert _principal(self, "owner:secret", check=401) == ""
        assert caplog.messages.count("_login3 LDAP bind for owner failed: %s" % error) == 1

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    def test_ldap3_user_bind_other_failures_are_no_error_line(self, caplog) -> None:
        """A wrong password, or an error at the user's bind that is not a
        communication error, is a failed login without an error line."""
        caplog.set_level(logging.ERROR)
        directory = _MockLdap()
        directory.add(OWNER_DN, uid="owner", cn="owner", userPassword="secret")
        self._configure_ldap3()
        with directory.patch():
            assert _principal(self, "owner:wrong", check=401) == ""
        error = ldap3.core.exceptions.LDAPInvalidDnError("malformed dn")
        with directory.patch(), self._user_bind_raises(directory, error):
            assert _principal(self, "owner:secret", check=401) == ""
        assert not [message for message in caplog.messages if "_login3" in message]

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    def test_ldap3_user_starttls_failure_is_a_failed_login_with_error_line(self, caplog) -> None:
        """A failed TLS setup of the user's connection that is not a timeout
        stays a failed login (401) and names the reason in an error line."""
        caplog.set_level(logging.ERROR)
        directory = _MockLdap()
        directory.add(OWNER_DN, uid="owner", cn="owner", userPassword="secret")
        self._configure_ldap3(ldap_security="starttls")
        error = ldap3.core.exceptions.LDAPStartTLSError("certificate verify failed")
        with directory.patch() as start_tls:
            start_tls.side_effect = _raise_for_user(error)
            assert _principal(self, "owner:secret", check=401) == ""
        assert caplog.messages.count(
            "_login3 LDAP StartTLS for owner failed: certificate verify failed") == 1

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    def test_ldap3_server_timeout_config(self) -> None:
        """``server_timeout`` reaches the ldap3 server and both connections."""
        directory = _MockLdap()
        directory.add(OWNER_DN, uid="owner", cn="owner", userPassword="secret")
        receive_timeouts: list = []
        connection_init = directory.connection.__init__

        def record(connection: Any, *args: Any, **kwargs: Any) -> None:
            receive_timeouts.append(kwargs.get("receive_timeout"))
            connection_init(connection, *args, **kwargs)

        # ldap3 takes the receive timeout in whole seconds only
        for security in ("none", "tls", "starttls"):
            for value, connect, receive in (("2.5", 2.5, 3), ("3", 3.0, 3), ("0", None, None)):
                self._configure_ldap3(server_timeout=value, ldap_security=security,
                                      ldap_ssl_verify_mode="NONE")
                with directory.patch(), patch.object(directory.connection, "__init__", record):
                    assert _principal(self, "owner:secret") == "/owner/"
                assert directory.servers[-1]["connect_timeout"] == connect
                assert ("tls" in directory.servers[-1]) is (security != "none")
                # reader connection and user connection
                assert receive_timeouts[-2:] == [receive, receive]
                assert all(type(value) is type(receive) for value in receive_timeouts[-2:])

    def _silent_server(self) -> socket.socket:
        """A server that accepts connections and never answers."""
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.bind(("127.0.0.1", 0))
        server.listen(5)
        return server

    def _request_ends(self, login: str, check: int, caplog: Any, reason: str,
                      seconds: float = 1) -> None:
        """The request has to end with ``check`` after waiting ``seconds`` for the
        server, with ``reason`` logged once.

        A request that hangs fails the test, and so do one that fails
        without waiting for the server and one that waits much longer than
        ``seconds`` (the default of ``server_timeout`` is 10 seconds).

        """
        caplog.set_level(logging.ERROR)
        result: list = []

        def run() -> None:
            try:
                result.append(_principal(self, login, check=check))
            except BaseException as e:
                result.append(e)

        thread = threading.Thread(target=run, daemon=True)
        begin = time.monotonic()
        thread.start()
        thread.join(30)
        elapsed = time.monotonic() - begin
        assert not thread.is_alive(), "request is still waiting for the authentication server"
        seen = "after %.3f seconds, log:\n%s" % (elapsed, caplog.text)
        assert result == [""], seen
        # time.monotonic() and the socket timeout use different clocks on some platforms
        assert elapsed >= seconds * 0.9, seen
        assert elapsed < seconds + 8, seen
        assert len([message for message in caplog.messages if reason in message]) == 1, seen

    @pytest.mark.parametrize("security", ["none", "tls", "starttls"])
    def test_imap_server_timeout_silent_server(self, caplog, security) -> None:
        """A silent IMAP server ends the login after ``server_timeout``, as
        error of the backend."""
        with self._silent_server() as server:
            self.configure({"auth": {"type": "imap", "delay": "0.001",
                                     "imap_host": "127.0.0.1:%d" % server.getsockname()[1],
                                     "imap_security": security,
                                     "server_timeout": "1"},
                            "server": {"delay_on_error": "0"}})
            self._request_ends("owner:secret", 500, caplog,
                               "auth/login permanent error of backend 'imap': 'owner' TimeoutError(")
            assert ("IMAP server 127.0.0.1:%d did not answer in time while connecting "
                    "(server_timeout = 1.0): " % server.getsockname()[1]) in caplog.text

    @pytest.mark.parametrize("security, capabilities, silent_at, step", [
        ("starttls", "AUTH=PLAIN", "STARTTLS", "during STARTTLS"),
        ("none", "AUTH=PLAIN", "AUTHENTICATE", "during authentication"),
        ("none", "AUTH=LOGIN", "LOGIN", "during authentication"),
        ("none", "AUTH=PLAIN", "LOGOUT", "during logout")])
    def test_imap_server_timeout_is_a_backend_error(self, caplog, security, capabilities, silent_at, step) -> None:
        """An IMAP server that stops answering at a later step ends the login
        as error of the backend, which is not cached as failed login."""
        with _ImapServer(capabilities) as server:
            self.configure({"auth": {"type": "imap", "delay": "0.001",
                                     "imap_host": "127.0.0.1:%d" % server.port,
                                     "imap_security": security,
                                     "cache_logins": "True",
                                     "cache_failed_logins_expiry": "60",
                                     "server_timeout": "1"},
                            "server": {"delay_on_error": "0"}})
            server.silent_at = silent_at
            self._request_ends("owner:secret", 500, caplog,
                               "auth/login permanent error of backend 'imap': 'owner' TimeoutError(")
            assert ("did not answer in time %s (server_timeout = 1.0): " % step) in caplog.text
            if security == "none":
                server.silent_at = ""
                assert _principal(self, "owner:secret") == "/owner/"
            else:
                # the scripted server cannot do TLS, so no login succeeds
                # with STARTTLS: the next one has to open a connection again
                connections = len(server._connections)
                caplog.clear()
                self._request_ends("owner:secret", 500, caplog,
                                   "auth/login permanent error of backend 'imap': 'owner' TimeoutError(")
                assert len(server._connections) == connections + 1

    @pytest.mark.parametrize("fails, step", [
        ("connect_error", "while connecting"), ("starttls_error", "during STARTTLS"),
        ("auth_error", "during authentication"), ("logout_error", "during logout")])
    @pytest.mark.parametrize("kind", ["socket", "sending", "system"])
    def test_imap_timeout_is_a_backend_error(self, caplog, monkeypatch, fails, step, kind) -> None:
        """A timeout at any step, also the one imaplib turns into
        ``IMAP4.abort`` while sending and the one of the operating system,
        is an error of the backend (500), not a failed login: it is neither
        padded nor cached."""
        error: BaseException = socket.timeout("timed out")
        if kind == "system":
            error = OSError(errno.ETIMEDOUT, "Operation timed out")
        elif kind == "sending":
            # as imaplib.IMAP4._command() does
            try:
                try:
                    raise error
                except OSError as val:
                    raise imaplib.IMAP4.abort("socket error: %s" % val)
            except imaplib.IMAP4.abort as e:
                error = e
        box = _ImapBox()
        setattr(box, fails, error)
        self._configure_imap(box, imap_security="starttls", cache_logins="True",
                             cache_failed_logins_expiry="60")
        self.configure({"server": {"delay_on_error": "0"}})
        with patch("radicale.auth.imap.imaplib.IMAP4_SSL", _FakeIMAP), \
                patch("radicale.auth.imap.imaplib.IMAP4", _FakeIMAP):
            self._backend_timeout(caplog, monkeypatch, "imap", step)
            setattr(box, fails, None)
            assert _principal(self, "owner:secret") == "/owner/"
        # the failed login closes its connection as well
        assert all(connection.shutdown_called for connection in box.connections)

    def test_imap_timeout_without_server_timeout(self, caplog, monkeypatch) -> None:
        """With ``server_timeout = 0`` the operating system can still end a
        connection with a timeout: the message names the value 0."""
        box = _ImapBox()
        box.auth_error = OSError(errno.ETIMEDOUT, "Operation timed out")
        self._configure_imap(box, server_timeout="0")
        self.configure({"server": {"delay_on_error": "0"}})
        with patch("radicale.auth.imap.imaplib.IMAP4_SSL", _FakeIMAP), \
                patch("radicale.auth.imap.imaplib.IMAP4", _FakeIMAP):
            self._backend_timeout(caplog, monkeypatch, "imap", "during authentication")
        assert "did not answer in time during authentication (server_timeout = 0): " in caplog.text

    def test_caused_by_timeout(self) -> None:
        """Which exceptions the backends take for a timeout."""
        assert auth.caused_by_timeout(socket.timeout("timed out"))
        assert auth.caused_by_timeout(TimeoutError("timed out"))
        # the operating system gave up: TimeoutError by its error number,
        # also where a library chose another class
        assert auth.caused_by_timeout(OSError(errno.ETIMEDOUT, "Operation timed out"))
        assert auth.caused_by_timeout(ConnectionError(errno.ETIMEDOUT, "Operation timed out"))
        assert not auth.caused_by_timeout(ConnectionResetError(errno.ECONNRESET, "Connection reset by peer"))
        assert not auth.caused_by_timeout(OSError("timed out"))
        assert not auth.caused_by_timeout(None)
        assert not auth.caused_by_timeout(datetime.datetime(2026, 1, 1))

        # raised from a timeout: the cause is followed, not the context
        error = RuntimeError("wrapped")
        error.__cause__ = socket.timeout("timed out")
        assert auth.caused_by_timeout(error)
        error = RuntimeError("wrapped")
        error.__cause__ = ValueError("cause")
        error.__context__ = socket.timeout("timed out")
        assert not auth.caused_by_timeout(error)
        # raised while a timeout was handled, two levels up
        error, between = RuntimeError("outer"), RuntimeError("between")
        error.__context__, between.__context__ = between, socket.timeout("timed out")
        assert auth.caused_by_timeout(error)
        # ``raise ... from None`` suppresses the context
        error = RuntimeError("suppressed")
        error.__context__ = socket.timeout("timed out")
        error.__suppress_context__ = True
        assert not auth.caused_by_timeout(error)
        # a chain that leads back to itself ends
        error, other = RuntimeError("a"), RuntimeError("b")
        error.__context__, other.__context__ = other, error
        assert not auth.caused_by_timeout(error)

    @pytest.mark.skipif(has_requests is False, reason="No 'requests' module installed")
    @pytest.mark.parametrize("reply", [
        b"",
        b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 23\r\n\r\n{"])
    def test_oauth2_server_timeout_silent_server(self, caplog, monkeypatch, reply) -> None:
        """An OAuth2 server that does not answer, or not completely, ends the
        login after ``server_timeout`` as error of the backend, which is not
        cached as failed login."""
        # requests has to connect to the silent server itself, not to a proxy
        monkeypatch.setenv("NO_PROXY", "127.0.0.1")
        monkeypatch.setenv("no_proxy", "127.0.0.1")
        with _HttpServer(reply) as server:
            self.configure({"auth": {"type": "oauth2", "delay": "0.001",
                                     "oauth2_token_endpoint": "http://127.0.0.1:%d/token" % server.port,
                                     "cache_logins": "True",
                                     "cache_failed_logins_expiry": "60",
                                     "server_timeout": "1"},
                            "server": {"delay_on_error": "0"}})
            self._request_ends("owner:secret", 500, caplog,
                               "auth/login permanent error of backend 'oauth2': 'owner' TimeoutError(")
            assert ("OAuth2 server http://127.0.0.1:%d/token did not answer in time "
                    "during the token request (server_timeout = 1.0): " % server.port) in caplog.text
            server.reply = server.token
            assert _principal(self, "owner:secret") == "/owner/"

    @pytest.mark.skipif(has_requests is False, reason="No 'requests' module installed")
    def test_oauth2_connect_timeout_is_a_backend_error(self, caplog, monkeypatch) -> None:
        """A timeout while connecting is an error of the backend (500), not a
        failed login: it is neither padded nor cached."""
        errors: list = [requests.exceptions.ConnectTimeout("connect timed out")]

        def fake_post(url, data=None, headers=None, timeout=None):
            if errors:
                raise errors.pop()
            return _OauthResponse(200, {"access_token": "tok"})

        with patch("radicale.auth.oauth2.requests.post", fake_post):
            self.configure({"auth": {"type": "oauth2", "delay": "0.001",
                                     "oauth2_token_endpoint": "https://auth.example/token",
                                     "cache_logins": "True",
                                     "cache_failed_logins_expiry": "60"},
                            "server": {"delay_on_error": "0"}})
            self._backend_timeout(caplog, monkeypatch, "oauth2", "while connecting")
            assert _principal(self, "owner:secret") == "/owner/"

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    @pytest.mark.parametrize("uri, security, step", [
        ("ldap", "none", "during the bind of the reader"),
        ("ldaps", "tls", "while connecting"),
        ("ldap", "starttls", "during StartTLS of the reader")])
    def test_ldap3_server_timeout_silent_server(self, caplog, uri, security, step) -> None:
        """A silent LDAP server ends the request after ``server_timeout`` (ldap3)."""
        with self._silent_server() as server:
            self._configure_ldap3(ldap_uri="%s://127.0.0.1:%d" % (uri, server.getsockname()[1]),
                                  ldap_security=security, server_timeout="1")
            self.configure({"server": {"delay_on_error": "0"}})
            self._request_ends("owner:secret", 500, caplog,
                               "auth/login permanent error of backend 'ldap': 'owner' TimeoutError(")
            assert ("LDAP server %s://127.0.0.1:%d did not answer in time %s "
                    "(server_timeout = 1.0): " % (uri, server.getsockname()[1], step)) in caplog.text

    def _ldap_server_stops_answering(self, caplog: Any, answers: int, step: str,
                                     modules: dict) -> None:
        with _LdapServer(answers) as server:
            ldap_auth.Auth._ldap_attributes = []
            with patch.dict(sys.modules, modules):
                self.configure({"auth": {
                    "type": "ldap",
                    "delay": "0.001",
                    "ldap_uri": "ldap://127.0.0.1:%d" % server.port,
                    "ldap_base": "ou=people,dc=example,dc=com",
                    "ldap_reader_dn": _MockLdap.reader_dn,
                    "ldap_secret": _MockLdap.reader_password,
                    "ldap_filter": "(uid={0})",
                    "ldap_group_members_attribute": "member",
                    "ldap_group_filter": "(objectClass=groupOfNames)",
                    "cache_logins": "True",
                    "cache_failed_logins_expiry": "60",
                    "server_timeout": "1"},
                    "server": {"delay_on_error": "0"}})
            self._request_ends("owner:secret", 500, caplog,
                               "auth/login permanent error of backend 'ldap': 'owner' TimeoutError(")
            assert ("LDAP server ldap://127.0.0.1:%d did not answer in time %s "
                    "(server_timeout = 1.0)" % (server.port, step)) in caplog.text
            server.answers = 4
            assert _principal(self, "owner:secret") == "/owner/"

    ldap_steps = [(1, "during the user search"), (2, "during the group search"), (3, "during the bind of the user")]

    @pytest.mark.skipif(skip_ldap3 is True, reason="No LDAP module 'ldap3' found")
    @pytest.mark.parametrize("answers, step", ldap_steps)
    def test_ldap3_server_timeout_is_a_backend_error(self, caplog, answers, step) -> None:
        """An LDAP server that stops answering at a later step ends the login
        as error of the backend, which is not cached as failed login (ldap3)."""
        self._ldap_server_stops_answering(caplog, answers, step, {})

    @pytest.mark.skipif(skip_ldap is True, reason="Cannot import LDAP module 'ldap'")
    @pytest.mark.parametrize("answers, step", [(0, "during the bind of the reader")] + ldap_steps)
    def test_ldap2_server_timeout_is_a_backend_error(self, caplog, answers, step) -> None:
        """An LDAP server that stops answering ends the login as error of the
        backend, which is not cached as failed login (python-ldap)."""
        self._ldap_server_stops_answering(caplog, answers, step, {"ldap3": None})

    @pytest.mark.skipif(skip_ldap is True, reason="Cannot import LDAP module 'ldap'")
    def test_ldap2_server_timeout_silent_server(self, caplog) -> None:
        """A silent LDAP server ends the request after ``server_timeout`` (python-ldap)."""
        with self._silent_server() as server:
            ldap_auth.Auth._ldap_attributes = []
            with patch.dict(sys.modules, {"ldap3": None}):
                self.configure({"auth": {
                    "type": "ldap",
                    "delay": "0.001",
                    "ldap_uri": "ldap://127.0.0.1:%d" % server.getsockname()[1],
                    "ldap_base": "ou=people,dc=example,dc=com",
                    "ldap_reader_dn": _MockLdap.reader_dn,
                    "ldap_secret": _MockLdap.reader_password,
                    "server_timeout": "1"},
                    "server": {"delay_on_error": "0"}})
            self._request_ends("owner:secret", 500, caplog,
                               "auth/login permanent error of backend 'ldap': 'owner' TimeoutError(")
            assert ("LDAP server ldap://127.0.0.1:%d did not answer in time during the bind of the reader "
                    "(server_timeout = 1.0)" % server.getsockname()[1]) in caplog.text

    def test_ldap2_server_timeout_config(self, caplog, monkeypatch) -> None:
        """``server_timeout`` reaches python-ldap, ``0`` sets no timeout, and a
        timeout at any step is an error of the backend (500), not a failed
        login: it is neither padded nor cached."""
        state = _Ldap2State()
        user_dn = "uid=owner,ou=people,dc=example,dc=com"
        state.passwords[user_dn] = "secret"
        state.user_results = [("owner", (user_dn, {"cn": [b"owner"]}))]
        state.group_members_attr = "member"
        ldap_mod = _install_ldap2(state)
        ldap_auth.Auth._ldap_attributes = []
        modules = {"ldap3": None, "ldap": ldap_mod, "ldap.filter": ldap_mod.filter, "ldap.dn": ldap_mod.dn}

        def configure(server_timeout: str, ldap_security: str = "none") -> None:
            with patch.dict(sys.modules, modules):
                self.configure({"auth": {
                    "type": "ldap",
                    "delay": "0.001",
                    "ldap_uri": "ldap://ldap.example",
                    "ldap_base": "ou=people,dc=example,dc=com",
                    "ldap_reader_dn": state.reader_dn,
                    "ldap_secret": state.reader_password,
                    "ldap_security": ldap_security,
                    "ldap_group_members_attribute": "member",
                    "ldap_group_filter": "(objectClass=groupOfNames)",
                    "cache_logins": "True",
                    "cache_successful_logins_expiry": "0",
                    "cache_failed_logins_expiry": "60",
                    "server_timeout": server_timeout},
                    "server": {"delay_on_error": "0"}})

        configure("0")
        assert _principal(self, "owner:secret") == "/owner/"
        assert ldap_mod.OPT_NETWORK_TIMEOUT not in state.connections[-1].options
        assert ldap_mod.OPT_TIMEOUT not in state.connections[-1].options
        configure("2.5")
        assert _principal(self, "owner:secret") == "/owner/"
        assert state.connections[-1].options[ldap_mod.OPT_NETWORK_TIMEOUT] == 2.5
        assert state.connections[-1].options[ldap_mod.OPT_TIMEOUT] == 2.5

        for state.timeout_at, step in (("reader bind", "during the bind of the reader"),
                                       ("search", "during the user search"),
                                       ("group search", "during the group search"),
                                       ("user bind", "during the bind of the user")):
            self._backend_timeout(caplog, monkeypatch, "ldap", step)
            assert "Invalid LDAP configuration" not in caplog.text
        state.timeout_at = ""
        assert _principal(self, "owner:secret") == "/owner/"

        configure("2.5", ldap_security="starttls")
        state.timeout_at = "starttls"
        self._backend_timeout(caplog, monkeypatch, "ldap", "during StartTLS")
        state.timeout_at = ""
        assert _principal(self, "owner:secret") == "/owner/"

        # python-ldap reports a connect that timed out as SERVER_DOWN with the error number
        state.reader_bind_error = ldap_mod.SERVER_DOWN({
            "result": -1, "desc": "Can't contact LDAP server",
            "errno": errno.ETIMEDOUT, "info": "Operation timed out"})
        self._backend_timeout(caplog, monkeypatch, "ldap", "while connecting")
        state.reader_bind_error = ldap_mod.SERVER_DOWN({
            "result": -1, "desc": "Can't contact LDAP server",
            "errno": errno.ECONNREFUSED, "info": "Connection refused"})
        caplog.clear()
        _principal(self, "owner:secret", check=500)
        assert "Invalid LDAP configuration" in caplog.text
        assert "TimeoutError" not in caplog.text

    @pytest.mark.skipif(sys.platform == "win32", reason="Not supported on Windows")
    @pytest.mark.skipif(skip_pam is True, reason="No PAM module found")
    def test_pam(self, caplog) -> None:
        class Pw:
            def __init__(self, uid: int, gid: int) -> None:
                self.pw_uid = uid
                self.pw_gid = gid

        class Gr:
            def __init__(self, name: str, members: list) -> None:
                self.gr_name = name
                self.gr_mem = members

        class GrId:
            def __init__(self, name: str, members: list) -> None:
                self.gr_name = name
                self.gr_mem = members

        users = {"owner": Pw(1, 10), "guest": Pw(2, 10)}
        groups = {10: Gr("users", []), 20: Gr("wheel", ["owner"])}
        calls: list = []

        def getpwnam(name: str) -> Pw:
            if name not in users:
                raise KeyError(name)
            return users[name]

        def getgrgid(gid: int) -> Gr:
            if gid not in groups:
                raise KeyError(gid)
            return groups[gid]

        def getgrnam(name: str) -> Gr:
            for gid in groups:
                if name == groups[gid].gr_name:
                    return groups[gid]
            else:
                raise KeyError(name)

        def getgrouplist(name: str, gid: int) -> set[int]:
            gid_list: set = set([])
            for gid in groups:
                if name in groups[gid].gr_mem:
                    gid_list.add(gid)
            return gid_list

        def authenticate(login: str, password: str, service: str = "") -> bool:
            calls.append((login, password, service))
            return password == "secret"

        with patch("radicale.auth.pam.pwd.getpwnam", getpwnam), \
                patch("radicale.auth.pam.grp.getgrgid", getgrgid), \
                patch("radicale.auth.pam.grp.getgrnam", getgrnam), \
                patch("radicale.auth.pam.os.getgrouplist", getgrouplist), \
                patch.object(pam, "authenticate", authenticate):
            self.configure({"auth": {"type": "pam", "delay": "0.001", "pam_service": "radicale"},
                            "group": {"type": "from_auth"}})
            auth_any: Any = self.application._auth
            caplog.set_level(logging.WARNING)
            assert auth_any._login_ext_with_groups(None, "secret", None) == auth.NO_LOGIN_NO_GROUPS
            assert "requires non-empty user" in caplog.text
            caplog.clear()
            assert auth_any._login_ext_with_groups("owner", None, None) == auth.NO_LOGIN_NO_GROUPS
            assert "requires non-empty password" in caplog.text
            assert _principal(self, "missing:secret", check=401) == ""
            assert _principal(self, "owner:secret") == "/owner/"
            assert ("owner", "secret", "radicale") in calls

            logging.debug("** check for 'owner' having user_groups 'users'")
            user, user_groups = auth_any._login_ext_with_groups("owner", "secret", None)
            logging.debug("* user=%r user_groups=%r", user, user_groups)
            assert user == "owner"
            assert "users" in user_groups
            assert "wheel" in user_groups

            logging.debug("** reconfigure for PAM group_membership 'wheel'")
            self.configure({"auth": {"pam_group_membership": "wheel"}})
            assert _principal(self, "owner:secret") == "/owner/"
            user, user_groups = auth_any._login_ext_with_groups("owner", "secret", None)
            logging.debug("* user=%r user_groups=%r", user, user_groups)
            assert "users" in user_groups
            assert "wheel" in user_groups

            logging.debug("** check for 'guest' having user_groups 'users'")
            user, user_groups = auth_any._login_ext_with_groups("guest", "secret", None)
            logging.debug("* user=%r user_groups=%r", user, user_groups)
            assert "users" in user_groups
            assert "wheel" not in user_groups

            assert _principal(self, "guest:secret", check=401) == ""
            assert _principal(self, "owner:wrong", check=401) == ""

            self.configure({"auth": {"pam_group_membership": "absent"}})
            assert _principal(self, "owner:secret", check=401) == ""

            groups.pop(10)
            self.configure({"auth": {"pam_group_membership": ""}})
            assert _principal(self, "owner:secret", check=401) == ""

            # Primary membership is not stored in gr_mem.
            users["alice"] = Pw(10, 20)
            users["bob"] = Pw(11, 10)
            groups[10] = Gr("users", [])
            groups[20] = Gr("calendars", ["bob"])
            self.configure({"auth": {"pam_group_membership": "calendars"}})
            auth_any = self.application._auth
            user, user_groups = auth_any._login_ext_with_groups("alice", "secret", None)
            assert (user, user_groups) == ("alice", {"calendars"})
            user, user_groups = auth_any._login_ext_with_groups("bob", "secret", None)
            assert (user, user_groups) == ("bob", {"users", "calendars"})

    @pytest.mark.skipif(sys.platform == "win32", reason="Not supported on Windows")
    def test_pam_missing_module(self) -> None:
        with patch.dict(sys.modules, {"pam": None}):
            with pytest.raises(ModuleNotFoundError, match="PAM authentication requires the Python pam module"):
                self.configure({"auth": {"type": "pam"}})


class _OauthResponse:
    def __init__(self, status: int, body: dict) -> None:
        self.status_code = status
        self._body = body

    def json(self) -> dict:
        return self._body
