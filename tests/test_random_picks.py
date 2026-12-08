"""Random-order picks are remembered on the box across Kodi restarts."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict

import pytest

from resources.lib.data import random_picks
from resources.lib.data.random_picks import (
    RandomPickRecorder,
    load_random_picks,
    read_local_picks,
    save_random_picks,
)


class _FakeWindow:
    def __init__(self) -> None:
        self.props: Dict[str, str] = {}

    def getProperty(self, key: str) -> str:
        return self.props.get(key, "")


@pytest.fixture
def picks_path(tmp_path: Path, monkeypatch) -> Path:
    path = tmp_path / "random_picks.json"
    monkeypatch.setattr(random_picks, "get_picks_file_path", lambda *_: str(path))
    return path


@pytest.fixture
def fake_window(monkeypatch) -> Dict[str, str]:
    window = _FakeWindow()
    monkeypatch.setattr(random_picks, "WINDOW", window)
    return window.props


def test_round_trip(picks_path):
    assert save_random_picks({5: 101, 9: 202})
    assert load_random_picks() == {5: 101, 9: 202}


def test_missing_file_is_no_picks(picks_path):
    assert load_random_picks() == {}


@pytest.mark.parametrize("content, expected", [
    ("", {}),
    ("not json", {}),
    ("[]", {}),
    ('{"version": 1, "picks": []}', {}),
    ('{"version": 1, "picks": {"a": 1, "3": "x", "4": 40, "5": true}}', {4: 40}),
])
def test_bad_file_content(picks_path, content, expected):
    picks_path.write_text(content)
    assert load_random_picks() == expected


def test_file_format(picks_path):
    save_random_picks({5: 101})
    assert json.loads(picks_path.read_text()) == {"version": 1, "picks": {"5": 101}}


def test_write_leaves_no_temp_file(picks_path):
    save_random_picks({1: 2})
    assert [p.name for p in picks_path.parent.iterdir()] == ["random_picks.json"]


def test_save_failure_returns_false(tmp_path, monkeypatch):
    monkeypatch.setattr(random_picks, "get_picks_file_path",
                        lambda *_: str(tmp_path / "missing-dir" / "random_picks.json"))
    assert save_random_picks({1: 2}) is False


def test_read_local_prefers_window_then_file(picks_path, fake_window):
    save_random_picks({5: 101, 9: 202})
    fake_window["EasyTV.5.EpisodeID"] = "111"
    fake_window["EasyTV.9.EpisodeID"] = "not-a-number"
    assert read_local_picks([5, 9, 12]) == {5: 111, 9: 202}


def test_recorder_writes_only_on_change(picks_path, fake_window, mocker):
    save = mocker.spy(random_picks, "save_random_picks")
    fake_window["EasyTV.5.EpisodeID"] = "111"
    rec = RandomPickRecorder()
    rec.record([5])
    rec.record([5])
    assert save.call_count == 1
    fake_window["EasyTV.5.EpisodeID"] = "112"
    rec.record([5])
    assert save.call_count == 2
    assert load_random_picks() == {5: 112}


def test_recorder_does_not_rewrite_what_is_already_on_disk(picks_path, fake_window, mocker):
    save_random_picks({5: 111})
    save = mocker.spy(random_picks, "save_random_picks")
    fake_window["EasyTV.5.EpisodeID"] = "111"
    RandomPickRecorder().record([5])
    save.assert_not_called()


def test_recorder_drops_shows_no_longer_random(picks_path, fake_window):
    fake_window["EasyTV.5.EpisodeID"] = "111"
    fake_window["EasyTV.9.EpisodeID"] = "222"
    rec = RandomPickRecorder()
    rec.record([5, 9])
    rec.record([5])
    assert load_random_picks() == {5: 111}


def test_recorder_keeps_saved_pick_while_window_is_still_empty(picks_path, fake_window):
    # Before the first refresh fills the window properties, a save must not
    # erase the picks the next start depends on.
    save_random_picks({5: 111, 9: 222})
    fake_window["EasyTV.9.EpisodeID"] = "223"
    RandomPickRecorder().record([5, 9])
    assert load_random_picks() == {5: 111, 9: 223}


def test_recorder_does_not_retry_a_failed_save_until_picks_change(
        picks_path, fake_window, mocker):
    """The recorder runs every tick; a save that keeps failing must not be retried each time."""
    save = mocker.patch.object(random_picks, "save_random_picks", return_value=False)
    fake_window["EasyTV.5.EpisodeID"] = "111"
    rec = RandomPickRecorder()
    for _ in range(5):
        rec.record([5])
    assert save.call_count == 1

    # A new pick is a new state worth trying to save.
    fake_window["EasyTV.5.EpisodeID"] = "112"
    rec.record([5])
    assert save.call_count == 2


def test_clone_path_is_in_the_clone_addon_data(tmp_path, monkeypatch):
    monkeypatch.setattr(random_picks.xbmcvfs, "translatePath",
                        lambda p: str(tmp_path) + "/" + p.replace("special://profile/", ""))
    monkeypatch.setattr(random_picks.xbmcvfs, "exists", lambda p: True)
    path = random_picks.get_picks_file_path("script.easytv.clone1")
    assert path.endswith("addon_data/script.easytv.clone1/random_picks.json")
    assert random_picks.get_picks_file_path("script.easytv").endswith(
        "addon_data/script.easytv/random_picks.json")
