#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
#  Copyright (C) 2024-2026 Rouzax
#
#  SPDX-License-Identifier: GPL-3.0-or-later
#  See LICENSE.txt for more information.
#
"""
The join, receive and send rules of settings sync for one add-on.

``SharedSettings`` owns the connection, this box's identity and the device
list; each add-on whose settings are shared gets one ``SettingsTarget``
with its own saved state and its own revision cursor, so a target that
cannot be synced never holds up another.

A received value is applied only while ``busy()`` is false (no settings
screen or information screen open, no video playing). While one is open,
``setSetting`` either lands only in the open dialog (dropped on Cancel), or
the information screen keeps an older copy of the settings and saves it
over the applied value when the user presses OK in Configure; that undo
would then look like a user edit. Applies put off this way are retried by
the next check.

Logging:
    Logger: 'settings' (via get_logger)
    Key events: settings_sync.join, leave, receive, send, send_failed,
    pending_lost, unsent_found, value_rejected, apply_deferred,
    apply_retry, id_move, epoch_changed (see shared_settings.py)
    See LOGGING.md for full guidelines.
"""
from __future__ import annotations

import json
from typing import (
    TYPE_CHECKING,
    Any,
    Callable,
    Dict,
    List,
    Mapping,
    Optional,
    Sequence,
    Set,
    Tuple,
)

from resources.lib.constants import PROP_SYNC_APPLYING, SETTINGS_DEFERRED_WARN_AFTER
from resources.lib.data.settings_sync import (
    SHOW_DICT_KEYS,
    merge_show_dict,
    parse_show_dict,
    validate_value,
)
from resources.lib.service.sync_state import SyncState
from resources.lib.utils import get_logger

if TYPE_CHECKING:
    import xbmcaddon
    import xbmcgui

    from resources.lib.data.shared_db import SharedDatabase

log = get_logger('settings')


def _show_ids(value: str) -> Set[str]:
    return set(parse_show_dict(value))


class SettingsTarget:
    """Join, receive and send the shared settings of one add-on."""

    def __init__(
        self,
        addon_id: str,
        groups: Mapping[str, Tuple[str, ...]],
        db: SharedDatabase,
        addon_factory: Callable[[], xbmcaddon.Addon],
        window: Optional[xbmcgui.Window],
        busy: Callable[[], bool],
        others_share: Callable[[str], bool],
        state: SyncState,
    ) -> None:
        self.addon_id = addon_id
        self._groups = groups
        self._group_of = {key: group for group, keys in groups.items() for key in keys}
        self._db = db
        self._addon_factory = addon_factory
        # Only the main add-on's writes reach the service's settings
        # callback, so only its target announces them.
        self._window = window
        self._busy = busy
        self._others_share = others_share
        self.state = state
        self.box_id = ''
        # Setting ids being applied from the database right now.
        self.applying: Set[str] = set()
        self._rejected: Set[Tuple[str, int]] = set()
        # Settings whose local value changed and nobody was told yet.
        self._applied: Set[str] = set()

    # -- what callers ask --------------------------------------------------

    def is_stale(self, rev: int, epoch: str) -> bool:
        """
        Whether the shared data was cleared or restored since this target
        last looked: a new epoch, or a counter behind its cursor (an older
        backup was put back, and new changes would get revisions this
        target takes for already received).
        """
        return epoch != self.state.epoch or rev < self.state.last_applied_rev

    def take_applied(self) -> List[str]:
        """
        The settings changed here since this was last asked.

        Also after a run that failed halfway: a change nobody hears of is
        taken for the user's own edit by the settings callback.
        """
        applied = sorted(self._applied)
        self._applied.clear()
        return applied

    def take_announcements(self) -> List[Tuple[str, int]]:
        """(group, count) of the joins whose values are all applied now."""
        done: List[Tuple[str, int]] = []
        for group, count in list(self.state.unannounced.items()):
            if any(key in self.state.deferred for key in self._groups.get(group, ())):
                continue
            del self.state.unannounced[group]
            if count:
                done.append((group, count))
        return done

    def keys(self) -> List[str]:
        """The settings of the groups this target has joined."""
        return [key for group, keys in self._groups.items() if group in self.state.joined
                for key in keys]

    # -- one run ---------------------------------------------------------

    def sync(self, active: Sequence[str], rev: int, epoch: str) -> None:
        """Receive, send, and join or leave groups. Errors propagate."""
        if self.is_stale(rev, epoch):
            if self.state.epoch:
                log.info("Shared sync data was cleared or restored, joining again",
                         event="settings_sync.epoch_changed", rev=rev,
                         last_rev=self.state.last_applied_rev)
            pending = bool(self.state.pending)
            self.state = SyncState(epoch=epoch)
            if pending:
                log.info("Unsent settings edits dropped with the cleared data",
                         event="settings_sync.pending_lost", reason="epoch")
        self.leave(active)
        self._queue_unsent_edits()
        if not self._busy():
            self._retry_deferred()
        self._send_pending()
        if rev > self.state.last_applied_rev:
            self._receive()
            self.state.last_applied_rev = max(self.state.last_applied_rev, rev)
        # After the receive, so every row up to ``rev`` is known here.
        for group in active:
            if group not in self.state.joined:
                self._join(group)

    def leave(self, active: Sequence[str]) -> bool:
        """
        Stop sharing the joined groups that are not in ``active``.

        This box keeps its current values. What it knew about the group is
        dropped, so switching it on again joins afresh.
        """
        left = self.state.joined - set(active)
        for group in sorted(left):
            for key in self._groups.get(group, ()):
                for known in (self.state.snapshot, self.state.pending, self.state.deferred):
                    known.pop(key, None)
            self.state.joined.discard(group)
            self.state.unannounced.pop(group, None)
            log.info("Stopped sharing settings", event="settings_sync.leave", group=group)
        return bool(left)

    def send_edits(self, active: Sequence[str]) -> Tuple[bool, bool]:
        """
        Leave the groups switched off, then send the user's edits.

        Returns (state changed, an edit was kept to send later).
        """
        addon = self._addon_factory()
        # Before anything is sent: a group switched off in this save must
        # not send what else the save changed.
        changed = self.leave(active)
        kept: List[str] = []
        error = "shared database unavailable"
        # Asked once, when there is something to send.
        online: Optional[bool] = None
        for key in self.keys():
            if key in self.applying:
                continue
            current = validate_value(key, addon.getSetting(key))
            snap = self.state.snapshot.get(key)
            if current is None or (snap is not None and snap['value'] == current):
                continue
            changed = True
            seen = self._seen_rev(key)
            if online is None:
                online = self._db.is_available()
            if online:
                try:
                    self._send(key, current, if_rev_at_most=None)
                    self.state.pending.pop(key, None)
                    continue
                except Exception as e:
                    # With the database host gone every further try would
                    # hold up the service for its connect timeouts.
                    online = False
                    error = str(e)
            self.state.pending[key] = seen
            kept.append(key)
        if kept:
            log.warning("Settings edits kept to send later",
                        event="settings_sync.send_failed", keys=kept, error=error)
        return changed, bool(kept)

    def record_local_write(self, key: str, value: str, id_moves: Dict[str, str]) -> bool:
        """
        EasyTV rewrote a setting: the snapshot takes the new value, so it is
        not seen as a user edit. Returns True when the state changed.

        Id moves after a library rebuild are written to the shared row,
        only while that row still holds exactly the ids from before the
        move; shows removed here because this library lacks them are never
        removed from the shared row. Errors propagate.
        """
        normal = validate_value(key, value)
        if normal is None or self._group_of.get(key) not in self.state.joined:
            return False
        snap = self.state.snapshot.get(key, {'value': normal, 'rev': 0})
        before = snap['value']
        self.state.snapshot[key] = {'value': normal, 'rev': snap['rev']}
        if id_moves and key in SHOW_DICT_KEYS:
            self._write_id_moves(key, before, normal, id_moves)
        return True

    # -- steps -----------------------------------------------------------

    def _seen_rev(self, key: str) -> int:
        """The newest revision of a setting this target knows."""
        return max(self.state.last_applied_rev,
                   self.state.snapshot.get(key, {}).get('rev', 0))

    def _join(self, group: str) -> None:
        # Rows stay behind when the last box leaves a group, so without
        # another box in it they are old values nobody uses.
        own_wins = not self._others_share(group)
        rows = self._db.get_setting_rows(self.addon_id, self._groups[group], 0)
        addon = self._addon_factory()
        self.state.unannounced.setdefault(group, 0)
        changes: Dict[str, Tuple[str, str]] = {}
        for key in self._groups[group]:
            local = validate_value(key, addon.getSetting(key))
            if key in rows:
                value, rev = rows[key]
                if own_wins and local is not None and validate_value(key, value) != local:
                    written = self._db.write_setting(self.addon_id, key, local, self.box_id,
                                                     if_rev_at_most=rev)
                    if written is not None:
                        value, rev = local, written
                    else:
                        # Another box joined just now and its value is newer.
                        value, rev = self._db.get_setting_rows(self.addon_id, [key], 0)[key]
            elif local is None:
                # Nothing valid to offer the other boxes; a later edit sends it.
                continue
            else:
                value, rev = self._db.seed_setting(self.addon_id, key, local, self.box_id)
            self.state.snapshot[key] = {'value': local or '', 'rev': 0}
            if self._apply(key, value, rev):
                changes[key] = (local or '', self.state.snapshot[key]['value'])
            # Only without a gap: a revision skipped here is a change to
            # another group, still to be received.
            if rev == self.state.last_applied_rev + 1:
                self.state.last_applied_rev = rev
        self.state.joined.add(group)
        log.info("Joined shared settings", event="settings_sync.join", group=group,
                 changed={k: {'old': o, 'new': n} for k, (o, n) in changes.items()} or None)

    def _queue_unsent_edits(self) -> None:
        """
        Queue edits no send saw: made while the database was down at Kodi
        start (the state was not loaded yet) or while sync was off.

        They go out like any kept edit, conditional on the revision this
        box last received, so a newer change from another box still wins.
        """
        addon = self._addon_factory()
        for key in self.keys():
            snap = self.state.snapshot.get(key)
            if snap is None or key in self.state.pending or key in self.applying:
                continue
            current = validate_value(key, addon.getSetting(key))
            if current is not None and current != snap['value']:
                self.state.pending[key] = self._seen_rev(key)
                log.info("Unsent settings edit found", event="settings_sync.unsent_found",
                         key=key)

    def _retry_deferred(self) -> None:
        for key in list(self.state.deferred):
            since = self.state.snapshot.get(key, {}).get('rev', 0)
            row = self._db.get_setting_rows(self.addon_id, [key], since).get(key)
            if row is None:
                self.state.deferred.pop(key, None)
                continue
            self._apply(key, *row)

    def _receive(self) -> None:
        rows = self._db.get_setting_rows(self.addon_id, self.keys(),
                                         self.state.last_applied_rev)
        applied: List[str] = []
        for key, (value, rev) in sorted(rows.items(), key=lambda item: item[1][1]):
            snap = self.state.snapshot.get(key)
            # This box's own write, already applied when it was sent.
            if not (snap is not None and rev <= snap['rev']) and self._apply(key, value, rev):
                applied.append(key)
            self.state.last_applied_rev = max(self.state.last_applied_rev, rev)
        if applied:
            log.info("Settings received from other boxes", event="settings_sync.receive",
                     keys=applied, rev=self.state.last_applied_rev)

    def _send_pending(self) -> None:
        """Send edits kept while the database was down."""
        for key, seen in list(self.state.pending.items()):
            current = validate_value(key, self._addon_factory().getSetting(key))
            if current is None:
                self.state.pending.pop(key)
                continue
            if self._send(key, current, if_rev_at_most=seen) is None:
                log.info("Unsent settings edit lost to a newer one from another box",
                         event="settings_sync.pending_lost", key=key, seen_rev=seen)
                row = self._db.get_setting_rows(self.addon_id, [key], 0).get(key)
                if row is not None:
                    self._apply(key, *row)
            self.state.pending.pop(key)

    # -- apply and send --------------------------------------------------

    def _mark_applying(self) -> None:
        if self._window is not None:
            self._window.setProperty(
                PROP_SYNC_APPLYING, json.dumps(sorted(self.applying)) if self.applying else '')

    def _apply(self, key: str, raw: Any, rev: int) -> bool:
        """
        Apply a value read from the database. True when the local value changed.

        Every value is validated first. While a settings screen is open or
        a video plays, the key is put off and retried by a later check.
        """
        value = validate_value(key, raw)
        if value is None:
            # It replaced the value that was waiting, so nothing is left to apply.
            self.state.deferred.pop(key, None)
            if (key, rev) not in self._rejected:
                self._rejected.add((key, rev))
                log.warning("Invalid shared setting ignored",
                            event="settings_sync.value_rejected", key=key, rev=rev,
                            length=len(raw) if isinstance(raw, str) else None)
            return False
        snap = self.state.snapshot.get(key)
        local = validate_value(key, self._addon_factory().getSetting(key))
        if local == value:
            self.state.snapshot[key] = {'value': value, 'rev': rev}
            self.state.deferred.pop(key, None)
            return False
        if self._busy():
            self.state.deferred.setdefault(key, 0)
            log.debug("Shared setting apply put off", event="settings_sync.apply_deferred",
                      key=key, rev=rev)
            return False
        self.applying.add(key)
        self._mark_applying()
        # The snapshot takes the value before Kodi stores it, so the
        # settings-changed callback this write triggers finds nothing to send.
        self.state.snapshot[key] = {'value': value, 'rev': rev}
        try:
            self._addon_factory().setSetting(key, value)
            stored = validate_value(key, self._addon_factory().getSetting(key))
        finally:
            self.applying.discard(key)
            self._mark_applying()
        if stored == value:
            self.state.deferred.pop(key, None)
            self._applied.add(key)
            group = self._group_of[key]
            if group in self.state.unannounced:
                self.state.unannounced[group] += 1
            return True
        self.state.snapshot[key] = {'value': stored or '',
                                    'rev': snap['rev'] if snap else 0}
        tries = self.state.deferred.get(key, 0) + 1
        self.state.deferred[key] = tries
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
            row = self._db.get_setting_rows(self.addon_id, [key], 0).get(key)
            shared = validate_value(key, row[0]) if row else None
            snap = self.state.snapshot.get(key, {'value': '{}'})
            merged = merge_show_dict(parse_show_dict(shared or snap['value']),
                                     parse_show_dict(snap['value']),
                                     parse_show_dict(current))
            value = validate_value(key, str(merged)) or current
        rev = self._db.write_setting(self.addon_id, key, value, self.box_id,
                                     if_rev_at_most=if_rev_at_most)
        if rev is None:
            return None
        log.info("Settings edit sent", event="settings_sync.send", key=key, rev=rev)
        if value == current:
            self.state.snapshot[key] = {'value': value, 'rev': rev}
            return rev
        # Shows other boxes added meanwhile come back into this box's list.
        # Until that apply lands (it waits while a settings screen is open),
        # the snapshot holds what this box has, under an older revision: a
        # later save then sees no edit, and the retry finds the newer row.
        old_rev = self.state.snapshot.get(key, {}).get('rev', 0)
        self.state.snapshot[key] = {'value': current, 'rev': min(old_rev, rev - 1)}
        self._apply(key, value, rev)
        return rev

    def _write_id_moves(self, key: str, before: str, after: str,
                        id_moves: Dict[str, str]) -> None:
        try:
            row = self._db.get_setting_rows(self.addon_id, [key], 0).get(key)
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
            rev = self._db.write_setting(self.addon_id, key, value, self.box_id,
                                         if_rev_at_most=row[1])
            if rev is not None:
                self.state.snapshot[key] = {'value': after, 'rev': rev}
                log.info("Show id moves written to the shared list",
                         event="settings_sync.id_move", key=key, moves=id_moves, rev=rev)
        except Exception as e:
            log.debug("Show id moves not written", event="settings_sync.id_move",
                      key=key, error=str(e))
