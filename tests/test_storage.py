"""Tests for resources/lib/data/storage.py."""
from unittest.mock import MagicMock, call, patch

import pytest

from resources.lib.constants import PROP_SYNC_REV
from resources.lib.data.storage import (
    SharedDatabaseStorage,
    SyncResult,
    WindowPropertyStorage,
    _build_property_key,
)


class TestWindowPropertyStorageGetTrackedShowIds:
    """Tests for WindowPropertyStorage.get_tracked_show_ids()."""

    def test_returns_empty_set_and_zero_revision(self):
        storage = WindowPropertyStorage()

        show_ids, revision = storage.get_tracked_show_ids()

        assert show_ids == set()
        assert revision == 0

    def test_return_types(self):
        storage = WindowPropertyStorage()

        show_ids, revision = storage.get_tracked_show_ids()

        assert isinstance(show_ids, set)
        assert isinstance(revision, int)


class TestSharedDatabaseStorageGetTrackedShowIds:
    """Tests for SharedDatabaseStorage.get_tracked_show_ids()."""

    def _make_storage(self):
        """Create a SharedDatabaseStorage with a mocked database."""
        mock_db = MagicMock()
        storage = SharedDatabaseStorage(mock_db)
        return storage, mock_db

    def test_delegates_to_db(self):
        storage, mock_db = self._make_storage()
        mock_db.get_tracked_show_ids.return_value = ({10, 20, 30}, 5)

        show_ids, revision = storage.get_tracked_show_ids()

        assert show_ids == {10, 20, 30}
        assert revision == 5
        mock_db.get_tracked_show_ids.assert_called_once()

    def test_empty_result_from_db(self):
        storage, mock_db = self._make_storage()
        mock_db.get_tracked_show_ids.return_value = (set(), 3)

        show_ids, revision = storage.get_tracked_show_ids()

        assert show_ids == set()
        assert revision == 3

    def test_propagates_db_exception(self):
        storage, mock_db = self._make_storage()
        mock_db.get_tracked_show_ids.side_effect = Exception("connection lost")

        with pytest.raises(Exception, match="connection lost"):
            storage.get_tracked_show_ids()


class TestRefreshResumeState:
    """Tests for SharedDatabaseStorage._refresh_resume_state()."""

    def _make_storage(self):
        """Create a SharedDatabaseStorage with a mocked database."""
        mock_db = MagicMock()
        storage = SharedDatabaseStorage(mock_db)
        return storage, mock_db

    @patch('resources.lib.data.storage.WINDOW')
    @patch('resources.lib.data.storage.json_query')
    def test_updates_resume_properties_when_episode_has_resume(
        self, mock_json_query, mock_window
    ):
        """Resume and PercentPlayed are set when episode has a resume point."""
        storage, _ = self._make_storage()
        mock_json_query.return_value = {
            'episodedetails': {
                'resume': {'position': 300.0, 'total': 1200.0}
            }
        }

        storage._refresh_resume_state(show_id=42, episode_id=100)

        resume_key = _build_property_key(42, "Resume")
        percent_key = _build_property_key(42, "PercentPlayed")
        mock_window.setProperty.assert_any_call(resume_key, "true")
        mock_window.setProperty.assert_any_call(percent_key, "25%")

    @patch('resources.lib.data.storage.WINDOW')
    @patch('resources.lib.data.storage.json_query')
    def test_sets_no_resume_when_position_is_zero(
        self, mock_json_query, mock_window
    ):
        """Resume is false and PercentPlayed is 0% when no resume data."""
        storage, _ = self._make_storage()
        mock_json_query.return_value = {
            'episodedetails': {
                'resume': {'position': 0, 'total': 0}
            }
        }

        storage._refresh_resume_state(show_id=42, episode_id=100)

        resume_key = _build_property_key(42, "Resume")
        percent_key = _build_property_key(42, "PercentPlayed")
        mock_window.setProperty.assert_any_call(resume_key, "false")
        mock_window.setProperty.assert_any_call(percent_key, "0%")

    @patch('resources.lib.data.storage.WINDOW')
    @patch('resources.lib.data.storage.json_query')
    def test_no_update_when_query_fails(
        self, mock_json_query, mock_window
    ):
        """Window properties are not touched when the Kodi query raises."""
        storage, _ = self._make_storage()
        mock_json_query.side_effect = Exception("JSON-RPC timeout")

        storage._refresh_resume_state(show_id=42, episode_id=100)

        mock_window.setProperty.assert_not_called()

    @patch('resources.lib.data.storage.WINDOW')
    @patch('resources.lib.data.storage.json_query')
    def test_no_update_when_episodedetails_missing(
        self, mock_json_query, mock_window
    ):
        """Window properties are not touched when response lacks episodedetails."""
        storage, _ = self._make_storage()
        mock_json_query.return_value = {}

        storage._refresh_resume_state(show_id=42, episode_id=100)

        mock_window.setProperty.assert_not_called()

    @patch('resources.lib.data.storage.WINDOW')
    @patch('resources.lib.data.storage.json_query')
    def test_sets_no_resume_when_resume_dict_missing(
        self, mock_json_query, mock_window
    ):
        """Resume is false when episodedetails has no resume key."""
        storage, _ = self._make_storage()
        mock_json_query.return_value = {
            'episodedetails': {}
        }

        storage._refresh_resume_state(show_id=42, episode_id=100)

        resume_key = _build_property_key(42, "Resume")
        percent_key = _build_property_key(42, "PercentPlayed")
        mock_window.setProperty.assert_any_call(resume_key, "false")
        mock_window.setProperty.assert_any_call(percent_key, "0%")


class TestWindowPropertyStorageSyncTrackedShows:
    """Tests for WindowPropertyStorage.sync_tracked_shows()."""

    def test_returns_empty_sync_result(self):
        storage = WindowPropertyStorage()

        result = storage.sync_tracked_shows({1, 2, 3})

        assert result.added == set()
        assert result.removed == set()
        assert result.revision == 0

    def test_returns_sync_result_type(self):
        storage = WindowPropertyStorage()

        result = storage.sync_tracked_shows(set())

        assert isinstance(result, SyncResult)


class TestSharedDatabaseStorageSyncTrackedShows:
    """Tests for SharedDatabaseStorage.sync_tracked_shows()."""

    def _make_storage(self):
        """Create a SharedDatabaseStorage with a mocked database."""
        mock_db = MagicMock()
        storage = SharedDatabaseStorage(mock_db)
        return storage, mock_db

    def test_discovers_additions(self):
        """Shows in DB but not local are reported as added."""
        storage, mock_db = self._make_storage()
        mock_db.get_tracked_show_ids.return_value = ({10, 20, 30}, 5)

        result = storage.sync_tracked_shows({10, 20})

        assert result.added == {30}
        assert result.removed == set()
        assert result.revision == 5

    def test_discovers_removals(self):
        """Shows in local but not DB are reported as removed."""
        storage, mock_db = self._make_storage()
        mock_db.get_tracked_show_ids.return_value = ({10}, 7)

        result = storage.sync_tracked_shows({10, 20, 30})

        assert result.added == set()
        assert result.removed == {20, 30}
        assert result.revision == 7

    def test_no_changes(self):
        """No additions or removals when sets match."""
        storage, mock_db = self._make_storage()
        mock_db.get_tracked_show_ids.return_value = ({10, 20, 30}, 3)

        result = storage.sync_tracked_shows({10, 20, 30})

        assert result.added == set()
        assert result.removed == set()
        assert result.revision == 3

    def test_both_additions_and_removals(self):
        """Both additions and removals detected simultaneously."""
        storage, mock_db = self._make_storage()
        mock_db.get_tracked_show_ids.return_value = ({10, 40, 50}, 9)

        result = storage.sync_tracked_shows({10, 20, 30})

        assert result.added == {40, 50}
        assert result.removed == {20, 30}
        assert result.revision == 9

    def test_empty_db_all_removed(self):
        """All local shows reported as removed when DB is empty."""
        storage, mock_db = self._make_storage()
        mock_db.get_tracked_show_ids.return_value = (set(), 2)

        result = storage.sync_tracked_shows({10, 20})

        assert result.added == set()
        assert result.removed == {10, 20}
        assert result.revision == 2

    def test_empty_local_all_added(self):
        """All DB shows reported as added when local is empty."""
        storage, mock_db = self._make_storage()
        mock_db.get_tracked_show_ids.return_value = ({10, 20}, 4)

        result = storage.sync_tracked_shows(set())

        assert result.added == {10, 20}
        assert result.removed == set()
        assert result.revision == 4


class TestGetOndeckBulkBoundedRefresh:
    """get_ondeck_bulk(refresh_display=True) only refreshes changed shows."""

    def _make_storage(self):
        mock_db = MagicMock()
        storage = SharedDatabaseStorage(mock_db)
        return storage, mock_db

    def _row(self, ondeck=100, updated="2026-06-24 10:00:00"):
        return {'ondeck_episode_id': ondeck, 'updated_at': updated,
                'show_title': 'X', 'show_year': 2020, 'ondeck_list': [ondeck],
                'offdeck_list': [], 'watched_count': 1, 'unwatched_count': 5}

    def _window(self, props):
        def _get(key):
            return props.get(key, '')
        win = MagicMock()
        win.getProperty.side_effect = _get
        return win

    @patch('resources.lib.data.storage.WINDOW')
    def test_skips_show_whose_marker_matches(self, mock_window):
        storage, mock_db = self._make_storage()
        mock_db.get_show_tracking_bulk_with_rev.return_value = ({42: self._row()}, 5)
        # SyncedAt already equals updated_at -> nothing to do
        win = self._window({_build_property_key(42, "SyncedAt"): "2026-06-24 10:00:00"})
        mock_window.getProperty.side_effect = win.getProperty.side_effect
        with patch.object(storage, '_fetch_and_set_display_properties') as mdisp, \
             patch.object(storage, '_refresh_resume_state') as mres:
            storage.get_ondeck_bulk([42], refresh_display=True)
        mdisp.assert_not_called()
        mres.assert_not_called()

    @patch('resources.lib.data.storage.WINDOW')
    def test_absent_from_db_show_keeps_props_not_blanked(self, mock_window):
        """A show in show_ids but ABSENT from the shared DB must KEEP its window
        props, not be blanked.

        show_ids always comes from live Kodi queries (fetch_unwatched/watched),
        so an absent row never means "gone from my library" - it means "still
        mine, just removed elsewhere or not yet advertised." Blanking it wiped
        the on-deck of a show the user still owns (the C1 finding). The clear is
        removed; the show keeps its props.
        """
        storage, mock_db = self._make_storage()
        # DB has a row for 42, but NOT for 99 (its row was deleted elsewhere).
        mock_db.get_show_tracking_bulk_with_rev.return_value = ({42: self._row()}, 5)
        props = {
            _build_property_key(42, "SyncedAt"): "2026-06-24 10:00:00",
            _build_property_key(99, "EpisodeID"): "16",
        }
        mock_window.getProperty.side_effect = lambda k: props.get(k, '')
        with patch.object(storage, '_fetch_and_set_display_properties'), \
             patch.object(storage, '_refresh_resume_state'):
            storage.get_ondeck_bulk([42, 99], refresh_display=True)
        cleared = [c.args[0] for c in mock_window.clearProperty.call_args_list]
        assert _build_property_key(99, "EpisodeID") not in cleared, (
            f"absent-from-DB show 99 was blanked (clearProperty calls: {cleared}); "
            "a show still in the local library must keep its on-deck"
        )

    @patch('resources.lib.data.storage.WINDOW')
    def test_first_encounter_seeds_marker_and_refreshes_resume(self, mock_window):
        """First encounter skips the FULL display refresh but must still read
        the resume state.

        This assertion used to read mres.assert_not_called(), which encoded the
        bug: a peer's partial watch changes the bookmark without moving the
        on-deck episode, so a matching id was taken as proof the props were
        current and the resume state was never re-read.
        """
        storage, mock_db = self._make_storage()
        mock_db.get_show_tracking_bulk_with_rev.return_value = ({42: self._row(ondeck=100)}, 5)
        # No SyncedAt yet, but local EpisodeID already matches the DB on-deck
        props = {
            _build_property_key(42, "SyncedAt"): "",
            _build_property_key(42, "EpisodeID"): "100",
        }
        mock_window.getProperty.side_effect = lambda k: props.get(k, '')
        with patch.object(storage, '_fetch_and_set_display_properties') as mdisp, \
             patch.object(storage, '_refresh_resume_state') as mres:
            storage.get_ondeck_bulk([42], refresh_display=True)
        mdisp.assert_not_called()
        mres.assert_called_once_with(42, 100)
        mock_window.setProperty.assert_any_call(
            _build_property_key(42, "SyncedAt"), "2026-06-24 10:00:00"
        )

    @patch('resources.lib.data.storage.WINDOW')
    def test_refreshes_display_when_ondeck_changed(self, mock_window):
        storage, mock_db = self._make_storage()
        mock_db.get_show_tracking_bulk_with_rev.return_value = ({42: self._row(ondeck=200)}, 5)
        props = {
            _build_property_key(42, "SyncedAt"): "2026-06-23 09:00:00",  # stale
            _build_property_key(42, "EpisodeID"): "100",                 # old on-deck
        }
        mock_window.getProperty.side_effect = lambda k: props.get(k, '')
        with patch.object(storage, '_fetch_and_set_display_properties', return_value=True) as mdisp, \
             patch.object(storage, '_refresh_resume_state') as mres:
            storage.get_ondeck_bulk([42], refresh_display=True)
        mdisp.assert_called_once()
        assert mdisp.call_args[0][0] == 42 and mdisp.call_args[0][1] == 200
        mres.assert_not_called()
        mock_window.setProperty.assert_any_call(
            _build_property_key(42, "SyncedAt"), "2026-06-24 10:00:00"
        )

    @patch('resources.lib.data.storage.WINDOW')
    def test_refreshes_resume_when_row_changed_same_episode(self, mock_window):
        storage, mock_db = self._make_storage()
        mock_db.get_show_tracking_bulk_with_rev.return_value = ({42: self._row(ondeck=100)}, 5)
        props = {
            _build_property_key(42, "SyncedAt"): "2026-06-23 09:00:00",  # stale -> row changed
            _build_property_key(42, "EpisodeID"): "100",                 # same on-deck
        }
        mock_window.getProperty.side_effect = lambda k: props.get(k, '')
        with patch.object(storage, '_fetch_and_set_display_properties') as mdisp, \
             patch.object(storage, '_refresh_resume_state', return_value=True) as mres:
            storage.get_ondeck_bulk([42], refresh_display=True)
        mdisp.assert_not_called()
        mres.assert_called_once_with(42, 100)
        mock_window.setProperty.assert_any_call(
            _build_property_key(42, "SyncedAt"), "2026-06-24 10:00:00"
        )

    @patch('resources.lib.data.storage.WINDOW')
    @patch('resources.lib.data.storage.json_query')
    def test_refresh_resume_state_returns_bool(self, mock_json_query, mock_window):
        storage, _ = self._make_storage()
        mock_json_query.return_value = {'episodedetails': {'resume': {'position': 0, 'total': 0}}}
        assert storage._refresh_resume_state(42, 100) is True
        mock_json_query.return_value = {}
        assert storage._refresh_resume_state(42, 100) is False

    @patch('resources.lib.data.storage.WINDOW')
    def test_no_marker_set_when_display_refresh_fails(self, mock_window):
        storage, mock_db = self._make_storage()
        mock_db.get_show_tracking_bulk_with_rev.return_value = ({42: self._row(ondeck=200)}, 5)
        props = {
            _build_property_key(42, "SyncedAt"): "2026-06-23 09:00:00",
            _build_property_key(42, "EpisodeID"): "100",
        }
        mock_window.getProperty.side_effect = lambda k: props.get(k, '')
        synced_key = _build_property_key(42, "SyncedAt")
        with patch.object(storage, '_fetch_and_set_display_properties', return_value=False):
            storage.get_ondeck_bulk([42], refresh_display=True)
        set_calls = [c for c in mock_window.setProperty.call_args_list if c[0][0] == synced_key]
        assert set_calls == [], "SyncedAt must not be written when display refresh fails"


class TestGetStorageCloneFallback:
    """Test get_storage() clone fallback via advertised shared DB config."""

    def setup_method(self):
        """Reset storage singleton before each test."""
        from resources.lib.data.storage import reset_storage
        reset_storage()

    def test_clone_uses_window_property_when_no_advertised_config(self, mocker):
        """Clone without advertised DB config falls back to WindowPropertyStorage."""
        from resources.lib.data import storage as storage_mod
        from resources.lib.data.storage import WindowPropertyStorage, get_storage

        mocker.patch.object(storage_mod, 'get_bool_setting', return_value=False)
        mock_window = mocker.patch.object(storage_mod, 'WINDOW')
        mock_window.getProperty.return_value = ''

        result = get_storage()
        assert isinstance(result, WindowPropertyStorage)

    def test_clone_uses_shared_db_when_advertised(self, mocker):
        """Clone with advertised DB config creates SharedDatabaseStorage."""
        from resources.lib.data import storage as storage_mod
        from resources.lib.data.storage import SharedDatabaseStorage, get_storage

        mocker.patch.object(storage_mod, 'get_bool_setting', return_value=False)

        def fake_get_prop(key):
            from resources.lib.constants import (
                PROP_SHARED_DB_NAME,
                PROP_SHARED_DB_TABLE_PREFIX,
            )
            props = {
                PROP_SHARED_DB_NAME: 'easytv_mastervideo',
                PROP_SHARED_DB_TABLE_PREFIX: '',
            }
            return props.get(key, '')
        mock_window = mocker.patch.object(storage_mod, 'WINDOW')
        mock_window.getProperty.side_effect = fake_get_prop

        mock_db_class = mocker.patch(
            'resources.lib.data.shared_db.SharedDatabase'
        )
        mock_db_instance = mock_db_class.return_value
        mock_db_instance.is_available.return_value = True

        result = get_storage()
        assert isinstance(result, SharedDatabaseStorage)

    def test_clone_refuses_a_prefix_the_service_never_advertises(self, mocker):
        from resources.lib.constants import (
            PROP_SHARED_DB_NAME,
            PROP_SHARED_DB_TABLE_PREFIX,
        )
        from resources.lib.data import storage as storage_mod
        from resources.lib.data.shared_db import SharedDatabase
        from resources.lib.data.storage import WindowPropertyStorage, get_storage

        mocker.patch.object(storage_mod, 'get_bool_setting', return_value=False)
        props = {PROP_SHARED_DB_NAME: 'easytv_mastervideo',
                 PROP_SHARED_DB_TABLE_PREFIX: 'x; DROP TABLE t; --'}
        mock_window = mocker.patch.object(storage_mod, 'WINDOW')
        mock_window.getProperty.side_effect = lambda key: props.get(key, '')
        mocker.patch.object(SharedDatabase, 'is_available', return_value=True)

        assert isinstance(get_storage(), WindowPropertyStorage)

    def test_clone_falls_back_when_advertised_db_unavailable(self, mocker):
        """Clone falls back if advertised DB is unreachable."""
        from resources.lib.data import storage as storage_mod
        from resources.lib.data.storage import WindowPropertyStorage, get_storage

        mocker.patch.object(storage_mod, 'get_bool_setting', return_value=False)

        def fake_get_prop(key):
            from resources.lib.constants import (
                PROP_SHARED_DB_NAME,
                PROP_SHARED_DB_TABLE_PREFIX,
            )
            props = {
                PROP_SHARED_DB_NAME: 'easytv_mastervideo',
                PROP_SHARED_DB_TABLE_PREFIX: '',
            }
            return props.get(key, '')
        mock_window = mocker.patch.object(storage_mod, 'WINDOW')
        mock_window.getProperty.side_effect = fake_get_prop

        mock_db_class = mocker.patch(
            'resources.lib.data.shared_db.SharedDatabase'
        )
        mock_db_instance = mock_db_class.for_advertised.return_value
        mock_db_instance.is_available.return_value = False

        result = get_storage()
        assert isinstance(result, WindowPropertyStorage)

    def test_clone_falls_back_when_pymysql_import_fails(self, mocker):
        """
        Real ImportError path: clone reads valid advertisement but pymysql is missing.
        Verifies fallback to WindowPropertyStorage AND that the advertisement is
        preserved (regression for the 2026-04-07 RCA).
        """
        import sys

        from resources.lib.constants import (
            PROP_SHARED_DB_NAME,
            PROP_SHARED_DB_TABLE_PREFIX,
        )
        from resources.lib.data import shared_db as shared_db_mod
        from resources.lib.data import storage as storage_mod
        from resources.lib.data.shared_db import SharedDatabase
        from resources.lib.data.storage import (
            WindowPropertyStorage,
            get_storage,
            reset_storage,
        )

        # Reset class-level backoff state and storage singleton
        SharedDatabase._last_failure_time = 0
        SharedDatabase._backoff_notified = False
        reset_storage()

        mocker.patch.object(storage_mod, 'get_bool_setting', return_value=False)

        stored_props = {
            PROP_SHARED_DB_NAME: 'easytv_mastervideo',
            PROP_SHARED_DB_TABLE_PREFIX: '',
        }
        cleared_keys = []

        def fake_get(key):
            return stored_props.get(key, '')

        # Patch WINDOW in BOTH modules; storage.py and shared_db.py both hold
        # separate module-level references to xbmcgui.Window(10000).
        for mod in (storage_mod, shared_db_mod):
            mock_window = mocker.patch.object(mod, 'WINDOW')
            mock_window.getProperty.side_effect = fake_get
            mock_window.clearProperty.side_effect = lambda key: cleared_keys.append(key)

        # Force ImportError on `import pymysql` inside SharedDatabase._connect()
        saved = sys.modules.get('pymysql', 'NOT_PRESENT')
        sys.modules['pymysql'] = None
        try:
            result = get_storage()
        finally:
            if saved == 'NOT_PRESENT':
                sys.modules.pop('pymysql', None)
            else:
                sys.modules['pymysql'] = saved
            reset_storage()
            SharedDatabase._last_failure_time = 0
            SharedDatabase._backoff_notified = False

        assert isinstance(result, WindowPropertyStorage), (
            "Clone must fall back to WindowPropertyStorage on pymysql ImportError"
        )
        assert PROP_SHARED_DB_NAME not in cleared_keys, (
            "Clone must not clear PROP_SHARED_DB_NAME; owned by main service"
        )
        assert PROP_SHARED_DB_TABLE_PREFIX not in cleared_keys, (
            "Clone must not clear PROP_SHARED_DB_TABLE_PREFIX; owned by main service"
        )


class TestGetOndeckBulkRefreshLogging:
    """get_ondeck_bulk must report which branch each show took.

    The branch decides whether the Kodi resume query runs at all. Without it
    in the log, a peer showing a stale in-progress percentage is
    indistinguishable from one that refreshed correctly.
    """

    def _make_storage(self):
        mock_db = MagicMock()
        return SharedDatabaseStorage(mock_db), mock_db

    def _row(self, ondeck=100, updated="2026-06-24 10:00:00"):
        return {'ondeck_episode_id': ondeck, 'updated_at': updated,
                'show_title': 'X', 'show_year': 2020, 'ondeck_list': [ondeck],
                'offdeck_list': [], 'watched_count': 1, 'unwatched_count': 5}

    def _events(self, mock_log):
        return [c.kwargs.get('event') for c in mock_log.debug.call_args_list]

    @patch('resources.lib.data.storage.log')
    @patch('resources.lib.data.storage.WINDOW')
    def test_summary_reports_branch_counts(self, mock_window, mock_log):
        storage, mock_db = self._make_storage()
        mock_db.get_show_tracking_bulk_with_rev.return_value = ({42: self._row()}, 5)
        mock_window.getProperty.side_effect = lambda key: {
            _build_property_key(42, "SyncedAt"): "2026-06-24 10:00:00",
        }.get(key, '')

        storage.get_ondeck_bulk([42], refresh_display=True)

        summary = [c for c in mock_log.debug.call_args_list
                   if c.kwargs.get('event') == 'storage.refresh_summary']
        assert summary, "expected a storage.refresh_summary line"
        assert summary[0].kwargs['skipped_synced'] == 1

    @patch('resources.lib.data.storage.log')
    @patch('resources.lib.data.storage.WINDOW')
    def test_skipped_show_does_not_get_a_per_show_line(self, mock_window, mock_log):
        """A 200-show browse where nothing changed must not emit 200 lines."""
        storage, mock_db = self._make_storage()
        rows = {i: self._row() for i in range(50)}
        mock_db.get_show_tracking_bulk_with_rev.return_value = (rows, 5)
        mock_window.getProperty.side_effect = lambda key: "2026-06-24 10:00:00" \
            if key.endswith(".SyncedAt") else ''

        storage.get_ondeck_bulk(list(rows), refresh_display=True)

        per_show = [c for c in mock_log.debug.call_args_list
                    if c.kwargs.get('event') == 'storage.refresh_show']
        assert per_show == []

    @patch('resources.lib.data.storage.log')
    @patch('resources.lib.data.storage.WINDOW')
    def test_resume_refresh_logs_the_show_and_its_markers(
        self, mock_window, mock_log
    ):
        storage, mock_db = self._make_storage()
        mock_db.get_show_tracking_bulk_with_rev.return_value = (
            {42: self._row(updated="2026-06-24 10:00:00")}, 5
        )
        mock_window.getProperty.side_effect = lambda key: {
            _build_property_key(42, "SyncedAt"): "2026-06-23 09:00:00",
            _build_property_key(42, "EpisodeID"): "100",
        }.get(key, '')

        with patch.object(storage, '_refresh_resume_state', return_value=True):
            storage.get_ondeck_bulk([42], refresh_display=True)

        per_show = [c for c in mock_log.debug.call_args_list
                    if c.kwargs.get('event') == 'storage.refresh_show']
        assert len(per_show) == 1
        assert per_show[0].kwargs['branch'] == 'resume_refresh'
        assert per_show[0].kwargs['show_id'] == 42
        assert per_show[0].kwargs['synced'] == "2026-06-23 09:00:00"
        assert per_show[0].kwargs['db_updated'] == "2026-06-24 10:00:00"

    @patch('resources.lib.data.storage.log')
    @patch('resources.lib.data.storage.WINDOW')
    def test_failed_resume_refresh_is_counted_not_silent(
        self, mock_window, mock_log
    ):
        storage, mock_db = self._make_storage()
        mock_db.get_show_tracking_bulk_with_rev.return_value = (
            {42: self._row()}, 5
        )
        mock_window.getProperty.side_effect = lambda key: {
            _build_property_key(42, "SyncedAt"): "2026-06-23 09:00:00",
            _build_property_key(42, "EpisodeID"): "100",
        }.get(key, '')

        with patch.object(storage, '_refresh_resume_state', return_value=False):
            storage.get_ondeck_bulk([42], refresh_display=True)

        summary = [c for c in mock_log.debug.call_args_list
                   if c.kwargs.get('event') == 'storage.refresh_summary']
        assert summary[0].kwargs['refresh_failed'] == 1


class TestRefreshResumeStateFailureLogging:
    """A failed resume refresh leaves a stale percentage on screen.

    Returning False silently made that indistinguishable from success.
    """

    @patch('resources.lib.data.storage.log')
    @patch('resources.lib.data.storage.WINDOW')
    @patch('resources.lib.data.storage.json_query')
    def test_missing_episode_details_is_logged(
        self, mock_json_query, mock_window, mock_log
    ):
        storage = SharedDatabaseStorage(MagicMock())
        mock_json_query.return_value = {}

        assert storage._refresh_resume_state(42, 100) is False

        events = [c.kwargs.get('event') for c in mock_log.warning.call_args_list]
        assert 'storage.resume_refresh_failed' in events

    @patch('resources.lib.data.storage.log')
    @patch('resources.lib.data.storage.WINDOW')
    @patch('resources.lib.data.storage.json_query')
    def test_query_exception_is_logged(
        self, mock_json_query, mock_window, mock_log
    ):
        storage = SharedDatabaseStorage(MagicMock())
        mock_json_query.side_effect = Exception("connection lost")

        assert storage._refresh_resume_state(42, 100) is False

        events = [c.kwargs.get('event') for c in mock_log.warning.call_args_list]
        assert 'storage.resume_refresh_failed' in events


class TestLastRefreshedShowIds:
    """get_ondeck_bulk must report which shows it actually re-read from Kodi.

    The daemon re-derives smart playlist categories after a consume. That is
    only meaningful for shows whose properties actually moved.
    """

    def _make_storage(self):
        mock_db = MagicMock()
        return SharedDatabaseStorage(mock_db), mock_db

    def _row(self, ondeck=100, updated="2026-06-24 10:00:00"):
        return {'ondeck_episode_id': ondeck, 'updated_at': updated,
                'show_title': 'X', 'show_year': 2020, 'ondeck_list': [ondeck],
                'offdeck_list': [], 'watched_count': 1, 'unwatched_count': 5}

    @patch('resources.lib.data.storage.WINDOW')
    def test_empty_when_every_show_was_already_current(self, mock_window):
        storage, mock_db = self._make_storage()
        mock_db.get_show_tracking_bulk_with_rev.return_value = ({42: self._row()}, 5)
        mock_window.getProperty.side_effect = lambda key: "2026-06-24 10:00:00" \
            if key.endswith(".SyncedAt") else ''

        storage.get_ondeck_bulk([42], refresh_display=True)

        assert storage.last_refreshed_show_ids == set()

    @patch('resources.lib.data.storage.WINDOW')
    def test_contains_show_whose_resume_was_re_read(self, mock_window):
        storage, mock_db = self._make_storage()
        mock_db.get_show_tracking_bulk_with_rev.return_value = ({42: self._row()}, 5)
        mock_window.getProperty.side_effect = lambda key: {
            _build_property_key(42, "SyncedAt"): "2026-06-23 09:00:00",
            _build_property_key(42, "EpisodeID"): "100",
        }.get(key, '')

        with patch.object(storage, '_refresh_resume_state', return_value=True):
            storage.get_ondeck_bulk([42], refresh_display=True)

        assert storage.last_refreshed_show_ids == {42}

    @patch('resources.lib.data.storage.WINDOW')
    def test_contains_show_whose_ondeck_advanced_elsewhere(self, mock_window):
        storage, mock_db = self._make_storage()
        mock_db.get_show_tracking_bulk_with_rev.return_value = (
            {42: self._row(ondeck=200)}, 5
        )
        mock_window.getProperty.side_effect = lambda key: {
            _build_property_key(42, "SyncedAt"): "2026-06-23 09:00:00",
            _build_property_key(42, "EpisodeID"): "100",
        }.get(key, '')

        with patch.object(storage, '_fetch_and_set_display_properties',
                          return_value=True):
            storage.get_ondeck_bulk([42], refresh_display=True)

        assert storage.last_refreshed_show_ids == {42}

    @patch('resources.lib.data.storage.WINDOW')
    def test_reset_between_calls(self, mock_window):
        storage, mock_db = self._make_storage()
        mock_db.get_show_tracking_bulk_with_rev.return_value = ({42: self._row()}, 5)
        mock_window.getProperty.side_effect = lambda key: {
            _build_property_key(42, "SyncedAt"): "2026-06-23 09:00:00",
            _build_property_key(42, "EpisodeID"): "100",
        }.get(key, '')
        with patch.object(storage, '_refresh_resume_state', return_value=True):
            storage.get_ondeck_bulk([42], refresh_display=True)
        assert storage.last_refreshed_show_ids == {42}

        mock_window.getProperty.side_effect = lambda key: "2026-06-24 10:00:00" \
            if key.endswith(".SyncedAt") else ''
        storage.get_ondeck_bulk([42], refresh_display=True)

        assert storage.last_refreshed_show_ids == set()


class TestUpdateWindowPropertiesKeepsCountsConsistent:
    """Tests for SharedDatabaseStorage._update_window_properties().

    CountonDeckEps must track len(ondeck_list). The skin renders skipped
    episodes as CountUnwatchedEps - CountonDeckEps, so leaving the count
    behind while rewriting the list renders a negative number.
    """

    def _make_storage(self):
        return SharedDatabaseStorage(MagicMock())

    @patch('resources.lib.data.storage.WINDOW')
    def test_ondeck_count_matches_the_written_list(self, mock_window):
        storage = self._make_storage()

        storage._update_window_properties(387, {
            'ondeck_episode_id': 4153,
            'ondeck_list': [4153, 4154, 4155],
            'offdeck_list': [],
            'watched_count': 0,
            'unwatched_count': 3,
        })

        mock_window.setProperty.assert_any_call(
            _build_property_key(387, "CountonDeckEps"), "3"
        )

    @patch('resources.lib.data.storage.WINDOW')
    def test_empty_ondeck_list_writes_zero(self, mock_window):
        storage = self._make_storage()

        storage._update_window_properties(387, {
            'ondeck_episode_id': 0,
            'ondeck_list': [],
            'offdeck_list': [],
            'watched_count': 6,
            'unwatched_count': 0,
        })

        mock_window.setProperty.assert_any_call(
            _build_property_key(387, "CountonDeckEps"), "0"
        )

    @patch('resources.lib.data.storage.WINDOW')
    def test_window_property_backend_also_keeps_the_count_in_step(
        self, mock_window
    ):
        """The local-only backend writes the same properties and needs the
        same invariant; fixing one twin and not the other just moves the bug."""
        storage = WindowPropertyStorage()

        storage.set_ondeck(387, {
            'ondeck_episode_id': 4153,
            'ondeck_list': [4153, 4154],
            'offdeck_list': [],
            'watched_count': 1,
            'unwatched_count': 2,
        })

        mock_window.setProperty.assert_any_call(
            _build_property_key(387, "CountonDeckEps"), "2"
        )


class TestFirstEncounterRefreshesResume:
    """get_ondeck_bulk's first_encounter branch must not trust local props for
    resume state.

    A peer's partial watch changes a show's resume point without moving its
    on-deck episode, so "db on-deck id == my on-deck id" says nothing about
    whether our Resume/PercentPlayed are current. Skipping the Kodi query there
    left a part-watched premiere with Resume="false", and browse_mode's
    in-progress override then failed to rescue it from the premiere SKIP
    filter: the show vanished from the in-progress list on the second box.
    """

    def _make_storage(self):
        mock_db = MagicMock()
        return SharedDatabaseStorage(mock_db), mock_db

    def _row(self, ondeck=51, updated="2026-09-01 19:11:55"):
        return {'ondeck_episode_id': ondeck, 'updated_at': updated,
                'show_title': 'A Very British Scandal', 'show_year': 2021,
                'ondeck_list': [ondeck, 52, 53], 'offdeck_list': [],
                'watched_count': 0, 'unwatched_count': 3}

    @patch('resources.lib.data.storage.WINDOW')
    def test_first_encounter_refreshes_resume_from_kodi(self, mock_window):
        """No marker yet, and the on-deck id already matches: the branch still
        has to ask Kodi for the resume state."""
        storage, mock_db = self._make_storage()
        mock_db.get_show_tracking_bulk_with_rev.return_value = ({10: self._row()}, 9)
        props = {
            _build_property_key(10, "SyncedAt"): "",      # never synced here
            _build_property_key(10, "EpisodeID"): "51",   # already on this episode
        }
        mock_window.getProperty.side_effect = lambda k: props.get(k, '')

        with patch.object(storage, '_refresh_resume_state') as mres:
            mres.return_value = True
            storage.get_ondeck_bulk([10], refresh_display=True)

        mres.assert_called_once_with(10, 51)

    @patch('resources.lib.data.storage.WINDOW')
    def test_first_encounter_still_seeds_the_marker(self, mock_window):
        """The marker must still be seeded, or every sync repeats the query."""
        storage, mock_db = self._make_storage()
        mock_db.get_show_tracking_bulk_with_rev.return_value = ({10: self._row()}, 9)
        props = {
            _build_property_key(10, "SyncedAt"): "",
            _build_property_key(10, "EpisodeID"): "51",
        }
        mock_window.getProperty.side_effect = lambda k: props.get(k, '')

        with patch.object(storage, '_refresh_resume_state', return_value=True):
            storage.get_ondeck_bulk([10], refresh_display=True)

        mock_window.setProperty.assert_any_call(
            _build_property_key(10, "SyncedAt"), "2026-09-01 19:11:55"
        )

    @patch('resources.lib.data.storage.WINDOW')
    def test_first_encounter_counts_as_refreshed_for_recategorisation(
        self, mock_window
    ):
        """The daemon only re-categorises shows storage reports as refreshed.
        A show whose resume state just changed must be in that set, or its
        smart playlist category never moves to continue_watching."""
        storage, mock_db = self._make_storage()
        mock_db.get_show_tracking_bulk_with_rev.return_value = ({10: self._row()}, 9)
        props = {
            _build_property_key(10, "SyncedAt"): "",
            _build_property_key(10, "EpisodeID"): "51",
        }
        mock_window.getProperty.side_effect = lambda k: props.get(k, '')

        with patch.object(storage, '_refresh_resume_state', return_value=True):
            storage.get_ondeck_bulk([10], refresh_display=True)

        assert 10 in storage.last_refreshed_show_ids


class TestGetCurrentPicks:
    """Each random-order show's current pick, read in one call."""

    def test_window_storage_picks_come_from_local_source(self, mocker):
        from resources.lib.data.storage import WindowPropertyStorage
        local = mocker.patch("resources.lib.data.storage.read_local_picks",
                             return_value={5: 111})
        assert WindowPropertyStorage().get_current_picks([5, 6]) == {5: 111}
        local.assert_called_once_with([5, 6])

    def test_shared_picks_use_batch_preload_without_another_query(self, mocker):
        from resources.lib.data.storage import SharedDatabaseStorage
        mocker.patch.object(SharedDatabaseStorage, "_update_window_properties")
        db = MagicMock()
        db.get_show_tracking_bulk_with_rev.return_value = (
            {5: {"ondeck_episode_id": 111}, 6: {"ondeck_episode_id": None}}, 7)
        db.batch_final_rev = None
        storage = SharedDatabaseStorage(db)
        with storage.batch_write([5, 6]):
            assert storage.get_current_picks([5, 6]) == {5: 111}
        assert db.get_show_tracking_bulk_with_rev.call_count == 1

    def test_shared_picks_outside_a_batch_read_once(self, mocker):
        from resources.lib.data.storage import SharedDatabaseStorage
        db = MagicMock()
        db.get_show_tracking_bulk_with_rev.return_value = (
            {5: {"ondeck_episode_id": 111}, 9: {"ondeck_episode_id": 222}}, 7)
        assert SharedDatabaseStorage(db).get_current_picks([5, 9]) == {5: 111, 9: 222}
        db.get_show_tracking_bulk_with_rev.assert_called_once_with([5, 9])

    def test_shared_picks_read_failure_is_none(self):
        from resources.lib.data.storage import SharedDatabaseStorage
        db = MagicMock()
        db.get_show_tracking_bulk_with_rev.side_effect = OSError("down")
        assert SharedDatabaseStorage(db).get_current_picks([5]) is None

    def test_batch_whose_preload_failed_reads_again(self, mocker):
        # The batch falls back to unbatched writes when its preload fails;
        # the picks must then come from a fresh read, not from nothing.
        from resources.lib.data.storage import SharedDatabaseStorage
        db = MagicMock()
        db.get_show_tracking_bulk_with_rev.side_effect = [
            OSError("down"), ({5: {"ondeck_episode_id": 111}}, 7)]
        storage = SharedDatabaseStorage(db)
        with storage.batch_write([5]):
            assert storage.get_current_picks([5]) == {5: 111}


class TestBatchWriteRecordsRevision:
    """The startup refresh must leave a sync revision even with no writes.

    Without one, the first EasyTV open treats every show as stale and
    re-reads all of them before Browse Mode appears.
    """

    def _storage(self, local_rev: str):
        db = MagicMock()
        db.get_show_tracking_bulk_with_rev.return_value = ({5: {}}, 7)
        db.batch_final_rev = None
        db.batch_peer_wrote = False
        window = MagicMock()
        window.getProperty.side_effect = (
            lambda key: local_rev if key == PROP_SYNC_REV else "")
        return SharedDatabaseStorage(db), db, window

    def test_no_writes_and_no_revision_records_the_read_revision(self):
        storage, _, window = self._storage("")
        with patch("resources.lib.data.storage.WINDOW", window):
            with storage.batch_write([5]):
                pass
        window.setProperty.assert_any_call(PROP_SYNC_REV, "7")

    def test_no_writes_keeps_an_existing_revision(self):
        storage, _, window = self._storage("5")
        with patch("resources.lib.data.storage.WINDOW", window):
            with storage.batch_write([5]):
                pass
        assert not [c for c in window.setProperty.call_args_list
                    if c.args and c.args[0] == PROP_SYNC_REV]

    def test_writes_record_the_final_revision(self):
        storage, db, window = self._storage("5")
        db.batch_final_rev = 8
        with patch("resources.lib.data.storage.WINDOW", window):
            with storage.batch_write([5]):
                pass
        window.setProperty.assert_any_call(PROP_SYNC_REV, "8")

    def test_failed_batch_records_no_revision(self):
        # A failed batch rolls its writes back while the window properties
        # already show them; the first open must still re-read.
        storage, _, window = self._storage("")
        with patch("resources.lib.data.storage.WINDOW", window):
            with pytest.raises(RuntimeError):
                with storage.batch_write([5]):
                    raise RuntimeError("write failed")
        assert not [c for c in window.setProperty.call_args_list
                    if c.args and c.args[0] == PROP_SYNC_REV]


class TestStartupBatchSeedsSyncedAt:
    """A show the startup refresh found unchanged needs no re-read later.

    Window properties do not survive a Kodi restart, so without a SyncedAt
    marker every show is a "first encounter" on the first stale open, and
    each one costs a Kodi resume query (about 18 s for 400 shows).
    """

    ROW = {'ondeck_episode_id': 11, 'ondeck_list': [11, 12], 'offdeck_list': [],
           'watched_count': 1, 'unwatched_count': 2,
           'updated_at': '2026-12-08 08:00:00'}

    def _setup(self):
        props: dict = {}
        window = MagicMock()
        window.getProperty.side_effect = lambda key: props.get(key, "")
        window.setProperty.side_effect = lambda key, value: props.__setitem__(key, value)
        db = MagicMock()
        db.get_show_tracking_bulk_with_rev.return_value = ({5: dict(self.ROW)}, 7)
        db.batch_final_rev = None
        return SharedDatabaseStorage(db), db, window, props

    @staticmethod
    def _payload(**changes):
        data = {k: v for k, v in TestStartupBatchSeedsSyncedAt.ROW.items()
                if k != 'updated_at'}
        data.update(changes)
        return data

    def test_unchanged_row_records_synced_at(self):
        storage, _, window, props = self._setup()
        with patch("resources.lib.data.storage.WINDOW", window):
            with storage.batch_write([5]):
                storage.set_ondeck(5, self._payload())
        assert props.get("EasyTV.5.SyncedAt") == '2026-12-08 08:00:00'

    def test_changed_row_records_no_synced_at(self):
        storage, _, window, props = self._setup()
        with patch("resources.lib.data.storage.WINDOW", window):
            with storage.batch_write([5]):
                storage.set_ondeck(5, self._payload(ondeck_episode_id=12))
        assert "EasyTV.5.SyncedAt" not in props

    def test_stale_open_after_startup_skips_the_kodi_query(self):
        storage, _, window, props = self._setup()
        with patch("resources.lib.data.storage.WINDOW", window), \
                patch("resources.lib.data.storage.json_query") as query:
            with storage.batch_write([5]):
                storage.set_ondeck(5, self._payload())
            storage.get_ondeck_bulk([5], refresh_display=True)
        query.assert_not_called()

    def test_row_rewritten_after_startup_is_read_again(self):
        # Another box rewrote the row after this box's startup refresh: same
        # episode, newer updated_at (a partial watch). The marker no longer
        # matches, so the resume point is read from Kodi again.
        storage, db, window, props = self._setup()
        with patch("resources.lib.data.storage.WINDOW", window), \
                patch("resources.lib.data.storage.json_query") as query:
            with storage.batch_write([5]):
                storage.set_ondeck(5, self._payload())
            db.get_show_tracking_bulk_with_rev.return_value = (
                {5: dict(self.ROW, updated_at='2026-12-08 09:00:00')}, 8)
            storage.get_ondeck_bulk([5], refresh_display=True)
        query.assert_called_once()

    def test_write_outside_a_batch_records_no_marker(self):
        storage, _, window, props = self._setup()
        with patch("resources.lib.data.storage.WINDOW", window):
            storage.set_ondeck(5, self._payload())
        assert "EasyTV.5.SyncedAt" not in props


class TestBatchConflicts:
    """The refresh learns which shows another box wrote during its batch."""

    def test_shared_storage_reports_the_database_conflicts(self):
        db = MagicMock()
        db.get_show_tracking_bulk_with_rev.return_value = ({}, 7)
        db.batch_final_rev = None
        db.batch_conflicts = {5, 9}
        storage = SharedDatabaseStorage(db)
        with patch("resources.lib.data.storage.WINDOW", MagicMock()):
            with storage.batch_write([5, 9]):
                pass
        assert storage.batch_conflicts() == {5, 9}

    def test_local_storage_has_none(self):
        assert WindowPropertyStorage().batch_conflicts() == set()

    def test_failed_preload_reports_no_old_conflicts(self):
        db = MagicMock()
        db.batch_conflicts = {5}
        db.get_show_tracking_bulk_with_rev.side_effect = RuntimeError("down")
        storage = SharedDatabaseStorage(db)
        with patch("resources.lib.data.storage.WINDOW", MagicMock()):
            with storage.batch_write([5]):
                pass
        assert storage.batch_conflicts() == set()


class TestBatchKeepsPeerWritesVisible:
    """A peer write during the batch must still make the next open re-check."""

    def test_peer_write_keeps_the_preload_revision(self):
        db = MagicMock()
        db.get_show_tracking_bulk_with_rev.return_value = ({5: {}}, 7)
        db.batch_final_rev = 10
        db.batch_peer_wrote = True
        window = MagicMock()
        window.getProperty.return_value = ""
        with patch("resources.lib.data.storage.WINDOW", window):
            with SharedDatabaseStorage(db).batch_write([5]):
                pass
        window.setProperty.assert_any_call(PROP_SYNC_REV, "7")
        assert call(PROP_SYNC_REV, "10") not in window.setProperty.call_args_list

    def test_no_peer_write_records_the_final_revision(self):
        db = MagicMock()
        db.get_show_tracking_bulk_with_rev.return_value = ({5: {}}, 7)
        db.batch_final_rev = 10
        db.batch_peer_wrote = False
        window = MagicMock()
        window.getProperty.return_value = ""
        with patch("resources.lib.data.storage.WINDOW", window):
            with SharedDatabaseStorage(db).batch_write([5]):
                pass
        window.setProperty.assert_any_call(PROP_SYNC_REV, "10")


class _SigWindow:
    """Window stub holding a write signature, to see who invalidates it."""

    SIG = "EasyTV.5.WriteSig"

    def __init__(self):
        self.props = {self.SIG: "abc"}

    def getProperty(self, key):
        return self.props.get(key, "")

    def setProperty(self, key, value):
        self.props[key] = value

    def clearProperty(self, key):
        self.props.pop(key, None)


_DATA = {
    "show_title": "Show", "show_year": 2020, "ondeck_episode_id": 101,
    "ondeck_list": [101], "offdeck_list": [], "watched_count": 0,
    "unwatched_count": 1,
}


class TestOtherWritersInvalidateTheWriteSignature:
    """Any write of a show's episode properties outside the episode tracker
    must clear its write signature, or the tracker's next refresh would skip
    the show and leave that other value in place."""

    def test_local_set_ondeck_clears_it(self):
        window = _SigWindow()
        with patch("resources.lib.data.storage.WINDOW", window):
            WindowPropertyStorage().set_ondeck(5, dict(_DATA))
        assert _SigWindow.SIG not in window.props

    def test_local_set_ondeck_without_window_update_writes_nothing(self):
        window = _SigWindow()
        with patch("resources.lib.data.storage.WINDOW", window):
            WindowPropertyStorage().set_ondeck(5, dict(_DATA), update_window=False)
        assert window.props == {_SigWindow.SIG: "abc"}

    def test_shared_window_update_clears_it(self):
        window = _SigWindow()
        with patch("resources.lib.data.storage.WINDOW", window):
            SharedDatabaseStorage(MagicMock())._update_window_properties(5, dict(_DATA))
        assert _SigWindow.SIG not in window.props

    def test_shared_set_ondeck_without_window_update_keeps_it(self):
        window = _SigWindow()
        db = MagicMock()
        db.set_show_tracking.return_value = 7
        with patch("resources.lib.data.storage.WINDOW", window):
            SharedDatabaseStorage(db).set_ondeck(5, dict(_DATA), update_window=False)
        db.set_show_tracking.assert_called_once()
        assert window.props[_SigWindow.SIG] == "abc"
        assert "EasyTV.5.EpisodeID" not in window.props

    def test_resume_refresh_clears_it(self):
        window = _SigWindow()
        details = {"episodedetails": {"resume": {"position": 60, "total": 600}}}
        with patch("resources.lib.data.storage.WINDOW", window), \
                patch("resources.lib.data.storage.json_query", return_value=details):
            assert SharedDatabaseStorage(MagicMock())._refresh_resume_state(5, 101)
        assert _SigWindow.SIG not in window.props

    def test_display_refresh_clears_it(self):
        window = _SigWindow()
        details = {"episodedetails": dict(
            episodeid=101, episode=1, season=1, title="Pilot", showtitle="Show",
            file="/x.mkv", firstaired="", plot="", runtime=0, art={},
            resume={"position": 0, "total": 0})}
        with patch("resources.lib.data.storage.WINDOW", window), \
                patch("resources.lib.data.storage.json_query", return_value=details):
            assert SharedDatabaseStorage(MagicMock())._fetch_and_set_display_properties(
                5, 101, dict(_DATA))
        assert _SigWindow.SIG not in window.props


class TestRefreshPreloadLeavesWindowAlone:
    """A bulk refresh writes every show's properties itself, so its preload
    must not write them first: that doubles the contended writes and clears
    the episode tracker's write signature for every show."""

    def _storage(self):
        db = MagicMock()
        db.get_show_tracking_bulk_with_rev.return_value = ({5: dict(_DATA)}, 3)
        db.batch_final_rev = 3
        db.batch_peer_wrote = False
        return SharedDatabaseStorage(db)

    def test_bulk_read_without_window_update_writes_nothing(self):
        window = _SigWindow()
        with patch("resources.lib.data.storage.WINDOW", window):
            data, rev = self._storage().get_ondeck_bulk([5], update_window=False)
        assert data == {5: _DATA} and rev == 3
        assert set(window.props) == {_SigWindow.SIG}

    def test_bulk_read_updates_the_window_by_default(self):
        window = _SigWindow()
        with patch("resources.lib.data.storage.WINDOW", window):
            self._storage().get_ondeck_bulk([5])
        assert window.props["EasyTV.5.EpisodeID"] == "101"

    def test_batch_write_without_window_update_keeps_the_signature(self):
        window = _SigWindow()
        with patch("resources.lib.data.storage.WINDOW", window):
            with self._storage().batch_write([5], update_window=False):
                pass
        assert window.props[_SigWindow.SIG] == "abc"
        assert "EasyTV.5.EpisodeID" not in window.props


def test_shared_window_update_clears_the_signature_after_its_writes():
    """Cleared before the writes, a tracker write landing in between would set
    a signature over the values written afterwards."""
    ops = []

    class W(_SigWindow):
        def setProperty(self, key, value):
            ops.append(("set", key))
            super().setProperty(key, value)

        def clearProperty(self, key):
            ops.append(("clear", key))
            super().clearProperty(key)

    with patch("resources.lib.data.storage.WINDOW", W()):
        SharedDatabaseStorage(MagicMock())._update_window_properties(5, dict(_DATA))
    assert ops[-1] == ("clear", _SigWindow.SIG)


class TestWindowUpdateWritesOnlyChanges:
    """Refreshing a show's tracking properties from its row writes only the
    values that differ, and keeps the write signature when none do."""

    def _current(self, window):
        for name, value in (("EpisodeID", "101"), ("ondeck_list", "[101]"),
                            ("CountonDeckEps", "1"), ("offdeck_list", "[]"),
                            ("CountWatchedEps", "0"), ("CountUnwatchedEps", "1")):
            window.props[f"EasyTV.5.{name}"] = value

    def test_matching_values_write_nothing_and_keep_the_signature(self):
        window = _SigWindow()
        self._current(window)
        before = dict(window.props)
        writes = []
        window.setProperty = lambda k, v: writes.append(k)
        with patch("resources.lib.data.storage.WINDOW", window):
            SharedDatabaseStorage(MagicMock())._update_window_properties(5, dict(_DATA))
        assert writes == []
        assert window.props == before

    def test_a_changed_value_is_written_and_clears_the_signature(self):
        window = _SigWindow()
        self._current(window)
        with patch("resources.lib.data.storage.WINDOW", window):
            SharedDatabaseStorage(MagicMock())._update_window_properties(
                5, dict(_DATA, watched_count=3))
        assert window.props["EasyTV.5.CountWatchedEps"] == "3"
        assert _SigWindow.SIG not in window.props


def test_window_storage_bulk_read_accepts_update_window():
    window = _SigWindow()
    window.props["EasyTV.5.EpisodeID"] = "101"
    with patch("resources.lib.data.storage.WINDOW", window):
        data, _ = WindowPropertyStorage().get_ondeck_bulk([5], update_window=False)
    assert data[5]["ondeck_episode_id"] == 101
