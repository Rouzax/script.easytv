#
#  Copyright (C) 2024-2026 Rouzax
#
#  SPDX-License-Identifier: GPL-3.0-or-later
#  See LICENSE.txt for more information.
#
"""
The smart playlist and icon choices a shared clone takes to another device.

They are stored as extra rows under the clone's id, sent by the service
(see ``SettingsTarget``) and used only when a clone is installed from
them: settings sync never applies them, since a playlist file or an icon
is chosen per device. A value from the database is used only in the one
form EasyTV itself stores, so a row can never make Kodi open another
path or contact a network host.
"""
from __future__ import annotations

import ntpath
from typing import Any, Callable, List, Mapping, Optional, Tuple

from resources.lib.utils import ICON_PRESETS

CHOICE_KEYS: Tuple[str, ...] = (
    'user_playlist_path', 'movie_user_playlist_path', 'playlist_source', 'icon_choice')

PLAYLIST_DIR = 'special://profile/playlists/video/'
_PLAYLIST_KEYS = {'user_playlist_path': 'playlist_file_display',
                  'movie_user_playlist_path': 'movie_playlist_file_display'}
_EMPTY = ('', 'none', 'empty')
_MAX_FILE_CHARS = 200
_BAD_CHARS = set(':?#*<>|"%/\\')
# Windows opens a device, not a file, for these names with any extension.
_DEVICES = {'CON', 'PRN', 'AUX', 'NUL'} | {f'{p}{n}' for p in ('COM', 'LPT')
                                           for n in range(1, 10)}
_ICON_PREFIX = 'built-in:'


def _valid_playlist(raw: str) -> bool:
    if not raw.startswith(PLAYLIST_DIR) or not raw.endswith('.xsp'):
        return False
    name = raw[len(PLAYLIST_DIR):]
    return (len(name) <= _MAX_FILE_CHARS and name.isprintable()
            and not name.startswith('..') and not _BAD_CHARS & set(name)
            and name.split('.')[0].strip().upper() not in _DEVICES)


def valid_choice(key: str, raw: Any) -> Optional[str]:
    """The value when it is safe to use here, else None (ignore it)."""
    if not isinstance(raw, str):
        return None
    if key in _PLAYLIST_KEYS:
        return raw if raw in _EMPTY or _valid_playlist(raw) else None
    if key == 'playlist_source':
        return raw if raw in ('0', '1') else None
    if key == 'icon_choice':
        # A custom image stays on the device it was chosen on.
        if raw == '' or (raw.startswith(_ICON_PREFIX)
                         and raw[len(_ICON_PREFIX):] in ICON_PRESETS):
            return raw
    return None


def is_empty_choice(key: str, value: str) -> bool:
    """Whether a valid value means no choice was made."""
    return value in _EMPTY or (key == 'playlist_source' and value == '0')


def local_choice(key: str, raw: Any) -> str:
    """This device's own choice; '' when it is empty or not a valid one."""
    value = valid_choice(key, raw)
    return '' if value is None or is_empty_choice(key, value) else value


def playlist_display(path: str) -> str:
    """The playlist's name as the settings screen shows it; '' for none."""
    if not path or path in _EMPTY:
        return ''
    # ntpath splits at both kinds of slash.
    name = ntpath.basename(path)
    return name[:-4] if name.endswith('.xsp') else name


def apply_choices(addon: Any, rows: Mapping[str, Tuple[str, int]],
                  exists: Callable[[str], bool]) -> List[str]:
    """
    Fill in the clone's empty choices from the database rows; the keys written.

    A playlist file missing on this device is skipped, but its source is
    still set, so the clone says a playlist is needed instead of asking
    each time. A clone with its own TV show playlist keeps its source.
    The icon is only chosen here; ``set_clone_icon`` puts the file in place.
    """
    own_playlist = bool(local_choice('user_playlist_path',
                                     addon.getSetting('user_playlist_path')))
    written: List[str] = []
    for key in CHOICE_KEYS:
        row = rows.get(key)
        value = valid_choice(key, row[0]) if row else None
        if value is None or is_empty_choice(key, value):
            continue
        if local_choice(key, addon.getSetting(key)):
            continue
        if key == 'playlist_source' and own_playlist:
            continue
        if key in _PLAYLIST_KEYS and not exists(value):
            continue
        addon.setSetting(key, value)
        if key in _PLAYLIST_KEYS:
            addon.setSetting(_PLAYLIST_KEYS[key], playlist_display(value))
        written.append(key)
    return written
