"""Tests for the analysis cache store (shared database or local JSON)."""
from unittest.mock import MagicMock

import pytest

from resources.lib.data import cache_store
from resources.lib.data.cache_store import (
    load_analysis_caches,
    save_analysis_caches,
    valid_duration_row,
    valid_streamdetails_row,
)

EP = {"duration": 2640, "resolution": "1080p", "video_codec": "h264", "hdr": "",
      "audio_codec": "eac3", "channels": 6, "subtitles": ["eng", "dut"]}
DUR = {"title": "Show", "median_seconds": 2580, "episode_count": 10,
       "calculated_at": "2026-12-08T10:00:00"}
SD = {"episode_count": 10, "episodes": {"1001": dict(EP)}}


def _json(shows):
    return {"version": 1, "shows": shows}


@pytest.fixture
def files(mocker):
    """Patch the JSON load and save functions; returns their state."""
    state = {"duration": _json({}), "streamdetails": _json({})}
    mocker.patch.object(cache_store, "load_duration_cache",
                        side_effect=lambda: state["duration"])
    mocker.patch.object(cache_store, "load_streamdetails_cache",
                        side_effect=lambda: state["streamdetails"])
    state["save_duration"] = mocker.patch.object(cache_store, "save_duration_cache")
    state["save_streamdetails"] = mocker.patch.object(
        cache_store, "save_streamdetails_cache")
    return state


def _db(duration_rows=None, sd_rows=None):
    db = MagicMock()
    db.cache_tables_ready = True
    rows = {"duration_cache": duration_rows or {}, "streamdetails_cache": sd_rows or {}}

    def get_rows(table, show_ids=None):
        got = rows[table]
        return got if show_ids is None else {k: v for k, v in got.items() if k in set(show_ids)}

    db.get_cache_rows.side_effect = get_rows
    db.get_cache_counts.side_effect = lambda table: {
        k: v.get("episode_count") for k, v in rows[table].items()}
    return db


def test_without_sync_loads_and_saves_json_as_today(files):
    files["duration"] = _json({"5": dict(DUR)})
    loaded = load_analysis_caches(None)
    assert loaded.shared is False
    assert loaded.duration["shows"] == {"5": DUR}

    save_analysis_caches(None, loaded, loaded.duration, set(),
                         loaded.streamdetails, set())
    files["save_duration"].assert_not_called()
    files["save_streamdetails"].assert_not_called()

    save_analysis_caches(None, loaded, loaded.duration, {5},
                         loaded.streamdetails, set())
    files["save_duration"].assert_called_once_with(loaded.duration)
    files["save_streamdetails"].assert_not_called()


def test_tables_not_ready_means_json_only(files):
    db = _db()
    db.cache_tables_ready = False
    loaded = load_analysis_caches(db)
    assert loaded.shared is False
    db.get_cache_rows.assert_not_called()


def test_shared_load_reads_rows_in_json_shape(files):
    loaded = load_analysis_caches(_db({5: dict(DUR)}, {5: dict(SD)}))
    assert loaded.shared is True
    assert loaded.duration["shows"] == {"5": DUR}
    assert loaded.streamdetails["shows"] == {"5": SD}


def test_shared_load_uses_local_entries_for_shows_the_database_lacks(files):
    files["duration"] = _json({"5": dict(DUR), "6": dict(DUR, title="Six")})
    files["streamdetails"] = _json({"6": dict(SD)})
    db = _db({5: dict(DUR)})

    loaded = load_analysis_caches(db)

    assert set(loaded.duration["shows"]) == {"5", "6"}
    assert loaded.streamdetails["shows"] == {"6": SD}
    # Nothing is written while loading: only the refreshed, pruned cache
    # may go to the database.
    db.write_cache_rows.assert_not_called()


def test_save_seeds_only_shows_still_in_the_refreshed_cache(files):
    files["duration"] = _json({"6": dict(DUR), "9": dict(DUR, title="Gone")})
    files["streamdetails"] = _json({"6": dict(SD), "9": dict(SD)})
    db = _db()
    loaded = load_analysis_caches(db)
    # Show 9 left the library: the refresh's pruned cache no longer has it.
    duration = {"version": 1, "shows": {"6": dict(DUR)}}
    streamdetails = {"version": 1, "shows": {"6": dict(SD)}}

    save_analysis_caches(db, loaded, duration, set(), streamdetails, set())

    seeded = {c.args[0]: c.args[1] for c in db.write_cache_rows.call_args_list
              if c.kwargs.get("only_missing")}
    assert set(seeded["duration_cache"]) == {6}
    assert set(seeded["streamdetails_cache"]) == {6}


def test_invalid_database_row_is_repaired_by_upsert(files):
    files["duration"] = _json({"5": dict(DUR)})
    db = _db({5: dict(DUR, median_seconds="bad")})
    loaded = load_analysis_caches(db)
    assert loaded.duration["shows"] == {"5": DUR}

    save_analysis_caches(db, loaded, loaded.duration, set(),
                         loaded.streamdetails, set())

    upserts = [c for c in db.write_cache_rows.call_args_list
               if not c.kwargs.get("only_missing")]
    assert [(c.args[0], set(c.args[1])) for c in upserts] == [("duration_cache", {5})]


def test_invalid_local_entries_are_not_used_or_seeded(files):
    files["duration"] = _json({"6": dict(DUR, median_seconds="900"), "x": dict(DUR)})
    db = _db()
    loaded = load_analysis_caches(db)
    assert loaded.duration["shows"] == {}
    save_analysis_caches(db, loaded, loaded.duration, set(), loaded.streamdetails, set())
    db.write_cache_rows.assert_not_called()


def test_database_error_on_load_falls_back_to_json(files):
    files["duration"] = _json({"5": dict(DUR)})
    db = _db()
    db.get_cache_rows.side_effect = RuntimeError("gone")
    loaded = load_analysis_caches(db)
    assert loaded.shared is False
    assert loaded.duration["shows"] == {"5": DUR}


def test_shared_save_writes_only_changed_shows(files):
    db = _db({5: dict(DUR), 6: dict(DUR)}, {5: dict(SD), 6: dict(SD)})
    loaded = load_analysis_caches(db)
    db.write_cache_rows.reset_mock()

    save_analysis_caches(db, loaded, loaded.duration, {6},
                         loaded.streamdetails, {5})

    sent = {c.args[0]: c.args[1] for c in db.write_cache_rows.call_args_list}
    assert set(sent["duration_cache"]) == {6}
    assert set(sent["streamdetails_cache"]) == {5}


def test_shared_save_never_raises(files):
    db = _db({5: dict(DUR)}, {5: dict(SD)})
    loaded = load_analysis_caches(db)
    db.write_cache_rows.side_effect = RuntimeError("gone")
    save_analysis_caches(db, loaded, loaded.duration, {5},
                         loaded.streamdetails, {5})
    # The local mirror is still written.
    files["save_duration"].assert_called_once()
    files["save_streamdetails"].assert_called_once()


def test_mirror_is_written_when_the_database_held_more_than_the_file(files):
    db = _db({5: dict(DUR)}, {5: dict(SD)})
    loaded = load_analysis_caches(db)
    save_analysis_caches(db, loaded, loaded.duration, set(),
                         loaded.streamdetails, set())
    files["save_duration"].assert_called_once_with(loaded.duration)
    files["save_streamdetails"].assert_called_once_with(loaded.streamdetails)


def test_mirror_not_rewritten_when_unchanged(files):
    files["duration"] = _json({"5": dict(DUR)})
    files["streamdetails"] = _json({"5": dict(SD)})
    db = _db({5: dict(DUR)}, {5: dict(SD)})
    loaded = load_analysis_caches(db)
    save_analysis_caches(db, loaded, loaded.duration, set(),
                         loaded.streamdetails, set())
    files["save_duration"].assert_not_called()
    files["save_streamdetails"].assert_not_called()


@pytest.mark.parametrize("bad", [
    {"median_seconds": "900"},
    {"median_seconds": 10**9},
    {"median_seconds": -1},
    {"episode_count": True},
    {"episode_count": 100001},
    None,
])
def test_invalid_duration_rows_are_dropped(bad):
    row = None if bad is None else dict(DUR, **bad)
    assert valid_duration_row(row) is None


def test_duration_row_with_bad_title_keeps_row_with_blank_title():
    assert valid_duration_row(dict(DUR, title="a\udcffb"))["title"] == ""
    assert valid_duration_row(dict(DUR, title="t" * 256))["title"] == ""
    assert valid_duration_row(dict(DUR, title="t" * 100))["title"] == "t" * 100


@pytest.mark.parametrize("bad", [
    {"episode_count": "10"},
    {"episodes": [EP]},
    {"episodes": None},
    {"episodes": {str(i): dict(EP) for i in range(20001)}},
])
def test_invalid_streamdetails_rows_are_dropped(bad):
    assert valid_streamdetails_row(dict(SD, **bad)) is None


@pytest.mark.parametrize("bad_episode", [
    {"channels": 99},
    {"duration": 646170},
    {"video_codec": "x" * 64},
    {"audio_codec": 5},
    {"subtitles": "eng"},
    {"subtitles": ["e\udcff"]},
    {"subtitles": ["eng"] * 101},
])
def test_an_invalid_episode_is_dropped_and_the_row_kept(bad_episode):
    row = dict(SD, episodes={"1001": dict(EP), "1002": dict(EP, **bad_episode)})
    assert valid_streamdetails_row(row)["episodes"] == {"1001": EP}


def test_episode_key_must_be_an_id():
    row = dict(SD, episodes={"1001": dict(EP), "abc": dict(EP)})
    assert valid_streamdetails_row(row)["episodes"] == {"1001": EP}


def test_float_durations_are_accepted():
    assert valid_duration_row(dict(DUR, median_seconds=2580.0)) is not None
    row = dict(SD, episodes={"1001": dict(EP, duration=2640.5)})
    assert valid_streamdetails_row(row)["episodes"]["1001"]["duration"] == 2640.5


def test_matching_counts_reuse_local_payloads_without_reading_them(files):
    files["streamdetails"] = _json({"5": dict(SD), "6": dict(SD, episode_count=3)})
    db = _db(None, {5: dict(SD, episodes={"1001": dict(EP, duration=1)}),
                    6: dict(SD), 7: dict(SD)})

    loaded = load_analysis_caches(db)

    # Show 5 matches by count: the local payload is used and not re-read.
    assert loaded.streamdetails["shows"]["5"] == SD
    # Show 6 differs by count and show 7 is missing locally: both read.
    assert loaded.streamdetails["shows"]["6"] == SD
    assert loaded.streamdetails["shows"]["7"] == SD
    fetched = [c for c in db.get_cache_rows.call_args_list
               if c.args[0] == "streamdetails_cache"]
    assert len(fetched) == 1
    assert sorted(fetched[0].kwargs["show_ids"]) == [6, 7]


def test_warm_box_reads_no_streamdetails_payloads(files):
    files["streamdetails"] = _json({"5": dict(SD)})
    db = _db(None, {5: dict(SD)})
    load_analysis_caches(db)
    assert not [c for c in db.get_cache_rows.call_args_list
                if c.args[0] == "streamdetails_cache"]
