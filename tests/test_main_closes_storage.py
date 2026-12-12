"""EasyTV's script closes its database connection when it ends."""
import sys
from unittest.mock import MagicMock

import pytest

from resources.lib.data import storage
from resources.lib.ui import main


@pytest.mark.parametrize("outcome", [None, SystemExit(), RuntimeError("boom")])
@pytest.mark.parametrize("argv", [["default.py"], ["default.py", "shared_settings"]])
def test_connection_is_closed_however_the_script_ends(monkeypatch, outcome, argv):
    # Kodi keeps a script's open connection until Kodi itself exits, with the
    # last read's transaction and its table locks.
    db = MagicMock()
    monkeypatch.setattr(storage, "_storage_instance", storage.SharedDatabaseStorage(db))
    monkeypatch.setattr(sys, "argv", argv)
    monkeypatch.setattr(main, "parse_version", MagicMock())
    monkeypatch.setattr(main, "_check_service_running", lambda _w: True)
    monkeypatch.setattr(main, "_handle_version_mismatch", lambda *_a: True)
    run = MagicMock(side_effect=outcome)
    monkeypatch.setattr(main, "main_entry", run)
    monkeypatch.setattr(main, "_handle_special_modes", run)
    main.main()
    run.assert_called_once()
    db.close.assert_called_once()


@pytest.mark.parametrize("outcome", [None, SystemExit(), RuntimeError("boom")])
@pytest.mark.parametrize("addon_id, marked", [("script.easytv.kids", True),
                                              ("script.easytv", False)])
def test_a_clone_is_marked_running_until_its_script_ends(monkeypatch, outcome, addon_id,
                                                          marked):
    # An update from the Shared settings window must not swap a running clone.
    from resources.lib.ui import clone_install
    seen = []
    addon = MagicMock()
    addon.getAddonInfo.side_effect = lambda key: addon_id if key == "id" else "1.0.0"
    monkeypatch.setattr(main.xbmcaddon, "Addon", lambda *a: addon)
    monkeypatch.setattr(sys, "argv", ["default.py"])
    monkeypatch.setattr(main, "parse_version", MagicMock())
    monkeypatch.setattr(main, "_check_service_running", lambda _w: True)
    monkeypatch.setattr(main, "_handle_version_mismatch", lambda *_a: True)
    home = {}
    window = MagicMock()
    window.getProperty.side_effect = lambda k: home.get(k, "")
    window.setProperty.side_effect = home.__setitem__
    window.clearProperty.side_effect = lambda k: home.pop(k, None)
    monkeypatch.setattr(clone_install, "_home", lambda: window)

    def run(*_a):
        seen.append(clone_install.is_clone_running(addon_id))
        if outcome:
            raise outcome
    monkeypatch.setattr(main, "main_entry", run)
    main.main()
    assert seen == [marked]
    assert not clone_install.is_clone_running(addon_id)
