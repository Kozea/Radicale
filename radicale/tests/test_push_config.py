# This file is part of Radicale - CalDAV and CardDAV server
# Copyright © 2026 dimac-h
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
Tests for the ``[push]`` configuration and the ``Push`` facade.

"""

import importlib.machinery
import importlib.util
import logging

import pytest

from radicale import push
from radicale.push import vapid
from radicale.tests import BaseTest
from radicale.tests.helpers import skip_without_hard_links

_real_find_spec = importlib.util.find_spec


def _hide(monkeypatch: pytest.MonkeyPatch, *missing: str) -> None:
    """Report the push modules as present except for ``missing``.

    Independent of what is really installed. Relies on radicale.push calling
    importlib.util.find_spec through the module attribute.
    """
    def find_spec(name, *args, **kwargs):
        if name in push.REQUIRED_MODULES:
            return None if name in missing else importlib.machinery.ModuleSpec(
                name, None)
        return _real_find_spec(name, *args, **kwargs)
    monkeypatch.setattr(importlib.util, "find_spec", find_spec)


def _pretend_present(monkeypatch: pytest.MonkeyPatch) -> None:
    # Only the configuration logic is under test, not the key.
    _hide(monkeypatch)
    monkeypatch.setattr(vapid.VapidKeys, "load_or_create",
                        classmethod(lambda cls, folder: object()))


def _clamp_warnings(caplog: pytest.LogCaptureFixture) -> list:
    return [r for r in caplog.records if r.levelno == logging.WARNING
            and "max_lifetime" in r.getMessage()]


class TestPushConfig(BaseTest):
    """Test the ``[push]`` section."""

    @pytest.mark.parametrize("hidden", [
        ("pywebpush",), ("py_vapid",), ("pywebpush", "py_vapid")])
    def test_default_is_auto_and_off_without_libraries(
            self, hidden: tuple, monkeypatch: pytest.MonkeyPatch,
            caplog: pytest.LogCaptureFixture) -> None:
        _hide(monkeypatch, *hidden)
        with caplog.at_level(logging.WARNING, logger="radicale"):
            self.configure({})
        assert self.configuration.get("push", "enabled") == "auto"
        assert self.application._push.enabled is False
        assert not [r for r in caplog.records if r.levelno >= logging.ERROR]

    @pytest.mark.parametrize("hidden", [
        ("pywebpush",), ("py_vapid",), ("pywebpush", "py_vapid")])
    def test_true_without_libraries_logs_error_and_disables(
            self, hidden: tuple, monkeypatch: pytest.MonkeyPatch,
            caplog: pytest.LogCaptureFixture) -> None:
        _hide(monkeypatch, *hidden)
        with caplog.at_level(logging.ERROR, logger="radicale"):
            self.configure({"push": {"enabled": "true"}})
        assert self.application._push.enabled is False
        errors = [r.getMessage() for r in caplog.records
                  if r.levelno >= logging.ERROR]
        assert len(errors) == 1
        assert "[push]" in errors[0]
        assert "Python 3.9" in errors[0] and "auto or false" in errors[0]
        for name in push.REQUIRED_MODULES:
            assert (name in errors[0]) == (name in hidden)

    @pytest.mark.parametrize("hidden", [
        ("pywebpush",), ("py_vapid",), ("pywebpush", "py_vapid")])
    def test_false_without_libraries_is_off_without_error(
            self, hidden: tuple, monkeypatch: pytest.MonkeyPatch,
            caplog: pytest.LogCaptureFixture) -> None:
        _hide(monkeypatch, *hidden)
        with caplog.at_level(logging.WARNING, logger="radicale"):
            self.configure({"push": {"enabled": "false"}})
        assert self.application._push.enabled is False
        assert not [r for r in caplog.records if r.levelno >= logging.ERROR]

    @pytest.mark.parametrize("value,expected", [
        (" True ", True), ("TRUE", True), ("Auto", True),
        ("FALSE", False), (" false ", False)])
    def test_enabled_value_is_normalised(
            self, value: str, expected: bool,
            monkeypatch: pytest.MonkeyPatch) -> None:
        _pretend_present(monkeypatch)
        self.configure({"push": {"enabled": value}})
        assert self.application._push.enabled is expected
        stored = self.configuration.get("push", "enabled")
        assert stored == value.strip().lower()

    def test_auto_with_libraries_is_on(
            self, monkeypatch: pytest.MonkeyPatch) -> None:
        _pretend_present(monkeypatch)
        self.configure({})
        assert self.application._push.enabled is True

    def test_true_with_libraries_is_on(
            self, monkeypatch: pytest.MonkeyPatch,
            caplog: pytest.LogCaptureFixture) -> None:
        _pretend_present(monkeypatch)
        with caplog.at_level(logging.ERROR, logger="radicale"):
            self.configure({"push": {"enabled": "true"}})
        assert self.application._push.enabled is True
        assert not [r for r in caplog.records if r.levelno >= logging.ERROR]

    def test_false_disables_with_libraries(
            self, monkeypatch: pytest.MonkeyPatch) -> None:
        _pretend_present(monkeypatch)
        self.configure({"push": {"enabled": "false"}})
        assert self.application._push.enabled is False

    def test_auto_in_real_environment(self) -> None:
        pytest.importorskip("pywebpush")
        pytest.importorskip("py_vapid")
        skip_without_hard_links()
        self.configure({})
        assert self.application._push.enabled is True

    def test_invalid_enabled_value_is_config_error(self) -> None:
        with pytest.raises(RuntimeError) as exc_info:
            self.configure({"push": {"enabled": "maybe"}})
        assert "enabled" in str(exc_info.value)

    def test_max_lifetime_below_three_days_clamped_with_warning(
            self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger="radicale"):
            self.configure({"push": {"max_lifetime": "3600"}})
        assert self.application._push.max_lifetime == 259200
        warnings = _clamp_warnings(caplog)
        assert len(warnings) == 1
        message = warnings[0].getMessage()
        assert "[push]" in message
        assert "3600" in message and "259200" in message

    @pytest.mark.parametrize("value", ["259200", "2592000"])
    def test_max_lifetime_at_or_above_minimum_kept(
            self, value: str, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger="radicale"):
            self.configure({"push": {"max_lifetime": value}})
        assert self.application._push.max_lifetime == int(value)
        assert not _clamp_warnings(caplog)

    def test_defaults(self) -> None:
        self.configure({})
        pushed = self.application._push
        assert pushed.max_lifetime == 2592000
        assert pushed.merge_delay == 5.0
        assert isinstance(pushed.merge_delay, float)
        assert pushed.subject == "https://radicale.org"
        assert pushed.allow_private_targets is False

    def test_non_default_values(self) -> None:
        self.configure({"push": {
            "subject": "https://example.org/contact",
            "merge_delay": "2.5", "allow_private_targets": "true"}})
        pushed = self.application._push
        assert pushed.subject == "https://example.org/contact"
        assert pushed.merge_delay == 2.5
        assert pushed.allow_private_targets is True

    @pytest.mark.parametrize("option,value", [
        ("max_lifetime", "-1"), ("max_lifetime", "soon"),
        ("merge_delay", "later"), ("merge_delay", "-1"),
        ("allow_private_targets", "maybe")])
    def test_invalid_values_are_config_errors(
            self, option: str, value: str) -> None:
        with pytest.raises(RuntimeError) as exc_info:
            self.configure({"push": {option: value}})
        assert option in str(exc_info.value)

    def test_application_passes_storage_and_rights(self) -> None:
        self.configure({})
        pushed = self.application._push
        assert pushed._storage is self.application._storage
        assert pushed._rights is self.application._rights
