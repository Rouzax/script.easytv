#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Tests for clone browse-mode row overrides.

Verifies that _clone_row_overrides returns None when the locally resolved
on-deck episode matches the cached pick, and returns a metadata dict (without
any shared setProperty writes) when the pick diverges.
"""
import json
import random

import pytest

from resources.lib.data import clone_picks, random_picks
from resources.lib.data.clone_picks import ClonePicks
from resources.lib.ui import browse_window as bw
from resources.lib.ui.browse_window import _clone_row_overrides


class _FakeWindow:
    def __init__(self, props):
        self._p = props

    def getProperty(self, k):
        return self._p.get(k, '')


CLONE = "script.easytv.clone1"


@pytest.fixture(autouse=True)
def clone_files(tmp_path, monkeypatch):
    """The clone's picks file in tmp_path; the main add-on has no random shows."""
    path = tmp_path / "random_picks.json"
    monkeypatch.setattr(random_picks, "get_picks_file_path", lambda *_: str(path))
    monkeypatch.setattr(clone_picks, "WINDOW", _FakeWindow({}))
    return path


def test_no_override_when_resolved_equals_cache(monkeypatch):
    """Sequential clone resolves ondeck[0]=10 which equals the cache -> no fetch."""
    monkeypatch.setattr(bw, 'WINDOW', _FakeWindow({
        "EasyTV.7.EpisodeID": "10",
        "EasyTV.7.ondeck_list": "[10, 11]",
        "EasyTV.7.offdeck_list": "[]",
    }))
    # show 7 is NOT in random_order_shows, so sequential resolution gives ondeck[0]=10 == cache
    assert _clone_row_overrides(7, ClonePicks(CLONE, [])) is None


def test_override_fetches_for_divergent_random_pick(monkeypatch):
    """Random pick from [10,11,12] diverges from cached id 999 -> fetch and return override."""
    monkeypatch.setattr(bw, 'WINDOW', _FakeWindow({
        "EasyTV.7.EpisodeID": "999",      # outside the pool -> divergence guaranteed
        "EasyTV.7.ondeck_list": "[10, 11, 12]",
        "EasyTV.7.offdeck_list": "[]",
    }))
    captured = {}

    def fake_query(q, *a, **k):
        captured['id'] = q['params']['episodeid']
        return {
            'episodedetails': {
                'episodeid': captured['id'],
                'title': 'X',
                'season': 2,
                'episode': 5,
                'plot': 'p',
                'file': 'f',
                'art': {},
                'resume': {'position': 30, 'total': 100},
            }
        }

    monkeypatch.setattr('resources.lib.ui.browse_window.json_query', fake_query)
    random.seed(0)
    out = _clone_row_overrides(7, ClonePicks(CLONE, [7]))
    assert out is not None
    assert out['episode_id'] in {10, 11, 12}
    assert captured['id'] == out['episode_id']   # fetched the resolved id
    assert out['episodeno'] == 's02e05'           # derived from season/episode
    assert out['percentplayed'] == 30             # derived from resume 30/100


def _details(monkeypatch):
    def fake_query(q, *a, **k):
        return {'episodedetails': {
            'episodeid': q['params']['episodeid'], 'title': 'X', 'season': 1,
            'episode': 2, 'plot': '', 'file': '', 'art': {}, 'resume': {}}}
    monkeypatch.setattr('resources.lib.ui.browse_window.json_query', fake_query)


def test_clone_row_keeps_pick_across_renders(monkeypatch):
    """A random-order show the main add-on keeps sequential: the clone's row
    shows the same episode on every render, even across window instances."""
    monkeypatch.setattr(bw, 'WINDOW', _FakeWindow({
        "EasyTV.7.EpisodeID": "10",
        "EasyTV.7.ondeck_list": "[10, 11, 12]",
        "EasyTV.7.offdeck_list": "[]",
    }))
    _details(monkeypatch)
    rolls = iter([12, 11, 10])
    monkeypatch.setattr(clone_picks.random, "choice", lambda pool: next(rolls))
    picks = ClonePicks(CLONE, [7])
    first = _clone_row_overrides(7, picks)
    second = _clone_row_overrides(7, picks)
    picks.save()
    third = _clone_row_overrides(7, ClonePicks(CLONE, [7]))
    assert first is not None and second is not None and third is not None
    assert first['episode_id'] == second['episode_id'] == third['episode_id'] == 12


def test_clone_row_uses_main_pick_when_main_is_random(monkeypatch):
    """Main add-on has the show in random order: the clone shows the main
    pick, so the cached row is already right and nothing is fetched."""
    monkeypatch.setattr(bw, 'WINDOW', _FakeWindow({
        "EasyTV.7.EpisodeID": "11",
        "EasyTV.7.ondeck_list": "[10, 11, 12]",
        "EasyTV.7.offdeck_list": "[]",
    }))
    monkeypatch.setattr(clone_picks, "WINDOW", _FakeWindow({
        "EasyTV.random_order_shows": "[7]",
        "EasyTV.7.EpisodeID": "11",
    }))
    monkeypatch.setattr('resources.lib.ui.browse_window.json_query',
                        lambda *a, **k: pytest.fail("no metadata query expected"))
    assert _clone_row_overrides(7, ClonePicks(CLONE, [7])) is None


def test_saved_pick_survives_a_file_round_trip(clone_files):
    clone_files.write_text(json.dumps({"version": 1, "picks": {"7": 11}}))
    assert ClonePicks(CLONE, [7]).pick(7, [10, 11, 12], []) == 11
