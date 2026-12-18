# This file is part of Radicale - CalDAV and CardDAV server
# Copyright © 2019 Unrud <unrud@outlook.com>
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

import os
import shutil
import tempfile
from configparser import RawConfigParser
from typing import List, Tuple

import pytest

from radicale import config, types
from radicale.tests.helpers import DefaultEncodingOpen, configuration_to_dict


class TestConfig:
    """Test the configuration."""

    colpath: str

    def setup_method(self) -> None:
        self.colpath = tempfile.mkdtemp()

    def teardown_method(self) -> None:
        shutil.rmtree(self.colpath)

    def _write_config(self, config_dict: types.CONFIG, name: str) -> str:
        parser = RawConfigParser()
        parser.read_dict(config_dict)
        config_path = os.path.join(self.colpath, name)
        with open(config_path, "w", encoding="utf-8") as f:
            parser.write(f)
        return config_path

    def test_parse_compound_paths(self) -> None:
        assert len(config.parse_compound_paths()) == 0
        assert len(config.parse_compound_paths("")) == 0
        assert len(config.parse_compound_paths(None, "")) == 0
        assert len(config.parse_compound_paths("config", "")) == 0
        assert len(config.parse_compound_paths("config", None)) == 1

        assert len(config.parse_compound_paths(os.pathsep.join(["", ""]))) == 0
        assert len(config.parse_compound_paths(os.pathsep.join([
            "", "config", ""]))) == 1

        paths = config.parse_compound_paths(os.pathsep.join([
            "config1", "?config2", "config3"]))
        assert len(paths) == 3
        for i, (name, ignore_if_missing) in enumerate([
                ("config1", False), ("config2", True), ("config3", False)]):
            assert os.path.isabs(paths[i][0])
            assert os.path.basename(paths[i][0]) == name
            assert paths[i][1] is ignore_if_missing

    @pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
    def test_load_utf8(self, monkeypatch: pytest.MonkeyPatch,
                       encoding: str) -> None:
        folder = os.path.join(self.colpath, "Łukasz ✨")
        config_path = os.path.join(self.colpath, "config")
        with open(config_path, "wb") as f:
            f.write(("[storage]\nfilesystem_folder = %s\n" % folder
                     ).encode(encoding))
        # Simulate a legacy locale encoding such as cp1252 or cp949
        open_ = DefaultEncodingOpen("cp1252")
        monkeypatch.setattr(config, "open", open_, raising=False)
        configuration = config.load([(config_path, False)])
        assert open_.calls == 1
        assert configuration.get("storage", "filesystem_folder") == folder

    def test_load_empty(self) -> None:
        config_path = self._write_config({}, "config")
        config.load([(config_path, False)])

    def test_load_full(self) -> None:
        config_path = self._write_config(
            configuration_to_dict(config.load()), "config")
        config.load([(config_path, False)])

    def test_load_missing(self) -> None:
        config_path = os.path.join(self.colpath, "does_not_exist")
        config.load([(config_path, True)])
        with pytest.raises(Exception) as exc_info:
            config.load([(config_path, False)])
        e = exc_info.value
        assert "Failed to load config file %r" % config_path in str(e)

    def test_load_multiple(self) -> None:
        config_path1 = self._write_config({
            "server": {"hosts": "192.0.2.1:1111"}}, "config1")
        config_path2 = self._write_config({
            "server": {"max_connections": 1111}}, "config2")
        configuration = config.load([(config_path1, False),
                                     (config_path2, False)])
        server_hosts: List[Tuple[str, int]] = configuration.get(
            "server", "hosts")
        assert len(server_hosts) == 1
        assert server_hosts[0] == ("192.0.2.1", 1111)
        assert configuration.get("server", "max_connections") == 1111

    def test_copy(self) -> None:
        configuration1 = config.load()
        configuration1.update({"server": {"max_connections": "1111"}}, "test")
        configuration2 = configuration1.copy()
        configuration2.update({"server": {"max_connections": "1112"}}, "test")
        assert configuration1.get("server", "max_connections") == 1111
        assert configuration2.get("server", "max_connections") == 1112

    def test_server_type(self) -> None:
        configuration = config.load()
        assert configuration.get("server", "type") == "builtin"
        configuration.update({"server": {"type": "hypercorn"}}, "test")
        assert configuration.get("server", "type") == "hypercorn"
        # the value is a name, not a token to match exactly
        configuration.update({"server": {"type": " HYPERCORN "}}, "test")
        assert configuration.get("server", "type") == "hypercorn"

    def test_invalid_server_type(self) -> None:
        configuration = config.load()
        with pytest.raises(Exception) as exc_info:
            configuration.update({"server": {"type": "nginx"}}, "test")
        e = exc_info.value
        assert "unsupported server type: 'nginx'" in str(e)
        assert "builtin|hypercorn|cheroot" in str(e)

    @pytest.mark.parametrize("option", [
        "validate_user_value", "validate_path_value"])
    def test_validate_value_no_unicode(self, option: str) -> None:
        configuration = config.load()
        configuration.update({"server": {option: "no-unicode"}}, "test")
        assert configuration.get("server", option) == "no-unicode"
        # former spelling is an alias
        configuration.update({"server": {option: "unicode-none"}}, "test")
        assert configuration.get("server", option) == "no-unicode"
        with pytest.raises(Exception) as exc_info:
            configuration.update({"server": {option: "unicode"}}, "test")
        assert "unsupported validation type: 'unicode'" in str(exc_info.value)

    def test_sharing_permit_create_map(self) -> None:
        configuration = config.load()
        assert configuration.get("sharing", "permit_create_map") == "false"
        for value, expected in (("True", "true"), (" self ", "self"), ("FALSE", "false")):
            configuration.update({"sharing": {"permit_create_map": value}}, "test")
            assert configuration.get("sharing", "permit_create_map") == expected

    def test_invalid_sharing_permit_create_map(self) -> None:
        configuration = config.load()
        with pytest.raises(Exception) as exc_info:
            configuration.update({"sharing": {"permit_create_map": "yes"}}, "test")
        e = exc_info.value
        assert "unsupported value: 'yes'" in str(e)
        assert "true|self|false" in str(e)

    def test_invalid_section(self) -> None:
        configuration = config.load()
        with pytest.raises(Exception) as exc_info:
            configuration.update({"does_not_exist": {"x": "x"}}, "test")
        e = exc_info.value
        assert "Invalid section 'does_not_exist'" in str(e)

    def test_invalid_option(self) -> None:
        configuration = config.load()
        with pytest.raises(Exception) as exc_info:
            configuration.update({"server": {"x": "x"}}, "test")
        e = exc_info.value
        assert "Invalid option 'x'" in str(e)
        assert "section 'server'" in str(e)

    def test_invalid_option_plugin(self) -> None:
        configuration = config.load()
        with pytest.raises(Exception) as exc_info:
            configuration.update({"auth": {"x": "x"}}, "test")
        e = exc_info.value
        assert "Invalid option 'x'" in str(e)
        assert "section 'auth'" in str(e)

    def test_invalid_value(self) -> None:
        configuration = config.load()
        with pytest.raises(Exception) as exc_info:
            configuration.update({"server": {"max_connections": "x"}}, "test")
        e = exc_info.value
        assert "Invalid positive_int" in str(e)
        assert "option 'max_connections" in str(e)
        assert "section 'server" in str(e)
        assert "'x'" in str(e)

    def test_auth_server_timeout(self) -> None:
        configuration = config.load()
        for value, expected in (("0", 0.0), ("2.5", 2.5), ("86400", 86400.0)):
            configuration.update({"auth": {"server_timeout": value}}, "test")
            assert configuration.get("auth", "server_timeout") == expected
        for value in ("-1", "86401", "1e10", "inf", "nan", "x"):
            with pytest.raises(Exception) as exc_info:
                configuration.update({"auth": {"server_timeout": value}}, "test")
            e = exc_info.value
            assert ("Invalid auth_server_timeout value for option 'server_timeout' "
                    "in section 'auth' in test: %r" % value) in str(e)
        assert configuration.get("auth", "server_timeout") == 86400.0

    def test_privileged(self) -> None:
        configuration = config.load()
        configuration.update({"server": {"_internal_server": "True"}},
                             "test", privileged=True)
        with pytest.raises(Exception) as exc_info:
            configuration.update(
                {"server": {"_internal_server": "True"}}, "test")
        e = exc_info.value
        assert "Invalid option '_internal_server'" in str(e)

    def test_plugin_schema(self) -> None:
        plugin_schema: types.CONFIG_SCHEMA = {
            "auth": {"new_option": {"value": "False", "type": bool}}}
        configuration = config.load()
        configuration.update({"auth": {"type": "new_plugin"}}, "test")
        plugin_configuration = configuration.copy(plugin_schema)
        assert plugin_configuration.get("auth", "new_option") is False
        configuration.update({"auth": {"new_option": "True"}}, "test")
        plugin_configuration = configuration.copy(plugin_schema)
        assert plugin_configuration.get("auth", "new_option") is True

    def test_plugin_schema_duplicate_option(self) -> None:
        plugin_schema: types.CONFIG_SCHEMA = {
            "auth": {"type": {"value": "False", "type": bool}}}
        configuration = config.load()
        with pytest.raises(Exception) as exc_info:
            configuration.copy(plugin_schema)
        e = exc_info.value
        assert "option already exists in 'auth': 'type'" in str(e)

    def test_plugin_schema_invalid(self) -> None:
        # `[server]` is a type-selecting section since `[server] type` exists, so a plain one is the
        # example now: a plugin schema is only copied onto a section that selects one
        plugin_schema: types.CONFIG_SCHEMA = {
            "encoding": {"new_option": {"value": "False", "type": bool}}}
        configuration = config.load()
        with pytest.raises(Exception) as exc_info:
            configuration.copy(plugin_schema)
        e = exc_info.value
        assert "not a plugin section: 'encoding" in str(e)

    def test_plugin_schema_option_invalid(self) -> None:
        plugin_schema: types.CONFIG_SCHEMA = {"auth": {}}
        configuration = config.load()
        configuration.update({"auth": {"type": "new_plugin",
                                       "new_option": False}}, "test")
        with pytest.raises(Exception) as exc_info:
            configuration.copy(plugin_schema)
        e = exc_info.value
        assert "Invalid option 'new_option'" in str(e)
        assert "section 'auth'" in str(e)
