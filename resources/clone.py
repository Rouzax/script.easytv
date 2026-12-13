#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
#  Copyright (C) 2024-2026 Rouzax
#
#  SPDX-License-Identifier: GPL-3.0-or-later
#  See LICENSE.txt for more information.
#

"""
EasyTV Clone Creation

Creates an independent "clone" of EasyTV: another Home menu item with its
own settings, under the add-on id ``script.easytv.<name>``.

The user confirms and names the clone; ``data/clone_builder`` builds it
from this EasyTV, swaps it into the add-ons folder and makes Kodi enable
it. Clones run no service of their own and cannot make clones; they are
updated with update_clone.py when EasyTV updates. A clone's settings live
in its userdata folder, so updates keep them.

With settings sync on, the new clone can be shared at once. When other
devices already share a clone with this id, its settings there can be
taken over. The database is read before the build, while the progress
dialog shows, so nothing waits on it after the question.

The clone mode of ui/main.py closes the settings screen first and opens
it again afterwards, so this only returns.

Logging:
    Module: clone
    Events:
        - clone.create (INFO): Clone created successfully
        - clone.fail (ERROR): Clone creation failed
        - clone.name_fallback (WARNING): The name gave no usable id
        - clone.duplicate (WARNING): A clone with this id already exists
"""

import os
from typing import Dict, List, Optional, Tuple

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from resources.lib.constants import KODI_HOME_WINDOW_ID, PROP_SYNC_BOX, PROP_SYNC_STATE
from resources.lib.data.clone_builder import (
    CloneBuildError,
    build_clone,
    register_clone,
)
from resources.lib.data.clone_choices import CHOICE_KEYS
from resources.lib.data.clones import clone_id_for, runscript_safe
from resources.lib.data.settings_sync import CLONE_KEYS, is_clone_id
from resources.lib.data.shared_db import Device
from resources.lib.data.shared_settings_view import read_clone_share
from resources.lib.ui.clone_install import (
    adopt_shared_clone,
    release_clone,
    share_clone,
)
from resources.lib.ui.dialogs import show_confirm
from resources.lib.utils import get_logger, lang, sanitize_filename

__addon__        = xbmcaddon.Addon('script.easytv')
dialog           = xbmcgui.Dialog()
scriptPath       = __addon__.getAddonInfo('path')
addon_path       = xbmcvfs.translatePath('special://home/addons')
log              = get_logger('clone')

Shared = Tuple[List[Device], Dict[str, Tuple[str, int]]]


def _offer_share(addon_id: str, name: str, shared: Optional[Shared]) -> List[str]:
    """
    Ask whether to share the new clone and do it; the settings that did not stick.

    Without a read of the database the plain question is asked: joining
    then waits until the service reaches it.
    """
    home = xbmcgui.Window(KODI_HOME_WINDOW_ID)
    own_box = home.getProperty(PROP_SYNC_BOX)
    if shared is not None and any(addon_id in device.clones for device in shared[0]
                                  if device.box_id != own_box):
        if not show_confirm(name, lang(32922)):
            return []
        _, failed = adopt_shared_clone(addon_id, shared[1])
        share_clone(addon_id)
        return failed
    if show_confirm(name, lang(32921)):
        share_clone(addon_id)
    return []


def Main() -> None:
    if not show_confirm('EasyTV', lang(32142) + '\n' + lang(32143) + '\n' + lang(32144)):
        return
    keyboard = xbmc.Keyboard(lang(32139))
    keyboard.doModal()
    if not keyboard.isConfirmed():
        return
    clone_name = keyboard.getText() or 'Clone'

    # A name with no letter or digit, like "!!!" or "...", gets the fallback.
    if not any(c.isalnum() for c in sanitize_filename(clone_name)):
        log.warning("Clone name sanitized to invalid, using fallback",
                    event="clone.name_fallback", original=clone_name)

    san_name = clone_id_for(clone_name)
    new_path = os.path.join(addon_path, san_name)
    parent_version = __addon__.getAddonInfo('version')

    log.debug("Clone parameters", clone_name=clone_name, san_name=san_name,
              new_path=new_path, script_path=scriptPath, parent_version=parent_version)

    if os.path.isdir(new_path):
        log.warning("Clone name already in use", event="clone.duplicate", name=san_name)
        dialog.ok('EasyTV', lang(32145))
        return
    # Kodi's RunScript merges every later argument into such an id, so the
    # clone could not run its own update.
    if not runscript_safe(san_name):
        log.warning("Clone name has an unclosed bracket", event="clone.name_unsafe",
                    name=san_name)
        dialog.ok('EasyTV', lang(32944))
        return

    sync_state = xbmcgui.Window(KODI_HOME_WINDOW_ID).getProperty(PROP_SYNC_STATE)
    can_share = sync_state != '' and is_clone_id(san_name)
    # A fresh connection here would wait out its timeouts behind the progress
    # dialog; the plain question needs no read.
    can_read = can_share and sync_state != 'unreachable'

    # Modal, so it shows on top of everything else.
    progress = xbmcgui.DialogProgress()
    progress.create("EasyTV", lang(32940))
    shared: Optional[Shared] = None
    try:
        if can_read:
            progress.update(5, lang(32941))
            shared = read_clone_share(san_name, CLONE_KEYS + CHOICE_KEYS, progress.iscanceled)
        # A removed clone with this id may have left the switch on.
        build_clone(scriptPath, new_path, san_name, clone_name, parent_version,
                    progress=progress.update, before_swap=lambda: release_clone(san_name))
        progress.update(90, lang(32942))
        enabled = register_clone(san_name, parent_version)
    except CloneBuildError as error:
        progress.close()
        log.error("Clone creation failed", event="clone.fail", error=str(error))
        dialog.ok('EasyTV', lang(32140) + '\n' + lang(32141))
        return
    progress.close()

    log.info("Clone created successfully", event="clone.create", name=clone_name,
             addon_id=san_name, version=parent_version)
    if not enabled:
        dialog.ok('EasyTV', lang(32908))
        return
    failed = _offer_share(san_name, clone_name, shared) if can_share else []
    # Kodi loads a new add-on's texts only at its next start.
    lines = [lang(32920)] + ([lang(32923)] if failed else [])
    dialog.ok('EasyTV', '\n'.join(lines))


if __name__ == "__main__":

    log.info("Clone creation started", event="clone.start")

    Main()

    log.info("Clone creation completed", event="clone.complete")
