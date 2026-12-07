"""Tests for 3-state premiere filtering logic in random_player.py."""
import pytest

from resources.lib.constants import PREMIERE_MIX_IN, PREMIERE_ONLY, PREMIERE_SKIP
from resources.lib.playback.random_player import (
    RandomPlaylistConfig,
    _check_premiere_exclusion,
    _remove_candidate,
)


@pytest.fixture
def patch_window(mocker):
    """Patch WINDOW.getProperty to return controlled episode numbers."""
    mock_window = mocker.patch(
        'resources.lib.playback.random_player.WINDOW'
    )

    def setup(episode_map, resume_map=None):
        """Set up episode_no (and optional resume) values for show IDs.

        Args:
            episode_map: dict of show_id -> episode_no string (e.g. {1: 's01e01'})
            resume_map: optional dict of show_id -> resume string ('true'/'false').
                Unset show IDs return '' for their Resume prop.
        """
        resumes = resume_map or {}

        def get_prop(key):
            for show_id, ep_no in episode_map.items():
                if key == f"EasyTV.{show_id}.EpisodeNo":
                    return ep_no
            for show_id, resume in resumes.items():
                if key == f"EasyTV.{show_id}.Resume":
                    return resume
            return ''
        mock_window.getProperty.side_effect = get_prop

    return setup


class TestRemoveCandidate:
    def test_removes_existing_tag(self):
        candidates = ['t1', 't2', 't3']
        result = _remove_candidate(2, candidates)
        assert result is True
        assert candidates == ['t1', 't3']

    def test_missing_tag_returns_true(self):
        candidates = ['t1', 't3']
        result = _remove_candidate(2, candidates)
        assert result is True
        assert candidates == ['t1', 't3']


class TestCheckPremiereExclusionMixIn:
    """Both settings MIX_IN — nothing should be filtered."""

    def test_both_mixin_fast_path(self, patch_window):
        patch_window({1: 's01e01'})
        config = RandomPlaylistConfig(premieres=PREMIERE_MIX_IN, season_premieres=PREMIERE_MIX_IN)
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is False
        assert candidates == ['t1']

    def test_both_mixin_regular_episode(self, patch_window):
        patch_window({1: 's02e05'})
        config = RandomPlaylistConfig(premieres=PREMIERE_MIX_IN, season_premieres=PREMIERE_MIX_IN)
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is False


class TestCheckPremiereExclusionSkip:
    """SKIP mode — exclude that premiere type, keep others."""

    def test_skip_series_excludes_s01e01(self, patch_window):
        patch_window({1: 's01e01'})
        config = RandomPlaylistConfig(premieres=PREMIERE_SKIP, season_premieres=PREMIERE_MIX_IN)
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is True
        assert candidates == []

    def test_skip_series_keeps_season_premiere(self, patch_window):
        patch_window({1: 's02e01'})
        config = RandomPlaylistConfig(premieres=PREMIERE_SKIP, season_premieres=PREMIERE_MIX_IN)
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is False
        assert candidates == ['t1']

    def test_skip_series_keeps_regular(self, patch_window):
        patch_window({1: 's02e05'})
        config = RandomPlaylistConfig(premieres=PREMIERE_SKIP, season_premieres=PREMIERE_MIX_IN)
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is False

    def test_skip_season_excludes_s02e01(self, patch_window):
        patch_window({1: 's02e01'})
        config = RandomPlaylistConfig(premieres=PREMIERE_MIX_IN, season_premieres=PREMIERE_SKIP)
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is True
        assert candidates == []

    def test_skip_season_keeps_series_premiere(self, patch_window):
        patch_window({1: 's01e01'})
        config = RandomPlaylistConfig(premieres=PREMIERE_MIX_IN, season_premieres=PREMIERE_SKIP)
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is False
        assert candidates == ['t1']

    def test_skip_season_keeps_regular(self, patch_window):
        patch_window({1: 's03e05'})
        config = RandomPlaylistConfig(premieres=PREMIERE_MIX_IN, season_premieres=PREMIERE_SKIP)
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is False


class TestCheckPremiereExclusionOnly:
    """ONLY mode — non-premieres excluded, SKIP type also excluded."""

    def test_series_only_keeps_s01e01(self, patch_window):
        patch_window({1: 's01e01'})
        config = RandomPlaylistConfig(premieres=PREMIERE_ONLY, season_premieres=PREMIERE_MIX_IN)
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is False
        assert candidates == ['t1']

    def test_series_only_keeps_season_premiere(self, patch_window):
        """Season=MIX_IN with series=ONLY → all premieres included."""
        patch_window({1: 's02e01'})
        config = RandomPlaylistConfig(premieres=PREMIERE_ONLY, season_premieres=PREMIERE_MIX_IN)
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is False

    def test_series_only_excludes_regular(self, patch_window):
        patch_window({1: 's02e05'})
        config = RandomPlaylistConfig(premieres=PREMIERE_ONLY, season_premieres=PREMIERE_MIX_IN)
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is True
        assert candidates == []

    def test_series_only_season_skip_excludes_season_premiere(self, patch_window):
        patch_window({1: 's02e01'})
        config = RandomPlaylistConfig(premieres=PREMIERE_ONLY, season_premieres=PREMIERE_SKIP)
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is True

    def test_series_only_season_skip_keeps_series_premiere(self, patch_window):
        patch_window({1: 's01e01'})
        config = RandomPlaylistConfig(premieres=PREMIERE_ONLY, season_premieres=PREMIERE_SKIP)
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is False

    def test_season_only_keeps_season_premiere(self, patch_window):
        patch_window({1: 's03e01'})
        config = RandomPlaylistConfig(premieres=PREMIERE_MIX_IN, season_premieres=PREMIERE_ONLY)
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is False

    def test_season_only_keeps_series_premiere(self, patch_window):
        """Series=MIX_IN with season=ONLY → all premieres included."""
        patch_window({1: 's01e01'})
        config = RandomPlaylistConfig(premieres=PREMIERE_MIX_IN, season_premieres=PREMIERE_ONLY)
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is False

    def test_season_only_excludes_regular(self, patch_window):
        patch_window({1: 's03e05'})
        config = RandomPlaylistConfig(premieres=PREMIERE_MIX_IN, season_premieres=PREMIERE_ONLY)
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is True

    def test_season_only_series_skip_excludes_series_premiere(self, patch_window):
        patch_window({1: 's01e01'})
        config = RandomPlaylistConfig(premieres=PREMIERE_SKIP, season_premieres=PREMIERE_ONLY)
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is True

    def test_both_only_keeps_all_premieres(self, patch_window):
        patch_window({1: 's01e01', 2: 's03e01'})
        config = RandomPlaylistConfig(premieres=PREMIERE_ONLY, season_premieres=PREMIERE_ONLY)
        candidates = ['t1', 't2']
        assert _check_premiere_exclusion(1, candidates, config) is False
        assert _check_premiere_exclusion(2, candidates, config) is False
        assert candidates == ['t1', 't2']

    def test_both_only_excludes_regular(self, patch_window):
        patch_window({1: 's02e05'})
        config = RandomPlaylistConfig(premieres=PREMIERE_ONLY, season_premieres=PREMIERE_ONLY)
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is True
        assert candidates == []


class TestCheckPremiereExclusionEdgeCases:
    """Edge cases: missing/unparseable episode data."""

    def test_no_episode_data_mixin(self, patch_window):
        patch_window({})  # No data for show 1
        config = RandomPlaylistConfig(premieres=PREMIERE_MIX_IN, season_premieres=PREMIERE_MIX_IN)
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is False

    def test_no_episode_data_only_mode(self, patch_window):
        patch_window({})
        config = RandomPlaylistConfig(premieres=PREMIERE_ONLY, season_premieres=PREMIERE_MIX_IN)
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is True
        assert candidates == []

    def test_unparseable_episode_mixin(self, patch_window):
        patch_window({1: 'invalid'})
        config = RandomPlaylistConfig(premieres=PREMIERE_SKIP, season_premieres=PREMIERE_MIX_IN)
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is False

    def test_unparseable_episode_only_mode(self, patch_window):
        patch_window({1: 'invalid'})
        config = RandomPlaylistConfig(premieres=PREMIERE_ONLY, season_premieres=PREMIERE_MIX_IN)
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is True


class TestCheckPremiereExclusionResumeOverride:
    """In-progress premieres (Resume=='true') are always kept, mirroring
    browse_mode.should_include. The user has started the show, so the
    premiere SKIP/ONLY filter must not drop it."""

    def test_skip_series_keeps_inprogress_series_premiere(self, patch_window):
        # The reported bug: started S01E01 (resume point) under premieres=SKIP
        # must NOT be excluded, and must stay in the candidate list.
        patch_window({1: 's01e01'}, resume_map={1: 'true'})
        config = RandomPlaylistConfig(
            premieres=PREMIERE_SKIP, season_premieres=PREMIERE_MIX_IN
        )
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is False
        assert candidates == ['t1']

    def test_skip_series_excludes_not_inprogress_premiere(self, patch_window):
        # Contrast: same premiere, not in progress -> still excluded under SKIP.
        patch_window({1: 's01e01'}, resume_map={1: 'false'})
        config = RandomPlaylistConfig(
            premieres=PREMIERE_SKIP, season_premieres=PREMIERE_MIX_IN
        )
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is True
        assert candidates == []

    def test_skip_season_keeps_inprogress_season_premiere(self, patch_window):
        # In-progress SxxE01 under season_premieres=SKIP is kept too.
        patch_window({1: 's02e01'}, resume_map={1: 'true'})
        config = RandomPlaylistConfig(
            premieres=PREMIERE_MIX_IN, season_premieres=PREMIERE_SKIP
        )
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is False
        assert candidates == ['t1']


class TestOnlyModeRespectsPremiereType:
    """Random-path parity with browse_mode.should_include_show.

    The in-progress override must not admit a premiere of the excluded type.
    """

    def test_season_only_excludes_in_progress_series_premiere(self, patch_window):
        patch_window({1: 's01e01'}, {1: 'true'})
        config = RandomPlaylistConfig(
            premieres=PREMIERE_SKIP, season_premieres=PREMIERE_ONLY
        )
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is True
        assert candidates == []

    def test_series_only_excludes_in_progress_season_premiere(self, patch_window):
        patch_window({1: 's02e01'}, {1: 'true'})
        config = RandomPlaylistConfig(
            premieres=PREMIERE_ONLY, season_premieres=PREMIERE_SKIP
        )
        candidates = ['t1']
        assert _check_premiere_exclusion(1, candidates, config) is True
        assert candidates == []

    def test_season_only_keeps_in_progress_season_premiere(self, patch_window):
        patch_window({1: 's02e01'}, {1: 'true'})
        config = RandomPlaylistConfig(
            premieres=PREMIERE_SKIP, season_premieres=PREMIERE_ONLY
        )
        assert _check_premiere_exclusion(1, ['t1'], config) is False

    def test_series_only_keeps_in_progress_series_premiere(self, patch_window):
        patch_window({1: 's01e01'}, {1: 'true'})
        config = RandomPlaylistConfig(
            premieres=PREMIERE_ONLY, season_premieres=PREMIERE_SKIP
        )
        assert _check_premiere_exclusion(1, ['t1'], config) is False

    def test_skip_mode_override_is_unchanged(self, patch_window):
        patch_window({1: 's01e01'}, {1: 'true'})
        config = RandomPlaylistConfig(
            premieres=PREMIERE_SKIP, season_premieres=PREMIERE_SKIP
        )
        assert _check_premiere_exclusion(1, ['t1'], config) is False


class TestInProgressSetDrivesTheRandomCarveOut:
    """Random's in-progress carve-out must read Kodi's live in-progress set.

    It mirrored Browse by reading EasyTV.{id}.Resume, a cached value a peer's
    partial watch leaves stale: the bookmark moves while the on-deck episode
    does not, so nothing invalidates it. Browse now asks Kodi directly, and
    Random must match or the same part-watched premiere that stays visible in
    Browse still vanishes from a random playlist.
    """

    def test_in_progress_premiere_kept_despite_stale_property(self, patch_window):
        patch_window({1: 's01e01'}, resume_map={1: 'false'})  # stale cache
        config = RandomPlaylistConfig(
            premieres=PREMIERE_SKIP, season_premieres=PREMIERE_SKIP
        )
        candidates = ['t1']

        excluded = _check_premiere_exclusion(
            1, candidates, config, inprogress_ids={501}, ondeck_ids={1: 501}
        )

        assert excluded is False
        assert candidates == ['t1']

    def test_premiere_excluded_when_not_actually_in_progress(self, patch_window):
        patch_window({1: 's01e01'}, resume_map={1: 'true'})  # stale cache
        config = RandomPlaylistConfig(
            premieres=PREMIERE_SKIP, season_premieres=PREMIERE_SKIP
        )
        candidates = ['t1']

        excluded = _check_premiere_exclusion(
            1, candidates, config, inprogress_ids=set(), ondeck_ids={1: 501}
        )

        assert excluded is True

    def test_falls_back_to_the_property_without_a_set(self, patch_window):
        """Callers that pass no set keep the previous behaviour."""
        patch_window({1: 's01e01'}, resume_map={1: 'true'})
        config = RandomPlaylistConfig(
            premieres=PREMIERE_SKIP, season_premieres=PREMIERE_SKIP
        )

        assert _check_premiere_exclusion(1, ['t1'], config) is False


class TestServedInProgressEpisodeIsJudged:
    """The filter judges the episode actually queued, not the on-deck one.

    The start-partials path serves a show's part-watched episode, which for a
    random-order show is usually not the on-deck pick. Reading the on-deck
    EpisodeNo there drops a part-watched regular episode under Skip whenever
    the on-deck pick happens to be a premiere, and lets a part-watched regular
    episode into a premieres-only list.
    """

    def test_skip_keeps_served_regular_episode_behind_premiere_ondeck(self, patch_window):
        patch_window({1: 's01e01'})
        config = RandomPlaylistConfig(premieres=PREMIERE_SKIP, season_premieres=PREMIERE_SKIP)
        candidates = ['t1']

        excluded = _check_premiere_exclusion(
            1, candidates, config, inprogress_ids=set(), ondeck_ids={1: 501},
            served_in_progress=(3, 4))

        assert excluded is False
        assert candidates == ['t1']

    def test_skip_keeps_served_in_progress_premiere(self, patch_window):
        # The served episode is part-watched by definition, so the documented
        # in-progress exception to Skip applies to it.
        patch_window({1: 's02e05'})
        config = RandomPlaylistConfig(premieres=PREMIERE_SKIP, season_premieres=PREMIERE_SKIP)

        assert _check_premiere_exclusion(
            1, ['t1'], config, inprogress_ids=set(), ondeck_ids={1: 501},
            served_in_progress=(1, 1)) is False

    def test_series_only_excludes_served_regular_episode(self, patch_window):
        patch_window({1: 's01e01'})
        config = RandomPlaylistConfig(premieres=PREMIERE_ONLY, season_premieres=PREMIERE_MIX_IN)
        candidates = ['t1']

        excluded = _check_premiere_exclusion(
            1, candidates, config, inprogress_ids=set(), ondeck_ids={1: 501},
            served_in_progress=(3, 4))

        assert excluded is True
        assert candidates == []

    def test_season_only_keeps_served_season_premiere(self, patch_window):
        patch_window({1: 's02e05'})
        config = RandomPlaylistConfig(premieres=PREMIERE_MIX_IN, season_premieres=PREMIERE_ONLY)

        assert _check_premiere_exclusion(
            1, ['t1'], config, served_in_progress=(2, 1)) is False

    def test_season_only_excludes_served_series_premiere_of_skipped_type(self, patch_window):
        patch_window({1: 's02e01'})
        config = RandomPlaylistConfig(premieres=PREMIERE_SKIP, season_premieres=PREMIERE_ONLY)

        assert _check_premiere_exclusion(
            1, ['t1'], config, served_in_progress=(1, 1)) is True

    def test_without_served_episode_the_ondeck_one_is_judged(self, patch_window):
        patch_window({1: 's01e01'})
        config = RandomPlaylistConfig(premieres=PREMIERE_SKIP, season_premieres=PREMIERE_MIX_IN)

        assert _check_premiere_exclusion(
            1, ['t1'], config, inprogress_ids=set(), ondeck_ids={1: 501}) is True
