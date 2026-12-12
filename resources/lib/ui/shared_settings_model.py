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

from dataclasses import dataclass, replace
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from resources.lib.data.clones import OTHER_VERSION, READY, Clone
from resources.lib.data.settings_sync import (
    CLONE_KEYS,
    GENRE_LIST_KEYS,
    GROUP_NAME_IDS,
    GROUPS,
    LAUNCH,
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
# A row line of its own where the setting names would only repeat the
# group's name.
_ROW_LINE_IDS: Dict[str, int] = {LAUNCH: 32911}
_CLONE_ROW_LINE = 32912
# Why a clone cannot be synced now: its state, and what the user can do.
_NOT_READY_IDS: Dict[str, Tuple[int, int]] = {OTHER_VERSION: (32913, 32915)}
_DISABLED_IDS = (32914, 32916)


@dataclass(frozen=True)
class GroupRow:
    """One group or clone in the window; a clone's id is in ``group``."""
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
    """What selecting a group or a clone offers."""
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


def _others(name: str, devices: Optional[Sequence[Device]], this_box: str, text: Text) -> str:
    """The other devices sharing a group or clone; empty while the database is unreachable."""
    if devices is None:
        return ''
    names = [d.name for d in devices
             if d.box_id != this_box and (name in d.groups or name in d.clones)]
    return text(32834) % ', '.join(names) if names else text(32835)


def group_rows(active: Sequence[str], devices: Optional[Sequence[Device]], this_box: str,
               labels: Labels, text: Text) -> List[GroupRow]:
    """A row per group; ``devices`` is None while the database is unreachable."""
    rows = []
    for group, keys in GROUPS.items():
        state = 32831 if group == TRACKING else 32832 if group in active else 32833
        line = (text(_ROW_LINE_IDS[group]) if group in _ROW_LINE_IDS
                else ', '.join(labels[key].name for key in keys))
        rows.append(GroupRow(group, text(GROUP_NAME_IDS[group]), text(state), line,
                             _others(group, devices, this_box, text)))
    return rows


def _not_ready(reason: str) -> Tuple[int, int]:
    return _NOT_READY_IDS.get(reason, _DISABLED_IDS)


def clone_rows(clones: Sequence[Clone], availability: Mapping[str, str],
               shared_ids: Sequence[str], devices: Optional[Sequence[Device]], this_box: str,
               text: Text) -> List[GroupRow]:
    """A row per installed clone, after the groups."""
    rows = []
    for clone in clones:
        reason = availability.get(clone.addon_id, READY)
        if reason != READY:
            state = _not_ready(reason)[0]
        else:
            state = 32832 if clone.addon_id in shared_ids else 32833
        rows.append(GroupRow(clone.addon_id, clone.name, text(state), text(_CLONE_ROW_LINE),
                             _others(clone.addon_id, devices, this_box, text)))
    return rows


def _list_change(old: str, new: str, shown: str, text: Text) -> Optional[str]:
    """A changed show list as its new size and what changes; None when equal."""
    before, after = set(parse_show_dict(old)), set(parse_show_dict(new))
    if before == after:
        return None
    return text(32852) % (shown, len(after - before), len(before - after))


def preview(keys: Sequence[str], shared: SharedRows, local: Mapping[str, str],
            labels: Labels, text: Text) -> List[ChangeLine]:
    """The settings of this device that joining would change."""
    lines = []
    for key in keys:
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


def _current(keys: Sequence[str], local: Mapping[str, str], labels: Labels,
             text: Text) -> List[ChangeLine]:
    return [ChangeLine(labels[key].name,
                       describe(key, validate_value(key, local.get(key, '')), labels, text), '')
            for key in keys]


def shared_elsewhere(name: str, devices: Sequence[Device], this_box: str) -> bool:
    """Whether another device has the group or clone on, so its values are in use."""
    return any(name in d.groups or name in d.clones for d in devices if d.box_id != this_box)


def change_for(heading: str, keys: Sequence[str], shared: Optional[SharedRows],
               local: Mapping[str, str], labels: Labels, text: Text, *, is_on: bool,
               elsewhere: bool, always_on: bool = False, clone: bool = False) -> Change:
    """
    What to show, and offer, when the user selects a group or a clone.

    ``shared`` is None while the database is unreachable; ``elsewhere`` says
    whether another device has it on. Without one, values left in the
    database are not used (see SettingsTarget._join).
    """
    now = (text(32836), '')
    if always_on:
        return Change(heading, text(32844), _current(keys, local, labels, text), now, '', None)
    if shared is None:
        return Change(heading, text(32845), [], now, '', None)
    if is_on:
        return Change(heading, text(32843), _current(keys, local, labels, text), now,
                      text(32839), False)
    if not shared or not elsewhere:
        return Change(heading, text(32918 if clone else 32841),
                      _current(keys, local, labels, text), now, text(32838), True)
    lines = preview(keys, shared, local, labels, text)
    if not lines:
        return Change(heading, text(32842), [], now, text(32838), True)
    return Change(heading, text(32917 if clone else 32840), lines, (text(32836), text(32837)),
                  text(32838), True)


def clone_change(name: str, reason: str, is_on: bool, shared: Optional[SharedRows],
                 elsewhere: bool, local: Mapping[str, str], labels: Labels,
                 text: Text, pending: bool = False) -> Change:
    """
    What selecting a clone offers. A clone that cannot be synced now only
    says why; one that is shared can still be turned off, which needs no
    database. ``pending``: the service has not done its first clone check,
    so a switch takes effect only then.
    """
    if reason != READY:
        if is_on:
            return Change(name, text(_not_ready(reason)[1]), [], (text(32836), ''),
                          text(32839), False)
        return Change(name, text(_not_ready(reason)[1]), [], (text(32836), ''), '', None)
    change = change_for(name, CLONE_KEYS, shared, local, labels, text, is_on=is_on,
                        elsewhere=elsewhere, clone=True)
    if pending and change.turn_on is not None:
        change = replace(change, message=f"{change.message} {text(32919)}")
    return change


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
