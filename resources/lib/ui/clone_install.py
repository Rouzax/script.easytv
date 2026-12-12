#
#  Copyright (C) 2024-2026 Rouzax
#
#  SPDX-License-Identifier: GPL-3.0-or-later
#  See LICENSE.txt for more information.
#
"""
Sharing a clone that is being created here: the switch, the wait for the
service, and taking over the settings other devices share for it.

Used by clone.py and by the Shared settings window, which both run as
scripts of the main add-on; the service does the joining itself.

Logging:
    Logger: 'ui' (via get_logger)
    Key events:
        - settings_sync.switch_slow (WARNING): The service did not answer in time
        - clone.adopt (INFO): A new clone took the shared settings
    See LOGGING.md for full guidelines.
"""
from __future__ import annotations

import os
from typing import List, Mapping, Tuple

import xbmc
import xbmcgui
import xbmcvfs

from resources.lib.constants import (
    KODI_HOME_WINDOW_ID,
    PROP_SYNC_CLONES,
    PROP_SYNC_CLONES_READY,
    PROP_SYNC_GROUPS,
    PROP_SYNC_STATE,
)
from resources.lib.data.clone_builder import set_clone_icon
from resources.lib.data.clone_choices import apply_choices
from resources.lib.data.clones import set_clone_shared
from resources.lib.data.settings_sync import (
    CLONE_KEYS,
    shared_clone_ids,
    validate_value,
)
from resources.lib.utils import fresh_addon, get_logger

log = get_logger('ui')

JOIN_WAIT_MS = 10000
_JOIN_POLL_MS = 100


def _home() -> xbmcgui.Window:
    return xbmcgui.Window(KODI_HOME_WINDOW_ID)


def _wait_for_service(name: str, shared: bool, prop: str = PROP_SYNC_GROUPS) -> None:
    """
    Wait until the service joined or left the group or clone.

    Joining writes the shared values to that add-on's settings. A second
    switch written meanwhile would save an older copy of them back.
    """
    waited = 0
    while waited < JOIN_WAIT_MS:
        if (name in _home().getProperty(prop).split(',')) == shared:
            return
        xbmc.sleep(_JOIN_POLL_MS)
        waited += _JOIN_POLL_MS
    log.warning("Setting group not updated yet", event="settings_sync.switch_slow",
                group=name, waited_ms=waited)


def service_answers() -> bool:
    """
    Whether the service acts on a clone switch now.

    Before its first clone check, or while the database is unreachable,
    it does not, and a wait would only run into its timeout.
    """
    home = _home()
    return bool(home.getProperty(PROP_SYNC_CLONES_READY)) \
        and home.getProperty(PROP_SYNC_STATE) not in ('', 'unreachable')


def release_clone(addon_id: str) -> None:
    """
    Switch a clone off when it is still on, as a removed clone with the
    same id can leave it, and wait until the service has left it.
    """
    if addon_id not in shared_clone_ids(fresh_addon()):
        return
    set_clone_shared(addon_id, False)
    if service_answers():
        _wait_for_service(addon_id, False, PROP_SYNC_CLONES)


def share_clone(addon_id: str) -> None:
    """Switch a clone on and wait until the service has joined it."""
    set_clone_shared(addon_id, True)
    log.info("Setting group switched", event="settings_sync.switch",
             addon_id=addon_id, on=True)
    if service_answers():
        _wait_for_service(addon_id, True, PROP_SYNC_CLONES)


def adopt_shared_clone(addon_id: str,
                       rows: Mapping[str, Tuple[str, int]]) -> Tuple[List[str], List[str]]:
    """
    Write the shared values into a clone that is not shared yet.

    Settings that differ are written, then the empty playlist and icon
    choices filled in, then the icon. Every key is read back through a
    fresh object; returns the keys stored and the keys that did not stick.
    """
    clone = fresh_addon(addon_id)
    wanted = {}
    for key in CLONE_KEYS:
        row = rows.get(key)
        value = validate_value(key, row[0]) if row else None
        if value is not None and validate_value(key, clone.getSetting(key)) != value:
            clone.setSetting(key, value)
            wanted[key] = value
    chooser = fresh_addon(addon_id)
    for key in apply_choices(chooser, rows, xbmcvfs.exists):
        wanted[key] = chooser.getSetting(key)
    if 'icon_choice' in wanted:
        target = os.path.join(xbmcvfs.translatePath('special://home/addons'), addon_id)
        try:
            set_clone_icon(target, addon_id, wanted['icon_choice'])
        except OSError as e:
            log.warning("Clone icon not set", event="clone.icon_fail", addon_id=addon_id,
                        error=type(e).__name__)
    check = fresh_addon(addon_id)
    stored = [key for key, value in wanted.items() if check.getSetting(key) == value]
    failed = [key for key in wanted if key not in stored]
    log.info("Clone took the shared settings", event="clone.adopt", addon_id=addon_id,
             stored=len(stored), failed=failed or None)
    return stored, failed
