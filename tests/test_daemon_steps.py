"""One failing step of the service tick must not stop the others."""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from resources.lib.service import daemon as daemon_mod
from tests.test_scan_cooldown import _make_daemon


@pytest.fixture
def daemon(monkeypatch):
    d = _make_daemon()
    d._check_shared_db_sync = MagicMock()
    d._process_force_sync = MagicMock()
    d._process_sync_pending_shows = MagicMock()
    d._process_episode_playback = MagicMock()
    d._check_playback_position = MagicMock()
    d._handle_playback_abandoned = MagicMock()
    d._window.getProperty.return_value = ''
    d._random_pick_recorder = MagicMock()
    monkeypatch.setattr(daemon_mod.xbmc, "Player", lambda: MagicMock(isPlayingVideo=lambda: False))
    return d


def _playing(d, show_id=7):
    d._player._playing_showid = show_id
    d._state.shows_with_next_episodes = [show_id]
    d._state.target = True
    d._current_show_id = show_id


def test_a_failing_early_step_does_not_skip_playback_tracking(daemon):
    daemon._process_force_sync.side_effect = RuntimeError("db down")
    _playing(daemon)

    daemon._process_events()

    daemon._process_sync_pending_shows.assert_called_once()
    daemon._process_episode_playback.assert_called_once()
    daemon._check_playback_position.assert_called_once()
    daemon._handle_playback_abandoned.assert_called_once()


def test_per_cycle_state_is_reset_even_when_a_step_fails(daemon):
    daemon._process_episode_playback.side_effect = RuntimeError("boom")
    _playing(daemon)
    daemon._is_random_show = True

    daemon._process_events()

    assert daemon._player._playing_showid is False
    assert daemon._is_random_show is False


def _exception_logs(d, step):
    return [c for c in d._log.exception.call_args_list
            if c.kwargs.get("step") == step]


def test_a_repeating_failure_is_logged_once_per_interval(daemon, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(daemon_mod.time, "monotonic", lambda: clock[0])
    daemon._check_shared_db_sync.side_effect = RuntimeError("db down")

    for _ in range(50):        # five seconds of ticks
        daemon._process_events()
        clock[0] += 0.1
    assert len(_exception_logs(daemon, "shared_db_sync")) == 1

    clock[0] += daemon_mod.STEP_ERROR_LOG_INTERVAL_S
    daemon._process_events()
    logs = _exception_logs(daemon, "shared_db_sync")
    assert len(logs) == 2
    assert logs[1].kwargs["suppressed"] == 49


def test_each_step_has_its_own_log_interval(daemon, monkeypatch):
    monkeypatch.setattr(daemon_mod.time, "monotonic", lambda: 1000.0)
    daemon._check_shared_db_sync.side_effect = RuntimeError("a")
    daemon._process_force_sync.side_effect = RuntimeError("b")

    daemon._process_events()
    daemon._process_events()

    assert len(_exception_logs(daemon, "shared_db_sync")) == 1
    assert len(_exception_logs(daemon, "force_sync")) == 1


def test_random_picks_are_recorded_last_each_tick(daemon, monkeypatch):
    # Last, so the file sees every pick this tick moved (refresh, reshuffle,
    # the switch to the next episode).
    daemon._settings.random_order_shows = [5, 9]
    steps = []
    run_step = daemon._run_step
    monkeypatch.setattr(daemon, "_run_step",
                        lambda name, fn: (steps.append(name), run_step(name, fn)))

    daemon._process_events()

    assert steps[-1] == "random_picks"
    daemon._random_pick_recorder.record.assert_called_once_with([5, 9])


def test_a_shuffle_signal_does_not_move_random_order_picks(daemon):
    # An older clone still sets this property; the pick must stay.
    props = {
        "EasyTV.random_order_shuffle": "true",
        "EasyTV.5.ondeck_list": "[11, 12]",
        "EasyTV.5.offdeck_list": "[13]",
        "EasyTV.5.EpisodeID": "11",
        "EasyTV.5.CountWatchedEps": "0",
        "EasyTV.5.CountUnwatchedEps": "3",
    }
    daemon._window.getProperty.side_effect = lambda key: props.get(key, "")
    daemon._settings.random_order_shows = [5]
    daemon._episode_tracker = MagicMock()

    daemon._process_events()

    daemon._episode_tracker.cache_next_episode.assert_not_called()


def test_every_tick_gives_the_copy_updater_a_turn(daemon):
    daemon._clone_updater = MagicMock()
    daemon._process_events()
    daemon._clone_updater.tick.assert_called_once()


def test_the_daemon_builds_its_copy_updater_for_its_own_version():
    from resources.lib.service import clone_updater
    d = _make_daemon()
    d._addon = MagicMock()
    d._addon.getAddonInfo.return_value = "1.12.0"
    updater = d._make_clone_updater()
    assert isinstance(updater, clone_updater.CloneUpdater)
    assert updater.version == "1.12.0"
