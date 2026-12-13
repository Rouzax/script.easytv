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
  box's own, never as user edits;
- does the same for every clone this device shares (``shared_clones``),
  each with its own state, after the main add-on. Clones have no service,
  so their edits are noticed by the modification time of their settings
  file (``check_clone_edits``). A clone that is outdated, disabled or
  missing is paused with its state kept: a clone update passes through all
  three for a few seconds.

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
        - settings_sync.clone_paused (INFO): A shared clone cannot be synced now
          (``reason``: other_version, disabled, missing); state kept
        - settings_sync.clone_resumed (INFO): A paused clone can be synced again
          (``was``: the reason it was paused)
        - settings_sync.clone_error (WARNING): One clone's sync failed; the
          others go on (logged once until it works again)
        - settings_sync.settings_lost (WARNING): An add-on lost its settings,
          joining again with the shared values
    See LOGGING.md for full guidelines.
"""
from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING, Callable, Dict, List, Optional, Set, Tuple

from resources.lib.data.clone_choices import CHOICE_KEYS
from resources.lib.data.clones import MISSING, READY, clean_name
from resources.lib.data.settings_sync import (
    CLONE_KEYS,
    GROUPS,
    TRACKING,
    active_groups,
    shared_clone_ids,
)
from resources.lib.service.settings_target import SettingsTarget
from resources.lib.service.sync_state import (
    SyncState,
    box_id,
    fingerprints_conflict,
    host_fingerprint,
    load_clone_states,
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
# A clone shares all its group settings under one switch.
CLONE_GROUP = 'clone'
_CLONE_GROUPS: Dict[str, Tuple[str, ...]] = {CLONE_GROUP: CLONE_KEYS}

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
        clone_factory: Callable[[str], xbmcaddon.Addon],
        availability: Callable[[str], str],
        settings_mtime: Callable[[str], int],
        heartbeat: Callable[[], None],
    ) -> None:
        self._db = db
        self._path = state_path
        self._db_name = db_name
        self._is_playing = is_playing
        self._settings_ui_open = settings_ui_open
        self._addon_factory = addon_factory
        self._notify = notify
        self._clone_factory = clone_factory
        self._availability = availability
        self._settings_mtime = settings_mtime
        self._heartbeat = heartbeat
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
        self._clones: Dict[str, SettingsTarget] = (
            self._clone_targets(load_clone_states(state_path, db_name)) if db_name else {})
        # Per clone: settings.xml time last handled, name, why it is paused,
        # whether it failed, and the keys changed here nobody was told of.
        self._clone_mtimes: Dict[str, int] = {}
        self._clone_names: Dict[str, str] = {}
        self._clone_paused: Dict[str, str] = {}
        self._clone_failing: Set[str] = set()
        self._clone_applied: Dict[str, Set[str]] = {}
        # Clones synced in the last run (shared and ready).
        self._active_clones: Set[str] = set()
        # The clone ids last handled, and last written to the device list.
        self._handled_clones: Optional[List[str]] = None
        self._listed_clones: Optional[Dict[str, str]] = None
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
            waiting = len(self._main.state.deferred) + sum(
                len(self._clones[cid].state.deferred) for cid in self._active_clones)
            if not self._reachable:
                return STATUS_UNREACHABLE, waiting
            return (STATUS_WAITING if waiting else STATUS_OK), waiting

    def sharing(self) -> Tuple[str, List[str]]:
        """This box's id and the groups it has joined, in table order."""
        with self._lock:
            return self._box_id, [g for g in GROUPS if g in self._main.state.joined]

    @property
    def clones_checked(self) -> bool:
        """Whether the first background check has looked at the clones."""
        with self._lock:
            return self._handled_clones is not None

    def sharing_clones(self) -> List[str]:
        """The clones this box has joined."""
        with self._lock:
            return sorted(cid for cid, target in self._clones.items() if target.state.joined)

    def take_applied_clones(self) -> Dict[str, List[str]]:
        """
        Clone id to the keys changed there since this was last asked. A
        clone whose join completed is in it even without changed keys.
        """
        with self._lock:
            applied = {cid: sorted(keys) for cid, keys in self._clone_applied.items()}
            self._clone_applied.clear()
            return applied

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
                self._db.set_box_clones(self._box_id, {})
                self._listed_clones = None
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
            addon = self._addon_factory()
            active = active_groups(addon)
            self._main.new_look()
            changed, failed = self._main.send_edits(active)
            if failed:
                self._reachable = False
            if changed:
                self._save()
            if self._listed_groups != set(active):
                try:
                    self._run(new_look=False)
                except Exception as e:
                    self._reachable = False
                    log.warning("Setting groups not updated yet, trying again later",
                                event="settings_sync.check_error", error=str(e))
            # Only when the switch changed: a paused clone must not cost a
            # run on every save of the main add-on's settings. Not before the
            # first background check (None): saves during the service start
            # would sync the clones before the main add-on caught up.
            clone_ids = shared_clone_ids(addon)
            if self._handled_clones is not None and clone_ids != self._handled_clones:
                self._sync_clones(clone_ids)
            return self._main.take_applied()

    def check_clones(self) -> None:
        """Background check of every shared clone, after the main add-on. Never raises."""
        with self._lock:
            if self._reconciled:
                self._sync_clones(shared_clone_ids(self._addon_factory()))

    def check_clone_edits(self) -> bool:
        """
        Send the edits of clones whose settings file changed since it was
        last handled. True when something was sent or applied. Never raises.
        """
        with self._lock:
            if not self._reconciled or not self._active_clones:
                return False
            changed = looked = False
            for cid in sorted(self._active_clones):
                mtime = self._settings_mtime(cid)
                if mtime == self._clone_mtimes.get(cid):
                    continue
                # Kodi writes the file when the screen closes; until then
                # the values read here may not be the user's last word.
                if self._settings_ui_open():
                    break
                if self._availability(cid) != READY:
                    continue
                target = self._clones[cid]
                looked = True
                try:
                    target.new_look()
                    sent, failed = target.send_edits([CLONE_GROUP])
                    if failed:
                        self._reachable = False
                    changed = self._clone_done(cid, target, mtime) or sent or changed
                    self._clone_works(cid)
                except Exception as e:
                    self._clone_failed(cid, target, e)
            if looked:
                self._save()
            return changed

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

    # -- clones ------------------------------------------------------------

    def _clone_targets(self, states: Dict[str, SyncState]) -> Dict[str, SettingsTarget]:
        return {cid: self._clone_target(cid, state) for cid, state in states.items()}

    def _clone_target(self, cid: str, state: Optional[SyncState] = None) -> SettingsTarget:
        return SettingsTarget(
            cid, _CLONE_GROUPS, self._db, lambda: self._clone_factory(cid), None,
            self._busy, lambda _group: self._clone_shared_elsewhere(cid),
            state or SyncState(), CHOICE_KEYS)

    def _clone_shared_elsewhere(self, cid: str) -> bool:
        return any(cid in device.clones for device in self._db.get_devices()
                   if device.box_id != self._box_id)

    def _clone_done(self, cid: str, target: SettingsTarget, mtime: int) -> bool:
        """
        After a run or a send: remember the file time and what changed.

        ``mtime`` is the time read before the settings were: a save during
        the run must still look new to the next watch. The run's own writes
        then cost one send that finds nothing.
        """
        # A held look sent nothing; its edits must still be noticed later.
        if not target.held:
            self._clone_mtimes[cid] = mtime
        applied = target.take_applied()
        if applied or target.take_joined():
            self._clone_applied.setdefault(cid, set()).update(applied)
        for _group, count in target.take_announcements():
            self._notify(cid, count)
        return bool(applied)

    def _clone_works(self, cid: str) -> None:
        if cid in self._clone_failing:
            self._clone_failing.discard(cid)
            log.info("Settings sync check works again", event="settings_sync.check_recovered",
                     addon_id=cid)

    def _pause(self, cid: str, reason: str, listed: Dict[str, str]) -> None:
        """A clone that cannot be synced now: its state is kept."""
        self._active_clones.discard(cid)
        if self._clone_paused.get(cid) != reason:
            self._clone_paused[cid] = reason
            log.info("Shared clone paused", event="settings_sync.clone_paused",
                     addon_id=cid, reason=reason)
        # A clone that is gone is off this device's list for good.
        if reason != MISSING:
            listed[cid] = self._clone_names.get(cid, cid)

    def _clone_applied_keep(self, cid: str, target: SettingsTarget) -> None:
        # What was applied before a failure is still news to the service.
        applied = target.take_applied()
        if applied:
            self._clone_applied.setdefault(cid, set()).update(applied)

    def _clone_failed(self, cid: str, target: SettingsTarget, error: Exception) -> None:
        self._clone_applied_keep(cid, target)
        if cid not in self._clone_failing:
            self._clone_failing.add(cid)
            log.warning("Settings sync failed for a clone", event="settings_sync.clone_error",
                        addon_id=cid, error=str(error))

    def _sync_clones(self, clone_ids: List[str]) -> None:
        """Sync the shared clones and leave the others. Never raises."""
        self._handled_clones = clone_ids
        # Leaving is local: a clone switched off while the database is down
        # must not go on sending the edits the watch notices.
        for cid, target in self._clones.items():
            if cid not in clone_ids and target.state.joined:
                target.leave([])
        self._active_clones &= set(clone_ids)
        if not clone_ids and not self._listed_clones and not self.sharing_clones():
            return
        try:
            self._connect()
            rev, epoch = self._db.get_settings_meta()
        except Exception as e:
            self._reachable = False
            log.debug("Clones not synced, database unavailable",
                      event="settings_sync.check_error", error=str(e))
            return
        listed: Dict[str, str] = {}
        complete = True
        for cid in clone_ids:
            target = self._clones.get(cid) or self._clones.setdefault(
                cid, self._clone_target(cid))
            reason = self._availability(cid)
            if reason != READY:
                self._pause(cid, reason, listed)
                continue
            was = self._clone_paused.pop(cid, None)
            if was is not None:
                log.info("Shared clone resumed", event="settings_sync.clone_resumed",
                         addon_id=cid, was=was)
            # A clone that joins first writes every setting on its own.
            self._heartbeat()
            target.box_id = self._box_id
            target.new_look()
            try:
                self._clone_names[cid] = clean_name(
                    self._clone_factory(cid).getAddonInfo('name'), cid)
                known = self._clone_mtimes.get(cid)
                mtime = self._settings_mtime(cid)
                if known is not None and target.state.joined and not self._settings_ui_open() \
                        and mtime != known:
                    # The user's own save: sent as made, so a check that
                    # comes before the watch does not queue it conditionally.
                    target.send_edits([CLONE_GROUP])
                target.sync([CLONE_GROUP], rev, epoch, queue_unsent=known is None)
                self._clone_done(cid, target, mtime)
                self._clone_works(cid)
                self._active_clones.add(cid)
            except Exception as e:
                reason = self._availability(cid)
                if reason != READY:
                    # An update or a disable in the middle of the run: the
                    # same pause as when it starts that way, not an error.
                    self._clone_applied_keep(cid, target)
                    self._pause(cid, reason, listed)
                    continue
                self._clone_failed(cid, target, e)
                if cid in (self._listed_clones or {}):
                    listed[cid] = self._clone_names.get(cid, cid)
                if not self._db.is_available():
                    self._reachable = False
                    complete = False
                    break
                continue
            if target.state.joined:
                listed[cid] = self._clone_names[cid]
        self._active_clones &= set(clone_ids)
        if complete and listed != self._listed_clones:
            try:
                self._db.set_box_clones(self._box_id, listed)
                self._listed_clones = listed
            except Exception as e:
                log.debug("Clone list not updated", event="settings_sync.check_error",
                          error=str(e))
        self._save()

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
            self._clones = self._clone_targets(load_clone_states(self._path, self._db_name))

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

    def _run(self, new_look: bool = True) -> None:
        """
        Receive, send, and join or leave groups; what changed here is kept by
        the target. ``new_look`` is False inside a save that already looked.
        """
        if new_look:
            self._main.new_look()
        # A stale state is replaced by the sync below, flag and all.
        catching_up = self._main.state.unreconciled
        self._connect()
        if not self._identity_checked or time.monotonic() - self._last_seen > _SEEN_INTERVAL_S:
            self._check_identity()
        rev, epoch = self._db.get_settings_meta()
        if self._main.is_stale(rev, epoch) and self._main.state.epoch:
            # The device list was cleared too.
            self._check_identity()
            self._listed_groups = None
            self._listed_clones = None
        active = active_groups(self._addon_factory())
        self._main.sync(active, rev, epoch)
        for group, count in self._main.take_announcements():
            self._notify(group, count)
        joined = self._main.state.joined
        if self._listed_groups != joined:
            self._db.set_box_groups(self._box_id, [g for g in GROUPS if g in joined])
            self._listed_groups = set(joined)
        if catching_up:
            log.info("Shared settings caught up after a start without them",
                     event="settings_sync.caught_up", rev=rev)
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
            save_sync_state(self._path, self._db_name, self._main.state,
                            {cid: target.state for cid, target in self._clones.items()})
