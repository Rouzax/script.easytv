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
