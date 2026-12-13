#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
#  Copyright (C) 2024-2026 Rouzax
#
#  SPDX-License-Identifier: GPL-3.0-or-later
#  See LICENSE.txt for more information.
#
"""
The Shared settings window: which groups of settings, and which EasyTV
clones, this device shares with the other devices on the same shared
database.

For groups and installed clones it only writes the switches: a group's
own setting, or the main add-on's list of shared clones. The service sees
the settings change, joins or leaves, and publishes the result on the Home
window. Clones other devices share are listed too, to install here, and an
outdated clone can be updated (ui/clone_install.py).

Logging:
    Logger: 'ui' (via get_logger)
    Key events:
        - settings_sync.switch (INFO): The user switched a group or clone on or off
        - settings_sync.switch_slow (WARNING): The service did not answer in time
        - settings_sync.missing_capped (WARNING): Too many clones to install to list
    See LOGGING.md for full guidelines.
"""
from __future__ import annotations

import os
import threading
from typing import Callable, Collection, Dict, List, Optional, Set, cast

import xbmc
import xbmcaddon
import xbmcgui

from resources.lib import ui
from resources.lib.constants import (
    ACTION_MOVE_DOWN,
    ACTION_MOVE_UP,
    ACTION_NAV_BACK,
    ACTION_PAGE_DOWN,
    ACTION_PAGE_UP,
    ACTION_PREVIOUS_MENU,
    DEFAULT_ADDON_ID,
    KODI_HOME_WINDOW_ID,
    PROP_SYNC_BOX,
    PROP_SYNC_CHECKED,
    PROP_SYNC_CLONES,
    PROP_SYNC_CLONES_READY,
    PROP_SYNC_STATE,
    PROP_SYNC_WAITING,
)
from resources.lib.data.clone_choices import CHOICE_KEYS
from resources.lib.data.clones import (
    READY,
    TAKEN,
    availability,
    folder_state,
    installed_clones,
    runscript_safe,
    set_clone_shared,
)
from resources.lib.data.settings_sync import (
    CLONE_KEYS,
    GROUP_NAME_IDS,
    GROUP_SWITCHES,
    GROUPS,
    TRACKING,
    active_groups,
    is_clone_id,
    shared_clone_ids,
)
from resources.lib.data.shared_db import Device
from resources.lib.data.shared_settings_view import (
    SettingLabels,
    load_labels,
    read_devices,
    read_rows,
)
from resources.lib.ui.clone_install import (
    _wait_for_service,
    install_clone,
    update_installed_clone,
)
from resources.lib.ui.dialogs import _dialog_script_path
from resources.lib.ui.shared_settings_model import (
    Change,
    capped,
    change_for,
    clone_change,
    clone_rows,
    group_rows,
    headed,
    install_change,
    missing_clones,
    missing_rows,
    past_heading,
    shared_elsewhere,
    status_line,
)
from resources.lib.utils import fresh_addon, get_logger, lang

log = get_logger('ui')

_XML = "script-easytv-sharedsettings.xml"
_CHANGE_XML = "script-easytv-groupchange.xml"
# Control ids, the same in both windows.
LIST = 100
ACTION = 10
CLOSE = 11
_MOVES_UP = (ACTION_MOVE_UP, ACTION_PAGE_UP)
_MOVES = _MOVES_UP + (ACTION_MOVE_DOWN, ACTION_PAGE_DOWN)
# Kodi's own words, already translated into every Kodi language.
_KODI_CLOSE = 15067
_KODI_CANCEL = 222

# The service answers a switch within a second or two; longer means the
# database went away, and the next check of the service joins the group.
_STATUS_INTERVAL_S = 1.0
# Status updates between two tries to read a database that was unreachable.
_RECOVER_EVERY = 5


def _home() -> xbmcgui.Window:
    return xbmcgui.Window(KODI_HOME_WINDOW_ID)


def _main_version() -> str:
    """A clone is synced only on the main add-on's own version."""
    return xbmcaddon.Addon().getAddonInfo('version')


def _label_button(window: xbmcgui.WindowXMLDialog, control: int, label: str) -> None:
    # $INFO does not resolve in a WindowXMLDialog button's focusedcolor, so
    # the theme's colour, published on the Home window, is set here.
    focused = _home().getProperty("EasyTV.ButtonTextFocused")
    button = cast(xbmcgui.ControlButton, window.getControl(control))
    button.setLabel(label, focusedColor=focused or None)


class GroupChangeWindow(xbmcgui.WindowXMLDialog):
    """Shows one ``Change``; ``confirmed`` says whether its button was chosen."""

    change: Change
    confirmed = False

    def onInit(self) -> None:
        items = []
        for line in self.change.lines:
            item = xbmcgui.ListItem(line.name)
            item.setProperty('before', line.before)
            item.setProperty('after', line.after)
            items.append(item)
        cast(xbmcgui.ControlList, self.getControl(LIST)).addItems(items)
        offers = bool(self.change.action)
        _label_button(self, CLOSE, xbmc.getLocalizedString(_KODI_CANCEL if offers else _KODI_CLOSE))
        if offers:
            _label_button(self, ACTION, self.change.action)
        self.setFocusId(ACTION if offers else CLOSE)

    def onClick(self, controlId: int) -> None:
        if controlId in (ACTION, CLOSE):
            self.confirmed = controlId == ACTION
            self.close()

    def onAction(self, action: xbmcgui.Action) -> None:
        if action.getId() in (ACTION_PREVIOUS_MENU, ACTION_NAV_BACK):
            self.close()


def _ask(change: Change) -> bool:
    """Show what a change does; True when the user goes ahead with it."""
    window = GroupChangeWindow(_CHANGE_XML, _dialog_script_path(None), "Default", "1080i")
    window.change = change
    for key, value in {
        'Heading': change.heading, 'Message': change.message, 'Action': change.action,
        'Before': change.columns[0] if change.lines else '', 'After': change.columns[1],
    }.items():
        window.setProperty(f"EasyTV.Change.{key}", value)
    window.doModal()
    confirmed = window.confirmed
    del window
    return confirmed


def change_group(group: str, labels: Dict[str, SettingLabels],
                 on_switch: Callable[[], None] = lambda: None) -> None:
    """
    Show what switching a group on or off does, and do it when confirmed.

    ``on_switch`` is called before the wait for the service starts.
    """
    addon = fresh_addon()
    devices = read_devices()
    keys = GROUPS[group]
    change = change_for(
        lang(GROUP_NAME_IDS[group]), keys,
        read_rows(DEFAULT_ADDON_ID, keys) if devices is not None else None,
        {key: addon.getSetting(key) for key in keys}, labels, lang,
        is_on=group in active_groups(addon),
        elsewhere=shared_elsewhere(group, devices or [], _home().getProperty(PROP_SYNC_BOX)),
        always_on=group == TRACKING)
    if not _ask(change) or change.turn_on is None:
        return
    fresh_addon().setSetting(GROUP_SWITCHES[group], 'true' if change.turn_on else 'false')
    log.info("Setting group switched", event="settings_sync.switch",
             group=group, on=change.turn_on)
    on_switch()
    _wait_for_service(group, change.turn_on)


def change_clone(addon_id: str, name: str, labels: Dict[str, SettingLabels],
                 on_switch: Callable[[], None] = lambda: None,
                 listed: Collection[str] = ()) -> None:
    """
    Show what sharing a clone does, and do it when confirmed.

    A clone that cannot be synced now is not read: a disabled clone's
    settings may be missing, and an outdated one's may not match its keys.
    ``listed`` are the clones the window showed.
    """
    reason = availability(addon_id, _main_version())
    is_on = addon_id in shared_clone_ids(fresh_addon())
    shared = local = None
    elsewhere = False
    if reason == READY:
        devices = read_devices()
        clone = fresh_addon(addon_id)
        local = {key: clone.getSetting(key) for key in CLONE_KEYS}
        if devices is not None:
            shared = read_rows(addon_id, CLONE_KEYS)
            elsewhere = shared_elsewhere(addon_id, devices, _home().getProperty(PROP_SYNC_BOX))
    pending = not _home().getProperty(PROP_SYNC_CLONES_READY)
    change = clone_change(name, reason, is_on, shared, elsewhere, local or {}, labels, lang,
                          pending)
    if not _ask(change):
        return
    if change.kind == 'update':
        update_installed_clone(addon_id, name)
        return
    if change.turn_on is None:
        return
    set_clone_shared(addon_id, change.turn_on, listed)
    log.info("Setting group switched", event="settings_sync.switch",
             addon_id=addon_id, on=change.turn_on)
    on_switch()
    # Before its first clone check the service would not answer in time.
    if not pending:
        _wait_for_service(addon_id, change.turn_on, PROP_SYNC_CLONES)


class SharedSettingsWindow(xbmcgui.WindowXMLDialog):
    """Lists the groups and clones; selecting one shows what it does and offers the switch."""

    labels: Dict[str, SettingLabels]
    clone_labels: Dict[str, SettingLabels] = {}
    _listed_clones: List[str] = []
    # Clones other devices share, not installed here, by id; and those of
    # them whose folder holds something else.
    _missing: Dict[str, str] = {}
    _in_use: Set[str] = set()
    _headings: List[bool] = []
    _filled = False
    _reachable = True
    _switching = False

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        # The status thread reads the database and fills the list too.
        self._lock = threading.Lock()

    def onInit(self) -> None:
        # Kodi runs onInit again when the window on top of this one closes.
        if self._filled:
            return
        self._filled = True
        _label_button(self, CLOSE, xbmc.getLocalizedString(_KODI_CLOSE))
        # The database may take a moment: the groups are on screen before it.
        self._show(None)
        self.setFocusId(LIST)
        with self._lock:
            self._refresh()

    def _refresh(self, focus: str = '') -> None:
        devices = read_devices()
        self._reachable = devices is not None
        self._show(devices, focus)

    def recover(self, closed: threading.Event) -> None:
        """
        Read the devices again after a failed read, once the service reaches
        the database. Skipped while the user is changing a group.
        """
        if self._reachable or _home().getProperty(PROP_SYNC_STATE) in ('', 'unreachable'):
            return
        if not self._lock.acquire(blocking=False):
            return
        try:
            devices = read_devices()
            if devices is not None and not closed.is_set():
                self._reachable = True
                self._show(devices)
        finally:
            self._lock.release()

    def _set_switching(self, switching: bool) -> None:
        self._switching = switching
        self.update_status()

    def update_status(self) -> None:
        """Show how sync is doing right now."""
        if self._switching:
            self.setProperty('EasyTV.Shared.Status', lang(32907))
            return
        home = _home()
        self.setProperty('EasyTV.Shared.Status', status_line(
            home.getProperty(PROP_SYNC_STATE), home.getProperty(PROP_SYNC_CHECKED),
            int(home.getProperty(PROP_SYNC_WAITING) or 0), self._reachable, lang))

    def _show(self, devices: Optional[List[Device]], focus: str = '') -> None:
        """Fill the list; ``focus`` is the row to select, else the one selected."""
        position = max(cast(xbmcgui.ControlList, self.getControl(LIST)).getSelectedPosition(), 0)
        addon = fresh_addon()
        this_box = _home().getProperty(PROP_SYNC_BOX)
        clones = installed_clones()
        version = _main_version() if clones else ''
        rows = headed(group_rows(active_groups(addon), devices, this_box, self.labels, lang),
                      lang(32945))
        rows += headed(clone_rows(clones, {c.addon_id: availability(c.addon_id, version)
                                           for c in clones},
                                  shared_clone_ids(addon), devices, this_box, lang), lang(32946))
        self._listed_clones = [c.addon_id for c in clones]
        self._missing, self._in_use = {}, set()
        if devices is not None:
            missing, left_out = capped(missing_clones(devices, this_box,
                                                      set(self._listed_clones)))
            if left_out:
                log.warning("Not every shared clone listed", event="settings_sync.missing_capped",
                            listed=len(missing), left_out=left_out)
            self._missing = missing
            self._in_use = {addon_id for addon_id in missing if folder_state(addon_id) == TAKEN}
            rows += headed(missing_rows(missing, self._in_use, devices, this_box, lang),
                           lang(32947))
        if focus:
            position = next((n for n, row in enumerate(rows) if row.group == focus), position)
        self._headings = [bool(row.heading) for row in rows]
        position = past_heading(self._headings, min(position, len(rows) - 1), up=False) or 0
        items = []
        for row in rows:
            item = xbmcgui.ListItem(row.name)
            item.setProperty('group', row.group)
            item.setProperty('state', row.state)
            item.setProperty('settings', row.settings)
            item.setProperty('others', row.others)
            item.setProperty('heading', row.heading)
            items.append(item)
        control = cast(xbmcgui.ControlList, self.getControl(LIST))
        control.reset()
        control.addItems(items)
        control.selectItem(position)
        self.update_status()

    def onClick(self, controlId: int) -> None:
        if controlId == CLOSE:
            self.close()
        elif controlId == LIST:
            with self._lock:
                self._change_selected()

    def _change_selected(self) -> None:
        item = cast(xbmcgui.ControlList, self.getControl(LIST)).getSelectedItem()
        name = item.getProperty('group')
        if not name:
            return  # a heading
        if name in self._missing:
            self._install(name, self._missing[name])
            return

        def busy() -> None:
            self._set_switching(True)
        try:
            if is_clone_id(name):
                change_clone(name, item.getLabel(), self.clone_labels, on_switch=busy,
                             listed=self._listed_clones)
            else:
                change_group(name, self.labels, on_switch=busy)
        finally:
            self._switching = False
        # Joining the Look group can change the theme.
        ui.publish_theme()
        _label_button(self, CLOSE, xbmc.getLocalizedString(_KODI_CLOSE))
        self._refresh()

    def _install(self, addon_id: str, name: str) -> None:
        """Show what installing a clone brings, and install it when confirmed."""
        in_use = addon_id in self._in_use
        unusable = not runscript_safe(addon_id)
        rows = None if in_use or unusable else read_rows(addon_id, CLONE_KEYS + CHOICE_KEYS)
        change = install_change(addon_id, name, rows, self.clone_labels, lang, in_use, unusable)
        if not _ask(change) or not change.action or rows is None:
            return
        try:
            self._set_switching(True)
            installed = install_clone(addon_id, name, rows)
        finally:
            self._switching = False
        _label_button(self, CLOSE, xbmc.getLocalizedString(_KODI_CLOSE))
        self._refresh(addon_id if installed else '')

    def onAction(self, action: xbmcgui.Action) -> None:
        if action.getId() in (ACTION_PREVIOUS_MENU, ACTION_NAV_BACK):
            self.close()
        elif action.getId() in _MOVES and self.getFocusId() == LIST:
            self._step_past_heading(up=action.getId() in _MOVES_UP)

    def _step_past_heading(self, up: bool) -> None:
        # Kodi has moved the list before this runs, so a heading is
        # selected only for as long as it takes to step past it.
        rows = cast(xbmcgui.ControlList, self.getControl(LIST))
        position = rows.getSelectedPosition()
        if not 0 <= position < len(self._headings):
            return
        target = past_heading(self._headings, position, up)
        if target is None:
            rows.selectItem(position + 1)
            self.setFocusId(CLOSE)
        elif target != position:
            rows.selectItem(target)
        elif up and position and self._headings[position - 1]:
            # Selecting the heading for a moment scrolls it into view.
            rows.selectItem(position - 1)
            rows.selectItem(position)


def _follow_status(window: SharedSettingsWindow, closed: threading.Event) -> None:
    updates = 0
    while not closed.wait(_STATUS_INTERVAL_S):
        window.update_status()
        updates += 1
        if updates % _RECOVER_EVERY == 0:
            window.recover(closed)


def show_shared_settings() -> None:
    """Show the window until the user closes it."""
    resources = os.path.join(xbmcaddon.Addon().getAddonInfo('path'), 'resources')
    window = SharedSettingsWindow(_XML, _dialog_script_path(None), "Default", "1080i")
    window.labels = load_labels(os.path.join(resources, 'settings.xml'), lang)
    # Every clone has this file's settings: the main add-on's copy of it
    # is the one its clones are made from.
    window.clone_labels = load_labels(os.path.join(resources, 'settings_clone.xml'), lang,
                                      CLONE_KEYS)
    window.setProperty('EasyTV.Shared.Heading', lang(32830))
    window.setProperty('EasyTV.Shared.Intro', lang(32858))
    ui.publish_theme()
    # Sync may still be starting when the window opens, right after it was
    # switched on, and goes on checking while the window is open.
    closed = threading.Event()
    follower = threading.Thread(target=_follow_status, args=(window, closed), daemon=True)
    follower.start()
    try:
        window.doModal()
    finally:
        # The thread holds the window: it has to end before the script does.
        closed.set()
        follower.join()
    del window
