"""The debug log setting takes effect without restarting the service."""
from __future__ import annotations

import pytest

from resources.lib import utils
from resources.lib.utils import StructuredLogger


@pytest.fixture
def logger_state(monkeypatch, tmp_path):
    for name, value in (("_initialized", True), ("_debug_enabled", False),
                        ("_log_file", None), ("_log_file_path", None),
                        ("_log_file_size", 0), ("_addon_id", "script.easytv")):
        monkeypatch.setattr(StructuredLogger, name, value)
    monkeypatch.setattr(utils.xbmcvfs, "translatePath", lambda _p: str(tmp_path) + "/")
    monkeypatch.setattr(utils.xbmcvfs, "exists", lambda p: __import__("os").path.exists(p))
    monkeypatch.setattr(utils.xbmc, "log", lambda *_a: None)
    yield tmp_path
    if StructuredLogger._log_file is not None:
        StructuredLogger._log_file.close()
        StructuredLogger._log_file = None


def _log_text(tmp_path):
    path = tmp_path / "easytv.log"
    return path.read_text(encoding="utf-8") if path.exists() else ""


def test_turning_debug_on_opens_the_log_file(logger_state):
    StructuredLogger.set_debug_enabled(True)
    utils.get_logger("test").debug("after toggle", n=1)
    assert "after toggle" in _log_text(logger_state)


def test_turning_debug_off_closes_the_log_file(logger_state):
    StructuredLogger.set_debug_enabled(True)
    log = utils.get_logger("test")
    StructuredLogger.set_debug_enabled(False)
    assert StructuredLogger._log_file is None
    log.debug("hidden")
    log.info("also not in the file", event="t.info")
    assert "hidden" not in _log_text(logger_state)
    assert "also not in the file" not in _log_text(logger_state)


def test_setting_the_same_value_keeps_the_open_file(logger_state):
    StructuredLogger.set_debug_enabled(True)
    first = StructuredLogger._log_file
    StructuredLogger.set_debug_enabled(True)
    assert StructuredLogger._log_file is first


def test_daemon_applies_the_setting_on_reload(monkeypatch):
    from unittest.mock import MagicMock

    from resources.lib.service import daemon as daemon_mod
    from tests.test_scan_cooldown import _make_daemon

    d = _make_daemon()
    d._window.getProperty.return_value = ''  # no settings-sync write in progress
    d._settings.maintainsmartplaylist = True
    d._settings.include_positioned_specials = False
    new_settings = MagicMock(keep_logs=True, maintainsmartplaylist=True,
                             include_positioned_specials=False)
    monkeypatch.setattr(daemon_mod, "load_settings", lambda **_k: new_settings)
    monkeypatch.setattr(daemon_mod, "get_bool_setting", lambda _k: False)
    applied = []
    monkeypatch.setattr(daemon_mod.StructuredLogger, "set_debug_enabled",
                        lambda enabled: applied.append(enabled))

    d._on_settings_changed()

    assert applied == [True]
