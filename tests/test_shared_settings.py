"""Tests for SharedSettings: join, receive, apply, send (sync step 4)."""
import contextlib
import json
import sys
from unittest.mock import MagicMock, patch

import pytest

from resources.lib.constants import PROP_SYNC_APPLYING
from resources.lib.data.settings_sync import GROUPS
from resources.lib.data.shared_db import Device
from resources.lib.service import settings_target
from resources.lib.service import shared_settings as mod
from resources.lib.service.shared_settings import ADDON_ID, SharedSettings
from resources.lib.service.sync_state import load_clone_states, load_sync_state


@contextlib.contextmanager
def _logs():
    """One mock for the logs of SharedSettings and of its per-add-on targets."""
    log = MagicMock()
    with patch.object(mod, 'log', log), patch.object(settings_target, 'log', log):
        yield log


RO = 'random_order_shows'
PS = 'include_positioned_specials'


class FakeDB:
    """Shared settings rows with a revision counter, like the real tables."""
    settings_tables_ready = True

    def __init__(self):
        self.rows = {}
        self.rev = 0
        self.epoch = 'e1'
        self.fail = False
        self.boxes = {}
        self.writes = []
        # Another device that shares every group, unless a test says otherwise.
        self.box_groups = {}
        self.other_groups = list(GROUPS)
        self.box_clones = {}
        self.other_clones = {}
        self.calls = []
        self.queried = []
        self.database_name = 'easytv_db'

    def is_available(self):
        return not self.fail

    tables_creatable = True

    def ensure_settings_tables(self):
        # Like the real one: creation is tried again when it failed before.
        if not self.settings_tables_ready and self.tables_creatable:
            self.settings_tables_ready = True
        return self.settings_tables_ready

    def _check(self):
        self.calls.append(sys._getframe(1).f_code.co_name)
        if self.fail:
            raise ConnectionError("database down")

    def get_settings_meta(self):
        self._check()
        return self.rev, self.epoch

    def get_setting_rows(self, addon_id, setting_ids, since_rev=0):
        self._check()
        self.queried.append((addon_id, tuple(setting_ids)))
        return {k: v for (a, k), v in self.rows.items()
                if a == addon_id and k in setting_ids and v[1] > since_rev}

    def put(self, key, value, addon_id=ADDON_ID):
        """Another box writes a row."""
        self.rev += 1
        self.rows[(addon_id, key)] = (value, self.rev)
        return self.rev

    def write_setting(self, addon_id, setting_id, value, box_id, if_rev_at_most=None):
        self._check()
        current = self.rows.get((addon_id, setting_id))
        if if_rev_at_most is not None and current and current[1] > if_rev_at_most:
            return None
        self.rev += 1
        self.rows[(addon_id, setting_id)] = (value, self.rev)
        self.writes.append((setting_id, value, box_id, if_rev_at_most))
        return self.rev

    def seed_setting(self, addon_id, setting_id, value, box_id):
        self._check()
        if (addon_id, setting_id) not in self.rows:
            self.rev += 1
            self.rows[(addon_id, setting_id)] = (value, self.rev)
        return self.rows[(addon_id, setting_id)]

    def get_box_fingerprint(self, box_id):
        self._check()
        return self.boxes.get(box_id)

    def touch_box(self, box_id, fingerprint):
        self._check()
        self.boxes[box_id] = fingerprint

    def set_box_groups(self, box_id, groups):
        self._check()
        self.box_groups[box_id] = list(groups)

    def set_box_clones(self, box_id, clones):
        self._check()
        self.box_clones[box_id] = dict(clones)

    def get_devices(self):
        self._check()
        boxes = set(self.box_groups) | set(self.box_clones) | {'other'}
        groups = {**self.box_groups, 'other': self.other_groups}
        clones = {**self.box_clones, 'other': self.other_clones}
        return [Device(b, 'Box', frozenset(groups.get(b, ())), clones.get(b, {}))
                for b in sorted(boxes)]


class Store:
    """One box's settings.xml as seen through fresh Addon objects."""

    def __init__(self, **values):
        self.values = {RO: "{}", PS: 'false'}
        self.values.update(values)
        self.drop = False
        self.sets = []
        # Keys whose setSetting raises, and what runs after each write.
        self.raise_on = set()
        self.on_set = None
        self.on_get = None
        self.broken = False

    def factory(self):
        addon = MagicMock()

        def get_setting(k):
            if self.broken:
                raise RuntimeError('settings unreadable')
            if self.on_get:
                self.on_get()
            return self.values.get(k, '')
        addon.getSetting.side_effect = get_setting
        addon.getAddonInfo.side_effect = lambda k: self.values.get(k, '')

        def set_setting(k, v):
            if k in self.raise_on:
                raise RuntimeError('write failed')
            self.sets.append((k, v))
            if not self.drop:
                self.values[k] = v
            if self.on_set:
                self.on_set()
        addon.setSetting.side_effect = set_setting
        return addon


class Box:
    def __init__(self, db, tmp_path, name='a', **values):
        self.db = db
        self.store = Store(**values)
        self.flags = {'playing': False, 'ui': False}
        self.window = MagicMock()
        self.marker_during_set = []
        self.notify = MagicMock()
        self.path = str(tmp_path / f"state_{name}.json")
        self.fp = f"Box {name}|00:11:22:33:44:{ord(name):02X}"
        real_factory = self.store.factory

        def factory():
            addon = real_factory()
            original = addon.setSetting.side_effect

            def set_and_record(k, v):
                self.marker_during_set.append(self._marker())
                original(k, v)
            addon.setSetting.side_effect = set_and_record
            return addon
        # Clone id -> its settings, availability and settings.xml time.
        self.clones = {}
        self.avail = {}
        self.mtimes = {}
        self.heartbeats = []
        self.sync = SharedSettings(
            db, self.path, '',
            is_playing=lambda: self.flags['playing'],
            settings_ui_open=lambda: self.flags['ui'],
            addon_factory=factory, window=self.window, notify=self.notify,
            clone_factory=self._clone_addon,
            availability=lambda cid: self.avail.get(cid, 'missing'),
            settings_mtime=lambda cid: self.mtimes.get(cid, 0),
            heartbeat=lambda: self.heartbeats.append(1))

    def _clone_addon(self, cid):
        if cid not in self.clones:
            raise RuntimeError('Unknown addon id')
        return self.clones[cid].factory()

    def add_clone(self, cid, **values):
        """Install a clone here (not shared yet)."""
        store = Store(**{RO: "{}", 'theme': '0', **values})
        store.values.pop(PS)
        store.values.setdefault('name', cid)
        # Kodi rewrites settings.xml on every setSetting.
        store.on_set = lambda: self.mtimes.__setitem__(cid, self.mtimes[cid] + 1)
        self.clones[cid] = store
        self.avail[cid] = 'ready'
        self.mtimes[cid] = 1
        return store

    def share(self, *ids):
        """The Shared settings window saves the switch."""
        self.store.values['shared_clones'] = json.dumps(sorted(ids))

    def edit_clone(self, cid, key, value):
        """The user saves the clone's settings screen."""
        self.clones[cid].values[key] = value
        self.mtimes[cid] += 1

    def _marker(self):
        calls = [c for c in self.window.setProperty.call_args_list
                 if c.args[0] == PROP_SYNC_APPLYING]
        return json.loads(calls[-1].args[1]) if calls and calls[-1].args[1] else []

    def start(self):
        with patch.object(mod, 'host_fingerprint', return_value=self.fp):
            return self.sync.start()

    @property
    def state(self):
        return load_sync_state(self.path, 'easytv_db')

    def clone_state(self, cid):
        return load_clone_states(self.path, 'easytv_db').get(cid)


def d(*ids):
    return str({str(i): f'T{i}' for i in sorted(ids)})


@pytest.fixture
def db():
    return FakeDB()


# --- join ------------------------------------------------------------------

def test_join_adopts_database_value(db, tmp_path):
    rev = db.put(PS, 'true')
    box = Box(db, tmp_path)
    assert box.start() is True
    assert box.store.values[PS] == 'true'
    assert box.state.snapshot[PS] == {'value': 'true', 'rev': rev}
    assert 'tracking' in box.state.joined
    assert box.sync.reconciled is True


def test_join_seeds_when_empty(db, tmp_path):
    box = Box(db, tmp_path, **{RO: d(5)})
    box.start()
    assert db.rows[(ADDON_ID, RO)][0] == d(5)
    assert db.rows[(ADDON_ID, PS)][0] == 'false'
    assert box.state.snapshot[RO]['value'] == d(5)


def test_join_notifies_once_with_count(db, tmp_path):
    db.put(PS, 'true')
    db.put(RO, d(3))
    box = Box(db, tmp_path)
    box.start()
    box.notify.assert_called_once_with('tracking', 2)


def test_join_without_changes_does_not_notify(db, tmp_path):
    db.put(PS, 'false')
    box = Box(db, tmp_path)
    box.start()
    box.notify.assert_not_called()


def test_missing_state_rejoins_never_sends(db, tmp_path):
    db.put(RO, d(1))
    db.put(PS, 'true')
    box = Box(db, tmp_path, **{RO: d(2), PS: 'false'})
    box.start()
    assert db.writes == []
    assert box.store.values[RO] == d(1) and box.store.values[PS] == 'true'


def test_registered_box_with_other_fingerprint_regenerates(db, tmp_path):
    box = Box(db, tmp_path)
    box.start()
    first = next(iter(db.boxes))
    db.boxes[first] = 'Another box|00:11:22:33:44:FF'
    box2 = Box(db, tmp_path)
    with _logs() as log:
        box2.start()
    assert len(db.boxes) == 2
    assert any(c.kwargs.get('event') == 'settings_sync.box_conflict'
               for c in log.warning.call_args_list)



def test_a_renamed_box_updates_its_name_for_the_other_devices(db, tmp_path):
    box = Box(db, tmp_path)
    box.start()
    ident, fingerprint = next(iter(db.boxes.items()))
    renamed = Box(db, tmp_path)
    renamed.fp = 'Bedroom|' + fingerprint.rsplit('|', 1)[1]
    renamed.start()
    assert db.boxes == {ident: renamed.fp}


def test_start_before_the_network_is_ready_keeps_box_id(db, tmp_path):
    box = Box(db, tmp_path)
    box.start()
    slow = Box(db, tmp_path)
    slow.fp = 'Box a|'
    with _logs() as log:
        slow.start()
    assert db.boxes == {box.sync._box_id: 'Box a|00:11:22:33:44:61'}
    assert slow.sync._box_id == box.sync._box_id
    assert not log.warning.called



def test_identity_checked_in_a_later_check_once_the_mac_is_known(db, tmp_path):
    # A copied system image: same state file, same id, different box.
    first = Box(db, tmp_path)
    first.start()
    copy = Box(db, tmp_path)
    copy.fp = 'Box b|'
    copy.start()
    assert copy.sync._box_id == first.sync._box_id
    with patch.object(mod, 'host_fingerprint', return_value='Box b|00:11:22:33:44:62') as fp, \
            _logs():
        copy.sync.check()
        copy.sync.check()
    assert copy.sync._box_id != first.sync._box_id
    assert db.boxes[copy.sync._box_id] == 'Box b|00:11:22:33:44:62'
    assert fp.call_count == 1


def test_identity_not_checked_again_when_the_mac_was_known_at_start(db, tmp_path):
    box = Box(db, tmp_path)
    box.start()
    with patch.object(mod, 'host_fingerprint') as fp:
        box.sync.check()
    fp.assert_not_called()


# --- receive ---------------------------------------------------------------

def _joined(db, tmp_path, **values):
    box = Box(db, tmp_path, **values)
    box.start()
    box.notify.reset_mock()
    return box


def test_receive_applies_rows_newer_than_cursor(db, tmp_path):
    box = _joined(db, tmp_path)
    rev = db.put(PS, 'true')
    assert box.sync.check() == [PS]
    assert box.store.values[PS] == 'true'
    assert box.state.last_applied_rev == rev
    assert box.sync.check() == []


def test_invalid_row_logged_once_per_rev(db, tmp_path):
    box = _joined(db, tmp_path)
    db.put(PS, 'yes')
    with _logs() as log:
        box.sync.check()
        # The same row read again (cursor moved back) is not logged again.
        box.sync._main.state.last_applied_rev = 0
        box.sync.check()
        db.put(PS, 'maybe')
        box.sync.check()
    events = [c.kwargs['event'] for c in log.warning.call_args_list]
    assert events.count('settings_sync.value_rejected') == 2
    assert box.store.values[PS] == 'false'


# --- apply -----------------------------------------------------------------

def test_marker_set_during_apply_and_cleared_after(db, tmp_path):
    box = _joined(db, tmp_path)
    db.put(PS, 'true')
    box.sync.check()
    assert box.marker_during_set[-1] == [PS]
    assert box._marker() == []
    assert box.sync.applying == set()


def test_readback_mismatch_defers_and_keeps_snapshot(db, tmp_path):
    box = _joined(db, tmp_path)
    before = box.state.snapshot[PS]
    db.put(PS, 'true')
    box.store.drop = True
    with _logs() as log:
        for _ in range(5):
            box.sync.check()
    assert box.state.snapshot[PS]['value'] == 'false'
    assert box.state.snapshot[PS]['rev'] == before['rev']
    assert PS in box.state.deferred
    assert any(c.kwargs.get('event') == 'settings_sync.apply_retry'
               for c in log.warning.call_args_list)
    box.store.drop = False
    box.sync.check()
    assert box.store.values[PS] == 'true' and PS not in box.state.deferred


@pytest.mark.parametrize("flag", ['ui', 'playing'])
def test_screen_or_playback_defers(db, tmp_path, flag):
    box = _joined(db, tmp_path)
    db.put(PS, 'true')
    box.flags[flag] = True
    assert box.sync.check() == []
    assert box.store.values[PS] == 'false'
    assert PS in box.state.deferred


def test_dialog_open_defers(db, tmp_path):
    test_screen_or_playback_defers(db, tmp_path, 'ui')


def test_info_screen_open_defers(db, tmp_path):
    # The info screen and the settings dialog share one condition
    # (settings_ui_open); its Kodi side is checked on the rig (SET-7).
    test_screen_or_playback_defers(db, tmp_path, 'ui')


def test_playback_defers(db, tmp_path):
    test_screen_or_playback_defers(db, tmp_path, 'playing')


def test_deferred_key_applies_after_dialog_closes(db, tmp_path):
    box = _joined(db, tmp_path)
    db.put(PS, 'true')
    box.flags['ui'] = True
    box.sync.check()
    box.flags['ui'] = False
    assert box.sync.check() == [PS]
    assert box.store.values[PS] == 'true' and box.state.deferred == {}


def test_waiting_value_replaced_by_a_refused_one_stops_waiting(db, tmp_path):
    db.put('theme', '2')
    box = _joined(db, tmp_path, theme='0')
    box.notify.reset_mock()
    box.flags['playing'] = True
    _switch(box, True)
    box.sync.check()
    assert box.sync.status() == ('waiting', 1)
    db.put('theme', '99')
    box.flags['playing'] = False
    box.sync.check()
    assert box.sync.status() == ('ok', 0)
    assert box.store.values['theme'] == '0'
    # The join counts as announced: nothing is left to wait for.
    assert 'look' not in box.state.unannounced


def test_deferred_key_dropped_when_row_not_newer(db, tmp_path):
    box = _joined(db, tmp_path)
    sets_before = len(box.store.sets)
    box.sync._main.state.deferred[PS] = 1
    assert box.sync.check() == []
    assert box.state.deferred == {}
    assert len(box.store.sets) == sets_before


# --- send ------------------------------------------------------------------

def test_user_edit_is_sent_as_merge(db, tmp_path):
    db.put(RO, d(1))
    box = _joined(db, tmp_path)
    db.put(RO, d(1, 3))
    box.store.values[RO] = d(1, 2)
    box.sync.on_local_change()
    assert db.rows[(ADDON_ID, RO)][0] == d(1, 2, 3)
    assert box.store.values[RO] == d(1, 2, 3)


def test_concurrent_adds_on_two_boxes_both_survive(db, tmp_path):
    db.put(RO, d(1))
    a = _joined(db, tmp_path)
    b = Box(db, tmp_path, name='b')
    b.start()
    a.store.values[RO] = d(1, 8)
    b.store.values[RO] = d(1, 9)
    a.sync.on_local_change()
    b.sync.on_local_change()
    a.sync.check()
    b.sync.check()
    assert a.store.values[RO] == d(1, 8, 9)
    assert b.store.values[RO] == d(1, 8, 9)
    assert db.rows[(ADDON_ID, RO)][0] == d(1, 8, 9)


def test_bool_edit_is_sent(db, tmp_path):
    box = _joined(db, tmp_path)
    box.store.values[PS] = 'true'
    box.sync.on_local_change()
    assert db.rows[(ADDON_ID, PS)][0] == 'true'
    assert box.sync.check() == []


def test_unchanged_values_are_not_sent(db, tmp_path):
    box = _joined(db, tmp_path)
    box.sync.on_local_change()
    assert db.writes == []


def test_marked_keys_are_not_sent(db, tmp_path):
    box = _joined(db, tmp_path)
    box.store.values[PS] = 'true'
    box.sync._main.applying = {PS}
    box.sync.on_local_change()
    assert db.writes == []


def test_user_edit_in_dialog_is_sent_while_other_key_deferred(db, tmp_path):
    box = _joined(db, tmp_path, **{RO: d(1)})
    db.put(PS, 'true')
    box.flags['ui'] = True
    box.sync.check()
    box.store.values[RO] = d(1, 2)
    box.sync.on_local_change()
    assert db.rows[(ADDON_ID, RO)][0] == d(1, 2)
    assert db.rows[(ADDON_ID, PS)][0] == 'true'
    assert all(w[0] != PS for w in db.writes)
    box.flags['ui'] = False
    box.sync.check()
    assert box.store.values[PS] == 'true'


def test_not_joined_sends_nothing(db, tmp_path):
    box = Box(db, tmp_path)
    box.store.values[PS] = 'true'
    box.sync.on_local_change()
    assert db.writes == []


# --- pending ---------------------------------------------------------------

def test_send_failure_goes_to_pending(db, tmp_path):
    box = _joined(db, tmp_path)
    seen = box.state.last_applied_rev
    db.fail = True
    box.store.values[PS] = 'true'
    box.sync.on_local_change()
    assert box.state.pending == {PS: seen}
    db.fail = False
    box.sync.check()
    assert db.rows[(ADDON_ID, PS)][0] == 'true'
    assert db.writes[-1][3] == seen
    assert box.state.pending == {}


def _edit_four_keys(box):
    edits = {'theme': '2', 'view_style': '1', 'sort_by': '3', 'window_length': '7'}
    box.store.values.update(edits)
    return edits


def test_one_failed_send_keeps_the_other_edits_without_trying(db, tmp_path):
    # With the database host gone every attempt waits for connect timeouts.
    box = _joined(db, tmp_path)
    _switch(box, True)
    box.sync.on_local_change()
    edits = _edit_four_keys(box)
    db.calls.clear()
    with patch.object(db, 'write_setting', side_effect=ConnectionError("gone")) as write:
        box.sync.on_local_change()
    assert write.call_count == 1
    assert set(box.state.pending) == set(edits)
    box.sync.check()
    assert {k: db.rows[(ADDON_ID, k)][0] for k in edits} == edits
    assert box.state.pending == {}


def test_edits_are_kept_without_a_send_while_the_database_is_unavailable(db, tmp_path):
    box = _joined(db, tmp_path)
    _switch(box, True)
    box.sync.on_local_change()
    edits = _edit_four_keys(box)
    db.fail = True
    db.calls.clear()
    with _logs() as log:
        box.sync.on_local_change()
    assert db.calls == []
    assert set(box.state.pending) == set(edits)
    assert log.warning.call_count == 1
    assert log.warning.call_args.kwargs['event'] == 'settings_sync.send_failed'
    assert sorted(log.warning.call_args.kwargs['keys']) == sorted(edits)


def test_saving_other_settings_does_not_ask_for_the_database(db, tmp_path):
    box = _joined(db, tmp_path)
    with patch.object(db, 'is_available') as available:
        box.sync.on_local_change()
    available.assert_not_called()


def test_pending_sent_conditionally_and_newer_peer_wins(db, tmp_path):
    box = _joined(db, tmp_path)
    db.fail = True
    box.store.values[PS] = 'true'
    box.sync.on_local_change()
    db.fail = False
    db.put(PS, 'false')  # a peer saved after this box lost its connection
    with _logs() as log:
        box.sync.check()
    assert any(c.kwargs.get('event') == 'settings_sync.pending_lost'
               for c in log.info.call_args_list + log.warning.call_args_list)
    assert db.rows[(ADDON_ID, PS)][0] == 'false'
    assert box.store.values[PS] == 'false'
    assert box.state.pending == {}



def test_send_reports_keys_merged_in_from_other_boxes(db, tmp_path):
    # The service must handle another box's show as received, not as an
    # add by this box's user (which would make a random pick for it here).
    db.put(RO, d(1))
    a = _joined(db, tmp_path)
    b = Box(db, tmp_path, name='b')
    b.start()
    a.store.values[RO] = d(1, 8)
    assert a.sync.on_local_change() == []
    b.store.values[RO] = d(1, 9)
    assert b.sync.on_local_change() == [RO]
    assert b.store.values[RO] == d(1, 8, 9)


def test_lost_pending_edit_reports_the_applied_key(db, tmp_path):
    box = _joined(db, tmp_path)
    db.fail = True
    box.store.values[PS] = 'true'
    box.sync.on_local_change()
    db.fail = False
    db.put(PS, 'false')
    assert box.sync.check() == [PS]



def _restarted(db, tmp_path, box):
    """The same box after Kodi restarts: same state file and settings."""
    return Box(db, tmp_path, **box.store.values)


def test_edit_made_while_database_down_at_start_is_sent_when_it_answers(db, tmp_path):
    box = _joined(db, tmp_path)
    db.fail = True
    again = _restarted(db, tmp_path, box)
    with _logs():
        again.start()
        again.store.values[PS] = 'true'
        again.sync.on_local_change()
        db.fail = False
        again.sync.check()
    assert db.rows[(ADDON_ID, PS)][0] == 'true'


def test_unsent_edit_loses_to_a_newer_change_from_another_box(db, tmp_path):
    box = _joined(db, tmp_path, **{RO: d(1)})
    again = _restarted(db, tmp_path, box)
    again.store.values[RO] = d(1, 2)
    db.put(RO, d(1, 5))  # another box, after this one last received
    again.start()
    assert db.rows[(ADDON_ID, RO)][0] == d(1, 5)
    assert again.store.values[RO] == d(1, 5)


def test_edit_made_while_sync_was_off_is_sent_when_it_starts_again(db, tmp_path):
    box = _joined(db, tmp_path)
    again = _restarted(db, tmp_path, box)
    again.store.values[PS] = 'true'
    again.start()
    assert db.rows[(ADDON_ID, PS)][0] == 'true'


def test_restart_without_edits_sends_nothing(db, tmp_path):
    box = _joined(db, tmp_path, **{RO: d(1)})
    db.writes.clear()
    _restarted(db, tmp_path, box).start()
    assert db.writes == []


# --- EasyTV's own writes ---------------------------------------------------

def test_local_write_updates_snapshot_only(db, tmp_path):
    box = _joined(db, tmp_path, **{RO: d(5, 7)})
    box.sync.local_write(RO, d(7), {})
    box.store.values[RO] = d(7)
    assert box.sync._main.state.snapshot[RO]['value'] == d(7)
    box.sync.on_local_change()
    assert db.writes == []
    assert db.rows[(ADDON_ID, RO)][0] == d(5, 7)


def test_id_move_written_back_when_shared_row_unchanged(db, tmp_path):
    box = _joined(db, tmp_path, **{RO: d(5)})
    moved = str({'9': 'T5'})
    box.sync.local_write(RO, moved, {'5': '9'})
    assert db.rows[(ADDON_ID, RO)][0] == moved
    rev = db.rows[(ADDON_ID, RO)][1]
    assert box.sync._main.state.snapshot[RO] == {'value': moved, 'rev': rev}


def test_id_move_keeps_ids_pruned_only_here(db, tmp_path):
    box = _joined(db, tmp_path, **{RO: d(5, 6)})
    box.sync.local_write(RO, str({'9': 'T5'}), {'5': '9'})
    assert db.rows[(ADDON_ID, RO)][0] == str({'6': 'T6', '9': 'T5'})


def test_id_move_not_written_when_shared_row_changed(db, tmp_path):
    box = _joined(db, tmp_path, **{RO: d(5)})
    db.put(RO, d(5, 8))
    box.sync.local_write(RO, str({'9': 'T5'}), {'5': '9'})
    assert db.rows[(ADDON_ID, RO)][0] == d(5, 8)


def test_local_write_never_raises(db, tmp_path):
    box = _joined(db, tmp_path, **{RO: d(5)})
    db.fail = True
    box.sync.local_write(RO, str({'9': 'T5'}), {'5': '9'})


# --- epoch -----------------------------------------------------------------

def test_new_epoch_drops_pending_and_rejoins(db, tmp_path):
    box = _joined(db, tmp_path, **{PS: 'true'})
    box.sync._main.state.pending = {RO: 3}
    box.sync._main.state.deferred = {RO: 1}
    db.rows.clear()
    db.epoch = 'e2'
    box.sync.check()
    st = box.state
    assert st.epoch == 'e2' and st.pending == {} and st.deferred == {}
    assert db.rows[(ADDON_ID, PS)][0] == 'true'
    assert st.last_applied_rev == max(r for _, r in db.rows.values())


def test_a_counter_that_went_back_joins_again(db, tmp_path):
    # An older backup of the database was put back: new changes get revisions
    # this box has already passed, and would never be received.
    box = _joined(db, tmp_path, **{PS: 'false'})
    for _ in range(5):
        db.put(PS, 'false')
    box.sync.check()
    db.rows.clear()
    db.rev = 0
    db.put(PS, 'true')
    box.sync.check()
    assert box.store.values[PS] == 'true'
    assert box.state.last_applied_rev <= db.rev


# --- unreconciled ----------------------------------------------------------

def test_start_failure_marks_unreconciled(db, tmp_path):
    db.fail = True
    box = Box(db, tmp_path)
    with _logs():
        assert box.start() is False
    assert box.sync.reconciled is False
    assert box.sync._main.state.unreconciled is True


def test_first_receive_clears_unreconciled(db, tmp_path):
    db.fail = True
    box = Box(db, tmp_path)
    with _logs():
        box.start()
    db.fail = False
    box.sync.check()
    assert box.sync.reconciled is True and box.state.unreconciled is False
    assert 'tracking' in box.state.joined


def test_catching_up_after_a_failed_start_is_logged(db, tmp_path):
    db.fail = True
    box = Box(db, tmp_path)
    with _logs():
        box.start()
    db.fail = False
    with _logs() as log:
        box.sync.check()
        box.sync.check()
    caught = [c for c in log.info.call_args_list
              if c.kwargs.get('event') == 'settings_sync.caught_up']
    assert len(caught) == 1


def test_a_normal_start_logs_no_catch_up(db, tmp_path):
    box = Box(db, tmp_path)
    with _logs() as log:
        box.start()
        box.sync.check()
    assert not [c for c in log.info.call_args_list
                if c.kwargs.get('event') == 'settings_sync.caught_up']


def test_check_while_down_reports_nothing_and_keeps_state(db, tmp_path):
    box = _joined(db, tmp_path)
    db.fail = True
    with _logs() as log:
        assert box.sync.check() == []
        assert box.sync.check() == []
    assert box.sync.reconciled is True
    assert len([c for c in log.warning.call_args_list
                if c.kwargs.get('event') == 'settings_sync.check_error']) == 1


def test_merged_value_applied_after_screen_closes(db, tmp_path):
    # Kodi 21 reports the save while the add-on information screen is still
    # open, so the merged list waits until it closes.
    db.put(RO, d(1))
    box = _joined(db, tmp_path)
    db.put(RO, d(1, 3))
    box.store.values[RO] = d(1, 2)
    box.flags['ui'] = True
    box.sync.on_local_change()
    assert db.rows[(ADDON_ID, RO)][0] == d(1, 2, 3)
    assert box.store.values[RO] == d(1, 2)
    box.sync.on_local_change()
    assert len([w for w in db.writes if w[0] == RO]) == 1
    box.flags['ui'] = False
    box.sync.check()
    assert box.store.values[RO] == d(1, 2, 3)


def test_join_does_not_seed_an_unreadable_local_value(db, tmp_path):
    box = Box(db, tmp_path, **{PS: 'garbage'})
    box.start()
    assert (ADDON_ID, PS) not in db.rows
    assert (ADDON_ID, RO) in db.rows


def test_state_keyed_by_database_name_learned_on_first_contact(db, tmp_path):
    box = _joined(db, tmp_path)
    assert load_sync_state(box.path, 'easytv_db').joined == {'tracking'}
    db.database_name = 'other_db'
    other = Box(db, tmp_path)
    other.path = box.path
    other.sync._path = box.path
    other.start()
    assert load_sync_state(box.path, 'other_db').joined == {'tracking'}
    assert load_sync_state(box.path, 'easytv_db').joined == {'tracking'}


def test_unavailable_database_is_not_queried(db, tmp_path):
    box = Box(db, tmp_path)
    db.fail = True
    db.get_settings_meta = MagicMock(side_effect=AssertionError("queried"))
    with _logs():
        assert box.start() is False
        assert box.sync.check() == []


def test_start_failure_before_first_contact_writes_no_database_entry(db, tmp_path):
    db.fail = True
    box = Box(db, tmp_path)
    with _logs():
        box.start()
    with open(box.path) as fh:
        assert json.load(fh).get('databases', {}) == {}


def test_settings_tables_created_later_let_the_box_reconcile(db, tmp_path):
    db.settings_tables_ready = False
    db.tables_creatable = False
    box = Box(db, tmp_path)
    with _logs():
        assert box.start() is False
    assert box.sync.reconciled is False
    db.tables_creatable = True
    box.sync.check()
    assert box.sync.reconciled is True


# --- optional groups --------------------------------------------------------

LOOK_ON = {'sync_group_look': 'true'}
LOOK = {'theme': '0', 'view_style': '0', 'sort_by': '1', 'sort_reverse': 'false',
        'limit_shows': 'false', 'window_length': '10'}


def _switch(box, on, group='look'):
    """The Shared settings window writes the switch; Kodi reports the change."""
    box.store.values[f'sync_group_{group}'] = 'true' if on else 'false'
    return box.sync.on_local_change()


def _look_keys(db):
    return {k for _, k in db.rows} & set(LOOK)


def test_switching_a_group_on_joins_it(db, tmp_path):
    box = _joined(db, tmp_path, **LOOK)
    rev = db.put('theme', '2')
    assert _switch(box, True) == ['theme']
    assert box.store.values['theme'] == '2'
    assert box.state.joined == {'tracking', 'look'}
    assert box.state.snapshot['theme'] == {'value': '2', 'rev': rev}
    box.notify.assert_called_once_with('look', 1)
    assert ('theme', '0') not in [(k, v) for k, v, *_ in db.writes]


def test_join_keeps_own_values_when_no_other_device_shares_the_group(db, tmp_path):
    # Rows stay after the last device left the group; nobody uses them.
    db.other_groups = ['tracking']
    box = _joined(db, tmp_path, **LOOK, **LOOK_ON)
    _switch(box, False)
    box.store.values['theme'] = '3'
    box.sync.on_local_change()
    assert _switch(box, True) == []
    assert box.store.values['theme'] == '3'
    assert db.rows[(ADDON_ID, 'theme')][0] == '3'
    box.notify.assert_not_called()
    assert [k for k, *_ in db.writes] == ['theme']  # equal rows are left alone
    assert box.sync.check() == []


def test_join_takes_a_row_another_device_writes_meanwhile(db, tmp_path):
    db.other_groups = ['tracking']
    db.put('theme', '1')
    box = _joined(db, tmp_path, **LOOK)
    real = db.write_setting

    def beaten(addon_id, key, *args, **kwargs):
        if key == 'theme':
            db.put('theme', '2')
        return real(addon_id, key, *args, **kwargs)
    with patch.object(db, 'write_setting', beaten):
        _switch(box, True)
    assert box.store.values['theme'] == '2' and db.rows[(ADDON_ID, 'theme')][0] == '2'


def test_tracking_always_takes_the_shared_values(db, tmp_path):
    db.other_groups = []
    db.put(PS, 'true')
    box = Box(db, tmp_path)
    box.start()
    assert box.store.values[PS] == 'true'


def test_applied_keys_are_reported_when_a_later_step_fails(db, tmp_path):
    # Without this the settings callback treats the received list as the
    # user's own edit, and this box picks new episodes for it.
    box = _joined(db, tmp_path, **LOOK)
    db.put(RO, d(4))
    box.store.values['sync_group_look'] = 'true'
    with patch.object(db, 'get_devices', side_effect=ConnectionError("gone")), \
            _logs():
        assert box.sync.check() == [RO]
    assert box.sync.check() == []


def test_failed_send_is_not_reported_as_connected(db, tmp_path):
    box = _joined(db, tmp_path)
    box.store.values[PS] = 'true'
    with patch.object(db, 'write_setting', side_effect=ConnectionError("gone")), \
            _logs():
        box.sync.on_local_change()
    assert box.sync.status()[0] == 'unreachable'


def test_checked_is_the_time_of_the_last_contact(db, tmp_path):
    db.fail = True
    box = Box(db, tmp_path)
    with _logs(), patch.object(mod.time, 'strftime', return_value='21:04'):
        box.start()
        assert box.sync.checked == ''
        db.fail = False
        box.sync.check()
    assert box.sync.checked == '21:04'
    with patch.object(mod.time, 'strftime', return_value='21:05'):
        box.sync.on_local_change()  # nothing changed, so nothing was asked
    assert box.sync.checked == '21:04'


def test_a_replaced_id_lists_its_groups(db, tmp_path):
    box = Box(db, tmp_path)
    name, _, mac = box.fp.partition('|')
    box.fp = f'{name}|'
    box.start()
    old = next(iter(db.box_groups))
    with open(box.path, encoding='utf-8') as f:
        data = json.load(f)
    data['box']['fingerprint'] = f'{name}|00:11:22:33:44:FF'  # copied from another box
    with open(box.path, 'w', encoding='utf-8') as f:
        json.dump(data, f)
    with patch.object(mod, 'host_fingerprint', return_value=f'{name}|{mac}'):
        box.sync.check()
    ident = box.sync.sharing()[0]
    assert ident != old and db.box_groups[ident] == ['tracking']


def test_stop_takes_the_box_off_the_other_devices_lists(db, tmp_path):
    box = _joined(db, tmp_path)
    box.sync.stop()
    assert list(db.box_groups.values()) == [[]]
    db.fail = True
    with _logs():
        box.sync.stop()  # never raises


def test_sharing_names_this_box_and_its_joined_groups_in_order(db, tmp_path):
    box = _joined(db, tmp_path, **LOOK)
    assert box.sync.sharing()[1] == ['tracking']
    _switch(box, True)
    ident, groups = box.sync.sharing()
    assert groups == ['tracking', 'look']
    assert db.box_groups[ident] == ['tracking', 'look']


def test_join_seeds_optional_keys_when_empty(db, tmp_path):
    box = Box(db, tmp_path, **LOOK, **LOOK_ON)
    box.start()
    assert _look_keys(db) == set(LOOK)
    assert db.rows[(ADDON_ID, 'window_length')][0] == '10'
    box.notify.assert_not_called()


def test_join_after_preview_takes_the_newest_rows(db, tmp_path):
    box = _joined(db, tmp_path, **LOOK)
    db.put('sort_by', '2')
    db.put('theme', '1')
    # The user looks at the preview; meanwhile another device changes both.
    db.put('sort_by', '4')
    db.put('theme', '3')
    _switch(box, True)
    assert (box.store.values['sort_by'], box.store.values['theme']) == ('4', '3')
    assert db.writes == []


def test_joining_does_not_hide_changes_of_other_groups(db, tmp_path):
    # Another device changes a Tracking setting while this one joins Look:
    # the join's own writes get later revisions than that change.
    box = _joined(db, tmp_path, **LOOK)
    real = db.get_setting_rows

    def rows_then_change(addon_id, ids, since_rev=0):
        found = real(addon_id, ids, since_rev)
        if 'theme' in ids and not db.box_changed:
            db.box_changed = True
            db.put(PS, 'true')
        return found
    db.box_changed = False
    with patch.object(db, 'get_setting_rows', rows_then_change):
        _switch(box, True)
    box.sync.check()
    assert box.store.values[PS] == 'true'


def test_switched_off_group_neither_receives_nor_sends(db, tmp_path):
    box = _joined(db, tmp_path, **LOOK, **LOOK_ON)
    box.sync._main.state.pending['theme'] = 1
    box.sync._main.state.deferred['sort_by'] = 1
    assert _switch(box, False) == []
    st = box.state
    assert st.joined == {'tracking'}
    assert not set(LOOK) & (set(st.snapshot) | set(st.pending) | set(st.deferred))
    before = len(db.writes)
    box.store.values['theme'] = '3'
    box.sync.on_local_change()
    db.put('sort_by', '5')
    assert box.sync.check() == []
    assert len(db.writes) == before
    assert (box.store.values['theme'], box.store.values['sort_by']) == ('3', '1')


def test_switching_on_again_rejoins(db, tmp_path):
    box = _joined(db, tmp_path, **LOOK, **LOOK_ON)
    _switch(box, False)
    box.store.values['theme'] = '3'
    box.sync.on_local_change()
    _switch(box, True)
    assert box.store.values['theme'] == '0'
    assert db.writes == []


def test_group_switched_while_the_service_was_off(db, tmp_path):
    box = _joined(db, tmp_path, **LOOK)
    db.put('theme', '2')
    # The same settings file, so the same sync marker.
    again = Box(db, tmp_path, **LOOK, **LOOK_ON, sync_joined='true')
    again.start()
    assert again.store.values['theme'] == '2'
    box = Box(db, tmp_path, **LOOK, sync_joined='true')
    box.start()
    assert box.state.joined == {'tracking'}


def test_receive_covers_only_active_joined_keys(db, tmp_path):
    box = _joined(db, tmp_path, **LOOK, **LOOK_ON, length='5')
    db.put('theme', '1')
    db.put('length', '9')
    assert box.sync.check() == ['theme']
    assert box.store.values['length'] == '5'


def test_optional_edit_is_sent(db, tmp_path):
    box = _joined(db, tmp_path, **LOOK, **LOOK_ON)
    box.store.values['view_style'] = '3'
    assert box.sync.on_local_change() == []
    assert db.rows[(ADDON_ID, 'view_style')][0] == '3'


def test_edit_right_after_a_join_survives_an_outage(db, tmp_path):
    box = _joined(db, tmp_path, **LOOK)
    _switch(box, True)
    db.fail = True
    box.store.values['theme'] = '3'
    with _logs():
        box.sync.on_local_change()
    db.fail = False
    box.sync.check()
    assert db.rows[(ADDON_ID, 'theme')][0] == '3'
    assert box.store.values['theme'] == '3'


def test_invalid_optional_row_is_not_applied(db, tmp_path):
    box = _joined(db, tmp_path, **LOOK, **LOOK_ON)
    db.put('theme', '7')
    db.put('limit_shows', 'yes')
    with _logs():
        assert box.sync.check() == []
    assert (box.store.values['theme'], box.store.values['limit_shows']) == ('0', 'false')


def test_optional_key_apply_defers_while_dialog_open(db, tmp_path):
    box = _joined(db, tmp_path, **LOOK, **LOOK_ON)
    db.put('theme', '1')
    box.flags['ui'] = True
    assert box.sync.check() == []
    assert box.sync.status() == ('waiting', 1)
    box.flags['ui'] = False
    assert box.sync.check() == ['theme']
    assert box.sync.status() == ('ok', 0)


def test_join_put_off_by_playback_notifies_once_it_is_applied(db, tmp_path):
    box = _joined(db, tmp_path, **LOOK)
    db.put('theme', '2')
    db.put('sort_by', '3')
    box.flags['playing'] = True
    _switch(box, True)
    box.sync.check()
    box.notify.assert_not_called()
    # Also when Kodi restarts before the video ended.
    again = Box(db, tmp_path, **box.store.values)
    again.start()
    again.notify.assert_called_once_with('look', 2)
    db.put('theme', '1')
    assert again.sync.check() == ['theme']
    again.notify.assert_called_once()


def test_put_off_join_that_is_switched_off_again_does_not_notify(db, tmp_path):
    box = _joined(db, tmp_path, **LOOK)
    db.put('theme', '2')
    box.flags['playing'] = True
    _switch(box, True)
    _switch(box, False)
    box.flags['playing'] = False
    box.sync.check()
    box.notify.assert_not_called()
    assert box.state.unannounced == {}


def test_join_skips_invalid_local_value(db, tmp_path):
    box = Box(db, tmp_path, **{**LOOK, 'view_style': 'true'}, **LOOK_ON)
    box.start()
    assert (ADDON_ID, 'view_style') not in db.rows
    assert 'look' in box.state.joined


def test_switch_on_while_database_is_down_joins_later(db, tmp_path):
    box = _joined(db, tmp_path, **LOOK)
    db.put('theme', '2')
    db.fail = True
    with _logs():
        assert _switch(box, True) == []
    assert box.store.values['theme'] == '0'
    assert box.sync.status()[0] == 'unreachable'
    db.fail = False
    assert box.sync.check() == ['theme']


def test_local_write_ignores_groups_this_box_does_not_share(db, tmp_path):
    box = _joined(db, tmp_path, selection='{}')
    box.sync.local_write('selection', d(5), {})
    assert 'selection' not in box.state.snapshot


def test_box_groups_written_when_groups_change(db, tmp_path):
    box = _joined(db, tmp_path, **LOOK)
    box_id = next(iter(db.boxes))
    assert db.box_groups == {box_id: ['tracking']}
    _switch(box, True)
    assert db.box_groups == {box_id: ['tracking', 'look']}
    db.box_groups.clear()
    box.sync.check()
    box.sync.check()
    assert db.box_groups == {}
    _switch(box, False)
    assert db.box_groups == {box_id: ['tracking']}


def test_cleared_data_registers_the_box_again(db, tmp_path):
    box = _joined(db, tmp_path)
    ids = set(db.boxes)
    for table in (db.rows, db.boxes, db.box_groups):
        table.clear()
    db.epoch = 'e2'
    with patch.object(mod, 'host_fingerprint', return_value=box.fp):
        box.sync.check()
    assert set(db.boxes) == ids and set(db.box_groups) == ids


def test_box_is_seen_again_once_a_day(db, tmp_path):
    box = _joined(db, tmp_path)
    db.boxes.clear()
    with patch.object(mod, 'host_fingerprint', return_value=box.fp):
        box.sync.check()
        assert db.boxes == {}
        with patch.object(mod.time, 'monotonic', return_value=mod.time.monotonic() + 86401):
            box.sync.check()
    assert len(db.boxes) == 1


def test_status_reports_unreachable_before_the_first_contact(db, tmp_path):
    db.fail = True
    box = Box(db, tmp_path)
    with _logs():
        box.start()
        assert box.sync.status() == ('unreachable', 0)
        db.fail = False
        box.sync.check()
    assert box.sync.status() == ('ok', 0)


def test_no_extra_queries_with_all_groups_off(db, tmp_path):
    box = _joined(db, tmp_path, **LOOK)
    box.sync.check()
    db.calls.clear()
    box.sync.check()
    assert db.calls == ['get_settings_meta']
    # A change of a group this box does not share is read past once.
    db.put('theme', '2')
    box.sync.check()
    db.calls.clear()
    box.sync.check()
    assert db.calls == ['get_settings_meta']


# --- clones (sync step 6a) -------------------------------------------------

CL = 'script.easytv.kids'
CL2 = 'script.easytv.news'


def _clone_box(db, tmp_path, name='a', others=True, **clone_values):
    """A joined box with clone CL installed; another device shares CL if ``others``."""
    if others:
        db.other_clones = {CL: 'Kids', CL2: 'News'}
    box = _joined(db, tmp_path, name=name)
    box.add_clone(CL, name='Kids', **clone_values)
    # The service's first background check; switches only act after it.
    box.sync.check_clones()
    return box


def _shared_clone_box(db, tmp_path, **kwargs):
    box = _clone_box(db, tmp_path, **kwargs)
    box.share(CL)
    box.sync.on_local_change()
    box.sync.take_applied_clones()
    box.notify.reset_mock()
    return box


def _events(log, level='warning'):
    return [c.kwargs.get('event') for c in getattr(log, level).call_args_list]


# joining

def test_switching_a_clone_on_joins_it_at_once(db, tmp_path):
    db.put('theme', '2', CL)
    box = _clone_box(db, tmp_path)
    box.share(CL)
    box.sync.on_local_change()
    assert box.clones[CL].values['theme'] == '2'
    box.notify.assert_called_once_with(CL, 1)
    assert box.sync.take_applied_clones() == {CL: ['theme']}
    assert db.box_clones[box.sync._box_id] == {CL: 'Kids'}
    assert box.sync.sharing_clones() == [CL]
    assert box.clones[CL].values['sync_joined'] == 'true'
    assert box.clone_state(CL).marked is True


def test_unrelated_save_with_a_paused_clone_makes_no_database_call(db, tmp_path):
    box = _clone_box(db, tmp_path)
    box.avail[CL] = 'other_version'
    box.share(CL)
    box.sync.on_local_change()
    db.calls.clear()
    box.sync.on_local_change()
    assert db.calls == []


def test_first_device_seeds_a_clone(db, tmp_path):
    box = _clone_box(db, tmp_path, others=False, theme='1')
    box.share(CL)
    box.sync.on_local_change()
    assert db.rows[(CL, 'theme')][0] == '1'
    assert db.rows[(CL, RO)][0] == '{}'
    assert (ADDON_ID, 'theme') not in db.rows


def test_clone_own_values_win_when_no_device_shares_it(db, tmp_path):
    db.put('theme', '2', CL)
    box = _clone_box(db, tmp_path, others=False)
    box.share(CL)
    box.sync.on_local_change()
    assert box.clones[CL].values['theme'] == '0'
    assert db.rows[(CL, 'theme')][0] == '0'


def test_old_form_list_is_seeded_and_kept(db, tmp_path):
    box = _clone_box(db, tmp_path, others=False, **{RO: '[367, 42]'})
    box.share(CL)
    box.sync.on_local_change()
    assert db.rows[(CL, RO)][0] == "{'42': '', '367': ''}"
    assert box.clones[CL].values[RO] == '[367, 42]'
    box.sync.check_clones()
    assert [w for w in db.writes if w[0] == RO] == []


def test_clone_syncs_primary_function(db, tmp_path):
    db.put('primary_function', '0', CL)
    box = _clone_box(db, tmp_path, primary_function='2')
    box.share(CL)
    box.sync.on_local_change()
    assert box.clones[CL].values['primary_function'] == '0'
    assert box.store.values.get('primary_function', '') != '0'


# receiving and sending

def test_clone_edit_is_sent_when_its_file_changes(db, tmp_path):
    box = _shared_clone_box(db, tmp_path)
    box.edit_clone(CL, 'theme', '3')
    assert box.sync.check_clone_edits() is True
    assert db.rows[(CL, 'theme')][0] == '3'
    db.calls.clear()
    assert box.sync.check_clone_edits() is False
    assert db.calls == []


def test_fresh_clone_edit_wins_when_a_check_comes_before_the_watch(db, tmp_path):
    box = _shared_clone_box(db, tmp_path)
    db.put('theme', '1', CL)
    box.edit_clone(CL, 'theme', '3')
    box.sync.check_clones()
    assert db.rows[(CL, 'theme')][0] == '3'
    assert box.clones[CL].values['theme'] == '3'


def test_unchanged_clone_file_reads_no_settings(db, tmp_path):
    box = _shared_clone_box(db, tmp_path)
    box.clones[CL].broken = True
    assert box.sync.check_clone_edits() is False


def test_own_apply_is_not_taken_for_an_edit(db, tmp_path):
    box = _shared_clone_box(db, tmp_path)
    db.put('theme', '2', CL)
    box.sync.check_clones()
    assert box.clones[CL].values['theme'] == '2'
    writes = list(db.writes)
    assert box.sync.check_clone_edits() is False
    assert db.writes == writes


def test_clone_edit_waits_for_the_settings_screen(db, tmp_path):
    box = _shared_clone_box(db, tmp_path)
    box.flags['ui'] = True
    box.edit_clone(CL, 'theme', '3')
    assert box.sync.check_clone_edits() is False
    assert db.rows[(CL, 'theme')][0] == '0'
    box.flags['ui'] = False
    assert box.sync.check_clone_edits() is True
    assert db.rows[(CL, 'theme')][0] == '3'


def test_clone_edit_kept_while_database_is_down(db, tmp_path):
    box = _shared_clone_box(db, tmp_path)
    db.fail = True
    box.edit_clone(CL, 'theme', '3')
    with _logs():
        box.sync.check_clone_edits()
    assert box.clone_state(CL).pending == {'theme': box.clone_state(CL).last_applied_rev}
    db.fail = False
    box.sync.check()
    box.sync.check_clones()
    assert db.rows[(CL, 'theme')][0] == '3'
    assert db.writes[-1][3] is not None


def test_clone_random_order_list_is_merged(db, tmp_path):
    db.put(RO, d(1), CL)
    box = _shared_clone_box(db, tmp_path)
    db.put(RO, d(1, 2), CL)
    box.edit_clone(CL, RO, d(1, 3))
    box.sync.check_clone_edits()
    assert db.rows[(CL, RO)][0] == d(1, 2, 3)
    assert box.clones[CL].values[RO] == d(1, 2, 3)


def test_rows_never_cross_addons(db, tmp_path):
    box = _shared_clone_box(db, tmp_path)
    box.store.values.update({'sync_group_look': 'true', 'theme': '0'})
    box.sync.on_local_change()
    db.put('theme', '2', CL)
    box.sync.check()
    assert box.store.values['theme'] == '0'
    box.sync.check_clones()
    assert box.clones[CL].values['theme'] == '2'
    box.store.values['theme'] = '1'
    box.sync.on_local_change()
    assert db.rows[(ADDON_ID, 'theme')][0] == '1'
    assert db.rows[(CL, 'theme')][0] == '2'
    box.sync.check_clones()
    assert box.clones[CL].values['theme'] == '2'


def test_failed_write_does_not_send_the_old_value(db, tmp_path):
    box = _shared_clone_box(db, tmp_path)
    box.clones[CL].raise_on = {'theme'}
    db.put('theme', '2', CL)
    with _logs():
        box.sync.check_clones()
    writes = list(db.writes)
    box.mtimes[CL] += 1
    box.sync.check_clone_edits()
    assert db.writes == writes
    box.clones[CL].raise_on = set()
    box.sync.check_clones()
    assert box.clones[CL].values['theme'] == '2'


def test_waiting_keys_are_read_in_one_query(db, tmp_path):
    box = _joined(db, tmp_path)
    box.flags['ui'] = True
    db.put(PS, 'true')
    db.put(RO, d(5))
    box.sync.check()
    assert set(box.sync._main.state.deferred) == {PS, RO}
    box.flags['ui'] = False
    db.calls.clear()
    box.sync.check()
    assert db.calls.count('get_setting_rows') == 1
    assert box.store.values[PS] == 'true' and box.store.values[RO] == d(5)


# lost settings

def _remake(box, cid, **values):
    """The clone is uninstalled and made again: defaults, no marker."""
    store = box.clones[cid]
    store.values = {RO: '{}', 'theme': '0', 'name': store.values['name'], **values}
    box.mtimes[cid] += 1


@pytest.mark.parametrize('case', ['between_checks', 'database_down', 'file_deleted',
                                  'no_other_device', 'main'])
def test_lost_settings_are_never_sent(db, tmp_path, case):
    db.put('theme', '2', CL)
    box = _shared_clone_box(db, tmp_path)
    assert box.clones[CL].values['theme'] == '2'
    if case == 'main':
        box.store.values.update({'sync_group_look': 'true'})
        db.put('theme', '2')
        box.sync.on_local_change()
        assert box.store.values['theme'] == '2'
        box.store.values = {RO: '{}', PS: 'false', 'theme': '0', 'sync_group_look': 'true',
                            'shared_clones': json.dumps([CL])}
    elif case == 'database_down':
        db.fail = True
        _remake(box, CL)
        with _logs():
            box.sync.check()
            box.sync.check_clones()
            box.sync.check_clone_edits()
        db.fail = False
    elif case == 'file_deleted':
        box.clones[CL].values = {'name': 'Kids'}
        box.mtimes[CL] = 0
    else:
        if case == 'no_other_device':
            db.other_clones = {}
        _remake(box, CL)
    with _logs() as log:
        for _ in range(3):
            box.sync.check()
            box.sync.check_clones()
            box.sync.check_clone_edits()
    assert not [w for w in db.writes if w[1] == '0' and w[0] == 'theme']
    assert db.rows[(CL, 'theme')][0] == '2'
    if case == 'main':
        assert box.store.values['theme'] == '2'
        assert box.state.marked is True
    elif case != 'file_deleted':
        assert box.clones[CL].values['theme'] == '2'
        assert box.clones[CL].values['sync_joined'] == 'true'
    assert 'settings_sync.settings_lost' in _events(log)


def test_one_look_without_the_marker_sends_nothing_and_drops_nothing(db, tmp_path):
    box = _shared_clone_box(db, tmp_path)
    box.clones[CL].values['sync_joined'] = ''
    box.edit_clone(CL, 'theme', '3')
    writes = list(db.writes)
    box.sync.check_clones()
    assert db.writes == writes
    state = box.clone_state(CL)
    assert state.joined == {'clone'} and state.snapshot and state.marked
    box.clones[CL].values['sync_joined'] = 'true'
    box.sync.check_clones()
    assert db.rows[(CL, 'theme')][0] == '3'


def test_state_from_before_the_marker_only_gets_it_written(db, tmp_path):
    box = _joined(db, tmp_path)
    with open(box.path) as fh:
        data = json.load(fh)
    data['databases']['easytv_db']['marked'] = False
    with open(box.path, 'w') as fh:
        json.dump(data, fh)
    box.store.values.pop('sync_joined')
    restarted = Box(db, tmp_path)
    restarted.store.values = box.store.values
    restarted.start()
    assert box.store.values['sync_joined'] == 'true'
    assert restarted.state.marked is True
    assert restarted.state.joined == {'tracking'}
    assert db.writes == []


def test_marker_waits_for_the_settings_screen(db, tmp_path):
    box = Box(db, tmp_path)
    box.flags['ui'] = True
    box.start()
    assert 'sync_joined' not in box.store.values
    assert box.state.marked is False
    box.flags['ui'] = False
    box.sync.check()
    assert box.store.values['sync_joined'] == 'true'
    assert box.state.marked is True


# availability

def test_disabled_clone_is_paused(db, tmp_path):
    box = _shared_clone_box(db, tmp_path)
    box.avail[CL] = 'disabled'
    db.put('theme', '2', CL)
    with _logs() as log:
        box.sync.check_clones()
        box.sync.check_clones()
    assert box.clones[CL].values['theme'] == '0'
    assert _events(log, 'info').count('settings_sync.clone_paused') == 1
    assert log.info.call_args_list[_events(log, 'info').index(
        'settings_sync.clone_paused')].kwargs['reason'] == 'disabled'
    assert box.clone_state(CL).joined == {'clone'}
    assert db.box_clones[box.sync._box_id] == {CL: 'Kids'}
    box.avail[CL] = 'ready'
    box.sync.check_clones()
    assert box.clones[CL].values['theme'] == '2'


def test_a_paused_clone_logs_once_when_it_resumes(db, tmp_path):
    box = _shared_clone_box(db, tmp_path)
    box.avail[CL] = 'other_version'
    with _logs() as log:
        box.sync.check_clones()
        box.avail[CL] = 'ready'
        box.sync.check_clones()
        box.sync.check_clones()
    resumed = [c for c in log.info.call_args_list
               if c.kwargs.get('event') == 'settings_sync.clone_resumed']
    assert len(resumed) == 1
    assert resumed[0].kwargs == {'event': 'settings_sync.clone_resumed',
                                 'addon_id': CL, 'was': 'other_version'}


def test_a_clone_that_was_never_paused_logs_no_resume(db, tmp_path):
    box = _shared_clone_box(db, tmp_path)
    with _logs() as log:
        box.sync.check_clones()
        box.sync.check_clones()
    assert 'settings_sync.clone_resumed' not in _events(log, 'info')


def test_outdated_clone_is_paused_and_catches_up_after_its_update(db, tmp_path):
    box = _shared_clone_box(db, tmp_path)
    box.avail[CL] = 'other_version'
    db.put('theme', '2', CL)
    box.sync.check_clones()
    assert box.clones[CL].values['theme'] == '0'
    box.avail[CL] = 'ready'
    box.sync.check_clones()
    assert box.clones[CL].values['theme'] == '2'


def test_edit_made_while_outdated_survives_the_update(db, tmp_path):
    box = _shared_clone_box(db, tmp_path)
    box.avail[CL] = 'other_version'
    box.edit_clone(CL, 'theme', '3')
    with _logs() as log:
        for phase in ('other_version', 'missing', 'disabled', 'other_version'):
            box.avail[CL] = phase
            box.sync.check()
            box.sync.check_clones()
            assert box.sync.check_clone_edits() is False
            if phase == 'missing':
                assert db.box_clones[box.sync._box_id] == {}
    assert db.rows[(CL, 'theme')][0] == '0'
    assert not [e for e in _events(log) if e and 'error' in e]
    box.avail[CL] = 'ready'
    box.sync.check_clones()
    assert db.rows[(CL, 'theme')][0] == '3'
    assert db.box_clones[box.sync._box_id] == {CL: 'Kids'}


def test_failing_clone_does_not_stop_the_others(db, tmp_path):
    box = _shared_clone_box(db, tmp_path)
    box.add_clone(CL2, name='News')
    box.share(CL, CL2)
    box.sync.on_local_change()
    box.clones[CL].broken = True
    db.put('theme', '2', CL2)
    db.put(PS, 'true')
    with _logs() as log:
        assert box.sync.check() == [PS]
        box.sync.check_clones()
        box.sync.check_clones()
    assert box.clones[CL2].values['theme'] == '2'
    assert _events(log).count('settings_sync.clone_error') == 1
    box.clones[CL].broken = False
    with _logs() as log:
        box.sync.check_clones()
    assert 'settings_sync.check_recovered' in _events(log, 'info')


def test_paused_clone_does_not_keep_the_status_waiting(db, tmp_path):
    box = _shared_clone_box(db, tmp_path)
    box.flags['ui'] = True
    db.put('theme', '2', CL)
    box.sync.check()
    box.sync.check_clones()
    assert box.sync.status() == (mod.STATUS_WAITING, 1)
    box.avail[CL] = 'disabled'
    box.sync.check_clones()
    assert box.sync.status() == (mod.STATUS_OK, 0)


def test_database_lost_during_one_clone_skips_the_rest(db, tmp_path):
    box = _shared_clone_box(db, tmp_path)
    box.add_clone(CL2, name='News')
    box.share(CL, CL2)
    box.sync.on_local_change()
    db.put('theme', '2', CL)
    db.put('theme', '2', CL2)
    real = box.clones[CL].factory

    def going_down():
        db.fail = True
        return real()
    box.clones[CL].factory = going_down
    with _logs() as log:
        box.sync.check_clones()
    assert box.clones[CL2].values['theme'] == '0'
    assert _events(log).count('settings_sync.clone_error') <= 1
    box.clones[CL].factory = real
    db.fail = False
    box.sync.check()
    box.sync.check_clones()
    assert box.clones[CL2].values['theme'] == '2'


# leaving

def test_switching_a_clone_off_keeps_its_values(db, tmp_path):
    db.put('theme', '2', CL)
    box = _shared_clone_box(db, tmp_path)
    box.share()
    box.sync.on_local_change()
    assert box.clones[CL].values['theme'] == '2'
    assert box.clone_state(CL).joined == set()
    assert db.box_clones[box.sync._box_id] == {}
    assert box.sync.sharing_clones() == []
    db.put('theme', '1', CL)
    box.sync.check_clones()
    assert box.clones[CL].values['theme'] == '2'


def test_stop_takes_the_device_off_the_clone_lists(db, tmp_path):
    box = _shared_clone_box(db, tmp_path)
    box.sync.stop()
    assert db.box_clones[box.sync._box_id] == {}
    assert box.clone_state(CL).joined == {'clone'}


def test_database_cleared_while_kodi_was_off_rejoins_clones(db, tmp_path):
    box = _shared_clone_box(db, tmp_path, others=False)
    db.rows.clear()
    db.box_clones.clear()
    db.epoch = 'e2'
    restarted = Box(db, tmp_path)
    restarted.clones, restarted.avail, restarted.mtimes = box.clones, box.avail, box.mtimes
    restarted.store.values = box.store.values
    with _logs():
        restarted.start()
        restarted.sync.check_clones()
    assert db.rows[(CL, 'theme')][0] == '0'
    assert db.box_clones[restarted.sync._box_id] == {CL: 'Kids'}


def test_database_cleared_while_a_clone_was_paused(db, tmp_path):
    box = _shared_clone_box(db, tmp_path)
    box.avail[CL] = 'disabled'
    db.rows.clear()
    db.epoch = 'e2'
    db.put('theme', '2', CL)
    with _logs():
        box.sync.check()
        box.sync.check_clones()
    box.avail[CL] = 'ready'
    with _logs():
        box.sync.check_clones()
    assert box.clones[CL].values['theme'] == '2'
    assert box.clone_state(CL).epoch == 'e2'


# cost

def test_no_extra_queries_with_all_clones_off(db, tmp_path):
    box = _clone_box(db, tmp_path)
    db.calls.clear()
    box.sync.check_clones()
    assert box.sync.check_clone_edits() is False
    assert db.calls == []


def test_start_does_not_touch_clones(db, tmp_path):
    box = _clone_box(db, tmp_path)
    box.share(CL)
    box.clones[CL].broken = True
    restarted = Box(db, tmp_path)
    restarted.clones, restarted.avail = box.clones, box.avail
    restarted.store.values = box.store.values
    assert restarted.start() is True
    assert (CL, 'theme') not in db.rows


def test_box_clones_written_once_per_change(db, tmp_path):
    box = _shared_clone_box(db, tmp_path)
    db.calls.clear()
    for _ in range(3):
        box.sync.check()
        box.sync.check_clones()
    assert 'set_box_clones' not in db.calls


def test_heartbeat_between_clones(db, tmp_path):
    box = _shared_clone_box(db, tmp_path)
    box.add_clone(CL2, name='News')
    box.share(CL, CL2)
    box.sync.on_local_change()
    box.heartbeats.clear()
    box.sync.check_clones()
    assert len(box.heartbeats) == 2


def test_start_keeps_stored_clone_states(db, tmp_path):
    _shared_clone_box(db, tmp_path)
    restarted = Box(db, tmp_path)
    restarted.start()
    assert restarted.clone_state(CL).joined == {'clone'}


# --- whole-branch review -------------------------------------------------------

def test_clone_turned_off_and_on_again_gets_its_marker(db, tmp_path):
    db.put('theme', '2', CL)
    box = _shared_clone_box(db, tmp_path)
    db.other_clones = {}
    box.share()
    box.sync.on_local_change()
    _remake(box, CL)
    box.share(CL)
    box.sync.on_local_change()
    assert box.clones[CL].values.get('sync_joined') == 'true'
    box.edit_clone(CL, 'theme', '3')
    with _logs() as log:
        for _ in range(3):
            box.sync.check_clone_edits()
            box.sync.check()
            box.sync.check_clones()
    assert 'settings_sync.settings_lost' not in _events(log)
    assert box.clones[CL].values['theme'] == '3'
    assert db.rows[(CL, 'theme')][0] == '3'


def test_clone_save_during_its_run_is_sent(db, tmp_path):
    box = _shared_clone_box(db, tmp_path)
    db.put('view_style', '1', 'script.easytv.other')  # a new revision: the clone receives
    orig = db.get_setting_rows
    done = []

    def rows(addon_id, ids, since=0):
        found = orig(addon_id, ids, since)
        if addon_id == CL and not done:
            done.append(1)
            box.edit_clone(CL, 'theme', '3')   # the user closes the settings screen now
        return found
    db.get_setting_rows = rows
    box.sync.check_clones()
    db.get_setting_rows = orig
    for _ in range(2):
        box.sync.check_clone_edits()
    assert db.rows[(CL, 'theme')][0] == '3'


def test_idle_clone_watch_touches_no_file(db, tmp_path):
    from resources.lib.service import sync_state
    box = _joined(db, tmp_path)
    reads = []
    real = sync_state._read
    with patch.object(sync_state, '_read', side_effect=lambda p: reads.append(p) or real(p)), \
            patch.object(sync_state, 'save_sync_state') as save:
        for _ in range(3):
            box.sync.check_clone_edits()
    assert reads == [] and not save.called


def test_clone_switched_off_while_database_is_down_sends_nothing(db, tmp_path):
    box = _shared_clone_box(db, tmp_path)
    db.fail = True
    box.share()
    with _logs():
        box.sync.on_local_change()
    db.fail = False
    box.edit_clone(CL, 'theme', '3')
    with _logs():
        box.sync.check_clone_edits()
    assert db.rows.get((CL, 'theme'), ('x',))[0] != '3'


def test_clone_log_lines_name_the_clone(db, tmp_path):
    box = _shared_clone_box(db, tmp_path)
    box.flags['ui'] = True
    db.put('theme', '2', CL)
    with _logs() as log:
        box.sync.check_clones()
    deferred = [c for c in log.debug.call_args_list
                if c.kwargs.get('event') == 'settings_sync.apply_deferred']
    assert deferred and all(c.kwargs.get('addon_id') == CL for c in deferred)


def test_main_lost_settings_log_names_no_addon(db, tmp_path):
    box = _joined(db, tmp_path, sync_group_look='true')
    box.sync.on_local_change()
    box.store.values.pop('sync_joined', None)
    with _logs() as log:
        box.sync.check()
        box.sync.check()
    lost = [c for c in log.warning.call_args_list
            if c.kwargs.get('event') == 'settings_sync.settings_lost']
    assert lost and 'addon_id' not in lost[0].kwargs


def test_clone_disabled_during_its_run_is_paused_not_an_error(db, tmp_path):
    box = _shared_clone_box(db, tmp_path)
    db.put('theme', '2', CL)

    def disabled_now():
        box.avail[CL] = 'disabled'
        raise RuntimeError('add-on not found')
    box.clones[CL].on_get = disabled_now
    with _logs() as log:
        box.sync.check_clones()
    assert 'settings_sync.clone_error' not in _events(log)
    assert 'settings_sync.clone_paused' in _events(log, 'info')


def test_clones_wait_for_the_first_background_check(db, tmp_path):
    box = _joined(db, tmp_path)
    box.add_clone(CL, name='Kids')
    db.other_clones = {CL: 'Kids'}
    box.share(CL)
    box.sync.on_local_change()
    assert box.sync.sharing_clones() == []
    assert box.sync._box_id not in db.box_clones
    box.sync.check_clones()
    assert box.clone_state(CL).joined == {'clone'}


def test_clones_checked_only_after_the_first_background_check(db, tmp_path):
    box = _joined(db, tmp_path)
    assert box.sync.clones_checked is False
    box.sync.check_clones()
    assert box.sync.clones_checked is True


# --- choices a shared clone takes along ---------------------------------------

PL = 'special://profile/playlists/video/'
KIDS_PL = PL + 'Kids.xsp'
ICON = 'built-in:icon-ember.png'
CHOICES = ('user_playlist_path', 'movie_user_playlist_path', 'playlist_source', 'icon_choice')


def _choice_rows(db):
    return {k: v[0] for (a, k), v in db.rows.items() if a == CL and k in CHOICES}


def _choice_queries(db):
    return [ids for addon_id, ids in db.queried if set(ids) & set(CHOICES)]


def test_choices_are_written_once(db, tmp_path):
    box = _shared_clone_box(db, tmp_path, others=False, user_playlist_path=KIDS_PL,
                            playlist_source='1', icon_choice=ICON)
    assert _choice_rows(db) == {'user_playlist_path': KIDS_PL, 'playlist_source': '1',
                                'icon_choice': ICON}
    assert box.clone_state(CL).choices == {
        'user_playlist_path': KIDS_PL, 'movie_user_playlist_path': '',
        'playlist_source': '1', 'icon_choice': ICON}
    writes = len(db.writes)
    box.sync.check_clones()
    box.sync.check_clones()
    assert len(db.writes) == writes


def test_second_check_makes_no_extra_query(db, tmp_path):
    box = _shared_clone_box(db, tmp_path, user_playlist_path=KIDS_PL)
    # The join read the choice rows in its own query.
    assert [ids for ids in _choice_queries(db) if 'theme' not in ids] == []
    db.queried.clear()
    box.sync.check_clones()
    box.sync.check()
    assert _choice_queries(db) == []


def test_main_addon_has_no_choices(db, tmp_path):
    box = _joined(db, tmp_path, user_playlist_path=KIDS_PL)
    box.sync.check()
    assert not any(set(ids) & set(CHOICES) for addon_id, ids in db.queried
                   if addon_id == ADDON_ID)
    assert box.state.choices == {}


def test_empty_choice_does_not_take_the_row(db, tmp_path):
    db.put('user_playlist_path', KIDS_PL, CL)
    box = _shared_clone_box(db, tmp_path, others=False)
    assert _choice_rows(db) == {'user_playlist_path': KIDS_PL}
    assert box.clone_state(CL).choices['user_playlist_path'] == ''


def test_own_choice_replaces_an_old_row_when_own_values_win(db, tmp_path):
    db.put('user_playlist_path', PL + 'Old.xsp', CL)
    _shared_clone_box(db, tmp_path, others=False, user_playlist_path=KIDS_PL)
    assert _choice_rows(db)['user_playlist_path'] == KIDS_PL


def test_second_device_does_not_replace_choices_on_join(db, tmp_path):
    db.put('user_playlist_path', PL + 'Theirs.xsp', CL)
    box = _shared_clone_box(db, tmp_path, user_playlist_path=KIDS_PL)
    assert _choice_rows(db)['user_playlist_path'] == PL + 'Theirs.xsp'
    assert box.clones[CL].values['user_playlist_path'] == KIDS_PL


def test_refused_row_is_filled_in(db, tmp_path):
    db.put('user_playlist_path', 'smb://host/x.xsp', CL)
    _shared_clone_box(db, tmp_path, user_playlist_path=KIDS_PL)
    assert _choice_rows(db)['user_playlist_path'] == KIDS_PL


def test_refused_choice_is_logged_without_its_value(db, tmp_path):
    secret = 'smb://secret-host/x.xsp'
    rev = db.put('user_playlist_path', secret, CL)
    with _logs() as log:
        box = _shared_clone_box(db, tmp_path)
        box.sync.check_clones()
    refused = [c for c in log.warning.call_args_list
               if c.kwargs.get('event') == 'settings_sync.value_rejected']
    assert len(refused) == 1
    assert refused[0].kwargs['key'] == 'user_playlist_path'
    assert refused[0].kwargs['rev'] == rev
    assert refused[0].kwargs['length'] == len(secret)
    assert secret not in str(log.mock_calls)


def test_clone_shared_before_choices_existed(db, tmp_path):
    box = _shared_clone_box(db, tmp_path, others=False, user_playlist_path=KIDS_PL)
    # As a 6a device left it: joined, no choices known, no choice rows.
    box.sync._clones[CL].state.choices.clear()
    for key in CHOICES:
        db.rows.pop((CL, key), None)
    db.queried.clear()
    box.sync.check_clones()
    assert _choice_queries(db) == [CHOICES]
    assert _choice_rows(db) == {'user_playlist_path': KIDS_PL}
    db.queried.clear()
    box.sync.check_clones()
    assert _choice_queries(db) == []


def _failing_choice_writes(db, times):
    real = db.write_setting
    left = [times]

    def write_setting(addon_id, setting_id, value, box_id, if_rev_at_most=None):
        if setting_id in CHOICES and left[0]:
            left[0] -= 1
            raise ConnectionError('lost')
        return real(addon_id, setting_id, value, box_id, if_rev_at_most)
    db.write_setting = write_setting


def test_failed_choice_is_sent_at_the_next_check(db, tmp_path):
    box = _shared_clone_box(db, tmp_path, others=False)
    box.edit_clone(CL, 'user_playlist_path', KIDS_PL)
    _failing_choice_writes(db, 1)
    box.sync.check_clone_edits()
    assert 'user_playlist_path' not in _choice_rows(db)
    box.sync.check_clones()
    assert _choice_rows(db)['user_playlist_path'] == KIDS_PL
    assert box.clone_state(CL).choices['user_playlist_path'] == KIDS_PL


def test_retrying_a_choice_sends_no_other_edit(db, tmp_path):
    box = _shared_clone_box(db, tmp_path, others=False)
    box.edit_clone(CL, 'user_playlist_path', KIDS_PL)
    _failing_choice_writes(db, 1)
    box.sync.check_clone_edits()
    db.writes.clear()
    box.sync.check_clones()
    assert [w[0] for w in db.writes] == ['user_playlist_path']


def test_changed_playlist_is_sent(db, tmp_path):
    box = _shared_clone_box(db, tmp_path, user_playlist_path=KIDS_PL)
    box.edit_clone(CL, 'user_playlist_path', PL + 'New.xsp')
    box.sync.check_clone_edits()
    assert _choice_rows(db)['user_playlist_path'] == PL + 'New.xsp'


def test_choices_are_never_applied_by_sync(db, tmp_path):
    box = _shared_clone_box(db, tmp_path, user_playlist_path=KIDS_PL)
    db.put('user_playlist_path', PL + 'Theirs.xsp', CL)
    db.put('icon_choice', ICON, CL)
    box.sync.check_clones()
    assert box.clones[CL].values['user_playlist_path'] == KIDS_PL
    assert 'icon_choice' not in box.clones[CL].values


def test_leaving_clears_the_choices(db, tmp_path):
    box = _shared_clone_box(db, tmp_path, user_playlist_path=KIDS_PL)
    box.share()
    box.sync.on_local_change()
    box.sync.check_clones()
    assert box.clone_state(CL).choices == {}


def test_new_epoch_clears_the_choices(db, tmp_path):
    box = _shared_clone_box(db, tmp_path, others=False, user_playlist_path=KIDS_PL)
    db.rows.clear()
    db.epoch = 'e2'
    box.sync.check()
    box.sync.check_clones()
    assert _choice_rows(db) == {'user_playlist_path': KIDS_PL}


def _counted_reads(box, cid):
    """Count the Addon objects made for a clone's settings."""
    store = box.clones[cid]
    made = []
    real = store.factory

    def factory():
        made.append(1)
        return real()
    store.factory = factory
    return made


def test_steady_clone_check_reads_its_settings_once(db, tmp_path):
    box = _shared_clone_box(db, tmp_path, user_playlist_path=KIDS_PL)
    box.sync.check_clones()
    made = _counted_reads(box, CL)
    box.sync.check_clones()
    # Its name, and one read for the marker and the choices.
    assert len(made) == 2


def test_clone_edit_checks_its_choices_once(db, tmp_path):
    box = _shared_clone_box(db, tmp_path, user_playlist_path=KIDS_PL)
    box.sync.check_clones()
    box.edit_clone(CL, 'user_playlist_path', PL + 'New.xsp')
    db.writes.clear()
    made = _counted_reads(box, CL)
    # A check that finds the save sends the edits, then syncs.
    box.sync.check_clones()
    assert [w[0] for w in db.writes] == ['user_playlist_path']
    # Name, marker and choices, the edits.
    assert len(made) == 3


def test_choice_edit_waits_while_the_database_is_down(db, tmp_path):
    box = _shared_clone_box(db, tmp_path, user_playlist_path=KIDS_PL)
    box.sync.check_clones()
    box.edit_clone(CL, 'user_playlist_path', PL + 'New.xsp')
    box.edit_clone(CL, 'icon_choice', ICON)
    db.fail = True
    db.calls.clear()
    box.sync.check_clone_edits()
    assert 'write_setting' not in db.calls
    db.fail = False
    box.sync.check_clones()
    assert _choice_rows(db)['user_playlist_path'] == PL + 'New.xsp'
    assert _choice_rows(db)['icon_choice'] == ICON


def test_failed_choice_send_stops_the_others(db, tmp_path):
    # With the database gone, each further send would wait out its timeouts.
    box = _shared_clone_box(db, tmp_path, user_playlist_path=KIDS_PL)
    box.sync.check_clones()
    box.edit_clone(CL, 'user_playlist_path', PL + 'New.xsp')
    box.edit_clone(CL, 'icon_choice', ICON)
    tried = []
    real = db.write_setting

    def write_setting(addon_id, setting_id, value, box_id, if_rev_at_most=None):
        if setting_id in CHOICES:
            tried.append(setting_id)
            raise ConnectionError('lost')
        return real(addon_id, setting_id, value, box_id, if_rev_at_most)
    db.write_setting = write_setting
    box.sync.check_clone_edits()
    assert len(tried) == 1
    db.write_setting = real
    box.sync.check_clones()
    assert _choice_rows(db)['icon_choice'] == ICON
