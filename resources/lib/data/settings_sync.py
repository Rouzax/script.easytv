#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
#  Copyright (C) 2024-2026 Rouzax
#
#  SPDX-License-Identifier: GPL-3.0-or-later
#  See LICENSE.txt for more information.
#
"""
Rules for settings kept the same on every box by multi-instance sync.

Which settings are synced, how a value read from the shared database is
checked, and how a user's edit of a show list is merged with what other
boxes stored. Values in the database are untrusted input (another EasyTV
version, corruption, or anyone holding the database credentials can write
them), so a value reaches Kodi only through ``validate_value``.

EasyTV's own rewrites of a synced setting (cleanup after shows leave the
library, id moves after a library rebuild, the old list format) go through
``local_write``, so settings sync records them as this box's own and never
sends them as if the user had made them.

Logging:
    Logger: 'data' (via get_logger)
    Key events: none (callers log rejected values)
    See LOGGING.md for full guidelines.
"""
from __future__ import annotations

import ast
import json
import re
from typing import (
    TYPE_CHECKING,
    Any,
    Callable,
    Dict,
    FrozenSet,
    Iterable,
    List,
    Optional,
    Tuple,
)

if TYPE_CHECKING:
    import xbmcaddon

TRACKING = 'tracking'
LOOK = 'look'
FILTER = 'filter'
PLAYLIST = 'playlist'
PROMPTS = 'prompts'
GUIDED = 'guided'
LAUNCH = 'launch'

GROUPS: Dict[str, Tuple[str, ...]] = {
    # The settings that decide which episode a box writes as next for a show:
    # two boxes that disagree on them overwrite each other's next episode, so
    # this group has no switch.
    TRACKING: ('random_order_shows', 'include_positioned_specials'),
    LOOK: ('theme', 'view_style', 'sort_by', 'sort_reverse', 'limit_shows', 'window_length'),
    FILTER: ('filter_enabled', 'populate_by', 'selection', 'premieres', 'season_premieres',
             'duration_filter_enabled', 'duration_min', 'duration_max',
             'excl_random_order_shows'),
    PLAYLIST: ('playlist_content', 'length', 'multiple_shows', 'multiple_shows_uniform',
               'episode_selection', 'unwatched_ratio', 'start_partials_tv',
               'resume_partials_tv', 'start_partials_movies', 'resume_partials_movies',
               'movie_selection', 'movies_random_start', 'movie_chance', 'notify'),
    PROMPTS: ('nextprompt', 'promptduration', 'promptdefaultaction', 'nextprompt_in_playlist',
              'previous_episode_check', 'skin_return', 'playlist_continuation',
              'playlist_continuation_duration', 'playlist_continuation_default_action'),
    GUIDED: ('guided_enabled', 'guided_ignore_genre_mode', 'guided_genre_mode',
             'guided_length_mode', 'guided_era_mode', 'guided_rating_mode',
             'guided_depth_mode', 'guided_preset_ignore_genres', 'guided_preset_genres',
             'guided_preset_length', 'guided_preset_recency_years', 'guided_preset_rating',
             'guided_preset_depth', 'guided_remember_answers', 'guided_show_counts'),
    # Its own group rather than part of LOOK: a device that already shares
    # LOOK has no stored value for a key added to it, so its own choice
    # would go out as if the user had just made it.
    LAUNCH: ('primary_function',),
}

# The hidden setting that says whether this device shares an optional group.
GROUP_SWITCHES: Dict[str, str] = {
    group: f'sync_group_{group}' for group in GROUPS if group != TRACKING}

# strings.po ids of the names the user sees.
GROUP_NAME_IDS: Dict[str, int] = {
    TRACKING: 32822,
    LOOK: 32823,
    FILTER: 32824,
    PLAYLIST: 32825,
    PROMPTS: 32826,
    GUIDED: 32827,
    LAUNCH: 32500,
}

# Settings that belong to one device: file paths differ per device; startup,
# logging and playlist export are chosen per device; the sync markers say
# what this device shares. Every setting
# is either here or in one group; tests/test_synced_settings.py checks it.
NEVER_SYNCED: FrozenSet[str] = frozenset({
    'startup', 'logging', 'multi_instance_sync', 'sync_joined', 'shared_clones',
    'playlist_export_episodes', 'playlist_export_tvshows',
    'smartplaylist_filter_enabled', 'playlist_source', 'playlist_file',
    'user_playlist_path', 'movie_playlist_file', 'movie_user_playlist_path',
    'first_run',
})

SHOW_DICT_KEYS = frozenset({'random_order_shows', 'selection'})
GENRE_LIST_KEYS = frozenset({'guided_preset_genres', 'guided_preset_ignore_genres'})

# Lowest and highest value of every synced number, as settings.xml allows.
_INT_RANGES: Dict[str, Tuple[int, int]] = {
    'primary_function': (0, 2),
    'theme': (0, 3),
    'view_style': (0, 4),
    'sort_by': (0, 6),
    'window_length': (1, 30),
    'populate_by': (0, 1),
    'premieres': (0, 2),
    'season_premieres': (0, 2),
    'duration_min': (0, 120),
    'duration_max': (0, 120),
    'playlist_content': (0, 2),
    'length': (1, 50),
    'multiple_shows_uniform': (0, 1),
    'episode_selection': (0, 2),
    'unwatched_ratio': (0, 100),
    'movie_selection': (0, 2),
    'movie_chance': (0, 100),
    'promptduration': (0, 60),
    'promptdefaultaction': (0, 1),
    'playlist_continuation_duration': (0, 60),
    'playlist_continuation_default_action': (0, 1),
    'guided_ignore_genre_mode': (0, 2),
    'guided_genre_mode': (0, 2),
    'guided_length_mode': (0, 2),
    'guided_era_mode': (0, 2),
    'guided_rating_mode': (0, 2),
    'guided_depth_mode': (0, 2),
    'guided_preset_length': (0, 3),
    'guided_preset_recency_years': (0, 30),
    'guided_preset_rating': (0, 2),
    'guided_preset_depth': (0, 2),
}

SYNCED_IDS: FrozenSet[str] = frozenset(k for keys in GROUPS.values() for k in keys)

# The group settings a clone has (settings_clone.xml), in GROUPS order; a
# shared clone shares all of them. tests/test_synced_settings.py checks the
# list against the file.
_MAIN_ONLY = frozenset({
    'nextprompt', 'promptduration', 'promptdefaultaction', 'nextprompt_in_playlist',
    'previous_episode_check', 'notify', 'include_positioned_specials',
})
CLONE_KEYS: Tuple[str, ...] = tuple(
    k for keys in GROUPS.values() for k in keys if k not in _MAIN_ONLY)

# Hidden main add-on setting: JSON list of the clone ids this device shares,
# written only by the Shared settings window.
SETTING_SHARED_CLONES = 'shared_clones'
# Hidden setting in both settings files, true once a join was applied: a
# known add-on whose marker is gone lost its settings.
SETTING_SYNC_JOINED = 'sync_joined'

_CLONE_ID = re.compile(r'script\.easytv\.[a-z0-9_.()-]+')
# The shared database's addon_id column; a longer id would be cut and could
# match another clone.
MAX_ADDON_ID_CHARS = 100
_BOOL_KEYS = SYNCED_IDS - SHOW_DICT_KEYS - GENRE_LIST_KEYS - frozenset(_INT_RANGES)

MAX_VALUE_CHARS = 2_000_000
MAX_SHOW_ENTRIES = 5000
MAX_TITLE_CHARS = 255
MAX_GENRES = 200
MAX_GENRE_CHARS = 64
# Kodi stores show ids as a signed INT.
MAX_SHOW_ID = 2**31 - 1


def _show_id(key: Any) -> Optional[int]:
    """The key as a Kodi show id (a positive INT), or None."""
    if isinstance(key, bool):
        return None
    if isinstance(key, str):
        # Length first: int() of a very long digit string raises.
        if not (key.isascii() and key.isdigit() and len(key) <= 10):
            return None
        key = int(key)
    if isinstance(key, int) and 0 < key <= MAX_SHOW_ID:
        return key
    return None


def _is_line(text: Any, max_chars: int) -> bool:
    # Kodi's string API crashes on lone surrogates, and these texts are shown
    # in a single-line setting, so control characters are refused too.
    if not isinstance(text, str) or len(text) > max_chars:
        return False
    return not any(ord(c) < 0x20 or ord(c) == 0x7f or 0xd800 <= ord(c) <= 0xdfff
                   for c in text)


def _serialise(shows: Dict[str, str]) -> str:
    # Ascending id order, so equal sets always produce the same text.
    return str({k: shows[k] for k in sorted(shows, key=int)})


def _checked_show_dict(raw: str) -> Optional[Dict[str, str]]:
    if raw in ('none', ''):
        return {}
    try:
        parsed = ast.literal_eval(raw)
    except Exception:
        # Broad on purpose: literal_eval raises MemoryError and
        # RecursionError on pathological input.
        return None
    if isinstance(parsed, list) and len(parsed) <= MAX_SHOW_ENTRIES:
        # Bare ids: a clone last saved before 1.2.3. Nothing converts a
        # clone's lists, and refusing one would let another device's list
        # replace it.
        if not all(_show_id(key) is not None for key in parsed):
            return None
        parsed = {key: '' for key in parsed}
    if not isinstance(parsed, dict) or len(parsed) > MAX_SHOW_ENTRIES:
        return None
    shows: Dict[str, str] = {}
    for key, title in parsed.items():
        show_id = _show_id(key)
        if show_id is None or not _is_line(title, MAX_TITLE_CHARS):
            return None
        shows[str(show_id)] = title
    return shows


def _checked_genres(raw: str) -> Optional[str]:
    if raw in ('none', ''):
        return 'none'
    try:
        parsed = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(parsed, list) or len(parsed) > MAX_GENRES:
        return None
    if not all(genre and _is_line(genre, MAX_GENRE_CHARS) for genre in parsed):
        return None
    return json.dumps(parsed) if parsed else 'none'


def _checked_int(raw: str, low: int, high: int) -> Optional[str]:
    # Only the form Kodi itself stores; length first, because int() of a very
    # long digit string raises.
    if len(raw) > 4 or not (raw.isascii() and raw.isdigit()):
        return None
    value = int(raw)
    return raw if str(value) == raw and low <= value <= high else None


def validate_value(setting_id: str, raw: Any) -> Optional[str]:
    """
    Return the normalised form of a synced setting's value, or None.

    None means the value must not be applied: an unknown setting, a value
    of the wrong type or shape, or one beyond the size limits. Show lists
    come back re-serialised with string ids in ascending order, genre lists
    as JSON or 'none'.
    """
    if not isinstance(raw, str) or len(raw) > MAX_VALUE_CHARS:
        return None
    if setting_id in _BOOL_KEYS:
        return raw if raw in ('true', 'false') else None
    if setting_id in SHOW_DICT_KEYS:
        shows = _checked_show_dict(raw)
        return None if shows is None else _serialise(shows)
    if setting_id in GENRE_LIST_KEYS:
        return _checked_genres(raw)
    if setting_id in _INT_RANGES:
        return _checked_int(raw, *_INT_RANGES[setting_id])
    return None


def is_clone_id(addon_id: Any) -> bool:
    """Whether the text can be a clone's add-on id, safe to use as a folder name."""
    # fullmatch: match with '$' accepts a trailing newline. A trailing dot
    # is dropped by Windows, which would make it another clone's folder.
    return (isinstance(addon_id, str) and len(addon_id) <= MAX_ADDON_ID_CHARS
            and _CLONE_ID.fullmatch(addon_id) is not None
            and '..' not in addon_id and not addon_id.endswith('.'))


def shared_clone_ids(addon: xbmcaddon.Addon) -> List[str]:
    """The clones this device shares: sorted, unique, only valid ids."""
    try:
        parsed = json.loads(addon.getSetting(SETTING_SHARED_CLONES))
    except (ValueError, RecursionError):
        return []
    if not isinstance(parsed, list):
        return []
    return sorted({addon_id for addon_id in parsed if is_clone_id(addon_id)})


def shared_clones_value(ids: Iterable[str]) -> str:
    """The stored form of a list of shared clone ids."""
    return json.dumps(sorted({addon_id for addon_id in ids if is_clone_id(addon_id)}))


def active_groups(addon: xbmcaddon.Addon) -> List[str]:
    """The groups this device shares: Tracking, then each one switched on."""
    return [group for group in GROUPS
            if group == TRACKING or addon.getSetting(GROUP_SWITCHES[group]) == 'true']


def parse_show_dict(value: str) -> Dict[str, str]:
    """Parse a show list that ``validate_value`` already accepted."""
    return _checked_show_dict(value) or {}


def parse_genre_list(raw: str) -> List[str]:
    """The genres of a stored genre list; empty when none or unreadable."""
    value = validate_value('guided_preset_genres', raw)
    return [] if value in (None, 'none') else json.loads(str(value))


def merge_show_dict(
    shared: Dict[str, str],
    snapshot: Dict[str, str],
    current: Dict[str, str],
) -> Dict[str, str]:
    """
    Apply the user's edit (``snapshot`` to ``current``) to the shared list.

    Only the ids the user added or removed change; ids another box added
    since this box last received the list are kept. Added ids take their
    title from ``current``.
    """
    removed = set(snapshot) - set(current)
    added = set(current) - set(snapshot)
    merged = {k: v for k, v in shared.items() if k not in removed}
    for key in added:
        merged[key] = current[key]
    return merged


# (setting_id, value, id_moves): id_moves maps an old show id to the id the
# same show has after a library rebuild.
LocalWriteHook = Callable[[str, str, Dict[str, str]], None]

_local_write_hook: Optional[LocalWriteHook] = None


def set_local_write_hook(hook: Optional[LocalWriteHook]) -> None:
    """Register settings sync's hook (None when sync is off)."""
    global _local_write_hook
    _local_write_hook = hook


def local_write(
    addon: xbmcaddon.Addon,
    setting_id: str,
    value: str,
    id_moves: Optional[Dict[str, str]] = None,
) -> None:
    """
    Write a setting on EasyTV's own behalf, not the user's.

    The hook runs before ``setSetting``: Kodi reports the write to the
    service as a settings change, and by then sync must already know the
    new value is this box's own.
    """
    if _local_write_hook is not None and setting_id in SYNCED_IDS:
        _local_write_hook(setting_id, value, dict(id_moves or {}))
    addon.setSetting(setting_id, value)
