#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
#  Copyright (C) 2024-2026 Rouzax
#
#  SPDX-License-Identifier: GPL-3.0-or-later
#  See LICENSE.txt for more information.
#
"""
Local state of settings sync, and this box's identity.

One JSON file in EasyTV's add-on data folder, written only by the
background service. It holds this box's id plus, per shared database
name, what this box has joined, received and still has to send, so
switching to another database starts from a clean state instead of
trusting one that belongs elsewhere.

A missing or unreadable file means "not joined": the next start joins
again and the database's values win, which is always safe.

Logging:
    Logger: 'settings' (via get_logger)
    Key events:
        - sync_state.load_error (WARNING): State file unreadable, treated as not joined
        - sync_state.save_error (WARNING): State file could not be written
        - sync_state.box_regenerated (WARNING): Box id replaced because the
          MAC address changed (copied system image or new hardware)
    See LOGGING.md for full guidelines.
"""
from __future__ import annotations

import json
import os
import re
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Mapping, Optional, Set, Tuple

import xbmc

from resources.lib.data.settings_sync import is_clone_id
from resources.lib.utils import get_logger

log = get_logger('settings')

STATE_VERSION = 1

_MAC = re.compile(r'[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}')


@dataclass
class SyncState:
    """What this box knows about one shared database's synced settings."""
    epoch: str = ''
    # Group names this box has joined (database values adopted once).
    joined: Set[str] = field(default_factory=set)
    # Setting id -> {'value': str, 'rev': int}: the last value this box
    # received or sent, the base a local edit is compared against.
    snapshot: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    last_applied_rev: int = 0
    # Setting id -> settings_rev seen when the user saved it, still to send.
    pending: Dict[str, int] = field(default_factory=dict)
    # Setting id -> times its apply was put off (settings screen open).
    deferred: Dict[str, int] = field(default_factory=dict)
    # Group -> settings changed by joining it, until the user was told.
    unannounced: Dict[str, int] = field(default_factory=dict)
    # True while this box started without reaching the database and has
    # not received since; random-order picks are not written meanwhile.
    unreconciled: bool = False
    # True once the add-on's sync_joined marker was written and read back.
    marked: bool = False
    # The add-on's settings were lost; until its join is done the shared
    # values win, whatever the device list says.
    lost: bool = False
    # A clone's playlist and icon choices: the value last sent per key, or
    # '' when there was nothing to send (see clone_choices).
    choices: Dict[str, str] = field(default_factory=dict)


def _read(path: str) -> Dict[str, Any]:
    """The whole file as a dict; empty when missing, raises when unreadable."""
    try:
        with open(path, encoding='utf-8') as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError("state file is not an object")
    return data


def _write(path: str, data: Dict[str, Any]) -> bool:
    tmp_path = f"{path}.tmp"
    try:
        with open(tmp_path, 'w', encoding='utf-8') as fh:
            fh.write(json.dumps(data, sort_keys=True))
        # A crash mid-write must leave the previous file, not a truncated one.
        os.replace(tmp_path, path)
    except (OSError, TypeError, ValueError) as e:
        log.warning("Sync state could not be saved", event="sync_state.save_error",
                    error=str(e))
        return False
    return True


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _from_dict(raw: Any) -> SyncState:
    if not isinstance(raw, dict):
        return SyncState()
    state = SyncState()
    if isinstance(raw.get('epoch'), str):
        state.epoch = raw['epoch']
    joined = raw.get('joined')
    if isinstance(joined, list) and all(isinstance(g, str) for g in joined):
        state.joined = set(joined)
    snapshot = raw.get('snapshot')
    if isinstance(snapshot, dict):
        state.snapshot = {
            k: {'value': v['value'], 'rev': v['rev']} for k, v in snapshot.items()
            if isinstance(v, dict) and isinstance(v.get('value'), str) and _is_int(v.get('rev'))}
    if _is_int(raw.get('last_applied_rev')):
        state.last_applied_rev = raw['last_applied_rev']
    for name in ('pending', 'deferred', 'unannounced'):
        value = raw.get(name)
        if isinstance(value, dict):
            setattr(state, name, {k: v for k, v in value.items() if _is_int(v)})
    choices = raw.get('choices')
    if isinstance(choices, dict):
        state.choices = {k: v for k, v in choices.items() if isinstance(v, str)}
    for name in ('unreconciled', 'marked', 'lost'):
        if isinstance(raw.get(name), bool):
            setattr(state, name, raw[name])
    return state


def _entry(state: SyncState) -> Dict[str, Any]:
    entry = asdict(state)
    entry['joined'] = sorted(state.joined)
    return entry


def _database_entry(path: str, db_name: str) -> Any:
    try:
        data = _read(path)
        databases = data.get('databases', {})
        if not isinstance(databases, dict):
            raise ValueError("databases is not an object")
    except (OSError, ValueError) as e:
        log.warning("Sync state unreadable, joining again", event="sync_state.load_error",
                    error=str(e))
        return None
    return databases.get(db_name)


def load_sync_state(path: str, db_name: str) -> SyncState:
    """This box's state for ``db_name``; a fresh SyncState when absent or unreadable."""
    return _from_dict(_database_entry(path, db_name))


def load_clone_states(path: str, db_name: str) -> Dict[str, SyncState]:
    """
    The clones' states for ``db_name``, by clone id.

    An unreadable entry loads as a fresh state; an invalid id is dropped.
    """
    entry = _database_entry(path, db_name)
    clones = entry.get('clones') if isinstance(entry, dict) else None
    if not isinstance(clones, dict):
        return {}
    return {addon_id: _from_dict(raw) for addon_id, raw in clones.items()
            if is_clone_id(addon_id)}


def save_sync_state(path: str, db_name: str, state: SyncState,
                    clones: Mapping[str, SyncState]) -> bool:
    """
    Store the main add-on's and the clones' states for ``db_name``, keeping
    other databases'. An unchanged entry is not written again. Never raises.
    """
    try:
        data = _read(path)
    except (OSError, ValueError):
        data = {}
    databases = data.get('databases')
    if not isinstance(databases, dict):
        databases = {}
    entry = _entry(state)
    entry['clones'] = {addon_id: _entry(clone) for addon_id, clone in sorted(clones.items())}
    if databases.get(db_name) == entry and data.get('version') == STATE_VERSION:
        # The service saves after every check; most change nothing.
        return True
    databases[db_name] = entry
    data['databases'] = databases
    data['version'] = STATE_VERSION
    return _write(path, data)


def host_fingerprint() -> str:
    """
    ``'<friendly name>|<MAC>'`` of this box.

    Kodi answers 'Busy' for the MAC address until the network info is
    ready. It is asked once, without waiting, so the service start is not
    held up: the MAC part is then empty and settings sync reads it again
    in a later check.
    """
    name = xbmc.getInfoLabel('System.FriendlyName')
    return f"{name}|{_mac(xbmc.getInfoLabel('Network.MacAddress'))}"


def _mac(text: str) -> str:
    """The MAC address at the end of a text, or '' (Kodi translates 'Busy')."""
    mac = text.rpartition('|')[2]
    return mac if _MAC.fullmatch(mac) else ''


def fingerprints_conflict(stored: str, current: str) -> bool:
    """
    Whether two fingerprints belong to different boxes.

    The MAC address decides: the same box under a new name is still that
    box. Without a MAC (the network was not ready yet) another box cannot
    be told from this one, so it never conflicts.
    """
    stored_mac, current_mac = _mac(stored), _mac(current)
    return bool(stored_mac and current_mac) and stored_mac != current_mac


def _store_box(path: str, data: Dict[str, Any], fingerprint: str,
               box_id: Optional[str] = None) -> str:
    new_id = box_id or str(uuid.uuid4())
    data['box'] = {'id': new_id, 'fingerprint': fingerprint}
    data['version'] = STATE_VERSION
    _write(path, data)
    return new_id


def box_id(path: str, fingerprint: str) -> Tuple[str, bool]:
    """
    This box's id and whether it was just replaced.

    A stored id with another MAC address belongs to another box (a copied
    system image) or to replaced hardware, so a new id is made. A
    fingerprint without a MAC cannot tell those apart and keeps the id.
    """
    try:
        data = _read(path)
    except (OSError, ValueError):
        data = {}
    box = data.get('box')
    if isinstance(box, dict) and isinstance(box.get('id'), str) and box['id']:
        stored = box.get('fingerprint')
        stored = stored if isinstance(stored, str) else ''
        if not fingerprints_conflict(stored, fingerprint):
            if stored != fingerprint and not fingerprint.endswith('|'):
                # The first start had no MAC, or the box was renamed.
                _store_box(path, data, fingerprint, box['id'])
            return box['id'], False
        new_id = _store_box(path, data, fingerprint)
        # The fingerprint holds the box's name and MAC address: not logged.
        log.warning("Box id replaced, fingerprint changed",
                    event="sync_state.box_regenerated", box_id=new_id)
        return new_id, True
    return _store_box(path, data, fingerprint), False


def regenerate_box_id(path: str, fingerprint: str) -> str:
    """Replace this box's id, e.g. when another box already uses it."""
    try:
        data = _read(path)
    except (OSError, ValueError):
        data = {}
    return _store_box(path, data, fingerprint)
