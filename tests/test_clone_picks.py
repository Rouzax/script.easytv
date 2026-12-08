"""A clone keeps its random-order pick until the episode is watched."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List

import pytest

from resources.lib.data import clone_picks, random_picks
from resources.lib.data.clone_picks import ClonePicks, choose_clone_pick

CLONE = "script.easytv.clone1"


class _FakeWindow:
    def __init__(self, props: Dict[str, str]) -> None:
        self.props = props

    def getProperty(self, key: str) -> str:
        return self.props.get(key, "")


SEEN_IDS: List[str] = []


@pytest.fixture
def picks_path(tmp_path: Path, monkeypatch) -> Path:
    path = tmp_path / "random_picks.json"
    SEEN_IDS.clear()

    def fake_path(addon_id: str = "script.easytv") -> str:
        SEEN_IDS.append(addon_id)
        return str(path)

    monkeypatch.setattr(random_picks, "get_picks_file_path", fake_path)
    return path


@pytest.fixture
def window(monkeypatch) -> Dict[str, str]:
    props: Dict[str, str] = {}
    monkeypatch.setattr(clone_picks, "WINDOW", _FakeWindow(props))
    return props


def test_main_pick_wins_when_main_is_random_and_pick_in_pool():
    assert choose_clone_pick([1, 2, 3], True, 2, 3) == 2


def test_saved_pick_kept_when_main_is_not_random():
    assert choose_clone_pick([1, 2, 3], False, 1, 3) == 3


def test_saved_pick_kept_when_main_pick_left_pool():
    assert choose_clone_pick([1, 2, 3], True, 9, 3) == 3


def test_new_pick_from_pool_when_saved_pick_watched(monkeypatch):
    monkeypatch.setattr(clone_picks.random, "choice", lambda pool: pool[-1])
    assert choose_clone_pick([1, 2, 3], False, None, 7) == 3


def test_empty_pool_gives_none():
    assert choose_clone_pick([], True, 2, 3) is None


def test_sequential_show_uses_first_ondeck(picks_path, window):
    picks = ClonePicks(CLONE, random_order_shows=[])
    assert picks.pick(5, [11, 12], [13]) == 11
    picks.save()
    assert not picks_path.exists()


def test_sequential_show_falls_back_to_offdeck(picks_path, window):
    assert ClonePicks(CLONE, random_order_shows=[]).pick(5, [], [13, 14]) == 13


def test_nothing_unwatched_gives_none(picks_path, window):
    assert ClonePicks(CLONE, random_order_shows=[]).pick(5, [], []) is None
    assert ClonePicks(CLONE, random_order_shows=[5]).pick(5, [], []) is None


def test_pick_is_stable_across_instances(picks_path, window, monkeypatch):
    window["EasyTV.random_order_shows"] = "[]"
    window["EasyTV.5.EpisodeID"] = "11"
    monkeypatch.setattr(clone_picks.random, "choice", lambda pool: pool[-1])
    first = ClonePicks(CLONE, random_order_shows=[5])
    assert first.pick(5, [11, 12], [13]) == 13
    first.save()
    assert CLONE in SEEN_IDS and "script.easytv" not in SEEN_IDS

    monkeypatch.setattr(clone_picks.random, "choice", lambda pool: pool[0])
    second = ClonePicks(CLONE, random_order_shows=[5])
    assert second.pick(5, [11, 12], [13]) == 13


def test_main_pick_used_when_main_is_random(picks_path, window):
    window["EasyTV.random_order_shows"] = "[5]"
    window["EasyTV.5.EpisodeID"] = "12"
    picks = ClonePicks(CLONE, random_order_shows=[5])
    assert picks.pick(5, [11, 12], [13]) == 12


def test_unparseable_main_list_falls_back(picks_path, window, monkeypatch):
    # Unreadable list means "main has no random-order shows": the clone picks
    # for itself instead of copying the main pick (12).
    window["EasyTV.random_order_shows"] = "garbage"
    window["EasyTV.5.EpisodeID"] = "12"
    monkeypatch.setattr(clone_picks.random, "choice", lambda pool: pool[0])
    picks = ClonePicks(CLONE, random_order_shows=[5])
    assert picks.pick(5, [11, 12], [13]) == 11


def test_save_skips_unchanged(picks_path, window, mocker):
    picks_path.write_text(json.dumps({"version": 1, "picks": {"5": 12}}))
    save = mocker.spy(clone_picks, "save_random_picks")
    picks = ClonePicks(CLONE, random_order_shows=[5])
    assert picks.pick(5, [11, 12], [13]) == 12
    picks.save()
    save.assert_not_called()


def test_save_drops_shows_left_the_list(picks_path, window):
    picks_path.write_text(json.dumps({"version": 1, "picks": {"5": 12, "6": 21}}))
    picks = ClonePicks(CLONE, random_order_shows=[5])
    assert picks.pick(5, [11, 12], [13]) == 12
    picks.save()
    assert json.loads(picks_path.read_text())["picks"] == {"5": 12}


def test_save_drops_picks_when_no_random_show_was_picked(picks_path, window):
    # Every show left the clone's random-order list: nothing is picked at
    # random, but the stale entries still go, so re-adding a show picks afresh.
    picks_path.write_text(json.dumps({"version": 1, "picks": {"5": 12, "6": 21}}))
    picks = ClonePicks(CLONE, random_order_shows=[])
    assert picks.pick(5, [11, 12], [13]) == 11
    picks.save()
    assert json.loads(picks_path.read_text())["picks"] == {}
