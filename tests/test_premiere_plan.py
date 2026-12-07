"""The premiere settings judge a show's next unwatched episode, not its reruns.

A premiere setting answers "should this playlist start shows or seasons?".
A watched rerun starts nothing, so Skip must never take one away, while Only
still limits the playlist to shows whose next episode is an allowed premiere.
The decision is made once per show before the playlist is built, so the batch
loop and the lazy queue (Both with several episodes per show) agree.
"""
from __future__ import annotations

import contextlib
from typing import Dict, List

import pytest

from resources.lib.constants import (
    EPISODE_SELECTION_BOTH,
    EPISODE_SELECTION_UNWATCHED,
    EPISODE_SELECTION_WATCHED,
    PREMIERE_MIX_IN,
    PREMIERE_ONLY,
    PREMIERE_SKIP,
)
from resources.lib.playback import random_player
from resources.lib.playback.playlist_session import PlaylistSession
from resources.lib.playback.random_player import (
    CONTENT_TV_ONLY,
    RandomPlaylistConfig,
    _plan_premieres,
    _process_tv_candidate,
)

SHOW = 7
ONDECK = 701        # the show's next unwatched episode: S02E01
RERUN = 655         # a watched episode of the same show


@pytest.fixture
def window(mocker):
    props: Dict[str, str] = {
        f"EasyTV.{SHOW}.EpisodeID": str(ONDECK),
        f"EasyTV.{SHOW}.EpisodeNo": "s02e01",
        # A second show whose next episode passes every setting used here.
        "EasyTV.8.EpisodeID": "801",
        "EasyTV.8.EpisodeNo": "s01e01",
    }
    from resources.lib.playback import playlist_session
    for module in (random_player, playlist_session):
        win = mocker.patch.object(module, "WINDOW")
        win.getProperty.side_effect = lambda key: props.get(key, "")
    return props


def _config(selection, series=PREMIERE_MIX_IN, season=PREMIERE_SKIP, **kw):
    return RandomPlaylistConfig(
        episode_selection=selection, premieres=series,
        season_premieres=season, **kw)


def _plan(config, ondeck=ONDECK, inprogress=None, partials=None):
    candidates = [f"t{SHOW}", "t8"]
    blocked = _plan_premieres(
        candidates, config, inprogress_ids=inprogress or set(),
        ondeck_ids={SHOW: ondeck}, served_partials=partials or {})
    return candidates, blocked


class TestPlan:
    def test_mix_in_changes_nothing(self, window):
        candidates, blocked = _plan(_config(EPISODE_SELECTION_BOTH,
                                            season=PREMIERE_MIX_IN))
        assert candidates == [f"t{SHOW}", "t8"] and blocked == {}

    def test_skip_drops_an_unwatched_only_show(self, window):
        candidates, blocked = _plan(_config(EPISODE_SELECTION_UNWATCHED))
        assert candidates == ["t8"] and blocked == {}

    def test_skip_keeps_a_watched_only_show(self, window):
        candidates, blocked = _plan(_config(EPISODE_SELECTION_WATCHED))
        assert candidates == [f"t{SHOW}", "t8"] and blocked == {}

    def test_skip_keeps_a_both_show_but_blocks_its_premiere(self, window):
        candidates, blocked = _plan(_config(EPISODE_SELECTION_BOTH))
        assert candidates == [f"t{SHOW}", "t8"]
        assert blocked == {SHOW: ONDECK}

    def test_part_watched_premiere_is_not_blocked(self, window):
        _, blocked = _plan(_config(EPISODE_SELECTION_BOTH),
                           inprogress={ONDECK})
        assert blocked == {}

    def test_only_still_drops_a_watched_show_whose_next_is_regular(self, window):
        window[f"EasyTV.{SHOW}.EpisodeNo"] = "s02e04"
        candidates, _ = _plan(_config(EPISODE_SELECTION_WATCHED,
                                      series=PREMIERE_ONLY,
                                      season=PREMIERE_ONLY))
        assert candidates == ["t8"]

    def test_only_keeps_a_both_show_whose_next_is_a_premiere(self, window):
        candidates, blocked = _plan(_config(EPISODE_SELECTION_BOTH,
                                            season=PREMIERE_ONLY))
        assert f"t{SHOW}" in candidates and blocked == {}

    def test_served_partial_is_judged_instead_of_the_next_episode(self, window):
        # Only season premieres: the next episode qualifies, but the
        # part-watched S03E04 that would be served first does not.
        candidates, _ = _plan(_config(EPISODE_SELECTION_BOTH,
                                      season=PREMIERE_ONLY),
                              partials={SHOW: (3, 4)})
        assert candidates == ["t8"]


class TestBatchBothFirstPick:
    def test_blocked_premiere_falls_back_to_a_rerun(self, window, mocker):
        mocker.patch.object(random_player, "_fetch_random_episode_for_show",
                            return_value=RERUN)
        mocker.patch.object(random_player.random, "randint", return_value=1)
        eid, _ = _process_tv_candidate(
            SHOW, {}, [f"t{SHOW}"], [], _config(EPISODE_SELECTION_BOTH,
                                                unwatched_ratio=100),
            random_player.get_logger("test"), premiere_blocked={SHOW: ONDECK})
        assert eid == RERUN

    def test_no_rerun_means_no_episode(self, window, mocker):
        mocker.patch.object(random_player, "_fetch_random_episode_for_show",
                            return_value=None)
        candidates = [f"t{SHOW}"]
        eid, _ = _process_tv_candidate(
            SHOW, {}, candidates, [], _config(EPISODE_SELECTION_BOTH),
            random_player.get_logger("test"), premiere_blocked={SHOW: ONDECK})
        assert eid is None and candidates == []


@pytest.fixture
def builder(window, mocker):
    """Run the real builder against one show; return the queued episode ids."""
    queued: List[int] = []
    storage = mocker.Mock()
    storage.needs_refresh.return_value = False
    mocker.patch.object(random_player, "get_storage", return_value=storage)
    mocker.patch.object(random_player, "busy_progress",
                        side_effect=lambda *_a, **_k: contextlib.nullcontext())
    mocker.patch.object(random_player, "filter_shows_by_population",
                        return_value=[("Show", SHOW)])
    mocker.patch.object(random_player, "restrict_to_allowed",
                        side_effect=lambda shows, _allowed: shows)
    mocker.patch.object(random_player, "fetch_inprogress_episode_ids",
                        return_value=set())
    mocker.patch.object(random_player, "_fetch_random_episode_for_show",
                        return_value=RERUN)
    mocker.patch.object(random_player, "build_add_episode_query",
                        side_effect=lambda episode_id: ("add", episode_id))
    mocker.patch.object(random_player, "json_query",
                        side_effect=lambda query, *_a: queued.append(query[1])
                        if isinstance(query, tuple) else {})
    mocker.patch.object(random_player.xbmc, "Player")
    mocker.patch.object(random_player.xbmc, "PlayList")
    mocker.patch.object(PlaylistSession, "save")

    def run(config: RandomPlaylistConfig) -> List[int]:
        config.length = 1
        config.playlist_content = CONTENT_TV_ONLY
        config.start_partials_tv = False
        config.start_partials_movies = False
        random_player.build_random_playlist({}, [], config)
        return queued

    return run


def test_watched_playlist_keeps_reruns_of_a_show_awaiting_a_premiere(builder):
    assert builder(_config(EPISODE_SELECTION_WATCHED)) == [RERUN]


def test_lazy_queue_skips_the_premiere_but_plays_reruns(builder, mocker):
    mocker.patch("resources.lib.playback.playlist_session.random.randint",
                 return_value=1)
    mocker.patch.object(PlaylistSession, "_fetch_watched_episode",
                        return_value=RERUN)
    queued = builder(_config(EPISODE_SELECTION_BOTH, multiple_shows=True,
                             unwatched_ratio=100))
    assert queued == [RERUN]


def test_lazy_queue_drops_a_show_only_mode_rules_out(builder, window):
    window[f"EasyTV.{SHOW}.EpisodeNo"] = "s02e04"
    queued = builder(_config(EPISODE_SELECTION_BOTH, multiple_shows=True,
                             season=PREMIERE_ONLY))
    assert queued == []


class TestSessionBlocking:
    def _session(self, blocked):
        return PlaylistSession(
            config={'unwatched_ratio': 100, 'movie_chance': 0},
            population={}, random_order_shows=[], candidate_list=[f"t{SHOW}"],
            target_length=5, premiere_blocked=blocked)

    def test_blocked_on_deck_is_never_picked(self, window, mocker):
        mocker.patch.object(PlaylistSession, "_fetch_watched_episode",
                            return_value=None)
        assert self._session({SHOW: ONDECK})._select_tv_episode(SHOW) is None

    def test_on_deck_that_moved_on_is_allowed(self, window):
        window[f"EasyTV.{SHOW}.EpisodeID"] = "702"
        assert self._session({SHOW: ONDECK})._select_tv_episode(SHOW) == (
            702, True)

    def test_blocked_map_survives_save_and_load(self, window, mocker):
        from resources.lib.playback import playlist_session
        saved = {}
        playlist_session.WINDOW.setProperty.side_effect = (
            lambda key, value: saved.__setitem__(key, value))
        self._session({SHOW: ONDECK}).save()
        playlist_session.WINDOW.getProperty.side_effect = (
            lambda key: saved.get(key, ""))
        loaded = PlaylistSession.load()
        assert loaded is not None and loaded.premiere_blocked == {SHOW: ONDECK}
