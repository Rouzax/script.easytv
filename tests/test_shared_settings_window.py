"""The Shared settings window: what it lists, previews and writes."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from resources.lib.data import settings_sync as ss
from resources.lib.data import shared_settings_view as view
from resources.lib.data.shared_db import Device
from resources.lib.ui import shared_settings_model as model
from resources.lib.ui import shared_settings_window as win

_ROOT = Path(__file__).resolve().parent.parent
_PO = (_ROOT / "resources/language/resource.language.en_gb/strings.po").read_text(encoding="utf-8")
_STRINGS = {int(i): t for i, t in re.findall(r'msgctxt "#(\d+)"\nmsgid "(.*)"', _PO)}


def text(string_id: int) -> str:
    """The English text, so a missing string fails the test."""
    return _STRINGS[string_id]


LABELS = view.load_labels(str(_ROOT / "resources/settings.xml"), text)
ME, DEN, BED = "box-me", "box-den", "box-bed"


def _device(box_id, name, *groups):
    return Device(box_id, name, frozenset(groups))


# --- labels -----------------------------------------------------------------

def test_every_synced_setting_has_a_name():
    for sid in ss.SYNCED_IDS:
        assert LABELS[sid].name, sid


def test_options_carry_their_labels():
    assert LABELS["theme"].options == {"0": "Golden Hour", "1": "Ultraviolet", "2": "Ember",
                                       "3": "Nightfall"}


@pytest.mark.parametrize("sid, value, shown", [
    ("theme", "3", "Nightfall"),
    ("length", "12", "12"),
    ("sort_reverse", "true", "On"),
    ("sort_reverse", "false", "Off"),
    ("selection", "{'5': 'A', '7': 'B'}", "2 shows"),
    ("selection", "{'5': 'A'}", "1 shows"),
    ("selection", "{}", "None"),
    ("guided_preset_genres", '["Drama", "Sci-Fi"]', "Drama, Sci-Fi"),
    ("guided_preset_genres", "none", "None"),
    ("theme", None, "-"),
])
def test_values_are_shown_as_the_settings_screen_does(sid, value, shown):
    if sid == "selection" and shown == "1 shows":
        shown = "1 show"
    assert model.describe(sid, value, LABELS, text) == shown


# --- rows -------------------------------------------------------------------

def test_rows_list_every_group_in_order():
    rows = model.group_rows(["tracking", "look"], [], ME, LABELS, text)
    assert [r.group for r in rows] == list(ss.GROUPS)
    assert [r.state for r in rows] == ["Always shared", "On", "Off", "Off", "Off", "Off", "Off"]
    assert rows[1].name == "Look and episode list"
    assert rows[1].settings.startswith("Theme, View style, Sort by")


def test_rows_name_other_devices_with_the_group_on():
    devices = [_device(BED, "Bedroom", "tracking"), _device(DEN, "Den", "tracking", "look"),
               _device(ME, "Here", "tracking", "look")]
    rows = model.group_rows(["tracking"], devices, ME, LABELS, text)
    assert rows[0].others == "Also on: Bedroom, Den"
    assert rows[1].others == "Also on: Den"
    assert rows[2].others == "No other device shares this"


def test_rows_without_database_do_not_claim_there_are_no_devices():
    rows = model.group_rows(["tracking"], None, ME, LABELS, text)
    assert {r.others for r in rows} == {""}


# --- preview ----------------------------------------------------------------

LOCAL = {"theme": "0", "view_style": "1", "sort_by": "1", "sort_reverse": "false",
         "limit_shows": "false", "window_length": "10"}


def test_preview_lists_only_differences_with_option_labels():
    shared = {"theme": ("3", 5), "view_style": ("1", 6), "sort_reverse": ("true", 7)}
    assert model.preview("look", shared, LOCAL, LABELS, text) == [
        model.ChangeLine("Theme", "Golden Hour", "Nightfall"),
        model.ChangeLine("Reverse sort order", "Off", "On")]


def test_preview_skips_invalid_rows():
    shared = {"theme": ("9", 5), "window_length": ("0", 6), "sort_by": (None, 7)}
    assert model.preview("look", shared, LOCAL, LABELS, text) == []


def test_preview_says_what_changes_in_a_show_list():
    line, = model.preview("filter", {"selection": ("{'1': 'A', '3': 'C', '4': 'D'}", 5)},
                          {"selection": "{'1': 'A', '2': 'B'}"}, LABELS, text)
    assert line.before == "2 shows"
    assert line.after == "3 shows (2 added, 1 removed)"


def test_preview_ignores_settings_of_other_groups():
    assert model.preview("look", {"length": ("9", 5)}, LOCAL, LABELS, text) == []


def _change(group="look", active=("tracking",), shared=None, local=LOCAL, elsewhere=True):
    return model.change_for(group, list(active), shared, elsewhere, local, LABELS, text)


def test_turning_on_shows_the_differences():
    change = _change(shared={"theme": ("3", 5)})
    assert change.turn_on is True and change.action == "Turn on"
    assert change.columns == ("This device now", "After turning on")
    assert [line.name for line in change.lines] == ["Theme"]


def test_preview_with_no_shared_rows_says_this_device_seeds():
    change = _change(shared={})
    assert change.turn_on is True
    assert "This device's settings become the shared ones" in change.message
    assert len(change.lines) == len(ss.GROUPS["look"])
    assert change.columns == ("This device now", "")


def test_preview_of_rows_nobody_uses_any_more_says_this_device_seeds():
    change = _change(shared={"theme": ("3", 5)}, elsewhere=False)
    assert "This device's settings become the shared ones" in change.message
    assert change.lines[0] == model.ChangeLine("Theme", "Golden Hour", "")


def test_shared_elsewhere_looks_at_other_devices_only():
    devices = [_device(ME, "Here", "look"), _device(DEN, "Den", "tracking")]
    assert model.shared_elsewhere("look", devices, ME) is False
    assert model.shared_elsewhere("tracking", devices, ME) is True


def test_turning_on_without_differences_says_so():
    change = _change(shared={k: (v, 3) for k, v in LOCAL.items()})
    assert "already match" in change.message and change.lines == [] and change.turn_on is True


def test_turning_off_says_the_values_stay():
    change = _change(active=("tracking", "look"), shared={"theme": ("3", 5)})
    assert change.turn_on is False and change.action == "Turn off"
    assert "keeps its current settings" in change.message


def test_tracking_cannot_be_turned_off():
    change = _change(group="tracking", shared={}, local={"random_order_shows": "{'5': 'A'}",
                                                         "include_positioned_specials": "true"})
    assert change.turn_on is None and change.action == ""
    assert [line.before for line in change.lines] == ["1 show", "On"]


@pytest.mark.parametrize("active", [("tracking",), ("tracking", "look")])
def test_without_database_a_group_offers_no_changes(active):
    change = _change(active=active, shared=None)
    assert change.turn_on is None and change.action == ""
    assert "reach the shared database" in change.message


# --- status line ------------------------------------------------------------

@pytest.mark.parametrize("state, checked, waiting, reachable, shown", [
    ("ok", "21:04", 0, True, "Connected, last checked 21:04"),
    ("ok", "21:04", 0, False, "Can't reach the shared database"),
    ("unreachable", "21:04", 0, True, "Can't reach the shared database"),
    ("waiting", "21:04", 2, True,
     "A received change waits until settings screens and videos are closed"),
    ("", "", 0, True, "Settings sync is starting"),
])
def test_status_line_texts(state, checked, waiting, reachable, shown):
    line = model.status_line(state, checked, waiting, reachable, text)
    assert line.startswith(shown)


# --- reading the database ---------------------------------------------------

def _storage(monkeypatch, db):
    from resources.lib.data.storage import SharedDatabaseStorage
    storage = MagicMock(spec=SharedDatabaseStorage)
    storage.db = db
    monkeypatch.setattr(view, "get_storage", lambda: storage)


def test_reads_return_none_when_the_database_is_unreachable(monkeypatch):
    monkeypatch.setattr(view, "get_storage", MagicMock())  # fell back to local storage
    assert view.read_devices() is None and view.read_group("look") is None
    db = MagicMock()
    db.is_available.return_value = False
    _storage(monkeypatch, db)
    assert view.read_devices() is None
    db.is_available.return_value = True
    db.get_devices.side_effect = OSError("gone")
    db.get_setting_rows.side_effect = OSError("gone")
    assert view.read_devices() is None and view.read_group("look") is None


def test_a_failed_read_does_not_keep_the_local_fallback(monkeypatch):
    # get_storage() keeps what it found first: without a reset, a window
    # opened during an outage would never look at the database again.
    reset = MagicMock()
    monkeypatch.setattr(view, "get_storage", MagicMock())
    monkeypatch.setattr(view, "reset_storage", reset)
    assert view.read_devices() is None
    reset.assert_called_once()
    reset.reset_mock()
    _storage(monkeypatch, MagicMock())
    view.read_devices()
    reset.assert_not_called()


def test_read_group_asks_for_the_groups_settings(monkeypatch):
    db = MagicMock()
    db.get_setting_rows.return_value = {"theme": ("1", 3)}
    _storage(monkeypatch, db)
    assert view.read_group("look") == {"theme": ("1", 3)}
    db.get_setting_rows.assert_called_once_with("script.easytv", ss.GROUPS["look"], 0)


# --- the window -------------------------------------------------------------

class _Kodi:
    """The settings, the Home window and the database one window sees."""

    def __init__(self, monkeypatch, **settings):
        self.settings = dict(LOCAL, **settings)
        self.home = {"EasyTV.Sync.State": "ok", "EasyTV.Sync.Checked": "21:04",
                     "EasyTV.Sync.Waiting": "0", "EasyTV.Sync.Groups": "tracking"}
        self.shared = {"theme": ("3", 5)}
        self.devices = [_device(DEN, "Den", "tracking", "look")]
        self.writes = []
        self.shown = []
        self.confirm = True
        self.service_joins = True
        home = MagicMock()
        home.getProperty.side_effect = lambda k: self.home.get(k, "")
        monkeypatch.setattr(win.xbmcgui, "Window", lambda _id: home)
        monkeypatch.setattr(win, "fresh_addon", lambda *_a: self._addon())
        monkeypatch.setattr(win, "lang", text)
        monkeypatch.setattr(win, "read_group", lambda _g: self.shared)
        monkeypatch.setattr(win, "read_devices", lambda: self.devices)
        monkeypatch.setattr(win, "_ask", self._ask)
        self.slept = 0
        monkeypatch.setattr(win.xbmc, "sleep", self._sleep)

    def _sleep(self, ms):
        self.slept += ms

    def _ask(self, change):
        self.shown.append(change)
        return self.confirm

    def _addon(self):
        addon = MagicMock()
        addon.getSetting.side_effect = lambda k: self.settings.get(k, "")

        def write(key, value):
            self.writes.append((key, value))
            self.settings[key] = value
            if self.service_joins:
                self.home["EasyTV.Sync.Groups"] = ",".join(ss.active_groups(self._addon()))
        addon.setSetting.side_effect = write
        return addon


@pytest.fixture
def kodi(monkeypatch):
    return _Kodi(monkeypatch)


def _choose(group):
    return win.change_group(group, LABELS)


def test_turn_on_writes_only_the_switch(kodi):
    _choose("look")
    assert kodi.shown[0].lines == [model.ChangeLine("Theme", "Golden Hour", "Nightfall")]
    assert kodi.writes == [("sync_group_look", "true")]


def test_turn_off_asks_first_and_writes_only_the_switch(kodi):
    kodi.settings["sync_group_look"] = "true"
    _choose("look")
    assert kodi.shown[0].turn_on is False
    assert kodi.writes == [("sync_group_look", "false")]


@pytest.mark.parametrize("on", ["true", "false"])
def test_cancel_writes_nothing(kodi, on):
    kodi.settings["sync_group_look"] = on
    kodi.confirm = False
    _choose("look")
    assert kodi.writes == []


def test_window_without_database_offers_no_changes(kodi):
    kodi.shared = None
    _choose("look")
    assert kodi.shown[0].turn_on is None
    assert kodi.writes == []


def test_window_whose_device_list_is_unreadable_offers_no_changes(kodi):
    kodi.devices = None
    _choose("look")
    assert kodi.shown[0].turn_on is None


def test_tracking_never_writes(kodi):
    _choose("tracking")
    assert kodi.writes == []


def test_waits_until_the_service_took_the_switch(kodi):
    # A second switch written while the service still applies the first
    # group's values would save an old copy of the settings over them.
    kodi.service_joins = False
    done_after = 600
    real = kodi._sleep

    def sleep(ms):
        real(ms)
        if kodi.slept >= done_after:
            kodi.home["EasyTV.Sync.Groups"] = "tracking,look"
    win.xbmc.sleep = sleep
    _choose("look")
    assert done_after <= kodi.slept < win.JOIN_WAIT_MS


def test_status_line_follows_the_service_while_the_window_is_open(kodi):
    # Opened right after sync was switched on, the service is still starting.
    window = win.SharedSettingsWindow("x.xml", "")
    shown = {}
    window.setProperty = shown.__setitem__
    kodi.home["EasyTV.Sync.State"] = ""
    window.update_status()
    assert shown["EasyTV.Shared.Status"] == "Settings sync is starting"
    kodi.home["EasyTV.Sync.State"] = "ok"
    window.update_status()
    assert shown["EasyTV.Shared.Status"] == "Connected, last checked 21:04"


def _window(kodi):
    window = win.SharedSettingsWindow("x.xml", "")
    window.labels = LABELS
    window.shown = {}
    window.setProperty = window.shown.__setitem__
    rows = MagicMock()
    rows.getSelectedPosition.return_value = 1
    rows.getSelectedItem.return_value.getProperty.return_value = "look"
    window.getControl = lambda _id: rows
    window.setFocusId = lambda _id: None
    return window


def test_window_opened_in_an_outage_recovers_by_itself(kodi):
    devices, kodi.devices = kodi.devices, None
    window = _window(kodi)
    closed = win.threading.Event()
    window.onInit()
    assert window.shown["EasyTV.Shared.Status"].startswith("Can't reach")
    kodi.devices = devices
    # No connection attempts while the service says the database is down.
    kodi.home["EasyTV.Sync.State"] = "unreachable"
    window.recover(closed)
    assert window.shown["EasyTV.Shared.Status"].startswith("Can't reach")
    kodi.home["EasyTV.Sync.State"] = "ok"
    window.recover(closed)
    assert window.shown["EasyTV.Shared.Status"] == "Connected, last checked 21:04"


def test_recovery_only_reads_when_needed(kodi, monkeypatch):
    window = _window(kodi)
    window.onInit()
    read = MagicMock(return_value=None)
    monkeypatch.setattr(win, "read_devices", read)
    window.recover(win.threading.Event())  # the database was reachable
    read.assert_not_called()


def test_window_says_it_is_busy_while_the_service_takes_the_switch(kodi, monkeypatch):
    monkeypatch.setattr(win.ui, "publish_theme", lambda: None)
    kodi.service_joins = False
    window = _window(kodi)
    window.onInit()
    during = []
    real = kodi._sleep

    def sleep(ms):
        real(ms)
        window.update_status()  # the status thread goes on meanwhile
        during.append(window.shown["EasyTV.Shared.Status"])
        kodi.home["EasyTV.Sync.Groups"] = "tracking,look"
    win.xbmc.sleep = sleep
    window.onClick(win.LIST)
    assert during == ["Applying the change..."]
    assert window.shown["EasyTV.Shared.Status"] == "Connected, last checked 21:04"


def test_gives_up_waiting_for_a_service_that_does_not_answer(kodi):
    kodi.service_joins = False
    _choose("look")
    assert win.JOIN_WAIT_MS <= kodi.slept <= win.JOIN_WAIT_MS + 1000


# --- settings and entry point -------------------------------------------------

def _setting(sid, name="settings.xml"):
    root = ET.parse(_ROOT / "resources" / name).getroot()
    return next((s for s in root.iter("setting") if s.get("id") == sid), None)


def test_shared_settings_action_hidden_without_sync():
    action = _setting("shared_settings")
    assert action is not None and action.get("type") == "action" and action.get("help")
    assert action.findtext("data") == "RunScript(script.easytv,shared_settings)"
    assert action.findtext("control/close") == "true"
    dependency = action.find("dependencies/dependency")
    assert dependency is not None
    assert (dependency.get("type"), dependency.get("setting"), dependency.text) == (
        "visible", "multi_instance_sync", "true")
    assert _setting("shared_settings", "settings_clone.xml") is None


def test_mode_closes_open_dialogs_first_and_reopens_the_settings(monkeypatch):
    # An open add-on information screen keeps an old copy of the settings:
    # it would hold back the join, and could save over the switch.
    from resources.lib.ui import main
    order = []
    monkeypatch.setattr(main.xbmc, "executebuiltin", lambda cmd, *a: order.append(cmd))
    monkeypatch.setattr(win, "show_shared_settings", lambda: order.append("window"))
    addon = MagicMock()
    addon.getAddonInfo.return_value = "script.easytv"
    main._handle_special_modes("shared_settings", addon, MagicMock())
    assert order[0] == "Dialog.Close(all,true)" and order[1] == "window"
    assert "Addon.OpenSettings(script.easytv)" in order[2]
