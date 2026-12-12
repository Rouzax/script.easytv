"""Tests for daemon shared database sync mechanisms."""
from unittest.mock import MagicMock, patch

import pytest

from resources.lib.constants import (
    PROP_FORCE_SYNC,
    PROP_SYNC_PENDING_SHOWS,
    SYNC_CHECK_INTERVAL_TICKS,
)
from resources.lib.data.settings_sync import SYNCED_IDS
from resources.lib.data.storage import SharedDatabaseStorage, SyncResult

# ── Helpers ─────────────────────────────────────────────────────────────

def _make_daemon():
    """Create a minimal ServiceDaemon-like object for testing sync methods.

    We test the methods in isolation rather than constructing a full
    ServiceDaemon (which needs Kodi runtime). This helper builds a
    lightweight stand-in with the attributes the sync methods read/write.
    """
    from resources.lib.service.daemon import ServiceDaemon

    daemon = object.__new__(ServiceDaemon)
    daemon._log = MagicMock()
    daemon._window = MagicMock()
    daemon._player = MagicMock()
    daemon._player._playing_showid = False
    daemon._player.isPlayingVideo.return_value = False
    daemon._sync_enabled = True
    daemon._sync_tick_counter = 0
    daemon._last_sync_rev = 0
    daemon._last_sync_updated_at = None
    daemon._sync_skip_logged = False

    class FakeState:
        shows_with_next_episodes = []
    daemon._state = FakeState()

    daemon._episode_tracker = MagicMock()
    daemon._settings = MagicMock()
    daemon._addon = MagicMock()
    daemon._all_shows_list = []
    daemon._position_check_count = 0
    daemon._initial_limit = 30

    return daemon


# ── _check_shared_db_sync ───────────────────────────────────────────────

class TestCheckSharedDbSync:
    """Tests for the periodic shared DB revision check."""

    @patch('resources.lib.service.daemon.get_storage')
    def test_skips_when_sync_disabled(self, mock_get_storage):
        """Should do nothing when multi-instance sync is off."""
        daemon = _make_daemon()
        daemon._sync_enabled = False
        daemon._sync_tick_counter = SYNC_CHECK_INTERVAL_TICKS

        daemon._check_shared_db_sync()

        mock_get_storage.assert_not_called()

    @patch('resources.lib.service.daemon.get_storage')
    def test_skips_when_playback_active(self, mock_get_storage):
        """Skips while video plays, even after the one-tick start flag cleared."""
        daemon = _make_daemon()
        daemon._sync_tick_counter = SYNC_CHECK_INTERVAL_TICKS
        daemon._player.isPlayingVideo.return_value = True

        daemon._check_shared_db_sync()

        mock_get_storage.assert_not_called()
        daemon._log.debug.assert_any_call(
            "Skipping shared DB sync (playback active)",
            event="sync.daemon_skip_playback",
        )

    @patch('resources.lib.service.daemon.get_storage')
    def test_check_runs_on_first_idle_tick_after_playback(self, mock_get_storage):
        """A check skipped for playback runs as soon as playback stops."""
        daemon = _make_daemon()
        daemon._sync_tick_counter = SYNC_CHECK_INTERVAL_TICKS
        daemon._player.isPlayingVideo.return_value = True
        daemon._check_shared_db_sync()
        mock_get_storage.assert_not_called()

        daemon._player.isPlayingVideo.return_value = False
        daemon._check_shared_db_sync()
        mock_get_storage.assert_called_once()

    @patch('resources.lib.service.daemon.get_storage')
    def test_playback_skip_is_logged_once_per_wait(self, mock_get_storage):
        """The check retries every tick while video plays; one log line is enough."""
        daemon = _make_daemon()
        daemon._sync_tick_counter = SYNC_CHECK_INTERVAL_TICKS
        daemon._player.isPlayingVideo.return_value = True
        for _ in range(5):
            daemon._check_shared_db_sync()
        skips = [c for c in daemon._log.debug.call_args_list
                 if c.kwargs.get("event") == "sync.daemon_skip_playback"]
        assert len(skips) == 1

        # After a check has run, the next wait is logged again.
        daemon._player.isPlayingVideo.return_value = False
        daemon._check_shared_db_sync()
        daemon._sync_tick_counter = SYNC_CHECK_INTERVAL_TICKS
        daemon._player.isPlayingVideo.return_value = True
        daemon._check_shared_db_sync()
        skips = [c for c in daemon._log.debug.call_args_list
                 if c.kwargs.get("event") == "sync.daemon_skip_playback"]
        assert len(skips) == 2

    @patch('resources.lib.service.daemon.get_storage')
    def test_skips_before_interval(self, mock_get_storage):
        """Should increment counter but not check before interval reached."""
        daemon = _make_daemon()
        daemon._sync_tick_counter = 0

        daemon._check_shared_db_sync()

        assert daemon._sync_tick_counter == 1
        mock_get_storage.assert_not_called()

    @patch('resources.lib.service.daemon.get_storage')
    def test_resets_counter_after_check(self, mock_get_storage):
        """Counter should reset to 0 after performing a check."""
        daemon = _make_daemon()
        daemon._sync_tick_counter = SYNC_CHECK_INTERVAL_TICKS
        storage = MagicMock(spec=SharedDatabaseStorage)
        storage.is_available.return_value = True
        storage.db = MagicMock()
        storage.db.get_global_rev.return_value = 0
        mock_get_storage.return_value = storage

        daemon._check_shared_db_sync()

        assert daemon._sync_tick_counter == 0

    @patch('resources.lib.service.daemon.get_storage')
    def test_noop_when_revision_unchanged(self, mock_get_storage):
        """Should log unchanged and skip when revision matches."""
        daemon = _make_daemon()
        daemon._sync_tick_counter = SYNC_CHECK_INTERVAL_TICKS
        daemon._last_sync_rev = 42
        storage = MagicMock(spec=SharedDatabaseStorage)
        storage.is_available.return_value = True
        storage.db = MagicMock()
        storage.db.get_global_rev.return_value = 42
        mock_get_storage.return_value = storage

        daemon._check_shared_db_sync()

        storage.sync_tracked_shows.assert_not_called()
        daemon._log.debug.assert_any_call(
            "Shared DB revision unchanged",
            event="sync.daemon_unchanged",
            rev=42,
        )

    @patch('resources.lib.service.daemon.get_storage')
    def test_discovers_added_shows(self, mock_get_storage):
        """Should call refresh_show_episodes for shows in DB but not in daemon."""
        daemon = _make_daemon()
        daemon._sync_tick_counter = SYNC_CHECK_INTERVAL_TICKS
        daemon._last_sync_rev = 10
        daemon._state.shows_with_next_episodes = [1, 2, 3]

        storage = MagicMock(spec=SharedDatabaseStorage)
        storage.is_available.return_value = True
        storage.db = MagicMock()
        storage.db.get_global_rev.return_value = 11
        storage.sync_tracked_shows.return_value = SyncResult(
            added={4, 5}, removed=set(), revision=11
        )
        # No changes among already-tracked shows.
        storage.db.get_show_ids_updated_since.return_value = (set(), None)
        mock_get_storage.return_value = storage

        with patch.object(daemon, 'refresh_show_episodes') as mock_refresh:
            daemon._check_shared_db_sync()

        mock_refresh.assert_called_once()
        called_ids = set(mock_refresh.call_args[1]['showids'])
        assert called_ids == {4, 5}
        assert mock_refresh.call_args[1]['bulk'] is False
        assert daemon._last_sync_rev == 11

    @patch('resources.lib.service.daemon.query_unwatched_show_ids')
    @patch('resources.lib.service.daemon.get_storage')
    def test_removes_shows_not_in_db(self, mock_get_storage, mock_unwatched):
        """Should remove shows from daemon state when gone from DB
        and fully watched (no unwatched episodes remain)."""
        daemon = _make_daemon()
        daemon._sync_tick_counter = SYNC_CHECK_INTERVAL_TICKS
        daemon._last_sync_rev = 10
        daemon._state.shows_with_next_episodes = [1, 2, 3]
        # Show 3 has no unwatched episodes (gone from Kodi or fully watched).
        mock_unwatched.return_value = {1, 2}

        storage = MagicMock(spec=SharedDatabaseStorage)
        storage.is_available.return_value = True
        storage.db = MagicMock()
        storage.db.get_global_rev.return_value = 11
        storage.sync_tracked_shows.return_value = SyncResult(
            added=set(), removed={3}, revision=11
        )
        storage.db.get_show_ids_updated_since.return_value = (set(), None)
        mock_get_storage.return_value = storage

        with patch.object(daemon, 'refresh_show_episodes'):
            with patch.object(daemon, '_remove_from_shows_with_next_episodes') as mock_remove:
                daemon._check_shared_db_sync()

        mock_remove.assert_called_once_with(3)

    @patch('resources.lib.service.daemon.query_unwatched_show_ids')
    @patch('resources.lib.service.daemon.get_storage')
    def test_keeps_shows_still_in_kodi(self, mock_get_storage, mock_unwatched):
        """Should NOT remove a show from daemon if it still has unwatched
        episodes, even when the peer dropped it from the shared DB."""
        daemon = _make_daemon()
        daemon._sync_tick_counter = SYNC_CHECK_INTERVAL_TICKS
        daemon._last_sync_rev = 10
        daemon._state.shows_with_next_episodes = [1, 2, 3]
        # Show 3 still has unwatched episodes in this library (C1: keep it).
        mock_unwatched.return_value = {1, 2, 3}

        storage = MagicMock(spec=SharedDatabaseStorage)
        storage.is_available.return_value = True
        storage.db = MagicMock()
        storage.db.get_global_rev.return_value = 11
        storage.sync_tracked_shows.return_value = SyncResult(
            added=set(), removed={3}, revision=11
        )
        storage.db.get_show_ids_updated_since.return_value = (set(), None)
        mock_get_storage.return_value = storage

        with patch.object(daemon, 'refresh_show_episodes'):
            with patch.object(daemon, '_remove_from_shows_with_next_episodes') as mock_remove:
                daemon._check_shared_db_sync()

        mock_remove.assert_not_called()

    @patch('resources.lib.service.daemon.query_unwatched_show_ids')
    @patch('resources.lib.service.daemon.get_storage')
    def test_keeps_still_unwatched_drops_fully_watched(
        self, mock_get_storage, mock_unwatched
    ):
        """Sync removal must keep shows with local unwatched episodes (C1)
        and drop only fully-watched ones.

        Scenario: peer removes both show 11 and 12 from shared DB.
        Show 11 still has unwatched episodes here (keep); show 12 is fully
        watched (drop). Only show 12 must be removed from the local list.
        """
        daemon = _make_daemon()
        daemon._sync_tick_counter = SYNC_CHECK_INTERVAL_TICKS
        daemon._last_sync_rev = 10
        daemon._state.shows_with_next_episodes = [11, 12]
        # Show 11 still unwatched in this library; 12 is fully watched.
        mock_unwatched.return_value = {11}

        storage = MagicMock(spec=SharedDatabaseStorage)
        storage.is_available.return_value = True
        storage.db = MagicMock()
        storage.db.get_global_rev.return_value = 11
        storage.sync_tracked_shows.return_value = SyncResult(
            added=set(), removed={11, 12}, revision=11
        )
        storage.db.get_show_ids_updated_since.return_value = (set(), None)
        mock_get_storage.return_value = storage

        with patch.object(daemon, 'refresh_show_episodes'):
            with patch.object(
                daemon, '_remove_from_shows_with_next_episodes'
            ) as mock_remove:
                daemon._check_shared_db_sync()

        # Show 12 (fully watched) must be removed.
        mock_remove.assert_called_once_with(12)
        # Show 11 (still unwatched) must not be removed.
        for call in mock_remove.call_args_list:
            assert call.args[0] != 11

    @patch('resources.lib.service.daemon.get_storage')
    def test_skips_when_storage_unavailable(self, mock_get_storage):
        """Should skip gracefully when shared storage is not available."""
        daemon = _make_daemon()
        daemon._sync_tick_counter = SYNC_CHECK_INTERVAL_TICKS
        storage = MagicMock(spec=SharedDatabaseStorage)
        storage.is_available.return_value = False
        mock_get_storage.return_value = storage

        daemon._check_shared_db_sync()

        storage.db.get_global_rev.assert_not_called()


# ── consume changed (watermark-driven) ─────────────────────────────────

class TestConsumeChangedShows:
    """Periodic sync must apply ANY row changed since last sync for shows
    tracked on both instances, via the updated_at watermark, without writing
    back to the shared DB (no rebroadcast)."""

    @patch('resources.lib.service.daemon.get_storage')
    def test_changed_tracked_show_consumed_without_rebroadcast(self, mock_get_storage):
        """A tracked show whose row changed since the watermark (e.g. a
        resume-only change with the same on-deck episode) is refreshed and
        re-categorised, with no DB write-back."""
        daemon = _make_daemon()
        daemon._sync_tick_counter = SYNC_CHECK_INTERVAL_TICKS
        daemon._last_sync_rev = 631
        daemon._last_sync_updated_at = "2026-06-23 20:00:00"
        daemon._state.shows_with_next_episodes = [439]

        storage = MagicMock(spec=SharedDatabaseStorage)
        storage.is_available.return_value = True
        storage.db = MagicMock()
        storage.db.get_global_rev.return_value = 632
        storage.sync_tracked_shows.return_value = SyncResult(
            added=set(), removed=set(), revision=632
        )
        storage.db.get_show_ids_updated_since.return_value = (
            {439}, "2026-06-23 21:00:00"
        )
        # The refresh genuinely re-read this show from Kodi; only then is
        # re-deriving its smart playlist category meaningful.
        storage.last_refreshed_show_ids = {439}
        mock_get_storage.return_value = storage

        with patch.object(daemon, '_update_smartplaylist') as mock_sp:
            daemon._check_shared_db_sync()

        storage.get_ondeck_bulk.assert_called_once()
        bulk_args, bulk_kwargs = storage.get_ondeck_bulk.call_args
        assert set(bulk_args[0]) == {439}
        assert bulk_kwargs.get('refresh_display') is True
        mock_sp.assert_called_once_with(439, quiet=True)
        storage.set_ondeck.assert_not_called()
        storage.db.set_show_tracking.assert_not_called()
        assert daemon._last_sync_updated_at == "2026-06-23 21:00:00"
        assert daemon._last_sync_rev == 632

    @patch('resources.lib.service.daemon.get_storage')
    def test_no_changed_rows_does_not_consume(self, mock_get_storage):
        """When nothing changed since the watermark, no consume occurs."""
        daemon = _make_daemon()
        daemon._sync_tick_counter = SYNC_CHECK_INTERVAL_TICKS
        daemon._last_sync_rev = 631
        daemon._last_sync_updated_at = "2026-06-23 20:00:00"
        daemon._state.shows_with_next_episodes = [439]

        storage = MagicMock(spec=SharedDatabaseStorage)
        storage.is_available.return_value = True
        storage.db = MagicMock()
        storage.db.get_global_rev.return_value = 632
        storage.sync_tracked_shows.return_value = SyncResult(
            added=set(), removed=set(), revision=632
        )
        storage.db.get_show_ids_updated_since.return_value = (
            set(), "2026-06-23 20:00:00"
        )
        mock_get_storage.return_value = storage

        with patch.object(daemon, '_update_smartplaylist') as mock_sp:
            daemon._check_shared_db_sync()

        storage.get_ondeck_bulk.assert_not_called()
        mock_sp.assert_not_called()
        storage.set_ondeck.assert_not_called()

    @patch('resources.lib.service.daemon.get_storage')
    def test_changed_but_untracked_show_not_consumed(self, mock_get_storage):
        """A changed row not tracked locally is left to the add branch,
        not double-processed by the consume path."""
        daemon = _make_daemon()
        daemon._sync_tick_counter = SYNC_CHECK_INTERVAL_TICKS
        daemon._last_sync_rev = 631
        daemon._last_sync_updated_at = "2026-06-23 20:00:00"
        daemon._state.shows_with_next_episodes = [439]

        storage = MagicMock(spec=SharedDatabaseStorage)
        storage.is_available.return_value = True
        storage.db = MagicMock()
        storage.db.get_global_rev.return_value = 632
        # 439 still tracked; 999 is a new show only present in the changed set
        storage.sync_tracked_shows.return_value = SyncResult(
            added={999}, removed=set(), revision=632
        )
        storage.db.get_show_ids_updated_since.return_value = (
            {999}, "2026-06-23 21:00:00"
        )
        mock_get_storage.return_value = storage

        with patch.object(daemon, 'refresh_show_episodes'):
            with patch.object(daemon, '_update_smartplaylist') as mock_sp:
                daemon._check_shared_db_sync()

        storage.get_ondeck_bulk.assert_not_called()
        mock_sp.assert_not_called()

    @patch('resources.lib.service.daemon.get_storage')
    def test_random_order_show_consumed_not_reshuffled(self, mock_get_storage):
        """A changed random-order show is consumed (adopted verbatim), never
        routed through refresh_show_episodes (which would reshuffle/rebroadcast)."""
        daemon = _make_daemon()
        daemon._sync_tick_counter = SYNC_CHECK_INTERVAL_TICKS
        daemon._last_sync_rev = 631
        daemon._last_sync_updated_at = "2026-06-23 20:00:00"
        daemon._state.shows_with_next_episodes = [439]
        daemon._settings.random_order_shows = {439}

        storage = MagicMock(spec=SharedDatabaseStorage)
        storage.is_available.return_value = True
        storage.db = MagicMock()
        storage.db.get_global_rev.return_value = 632
        storage.sync_tracked_shows.return_value = SyncResult(
            added=set(), removed=set(), revision=632
        )
        storage.db.get_show_ids_updated_since.return_value = (
            {439}, "2026-06-23 21:00:00"
        )
        mock_get_storage.return_value = storage

        with patch.object(daemon, 'refresh_show_episodes') as mock_refresh:
            with patch.object(daemon, '_update_smartplaylist'):
                daemon._check_shared_db_sync()

        for call in mock_refresh.call_args_list:
            assert 439 not in (call.kwargs.get('showids') or [])
        storage.get_ondeck_bulk.assert_called_once()
        storage.set_ondeck.assert_not_called()


# ── force-sync path ─────────────────────────────────────────────────────

class TestForceSync:
    """The on-open trigger forces an immediate sync, bypassing the tick gate."""

    @patch('resources.lib.service.daemon.get_storage')
    def test_force_bypasses_tick_gate(self, mock_get_storage):
        """force=True reaches the DB even when the tick counter is far below
        the interval (a periodic call would have returned early)."""
        daemon = _make_daemon()
        daemon._sync_tick_counter = 0
        daemon._last_sync_rev = 5
        storage = MagicMock(spec=SharedDatabaseStorage)
        storage.is_available.return_value = True
        storage.db = MagicMock()
        storage.db.get_global_rev.return_value = 5  # unchanged: stops at the rev gate
        mock_get_storage.return_value = storage

        daemon._check_shared_db_sync(force=True)

        storage.db.get_global_rev.assert_called_once()

    @patch('resources.lib.service.daemon.get_storage')
    def test_force_resets_tick_counter(self, mock_get_storage):
        """A forced sync reschedules the periodic timer by resetting the counter."""
        daemon = _make_daemon()
        daemon._sync_tick_counter = 1234
        daemon._last_sync_rev = 5
        storage = MagicMock(spec=SharedDatabaseStorage)
        storage.is_available.return_value = True
        storage.db = MagicMock()
        storage.db.get_global_rev.return_value = 5
        mock_get_storage.return_value = storage

        daemon._check_shared_db_sync(force=True)

        assert daemon._sync_tick_counter == 0

    @patch('resources.lib.service.daemon.get_storage')
    def test_force_honors_sync_disabled(self, mock_get_storage):
        """force=True still does nothing when multi-instance sync is off."""
        daemon = _make_daemon()
        daemon._sync_enabled = False

        daemon._check_shared_db_sync(force=True)

        mock_get_storage.assert_not_called()

    @patch('resources.lib.service.daemon.get_storage')
    def test_force_honors_playback_active(self, mock_get_storage):
        """force=True still skips while playback is active."""
        daemon = _make_daemon()
        daemon._player.isPlayingVideo.return_value = True
        storage = MagicMock(spec=SharedDatabaseStorage)
        storage.db = MagicMock()
        mock_get_storage.return_value = storage

        daemon._check_shared_db_sync(force=True)

        storage.db.get_global_rev.assert_not_called()


class TestProcessForceSync:
    """The daemon picks up the UI's force-sync flag each tick."""

    def test_noop_when_flag_unset(self):
        daemon = _make_daemon()
        daemon._window.getProperty.return_value = ''

        with patch.object(daemon, '_check_shared_db_sync') as mock_sync:
            daemon._process_force_sync()

        mock_sync.assert_not_called()
        daemon._window.clearProperty.assert_not_called()

    def test_runs_and_clears_when_flag_set(self):
        daemon = _make_daemon()
        daemon._window.getProperty.return_value = '1'

        with patch.object(daemon, '_check_shared_db_sync') as mock_sync:
            daemon._process_force_sync()

        daemon._window.clearProperty.assert_called_once_with(PROP_FORCE_SYNC)
        mock_sync.assert_called_once_with(force=True)


# ── _process_sync_pending_shows ─────────────────────────────────────────

class TestProcessSyncPendingShows:
    """Tests for the instant clone handoff flag mechanism."""

    def test_noop_when_sync_disabled(self):
        """Should do nothing when multi-instance sync is off."""
        daemon = _make_daemon()
        daemon._sync_enabled = False
        daemon._window.getProperty.return_value = "131,438"

        daemon._process_sync_pending_shows()

        # Should not even read the property when sync is off
        daemon._window.getProperty.assert_not_called()

    def test_noop_when_flag_empty(self):
        """Should return immediately when flag property is empty."""
        daemon = _make_daemon()
        daemon._window.getProperty.return_value = ''

        daemon._process_sync_pending_shows()

        daemon._window.clearProperty.assert_not_called()

    def test_clears_flag_immediately(self):
        """Should clear the flag before processing."""
        daemon = _make_daemon()
        daemon._window.getProperty.return_value = '131,438'

        with patch.object(daemon, 'refresh_show_episodes'):
            daemon._process_sync_pending_shows()

        daemon._window.clearProperty.assert_called_once_with(PROP_SYNC_PENDING_SHOWS)

    def test_processes_new_shows(self):
        """Should call refresh_show_episodes for shows not already tracked."""
        daemon = _make_daemon()
        daemon._state.shows_with_next_episodes = [10, 20]
        daemon._window.getProperty.return_value = '131,438'

        with patch.object(daemon, 'refresh_show_episodes') as mock_refresh:
            daemon._process_sync_pending_shows()

        mock_refresh.assert_called_once()
        called_ids = set(mock_refresh.call_args[1]['showids'])
        assert called_ids == {131, 438}
        assert mock_refresh.call_args[1]['bulk'] is False

    def test_skips_already_tracked_shows(self):
        """Should not process shows already in daemon state."""
        daemon = _make_daemon()
        daemon._state.shows_with_next_episodes = [10, 131]
        daemon._window.getProperty.return_value = '131,438'

        with patch.object(daemon, 'refresh_show_episodes') as mock_refresh:
            daemon._process_sync_pending_shows()

        called_ids = set(mock_refresh.call_args[1]['showids'])
        assert called_ids == {438}

    def test_noop_when_all_already_tracked(self):
        """Should not call refresh when all flagged shows are already tracked."""
        daemon = _make_daemon()
        daemon._state.shows_with_next_episodes = [131, 438]
        daemon._window.getProperty.return_value = '131,438'

        with patch.object(daemon, 'refresh_show_episodes') as mock_refresh:
            daemon._process_sync_pending_shows()

        mock_refresh.assert_not_called()

    def test_handles_malformed_flag(self):
        """Should handle non-numeric entries in the flag gracefully."""
        daemon = _make_daemon()
        daemon._window.getProperty.return_value = '131,bad,438'

        with patch.object(daemon, 'refresh_show_episodes') as mock_refresh:
            daemon._process_sync_pending_shows()

        called_ids = set(mock_refresh.call_args[1]['showids'])
        assert called_ids == {131, 438}


# ── _initialize_storage (watermark seeding) ─────────────────────────────

class TestInitializeStorageWatermark:
    """Startup must seed the change-detection watermark."""

    @patch('resources.lib.service.daemon.get_storage')
    def test_seeds_watermark_from_max_updated_at(self, mock_get_storage):
        daemon = _make_daemon()
        storage = MagicMock(spec=SharedDatabaseStorage)
        storage.db = MagicMock()
        storage.db.is_empty.return_value = False
        storage.db.get_max_updated_at.return_value = "2026-06-23 22:00:00"
        mock_get_storage.return_value = storage

        with patch.object(daemon, '_validate_storage_ids'):
            daemon._initialize_storage()

        assert daemon._last_sync_updated_at == "2026-06-23 22:00:00"


class TestConsumeSkipsNoOpShows:
    """The watermark query is inclusive (>=), so the show sitting exactly on
    the watermark is re-consumed on every sync forever. Re-deriving its smart
    playlist category costs a full playlist extraction each time for nothing.
    """

    def _storage(self, refreshed):
        storage = MagicMock(spec=SharedDatabaseStorage)
        storage.is_available.return_value = True
        storage.db = MagicMock()
        storage.db.get_global_rev.return_value = 632
        storage.sync_tracked_shows.return_value = SyncResult(
            added=set(), removed=set(), revision=632
        )
        storage.db.get_show_ids_updated_since.return_value = (
            {439}, "2026-06-23 21:00:00"
        )
        storage.last_refreshed_show_ids = refreshed
        return storage

    def _daemon(self):
        daemon = _make_daemon()
        daemon._sync_tick_counter = SYNC_CHECK_INTERVAL_TICKS
        daemon._last_sync_rev = 631
        daemon._last_sync_updated_at = "2026-06-23 20:00:00"
        daemon._state.shows_with_next_episodes = [439]
        return daemon

    @patch('resources.lib.service.daemon.get_storage')
    def test_no_smartplaylist_work_when_nothing_was_refreshed(
        self, mock_get_storage
    ):
        daemon = self._daemon()
        mock_get_storage.return_value = self._storage(refreshed=set())

        with patch.object(daemon, '_update_smartplaylist') as mock_sp:
            daemon._check_shared_db_sync()

        mock_sp.assert_not_called()

    @patch('resources.lib.service.daemon.get_storage')
    def test_smartplaylist_updated_for_refreshed_show(self, mock_get_storage):
        daemon = self._daemon()
        mock_get_storage.return_value = self._storage(refreshed={439})

        with patch.object(daemon, '_update_smartplaylist') as mock_sp:
            daemon._check_shared_db_sync()

        mock_sp.assert_called_once_with(439, quiet=True)

    @patch('resources.lib.service.daemon.get_storage')
    def test_only_refreshed_shows_are_re_categorised(self, mock_get_storage):
        daemon = self._daemon()
        daemon._state.shows_with_next_episodes = [439, 500]
        storage = self._storage(refreshed={500})
        storage.db.get_show_ids_updated_since.return_value = (
            {439, 500}, "2026-06-23 21:00:00"
        )
        mock_get_storage.return_value = storage

        with patch.object(daemon, '_update_smartplaylist') as mock_sp:
            daemon._check_shared_db_sync()

        mock_sp.assert_called_once_with(500, quiet=True)


# ── Settings sync wiring ───────────────────────────────────────────────

class TestSettingsSyncWiring:
    """SharedSettings inside the service: startup order, checks, saves."""

    def _daemon(self):
        d = _make_daemon()
        d._shared_settings = MagicMock()
        d._shared_settings.status.return_value = ('ok', 0)
        d._shared_settings.sharing.return_value = ('box-me', ['tracking', 'look'])
        d._shared_settings.sharing_clones.return_value = []
        d._shared_settings.clones_checked = True
        d._shared_settings.checked = '21:04'
        d._shared_settings.check.return_value = []
        d._settings_sync_ticks = 0
        return d

    def test_startup_reconciles_before_library_scan(self, tmp_path):
        from resources.lib.service import daemon as dmod
        d = _make_daemon()
        d._shared_settings = None
        order = []
        component = MagicMock()
        component.status.return_value = ('ok', 0)
        component.sharing.return_value = ('box-me', ['tracking'])
        component.checked = '21:04'
        component.start.side_effect = lambda: order.append('start') or True
        with patch.object(dmod, 'PlaybackMonitor'), patch.object(dmod, 'LibraryMonitor'), \
                patch.object(dmod, 'EpisodeTracker'), \
                patch.object(dmod, 'get_bool_setting', return_value=True), \
                patch.object(dmod.ServiceDaemon, '_create_shared_settings',
                             return_value=component), \
                patch.object(dmod.ServiceDaemon, 'load_initial_settings',
                             side_effect=lambda: order.append('reload')), \
                patch.object(dmod.ServiceDaemon, '_initial_library_scan',
                             side_effect=lambda: order.append('scan')), \
                patch.object(dmod.ServiceDaemon, '_initialize_storage'):
            d.initialize()
        assert order == ['start', 'reload', 'scan']

    def test_sync_off_creates_no_state_file_and_no_component(self, tmp_path):
        from resources.lib.service import daemon as dmod
        d = _make_daemon()
        d._shared_settings = None
        with patch.object(dmod, 'get_bool_setting', return_value=False), \
                patch.object(dmod.ServiceDaemon, '_create_shared_settings') as create:
            d._start_settings_sync()
        create.assert_not_called()
        assert d._shared_settings is None
        d._settings_sync_ticks = 0
        d._check_settings_sync(force=True)  # nothing to run, nothing raised

    def test_random_picks_writable_follows_reconciled(self):
        d = self._daemon()
        d._shared_settings.reconciled = False
        assert d._random_picks_writable() is False
        d._shared_settings.reconciled = True
        assert d._random_picks_writable() is True
        d._shared_settings = None
        assert d._random_picks_writable() is True

    def test_first_receive_clears_unreconciled(self):
        d = self._daemon()
        d._shared_settings.reconciled = False

        def check():
            d._shared_settings.reconciled = True
            return []
        d._shared_settings.check.side_effect = check
        d._check_settings_sync(force=True)
        assert d._random_picks_writable() is True

    def test_settings_check_runs_every_600_ticks_and_on_force(self):
        from resources.lib.constants import SETTINGS_SYNC_INTERVAL_TICKS
        d = self._daemon()
        for _ in range(SETTINGS_SYNC_INTERVAL_TICKS - 1):
            d._check_settings_sync()
        d._shared_settings.check.assert_not_called()
        d._check_settings_sync()
        assert d._shared_settings.check.call_count == 1
        d._check_settings_sync(force=True)
        assert d._shared_settings.check.call_count == 2

    def test_force_sync_also_checks_settings(self):
        d = self._daemon()
        d._window.getProperty.side_effect = lambda k: '1' if k == PROP_FORCE_SYNC else ''
        with patch.object(type(d), '_check_shared_db_sync'):
            d._process_force_sync()
        d._shared_settings.check.assert_called_once()

    @patch('resources.lib.service.daemon.load_settings')
    def test_received_random_order_add_adopts_shared_row(self, mock_load):
        d = self._daemon()
        d._shared_settings.check.return_value = ['random_order_shows']
        new = MagicMock(received_random_changes=[7], include_positioned_specials=False)
        d._settings.include_positioned_specials = False
        mock_load.return_value = new
        with patch.object(type(d), '_adopt_shared_rows') as adopt, \
                patch.object(type(d), '_reshuffle_random_order_shows') as reshuffle:
            d._check_settings_sync(force=True)
        assert mock_load.call_args.kwargs['received_keys'] == {'random_order_shows'}
        adopt.assert_called_once_with([7])
        reshuffle.assert_not_called()

    @patch('resources.lib.service.daemon.get_storage')
    def test_adopt_shared_rows_never_writes_tracking(self, mock_get_storage):
        d = self._daemon()
        storage = MagicMock(spec=SharedDatabaseStorage)
        storage.last_refreshed_show_ids = {7}
        mock_get_storage.return_value = storage
        with patch.object(type(d), '_update_smartplaylist') as playlist:
            d._adopt_shared_rows([7])
        storage.get_ondeck_bulk.assert_called_once_with([7], refresh_display=True)
        storage.set_ondeck.assert_not_called()
        playlist.assert_called_once_with(7, quiet=True)

    @patch('resources.lib.service.daemon.load_settings')
    def test_received_positioned_specials_runs_bulk_refresh_once(self, mock_load):
        d = self._daemon()
        d._all_shows_list = [1, 2]
        d._settings.include_positioned_specials = False
        d._shared_settings.check.return_value = ['include_positioned_specials']
        mock_load.return_value = MagicMock(received_random_changes=[],
                                           include_positioned_specials=True)
        with patch.object(type(d), 'refresh_show_episodes') as refresh:
            d._check_settings_sync(force=True)
        refresh.assert_called_once_with(showids=[1, 2], bulk=True)

    @patch('resources.lib.service.daemon.get_bool_setting', return_value=True)
    @patch('resources.lib.service.daemon.load_settings')
    def test_user_save_calls_on_local_change_after_handlers(self, mock_load, _sync):
        d = self._daemon()
        order = []
        mock_load.side_effect = lambda **kw: order.append(('load', kw.get('received_keys'))) \
            or MagicMock(include_positioned_specials=False, maintainsmartplaylist=False)
        d._settings.include_positioned_specials = False
        d._settings.maintainsmartplaylist = False
        d._shared_settings.on_local_change.side_effect = lambda: order.append('send')
        d._window.getProperty.return_value = ''
        d._on_settings_changed()
        assert order == [('load', None), 'send']

    @pytest.mark.parametrize('key,refreshed', [('random_order_shows', True),
                                               ('selection', True),
                                               ('guided_preset_genres', True),
                                               ('guided_preset_ignore_genres', True),
                                               ('theme', False),
                                               ('include_positioned_specials', False)])
    @patch('resources.lib.service.daemon.load_settings')
    def test_received_list_refreshes_its_count_in_the_settings_screen(
            self, mock_load, key, refreshed):
        from resources.lib.service import daemon as dmod
        d = self._daemon()
        d._settings.include_positioned_specials = False
        mock_load.return_value = MagicMock(received_random_changes=[],
                                           include_positioned_specials=False)
        with patch.object(dmod, 'init_display_settings') as init_display:
            d._apply_received_settings({key})
        assert init_display.called is refreshed

    @patch('resources.lib.service.daemon.get_bool_setting', return_value=True)
    @patch('resources.lib.service.daemon.load_settings')
    def test_values_merged_in_on_send_are_handled_as_received(self, mock_load, _sync):
        d = self._daemon()
        loads = []
        mock_load.side_effect = lambda **kw: loads.append(kw.get('received_keys')) \
            or MagicMock(include_positioned_specials=False, maintainsmartplaylist=False,
                         received_random_changes=[7])
        d._settings.include_positioned_specials = False
        d._settings.maintainsmartplaylist = False
        d._window.getProperty.return_value = ''
        d._shared_settings.on_local_change.return_value = ['random_order_shows']
        with patch.object(type(d), '_adopt_shared_rows') as adopt:
            d._on_settings_changed()
        assert loads == [None, {'random_order_shows'}]
        adopt.assert_called_once_with([7])

    @patch('resources.lib.service.daemon.get_bool_setting', return_value=True)
    @patch('resources.lib.service.daemon.load_settings')
    def test_marker_means_received_not_sent(self, mock_load, _sync):
        d = self._daemon()
        mock_load.return_value = MagicMock(include_positioned_specials=False,
                                           maintainsmartplaylist=False,
                                           received_random_changes=[])
        d._settings.include_positioned_specials = False
        d._settings.maintainsmartplaylist = False
        d._window.getProperty.side_effect = lambda k: (
            '["random_order_shows"]' if k == 'EasyTV.SyncApplying' else '')
        d._on_settings_changed()
        assert mock_load.call_args.kwargs['received_keys'] == {'random_order_shows'}
        d._shared_settings.on_local_change.assert_not_called()

    @patch('resources.lib.service.daemon.reset_storage')
    @patch('resources.lib.service.daemon.get_bool_setting', return_value=True)
    @patch('resources.lib.service.daemon.load_settings')
    def test_sync_turned_on_starts_component_and_joins(self, mock_load, _sync, _reset):
        d = self._daemon()
        d._shared_settings = None
        d._sync_enabled = False
        component = MagicMock()
        component.status.return_value = ('ok', 0)
        component.sharing.return_value = ('box-me', ['tracking'])
        component.checked = '21:04'
        mock_load.return_value = MagicMock(include_positioned_specials=False,
                                           maintainsmartplaylist=False,
                                           received_random_changes=[])
        d._settings.include_positioned_specials = False
        d._settings.maintainsmartplaylist = False
        d._window.getProperty.return_value = ''
        with patch.object(type(d), '_create_shared_settings', return_value=component), \
                patch.object(type(d), '_initialize_storage'), \
                patch('resources.lib.service.daemon.init_display_settings') as init_display:
            d._on_settings_changed()
        # The lists the join adopted are shown as counts in the settings screen.
        init_display.assert_called_once()
        component.start.assert_called_once()
        assert d._shared_settings is component
        assert mock_load.call_args.kwargs['received_keys'] == SYNCED_IDS
        component.on_local_change.assert_not_called()

    def _sync_props(self, d):
        """The sync status the Shared settings window would read."""
        props = {}
        for call in d._window.method_calls:
            if call[0] == 'setProperty' and call.args[0].startswith('EasyTV.Sync.'):
                props[call.args[0][len('EasyTV.Sync.'):]] = call.args[1]
            elif call[0] == 'clearProperty':
                props.pop(call.args[0][len('EasyTV.Sync.'):], None)
        return props

    def test_status_properties_after_check(self):
        d = self._daemon()
        d._shared_settings.checked = '21:04'
        d._check_settings_sync(force=True)
        assert self._sync_props(d) == {'State': 'ok', 'Checked': '21:04', 'Waiting': '0',
                                       'Box': 'box-me', 'Groups': 'tracking,look',
                                       'Clones': '', 'ClonesReady': 'true'}
        d._shared_settings.status.return_value = ('waiting', 2)
        d._shared_settings.checked = '21:05'
        d._check_settings_sync(force=True)
        assert self._sync_props(d) == {'State': 'waiting', 'Checked': '21:05', 'Waiting': '2',
                                       'Box': 'box-me', 'Groups': 'tracking,look',
                                       'Clones': '', 'ClonesReady': 'true'}

    def test_unreachable_status_keeps_the_last_good_check_time(self):
        d = self._daemon()
        d._shared_settings.checked = '21:04'
        d._check_settings_sync(force=True)
        d._shared_settings.status.return_value = ('unreachable', 0)
        d._check_settings_sync(force=True)
        assert self._sync_props(d) == {'State': 'unreachable', 'Checked': '21:04', 'Waiting': '0',
                                       'Box': 'box-me', 'Groups': 'tracking,look',
                                       'Clones': '', 'ClonesReady': 'true'}

    def test_status_properties_cleared_when_sync_stops(self):
        d = self._daemon()
        d._check_settings_sync(force=True)
        component = d._shared_settings
        d._stop_settings_sync()
        assert self._sync_props(d) == {}
        component.stop.assert_called_once()

    @patch('resources.lib.service.daemon.get_bool_setting', return_value=True)
    def test_status_is_known_right_after_the_start(self, _sync):
        d = self._daemon()
        component = d._shared_settings
        with patch.object(type(d), '_create_shared_settings', return_value=component):
            d._start_settings_sync()
        assert self._sync_props(d)['State'] == 'ok'
        d._stop_settings_sync()

    @patch('resources.lib.service.daemon.get_bool_setting', return_value=True)
    @patch('resources.lib.service.daemon.load_settings')
    def test_status_is_updated_after_a_settings_save(self, mock_load, _sync):
        d = self._daemon()
        mock_load.return_value = MagicMock(include_positioned_specials=False,
                                           maintainsmartplaylist=False)
        d._settings.include_positioned_specials = False
        d._settings.maintainsmartplaylist = False
        d._window.getProperty.return_value = ''
        d._shared_settings.status.return_value = ('unreachable', 0)
        d._on_settings_changed()
        assert self._sync_props(d)['State'] == 'unreachable'

    @patch('resources.lib.service.daemon.get_bool_setting', return_value=True)
    @patch('resources.lib.service.daemon.load_settings')
    def test_groups_are_published_after_merged_values_are_handled(self, mock_load, _sync):
        # The window writes the next switch once it sees the groups; handling
        # the merged values writes settings too, and must be done by then.
        d = self._daemon()
        order = []
        mock_load.return_value = MagicMock(include_positioned_specials=False,
                                           maintainsmartplaylist=False)
        d._settings.include_positioned_specials = False
        d._settings.maintainsmartplaylist = False
        d._window.getProperty.return_value = ''
        d._shared_settings.on_local_change.return_value = ['theme']
        with patch.object(type(d), '_apply_received_settings',
                          side_effect=lambda keys: order.append('handled')), \
                patch.object(type(d), '_publish_sync_status',
                             side_effect=lambda: order.append('published')):
            d._on_settings_changed()
        assert order == ['handled', 'published']

    def test_join_notification_names_the_group(self):
        from resources.lib.service import daemon as dmod
        d = self._daemon()
        texts = {32823: 'Look and episode list', 32817: '%s: %d changed'}
        with patch.object(dmod, 'lang', side_effect=texts.get), \
                patch.object(dmod.xbmcgui, 'Dialog') as dialog, \
                patch.object(dmod.os.path, 'join', return_value='icon.png'):
            d._notify_settings_received('look', 3)
        assert dialog.return_value.notification.call_args.args[1] == 'Look and episode list: 3 changed'

    @patch('resources.lib.service.daemon.reset_storage')
    @patch('resources.lib.service.daemon.get_bool_setting', return_value=False)
    @patch('resources.lib.service.daemon.load_settings')
    def test_sync_turned_off_drops_component_and_hook(self, mock_load, _sync, _reset):
        from resources.lib.data import settings_sync
        d = self._daemon()
        d._sync_enabled = True
        settings_sync.set_local_write_hook(lambda *a: None)
        mock_load.return_value = MagicMock(include_positioned_specials=False,
                                           maintainsmartplaylist=False)
        d._settings.include_positioned_specials = False
        d._settings.maintainsmartplaylist = False
        d._window.getProperty.return_value = ''
        d._on_settings_changed()
        assert d._shared_settings is None
        assert settings_sync._local_write_hook is None

    def test_settings_sync_that_cannot_be_created_does_not_stop_the_service(self):
        from resources.lib.service import daemon as dmod
        d = _make_daemon()
        d._shared_settings = None
        with patch.object(dmod, 'get_bool_setting', return_value=True), \
                patch.object(dmod.ServiceDaemon, '_create_shared_settings',
                             side_effect=OSError("read-only profile")):
            d._start_settings_sync()
        assert d._shared_settings is None
        d._log.exception.assert_called_once()


class TestFreshAddonForSettingWrites:
    """Kodi gives each Addon object its own copy of the settings, and a
    write through one saves that whole copy: the service's startup object
    would put back values written since (by settings sync or the user)."""

    @patch('resources.lib.service.daemon.load_settings')
    def test_load_initial_settings_reads_and_writes_through_a_fresh_addon(self, mock_load):
        from resources.lib.service import daemon as dmod
        d = _make_daemon()
        fresh = MagicMock()
        with patch.object(dmod.xbmcaddon, 'Addon', return_value=fresh):
            d.load_initial_settings()
        assert mock_load.call_args.kwargs['addon'] is fresh

    @patch('resources.lib.service.daemon.validate_show_selections')
    def test_scan_cleanup_writes_through_a_fresh_addon(self, mock_validate):
        from resources.lib.service import daemon as dmod
        d = _make_daemon()
        d._monitor = MagicMock()
        d._monitor.consume_scan_update.return_value = True
        d._all_shows_list = [1]
        fresh = MagicMock()
        with patch.object(dmod.xbmcaddon, 'Addon', return_value=fresh), \
                patch.object(type(d), '_retrieve_all_show_ids'), \
                patch.object(type(d), 'refresh_show_episodes'):
            d._process_library_update()
        assert mock_validate.call_args.args[1] is fresh


def test_real_shared_settings_can_be_created(tmp_path):
    """The real factory passes every hook SharedSettings needs."""
    from resources.lib.data.storage import SharedDatabaseStorage
    from resources.lib.service import daemon as dmod
    from resources.lib.service.shared_settings import SharedSettings

    d = _make_daemon()
    d._addon.getAddonInfo.side_effect = lambda k: {
        'profile': str(tmp_path), 'version': '1.12.0'}[k]
    storage = MagicMock(spec=SharedDatabaseStorage)
    storage.db.database_name = 'easytv_db'
    with patch.object(dmod, 'get_storage', return_value=storage), \
            patch('xbmcvfs.translatePath', side_effect=lambda p: p):
        component = d._create_shared_settings()
    assert isinstance(component, SharedSettings)
    with patch.object(dmod, 'clone_availability', return_value='ready') as avail:
        assert component._availability('script.easytv.kids') == 'ready'
    avail.assert_called_once_with('script.easytv.kids', '1.12.0')
    component._heartbeat()


class TestCloneSyncWiring:
    """The service drives clone settings sync (sync step 6a)."""

    CL = 'script.easytv.kids'

    def _daemon(self):
        d = _make_daemon()
        d._shared_settings = MagicMock()
        d._shared_settings.status.return_value = ('ok', 0)
        d._shared_settings.sharing.return_value = ('box-me', ['tracking'])
        d._shared_settings.sharing_clones.return_value = [self.CL]
        d._shared_settings.checked = '21:04'
        d._shared_settings.check.return_value = []
        d._shared_settings.check_clone_edits.return_value = False
        d._shared_settings.take_applied_clones.return_value = {}
        d._settings_sync_ticks = 0
        return d

    def test_clone_edits_are_checked_every_five_seconds(self):
        from resources.lib.constants import CLONE_WATCH_INTERVAL_TICKS
        assert CLONE_WATCH_INTERVAL_TICKS == 50
        d = self._daemon()
        for _ in range(CLONE_WATCH_INTERVAL_TICKS - 1):
            d._check_clone_edits()
        d._shared_settings.check_clone_edits.assert_not_called()
        d._check_clone_edits()
        d._shared_settings.check_clone_edits.assert_called_once()

    def test_clone_watch_does_nothing_without_sync(self):
        d = self._daemon()
        d._shared_settings = None
        for _ in range(100):
            d._check_clone_edits()
        d._check_clone_sync()

    def test_clone_watch_runs_as_its_own_tick_step(self):
        from resources.lib.service import daemon as dmod
        source = open(dmod.__file__, encoding='utf-8').read()
        assert '_run_step("clone_edits", self._check_clone_edits)' in source
        assert '_run_step("clone_sync", self._check_clone_sync)' in source
        assert source.index('"shared_db_sync"') < source.index('"clone_sync"')

    def test_applied_clone_lists_refresh_that_clones_mirrors(self):
        from resources.lib.service import daemon as dmod
        d = self._daemon()
        d._shared_settings.check_clone_edits.return_value = True
        d._shared_settings.take_applied_clones.return_value = {self.CL: ['selection']}
        d._clone_watch_ticks = 49
        clone_addon = MagicMock()
        with patch.object(dmod, 'init_display_settings') as init_display, \
                patch.object(dmod.xbmcaddon, 'Addon', return_value=clone_addon) as addon:
            d._check_clone_edits()
        addon.assert_called_once_with(self.CL)
        init_display.assert_called_once_with(clone_addon, clone=True)

    def test_applied_clone_keys_do_not_reload_the_service_settings(self):
        from resources.lib.service import daemon as dmod
        d = self._daemon()
        d._shared_settings.take_applied_clones.return_value = {self.CL: ['theme']}
        d._clone_sync_due = True
        with patch.object(dmod, 'init_display_settings'), \
                patch.object(type(d), '_reload_settings') as reload, \
                patch.object(type(d), 'refresh_show_episodes') as refresh:
            d._check_clone_sync()
        reload.assert_not_called()
        refresh.assert_not_called()
        d._shared_settings.check_clones.assert_called_once()

    def test_joined_clones_are_published_and_cleared(self):
        from resources.lib.constants import PROP_SYNC_CLONES
        d = self._daemon()
        d._publish_sync_status()
        d._window.setProperty.assert_any_call(PROP_SYNC_CLONES, self.CL)
        d._stop_settings_sync()
        d._window.clearProperty.assert_any_call(PROP_SYNC_CLONES)

    def test_clones_ready_is_published_and_cleared(self):
        from resources.lib.constants import PROP_SYNC_CLONES_READY
        d = self._daemon()
        d._shared_settings.clones_checked = False
        d._publish_sync_status()
        d._window.setProperty.assert_any_call(PROP_SYNC_CLONES_READY, '')
        d._shared_settings.clones_checked = True
        d._publish_sync_status()
        d._window.setProperty.assert_any_call(PROP_SYNC_CLONES_READY, 'true')
        d._stop_settings_sync()
        d._window.clearProperty.assert_any_call(PROP_SYNC_CLONES_READY)

    def test_clone_join_notification_names_the_clone(self):
        from resources.lib.service import daemon as dmod
        d = self._daemon()
        clone = MagicMock()
        clone.getAddonInfo.side_effect = lambda k: {'name': '[B]Kids', 'path': '/p'}[k]
        dialog = MagicMock()
        with patch.object(dmod.xbmcaddon, 'Addon', return_value=clone), \
                patch.object(dmod.xbmcgui, 'Dialog', return_value=dialog), \
                patch.object(dmod, 'lang', side_effect=lambda i: '%s: %d' if i == 32817 else '?'):
            d._notify_settings_received(self.CL, 3)
        assert dialog.notification.call_args.args[1] == 'BKids: 3'

    def test_group_notification_is_unchanged(self):
        from resources.lib.service import daemon as dmod
        d = self._daemon()
        dialog = MagicMock()
        with patch.object(dmod.xbmcgui, 'Dialog', return_value=dialog), \
                patch.object(dmod, 'lang', side_effect=lambda i: '%s: %d' if i == 32817 else 'Look'):
            d._notify_settings_received('look', 2)
        assert dialog.notification.call_args.args[1] == 'Look: 2'

    def test_clones_run_after_the_tracking_sync_on_open(self):
        d = self._daemon()
        order = []
        d._window.getProperty.side_effect = lambda k: '1' if k == PROP_FORCE_SYNC else ''
        d._shared_settings.check.side_effect = lambda: order.append('main') or []
        d._shared_settings.check_clones.side_effect = lambda: order.append('clones')
        with patch.object(type(d), '_check_shared_db_sync',
                          side_effect=lambda force=False: order.append('tracking')):
            d._process_force_sync()
        assert order == ['main', 'tracking', 'clones']

    def test_regular_check_runs_clones_once_after_the_main_addon(self):
        d = self._daemon()
        d._check_clone_sync()
        d._shared_settings.check_clones.assert_not_called()
        d._check_settings_sync(force=True)
        d._check_clone_sync()
        d._check_clone_sync()
        d._shared_settings.check_clones.assert_called_once()

    @patch('resources.lib.service.daemon.load_settings')
    def test_failed_clone_refresh_does_not_drop_the_main_addons_changes(self, mock_load):
        from resources.lib.service import daemon as dmod
        d = self._daemon()
        d._settings.include_positioned_specials = False
        mock_load.return_value = MagicMock(received_random_changes=[7],
                                           include_positioned_specials=False)
        d._shared_settings.check.return_value = ['random_order_shows']
        d._shared_settings.take_applied_clones.return_value = {
            self.CL: ['selection'], 'script.easytv.news': ['selection']}
        calls = []

        def init_display(addon, clone=False):
            calls.append(clone)
            if clone and len(calls) == 2:
                raise RuntimeError('clone gone')
        with patch.object(dmod, 'init_display_settings', side_effect=init_display), \
                patch.object(type(d), '_adopt_shared_rows') as adopt:
            d._check_settings_sync(force=True)
            d._check_clone_sync()
        adopt.assert_called_once_with([7])
        assert calls == [False, True, True]

    @patch('resources.lib.service.daemon.get_bool_setting', return_value=True)
    @patch('resources.lib.service.daemon.load_settings')
    def test_switch_in_the_window_is_published_at_once(self, mock_load, _sync):
        from resources.lib.constants import PROP_SYNC_CLONES
        from resources.lib.service import daemon as dmod
        d = self._daemon()
        mock_load.return_value = MagicMock(include_positioned_specials=False,
                                           maintainsmartplaylist=False)
        d._settings.include_positioned_specials = False
        d._settings.maintainsmartplaylist = False
        d._window.getProperty.return_value = ''
        d._shared_settings.on_local_change.return_value = []
        d._shared_settings.take_applied_clones.return_value = {self.CL: []}
        with patch.object(dmod, 'init_display_settings') as init_display:
            d._on_settings_changed()
        d._window.setProperty.assert_any_call(PROP_SYNC_CLONES, self.CL)
        assert init_display.call_args.kwargs == {'clone': True}

    def test_display_refresh_skips_ids_a_clone_lacks(self):
        from resources.lib.service import settings as smod
        for clone in (False, True):
            addon = MagicMock()
            addon.getSetting.return_value = ''
            with patch.object(smod, 'lang', return_value='x'):
                smod.init_display_settings(addon, clone=clone)
            written = {c.args[0] for c in addon.setSetting.call_args_list}
            assert ('smartplaylist_filter_display' in written) is not clone
            assert 'playlist_file_display' in written


def test_clone_notification_that_fails_does_not_raise():
    from resources.lib.service import daemon as dmod
    d = _make_daemon()
    with patch.object(dmod.xbmcaddon, 'Addon', side_effect=RuntimeError('disabled')), \
            patch.object(dmod.xbmcgui, 'Dialog') as dialog:
        d._notify_settings_received('script.easytv.kids', 3)
    dialog.assert_not_called()
