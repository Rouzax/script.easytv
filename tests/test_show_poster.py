"""Dialogs get a show poster even before Browse has cached the artwork."""
from __future__ import annotations

from typing import Dict, List

import pytest

from resources.lib.data import shows


class _Window:
    def __init__(self, props: Dict[str, str]) -> None:
        self.props = dict(props)

    def getProperty(self, key: str) -> str:
        return self.props.get(key, "")

    def setProperty(self, key: str, value: str) -> None:
        self.props[key] = value


@pytest.fixture
def queries(monkeypatch):
    sent: List[dict] = []
    replies: List[dict] = []

    def fake_query(query, return_result=True):
        sent.append(query)
        return replies.pop(0) if replies else {}

    monkeypatch.setattr(shows, "json_query", fake_query)
    return sent, replies


def test_a_cached_poster_needs_no_query(monkeypatch, queries):
    sent, _ = queries
    monkeypatch.setattr(shows, "WINDOW", _Window({"EasyTV.7.Art(tvshow.poster)": "cached.jpg"}))
    assert shows.get_show_poster(7) == "cached.jpg"
    assert sent == []


def test_a_missing_poster_is_looked_up_and_cached(monkeypatch, queries):
    sent, replies = queries
    window = _Window({})
    monkeypatch.setattr(shows, "WINDOW", window)
    replies.append({"tvshowdetails": {"art": {"poster": "image://poster.jpg/"}}})
    assert shows.get_show_poster(7) == "image://poster.jpg/"
    assert sent[0]["method"] == "VideoLibrary.GetTVShowDetails"
    assert sent[0]["params"] == {"tvshowid": 7, "properties": ["art"]}
    assert window.props["EasyTV.7.Art(tvshow.poster)"] == "image://poster.jpg/"


@pytest.mark.parametrize("reply", [{}, {"tvshowdetails": {}}, {"tvshowdetails": {"art": {}}}])
def test_a_show_without_a_poster_gives_an_empty_path(monkeypatch, queries, reply):
    _, replies = queries
    window = _Window({})
    monkeypatch.setattr(shows, "WINDOW", window)
    replies.append(reply)
    assert shows.get_show_poster(7) == ""
    assert "EasyTV.7.Art(tvshow.poster)" not in window.props


@pytest.mark.parametrize("show_id", [None, 0, -1, ""])
def test_no_show_gives_an_empty_path_without_a_query(monkeypatch, queries, show_id):
    sent, _ = queries
    monkeypatch.setattr(shows, "WINDOW", _Window({}))
    assert shows.get_show_poster(show_id) == ""
    assert sent == []
