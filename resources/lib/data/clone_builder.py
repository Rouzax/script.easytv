#
#  Copyright (C) 2024-2026 Rouzax
#
#  SPDX-License-Identifier: GPL-3.0-or-later
#  See LICENSE.txt for more information.
#
"""
Build, update and register EasyTV clones, without any dialog.

A clone is a copy of the main add-on under its own id. It is built from
this device's own EasyTV, so it always has the right version; nothing
from the shared database becomes code or a file here.

A build is made in ``special://home/addons/temp``, which is on the same
file system as the add-ons and is not scanned by Kodi, and then swapped
in with two renames. An existing clone is set aside first and put back
when the swap fails, so a failed update never leaves no clone. Kodi stops
a script by raising SystemExit, so the put-back runs in ``finally``.

Logging:
    Logger: 'clone'
    Key events:
        - clone.build_fail (WARNING): A build or swap failed; the old clone stayed
        - clone.register_fail (WARNING): Kodi did not enable the clone
        - clone.icon_fail (WARNING): The clone's icon could not be set
"""
from __future__ import annotations

import os
import shutil
import time
from typing import Callable, Optional
from xml.etree import ElementTree as ET

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from resources.lib.constants import (
    ADDON_ENABLE_DELAY_MS,
    KODI_HOME_WINDOW_ID,
    PROP_CLONE_BUILD_PREFIX,
    PROP_CLONE_UPDATING_PREFIX,
    PROP_UPDATE_COMPLETE_PREFIX,
)
from resources.lib.utils import (
    ICON_PRESETS,
    get_logger,
    invalidate_icon_cache,
    json_query,
    restart_addon,
)

log = get_logger('clone')

_IGNORE = ('.pyc', 'CVS', '.git', 'tmp', '.svn', '__pycache__')
# Clones run no service and make no clones of their own.
_REMOVED = (('service.py',), ('addon.xml',), ('resources', 'settings.xml'),
            ('resources', 'clone.py'))
# Scripts started by RunScript name their add-on, which must be the clone.
_ID_SCRIPTS = ('selector.py', 'playlists.py', 'update_clone.py', 'episode_exporter.py')

# A file held open (Windows) is let go within a second or so.
RENAME_TRIES = 5
RENAME_DELAY_MS = 200
# A build lock older than this was left by a script Kodi stopped.
_LOCK_STALE_S = 300
_FIND_POLL_MS = 250


class CloneBuildError(Exception):
    """A clone could not be built or swapped in; any old clone is untouched."""


def _temp_dir() -> str:
    return xbmcvfs.translatePath('special://home/addons/temp')


def _home() -> xbmcgui.Window:
    return xbmcgui.Window(KODI_HOME_WINDOW_ID)


def _lock_key(addon_id: str) -> str:
    return PROP_CLONE_BUILD_PREFIX + addon_id


def _take_lock(addon_id: str) -> None:
    """Refuse a second build of one id while the first may still run."""
    key = _lock_key(addon_id)
    now = time.time()
    try:
        since = float(_home().getProperty(key) or 0)
    except ValueError:
        since = 0.0
    if since and now - since < _LOCK_STALE_S:
        raise CloneBuildError(f'{addon_id} is being built')
    _home().setProperty(key, repr(now))


def _rename(src: str, dst: str, retry: bool = True) -> None:
    """os.rename, tried again while a file is held open."""
    for attempt in range(RENAME_TRIES):
        try:
            os.rename(src, dst)
            return
        except PermissionError:
            if not retry or attempt == RENAME_TRIES - 1:
                raise
            xbmc.sleep(RENAME_DELAY_MS)


def _replace(path: str, pairs: tuple) -> None:
    with open(path, encoding='utf-8') as f:
        text = f.read()
    for old, new in pairs:
        text = text.replace(old, new)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


def _make(source: str, folder: str, addon_id: str, name: str, version: str,
          progress: Callable[[int], None]) -> None:
    """Fill ``folder`` with the clone's files."""
    shutil.copytree(source, folder, ignore=shutil.ignore_patterns(*_IGNORE))
    progress(30)
    # The main add-on's icon.png may be a choice made there.
    shutil.copy2(os.path.join(folder, 'icon_default.png'), os.path.join(folder, 'icon.png'))
    for parts in _REMOVED:
        os.remove(os.path.join(folder, *parts))
    resources = os.path.join(folder, 'resources')
    addon_file = os.path.join(folder, 'addon.xml')
    os.replace(os.path.join(resources, 'addon_clone.xml'), addon_file)
    settings_file = os.path.join(resources, 'settings.xml')
    os.replace(os.path.join(resources, 'settings_clone.xml'), settings_file)
    # Its section and RunScript actions must name the clone.
    _replace(settings_file, (('script.easytv', addon_id),))
    progress(45)
    # Kodi 21+ loads an add-on's texts only when the header names it.
    language = os.path.join(resources, 'language')
    for lang in os.listdir(language):
        strings = os.path.join(language, lang, 'strings.po')
        if os.path.isfile(strings):
            _replace(strings, (('# Addon Name: EasyTV', f'# Addon Name: {name}'),
                               ('# Addon id: script.easytv', f'# Addon id: {addon_id}')))
    progress(55)
    tree = ET.parse(addon_file)
    root = tree.getroot()
    root.set('id', addon_id)
    root.set('name', name)
    root.set('version', version)
    summary = tree.find('.//summary')
    if summary is not None:
        summary.text = name
    tree.write(addon_file, encoding='UTF-8', xml_declaration=True)
    progress(65)
    for script in _ID_SCRIPTS:
        _replace(os.path.join(resources, script), (('script.easytv', addon_id),))
    progress(75)


def build_clone(source: str, target: str, addon_id: str, name: str, version: str,
                progress: Callable[[int], None] = lambda _: None,
                before_swap: Callable[[], object] = lambda: None) -> None:
    """
    Build the clone and swap it in at ``target``.

    ``before_swap`` runs once the build has worked and before anything in
    ``addons/`` changes. On any failure an existing clone at ``target`` stays
    as it was and CloneBuildError is raised; SystemExit passes through. If
    it cannot be put back after a failed swap, it is left in the temp
    folder as ``easytv-old-<id>``.
    """
    _take_lock(addon_id)
    temp = _temp_dir()
    build = os.path.join(temp, f'easytv-build-{addon_id}')
    old = os.path.join(temp, f'easytv-old-{addon_id}')
    try:
        for leftover in (build, old):
            shutil.rmtree(leftover, ignore_errors=True)
        os.makedirs(temp, exist_ok=True)
        try:
            _make(source, build, addon_id, name, version, progress)
        except (OSError, ET.ParseError) as error:
            raise CloneBuildError(f'build failed: {type(error).__name__}') from error
        before_swap()
        _swap(build, target, old)
        progress(85)
    except CloneBuildError as error:
        log.warning("Clone not built", event="clone.build_fail", addon_id=addon_id,
                    error=str(error))
        raise
    finally:
        shutil.rmtree(build, ignore_errors=True)
        # Without a clone at target, the set-aside one is the only copy:
        # keep it for the user. The next build of this id clears it.
        if os.path.isdir(target):
            shutil.rmtree(old, ignore_errors=True)
        _home().clearProperty(_lock_key(addon_id))


def _swap(build: str, target: str, old: str) -> None:
    had_old = os.path.isdir(target)
    try:
        if had_old:
            _rename(target, old)
    except OSError as error:
        raise CloneBuildError(f'old clone not set aside: {type(error).__name__}') from error
    try:
        _rename(build, target)
    except BaseException as error:
        if had_old and not os.path.isdir(target):
            # While Kodi stops the script only one rename fits before it is
            # cut off; after a plain failure a file can still be held open.
            try:
                _rename(old, target, retry=isinstance(error, OSError))
            except OSError as put_back:
                if isinstance(error, OSError):
                    raise CloneBuildError(
                        f'old clone not put back: {type(put_back).__name__}') from put_back
        if isinstance(error, OSError):
            raise CloneBuildError(f'clone not swapped in: {type(error).__name__}') from error
        raise


def discard_clone(target: str, addon_id: str) -> None:
    """
    Remove a clone folder Kodi did not take.

    It is moved into the temp folder first, so a delete that stops part
    way never leaves a folder in ``addons/`` that blocks the id.
    """
    gone = os.path.join(_temp_dir(), f'easytv-old-{addon_id}')
    shutil.rmtree(gone, ignore_errors=True)
    try:
        os.makedirs(_temp_dir(), exist_ok=True)
        _rename(target, gone)
    except OSError:
        # Without addon.xml Kodi never lists what is left.
        try:
            os.remove(os.path.join(target, 'addon.xml'))
        except OSError:
            pass
        gone = target
    shutil.rmtree(gone, ignore_errors=True)


def set_clone_icon(target: str, addon_id: str, choice: str) -> None:
    """
    Give the clone its own icon: the default, then a built-in choice or
    the user's saved image.

    A built-in choice whose saved copy is missing is saved again, so a
    later update finds it. Only names in ICON_PRESETS count as built-in.
    """
    icon = os.path.join(target, 'icon.png')
    saved = xbmcvfs.translatePath(f'special://profile/addon_data/{addon_id}/custom_icon.png')
    shutil.copy2(os.path.join(target, 'icon_default.png'), icon)
    prefix, _, name = choice.partition(':')
    built_in = os.path.join(target, 'resources', 'icons', name)
    if (not os.path.isfile(saved) and prefix == 'built-in' and name in ICON_PRESETS
            and os.path.isfile(built_in)):
        shutil.copy2(built_in, icon)
        os.makedirs(os.path.dirname(saved), exist_ok=True)
        shutil.copy2(built_in, saved)
    elif os.path.isfile(saved):
        shutil.copy2(saved, icon)
    invalidate_icon_cache(addon_id)


def _details(addon_id: str) -> dict:
    """What Kodi reports for the add-on; {} while it does not know it."""
    return json_query({
        "jsonrpc": "2.0", "id": 1, "method": "Addons.GetAddonDetails",
        "params": {"addonid": addon_id, "properties": ["enabled", "version"]},
    }).get('addon', {})


def register_clone(addon_id: str, version: str, timeout_ms: int = 10000) -> bool:
    """
    Make Kodi load the clone's files and enable it; True when it is enabled.

    Kodi registers a new folder as disabled, also after a restart, and
    ignores enabling an add-on it has not found yet.
    """
    # The second argument waits for the scan to finish.
    xbmc.executebuiltin('UpdateLocalAddons', True)
    for _ in range(max(1, timeout_ms // _FIND_POLL_MS)):
        if _details(addon_id).get('version') == version:
            break
        xbmc.sleep(_FIND_POLL_MS)
    restart_addon(addon_id, ADDON_ENABLE_DELAY_MS)
    if _details(addon_id).get('enabled'):
        try:
            xbmcaddon.Addon(addon_id)
            return True
        except RuntimeError:
            pass
    log.warning("Clone not enabled by Kodi", event="clone.register_fail", addon_id=addon_id)
    return False


def _icon_choice(addon_id: str) -> str:
    """The icon chosen in the clone's settings, '' when it cannot be read."""
    try:
        return xbmcaddon.Addon(addon_id).getSetting('icon_choice')
    except RuntimeError:
        return ''  # Kodi does not load a disabled add-on


def clone_name(target: str, addon_id: str) -> Optional[str]:
    """The name in the clone's own addon.xml, as written (commas included)."""
    try:
        root = ET.parse(os.path.join(target, 'addon.xml')).getroot()
    except (OSError, ET.ParseError):
        return None
    name = root.get('name')
    return name if root.get('id') == addon_id and name else None


def update_clone(source: str, target: str, addon_id: str, version: str,
                 progress: Callable[[int], None] = lambda _: None,
                 fallback_name: str = '') -> None:
    """
    Update a clone to this EasyTV: build, swap, register, icon, and the
    flag that tells the clone its update is done.

    Raises CloneBuildError when the clone could not be built; it then
    stays as it was.
    """
    name = clone_name(target, addon_id) or fallback_name or addon_id
    choice = _icon_choice(addon_id)
    # While Kodi re-registers the clone it does not know the id, and asking
    # for it then logs an error: the service's sync check reads this mark
    # and leaves the clone alone instead.
    mark = PROP_CLONE_UPDATING_PREFIX + addon_id
    _home().setProperty(mark, '1')
    try:
        build_clone(source, target, addon_id, name, version, progress)
        register_clone(addon_id, version)
        progress(92)
        try:
            set_clone_icon(target, addon_id, choice)
        except OSError as error:
            log.warning("Clone icon not set", event="clone.icon_fail", addon_id=addon_id,
                        error=type(error).__name__)
    finally:
        _home().clearProperty(mark)
    # Kodi may still report the old version for a while; the clone skips
    # its version check while this flag names the version it was updated to.
    _home().setProperty(PROP_UPDATE_COMPLETE_PREFIX + addon_id, version)
    progress(100)
