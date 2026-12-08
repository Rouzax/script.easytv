"""Tests for episode tracker property constants."""
from resources.lib.service.episode_tracker import (
    EPISODE_PROPERTIES,
    PROP_DURATION,
    PROP_EP_RUNTIME,
)


class TestEpRuntimeProperty:
    def test_ep_runtime_constant_exists(self):
        assert PROP_EP_RUNTIME == "EpRuntime"

    def test_ep_runtime_in_episode_properties(self):
        assert PROP_EP_RUNTIME in EPISODE_PROPERTIES

    def test_duration_not_in_episode_properties(self):
        """Median duration is show-level, must NOT transition with episodes."""
        assert PROP_DURATION not in EPISODE_PROPERTIES


class _Window:
    def __init__(self):
        self.props = {}

    def getProperty(self, key):
        return self.props.get(key, "")

    def setProperty(self, key, value):
        self.props[key] = value


_EP = {
    "episodeid": 101, "episode": 1, "season": 1, "title": "Pilot",
    "showtitle": "Show", "file": "/tv/s01e01.mkv", "firstaired": "",
    "plot": "", "resume": {"position": 0, "total": 0}, "art": {}, "runtime": 0,
}


class TestCacheNextEpisodeWriteThrough:
    def _cache(self, mocker, **kwargs):
        from resources.lib.service.episode_tracker import EpisodeTracker
        mocker.patch("resources.lib.service.episode_tracker.is_abort_requested",
                     return_value=False)
        mocker.patch("resources.lib.service.episode_tracker.service_heartbeat")
        storage = mocker.MagicMock()
        mocker.patch("resources.lib.service.episode_tracker.get_storage",
                     return_value=storage)
        window = _Window()
        EpisodeTracker(window, logger=mocker.MagicMock()).cache_next_episode(
            101, 5, [101], [], 1, 0, quiet=True, ep_data=dict(_EP), **kwargs)
        return window, storage

    def test_writes_through_by_default(self, mocker):
        _, storage = self._cache(mocker)
        storage.set_ondeck.assert_called_once()

    def test_without_write_through_skips_storage_but_sets_properties(self, mocker):
        window, storage = self._cache(mocker, write_through=False)
        storage.set_ondeck.assert_not_called()
        assert window.props["EasyTV.5.EpisodeID"] == "101"
