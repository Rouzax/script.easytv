"""Library monitor callbacks log a failure instead of raising into Kodi."""
from __future__ import annotations

from unittest.mock import MagicMock

from resources.lib.service.library_monitor import LibraryMonitor


def _monitor(**callbacks):
    defaults = dict(
        window=MagicMock(),
        on_settings_changed=MagicMock(),
        get_random_order_shows=MagicMock(return_value=[]),
        on_refresh_show=MagicMock(),
        on_playing_episode_watched=MagicMock(),
        logger=MagicMock(),
    )
    defaults.update(callbacks)
    return LibraryMonitor(**defaults)


def test_a_failing_settings_reload_is_logged_not_raised():
    monitor = _monitor(on_settings_changed=MagicMock(side_effect=RuntimeError("bad")))
    monitor.onSettingsChanged()
    log = monitor._log.exception.call_args
    assert log.kwargs["event"] == "settings.reload_error"


def test_a_failing_notification_handler_is_logged_not_raised():
    monitor = _monitor()
    monitor._handle_notification = MagicMock(side_effect=RuntimeError("bad"))
    monitor.onNotification("xbmc", "VideoLibrary.OnUpdate", "{}")
    log = monitor._log.exception.call_args
    assert log.kwargs["event"] == "library.notification_error"
    assert log.kwargs["method"] == "VideoLibrary.OnUpdate"


def test_notifications_still_reach_the_handler():
    monitor = _monitor()
    monitor._handle_notification = MagicMock()
    monitor.onNotification("xbmc", "VideoLibrary.OnUpdate", "{}")
    monitor._handle_notification.assert_called_once_with("VideoLibrary.OnUpdate", "{}")
