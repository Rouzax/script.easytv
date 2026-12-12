#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
#  Copyright (C) 2024-2026 Rouzax
#
#  SPDX-License-Identifier: GPL-3.0-or-later
#  See LICENSE.txt for more information.
#
"""
Keeps the synced settings the same on every box (multi-instance sync).

The shared database holds one row per synced setting, each with a revision
from a single counter. This component, owned by the background service:

- works on the Tracking group and every optional group this box has switched
  on; a group is joined when it is switched on and left when switched off;
- joins a group once: the database's value wins, or this box's value seeds
  an empty row;
- receives rows newer than its cursor and applies them through Kodi;
- sends the user's own edits, merging show lists with the shared value so a
  show another box added meanwhile is kept;
- records EasyTV's own rewrites (``settings_sync.local_write``) as this
  box's own, never as user edits.

A received value is applied only while no add-on settings dialog or add-on
information screen is open, and while no video plays (see
``settings_target`` for why).

The rules for one add-on live in ``settings_target``; this component owns the
connection, this box's identity, the device list and the saved state.

State lives in ``sync_state.json`` (see ``sync_state``); this component is
its only writer.

Logging:
    Logger: 'settings' (via get_logger)
    Key events:
        - settings_sync.start (INFO): Startup reconcile finished
        - settings_sync.start_failed (WARNING): Database unreachable at start,
          random-order picks are not written until the first receive
        - settings_sync.join (INFO): Group joined, with changed keys
        - settings_sync.leave (INFO): Group switched off, values kept
        - settings_sync.receive (INFO): Settings received from another box
        - settings_sync.send (INFO): A user edit sent to the other boxes
        - settings_sync.send_failed (WARNING): Edits kept as pending
        - settings_sync.pending_lost (INFO): A pending edit lost to a newer one
        - settings_sync.unsent_found (INFO): An edit no send saw, queued to send
        - settings_sync.value_rejected (WARNING): Invalid value in the database
        - settings_sync.apply_deferred (DEBUG): Apply put off (screen or playback)
        - settings_sync.apply_retry (WARNING): Apply still not stored after retries
        - settings_sync.id_move (INFO): Show id moves written to the shared row
        - settings_sync.epoch_changed (INFO): Sync data cleared or restored, joining again
        - settings_sync.box_conflict (WARNING): Box id used by another box
        - settings_sync.check_error (WARNING): Background check failed
        - settings_sync.check_recovered (INFO): Background check works again
    See LOGGING.md for full guidelines.
"""
from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING, Callable, Dict, List, Optional, Set, Tuple

from resources.lib.data.settings_sync import GROUPS, TRACKING, active_groups
from resources.lib.service.settings_target import SettingsTarget
from resources.lib.service.sync_state import (
    SyncState,
    box_id,
    fingerprints_conflict,
    host_fingerprint,
    load_sync_state,
    regenerate_box_id,
    save_sync_state,
)
from resources.lib.utils import get_logger

if TYPE_CHECKING:
    import xbmcaddon
    import xbmcgui

    from resources.lib.data.shared_db import SharedDatabase

log = get_logger('settings')

ADDON_ID = 'script.easytv'

# Other devices list the boxes seen lately, so one that runs for weeks without
# a restart has to say it is still there.
_SEEN_INTERVAL_S = 86400

STATUS_OK = 'ok'
STATUS_UNREACHABLE = 'unreachable'
STATUS_WAITING = 'waiting'


class SharedSettings:
    """Join, receive and send the shared settings of the main add-on."""

    def __init__(
        self,
        db: SharedDatabase,
        state_path: str,
        db_name: str,
        is_playing: Callable[[], bool],
        settings_ui_open: Callable[[], bool],
        addon_factory: Callable[[], xbmcaddon.Addon],
        window: xbmcgui.Window,
        notify: Callable[[str, int], None],
    ) -> None:
        self._db = db
        self._path = state_path
        self._db_name = db_name
        self._is_playing = is_playing
        self._settings_ui_open = settings_ui_open
        self._addon_factory = addon_factory
        self._notify = notify
        # Known once the database answered; until then nothing is saved.
        self._main = SettingsTarget(
            ADDON_ID, GROUPS, db, addon_factory, window, self._busy,
            self._others_share,
            load_sync_state(state_path, db_name) if db_name else SyncState())
        # Read once at start without waiting for the network; until a
        # reading with the MAC address is checked, each check reads again.
        self._start_fingerprint = ''
        self._identity_checked = False
        self._reconciled = False
        self._check_failing = False
        self._reachable = False
        # When the database was last read, as HH:MM.
        self._checked = ''
        self._last_seen = 0.0
        # The groups last written to the device list; None writes them again.
        self._listed_groups: Optional[Set[str]] = None
        # The service calls in from its loop and from Kodi's settings
        # callback; the hook can run inside either.
        self._lock = threading.RLock()

    @property
    def _box_id(self) -> str:
        return self._main.box_id

    @_box_id.setter
    def _box_id(self, value: str) -> None:
        self._main.box_id = value

    # -- public ----------------------------------------------------------

    @property
    def reconciled(self) -> bool:
        """True once this box has read the shared values since it started."""
        return self._reconciled

    @property
    def applying(self) -> Set[str]:
        """Setting ids being applied from the database right now."""
        return set(self._main.applying)

    @property
    def checked(self) -> str:
        """When this box last read the shared values (HH:MM); '' if never."""
        return self._checked

    def status(self) -> Tuple[str, int]:
        """Whether sync works, and how many received values wait to be applied."""
        with self._lock:
            waiting = len(self._main.state.deferred)
            if not self._reachable:
                return STATUS_UNREACHABLE, waiting
            return (STATUS_WAITING if waiting else STATUS_OK), waiting

    def sharing(self) -> Tuple[str, List[str]]:
        """This box's id and the groups it has joined, in table order."""
        with self._lock:
            return self._box_id, [g for g in GROUPS if g in self._main.state.joined]

    def start(self) -> bool:
        """
        Reconcile at service start, before the first library refresh.

        Returns False when the database could not be used; this box then
        runs on its local values, marked unreconciled, until a check works.
        """
        with self._lock:
            self._start_fingerprint = host_fingerprint()
            self._box_id, _ = box_id(self._path, self._start_fingerprint)
            try:
                self._run()
            except Exception as e:
                self._main.state.unreconciled = True
                self._save()
                log.warning("Shared settings unavailable at start, using local values",
                            event="settings_sync.start_failed", error=str(e))
                return False
            finally:
                # The service loads its settings after this, changed ones too.
                applied = self._main.take_applied()
            log.info("Shared settings reconciled", event="settings_sync.start",
                     applied=applied, rev=self._main.state.last_applied_rev)
            return True

    def stop(self) -> None:
        """Sync was switched off: take this box off the other devices' lists."""
        with self._lock:
            if not self._reachable:
                return
            try:
                self._db.set_box_groups(self._box_id, [])
            except Exception as e:
                log.debug("Device list not updated", event="settings_sync.stop_error",
                          error=str(e))

    def check(self) -> List[str]:
        """
        Background check: retry put-off applies, send pending edits, receive.

        Returns the setting ids whose local value changed, also when the run
        failed halfway.
        Never raises.
        """
        with self._lock:
            try:
                self._run()
            except Exception as e:
                if not self._check_failing:
                    log.warning("Settings sync check failed", event="settings_sync.check_error",
                                error=str(e))
                self._check_failing = True
                self._reachable = False
                return self._main.take_applied()
            if self._check_failing:
                log.info("Settings sync check works again",
                         event="settings_sync.check_recovered")
                self._check_failing = False
            return self._main.take_applied()

    def on_local_change(self) -> List[str]:
        """
        Send the user's edits of shared settings, and join or leave the
        groups the user switched on or off. Never raises.

        Returns the setting ids whose local value now holds other boxes'
        changes (a merged show list, or a joined group's values): the
        caller handles those as received, not as the user's own edit.
        """
        with self._lock:
            if TRACKING not in self._main.state.joined:
                return []
            active = active_groups(self._addon_factory())
            changed, failed = self._main.send_edits(active)
            if failed:
                self._reachable = False
            if changed:
                self._save()
            if self._listed_groups != set(active):
                try:
                    self._run()
                except Exception as e:
                    self._reachable = False
                    log.warning("Setting groups not updated yet, trying again later",
                                event="settings_sync.check_error", error=str(e))
            return self._main.take_applied()

    def local_write(self, setting_id: str, value: str, id_moves: Dict[str, str]) -> None:
        """
        Hook for ``settings_sync.local_write``: EasyTV rewrote a setting,
        so it is not seen as a user edit (see
        ``SettingsTarget.record_local_write``). Never raises.
        """
        with self._lock:
            try:
                if self._main.record_local_write(setting_id, value, id_moves):
                    self._save()
            except Exception as e:
                log.warning("Settings sync could not record a local rewrite",
                            event="settings_sync.check_error", key=setting_id, error=str(e))

    # -- one run ---------------------------------------------------------

    def _connect(self) -> None:
        """Check the database answers; learn its name the first time."""
        # is_available() respects the shared backoff, so a database that is
        # down costs nothing on most checks.
        if not self._db.is_available():
            raise ConnectionError("shared database unavailable")
        if not self._db.ensure_settings_tables():
            raise RuntimeError("shared settings tables unavailable")
        if not self._db_name:
            self._db_name = self._db.database_name
            unreconciled = self._main.state.unreconciled
            self._main.state = load_sync_state(self._path, self._db_name)
            self._main.state.unreconciled = unreconciled

    def _check_identity(self) -> None:
        """
        Make sure no other box uses this box's id (a copied system image).

        Only a fingerprint with the MAC address can tell, so until one is
        read the check runs again on each background check.
        """
        fingerprint = self._start_fingerprint or host_fingerprint()
        self._start_fingerprint = ''
        listed_as = self._box_id
        self._box_id, _ = box_id(self._path, fingerprint)
        has_mac = not fingerprint.endswith('|')
        registered = self._db.get_box_fingerprint(self._box_id)
        if registered is not None and not has_mac:
            # Network not ready yet: keep the fingerprint on record.
            fingerprint = registered
        if registered is not None and fingerprints_conflict(registered, fingerprint):
            old = self._box_id
            self._box_id = regenerate_box_id(self._path, fingerprint)
            log.warning("Box id already used by another box, new id made",
                        event="settings_sync.box_conflict",
                        old_box_id=old, box_id=self._box_id)
        if self._box_id != listed_as:
            self._listed_groups = None
        self._db.touch_box(self._box_id, fingerprint)
        self._identity_checked = has_mac
        self._last_seen = time.monotonic()

    def _run(self) -> None:
        """Receive, send, and join or leave groups; what changed here is kept by the target."""
        self._connect()
        if not self._identity_checked or time.monotonic() - self._last_seen > _SEEN_INTERVAL_S:
            self._check_identity()
        rev, epoch = self._db.get_settings_meta()
        if self._main.is_stale(rev, epoch) and self._main.state.epoch:
            # The device list was cleared too.
            self._check_identity()
            self._listed_groups = None
        active = active_groups(self._addon_factory())
        self._main.sync(active, rev, epoch)
        for group, count in self._main.take_announcements():
            self._notify(group, count)
        joined = self._main.state.joined
        if self._listed_groups != joined:
            self._db.set_box_groups(self._box_id, [g for g in GROUPS if g in joined])
            self._listed_groups = set(joined)
        self._main.state.unreconciled = False
        self._reconciled = True
        self._reachable = True
        self._checked = time.strftime('%H:%M')
        self._save()

    def _busy(self) -> bool:
        return bool(self._settings_ui_open() or self._is_playing())

    def _others_share(self, group: str) -> bool:
        """
        Whether another active device shares the group, so its shared values
        win a join. The tracking group always takes the shared values: the
        shared next episodes depend on it.
        """
        return group == TRACKING or any(
            group in device.groups for device in self._db.get_devices()
            if device.box_id != self._box_id)

    def _save(self) -> None:
        if self._db_name:
            save_sync_state(self._path, self._db_name, self._main.state)
