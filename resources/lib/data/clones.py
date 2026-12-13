#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
#  Copyright (C) 2024-2026 Rouzax
#
#  SPDX-License-Identifier: GPL-3.0-or-later
#  See LICENSE.txt for more information.
#
"""
The EasyTV clones installed on this device, read from disk.

A clone's own ``addon.xml`` is the source, not Kodi's add-on list: Kodi's
version info lags behind for a while after a clone update. Names come from
files anyone could have edited, so they are cleaned before they are shown.

Logging:
    Logger: 'data' (via get_logger)
    Key events: none (callers log what they do with the result)
    See LOGGING.md for full guidelines.
"""
from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from typing import Collection, List, NamedTuple, Optional

import xbmcaddon
import xbmcgui
import xbmcvfs

from resources.lib.constants import KODI_HOME_WINDOW_ID, PROP_CLONE_UPDATING_PREFIX
from resources.lib.data.settings_sync import (
    MAX_ADDON_ID_CHARS,
    SETTING_SHARED_CLONES,
    is_clone_id,
    shared_clone_ids,
    shared_clones_value,
)
from resources.lib.utils import fresh_addon, sanitize_filename

READY = 'ready'
OTHER_VERSION = 'other_version'
DISABLED = 'disabled'
MISSING = 'missing'

MAX_NAME_CHARS = 64
_ID_PREFIX = 'script.easytv.'


class Clone(NamedTuple):
    addon_id: str
    name: str
    version: str


def clone_suffix(name: str) -> str:
    """
    The part of a new clone's add-on id after ``script.easytv.``.

    Always a valid clone id (``is_clone_id``): runs of dots become one and
    dots at either end go, since the ids have to match on every device and
    an id the sync refuses would leave the clone out of it.
    """
    suffix = re.sub(r'\.{2,}', '.', sanitize_filename(name)).strip('.')
    suffix = suffix[:MAX_ADDON_ID_CHARS - len(_ID_PREFIX)].rstrip('.')
    if not any(c.isalnum() for c in suffix):
        return 'clone'
    return suffix


def clone_id_for(name: str) -> str:
    """The add-on id a clone with this name gets."""
    return _ID_PREFIX + clone_suffix(name)


def shown_name(addon_id: str, name: str) -> str:
    """
    The name to show for a clone: ``name`` when it gives this id, else one
    made from the id.

    A name read from the shared database may belong to another clone; a
    name cut to MAX_NAME_CHARS gives the start of the id.
    """
    suffix = addon_id[len(_ID_PREFIX):]
    own = clone_suffix(name) if name else ''
    if own and (own == suffix or (len(name) >= MAX_NAME_CHARS and suffix.startswith(own))):
        return name
    return suffix.replace('_', ' ').replace('.', ' ').strip().title() or addon_id


def clean_name(text: str, fallback: str) -> str:
    """A name safe to show in a Kodi label: printable, stripped, short."""
    # isprintable() is False for control characters and lone surrogates,
    # which crash Kodi's string API; square brackets would start label codes.
    name = ''.join(c for c in text if c.isprintable() and c not in '[]').strip()
    return name[:MAX_NAME_CHARS] or fallback


def _addons_dir() -> str:
    return xbmcvfs.translatePath('special://home/addons')


def read_clone(addon_id: str, addons_dir: Optional[str] = None) -> Optional[Clone]:
    """The clone in its folder; None when missing, unreadable or not that clone."""
    if not is_clone_id(addon_id):
        return None
    folder = os.path.join(addons_dir or _addons_dir(), addon_id)
    # Other add-ons can have an id like a clone's; only a clone carries
    # EasyTV's own code.
    if not os.path.isfile(os.path.join(folder, 'resources', 'lib', 'utils.py')):
        return None
    path = os.path.join(folder, 'addon.xml')
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return None
    version = root.get('version')
    # The folder name decides which clone Kodi loads, so a copied folder
    # whose addon.xml names another clone is not that clone.
    if root.tag != 'addon' or root.get('id') != addon_id or not version:
        return None
    return Clone(addon_id, clean_name(root.get('name') or '', addon_id), version)


def runscript_safe(addon_id: str) -> bool:
    """
    Whether Kodi's RunScript passes this id on as one argument.

    Kodi does not split RunScript arguments inside an unclosed "(", so
    every argument after such an id would merge with it.
    """
    depth = 0
    for char in addon_id:
        if char == '(':
            depth += 1
        elif char == ')' and depth:
            depth -= 1
    return depth == 0


FREE, OURS, TAKEN = 'free', 'ours', 'taken'


def folder_state(addon_id: str) -> str:
    """
    Whether installing a clone may use its folder in ``addons/``.

    FREE when there is none. OURS for a clone folder an install may
    replace: a real folder with EasyTV's code whose addon.xml names this id
    or is missing or unreadable. TAKEN for anything else: a link, another
    add-on, or a copied folder of another clone.
    """
    addons = _addons_dir()
    folder = os.path.join(addons, addon_id)
    if not os.path.lexists(folder):
        return FREE
    if (os.path.islink(folder) or not os.path.isdir(folder)
            or os.path.dirname(os.path.realpath(folder)) != os.path.realpath(addons)):
        return TAKEN
    if not os.path.isfile(os.path.join(folder, 'resources', 'lib', 'utils.py')):
        return TAKEN
    try:
        named = ET.parse(os.path.join(folder, 'addon.xml')).getroot().get('id')
    except (OSError, ET.ParseError):
        return OURS
    return OURS if named == addon_id else TAKEN


def installed_clones(addons_dir: Optional[str] = None) -> List[Clone]:
    """Every readable clone, in name order (case ignored)."""
    folder = addons_dir or _addons_dir()
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    found = [clone for clone in (read_clone(name, folder) for name in names)
             if clone is not None]
    return sorted(found, key=lambda clone: (clone.name.casefold(), clone.addon_id))


def settings_mtime(addon_id: str) -> int:
    """st_mtime_ns of the clone's settings.xml; 0 when there is none."""
    if not is_clone_id(addon_id):
        return 0
    path = os.path.join(xbmcvfs.translatePath('special://profile/addon_data/'),
                        addon_id, 'settings.xml')
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return 0


def availability(addon_id: str, version: str) -> str:
    """
    Whether a clone can be synced: READY, OTHER_VERSION, DISABLED or MISSING.

    DISABLED wins over OTHER_VERSION: enabling it is the first thing to do.
    A clone in the middle of an update is OTHER_VERSION, without asking
    Kodi, which logs an error for an id it is re-registering.
    """
    try:
        if xbmcgui.Window(KODI_HOME_WINDOW_ID).getProperty(PROP_CLONE_UPDATING_PREFIX + addon_id):
            return OTHER_VERSION
        clone = read_clone(addon_id)
        if clone is None:
            return MISSING
        try:
            xbmcaddon.Addon(addon_id)
        except RuntimeError:
            return DISABLED
        return READY if clone.version == version else OTHER_VERSION
    except Exception:
        # The service checks every few seconds: a surprise here must pause
        # the clone, never stop the check.
        return MISSING


def set_clone_shared(addon_id: str, shared: bool, listed: Collection[str] = ()) -> None:
    """
    Switch one clone on or off in the main add-on's list of shared clones.

    Clones uninstalled since are dropped: nothing could sync them. One in
    ``listed`` stays, since an update takes its folder away for a moment.
    """
    installed = {clone.addon_id for clone in installed_clones()} | set(listed)
    ids = set(shared_clone_ids(fresh_addon())) & installed
    if shared:
        ids.add(addon_id)
    else:
        ids.discard(addon_id)
    # A fresh object: one made earlier would save back an older copy.
    fresh_addon().setSetting(SETTING_SHARED_CLONES, shared_clones_value(ids))
