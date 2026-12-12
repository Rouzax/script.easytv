#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
#  Copyright (C) 2024-2026 Rouzax
#
#  SPDX-License-Identifier: GPL-3.0-or-later
#  See LICENSE.txt for more information.
#

"""
EasyTV Clone Update

Updates a clone to the version of the main EasyTV on this device.

A clone that finds itself on another version than the service offers the
update, and runs the main add-on's copy of this script, so the newest
update code does the work:

    RunScript(<main>/resources/update_clone.py,<main path>,<clone path>,<clone id>,<name>)

``data/clone_builder.update_clone`` builds the new clone next to the old
one and swaps it in, so a failed update leaves the old clone working. The
clone's settings live in its userdata folder and are kept. The name comes
from the clone's own addon.xml; the last argument is only a fallback,
since RunScript cuts a name at each comma.

Logging:
    Module: clone
    Events:
        - clone.update (INFO): Clone updated
        - clone.update_fail (ERROR): Clone update failed; the old clone stayed
"""

import sys

# RunScript starts this file from resources/, where resources.lib is not
# importable; the first argument is the main add-on's folder.
sys.path.insert(0, sys.argv[1])

import xbmcaddon  # noqa: E402
import xbmcgui  # noqa: E402

from resources.lib.data.clone_builder import CloneBuildError, update_clone  # noqa: E402
from resources.lib.utils import get_logger, lang  # noqa: E402

src_path   = sys.argv[1]
new_path   = sys.argv[2]
san_name   = sys.argv[3]
clone_name = ','.join(sys.argv[4:])

log = get_logger('clone')


def Main():
    version = xbmcaddon.Addon('script.easytv').getAddonInfo('version')
    progress = xbmcgui.DialogProgress()
    progress.create("EasyTV", "Updating clone...")
    try:
        update_clone(src_path, new_path, san_name, version, progress=progress.update,
                     fallback_name=clone_name)
    except CloneBuildError as error:
        progress.close()
        log.error("Clone update failed", event="clone.update_fail", addon_id=san_name,
                  error=str(error))
        xbmcgui.Dialog().ok('EasyTV', lang(32148) + '\n' + lang(32141))
        return
    progress.close()
    log.info("Clone updated", event="clone.update", addon_id=san_name, version=version)
    xbmcgui.Dialog().ok('EasyTV', lang(32149))


if __name__ == "__main__":
    Main()
