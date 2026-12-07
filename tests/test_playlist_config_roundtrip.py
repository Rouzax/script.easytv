"""A continued random playlist keeps every setting of the original."""
from __future__ import annotations

import dataclasses
import json

import pytest

from resources.lib.playback import random_player
from resources.lib.playback.random_player import (
    RandomPlaylistConfig,
    _serialize_playlist_config,
    deserialize_playlist_config,
)

# A value for every field that differs from its default, so a field the
# round trip drops falls back to the default and fails the comparison.
_NON_DEFAULT = {
    "length": 23,
    "playlist_content": random_player.CONTENT_TV_ONLY,
    "episode_selection": 2,
    "movie_selection": 1,
    "movie_chance": 70,
    "start_partials_tv": False,
    "start_partials_movies": False,
    "premieres": 0,
    "season_premieres": 2,
    "multiple_shows": True,
    "multiple_shows_uniform": True,
    "sort_by": 2,
    "sort_reverse": True,
    "language": "Dutch",
    "movie_playlist": "special://profile/playlists/video/m.xsp",
    "unwatched_ratio": 80,
    "duration_filter_enabled": True,
    "duration_min": 20,
    "duration_max": 45,
    "allowed_show_ids": {3, 1, 2},
}


def test_every_field_has_a_non_default_test_value():
    fields = {f.name for f in dataclasses.fields(RandomPlaylistConfig)}
    assert fields == set(_NON_DEFAULT)
    defaults = RandomPlaylistConfig()
    for name, value in _NON_DEFAULT.items():
        assert getattr(defaults, name) != value, name


def test_a_stored_config_comes_back_unchanged():
    config = RandomPlaylistConfig(**_NON_DEFAULT)
    stored = json.loads(json.dumps(_serialize_playlist_config(config)))
    assert deserialize_playlist_config(stored) == config


def test_missing_keys_take_the_defaults():
    # A config stored by an older version lacks the newer fields.
    assert deserialize_playlist_config({"length": 5}) == RandomPlaylistConfig(length=5)


def test_unknown_keys_are_ignored():
    assert deserialize_playlist_config({"retired_option": 1}) == RandomPlaylistConfig()


@pytest.mark.parametrize("stored", [None, []])
def test_allowed_show_ids_none_or_empty_keep_their_meaning(stored):
    config = deserialize_playlist_config({"allowed_show_ids": stored})
    assert config.allowed_show_ids == (None if stored is None else set())


def test_continuation_rebuilds_with_the_stored_config(monkeypatch):
    from unittest.mock import MagicMock

    from tests.test_scan_cooldown import _make_daemon

    config = RandomPlaylistConfig(**_NON_DEFAULT)
    state = {"population": {"none": ""}, "random_order_shows": [4],
             "config": _serialize_playlist_config(config), "addon_id": "script.easytv"}
    d = _make_daemon()
    d._window.getProperty.return_value = json.dumps(state)
    build = MagicMock()
    monkeypatch.setattr(random_player, "build_random_playlist", build)

    d._regenerate_playlist()

    assert build.call_args.kwargs["config"] == config
