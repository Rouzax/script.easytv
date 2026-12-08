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

Logging:
    Logger: 'data' (via get_logger)
    Key events: none (callers log rejected values)
    See LOGGING.md for full guidelines.
"""
from __future__ import annotations

import ast
from typing import Any, Dict, Optional, Tuple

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


def _is_show_id(key: Any) -> bool:
    if isinstance(key, bool):
        return False
    if isinstance(key, int):
        return True
    return isinstance(key, str) and key.isdigit() and key.isascii()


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
        if not _is_show_id(key):
            return None
        if not isinstance(title, str) or len(title) > MAX_TITLE_CHARS:
            return None
        shows[str(int(key))] = title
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
