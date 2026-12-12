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

Logging:
    Module: clone
    Events:
        - clone.create (INFO): Clone created successfully
        - clone.fail (ERROR): Clone creation failed
        - clone.name_fallback (WARNING): The name gave no usable id
        - clone.duplicate (WARNING): A clone with this id already exists
"""

import os
import sys

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from resources.lib.data.clone_builder import (
    CloneBuildError,
    build_clone,
    register_clone,
)
from resources.lib.data.clones import clone_id_for
from resources.lib.ui.dialogs import show_confirm
from resources.lib.utils import get_logger, lang, sanitize_filename

__addon__        = xbmcaddon.Addon('script.easytv')
dialog           = xbmcgui.Dialog()
scriptPath       = __addon__.getAddonInfo('path')
addon_path       = xbmcvfs.translatePath('special://home/addons')
log              = get_logger('clone')


def Main():
    first_q = show_confirm('EasyTV', lang(32142) + '\n' + lang(32143) + '\n' + lang(32144))
    if not first_q:
        sys.exit()
    keyboard = xbmc.Keyboard(lang(32139))
    keyboard.doModal()
    if not keyboard.isConfirmed():
        sys.exit()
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
        __addon__.openSettings()
        sys.exit()

    # Modal, so it shows on top of the settings screen.
    progress = xbmcgui.DialogProgress()
    progress.create("EasyTV", "Creating clone...")
    try:
        build_clone(scriptPath, new_path, san_name, clone_name, parent_version,
                    progress=progress.update)
        progress.update(90, "Registering with Kodi...")
        enabled = register_clone(san_name, parent_version)
    except CloneBuildError as error:
        progress.close()
        log.error("Clone creation failed", event="clone.fail", error=str(error))
        dialog.ok('EasyTV', lang(32140) + '\n' + lang(32141))
        return
    progress.close()

    log.info("Clone created successfully", event="clone.create", name=clone_name,
             addon_id=san_name, version=parent_version)
    # Kodi loads a new add-on's texts only at its next start.
    dialog.ok('EasyTV', lang(32920) if enabled else lang(32908))


if __name__ == "__main__":

    log.info("Clone creation started", event="clone.start")

    Main()

    log.info("Clone creation completed", event="clone.complete")
