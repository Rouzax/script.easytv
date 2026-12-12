"""Tests for the local sync state file and box identity."""
import json
import os
from unittest.mock import patch

import pytest

from resources.lib.service import sync_state as st


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "sync_state.json")


def test_missing_file_means_not_joined(path):
    state = st.load_sync_state(path, 'db')
    assert state == st.SyncState()
    assert state.joined == set()


@pytest.mark.parametrize("content", ["{not json", "[1, 2]", '{"version": 1, "databases": []}'])
def test_unreadable_file_means_not_joined(path, content):
    with open(path, "w") as fh:
        fh.write(content)
    with patch.object(st, "log") as log:
        assert st.load_sync_state(path, 'db') == st.SyncState()
    assert log.warning.call_args.kwargs["event"] == "sync_state.load_error"


def test_round_trip_per_database_name(path):
    a = st.SyncState(epoch='e1', joined={'tracking'},
                     snapshot={'random_order_shows': {'value': "{'5': 'A'}", 'rev': 3}},
                     last_applied_rev=3, pending={'include_positioned_specials': 2},
                     deferred={'random_order_shows': 1}, unreconciled=True)
    b = st.SyncState(epoch='e2')
    assert st.save_sync_state(path, 'a', a, {})
    assert st.save_sync_state(path, 'b', b, {})
    assert st.load_sync_state(path, 'a') == a
    assert st.load_sync_state(path, 'b') == b
    a.last_applied_rev = 4
    assert st.save_sync_state(path, 'a', a, {})
    assert st.load_sync_state(path, 'b') == b
    assert isinstance(st.load_sync_state(path, 'a').joined, set)


def test_bad_fields_fall_back_to_defaults(path):
    with open(path, "w") as fh:
        json.dump({"version": 1, "databases": {"db": {
            "epoch": 5, "joined": "tracking", "snapshot": [], "last_applied_rev": "x",
            "pending": {"a": "b"}, "deferred": None, "unreconciled": "yes"}}}, fh)
    assert st.load_sync_state(path, 'db') == st.SyncState()


def test_save_is_atomic(path):
    assert st.save_sync_state(path, 'db', st.SyncState(epoch='old'), {})
    with open(path) as fh:
        before = fh.read()
    calls = []
    real_replace = os.replace

    def replace(src, dst):
        calls.append((src, dst))
        return real_replace(src, dst)
    with patch.object(st.os, "replace", side_effect=replace):
        assert st.save_sync_state(path, 'db', st.SyncState(epoch='new'), {})
    assert calls and os.path.dirname(calls[0][0]) == os.path.dirname(path)
    assert calls[0][1] == path

    with patch.object(st.os, "replace", side_effect=OSError("disk full")):
        assert st.save_sync_state(path, 'db', st.SyncState(epoch='newer'), {}) is False
    with open(path) as fh:
        assert json.load(fh)["databases"]["db"]["epoch"] == "new"
    assert before != ""


def test_box_id_is_stable_for_same_fingerprint(path):
    first, regenerated = st.box_id(path, 'Living|00:11:22:33:44:AA')
    assert regenerated is False and len(first) == 36
    again, regenerated = st.box_id(path, 'Living|00:11:22:33:44:AA')
    assert (again, regenerated) == (first, False)


def test_box_id_keeps_database_state(path):
    st.save_sync_state(path, 'db', st.SyncState(epoch='e'), {})
    st.box_id(path, 'Living|00:11:22:33:44:AA')
    assert st.load_sync_state(path, 'db').epoch == 'e'


def test_box_id_regenerates_when_fingerprint_differs(path):
    first, _ = st.box_id(path, 'Living|00:11:22:33:44:AA')
    with patch.object(st, "log") as log:
        second, regenerated = st.box_id(path, 'Bedroom|00:11:22:33:44:BB')
    assert regenerated is True and second != first
    assert log.warning.call_args.kwargs["event"] == "sync_state.box_regenerated"
    assert st.box_id(path, 'Bedroom|00:11:22:33:44:BB') == (second, False)


def test_unknown_mac_does_not_regenerate(path):
    first, _ = st.box_id(path, 'Living|00:11:22:33:44:AA')
    assert st.box_id(path, 'Living|') == (first, False)


def test_box_id_kept_when_first_start_had_no_mac(path):
    first, _ = st.box_id(path, 'Living|')
    assert st.box_id(path, 'Living|00:11:22:33:44:AA') == (first, False)
    assert st.box_id(path, 'Living|00:11:22:33:44:AA') == (first, False)


def test_box_id_replacement_logs_no_name_or_mac(path):
    st.box_id(path, 'Living|00:11:22:33:44:AA')
    with patch.object(st, "log") as log:
        st.box_id(path, 'Bedroom|00:11:22:33:44:BB')
    logged = str(log.warning.call_args)
    for private in ('Living', 'Bedroom', '00:11:22:33:44:AA', '00:11:22:33:44:BB'):
        assert private not in logged


def test_fingerprints_conflict_only_when_both_have_a_mac():
    assert st.fingerprints_conflict('Living|00:11:22:33:44:AA', 'Bedroom|00:11:22:33:44:BB')
    assert not st.fingerprints_conflict('Living|00:11:22:33:44:AA', 'Living|00:11:22:33:44:AA')
    assert not st.fingerprints_conflict('Living|00:11:22:33:44:AA', 'Living|')
    assert not st.fingerprints_conflict('Living|', 'Living|00:11:22:33:44:AA')


def test_a_renamed_box_keeps_its_id(path):
    # A new id would leave the old name on the other devices' lists.
    first, _ = st.box_id(path, 'Kodi|00:11:22:33:44:AA')
    assert st.box_id(path, 'Bedroom|00:11:22:33:44:AA') == (first, False)
    assert json.load(open(path, encoding='utf-8'))['box']['fingerprint'] == 'Bedroom|00:11:22:33:44:AA'


def test_regenerate_box_id(path):
    first, _ = st.box_id(path, 'Living|00:11:22:33:44:AA')
    new = st.regenerate_box_id(path, 'Living|00:11:22:33:44:AA')
    assert new != first
    assert st.box_id(path, 'Living|00:11:22:33:44:AA') == (new, False)


def test_fingerprint_does_not_wait_for_the_mac():
    # Waiting would hold up the service start; a later check reads it.
    def info(label):
        return 'Living' if label == 'System.FriendlyName' else 'Busy'
    with patch.object(st.xbmc, "getInfoLabel", side_effect=info), \
            patch.object(st.xbmc, "sleep") as sleep:
        assert st.host_fingerprint() == 'Living|'
    sleep.assert_not_called()


def test_fingerprint_in_another_language_does_not_take_busy_for_a_mac():
    # Kodi translates the word it answers while the network is not ready.
    def info(label):
        return 'Living' if label == 'System.FriendlyName' else 'Bezig'
    with patch.object(st.xbmc, "getInfoLabel", side_effect=info):
        assert st.host_fingerprint() == 'Living|'


def test_a_stored_translated_busy_keeps_the_id(path):
    first, _ = st.box_id(path, 'Living|Bezig')
    assert st.box_id(path, 'Living|00:11:22:33:44:AA') == (first, False)
    assert st.box_id(path, 'Living|00:11:22:33:44:AA') == (first, False)


def test_fingerprint_with_the_mac_known():
    def info(label):
        return 'Living' if label == 'System.FriendlyName' else '00:11:22:33:44:AA'
    with patch.object(st.xbmc, "getInfoLabel", side_effect=info):
        assert st.host_fingerprint() == 'Living|00:11:22:33:44:AA'


def test_clone_states_round_trip(path):
    main = st.SyncState(epoch='e1', joined={'tracking'}, marked=True)
    kids = st.SyncState(epoch='e1', joined={'clone'}, last_applied_rev=7, marked=True,
                        lost=True, snapshot={'theme': {'value': '2', 'rev': 7}})
    assert st.save_sync_state(path, 'db', main, {'script.easytv.kids': kids})
    assert st.load_sync_state(path, 'db') == main
    assert st.load_clone_states(path, 'db') == {'script.easytv.kids': kids}
    assert st.load_clone_states(path, 'other') == {}


def test_bad_clone_entries_are_dropped_or_fresh(path):
    with open(path, "w") as fh:
        json.dump({"version": 1, "databases": {"db": {"epoch": "e", "clones": {
            "script.easytv.ok": {"epoch": 5, "marked": "yes"},
            "script.easytv/../x": {"epoch": "e"},
            "script.easytv.A": {"epoch": "e"}}}}}, fh)
    assert st.load_clone_states(path, 'db') == {'script.easytv.ok': st.SyncState()}
    with open(path, "w") as fh:
        json.dump({"version": 1, "databases": {"db": {"clones": []}}}, fh)
    assert st.load_clone_states(path, 'db') == {}


def test_state_file_without_clones_loads(path):
    with open(path, "w") as fh:
        json.dump({"version": 1, "databases": {"db": {"epoch": "e", "joined": ["tracking"]}}}, fh)
    assert st.load_sync_state(path, 'db').joined == {'tracking'}
    assert st.load_sync_state(path, 'db').marked is False
    assert st.load_clone_states(path, 'db') == {}


def test_equal_state_is_not_written_again(path):
    state = st.SyncState(epoch='e1', joined={'tracking'})
    assert st.save_sync_state(path, 'db', state, {})
    with patch.object(st, '_write') as write:
        assert st.save_sync_state(path, 'db', state, {})
    write.assert_not_called()
    state.last_applied_rev = 2
    with patch.object(st, '_write', return_value=True) as write:
        assert st.save_sync_state(path, 'db', state, {})
    write.assert_called_once()


def test_state_without_choices_loads(path):
    with open(path, "w") as fh:
        json.dump({"version": 1, "databases": {"db": {"epoch": "e", "clones": {
            "script.easytv.kids": {"epoch": "e", "joined": ["clone"]}}}}}, fh)
    assert st.load_clone_states(path, 'db')['script.easytv.kids'].choices == {}


def test_choices_round_trip_and_bad_ones_are_dropped(path):
    kids = st.SyncState(epoch='e', joined={'clone'}, choices={'icon_choice': ''})
    assert st.save_sync_state(path, 'db', st.SyncState(), {'script.easytv.kids': kids})
    assert st.load_clone_states(path, 'db')['script.easytv.kids'] == kids
    with open(path, "w") as fh:
        json.dump({"version": 1, "databases": {"db": {"clones": {"script.easytv.kids": {
            "choices": {"icon_choice": 5, "playlist_source": "1"}}}}}}, fh)
    assert st.load_clone_states(path, 'db')['script.easytv.kids'].choices == {
        'playlist_source': '1'}
