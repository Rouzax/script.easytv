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
from typing import Callable, Collection, Dict, List, Mapping, Optional, Sequence, Tuple

from resources.lib.data.clone_choices import local_choice, playlist_display
from resources.lib.data.clones import (
    OTHER_VERSION,
    READY,
    Clone,
    clean_name,
    shown_name,
)
from resources.lib.data.settings_sync import (
    CLONE_KEYS,
    GENRE_LIST_KEYS,
    GROUP_NAME_IDS,
    GROUPS,
    LAUNCH,
    SHOW_DICT_KEYS,
    TRACKING,
    is_clone_id,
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
# Clones other devices share and this one has not: at most this many rows.
MAX_MISSING = 50
_NOT_INSTALLED, _NAME_IN_USE = 32924, 32925
_PLAYLIST_LABELS = {'user_playlist_path': 32509, 'movie_user_playlist_path': 32938}


@dataclass(frozen=True)
class GroupRow:
    """One group or clone in the window; a clone's id is in ``group``."""
    group: str
    name: str
    state: str
    settings: str
    others: str
    heading: str = ''         # set on the row that heads a part of the list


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
    turn_on: Optional[bool]   # what a 'switch' writes; None when it writes nothing
    kind: str = 'switch'      # 'switch', 'install' or 'update'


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


def headed(rows: List[GroupRow], heading: str) -> List[GroupRow]:
    """``rows`` under a heading row; a part without rows gets none."""
    return [GroupRow('', heading, '', '', '', heading)] + rows if rows else []


def past_heading(headings: Sequence[bool], position: int, up: bool) -> Optional[int]:
    """
    The row to select instead of a heading: the next one in the direction
    of travel. None when moving up onto the top heading, which leaves the
    list the way moving up from its top row does.
    """
    if not headings[position]:
        return position
    if up and position == 0:
        return None
    return position - 1 if up else position + 1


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


def missing_clones(devices: Sequence[Device], this_box: str,
                   installed: Collection[str]) -> Dict[str, str]:
    """
    The clones other devices share that this one does not have, by id,
    with the name to show, in name order.

    Two devices can name one id differently: the name that gives the id
    wins, else the first, made from the id (see ``shown_name``).
    """
    names: Dict[str, List[str]] = {}
    for device in devices:
        if device.box_id == this_box:
            continue
        for addon_id, name in device.clones.items():
            if is_clone_id(addon_id) and addon_id not in installed:
                names.setdefault(addon_id, []).append(clean_name(name, ''))
    found = {}
    for addon_id, given in names.items():
        own = [name for name in given if shown_name(addon_id, name) == name]
        found[addon_id] = clean_name(shown_name(addon_id, (own or given)[0]), addon_id)
    return dict(sorted(found.items(), key=lambda pair: (pair[1].casefold(), pair[0])))


def capped(missing: Mapping[str, str]) -> Tuple[Dict[str, str], int]:
    """The first MAX_MISSING clones, and how many were left out."""
    kept = dict(list(missing.items())[:MAX_MISSING])
    return kept, len(missing) - len(kept)


def missing_rows(missing: Mapping[str, str], in_use: Collection[str],
                 devices: Sequence[Device], this_box: str, text: Text) -> List[GroupRow]:
    """A row per clone that can be installed, after the installed ones."""
    return [GroupRow(addon_id, name, text(_NAME_IN_USE if addon_id in in_use else _NOT_INSTALLED),
                     text(_CLONE_ROW_LINE), _others(addon_id, devices, this_box, text))
            for addon_id, name in missing.items()]


def _shown(value: str) -> str:
    # Text from the database must not start Kodi label codes.
    return value.replace('[', '').replace(']', '')


def install_change(addon_id: str, name: str, rows: Optional[SharedRows], labels: Labels,
                   text: Text, in_use: bool = False, unusable: bool = False) -> Change:
    """
    What selecting a clone that is not installed offers.

    ``rows`` is None when they could not be read: nothing is offered then.
    ``unusable``: the id cannot be passed on by RunScript (``runscript_safe``).
    Only values sync would accept are shown.
    """
    now = (text(32836), '')
    if in_use or unusable:
        return Change(name, text(32936 if in_use else 32939), [], now, '', None, 'install')
    if rows is None:
        return Change(name, text(32845), [], now, '', None, 'install')
    lines = []
    for key in CLONE_KEYS:
        value = validate_value(key, rows[key][0]) if key in rows else None
        if value is not None:
            lines.append(ChangeLine(labels[key].name, _shown(describe(key, value, labels, text)),
                                    ''))
    for key, label in _PLAYLIST_LABELS.items():
        # Kodi's own default for an unset playlist is "none".
        path = local_choice(key, rows[key][0]) if key in rows else ''
        if path:
            lines.append(ChangeLine(text(label), _shown(playlist_display(path)), ''))
    message = f"{text(32930)}\n{text(32928) % addon_id}"
    return Change(name, message, lines, (text(32937), ''), text(32926), None, 'install')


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
    What selecting a clone offers. An outdated clone offers its update;
    another clone that cannot be synced now only says why, and one that is
    shared can still be turned off, which needs no database. ``pending``: the service has not done its first clone check,
    so a switch takes effect only then.
    """
    if reason == OTHER_VERSION:
        # Updating keeps the switch: the clone takes part again once updated.
        return Change(name, text(_not_ready(reason)[1]), [], (text(32836), ''), text(32927),
                      None, 'update')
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
