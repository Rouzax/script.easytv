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
from typing import TYPE_CHECKING, Any, Callable, Dict, Optional, Tuple

if TYPE_CHECKING:
    import xbmcaddon

TRACKING = 'tracking'

# The settings that decide which episode a box writes as next for a show:
# two boxes that disagree on them overwrite each other's next episode.
GROUPS: Dict[str, Tuple[str, ...]] = {
    TRACKING: ('random_order_shows', 'include_positioned_specials'),
}

SHOW_DICT_KEYS = frozenset({'random_order_shows'})
_BOOL_KEYS = frozenset({'include_positioned_specials'})

MAX_VALUE_CHARS = 2_000_000
MAX_SHOW_ENTRIES = 5000
MAX_TITLE_CHARS = 255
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


def _is_title(title: Any) -> bool:
    # Kodi's string API crashes on lone surrogates, and titles are shown in
    # a single-line setting, so control characters are refused too.
    if not isinstance(title, str) or len(title) > MAX_TITLE_CHARS:
        return False
    return not any(ord(c) < 0x20 or ord(c) == 0x7f or 0xd800 <= ord(c) <= 0xdfff
                   for c in title)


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
    if not isinstance(parsed, dict) or len(parsed) > MAX_SHOW_ENTRIES:
        return None
    shows: Dict[str, str] = {}
    for key, title in parsed.items():
        show_id = _show_id(key)
        if show_id is None or not _is_title(title):
            return None
        shows[str(show_id)] = title
    return shows


def validate_value(setting_id: str, raw: Any) -> Optional[str]:
    """
    Return the normalised form of a synced setting's value, or None.

    None means the value must not be applied: an unknown setting, a value
    of the wrong type or shape, or one beyond the size limits. Show lists
    come back re-serialised with string ids in ascending order.
    """
    if not isinstance(raw, str) or len(raw) > MAX_VALUE_CHARS:
        return None
    if setting_id in _BOOL_KEYS:
        return raw if raw in ('true', 'false') else None
    if setting_id in SHOW_DICT_KEYS:
        shows = _checked_show_dict(raw)
        return None if shows is None else _serialise(shows)
    return None


def parse_show_dict(value: str) -> Dict[str, str]:
    """Parse a show list that ``validate_value`` already accepted."""
    return _checked_show_dict(value) or {}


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
_SYNCED_IDS = frozenset(k for keys in GROUPS.values() for k in keys)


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
    if _local_write_hook is not None and setting_id in _SYNCED_IDS:
        _local_write_hook(setting_id, value, dict(id_moves or {}))
    addon.setSetting(setting_id, value)
