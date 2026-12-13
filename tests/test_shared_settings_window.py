"""The Shared settings window: what it lists, previews and writes."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from resources.lib.data import clones as clones_mod
from resources.lib.data import settings_sync as ss
from resources.lib.data import shared_settings_view as view
from resources.lib.data.clones import Clone
from resources.lib.data.shared_db import Device
from resources.lib.ui import clone_install
from resources.lib.ui import shared_settings_model as model
from resources.lib.ui import shared_settings_window as win

_ROOT = Path(__file__).resolve().parent.parent
_PO = (_ROOT / "resources/language/resource.language.en_gb/strings.po").read_text(encoding="utf-8")
_STRINGS = {int(i): t for i, t in re.findall(r'msgctxt "#(\d+)"\nmsgid "(.*)"', _PO)}


def text(string_id: int) -> str:
    """The English text, so a missing string fails the test."""
    return _STRINGS[string_id]


LABELS = view.load_labels(str(_ROOT / "resources/settings.xml"), text)
CLONE_LABELS = view.load_labels(str(_ROOT / "resources/settings_clone.xml"), text, ss.CLONE_KEYS)
ME, DEN, BED = "box-me", "box-den", "box-bed"
KIDS, NEWS = "script.easytv.kids", "script.easytv.news"


def _device(box_id, name, *groups, clones=None):
    return Device(box_id, name, frozenset(groups), clones or {})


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
    assert model.preview(ss.GROUPS["look"], shared, LOCAL, LABELS, text) == [
        model.ChangeLine("Theme", "Golden Hour", "Nightfall"),
        model.ChangeLine("Reverse sort order", "Off", "On")]


def test_preview_skips_invalid_rows():
    shared = {"theme": ("9", 5), "window_length": ("0", 6), "sort_by": (None, 7)}
    assert model.preview(ss.GROUPS["look"], shared, LOCAL, LABELS, text) == []


def test_preview_says_what_changes_in_a_show_list():
    line, = model.preview(ss.GROUPS["filter"], {"selection": ("{'1': 'A', '3': 'C', '4': 'D'}", 5)},
                          {"selection": "{'1': 'A', '2': 'B'}"}, LABELS, text)
    assert line.before == "2 shows"
    assert line.after == "3 shows (2 added, 1 removed)"


def test_preview_ignores_settings_of_other_groups():
    assert model.preview(ss.GROUPS["look"], {"length": ("9", 5)}, LOCAL, LABELS, text) == []


def _change(group="look", active=("tracking",), shared=None, local=LOCAL, elsewhere=True):
    return model.change_for(text(ss.GROUP_NAME_IDS[group]), ss.GROUPS[group], shared, local,
                            LABELS, text, is_on=group in active, elsewhere=elsewhere,
                            always_on=group == ss.TRACKING)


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
    assert view.read_devices() is None and view.read_rows("script.easytv", ["theme"]) is None
    db = MagicMock()
    db.is_available.return_value = False
    _storage(monkeypatch, db)
    assert view.read_devices() is None
    db.is_available.return_value = True
    db.get_devices.side_effect = OSError("gone")
    db.get_setting_rows.side_effect = OSError("gone")
    assert view.read_devices() is None and view.read_rows("script.easytv", ["theme"]) is None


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


def test_a_window_read_ends_its_transaction(monkeypatch):
    db = MagicMock()
    order = []
    db.get_setting_rows.side_effect = lambda *a: order.append("read") or {}
    db.get_devices.side_effect = lambda: order.append("read") or []
    db.end_read.side_effect = lambda: order.append("end")
    _storage(monkeypatch, db)
    view.read_rows(KIDS, ss.CLONE_KEYS)
    view.read_devices()
    assert order == ["read", "end", "read", "end"]


def test_a_failed_read_logs_its_own_error(monkeypatch):
    # After a broken connection the commit fails too; its empty error
    # must not replace the cause in the log.
    db = MagicMock()
    db.get_devices.side_effect = ConnectionError("server has gone away")
    db.end_read.side_effect = RuntimeError("(0, '')")
    _storage(monkeypatch, db)
    log = MagicMock()
    monkeypatch.setattr(view, "log", log)
    assert view.read_devices() is None
    assert "gone away" in log.warning.call_args.kwargs["error"]


def test_read_rows_asks_for_the_addons_settings(monkeypatch):
    db = MagicMock()
    db.get_setting_rows.return_value = {"theme": ("1", 3)}
    _storage(monkeypatch, db)
    assert view.read_rows(KIDS, ss.CLONE_KEYS) == {"theme": ("1", 3)}
    db.get_setting_rows.assert_called_once_with(KIDS, ss.CLONE_KEYS, 0)


# --- the window -------------------------------------------------------------

class _Kodi:
    """The settings, the Home window and the database one window sees."""

    def __init__(self, monkeypatch, **settings):
        self.settings = dict(LOCAL, **settings)
        self.home = {"EasyTV.Sync.State": "ok", "EasyTV.Sync.Checked": "21:04",
                     "EasyTV.Sync.Waiting": "0", "EasyTV.Sync.Groups": "tracking",
                     "EasyTV.Sync.ClonesReady": "true"}
        self.shared = {"theme": ("3", 5)}
        self.devices = [_device(DEN, "Den", "tracking", "look")]
        self.writes = []
        self.shown = []
        self.clones = []
        self.avail = {}
        self.clone_settings = {}
        self.clone_shared = {}
        self.clone_reads = []
        self.confirm = True
        self.service_joins = True
        home = MagicMock()
        home.getProperty.side_effect = lambda k: self.home.get(k, "")
        monkeypatch.setattr(win.xbmcgui, "Window", lambda _id: home)
        monkeypatch.setattr(win, "fresh_addon",
                            lambda addon_id=None: self._clone(addon_id) if addon_id else self._addon())
        monkeypatch.setattr(win, "lang", text)
        monkeypatch.setattr(win, "read_rows", lambda addon_id, _keys: (
            self.shared if addon_id == "script.easytv" else self.clone_shared.get(addon_id, {})))
        monkeypatch.setattr(win, "installed_clones", lambda: list(self.clones))
        # The shared_clones write happens in data/clones.
        monkeypatch.setattr(clones_mod, "fresh_addon", win.fresh_addon)
        monkeypatch.setattr(clones_mod, "installed_clones", lambda: list(self.clones))
        monkeypatch.setattr(win, "availability",
                            lambda addon_id, _version: self.avail.get(addon_id, "ready"))
        monkeypatch.setattr(win, "_main_version", lambda: "1.12.0")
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
                self.home["EasyTV.Sync.Clones"] = ",".join(ss.shared_clone_ids(self._addon()))
        addon.setSetting.side_effect = write
        return addon

    def _clone(self, addon_id):
        addon = MagicMock()

        def read(key):
            self.clone_reads.append((addon_id, key))
            return self.clone_settings.get(addon_id, {}).get(key, "")
        addon.getSetting.side_effect = read
        return addon

    def add_clone(self, addon_id, name, **settings):
        self.clones.append(Clone(addon_id, name, "1.12.0"))
        self.clone_settings[addon_id] = dict(LOCAL, **settings)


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
    assert done_after <= kodi.slept < clone_install.JOIN_WAIT_MS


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
    assert clone_install.JOIN_WAIT_MS <= kodi.slept <= clone_install.JOIN_WAIT_MS + 1000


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


# --- clones -----------------------------------------------------------------

def _clone_rows(avail=None, shared=(), devices=(), clones=None):
    clones = clones or [Clone(KIDS, "Kids", "1.12.0"), Clone(NEWS, "News", "1.12.0")]
    return model.clone_rows(clones, avail or {}, list(shared),
                            None if devices is None else list(devices), ME, text)


def test_launch_group_row_says_what_it_does():
    rows = model.group_rows(["tracking"], [], ME, LABELS, text)
    launch = next(r for r in rows if r.group == "launch")
    assert launch.name == "When I open EasyTV"
    assert launch.settings == "Show the episode list, play a random playlist, or ask"


def test_clone_rows_show_name_state_and_what_they_share():
    rows = _clone_rows(shared=[KIDS])
    assert [(r.group, r.name, r.state) for r in rows] == [(KIDS, "Kids", "On"), (NEWS, "News", "Off")]
    assert rows[0].settings == ("All of this copy's settings, except playlist files, whether to ask "
                                "for a playlist, its icon and debug logging")


def test_clone_row_names_other_devices():
    devices = [_device(DEN, "Den", "tracking", clones={KIDS: "Kids"}),
               _device(ME, "Here", "tracking", clones={KIDS: "Kids"})]
    rows = _clone_rows(devices=devices)
    assert rows[0].others == "Also on: Den"
    assert rows[1].others == "No other device shares this"
    assert {r.others for r in _clone_rows(devices=None)} == {""}


def test_clone_that_is_not_ready_says_why():
    rows = _clone_rows(avail={KIDS: "other_version", NEWS: "disabled"}, shared=[KIDS])
    assert [r.state for r in rows] == ["Update first", "Disabled"]


def test_shared_elsewhere_looks_at_groups_and_clones():
    devices = [_device(DEN, "Den", "look", clones={KIDS: "Kids"})]
    assert model.shared_elsewhere("look", devices, ME) is True
    assert model.shared_elsewhere(KIDS, devices, ME) is True
    assert model.shared_elsewhere(NEWS, devices, ME) is False


def _clone_change(reason="ready", is_on=False, shared=None, elsewhere=True, local=LOCAL):
    return model.clone_change("Kids", reason, is_on, shared, elsewhere, local, CLONE_LABELS, text)


def test_preview_says_other_devices_share_the_clone():
    change = _clone_change(shared={"theme": ("3", 5)})
    assert change.heading == "Kids" and change.turn_on is True
    assert change.message.startswith("Your other devices already share this copy.")
    assert change.lines == [model.ChangeLine("Theme", "Golden Hour", "Nightfall")]


def test_clone_preview_lists_only_differences():
    change = _clone_change(shared={"theme": ("0", 5), "sort_reverse": ("true", 6),
                                   "length": ("bad", 7)})
    assert [line.name for line in change.lines] == ["Reverse sort order"]


def test_clone_nobody_shares_yet_offers_to_seed():
    change = _clone_change(shared={}, elsewhere=False)
    assert change.message.startswith("No other device shares this copy.")
    assert change.turn_on is True and change.lines


def test_clone_that_is_not_ready_offers_no_turn_on():
    for reason, start in (("other_version", "This copy is from another EasyTV version."),
                          ("disabled", "This copy is disabled in Kodi.")):
        change = _clone_change(reason, local={})
        assert change.message.startswith(start)
        assert change.turn_on is None and change.lines == []


def test_shared_clone_that_is_not_ready_can_be_turned_off():
    change = _clone_change("disabled", is_on=True, local={})
    assert change.turn_on is False and change.action == "Turn off"


def test_clone_without_database_offers_no_turn_on():
    assert _clone_change(shared=None).turn_on is None
    assert _clone_change(is_on=True, shared=None).turn_on is None


def test_window_without_clones_is_unchanged(kodi):
    window = _window(kodi)
    window.onInit()
    items = window.getControl(win.LIST).addItems.call_args.args[0]
    assert len(items) == len(ss.GROUPS) + 1  # and the Settings heading


def test_clones_are_listed_after_the_groups(kodi, monkeypatch):
    added = []
    monkeypatch.setattr(win.xbmcgui, "ListItem", lambda name: _item(added, name))
    kodi.add_clone(KIDS, "Kids")
    window = _window(kodi)
    window.onInit()
    names = [i.name for i in added[-(len(ss.GROUPS) + 3):]]
    assert names[-1] == "Kids"
    assert names[1:-2] == [text(ss.GROUP_NAME_IDS[g]) for g in ss.GROUPS]
    assert added[-1].props["group"] == KIDS


def test_a_part_starts_with_its_heading_row():
    rows = model.headed(model.group_rows(["tracking"], [], ME, LABELS, text), "Settings")
    assert (rows[0].name, rows[0].heading, rows[0].group) == ("Settings", "Settings", "")
    assert [r.heading for r in rows[1:]] == [""] * len(ss.GROUPS)
    assert model.headed([], "Settings") == []


def test_each_part_of_the_list_has_a_heading(kodi, monkeypatch):
    kodi.add_clone(KIDS, "Kids")
    kodi.devices = [_device(DEN, "Den", "tracking", clones={KIDS: "Kids", NEWS: "News"})]
    _, added = _listed(kodi, monkeypatch)
    rows = added[-(len(ss.GROUPS) + 5):]
    names = [i.name for i in rows]
    first = text(ss.GROUP_NAME_IDS[next(iter(ss.GROUPS))])
    assert names[:2] == [text(32945), first]
    assert names[-4:] == [text(32946), "Kids", text(32947), "News"]
    assert [i.props["heading"] for i in rows if i.props["heading"]] == [
        text(32945), text(32946), text(32947)]


def test_a_part_without_rows_has_no_heading(kodi, monkeypatch):
    kodi.devices = []
    _, added = _listed(kodi, monkeypatch)
    rows = added[-(len(ss.GROUPS) + 1):]
    assert [i.props["heading"] for i in rows if i.props["heading"]] == [text(32945)]


# Settings heading, two groups, Copies heading, one clone.
HEADINGS = [True, False, False, True, False]


def test_moving_down_onto_a_heading_goes_to_the_row_below():
    assert model.past_heading(HEADINGS, 3, up=False) == 4


def test_moving_up_onto_a_heading_goes_to_the_row_above():
    assert model.past_heading(HEADINGS, 3, up=True) == 2


def test_moving_up_onto_the_top_heading_leaves_the_list():
    assert model.past_heading(HEADINGS, 0, up=True) is None


def test_a_row_that_is_no_heading_stays_selected():
    assert model.past_heading(HEADINGS, 2, up=True) == 2


def test_the_list_never_opens_on_a_heading():
    assert model.past_heading(HEADINGS, 0, up=False) == 1


def test_a_heading_cannot_be_selected_with_a_click(kodi):
    window = _window(kodi)
    window.onInit()
    window.getControl(win.LIST).getSelectedItem.return_value.getProperty.return_value = ""
    window.onClick(win.LIST)
    assert kodi.shown == []


def test_moving_onto_a_heading_skips_it(kodi, monkeypatch):
    window = _window(kodi)
    window.onInit()
    rows = window.getControl(win.LIST)
    rows.getSelectedPosition.return_value = 0
    focus = []
    window.setFocusId = focus.append
    window.getFocusId = lambda: win.LIST
    window.onAction(_action(win.ACTION_MOVE_UP))
    assert focus == [win.CLOSE]
    rows.selectItem.assert_called_with(1)


def test_moving_up_under_a_heading_scrolls_the_heading_into_view(kodi):
    window = _window(kodi)
    window.onInit()
    rows = window.getControl(win.LIST)
    rows.getSelectedPosition.return_value = 1
    rows.selectItem.reset_mock()
    window.getFocusId = lambda: win.LIST
    window.onAction(_action(win.ACTION_MOVE_UP))
    assert [c.args for c in rows.selectItem.call_args_list] == [(0,), (1,)]


def _action(action_id):
    action = MagicMock()
    action.getId.return_value = action_id
    return action


def _item(added, name):
    item = MagicMock()
    item.name = name
    item.props = {}
    item.setProperty.side_effect = item.props.__setitem__
    added.append(item)
    return item


def _choose_clone(addon_id=KIDS, name="Kids"):
    return win.change_clone(addon_id, name, CLONE_LABELS)


def test_turning_a_clone_on_writes_only_shared_clones(kodi):
    kodi.add_clone(KIDS, "Kids")
    kodi.clone_shared[KIDS] = {"theme": ("3", 5)}
    kodi.devices = [_device(DEN, "Den", "tracking", clones={KIDS: "Kids"})]
    _choose_clone()
    assert kodi.shown[0].lines == [model.ChangeLine("Theme", "Golden Hour", "Nightfall")]
    assert kodi.writes == [("shared_clones", '["script.easytv.kids"]')]


def test_turning_one_clone_off_keeps_the_others(kodi):
    kodi.add_clone(KIDS, "Kids")
    kodi.add_clone(NEWS, "News")
    kodi.settings["shared_clones"] = '["script.easytv.kids", "script.easytv.news"]'
    _choose_clone()
    assert kodi.shown[0].turn_on is False
    assert kodi.writes == [("shared_clones", '["script.easytv.news"]')]


def test_turning_on_drops_clones_no_longer_installed(kodi):
    kodi.add_clone(KIDS, "Kids")
    kodi.settings["shared_clones"] = '["script.easytv.gone"]'
    _choose_clone()
    assert kodi.writes == [("shared_clones", '["script.easytv.kids"]')]


def test_disabled_clone_settings_are_not_read(kodi):
    kodi.add_clone(KIDS, "Kids")
    kodi.avail[KIDS] = "disabled"
    _choose_clone()
    assert kodi.clone_reads == []
    assert kodi.shown[0].turn_on is None and kodi.writes == []


def test_clone_cancel_writes_nothing(kodi):
    kodi.add_clone(KIDS, "Kids")
    kodi.confirm = False
    _choose_clone()
    assert kodi.writes == []


def test_window_waits_for_the_clone_to_join(kodi):
    kodi.add_clone(KIDS, "Kids")
    kodi.service_joins = False
    done_after = 400
    real = kodi._sleep

    def sleep(ms):
        real(ms)
        if kodi.slept >= done_after:
            kodi.home["EasyTV.Sync.Clones"] = KIDS
    win.xbmc.sleep = sleep
    _choose_clone()
    assert done_after <= kodi.slept < clone_install.JOIN_WAIT_MS


def test_selecting_a_clone_row_opens_the_clone_change(kodi, monkeypatch):
    monkeypatch.setattr(win.ui, "publish_theme", lambda: None)
    kodi.add_clone(KIDS, "Kids")
    window = _window(kodi)
    window.clone_labels = CLONE_LABELS
    window.onInit()
    selected = window.getControl(win.LIST).getSelectedItem.return_value
    selected.getProperty.side_effect = lambda k: {"group": KIDS}.get(k, "")
    selected.getLabel.return_value = "Kids"
    window.onClick(win.LIST)
    assert kodi.shown[-1].heading == "Kids"


def test_clone_row_line_names_everything_not_shared():
    row, = _clone_rows(clones=[Clone(KIDS, "Kids", "1.12.0")])
    assert "whether to ask for a playlist" in row.settings


def test_switching_a_clone_keeps_one_that_is_mid_update(kodi):
    kodi.add_clone(KIDS, "Kids")
    kodi.settings["shared_clones"] = '["script.easytv.news"]'
    # News was listed when the window opened; its update has its folder away now.
    win.change_clone(KIDS, "Kids", CLONE_LABELS, listed=[KIDS, NEWS])
    assert kodi.writes == [("shared_clones", '["script.easytv.kids", "script.easytv.news"]')]


def test_clone_switch_before_the_first_check_does_not_wait(kodi):
    kodi.add_clone(KIDS, "Kids")
    kodi.home["EasyTV.Sync.ClonesReady"] = ""
    kodi.service_joins = False
    _choose_clone()
    assert kodi.writes == [("shared_clones", '["script.easytv.kids"]')]
    assert kodi.slept == 0


def test_clone_change_before_the_first_check_says_when_it_follows(kodi):
    kodi.add_clone(KIDS, "Kids")
    kodi.home["EasyTV.Sync.ClonesReady"] = ""
    _choose_clone()
    assert kodi.shown[0].message.endswith(text(32919))


def test_clone_change_after_the_first_check_says_nothing_extra(kodi):
    kodi.add_clone(KIDS, "Kids")
    _choose_clone()
    assert text(32919) not in kodi.shown[0].message


# --- clones other devices share -------------------------------------------------

def _listed(kodi, monkeypatch, in_use=()):
    added = []
    monkeypatch.setattr(win.xbmcgui, "ListItem", lambda name: _item(added, name))
    monkeypatch.setattr(win, "folder_state",
                        lambda addon_id: "taken" if addon_id in in_use else "free")
    window = _window(kodi)
    window.clone_labels = CLONE_LABELS
    window.onInit()
    return window, added


def test_missing_clones_are_listed_last(kodi, monkeypatch):
    kodi.add_clone(KIDS, "Kids")
    kodi.devices = [_device(DEN, "Den", "tracking", clones={KIDS: "Kids", NEWS: "News"})]
    _, added = _listed(kodi, monkeypatch)
    last = [i for i in added[-3:] if not i.props["heading"]]
    assert [(i.name, i.props["state"]) for i in last] == [("Kids", "Off"), ("News", "Not installed")]
    assert last[1].props["others"] == "Also on: Den"


def test_no_missing_clones_while_unreachable(kodi, monkeypatch):
    kodi.devices = None
    window, _ = _listed(kodi, monkeypatch)
    assert len(window.getControl(win.LIST).addItems.call_args.args[0]) == len(ss.GROUPS) + 1


def test_name_in_use_is_listed_without_install(kodi, monkeypatch):
    kodi.devices = [_device(DEN, "Den", clones={NEWS: "News"})]
    window, added = _listed(kodi, monkeypatch, in_use={NEWS})
    assert added[-1].props["state"] == "Name in use on this device"
    installs = []
    monkeypatch.setattr(win, "install_clone", lambda *a: installs.append(a) or True)
    _select(window, NEWS, "News")
    assert kodi.shown[-1].action == "" and installs == []


def test_missing_clones_are_capped(kodi, monkeypatch):
    many = {f"script.easytv.c{n:03}": f"C{n:03}" for n in range(model.MAX_MISSING + 3)}
    kodi.devices = [_device(DEN, "Den", clones=many)]
    log = MagicMock()
    monkeypatch.setattr(win, "log", log)
    window, _ = _listed(kodi, monkeypatch)
    shown = window.getControl(win.LIST).addItems.call_args.args[0]
    assert len(shown) == len(ss.GROUPS) + model.MAX_MISSING + 2  # and two headings
    log.warning.assert_called_once()
    assert log.warning.call_args.kwargs["left_out"] == 3


def _select(window, addon_id, name):
    selected = window.getControl(win.LIST).getSelectedItem.return_value
    selected.getProperty.side_effect = lambda k: {"group": addon_id}.get(k, "")
    selected.getLabel.return_value = name
    window.onClick(win.LIST)


def test_install_uses_the_rows_the_preview_read(kodi, monkeypatch):
    monkeypatch.setattr(win.ui, "publish_theme", lambda: None)
    kodi.devices = [_device(DEN, "Den", clones={NEWS: "News"})]
    kodi.clone_shared[NEWS] = {"theme": ("3", 5)}
    window, _ = _listed(kodi, monkeypatch)
    installs = []
    monkeypatch.setattr(win, "install_clone", lambda *a: installs.append(a) or True)
    _select(window, NEWS, "News")
    assert kodi.shown[-1].kind == "install" and kodi.shown[-1].action == "Install"
    assert installs == [(NEWS, "News", {"theme": ("3", 5)})]


def test_cancel_installs_nothing(kodi, monkeypatch):
    monkeypatch.setattr(win.ui, "publish_theme", lambda: None)
    kodi.devices = [_device(DEN, "Den", clones={NEWS: "News"})]
    kodi.confirm = False
    window, _ = _listed(kodi, monkeypatch)
    installs = []
    monkeypatch.setattr(win, "install_clone", lambda *a: installs.append(a) or True)
    _select(window, NEWS, "News")
    assert installs == [] and kodi.writes == []


def test_focus_stays_on_the_installed_clone(kodi, monkeypatch):
    monkeypatch.setattr(win.ui, "publish_theme", lambda: None)
    kodi.devices = [_device(DEN, "Den", clones={NEWS: "News", "script.easytv.art": "Art"})]
    window, added = _listed(kodi, monkeypatch)

    def install(addon_id, name, rows):
        kodi.add_clone(addon_id, name)
        return True
    monkeypatch.setattr(win, "install_clone", install)
    _select(window, NEWS, "News")
    # Heading and groups, heading and News installed, heading and Art to install.
    window.getControl(win.LIST).selectItem.assert_called_with(len(ss.GROUPS) + 2)


def test_outdated_clone_offers_the_update_and_keeps_the_switch(kodi, monkeypatch):
    monkeypatch.setattr(win.ui, "publish_theme", lambda: None)
    kodi.add_clone(KIDS, "Kids")
    kodi.avail[KIDS] = "other_version"
    kodi.settings["shared_clones"] = f'["{KIDS}"]'
    window, _ = _listed(kodi, monkeypatch)
    updates = []
    monkeypatch.setattr(win, "update_installed_clone", lambda *a: updates.append(a) or True)
    _select(window, KIDS, "Kids")
    assert kodi.shown[-1].kind == "update" and updates == [(KIDS, "Kids")]
    assert kodi.writes == []


def test_change_window_offers_its_button_when_there_is_an_action(monkeypatch):
    change = model.Change("Kids", "m", [], ("a", ""), "Install", None, "install")
    window = win.GroupChangeWindow("x.xml", "")
    window.change = change
    labelled = []
    monkeypatch.setattr(win, "_label_button", lambda _w, control, label: labelled.append(control))
    window.getControl = lambda _id: MagicMock()
    window.setFocusId = lambda _id: labelled.append(("focus", _id))
    window.onInit()
    assert win.ACTION in labelled and ("focus", win.ACTION) in labelled


def test_unusable_id_is_listed_without_install(kodi, monkeypatch):
    odd = "script.easytv.kids_(tv"
    kodi.devices = [_device(DEN, "Den", clones={odd: "Kids (TV"})]
    window, added = _listed(kodi, monkeypatch)
    installs = []
    monkeypatch.setattr(win, "install_clone", lambda *a: installs.append(a) or True)
    _select(window, odd, "Kids (TV")
    assert kodi.shown[-1].action == "" and installs == []
