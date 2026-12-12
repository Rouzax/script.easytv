#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
#  Copyright (C) 2024-2026 Rouzax
#
#  SPDX-License-Identifier: GPL-3.0-or-later
#  See LICENSE.txt for more information.
#
"""
What the Shared settings window reads: the on-screen names of the synced
settings, and from the shared database an add-on's values and the devices.

Nothing here writes: switching a group or a clone on or off is a setting of
this device, and the service does the joining.

Logging:
    Logger: 'shareddb' (via get_logger)
    Key events:
        - settings_sync.view_error (WARNING): The database could not be read
    See LOGGING.md for full guidelines.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import (
    Any,
    Callable,
    Collection,
    Dict,
    List,
    NamedTuple,
    Optional,
    Sequence,
    Tuple,
)

from resources.lib.data.settings_sync import SYNCED_IDS
from resources.lib.data.shared_db import Device
from resources.lib.data.storage import SharedDatabaseStorage, get_storage, reset_storage
from resources.lib.utils import get_logger

log = get_logger('shareddb')

# The lists are hidden settings, filled by a button whose label is a command
# ("Select shows..."), so their names are strings of their own.
_LIST_NAME_IDS: Dict[str, int] = {
    'random_order_shows': 32854,
    'selection': 32855,
    'guided_preset_ignore_genres': 32856,
    'guided_preset_genres': 32857,
}


class SettingLabels(NamedTuple):
    """A setting as the settings screen shows it."""
    name: str
    options: Dict[str, str]  # stored value -> label; empty when it has no choices


def load_labels(settings_xml: str, text: Callable[[int], str],
                keys: Collection[str] = SYNCED_IDS) -> Dict[str, SettingLabels]:
    """The labels of the settings in ``keys``, read from a settings screen's file."""
    labels: Dict[str, SettingLabels] = {}
    for setting in ET.parse(settings_xml).getroot().iter('setting'):
        setting_id = setting.get('id', '')
        if setting_id not in keys:
            continue
        name_id = _LIST_NAME_IDS.get(setting_id) or int(setting.get('label', '0'))
        labels[setting_id] = SettingLabels(text(name_id), {
            (option.text or '').strip(): text(int(option.get('label', '0')))
            for option in setting.iter('option')})
    return labels


def _read(what: str, query: Callable[[Any], Any]) -> Any:
    """Run one read on the shared database; None when it cannot be reached."""
    try:
        storage = get_storage()
        if not isinstance(storage, SharedDatabaseStorage):
            # get_storage() would keep this fallback: the next read has to
            # look for the database again.
            reset_storage()
            return None
        if not storage.db.is_available():
            return None
        return query(storage.db)
    except Exception as e:
        log.warning("Shared settings could not be read",
                    event="settings_sync.view_error", read=what, error=str(e))
        return None


def read_rows(addon_id: str, keys: Sequence[str]) -> Optional[Dict[str, Tuple[str, int]]]:
    """An add-on's shared values (unvalidated) with their revisions."""
    return _read('rows', lambda db: db.get_setting_rows(addon_id, keys, 0))


def read_devices() -> Optional[List[Device]]:
    """The devices that use this database, with the groups and clones each one shares."""
    return _read('devices', lambda db: db.get_devices())
