#
#  Copyright (C) 2024-2026 Rouzax
#
#  SPDX-License-Identifier: GPL-3.0-or-later
#  See LICENSE.txt for more information.
#
"""
Sharing a clone that is created or installed here: the switch, the wait
for the service, and taking over the settings other devices share for it.
Also installing a clone another device shares, and updating one, from the
Shared settings window.

Used by clone.py and by the Shared settings window, which both run as
scripts of the main add-on; the service does the joining itself.

Logging:
    Logger: 'ui' (via get_logger)
    Key events:
        - settings_sync.switch_slow (WARNING): The service did not answer in time
        - clone.adopt (INFO): A new clone took the shared settings
        - clone.install (INFO): A clone another device shares was installed
        - clone.install_fail (ERROR): It was not installed, or its values not written
        - clone.update (INFO): A clone was updated from the window
        - clone.update_fail (ERROR): It was not updated; the old one stays
    See LOGGING.md for full guidelines.
"""
from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Iterator, List, Mapping, Tuple

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from resources.lib.constants import (
    KODI_HOME_WINDOW_ID,
    PROP_SYNC_CLONES,
    PROP_SYNC_CLONES_READY,
    PROP_SYNC_GROUPS,
    PROP_SYNC_STATE,
)
from resources.lib.data.clone_builder import (
    CloneBuildError,
    build_clone,
    discard_clone,
    register_clone,
    set_clone_icon,
    update_clone,
)
from resources.lib.data.clone_choices import apply_choices, local_choice
from resources.lib.data.clones import (
    TAKEN,
    folder_state,
    runscript_safe,
    set_clone_shared,
)
from resources.lib.data.settings_sync import (
    CLONE_KEYS,
    is_clone_id,
    shared_clone_ids,
    validate_value,
)
from resources.lib.utils import fresh_addon, get_logger, lang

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


def release_clone(addon_id: str) -> bool:
    """
    Switch a clone off when it is still on, as a removed clone with the
    same id can leave it, and wait until the service has left it; True
    when it was on.
    """
    if addon_id not in shared_clone_ids(fresh_addon()):
        return False
    set_clone_shared(addon_id, False)
    if service_answers():
        _wait_for_service(addon_id, False, PROP_SYNC_CLONES)
    return True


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
    choices filled in, then the icon the clone's choice names. Every key is read back through a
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
    # Also when the choice was already there: the build put the default
    # icon in place, and settings left by an earlier install name another.
    target = os.path.join(xbmcvfs.translatePath('special://home/addons'), addon_id)
    try:
        set_clone_icon(target, addon_id, chooser.getSetting('icon_choice'))
    except OSError as e:
        log.warning("Clone icon not set", event="clone.icon_fail", addon_id=addon_id,
                    error=type(e).__name__)
    check = fresh_addon(addon_id)
    stored = [key for key, value in wanted.items() if check.getSetting(key) == value]
    failed = [key for key in wanted if key not in stored]
    log.info("Clone took the shared settings", event="clone.adopt", addon_id=addon_id,
             stored=len(stored), failed=failed or None)
    return stored, failed


_RUNNING = 'EasyTV.Running.'
# The message that a playlist must still be chosen, per playlist setting.
_NO_PLAYLIST_HERE = {'user_playlist_path': 32932, 'movie_user_playlist_path': 32933}


@contextmanager
def clone_running(addon_id: str) -> Iterator[None]:
    """Mark a clone's script as running, so it is not updated under it."""
    mark = is_clone_id(addon_id)
    if mark:
        _home().setProperty(_RUNNING + addon_id, 'true')
    try:
        yield
    finally:
        if mark:
            _home().clearProperty(_RUNNING + addon_id)


def is_clone_running(addon_id: str) -> bool:
    return bool(_home().getProperty(_RUNNING + addon_id))


def _addons() -> str:
    return xbmcvfs.translatePath('special://home/addons')


def _missing_playlists(addon_id: str, rows: Mapping[str, Tuple[str, int]]) -> List[int]:
    """The messages for shared playlists this device does not have."""
    clone = fresh_addon(addon_id)
    return [message for key, message in _NO_PLAYLIST_HERE.items()
            if key in rows and local_choice(key, rows[key][0])
            and not local_choice(key, clone.getSetting(key))]


def install_clone(addon_id: str, name: str, rows: Mapping[str, Tuple[str, int]]) -> bool:
    """
    Install a clone another device shares, with the values ``rows`` holds,
    and share it; True when it is installed.

    Nothing here reads the database: ``rows`` is what the preview read.
    The clone is complete before it is switched on, so the join finds
    equal values. A failed build or registration changes nothing here.
    """
    dialog = xbmcgui.Dialog()
    refused = ('folder taken' if folder_state(addon_id) == TAKEN
               else '' if runscript_safe(addon_id) else 'unclosed bracket in id')
    if refused:
        log.error("Clone not installed", event="clone.install_fail", addon_id=addon_id,
                  error=refused)
        dialog.ok('EasyTV', lang(32934))
        return False
    main = xbmcaddon.Addon()
    version = main.getAddonInfo('version')
    target = os.path.join(_addons(), addon_id)
    progress = xbmcgui.DialogProgress()
    progress.create('EasyTV', name)
    released: List[bool] = []

    def unrelease() -> None:
        # The failure message says nothing changed: a switch turned off
        # for the swap goes back on.
        if any(released):
            set_clone_shared(addon_id, True)

    try:
        try:
            build_clone(main.getAddonInfo('path'), target, addon_id, name, version,
                        progress=progress.update,
                        before_swap=lambda: released.append(release_clone(addon_id)))
        except CloneBuildError as error:
            unrelease()
            log.error("Clone not installed", event="clone.install_fail", addon_id=addon_id,
                      error=str(error))
            dialog.ok('EasyTV', lang(32934))
            return False
        enabled = False
        try:
            enabled = register_clone(addon_id, version)
        finally:
            # Also when Kodi stops the script here: a folder Kodi did not
            # take would block the id.
            if not enabled:
                discard_clone(target, addon_id)
        if not enabled:
            unrelease()
            log.error("Clone not installed", event="clone.install_fail", addon_id=addon_id,
                      error='not enabled')
            dialog.ok('EasyTV', lang(32934))
            return False
        progress.update(92)
        try:
            _, failed = adopt_shared_clone(addon_id, rows)
        except Exception as error:
            # Only the type: the message could carry text from the database.
            log.error("Clone values not written", event="clone.install_fail",
                      addon_id=addon_id, error=type(error).__name__)
            failed = ['values']
        missing = _missing_playlists(addon_id, rows)
        progress.update(96)
        joins = service_answers()
        share_clone(addon_id)
    finally:
        progress.close()
    log.info("Clone installed", event="clone.install", addon_id=addon_id, version=version,
             failed=len(failed))
    lines = [32931] + missing + ([32923] if failed else []) + ([] if joins else [32935])
    dialog.ok('EasyTV', '\n'.join(lang(line) for line in lines))
    return True


def update_installed_clone(addon_id: str, name: str) -> bool:
    """
    Update a clone to this EasyTV from the window; True when it worked.

    The switch stays as it is. A clone whose script is open is not
    touched: its running code would be swapped under it.
    """
    dialog = xbmcgui.Dialog()
    if is_clone_running(addon_id):
        dialog.ok('EasyTV', lang(32929))
        return False
    main = xbmcaddon.Addon()
    version = main.getAddonInfo('version')
    progress = xbmcgui.DialogProgress()
    progress.create('EasyTV', name)
    try:
        update_clone(main.getAddonInfo('path'), os.path.join(_addons(), addon_id), addon_id,
                     version, progress.update, fallback_name=name)
    except CloneBuildError as error:
        progress.close()
        log.error("Clone not updated", event="clone.update_fail", addon_id=addon_id,
                  error=str(error))
        dialog.ok('EasyTV', lang(32148) + '\n' + lang(32141))
        return False
    progress.close()
    log.info("Clone updated", event="clone.update", addon_id=addon_id, version=version)
    dialog.ok('EasyTV', lang(32149))
    return True
