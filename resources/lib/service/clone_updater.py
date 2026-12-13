#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
#  Copyright (C) 2024-2026 Rouzax
#
#  SPDX-License-Identifier: GPL-3.0-or-later
#  See LICENSE.txt for more information.
#
"""
Bring this device's copies to the main add-on's version by themselves.

A copy is built from the main add-on on its own device, so updating
EasyTV leaves every copy on the old version: it then stops syncing and
asks to be updated the next time it is opened. The service updates them
instead, a while after it starts, while nothing plays. A copy that is
open waits for a later pass, since its running code would be swapped
under it; a copy disabled in Kodi is left alone; one that fails is not
tried again until the next start, and still asks when opened.

The work runs in a thread of its own: Kodi can take seconds to enable an
updated copy, and the service tick must keep tracking playback meanwhile.

Logging:
    Logger: 'daemon'
    Key events:
        - clone.auto_update (INFO): A copy was updated
        - clone.auto_update_fail (WARNING): A copy could not be updated
        - clone.auto_update_list_fail (WARNING): The copies could not be listed
"""
from __future__ import annotations

import os
import threading
import time
from typing import Callable, List, Optional, Set

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from resources.lib.constants import NOTIFICATION_DURATION_MS
from resources.lib.data.clone_builder import update_clone
from resources.lib.data.clones import (
    OTHER_VERSION,
    Clone,
    availability,
    installed_clones,
)
from resources.lib.utils import get_logger, is_clone_running, lang

log = get_logger('daemon')

# Seconds after the service starts before the first pass: Kodi is still
# loading add-ons and the library then.
START_DELAY_S = 60
# Seconds between passes while a copy waits (open, or something playing).
RETRY_S = 120

_ONE_UPDATED, _SOME_UPDATED = 32948, 32949


def _playing() -> bool:
    return xbmc.Player().isPlaying()


def _start_thread(run: Callable[[], None]) -> None:
    threading.Thread(target=run, name='EasyTV clone update', daemon=True).start()


def _notify(count: int) -> None:
    addon = xbmcaddon.Addon()
    text = lang(_ONE_UPDATED) if count == 1 else lang(_SOME_UPDATED) % count
    xbmcgui.Dialog().notification('EasyTV', text,
                                  os.path.join(addon.getAddonInfo('path'), 'icon.png'),
                                  NOTIFICATION_DURATION_MS)


class CloneUpdater:
    """Called every service tick; updates outdated copies in the background."""

    def __init__(
        self,
        version: str,
        *,
        clones: Callable[[], List[Clone]] = installed_clones,
        state: Callable[[str, str], str] = availability,
        playing: Callable[[], bool] = _playing,
        running: Callable[[str], bool] = is_clone_running,
        update: Callable[[Clone], None],
        notify: Callable[[int], None] = _notify,
        clock: Callable[[], float] = time.monotonic,
        start: Callable[[Callable[[], None]], None] = _start_thread,
    ) -> None:
        self.version = version
        self._clones = clones
        self._state = state
        self._playing = playing
        self._running = running
        self._update = update
        self._notify = notify
        self._clock = clock
        self._start = start
        self._next = clock() + START_DELAY_S
        self._tried: Set[str] = set()
        self._busy = False
        self._done = False

    def tick(self) -> None:
        """Start a pass when one is due and none is running."""
        if self._done or self._busy:
            return
        now = self._clock()
        if now < self._next:
            return
        self._next = now + RETRY_S
        self._busy = True
        self._start(self._pass)

    def _pass(self) -> None:
        try:
            self._run_pass()
        finally:
            self._busy = False

    def _outdated(self) -> Optional[List[Clone]]:
        """The copies to update; None when they could not be listed."""
        try:
            return [clone for clone in self._clones()
                    if clone.addon_id not in self._tried
                    and self._state(clone.addon_id, self.version) == OTHER_VERSION]
        except Exception as error:
            log.warning("Copies not listed", event="clone.auto_update_list_fail",
                        error=str(error))
            return None

    def _run_pass(self) -> None:
        outdated = self._outdated()
        if outdated is None:
            return  # tried again at the next pass
        if not outdated:
            self._done = True
            return
        updated = 0
        for clone in outdated:
            if self._playing():
                break
            if self._running(clone.addon_id):
                continue
            self._tried.add(clone.addon_id)
            try:
                self._update(clone)
            except Exception as error:
                log.warning("Copy not updated", event="clone.auto_update_fail",
                            addon_id=clone.addon_id, error=str(error))
                continue
            updated += 1
            log.info("Copy updated", event="clone.auto_update",
                     addon_id=clone.addon_id, version=self.version)
        if updated:
            self._notify(updated)


def make_clone_updater(source: str, version: str) -> CloneUpdater:
    """The updater for this device, building copies from ``source``."""
    def update(clone: Clone) -> None:
        addons = xbmcvfs.translatePath('special://home/addons')
        update_clone(source, os.path.join(addons, clone.addon_id), clone.addon_id,
                     version, fallback_name=clone.name)
    return CloneUpdater(version, update=update)
