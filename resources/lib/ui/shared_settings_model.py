#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
#  Copyright (C) 2024-2026 Rouzax
#
#  SPDX-License-Identifier: GPL-3.0-or-later
#  See LICENSE.txt for more information.
#
"""
What the Shared settings window says; no Kodi objects here.

Logging:
    None: pure functions.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from resources.lib.data.settings_sync import (
    GENRE_LIST_KEYS,
    GROUP_NAME_IDS,
    GROUPS,
    SHOW_DICT_KEYS,
    TRACKING,
    parse_genre_list,
    parse_show_dict,
    validate_value,
)
from resources.lib.data.shared_db import Device
from resources.lib.data.shared_settings_view import SettingLabels

Text = Callable[[int], str]
Labels = Mapping[str, SettingLabels]
SharedRows = Mapping[str, Tuple[str, int]]

_NO_VALUE = '-'


@dataclass(frozen=True)
class GroupRow:
    """One group in the window."""
    group: str
    name: str
    state: str
    settings: str
    others: str


@dataclass(frozen=True)
class ChangeLine:
    """One setting: its value here and, when it changes, the new one."""
    name: str
    before: str
    after: str


@dataclass(frozen=True)
class Change:
    """What selecting a group offers."""
    heading: str
    message: str
    lines: List[ChangeLine]
    columns: Tuple[str, str]
    action: str               # the button's label; empty when nothing can change
    turn_on: Optional[bool]   # what the button writes; None when nothing can change


def _count(number: int, text: Text) -> str:
    if not number:
        return text(32853)
    return text(32851) if number == 1 else text(32850) % number


def describe(setting_id: str, value: Optional[str], labels: Labels, text: Text) -> str:
    """A stored value as the settings screen shows it."""
    if value is None:
        return _NO_VALUE
    if setting_id in SHOW_DICT_KEYS:
        return _count(len(parse_show_dict(value)), text)
    if setting_id in GENRE_LIST_KEYS:
        return ', '.join(parse_genre_list(value)) or text(32853)
    if value in ('true', 'false'):
        return text(32832 if value == 'true' else 32833)
    return labels[setting_id].options.get(value, value)


def group_rows(active: Sequence[str], devices: Optional[Sequence[Device]], this_box: str,
               labels: Labels, text: Text) -> List[GroupRow]:
    """A row per group; ``devices`` is None while the database is unreachable."""
    rows = []
    for group, keys in GROUPS.items():
        state = 32831 if group == TRACKING else 32832 if group in active else 32833
        others = ''
        if devices is not None:
            names = [d.name for d in devices if d.box_id != this_box and group in d.groups]
            others = text(32834) % ', '.join(names) if names else text(32835)
        rows.append(GroupRow(group, text(GROUP_NAME_IDS[group]), text(state),
                             ', '.join(labels[key].name for key in keys), others))
    return rows


def _list_change(old: str, new: str, shown: str, text: Text) -> Optional[str]:
    """A changed show list as its new size and what changes; None when equal."""
    before, after = set(parse_show_dict(old)), set(parse_show_dict(new))
    if before == after:
        return None
    return text(32852) % (shown, len(after - before), len(before - after))


def preview(group: str, shared: SharedRows, local: Mapping[str, str],
            labels: Labels, text: Text) -> List[ChangeLine]:
    """The settings of this device that joining the group would change."""
    lines = []
    for key in GROUPS[group]:
        # A value sync would refuse changes nothing, so it is not announced.
        new = validate_value(key, shared[key][0]) if key in shared else None
        old = validate_value(key, local.get(key, ''))
        if new is None or new == old:
            continue
        after: Optional[str] = describe(key, new, labels, text)
        if key in SHOW_DICT_KEYS:
            after = _list_change(old or '{}', new, str(after), text)
            if after is None:
                continue
        lines.append(ChangeLine(labels[key].name, describe(key, old, labels, text), str(after)))
    return lines


def _current(group: str, local: Mapping[str, str], labels: Labels, text: Text) -> List[ChangeLine]:
    return [ChangeLine(labels[key].name,
                       describe(key, validate_value(key, local.get(key, '')), labels, text), '')
            for key in GROUPS[group]]


def shared_elsewhere(group: str, devices: Sequence[Device], this_box: str) -> bool:
    """Whether another device has the group on, so its values are in use."""
    return any(group in d.groups for d in devices if d.box_id != this_box)


def change_for(group: str, active: Sequence[str], shared: Optional[SharedRows],
               elsewhere: bool, local: Mapping[str, str], labels: Labels, text: Text) -> Change:
    """
    What to show, and offer, when the user selects a group.

    ``shared`` is None while the database is unreachable; ``elsewhere`` says
    whether another device has the group on. Without one, values left in the
    database are not used (see SharedSettings._own_values_win).
    """
    heading = text(GROUP_NAME_IDS[group])
    now = (text(32836), '')
    if group == TRACKING:
        return Change(heading, text(32844), _current(group, local, labels, text), now, '', None)
    if shared is None:
        return Change(heading, text(32845), [], now, '', None)
    if group in active:
        return Change(heading, text(32843), _current(group, local, labels, text), now,
                      text(32839), False)
    if not shared or not elsewhere:
        return Change(heading, text(32841), _current(group, local, labels, text), now,
                      text(32838), True)
    lines = preview(group, shared, local, labels, text)
    if not lines:
        return Change(heading, text(32842), [], now, text(32838), True)
    return Change(heading, text(32840), lines, (text(32836), text(32837)), text(32838), True)


_STATUS_IDS: Dict[str, int] = {'ok': 32846, 'unreachable': 32847, 'waiting': 32848}


def status_line(state: str, checked: str, waiting: int, reachable: bool, text: Text) -> str:
    """How sync is doing: the service's last word, and this window's own read."""
    if not state:
        return text(32849)
    if not reachable:
        state = 'unreachable'
    if state == 'waiting' and not waiting:
        state = 'ok'
    line = text(_STATUS_IDS.get(state, 32847))
    return line % checked if state == 'ok' else line
