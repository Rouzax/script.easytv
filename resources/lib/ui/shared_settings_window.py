#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
#  Copyright (C) 2024-2026 Rouzax
#
#  SPDX-License-Identifier: GPL-3.0-or-later
#  See LICENSE.txt for more information.
#
"""
The Shared settings window: which groups of settings this device shares with
the other devices on the same shared database.

It only writes the group switches. The service sees the settings change,
joins or leaves the group, and publishes the result on the Home window.

Logging:
    Logger: 'ui' (via get_logger)
    Key events:
        - settings_sync.switch (INFO): The user switched a group on or off
        - settings_sync.switch_slow (WARNING): The service did not answer in time
    See LOGGING.md for full guidelines.
"""
from __future__ import annotations

import os
import threading
from typing import Callable, Dict, List, Optional, cast

import xbmc
import xbmcaddon
import xbmcgui

from resources.lib import ui
from resources.lib.constants import (
    ACTION_NAV_BACK,
    ACTION_PREVIOUS_MENU,
    KODI_HOME_WINDOW_ID,
    PROP_SYNC_BOX,
    PROP_SYNC_CHECKED,
    PROP_SYNC_GROUPS,
    PROP_SYNC_STATE,
    PROP_SYNC_WAITING,
)
from resources.lib.data.settings_sync import GROUP_SWITCHES, GROUPS, active_groups
from resources.lib.data.shared_db import Device
from resources.lib.data.shared_settings_view import (
    SettingLabels,
    load_labels,
    read_devices,
    read_group,
)
from resources.lib.ui.dialogs import _dialog_script_path
from resources.lib.ui.shared_settings_model import (
    Change,
    change_for,
    group_rows,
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
# Kodi's own words, already translated into every Kodi language.
_KODI_CLOSE = 15067
_KODI_CANCEL = 222

# The service answers a switch within a second or two; longer means the
# database went away, and the next check of the service joins the group.
JOIN_WAIT_MS = 10000
_JOIN_POLL_MS = 100
_STATUS_INTERVAL_S = 1.0
# Status updates between two tries to read a database that was unreachable.
_RECOVER_EVERY = 5


def _home() -> xbmcgui.Window:
    return xbmcgui.Window(KODI_HOME_WINDOW_ID)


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
        offers = self.change.turn_on is not None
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


def _wait_for_service(group: str, shared: bool) -> None:
    """
    Wait until the service joined or left the group.

    Joining writes the shared values to this device's settings. A second
    switch written meanwhile would save an older copy of them back.
    """
    waited = 0
    while waited < JOIN_WAIT_MS:
        if (group in _home().getProperty(PROP_SYNC_GROUPS).split(',')) == shared:
            return
        xbmc.sleep(_JOIN_POLL_MS)
        waited += _JOIN_POLL_MS
    log.warning("Setting group not updated yet", event="settings_sync.switch_slow",
                group=group, waited_ms=waited)


def change_group(group: str, labels: Dict[str, SettingLabels],
                 on_switch: Callable[[], None] = lambda: None) -> None:
    """
    Show what switching a group on or off does, and do it when confirmed.

    ``on_switch`` is called before the wait for the service starts.
    """
    addon = fresh_addon()
    devices = read_devices()
    elsewhere = shared_elsewhere(group, devices or [], _home().getProperty(PROP_SYNC_BOX))
    change = change_for(group, active_groups(addon),
                        read_group(group) if devices is not None else None, elsewhere,
                        {key: addon.getSetting(key) for key in GROUPS[group]}, labels, lang)
    if not _ask(change) or change.turn_on is None:
        return
    fresh_addon().setSetting(GROUP_SWITCHES[group], 'true' if change.turn_on else 'false')
    log.info("Setting group switched", event="settings_sync.switch",
             group=group, on=change.turn_on)
    on_switch()
    _wait_for_service(group, change.turn_on)


class SharedSettingsWindow(xbmcgui.WindowXMLDialog):
    """Lists the groups; selecting one shows what it does and offers the switch."""

    labels: Dict[str, SettingLabels]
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

    def _refresh(self) -> None:
        devices = read_devices()
        self._reachable = devices is not None
        self._show(devices)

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

    def _show(self, devices: Optional[List[Device]]) -> None:
        rows = cast(xbmcgui.ControlList, self.getControl(LIST))
        position = max(rows.getSelectedPosition(), 0)
        items = []
        for row in group_rows(active_groups(fresh_addon()), devices,
                              _home().getProperty(PROP_SYNC_BOX), self.labels, lang):
            item = xbmcgui.ListItem(row.name)
            item.setProperty('group', row.group)
            item.setProperty('state', row.state)
            item.setProperty('settings', row.settings)
            item.setProperty('others', row.others)
            items.append(item)
        rows.reset()
        rows.addItems(items)
        rows.selectItem(position)
        self.update_status()

    def onClick(self, controlId: int) -> None:
        if controlId == CLOSE:
            self.close()
        elif controlId == LIST:
            with self._lock:
                self._change_selected()

    def _change_selected(self) -> None:
        item = cast(xbmcgui.ControlList, self.getControl(LIST)).getSelectedItem()
        try:
            change_group(item.getProperty('group'), self.labels,
                         on_switch=lambda: self._set_switching(True))
        finally:
            self._switching = False
        # Joining the Look group can change the theme.
        ui.publish_theme()
        _label_button(self, CLOSE, xbmc.getLocalizedString(_KODI_CLOSE))
        self._refresh()

    def onAction(self, action: xbmcgui.Action) -> None:
        if action.getId() in (ACTION_PREVIOUS_MENU, ACTION_NAV_BACK):
            self.close()


def _follow_status(window: SharedSettingsWindow, closed: threading.Event) -> None:
    updates = 0
    while not closed.wait(_STATUS_INTERVAL_S):
        window.update_status()
        updates += 1
        if updates % _RECOVER_EVERY == 0:
            window.recover(closed)


def show_shared_settings() -> None:
    """Show the window until the user closes it."""
    settings_xml = os.path.join(
        xbmcaddon.Addon().getAddonInfo('path'), 'resources', 'settings.xml')
    window = SharedSettingsWindow(_XML, _dialog_script_path(None), "Default", "1080i")
    window.labels = load_labels(settings_xml, lang)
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
