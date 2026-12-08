"""build_random_playlist judges the part-watched episode it queues.

With start-partials on, a show's part-watched episode is queued in place of
its on-deck pick. For a random-order show those differ, and the premiere
filter has to look at the episode that is actually going into the playlist.
"""
from __future__ import annotations

import contextlib
from typing import Dict, List

import pytest

from resources.lib.constants import PREMIERE_MIX_IN, PREMIERE_ONLY, PREMIERE_SKIP
from resources.lib.playback import random_player
from resources.lib.playback.random_player import RandomPlaylistConfig

SHOW = 7
ONDECK_EPISODE = 701    # random-order on-deck pick: S01E01
PARTIAL_EPISODE = 734   # part-watched: S03E04


@pytest.fixture
def builder(mocker):
    """Run the real builder against one random-order show; return queued ids."""
    queued: List[int] = []
    props: Dict[str, str] = {
        f"EasyTV.{SHOW}.EpisodeID": str(ONDECK_EPISODE),
        f"EasyTV.{SHOW}.EpisodeNo": "s01e01",
    }
    window = mocker.patch.object(random_player, "WINDOW")
    window.getProperty.side_effect = lambda key: props.get(key, "")

    storage = mocker.Mock()
    storage.needs_refresh.return_value = False
    mocker.patch.object(random_player, "get_storage", return_value=storage)
    mocker.patch.object(random_player, "busy_progress",
                        side_effect=lambda *_a, **_k: contextlib.nullcontext())
    mocker.patch.object(random_player, "filter_shows_by_population",
                        return_value=[("Show", SHOW)])
    mocker.patch.object(random_player, "restrict_to_allowed",
                        side_effect=lambda shows, _allowed: shows)
    mocker.patch.object(random_player, "_find_all_partial_episodes",
                        return_value=[("2026-12-01 20:00:00", SHOW, 3, 4,
                                       str(PARTIAL_EPISODE))])
    mocker.patch.object(random_player, "build_add_episode_query",
                        side_effect=lambda episode_id: ("add", episode_id))
    mocker.patch.object(random_player, "json_query",
                        side_effect=lambda query, *_a: queued.append(query[1])
                        if isinstance(query, tuple) else {})
    mocker.patch.object(random_player.xbmc, "Player")
    mocker.patch.object(random_player.xbmc, "PlayList")

    def run(premieres: int, season_premieres: int) -> List[int]:
        config = RandomPlaylistConfig(
            length=1, premieres=premieres, season_premieres=season_premieres,
            start_partials_tv=True, start_partials_movies=False,
            multiple_shows=False)
        random_player.build_random_playlist({}, [SHOW], config)
        return queued

    return run


def test_skip_queues_part_watched_episode_behind_a_premiere_pick(builder):
    assert builder(PREMIERE_SKIP, PREMIERE_SKIP) == [PARTIAL_EPISODE]


def test_series_only_leaves_out_part_watched_regular_episode(builder):
    assert builder(PREMIERE_ONLY, PREMIERE_MIX_IN) == []


def test_starting_a_playlist_does_not_ask_for_a_reshuffle(builder):
    builder(premieres=0, season_premieres=0)

    shuffle_calls = [c for c in random_player.WINDOW.setProperty.call_args_list
                     if c.args and c.args[0] == "EasyTV.random_order_shuffle"]
    assert shuffle_calls == []
