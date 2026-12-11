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
information screen is open, and while no video plays. While one is open,
``setSetting`` either lands only in the open dialog (dropped on Cancel), or
the information screen keeps an older copy of the settings and saves it
over the applied value when the user presses OK in Configure; that undo
would then look like a user edit. Applies put off this way are retried by
the next check.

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

import json
import threading
import time
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Set, Tuple

from resources.lib.constants import PROP_SYNC_APPLYING, SETTINGS_DEFERRED_WARN_AFTER
from resources.lib.data.settings_sync import (
    GROUPS,
    SHOW_DICT_KEYS,
    TRACKING,
    active_groups,
    merge_show_dict,
    parse_show_dict,
    validate_value,
)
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
_GROUP_OF: Dict[str, str] = {key: group for group, keys in GROUPS.items() for key in keys}

# Other devices list the boxes seen lately, so one that runs for weeks without
# a restart has to say it is still there.
_SEEN_INTERVAL_S = 86400

STATUS_OK = 'ok'
STATUS_UNREACHABLE = 'unreachable'
STATUS_WAITING = 'waiting'


def _show_ids(value: str) -> Set[str]:
    return set(parse_show_dict(value))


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
        self._window = window
        self._notify = notify
        # Known once the database answered; until then nothing is saved.
        self._state: SyncState = (load_sync_state(state_path, db_name) if db_name
                                  else SyncState())
        self._box_id = ''
        # Read once at start without waiting for the network; until a
        # reading with the MAC address is checked, each check reads again.
        self._start_fingerprint = ''
        self._identity_checked = False
        self._reconciled = False
        self._applying: Set[str] = set()
        self._rejected: Set[Tuple[str, int]] = set()
        self._check_failing = False
        self._reachable = False
        # When the database was last read, as HH:MM.
        self._checked = ''
        self._last_seen = 0.0
        # Settings whose local value changed and nobody was told yet.
        self._applied: Set[str] = set()
        # The groups last written to the device list; None writes them again.
        self._listed_groups: Optional[Set[str]] = None
        # The service calls in from its loop and from Kodi's settings
        # callback; the hook can run inside either.
        self._lock = threading.RLock()

    # -- public ----------------------------------------------------------

    @property
    def reconciled(self) -> bool:
        """True once this box has read the shared values since it started."""
        return self._reconciled

    @property
    def applying(self) -> Set[str]:
        """Setting ids being applied from the database right now."""
        return set(self._applying)

    @property
    def checked(self) -> str:
        """When this box last read the shared values (HH:MM); '' if never."""
        return self._checked

    def status(self) -> Tuple[str, int]:
        """Whether sync works, and how many received values wait to be applied."""
        with self._lock:
            waiting = len(self._state.deferred)
            if not self._reachable:
                return STATUS_UNREACHABLE, waiting
            return (STATUS_WAITING if waiting else STATUS_OK), waiting

    def sharing(self) -> Tuple[str, List[str]]:
        """This box's id and the groups it has joined, in table order."""
        with self._lock:
            return self._box_id, [g for g in GROUPS if g in self._state.joined]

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
                self._state.unreconciled = True
                self._save()
                log.warning("Shared settings unavailable at start, using local values",
                            event="settings_sync.start_failed", error=str(e))
                return False
            finally:
                # The service loads its settings after this, changed ones too.
                applied = self._take_applied()
            log.info("Shared settings reconciled", event="settings_sync.start",
                     applied=applied, rev=self._state.last_applied_rev)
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

    def _take_applied(self) -> List[str]:
        """
        The settings changed here since this was last asked.

        Also after a run that failed halfway: a change nobody hears of is
        taken for the user's own edit by the settings callback.
        """
        applied = sorted(self._applied)
        self._applied.clear()
        return applied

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
                return self._take_applied()
            if self._check_failing:
                log.info("Settings sync check works again",
                         event="settings_sync.check_recovered")
                self._check_failing = False
            return self._take_applied()

    def on_local_change(self) -> List[str]:
        """
        Send the user's edits of shared settings, and join or leave the
        groups the user switched on or off. Never raises.

        Returns the setting ids whose local value now holds other boxes'
        changes (a merged show list, or a joined group's values): the
        caller handles those as received, not as the user's own edit.
        """
        with self._lock:
            if TRACKING not in self._state.joined:
                return []
            addon = self._addon_factory()
            active = active_groups(addon)
            # Before anything is sent: a group switched off in this save must
            # not send what else the save changed.
            changed = self._leave_groups(active)
            kept: List[str] = []
            error = "shared database unavailable"
            # Asked once, when there is something to send.
            online: Optional[bool] = None
            for key in self._keys():
                if key in self._applying:
                    continue
                current = validate_value(key, addon.getSetting(key))
                snap = self._state.snapshot.get(key)
                if current is None or (snap is not None and snap['value'] == current):
                    continue
                changed = True
                seen = self._seen_rev(key)
                if online is None:
                    online = self._db.is_available()
                if online:
                    try:
                        self._send(key, current, if_rev_at_most=None)
                        self._state.pending.pop(key, None)
                        continue
                    except Exception as e:
                        # With the database host gone every further try would
                        # hold up the service for its connect timeouts.
                        online = False
                        error = str(e)
                self._state.pending[key] = seen
                kept.append(key)
            if kept:
                self._reachable = False
                log.warning("Settings edits kept to send later",
                            event="settings_sync.send_failed", keys=kept, error=error)
            if changed:
                self._save()
            if self._listed_groups != set(active):
                try:
                    self._run()
                except Exception as e:
                    self._reachable = False
                    log.warning("Setting groups not updated yet, trying again later",
                                event="settings_sync.check_error", error=str(e))
            return self._take_applied()

    def local_write(self, setting_id: str, value: str, id_moves: Dict[str, str]) -> None:
        """
        Hook for ``settings_sync.local_write``: EasyTV rewrote a setting.

        The snapshot takes the new value, so it is not seen as a user edit.
        Id moves after a library rebuild are written to the shared row,
        only while that row still holds exactly the ids from before the
        move; shows removed here because this library lacks them are never
        removed from the shared row. Never raises.
        """
        with self._lock:
            try:
                normal = validate_value(setting_id, value)
                if normal is None or _GROUP_OF.get(setting_id) not in self._state.joined:
                    return
                snap = self._state.snapshot.get(setting_id, {'value': normal, 'rev': 0})
                before = snap['value']
                self._state.snapshot[setting_id] = {'value': normal, 'rev': snap['rev']}
                if id_moves and setting_id in SHOW_DICT_KEYS:
                    self._write_id_moves(setting_id, before, normal, id_moves)
                self._save()
            except Exception as e:
                log.warning("Settings sync could not record a local rewrite",
                            event="settings_sync.check_error", key=setting_id, error=str(e))

    # -- groups ----------------------------------------------------------

    def _keys(self) -> List[str]:
        """The settings of the groups this box has joined."""
        return [key for group, keys in GROUPS.items() if group in self._state.joined
                for key in keys]

    def _leave_groups(self, active: List[str]) -> bool:
        """
        Stop sharing the joined groups that are not in ``active``.

        This box keeps its current values. What it knew about the group is
        dropped, so switching it on again joins afresh.
        """
        left = self._state.joined - set(active)
        for group in sorted(left):
            for key in GROUPS.get(group, ()):
                for known in (self._state.snapshot, self._state.pending, self._state.deferred):
                    known.pop(key, None)
            self._state.joined.discard(group)
            self._state.unannounced.pop(group, None)
            log.info("Stopped sharing settings", event="settings_sync.leave", group=group)
        return bool(left)

    def _seen_rev(self, key: str) -> int:
        """The newest revision of a setting this box knows."""
        return max(self._state.last_applied_rev,
                   self._state.snapshot.get(key, {}).get('rev', 0))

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
            unreconciled = self._state.unreconciled
            self._state = load_sync_state(self._path, self._db_name)
            self._state.unreconciled = unreconciled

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
        """Receive, send, and join or leave groups; what changed here is in ``_applied``."""
        self._connect()
        if not self._identity_checked or time.monotonic() - self._last_seen > _SEEN_INTERVAL_S:
            self._check_identity()
        rev, epoch = self._db.get_settings_meta()
        # A counter behind this box's means an older backup was put back: new
        # changes would get revisions this box takes for already received.
        if epoch != self._state.epoch or rev < self._state.last_applied_rev:
            if self._state.epoch:
                log.info("Shared sync data was cleared or restored, joining again",
                         event="settings_sync.epoch_changed", rev=rev,
                         last_rev=self._state.last_applied_rev)
                # The device list was cleared too.
                self._check_identity()
                self._listed_groups = None
            pending = bool(self._state.pending)
            self._state = SyncState(epoch=epoch)
            if pending:
                log.info("Unsent settings edits dropped with the cleared data",
                         event="settings_sync.pending_lost", reason="epoch")
        active = active_groups(self._addon_factory())
        self._leave_groups(active)
        self._queue_unsent_edits()
        if not self._busy():
            self._retry_deferred()
        self._send_pending()
        if rev > self._state.last_applied_rev:
            self._receive()
            self._state.last_applied_rev = max(self._state.last_applied_rev, rev)
        # After the receive, so every row up to ``rev`` is known here.
        for group in active:
            if group not in self._state.joined:
                self._join(group)
        self._announce_joins()
        if self._listed_groups != self._state.joined:
            self._db.set_box_groups(self._box_id,
                                    [g for g in GROUPS if g in self._state.joined])
            self._listed_groups = set(self._state.joined)
        self._state.unreconciled = False
        self._reconciled = True
        self._reachable = True
        self._checked = time.strftime('%H:%M')
        self._save()

    def _busy(self) -> bool:
        return bool(self._settings_ui_open() or self._is_playing())

    def _own_values_win(self, group: str) -> bool:
        """
        Whether a join keeps this box's values instead of the shared ones.

        Rows stay behind when the last box leaves a group, so without
        another box in it they are old values nobody uses. The tracking
        group has no such moment: the shared next episodes depend on it.
        """
        return group != TRACKING and not any(
            group in device.groups for device in self._db.get_devices()
            if device.box_id != self._box_id)

    def _join(self, group: str) -> None:
        own_wins = self._own_values_win(group)
        rows = self._db.get_setting_rows(ADDON_ID, GROUPS[group], 0)
        addon = self._addon_factory()
        self._state.unannounced.setdefault(group, 0)
        changes: Dict[str, Tuple[str, str]] = {}
        for key in GROUPS[group]:
            local = validate_value(key, addon.getSetting(key))
            if key in rows:
                value, rev = rows[key]
                if own_wins and local is not None and validate_value(key, value) != local:
                    written = self._db.write_setting(ADDON_ID, key, local, self._box_id,
                                                     if_rev_at_most=rev)
                    if written is not None:
                        value, rev = local, written
                    else:
                        # Another box joined just now and its value is newer.
                        value, rev = self._db.get_setting_rows(ADDON_ID, [key], 0)[key]
            elif local is None:
                # Nothing valid to offer the other boxes; a later edit sends it.
                continue
            else:
                value, rev = self._db.seed_setting(ADDON_ID, key, local, self._box_id)
            self._state.snapshot[key] = {'value': local or '', 'rev': 0}
            if self._apply(key, value, rev):
                changes[key] = (local or '', self._state.snapshot[key]['value'])
            # Only without a gap: a revision skipped here is a change to
            # another group, still to be received.
            if rev == self._state.last_applied_rev + 1:
                self._state.last_applied_rev = rev
        self._state.joined.add(group)
        log.info("Joined shared settings", event="settings_sync.join", group=group,
                 changed={k: {'old': o, 'new': n} for k, (o, n) in changes.items()} or None)

    def _announce_joins(self) -> None:
        """Say how many settings a join changed, once all of them are applied."""
        for group, count in list(self._state.unannounced.items()):
            if any(key in self._state.deferred for key in GROUPS.get(group, ())):
                continue
            del self._state.unannounced[group]
            if count:
                self._notify(group, count)

    def _queue_unsent_edits(self) -> None:
        """
        Queue edits no send saw: made while the database was down at Kodi
        start (the state was not loaded yet) or while sync was off.

        They go out like any kept edit, conditional on the revision this
        box last received, so a newer change from another box still wins.
        """
        addon = self._addon_factory()
        for key in self._keys():
            snap = self._state.snapshot.get(key)
            if snap is None or key in self._state.pending or key in self._applying:
                continue
            current = validate_value(key, addon.getSetting(key))
            if current is not None and current != snap['value']:
                self._state.pending[key] = self._seen_rev(key)
                log.info("Unsent settings edit found", event="settings_sync.unsent_found",
                         key=key)

    def _retry_deferred(self) -> None:
        for key in list(self._state.deferred):
            since = self._state.snapshot.get(key, {}).get('rev', 0)
            row = self._db.get_setting_rows(ADDON_ID, [key], since).get(key)
            if row is None:
                self._state.deferred.pop(key, None)
                continue
            self._apply(key, *row)

    def _receive(self) -> None:
        rows = self._db.get_setting_rows(ADDON_ID, self._keys(), self._state.last_applied_rev)
        applied: List[str] = []
        for key, (value, rev) in sorted(rows.items(), key=lambda item: item[1][1]):
            snap = self._state.snapshot.get(key)
            # This box's own write, already applied when it was sent.
            if not (snap is not None and rev <= snap['rev']) and self._apply(key, value, rev):
                applied.append(key)
            self._state.last_applied_rev = max(self._state.last_applied_rev, rev)
        if applied:
            log.info("Settings received from other boxes", event="settings_sync.receive",
                     keys=applied, rev=self._state.last_applied_rev)

    def _send_pending(self) -> None:
        """Send edits kept while the database was down."""
        for key, seen in list(self._state.pending.items()):
            current = validate_value(key, self._addon_factory().getSetting(key))
            if current is None:
                self._state.pending.pop(key)
                continue
            if self._send(key, current, if_rev_at_most=seen) is None:
                log.info("Unsent settings edit lost to a newer one from another box",
                         event="settings_sync.pending_lost", key=key, seen_rev=seen)
                row = self._db.get_setting_rows(ADDON_ID, [key], 0).get(key)
                if row is not None:
                    self._apply(key, *row)
            self._state.pending.pop(key)

    # -- apply and send --------------------------------------------------

    def _apply(self, key: str, raw: Any, rev: int) -> bool:
        """
        Apply a value read from the database. True when the local value changed.

        Every value is validated first. While a settings screen is open or
        a video plays, the key is put off and retried by a later check.
        """
        value = validate_value(key, raw)
        if value is None:
            # It replaced the value that was waiting, so nothing is left to apply.
            self._state.deferred.pop(key, None)
            if (key, rev) not in self._rejected:
                self._rejected.add((key, rev))
                log.warning("Invalid shared setting ignored",
                            event="settings_sync.value_rejected", key=key, rev=rev,
                            length=len(raw) if isinstance(raw, str) else None)
            return False
        snap = self._state.snapshot.get(key)
        local = validate_value(key, self._addon_factory().getSetting(key))
        if local == value:
            self._state.snapshot[key] = {'value': value, 'rev': rev}
            self._state.deferred.pop(key, None)
            return False
        if self._busy():
            self._state.deferred.setdefault(key, 0)
            log.debug("Shared setting apply put off", event="settings_sync.apply_deferred",
                      key=key, rev=rev)
            return False
        self._applying.add(key)
        self._window.setProperty(PROP_SYNC_APPLYING, json.dumps(sorted(self._applying)))
        # The snapshot takes the value before Kodi stores it, so the
        # settings-changed callback this write triggers finds nothing to send.
        self._state.snapshot[key] = {'value': value, 'rev': rev}
        try:
            self._addon_factory().setSetting(key, value)
            stored = validate_value(key, self._addon_factory().getSetting(key))
        finally:
            self._applying.discard(key)
            self._window.setProperty(
                PROP_SYNC_APPLYING, json.dumps(sorted(self._applying)) if self._applying else '')
        if stored == value:
            self._state.deferred.pop(key, None)
            self._applied.add(key)
            group = _GROUP_OF[key]
            if group in self._state.unannounced:
                self._state.unannounced[group] += 1
            return True
        self._state.snapshot[key] = {'value': stored or '',
                                     'rev': snap['rev'] if snap else 0}
        tries = self._state.deferred.get(key, 0) + 1
        self._state.deferred[key] = tries
        if tries >= SETTINGS_DEFERRED_WARN_AFTER:
            log.warning("Shared setting still not stored", event="settings_sync.apply_retry",
                        key=key, tries=tries)
        else:
            log.debug("Shared setting not stored yet", event="settings_sync.apply_retry",
                      key=key, tries=tries)
        return False

    def _send(self, key: str, current: str, if_rev_at_most: Optional[int]) -> Optional[int]:
        """
        Write the user's edit, and apply other boxes' changes merged into it.

        Returns the new revision, None when a conditional write lost.
        Errors propagate.
        """
        value = current
        if key in SHOW_DICT_KEYS:
            row = self._db.get_setting_rows(ADDON_ID, [key], 0).get(key)
            shared = validate_value(key, row[0]) if row else None
            snap = self._state.snapshot.get(key, {'value': '{}'})
            merged = merge_show_dict(parse_show_dict(shared or snap['value']),
                                     parse_show_dict(snap['value']),
                                     parse_show_dict(current))
            value = validate_value(key, str(merged)) or current
        rev = self._db.write_setting(ADDON_ID, key, value, self._box_id,
                                     if_rev_at_most=if_rev_at_most)
        if rev is None:
            return None
        log.info("Settings edit sent", event="settings_sync.send", key=key, rev=rev)
        if value == current:
            self._state.snapshot[key] = {'value': value, 'rev': rev}
            return rev
        # Shows other boxes added meanwhile come back into this box's list.
        # Until that apply lands (it waits while a settings screen is open),
        # the snapshot holds what this box has, under an older revision: a
        # later save then sees no edit, and the retry finds the newer row.
        old_rev = self._state.snapshot.get(key, {}).get('rev', 0)
        self._state.snapshot[key] = {'value': current, 'rev': min(old_rev, rev - 1)}
        self._apply(key, value, rev)
        return rev

    def _write_id_moves(self, key: str, before: str, after: str,
                        id_moves: Dict[str, str]) -> None:
        try:
            row = self._db.get_setting_rows(ADDON_ID, [key], 0).get(key)
            shared = validate_value(key, row[0]) if row else None
            if row is None or shared is None or _show_ids(shared) != _show_ids(before):
                return
            moved: Dict[str, str] = {}
            titles = parse_show_dict(after)
            for show_id, title in parse_show_dict(shared).items():
                new_id = id_moves.get(show_id, show_id)
                moved[new_id] = titles.get(new_id, title)
            value = validate_value(key, str(moved))
            if value is None:
                return
            rev = self._db.write_setting(ADDON_ID, key, value, self._box_id,
                                         if_rev_at_most=row[1])
            if rev is not None:
                self._state.snapshot[key] = {'value': after, 'rev': rev}
                log.info("Show id moves written to the shared list",
                         event="settings_sync.id_move", key=key, moves=id_moves, rev=rev)
        except Exception as e:
            log.debug("Show id moves not written", event="settings_sync.id_move",
                      key=key, error=str(e))

    def _save(self) -> None:
        if self._db_name:
            save_sync_state(self._path, self._db_name, self._state)
