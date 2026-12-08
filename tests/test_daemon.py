"""Tests for ServiceDaemon producer drop-and-delete logic in refresh_show_episodes."""
from typing import List
from unittest.mock import MagicMock

import pytest

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def make_daemon():
    """Build a minimal ServiceDaemon for testing refresh_show_episodes.

    Constructs the daemon via object.__new__ so no Kodi runtime is required.
    Only the attributes touched by refresh_show_episodes are populated.

    Args:
        tracked: Initial value for _state.shows_with_next_episodes.
        random_order: Value for _settings.random_order_shows.
    """
    from resources.lib.service.daemon import ServiceDaemon

    def _make(tracked: List[int], random_order: List[int]) -> ServiceDaemon:
        daemon = object.__new__(ServiceDaemon)
        daemon._log = MagicMock()
        daemon._window = MagicMock()
        daemon._episode_tracker = MagicMock()

        settings = MagicMock()
        settings.random_order_shows = random_order
        # Disable playlist exports so start_playlist_batch is never called.
        settings.playlist_export_episodes = False
        settings.playlist_export_tvshows = False
        settings.include_positioned_specials = False
        settings.smartplaylist_filter_enabled = False
        daemon._settings = settings

        class _State:
            shows_with_next_episodes: List[int]

        state = _State()
        state.shows_with_next_episodes = list(tracked)
        daemon._state = state

        return daemon

    return _make


# ---------------------------------------------------------------------------
# TestProducerDropAndDelete
# ---------------------------------------------------------------------------

class TestProducerDropAndDelete:
    """refresh_show_episodes removes and deletes fully-watched shows."""

    def test_bulk_drops_and_deletes_fully_watched(self, mocker, make_daemon):
        """Bulk mode: show 11 is fully watched; must be removed locally and deleted in DB."""
        d = make_daemon(tracked=[11, 12], random_order=[])
        # json_query returns only show 12 as playcount=0 (show 11 is fully watched).
        # The response has no 'episodes' key so episodes_by_show stays empty,
        # which causes the inner loop to skip episode processing (eps=[]).
        mocker.patch(
            "resources.lib.service.daemon.json_query",
            return_value={"tvshows": [{"tvshowid": 12, "year": 0}]},
        )
        mocker.patch(
            "resources.lib.service.daemon.query_unwatched_show_ids",
            return_value={12},
        )
        storage = mocker.MagicMock()
        mocker.patch("resources.lib.service.daemon.get_storage", return_value=storage)
        mocker.patch("resources.lib.service.daemon.is_shared_storage", return_value=True)
        remove = mocker.patch.object(d, "_remove_from_shows_with_next_episodes")

        d.refresh_show_episodes(showids=[12], bulk=True)

        remove.assert_any_call(11)
        storage.db.delete_show_tracking.assert_called_once()
        assert set(storage.db.delete_show_tracking.call_args.args[0]) == {11}
        # Self-sync suppression: the local rev is advanced after the delete.
        storage.mark_refreshed.assert_called_once()

    def test_eject_offdeck_show_row_not_deleted(self, mocker, make_daemon):
        """A show with offdeck-only unwatched episodes stays in the unwatched set.

        Such a show is playcount=0 so it appears in query_unwatched_show_ids,
        and must NOT be deleted from the shared DB by the bulk producer.
        """
        d = make_daemon(tracked=[11], random_order=[])
        mocker.patch(
            "resources.lib.service.daemon.json_query",
            return_value={"tvshows": [{"tvshowid": 11, "year": 0}]},
        )
        mocker.patch(
            "resources.lib.service.daemon.query_unwatched_show_ids",
            return_value={11},
        )
        storage = mocker.MagicMock()
        mocker.patch("resources.lib.service.daemon.get_storage", return_value=storage)
        mocker.patch("resources.lib.service.daemon.is_shared_storage", return_value=True)

        d.refresh_show_episodes(showids=[11], bulk=True)

        storage.db.delete_show_tracking.assert_not_called()

    def test_sync_off_no_db_delete_no_crash(self, mocker, make_daemon):
        """Local (non-shared) storage: local removal still happens, no DB delete called."""
        d = make_daemon(tracked=[11, 12], random_order=[])
        mocker.patch(
            "resources.lib.service.daemon.json_query",
            return_value={"tvshows": [{"tvshowid": 12, "year": 0}]},
        )
        mocker.patch(
            "resources.lib.service.daemon.query_unwatched_show_ids",
            return_value={12},
        )
        # Plain MagicMock (no spec): simulates any storage backend that lacks .db.
        # The guard `if to_delete and is_shared_storage():` prevents the .db access.
        storage = mocker.MagicMock()
        mocker.patch("resources.lib.service.daemon.get_storage", return_value=storage)
        mocker.patch("resources.lib.service.daemon.is_shared_storage", return_value=False)
        remove = mocker.patch.object(d, "_remove_from_shows_with_next_episodes")

        d.refresh_show_episodes(showids=[12], bulk=True)  # must not raise

        remove.assert_any_call(11)
        storage.db.delete_show_tracking.assert_not_called()


# ---------------------------------------------------------------------------
# TestRandomOrderKeepsPick
# ---------------------------------------------------------------------------

SHOW = 5


def _eps(ids, watched=()):
    """Episodes 1..n of one show; ids in ``watched`` have been played."""
    return [
        {
            "episodeid": ep_id, "tvshowid": SHOW, "season": 1, "episode": n,
            "playcount": 1 if ep_id in watched else 0,
            "file": f"/tv/show/s01e{n:02d}.mkv", "showtitle": "Show",
        }
        for n, ep_id in enumerate(ids, start=1)
    ]


def _empty_caches():
    from resources.lib.data.cache_store import AnalysisCaches
    empty = {"version": 1, "shows": {}}
    return AnalysisCaches(empty, empty, empty, empty, False)


class TestRandomOrderKeepsPick:
    """A random-order show keeps its pick until that episode is watched."""

    def _run(self, mocker, make_daemon, episodes, picks, bulk, random_order=(SHOW,),
             local_picks=None):
        d = make_daemon(tracked=[SHOW], random_order=list(random_order))

        def fake_query(query, *_args):
            if query.get("method") == "VideoLibrary.GetTVShows":
                return {"tvshows": [{"tvshowid": SHOW, "year": 0}]}
            return {"episodes": episodes}

        mocker.patch("resources.lib.service.daemon.json_query", side_effect=fake_query)
        mocker.patch("resources.lib.service.daemon.query_unwatched_show_ids",
                     return_value={SHOW})
        mocker.patch("resources.lib.service.daemon.is_shared_storage", return_value=False)
        # Post-loop cache work of the bulk path is not under test here.
        mocker.patch("resources.lib.service.daemon.load_analysis_caches",
                     return_value=_empty_caches())
        for name in ("get_shows_needing_calculation", "get_shows_needing_streamdetails"):
            mocker.patch(f"resources.lib.service.daemon.{name}", return_value=set())
        local = mocker.patch("resources.lib.service.daemon.read_local_picks",
                             return_value=local_picks or {})
        # A re-pick is deterministic and never lands on the kept episode first.
        mocker.patch("resources.lib.service.daemon.random.shuffle",
                     side_effect=lambda deck: deck.reverse())
        storage = mocker.MagicMock()
        storage.get_current_picks.return_value = picks
        mocker.patch("resources.lib.service.daemon.get_storage", return_value=storage)

        d.refresh_show_episodes(showids=[SHOW], bulk=bulk)
        call = d._episode_tracker.cache_next_episode.call_args
        return d, storage, local, call

    @pytest.mark.parametrize("bulk", [True, False])
    def test_keeps_current_pick_while_unwatched(self, mocker, make_daemon, bulk):
        _, _, _, call = self._run(mocker, make_daemon, _eps([101, 102, 103, 104]),
                                  picks={SHOW: 102}, bulk=bulk)
        assert call.args[0] == 102
        assert call.kwargs.get("write_through", True) is True

    def test_new_pick_when_kept_episode_was_watched(self, mocker, make_daemon):
        _, _, _, call = self._run(mocker, make_daemon,
                                  _eps([101, 102, 103, 104], watched={102}),
                                  picks={SHOW: 102}, bulk=False)
        assert call.args[0] != 102

    def test_new_pick_when_there_is_no_current_pick(self, mocker, make_daemon):
        _, _, _, call = self._run(mocker, make_daemon, _eps([101, 102, 103, 104]),
                                  picks={}, bulk=False)
        assert call.args[0] == 104  # first of the (reversed) shuffled deck

    def test_read_failure_keeps_local_pick_and_skips_write_through(self, mocker, make_daemon):
        _, _, local, call = self._run(mocker, make_daemon, _eps([101, 102, 103, 104]),
                                      picks=None, bulk=False, local_picks={SHOW: 103})
        local.assert_called_once_with([SHOW])
        assert call.args[0] == 103
        assert call.kwargs["write_through"] is False

    @pytest.mark.parametrize("bulk", [True, False])
    def test_unreconciled_start_writes_no_random_pick(self, mocker, make_daemon, bulk):
        # Settings sync could not reach the database at start, so this box's
        # random-order list may be out of date: its picks stay local.
        d = make_daemon(tracked=[SHOW], random_order=[SHOW])
        d._shared_settings = MagicMock(reconciled=False)
        _, _, _, call = self._run(mocker, lambda **kw: d, _eps([101, 102, 103, 104]),
                                  picks={SHOW: 102}, bulk=bulk)
        assert call.args[0] == 102
        assert call.kwargs["write_through"] is False

    def test_unreconciled_start_still_writes_sequential_shows(self, mocker, make_daemon):
        d = make_daemon(tracked=[SHOW], random_order=[])
        d._shared_settings = MagicMock(reconciled=False)
        _, _, _, call = self._run(mocker, lambda **kw: d, _eps([101, 102, 103]),
                                  picks={}, bulk=False, random_order=())
        assert call.kwargs.get("write_through", True) is True

    def test_sequential_shows_do_not_read_picks(self, mocker, make_daemon):
        _, storage, _, call = self._run(mocker, make_daemon, _eps([101, 102, 103]),
                                        picks={SHOW: 102}, bulk=False, random_order=())
        storage.get_current_picks.assert_not_called()
        assert call.args[0] == 101


# ---------------------------------------------------------------------------
# TestBulkReadOrder
# ---------------------------------------------------------------------------

class TestBulkReadOrder:
    """The bulk refresh reads the shared rows before Kodi's episodes.

    Rows this refresh finds unchanged are marked current (SyncedAt). A peer
    writes its row only after reading its new resume point from Kodi, so a
    row read first can only describe Kodi state this box reads afterwards;
    read the other way round, a peer's partial watch landing between the two
    reads would be marked current with this box's older resume point.
    """

    def test_shared_rows_are_read_before_kodi_episodes(self, mocker, make_daemon):
        d = make_daemon(tracked=[SHOW], random_order=[])
        order: List[str] = []

        def fake_query(query, *_args):
            if query.get("method") == "VideoLibrary.GetTVShows":
                return {"tvshows": [{"tvshowid": SHOW, "year": 0}]}
            order.append("kodi_episodes")
            return {"episodes": _eps([101, 102])}

        class _Batch:
            def __enter__(self):
                order.append("shared_rows")

            def __exit__(self, *_exc):
                return False

        mocker.patch("resources.lib.service.daemon.json_query", side_effect=fake_query)
        mocker.patch("resources.lib.service.daemon.query_unwatched_show_ids",
                     return_value={SHOW})
        mocker.patch("resources.lib.service.daemon.is_shared_storage", return_value=True)
        mocker.patch("resources.lib.service.daemon.load_analysis_caches",
                     return_value=_empty_caches())
        for name in ("get_shows_needing_calculation", "get_shows_needing_streamdetails"):
            mocker.patch(f"resources.lib.service.daemon.{name}", return_value=set())
        storage = mocker.MagicMock()
        storage.batch_write.return_value = _Batch()
        mocker.patch("resources.lib.service.daemon.get_storage", return_value=storage)

        d.refresh_show_episodes(showids=[SHOW], bulk=True)

        assert order[:2] == ["shared_rows", "kodi_episodes"]


class TestBulkConflictsAreRederived:
    """A show another box wrote during the bulk batch is read again afterwards."""

    def test_conflicting_shows_get_a_single_show_refresh(self, mocker, make_daemon):
        d = make_daemon(tracked=[SHOW], random_order=[])

        def fake_query(query, *_args):
            if query.get("method") == "VideoLibrary.GetTVShows":
                return {"tvshows": [{"tvshowid": SHOW, "year": 0}]}
            return {"episodes": _eps([101, 102])}

        mocker.patch("resources.lib.service.daemon.json_query", side_effect=fake_query)
        mocker.patch("resources.lib.service.daemon.query_unwatched_show_ids",
                     return_value={SHOW})
        mocker.patch("resources.lib.service.daemon.is_shared_storage", return_value=True)
        mocker.patch("resources.lib.service.daemon.load_analysis_caches",
                     return_value=_empty_caches())
        for name in ("get_shows_needing_calculation", "get_shows_needing_streamdetails"):
            mocker.patch(f"resources.lib.service.daemon.{name}", return_value=set())
        storage = mocker.MagicMock()
        storage.batch_conflicts.return_value = {SHOW}
        mocker.patch("resources.lib.service.daemon.get_storage", return_value=storage)
        original = d.refresh_show_episodes
        calls = []

        def spy(showids=None, bulk=False):
            calls.append((showids, bulk))
            if bulk:
                return original(showids=showids, bulk=bulk)
            return None

        mocker.patch.object(d, "refresh_show_episodes", side_effect=spy)

        d.refresh_show_episodes(showids=[SHOW], bulk=True)

        assert calls == [([SHOW], True), ([SHOW], False)]

    def test_single_show_refresh_does_not_reread_conflicts(self, mocker, make_daemon):
        d = make_daemon(tracked=[SHOW], random_order=[])
        mocker.patch("resources.lib.service.daemon.json_query",
                     return_value={"tvshows": [{"tvshowid": SHOW, "year": 0}],
                                   "episodes": _eps([101, 102])})
        mocker.patch("resources.lib.service.daemon.is_shared_storage", return_value=True)
        storage = mocker.MagicMock()
        storage.batch_conflicts.return_value = {SHOW}
        mocker.patch("resources.lib.service.daemon.get_storage", return_value=storage)
        original = d.refresh_show_episodes
        calls = []

        def spy(showids=None, bulk=False):
            calls.append((showids, bulk))
            if len(calls) > 3:
                raise AssertionError("refresh keeps re-reading itself")
            return original(showids=showids, bulk=bulk)

        mocker.patch.object(d, "refresh_show_episodes", side_effect=spy)

        d.refresh_show_episodes(showids=[SHOW], bulk=False)

        assert calls == [([SHOW], False)]


class TestBulkRefreshCaches:
    """The bulk refresh loads and saves the analysis caches through the store."""

    def _run(self, mocker, make_daemon, shared=False, caches=None, export=False):
        d = make_daemon(tracked=[SHOW], random_order=[])
        d._settings.playlist_export_episodes = export

        def fake_query(query, *_args):
            if query.get("method") == "VideoLibrary.GetTVShows":
                return {"tvshows": [{"tvshowid": SHOW, "year": 0}]}
            return {"episodes": _eps([101, 102])}

        mocker.patch("resources.lib.service.daemon.json_query", side_effect=fake_query)
        mocker.patch("resources.lib.service.daemon.query_unwatched_show_ids",
                     return_value={SHOW})
        mocker.patch("resources.lib.service.daemon.is_shared_storage", return_value=shared)
        storage = mocker.MagicMock()
        storage.batch_conflicts.return_value = set()
        mocker.patch("resources.lib.service.daemon.get_storage", return_value=storage)
        load = mocker.patch("resources.lib.service.daemon.load_analysis_caches",
                            return_value=caches or _empty_caches())
        save = mocker.patch("resources.lib.service.daemon.save_analysis_caches")
        return d, storage, load, save

    def test_bulk_refresh_saves_only_recomputed_shows(self, mocker, make_daemon):
        d, _storage, _load, save = self._run(mocker, make_daemon)
        d.refresh_show_episodes(showids=[SHOW], bulk=True)
        kwargs = save.call_args.kwargs
        assert kwargs["duration_changed"] == {SHOW}
        assert kwargs["streamdetails_changed"] == {SHOW}

    def test_cached_show_is_not_recomputed(self, mocker, make_daemon):
        from resources.lib.data.cache_store import AnalysisCaches
        dur = {"version": 1, "shows": {str(SHOW): {
            "title": "Show", "median_seconds": 1500, "episode_count": 2,
            "calculated_at": "x"}}}
        sd = {"version": 1, "shows": {str(SHOW): {
            "episode_count": 2, "episodes": {"101": {"duration": 1500}}}}}
        caches = AnalysisCaches(dur, sd, dur, sd, True)
        d, _storage, _load, save = self._run(mocker, make_daemon, caches=caches)
        d.refresh_show_episodes(showids=[SHOW], bulk=True)
        kwargs = save.call_args.kwargs
        assert kwargs["duration_changed"] == set()
        assert kwargs["streamdetails_changed"] == set()
        d._window.setProperty.assert_any_call(f"EasyTV.{SHOW}.Duration", "1500")

    @pytest.mark.parametrize("shared", [True, False])
    def test_shared_storage_passes_its_database(self, mocker, make_daemon, shared):
        d, storage, load, save = self._run(mocker, make_daemon, shared=shared)
        d.refresh_show_episodes(showids=[SHOW], bulk=True)
        expected = storage.db if shared else None
        assert load.call_args.args[0] is expected
        assert save.call_args.args[0] is expected

    def test_failed_refresh_discards_the_playlist_batch(self, mocker, make_daemon):
        from resources.lib.data import smart_playlists
        d, _storage, load, _save = self._run(mocker, make_daemon, export=True)
        load.side_effect = RuntimeError("boom")
        flush = mocker.patch("resources.lib.service.daemon.flush_playlist_batch")

        with pytest.raises(RuntimeError):
            d.refresh_show_episodes(showids=[SHOW], bulk=True)

        # A flush rebuilds every playlist from the collected shows, so a
        # half-collected batch must not be written.
        flush.assert_not_called()
        assert smart_playlists.is_batch_mode() is False


class TestSharedCachePrune:
    """Cache rows of shows no longer in the library are removed at validation."""

    def _daemon(self, mocker, make_daemon, result):
        d = make_daemon(tracked=[SHOW], random_order=[])
        mocker.patch("resources.lib.service.daemon.json_query", return_value=result)
        storage = mocker.MagicMock()
        return d, storage

    def test_rows_outside_the_whole_library_are_pruned(self, mocker, make_daemon):
        d, storage = self._daemon(mocker, make_daemon,
                                  {"tvshows": [{"tvshowid": 4}, {"tvshowid": 9}]})
        d._prune_shared_cache_rows(storage)
        storage.db.delete_cache_rows_not_in.assert_called_once_with({4, 9})

    def test_failed_library_query_prunes_nothing(self, mocker, make_daemon):
        d, storage = self._daemon(mocker, make_daemon, {})
        d._prune_shared_cache_rows(storage)
        storage.db.delete_cache_rows_not_in.assert_not_called()

    def test_rebuilt_show_with_reused_id_is_reanalysed(self, mocker, make_daemon):
        from resources.lib.data.cache_store import AnalysisCaches
        sd = {"version": 1, "shows": {str(SHOW): {
            "episode_count": 2, "episodes": {"901": {"duration": 1500}}}}}
        dur = {"version": 1, "shows": {str(SHOW): {
            "title": "Show", "median_seconds": 1500, "episode_count": 2,
            "calculated_at": "x"}}}
        run = TestBulkRefreshCaches()
        d, _storage, _load, save = run._run(
            mocker, make_daemon, caches=AnalysisCaches(dur, sd, dur, sd, True))
        d.refresh_show_episodes(showids=[SHOW], bulk=True)
        assert save.call_args.kwargs["streamdetails_changed"] == {SHOW}


class TestProcessingBreakdown:
    """The bulk refresh's breakdown log says how many shows were unchanged and
    adds up sub-millisecond per-show times instead of dropping them."""

    def _breakdown(self, mocker, make_daemon, written):
        d = make_daemon(tracked=[SHOW], random_order=[])
        d._episode_tracker.cache_next_episode.return_value = written

        def fake_query(query, *_args):
            if query.get("method") == "VideoLibrary.GetTVShows":
                return {"tvshows": [{"tvshowid": SHOW, "year": 0}]}
            return {"episodes": _eps([101, 102])}

        mocker.patch("resources.lib.service.daemon.json_query", side_effect=fake_query)
        mocker.patch("resources.lib.service.daemon.query_unwatched_show_ids",
                     return_value={SHOW})
        mocker.patch("resources.lib.service.daemon.is_shared_storage", return_value=False)
        mocker.patch("resources.lib.service.daemon.load_analysis_caches",
                     return_value=_empty_caches())
        for name in ("get_shows_needing_calculation", "get_shows_needing_streamdetails"):
            mocker.patch(f"resources.lib.service.daemon.{name}", return_value=set())
        mocker.patch("resources.lib.service.daemon.read_local_picks", return_value={})
        mocker.patch("resources.lib.service.daemon.get_storage",
                     return_value=mocker.MagicMock())
        # Every clock reading is 0.6 ms after the previous one.
        ticks = iter(i * 0.0006 for i in range(10_000))
        mocker.patch("resources.lib.service.daemon.time.perf_counter",
                     side_effect=lambda: next(ticks))

        d.refresh_show_episodes(showids=[SHOW], bulk=True)
        return next(c.kwargs for c in d._log.debug.call_args_list
                    if c.args and c.args[0] == "Processing loop breakdown")

    def test_counts_unchanged_shows(self, mocker, make_daemon):
        fields = self._breakdown(mocker, make_daemon, written=False)
        assert fields["shows_unchanged"] == 1

    def test_counts_rewritten_shows_as_changed(self, mocker, make_daemon):
        fields = self._breakdown(mocker, make_daemon, written=True)
        assert fields["shows_unchanged"] == 0

    def test_a_show_with_nothing_cached_is_not_counted_unchanged(self, mocker, make_daemon):
        fields = self._breakdown(mocker, make_daemon, written=None)
        assert fields["shows_unchanged"] == 0

    def test_sub_millisecond_times_are_not_dropped(self, mocker, make_daemon):
        fields = self._breakdown(mocker, make_daemon, written=True)
        assert fields["cache_ms"] >= 0.6
        assert fields["logic_ms"] >= 0.6


def test_bulk_refresh_preload_leaves_the_window_to_the_loop(mocker, make_daemon):
    """The refresh writes each show's properties itself; its batch preload
    must not write them first."""
    d = make_daemon(tracked=[SHOW], random_order=[])

    def fake_query(query, *_args):
        if query.get("method") == "VideoLibrary.GetTVShows":
            return {"tvshows": [{"tvshowid": SHOW, "year": 0}]}
        return {"episodes": _eps([101, 102])}

    mocker.patch("resources.lib.service.daemon.json_query", side_effect=fake_query)
    mocker.patch("resources.lib.service.daemon.query_unwatched_show_ids",
                 return_value={SHOW})
    mocker.patch("resources.lib.service.daemon.is_shared_storage", return_value=True)
    mocker.patch("resources.lib.service.daemon.load_analysis_caches",
                 return_value=_empty_caches())
    for name in ("get_shows_needing_calculation", "get_shows_needing_streamdetails"):
        mocker.patch(f"resources.lib.service.daemon.{name}", return_value=set())
    mocker.patch("resources.lib.service.daemon.read_local_picks", return_value={})
    storage = mocker.MagicMock()
    storage.batch_conflicts.return_value = set()
    mocker.patch("resources.lib.service.daemon.get_storage", return_value=storage)

    d.refresh_show_episodes(showids=[SHOW], bulk=True)

    assert storage.batch_write.call_args.kwargs == {"update_window": False}
