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

    def clearProperty(self, key):
        self.props.pop(key, None)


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


class _CountingWindow(_Window):
    def __init__(self):
        super().__init__()
        self.writes = []

    def setProperty(self, key, value):
        self.writes.append(key)
        super().setProperty(key, value)


class TestUnchangedShowsAreNotRewritten:
    """A refresh rewrites a show's properties only when a value changed.

    Each property write waits on Kodi's GUI lock; on a busy box that makes a
    full rewrite of every show take tens of seconds.
    """

    def _tracker(self, mocker, window):
        from resources.lib.service.episode_tracker import EpisodeTracker
        mocker.patch("resources.lib.service.episode_tracker.is_abort_requested",
                     return_value=False)
        mocker.patch("resources.lib.service.episode_tracker.service_heartbeat")
        storage = mocker.MagicMock()
        mocker.patch("resources.lib.service.episode_tracker.get_storage",
                     return_value=storage)
        return EpisodeTracker(window, logger=mocker.MagicMock()), storage

    def _cache(self, tracker, ep=None, **kwargs):
        return tracker.cache_next_episode(
            101, 5, [101], [], 1, 0, quiet=True, ep_data=dict(ep or _EP), **kwargs)

    def _episode_writes(self, window):
        return [k for k in window.writes
                if k.startswith("EasyTV.5.") and not k.endswith(".EpRuntime")]

    def test_same_values_are_not_written_again(self, mocker):
        window = _CountingWindow()
        tracker, _ = self._tracker(mocker, window)
        assert self._cache(tracker) is True
        window.writes.clear()

        assert self._cache(tracker) is False

        assert self._episode_writes(window) == []

    def test_a_changed_value_rewrites_the_show(self, mocker):
        window = _CountingWindow()
        tracker, _ = self._tracker(mocker, window)
        self._cache(tracker)
        window.writes.clear()

        self._cache(tracker, ep=dict(_EP, resume={"position": 60, "total": 600}))

        assert window.props["EasyTV.5.Resume"] == "true"
        assert "EasyTV.5.Title" in window.writes

    def test_a_value_written_elsewhere_makes_the_next_refresh_rewrite(self, mocker):
        from resources.lib.constants import PROP_WRITE_SIGNATURE
        window = _CountingWindow()
        tracker, _ = self._tracker(mocker, window)
        self._cache(tracker)
        window.props["EasyTV.5.EpisodeID"] = "999"
        window.clearProperty(f"EasyTV.5.{PROP_WRITE_SIGNATURE}")

        self._cache(tracker)

        assert window.props["EasyTV.5.EpisodeID"] == "101"

    def test_episode_runtime_is_always_written(self, mocker):
        window = _CountingWindow()
        tracker, _ = self._tracker(mocker, window)
        self._cache(tracker)
        window.writes.clear()

        self._cache(tracker)

        assert window.writes == ["EasyTV.5.EpRuntime"]

    def test_unchanged_show_still_updates_playlists_and_storage(self, mocker):
        window = _CountingWindow()
        tracker, storage = self._tracker(mocker, window)
        playlist = mocker.MagicMock()
        tracker._on_update_smartplaylist = playlist
        self._cache(tracker)
        playlist.reset_mock()
        storage.reset_mock()

        self._cache(tracker)

        playlist.assert_called_once()
        storage.set_ondeck.assert_called_once()

    def test_write_through_does_not_rewrite_the_window_properties(self, mocker):
        window = _CountingWindow()
        tracker, storage = self._tracker(mocker, window)

        self._cache(tracker)

        assert storage.set_ondeck.call_args.kwargs == {"update_window": False}

    def test_transition_makes_the_next_refresh_rewrite(self, mocker):
        window = _CountingWindow()
        tracker, _ = self._tracker(mocker, window)
        self._cache(tracker)
        tracker.cache_next_episode(
            102, "temp", [102], [], 0, 1, quiet=True,
            ep_data=dict(_EP, episodeid=102, title="Second"))
        tracker.transition_to_next_episode(5)
        window.writes.clear()

        self._cache(tracker)

        assert window.props["EasyTV.5.Title"] == "Pilot"


class _OrderWindow(_CountingWindow):
    def __init__(self):
        super().__init__()
        self.ops = []

    def setProperty(self, key, value):
        self.ops.append(("set", key))
        super().setProperty(key, value)

    def clearProperty(self, key):
        self.ops.append(("clear", key))
        super().clearProperty(key)


class TestWriteSignatureOrdering:
    """Another process may write the same show while the tracker writes it.
    The tracker clears the signature before writing and sets it last, so a
    signature is never left over values it did not cover."""

    def test_signature_cleared_before_and_set_after_the_writes(self, mocker):
        window = _OrderWindow()
        tracker, _ = TestUnchangedShowsAreNotRewritten()._tracker(mocker, window)
        tracker.cache_next_episode(101, 5, [101], [], 1, 0, quiet=True,
                                   ep_data=dict(_EP))
        sig = "EasyTV.5.WriteSig"
        episode_ops = [op for op in window.ops
                       if op[1].startswith("EasyTV.5.")
                       and not op[1].endswith(".EpRuntime")]
        assert episode_ops[0] == ("clear", sig)
        assert episode_ops[-1] == ("set", sig)

    def test_nothing_cached_is_not_reported_as_unchanged(self, mocker):
        window = _OrderWindow()
        tracker, _ = TestUnchangedShowsAreNotRewritten()._tracker(mocker, window)
        mocker.patch("resources.lib.service.episode_tracker.is_abort_requested",
                     return_value=True)
        assert tracker.cache_next_episode(101, 5, [101], [], 1, 0, quiet=True,
                                          ep_data=dict(_EP)) is None


class TestArtworkOnlyWrittenWhenFetched:
    """The bulk episode query fetches no artwork. Writing '' for it blanked
    the poster and fanart Browse had cached, so they are left alone unless
    the episode data carries an 'art' entry."""

    def _tracker(self, mocker, window):
        return TestUnchangedShowsAreNotRewritten()._tracker(mocker, window)[0]

    def test_data_without_art_keeps_the_cached_artwork(self, mocker):
        window = _CountingWindow()
        window.props["EasyTV.5.Art(tvshow.poster)"] = "poster.jpg"
        window.props["EasyTV.5.Art(tvshow.fanart)"] = "fanart.jpg"
        ep = {k: v for k, v in _EP.items() if k != "art"}
        self._tracker(mocker, window).cache_next_episode(
            101, 5, [101], [], 1, 0, quiet=True, ep_data=ep)
        assert window.props["EasyTV.5.Art(tvshow.poster)"] == "poster.jpg"
        assert window.props["EasyTV.5.Art(tvshow.fanart)"] == "fanart.jpg"
        assert window.props["EasyTV.5.Title"] == "Pilot"

    def test_data_with_art_writes_it(self, mocker):
        window = _CountingWindow()
        window.props["EasyTV.5.Art(tvshow.poster)"] = "old.jpg"
        ep = dict(_EP, art={"tvshow.poster": "new.jpg", "tvshow.fanart": "f.jpg"})
        self._tracker(mocker, window).cache_next_episode(
            101, 5, [101], [], 1, 0, quiet=True, ep_data=ep)
        assert window.props["EasyTV.5.Art(tvshow.poster)"] == "new.jpg"
        assert window.props["EasyTV.5.Art(tvshow.fanart)"] == "f.jpg"
