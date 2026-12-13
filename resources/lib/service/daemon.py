#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
#  Copyright (C) 2024-2026 Rouzax
#
#  SPDX-License-Identifier: GPL-3.0-or-later
#  See LICENSE.txt for more information.
#

"""
EasyTV Service Daemon.

Main service controller that orchestrates all service components:
- EpisodeTracker: Manages episode state in window properties
- LibraryMonitor: Handles Kodi library and settings changes
- PlaybackMonitor: Tracks playback events and prompts
- Settings: Loads and applies addon configuration

The daemon runs continuously in the background, processing events
and maintaining the episode tracking state until Kodi shuts down.

Extracted from service.py as part of modularization.

Logging:
    Logger: 'daemon' (passed from service.py) or 'service' (fallback)
    Key events:
        - service.init (INFO): Daemon initialization started
        - service.library_ready (INFO): Initial library scan complete
        - service.library_empty (INFO): No shows found after retries
        - service.loop_start (INFO): Main loop started
        - service.loop_stop (INFO): Main loop ended
        - service.event_error (ERROR): Unhandled error in event processing
        - service.step_error (ERROR): One tick step failed; the rest of the tick
            ran. Repeats log once per STEP_ERROR_LOG_INTERVAL_S with a
            suppressed count
        - icon.restored (INFO): Custom icon restored after addon upgrade
        - icon.restore_failed (WARNING): Custom icon backup missing
        - settings.threshold (INFO): Watched threshold configured
        - settings.database (DEBUG): Kodi video database backend (shared/local)
        - settings.load (INFO): Settings loaded
        - settings_sync.create_error (ERROR): Settings sync could not start; the
            service runs without it
        - playback.fallback (WARNING): Episode not found in expected list
        - playback.watched_fallback (DEBUG): Watched notification completed tracking
            before position check could catch the threshold
        - shareddb.preload_error (WARNING): Shared DB preload failed during bulk refresh
        - next.pick (DEBUG): Next episode selected
        - library.refresh (DEBUG): Show episodes refreshed
    
    Timing events (DEBUG):
        - bulk_refresh: Startup/rescan with all shows
            Phases: show_query_ms, episode_query_ms, processing_ms,
                    duration_compare_ms, duration_calc_ms, duration_save_ms, playlists_ms
            Example: bulk_refresh completed | duration_ms=2500, show_count=277,
                     show_query_ms=50, episode_query_ms=1900, processing_ms=400,
                     duration_compare_ms=10, duration_calc_ms=100, duration_save_ms=10, playlists_ms=30
            Note: duration_calc_ms is low when most shows are cached; higher on first run.
        - show_refresh: Single show refresh (playback tracking)
            Phases: show_query_ms, episode_query_ms, processing_ms
            Example: show_refresh completed | duration_ms=45, show_count=1,
                     show_query_ms=10, episode_query_ms=20, processing_ms=15
    
    See LOGGING.md for full guidelines.
"""
from __future__ import annotations

import ast
import contextlib
import filecmp
import json
import os
import random
import time
from dataclasses import dataclass, field
from typing import (
    Any,
    Callable,
    Dict,
    List,
    Optional,
    Set,
    Tuple,
    Union,
    cast,
)

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from resources.lib.constants import (
    CLONE_WATCH_INTERVAL_TICKS,
    CUSTOM_ICON_BACKUP,
    DAEMON_LOOP_SLEEP_MS,
    # Database startup timing
    DB_STARTUP_CHECK_INTERVAL_MS,
    DB_STARTUP_MAX_RETRIES,
    EPISODE_INITIAL_VALUE,
    FIRST_REGULAR_SEASON,
    INITIAL_LOOP_LIMIT,
    KODI_HOME_WINDOW_ID,
    NOTIFICATION_DURATION_MS,
    # Smart playlist format version
    PLAYLIST_FORMAT_VERSION,
    POSITION_CHECK_INTERVAL_TICKS,
    PROP_FORCE_SYNC,
    # Playlist continuation
    PROP_PLAYLIST_CONFIG,
    PROP_PLAYLIST_REGENERATE,
    PROP_PLAYLIST_RUNNING,
    PROP_SERVICE_PATH,
    # Service / system properties
    PROP_SERVICE_RUNNING,
    PROP_SHOWS_WITH_NEXT_EPISODES,
    PROP_SYNC_APPLYING,
    PROP_SYNC_BOX,
    PROP_SYNC_CHECKED,
    PROP_SYNC_CLONES,
    PROP_SYNC_CLONES_READY,
    PROP_SYNC_GROUPS,
    PROP_SYNC_PENDING_SHOWS,
    PROP_SYNC_STATE,
    PROP_SYNC_WAITING,
    PROP_VERSION,
    SETTING_MULTI_INSTANCE_SYNC,
    SETTINGS_SYNC_INTERVAL_TICKS,
    STEP_ERROR_LOG_INTERVAL_S,
    SYNC_CHECK_INTERVAL_TICKS,
    SYNC_STATE_FILENAME,
    TARGET_DETECTION_MAX_TICKS,
    TARGET_DETECTION_SLEEP_MS,
)
from resources.lib.data.cache_store import load_analysis_caches, save_analysis_caches
from resources.lib.data.clones import availability as clone_availability
from resources.lib.data.clones import clean_name
from resources.lib.data.clones import settings_mtime as clone_settings_mtime
from resources.lib.data.duration_cache import (
    build_updated_cache,
    calculate_median_duration,
    get_shows_needing_calculation,
)
from resources.lib.data.queries import (
    build_all_episodes_no_streamdetails_query,
    build_all_show_ids_query,
    build_episode_prompt_info_query,
    build_show_episodes_query,
    build_show_episodes_with_streamdetails_query,
    get_shows_by_lastplayed_query,
    get_unwatched_shows_query,
)
from resources.lib.data.random_picks import RandomPickRecorder, read_local_picks
from resources.lib.data.settings_sync import (
    GENRE_LIST_KEYS,
    GROUP_NAME_IDS,
    SHOW_DICT_KEYS,
    SYNCED_IDS,
    set_local_write_hook,
)
from resources.lib.data.shows import (
    extract_showids_from_playlist,
    fetch_show_episode_data,
    get_episode_sort_key,
    get_premiere_category,
    get_show_category,
    query_unwatched_show_ids,
)
from resources.lib.data.smart_playlists import (
    delete_easytv_playlists,
    discard_playlist_batch,
    flush_playlist_batch,
    is_batch_mode,
    load_playlist_format_version,
    remove_show_from_all_playlists,
    save_playlist_format_version,
    start_playlist_batch,
    update_show_in_playlists,
)
from resources.lib.data.storage import (
    SharedDatabaseStorage,
    get_storage,
    is_shared_storage,
    reset_storage,
)
from resources.lib.data.streamdetails_cache import (
    build_updated_streamdetails_cache,
    extract_episode_streamdetails,
    get_episode_duration,
    get_shows_needing_streamdetails,
)
from resources.lib.service.clone_updater import CloneUpdater, make_clone_updater
from resources.lib.service.episode_tracker import (
    PROP_DURATION,
    PROP_EP_RUNTIME,
    PROP_GENRE,
    EpisodeTracker,
)
from resources.lib.service.library_monitor import LibraryMonitor
from resources.lib.service.playback_monitor import PlaybackMonitor, PlaybackSettings
from resources.lib.service.settings import (
    ServiceSettings,
    init_display_settings,
    load_settings,
    validate_show_selections,
)
from resources.lib.service.shared_settings import SharedSettings
from resources.lib.utils import (
    StructuredLogger,
    get_bool_setting,
    get_ignore_percent_at_end,
    get_ignore_seconds_at_start,
    get_logger,
    get_playcount_minimum_percent,
    invalidate_icon_cache,
    is_shared_video_database,
    json_query,
    lang,
    log_timing,
    runtime_converter,
    service_heartbeat,
)


def _settings_screen_open() -> bool:
    """Whether a settings dialog or the add-on info screen is open (any add-on).

    Either one holds a copy of the settings and saves it back on OK, over a
    value written meanwhile. The info screen keeps the copy it loaded for
    Configure until it closes. Kodi does not reliably say whose screen it
    is, so any add-on's counts.
    """
    return xbmc.getCondVisibility(
        'Window.IsActive(addonsettings) | Window.IsActive(addoninformation)')


def _received_marker(raw: str) -> Optional[Set[str]]:
    """Setting ids settings sync is writing now, from its window property."""
    if not raw:
        return None
    try:
        keys = json.loads(raw)
    except ValueError:
        keys = None
    if isinstance(keys, list) and all(isinstance(k, str) for k in keys):
        return set(keys)
    # Present but unreadable: still a write by sync, never the user's.
    return set(SYNCED_IDS)


# =============================================================================
# Icon Persistence
# =============================================================================

def _restore_icon_if_needed(addon: xbmcaddon.Addon) -> None:
    """Restore custom icon after an addon upgrade overwrites icon.png.

    Checks if the user had a custom icon choice and whether the current
    icon.png matches icon_default.png (indicating an upgrade replaced it).
    If so, restores from the backup in addon_data.
    """
    log = get_logger('daemon')
    addon_id = addon.getAddonInfo('id')
    icon_choice = addon.getSetting('icon_choice')
    if not icon_choice:
        return

    addon_path = addon.getAddonInfo('path')
    icon_path = os.path.join(addon_path, 'icon.png')
    default_path = os.path.join(addon_path, 'icon_default.png')

    if not os.path.isfile(icon_path) or not os.path.isfile(default_path):
        return

    if not filecmp.cmp(icon_path, default_path, shallow=False):
        return  # Icon is already custom, no restore needed

    # Icon matches default — upgrade wiped it. Try to restore.
    addon_data = xbmcvfs.translatePath(
        'special://profile/addon_data/%s/' % addon_id
    )
    backup_path = os.path.join(addon_data, CUSTOM_ICON_BACKUP)

    if os.path.isfile(backup_path):
        xbmcvfs.copy(backup_path, icon_path)
        invalidate_icon_cache(addon_id)
        log.info("Custom icon restored after upgrade",
                 event="icon.restored", source="backup", addon_id=addon_id)
        return

    # No backup — try built-in fallback
    if icon_choice.startswith('built-in:'):
        filename = icon_choice.split(':', 1)[1]
        builtin_path = os.path.join(addon_path, 'resources', 'icons', filename)
        if os.path.isfile(builtin_path):
            xbmcvfs.copy(builtin_path, icon_path)
            # Re-create the missing backup
            xbmcvfs.copy(builtin_path, backup_path)
            invalidate_icon_cache(addon_id)
            log.info("Custom icon restored after upgrade",
                     event="icon.restored", source="built-in",
                     icon=filename, addon_id=addon_id)
            return

    # Custom image with no backup — can't restore
    log.warning("Custom icon backup missing, resetting to default",
                event="icon.restore_failed", choice=icon_choice,
                addon_id=addon_id)
    addon.setSetting('icon_choice', '')


# =============================================================================
# Service State Container
# =============================================================================

@dataclass
class ServiceState:
    """
    Container for service-level state.
    
    Groups all state that needs to be shared between daemon methods
    and passed to callbacks. Previously stored as class attributes on Main.
    """
    # Playback target threshold for "swap over" (percentage of runtime)
    target: Union[float, bool] = False
    
    # Info dict for next episode prompt
    nextprompt_info: dict = field(default_factory=dict)
    
    # List of show IDs with available next episodes
    shows_with_next_episodes: List[int] = field(default_factory=list)


# =============================================================================
# Service Daemon Class
# =============================================================================

class ServiceDaemon:
    """
    Main service controller that manages background episode tracking.
    
    Orchestrates the interaction between:
    - EpisodeTracker: Caches episode data in window properties
    - LibraryMonitor: Responds to database and settings changes
    - PlaybackMonitor: Handles playback events and prompts
    
    The daemon maintains a list of TV shows with available next episodes
    and updates this list as playback progresses and library changes occur.
    
    Args:
        addon: The addon instance for settings access.
        logger: Optional logger instance.
    """

    # Per tick step: when its failure was last logged, and how many repeats
    # were suppressed since. Created on the first failure.
    _step_errors: Optional[Dict[str, Tuple[Optional[float], int]]] = None
    _clone_updater: Optional[CloneUpdater] = None

    # Settings sync: present only while multi-instance sync is on.
    _shared_settings: Optional[SharedSettings] = None
    _settings_sync_ticks: int = 0
    _clone_watch_ticks: int = 0
    # Set by a settings check; clones follow after the tracking sync.
    _clone_sync_due: bool = False
    
    def __init__(
        self,
        addon: Optional[xbmcaddon.Addon] = None,
        logger: Optional[StructuredLogger] = None,
    ):
        """Initialize the service daemon."""
        # Get addon if not provided
        if addon is None:
            addon = xbmcaddon.Addon()
        self._addon = addon
        
        # Initialize logger (logging system already configured by service.py)
        self._log = logger or get_logger('daemon')
        self._log.info("Service daemon initializing", event="service.init")
        
        # Get Kodi window
        self._window = xbmcgui.Window(KODI_HOME_WINDOW_ID)
        
        # Initialize state
        self._state = ServiceState()
        self._settings = ServiceSettings()
        self._random_pick_recorder = RandomPickRecorder()
        self._position_check_count = 0
        self._initial_limit = INITIAL_LOOP_LIMIT
        
        # Instance state for playback tracking
        self._current_show_id: Union[int, bool] = False
        self._pending_next_episode: Union[int, bool] = False
        self._eject: bool = False
        self._is_random_show: bool = False
        
        # Track multi-instance sync setting for change detection
        self._sync_enabled: bool = False
        self._sync_tick_counter: int = 0
        self._sync_skip_logged: bool = False
        self._last_sync_rev: int = 0
        # Opaque server-side updated_at watermark for change detection.
        # None until seeded at startup (see _initialize_storage).
        self._last_sync_updated_at: Optional[Any] = None

        # Cache playback completion threshold from Kodi settings
        self._playback_complete_threshold = get_playcount_minimum_percent() / 100.0
        self._log.info(
            "Watched threshold configured",
            event="settings.threshold",
            percent=int(self._playback_complete_threshold * 100)
        )
        
        # Log Kodi's resume point settings (from advancedsettings.xml)
        self._log.info(
            "Resume point thresholds configured",
            event="settings.resume_threshold",
            ignore_seconds_at_start=get_ignore_seconds_at_start(),
            ignore_percent_at_end=get_ignore_percent_at_end()
        )
        
        # Log Kodi's video database backend
        self._log.debug(
            "Kodi video database backend",
            event="settings.database",
            shared=is_shared_video_database()
        )
        
        # Set initial window properties
        version_str = self._addon.getAddonInfo('version')
        self._window.setProperty(PROP_VERSION, version_str)
        self._window.setProperty(PROP_SERVICE_PATH, str(self._addon.getAddonInfo('path')))
        self._window.setProperty(PROP_SERVICE_RUNNING, 'starting')
        
        # Create components (done in initialize())
        self._player: Optional[PlaybackMonitor] = None
        self._monitor: Optional[LibraryMonitor] = None
        self._episode_tracker: Optional[EpisodeTracker] = None
        
        # All show IDs in library
        self._all_shows_list: List[int] = []
    
    def initialize(self) -> None:
        """
        Initialize service components.
        
        Creates the PlaybackMonitor, LibraryMonitor, and EpisodeTracker,
        then performs initial library scan to populate episode data.
        """
        self._log.debug("Initializing service components")

        # Before the scan, so it picks with the values other boxes saved, and
        # before the LibraryMonitor exists, so the settings-changed events
        # those writes raise reach no handler: the reload reads them instead.
        self._start_settings_sync()
        if self._shared_settings is not None:
            self.load_initial_settings()

        # Create PlaybackMonitor with callbacks
        self._player = PlaybackMonitor(
            window=self._window,
            get_settings=self._get_playback_settings,
            get_random_order_shows=lambda: self._settings.random_order_shows,
            on_refresh_show=self.refresh_show_episodes,
            clear_target=lambda: setattr(self._state, 'target', False),
            get_nextprompt_info=lambda: self._state.nextprompt_info,
            set_nextprompt_info=lambda info: setattr(self._state, 'nextprompt_info', info),
            logger=self._log,
        )
        
        # Create LibraryMonitor with callbacks
        self._monitor = LibraryMonitor(
            window=self._window,
            on_settings_changed=self._on_settings_changed,
            get_random_order_shows=lambda: self._settings.random_order_shows,
            on_refresh_show=self.refresh_show_episodes,
            on_playing_episode_watched=self._on_playing_episode_watched,
            logger=self._log,
        )
        
        # Create EpisodeTracker for managing episode state
        self._episode_tracker = EpisodeTracker(
            window=self._window,
            on_update_smartplaylist=self._update_smartplaylist,
            logger=self._log,
        )
        
        # Initialize playlist running property
        self._window.setProperty(PROP_PLAYLIST_RUNNING, '')
        
        # Perform initial library scan with retry logic
        self._initial_library_scan()
        
        # Initialize storage and perform migration if needed (multi-instance sync)
        self._initialize_storage()
        
        # Track initial sync setting for change detection
        self._sync_enabled = get_bool_setting(SETTING_MULTI_INSTANCE_SYNC)
        
        # Validate settings after library scan (removes orphaned show IDs)
        if self._all_shows_list:
            current_show_ids = set(self._all_shows_list)
            # A fresh Addon: see load_initial_settings.
            validate_show_selections(
                current_show_ids=current_show_ids,
                addon=xbmcaddon.Addon(),
                logger=self._log
            )
        
        self._log.debug("Service components initialized")
    
    def run(self) -> None:
        """
        Main service loop.
        
        Runs continuously until Kodi shuts down, calling _process_events()
        at regular intervals to handle state changes.
        
        Lifecycle:
            1. Sets PROP_SERVICE_RUNNING property to 'true'
            2. Optionally shows startup notification (if enabled)
            3. Enters main loop processing events every DAEMON_LOOP_SLEEP_MS
            
        Exit Conditions:
            - Kodi abort requested (shutdown/restart)
            - PROP_SERVICE_RUNNING property cleared
        """
        assert self._monitor is not None
        assert self._player is not None
        assert self._episode_tracker is not None

        self._window.setProperty(PROP_SERVICE_RUNNING, 'true')

        # Restore custom icon if an addon update overwrote it
        _restore_icon_if_needed(xbmcaddon.Addon())

        # Show startup notification if enabled
        if self._settings.startup:
            icon = os.path.join(
                xbmcaddon.Addon().getAddonInfo('path'), 'icon.png'
            )
            xbmc.executebuiltin(
                'Notification(%s,%s,%i,%s)' % (
                    'EasyTV', lang(32173), NOTIFICATION_DURATION_MS, icon
                )
            )
        
        self._clone_updater = self._make_clone_updater()
        self._log.info("Daemon loop started", event="service.loop_start")
        
        # Main loop
        while (not self._monitor.abortRequested() and 
               self._window.getProperty(PROP_SERVICE_RUNNING)):
            xbmc.sleep(DAEMON_LOOP_SLEEP_MS)
            try:
                self._process_events()
            except Exception:
                self._log.exception(
                    "Unhandled error in event processing",
                    event="service.event_error"
                )
        
        self._log.info("Daemon loop ended", event="service.loop_stop")
    
    def _process_events(self) -> None:
        """
        Process pending events and manage episode tracking state.
        
        Called every DAEMON_LOOP_SLEEP_MS (~100ms) to handle:
        
        1. Liveness Check: Responds to 'marco' with 'polo' for addon heartbeat
        
        2. Library Update: When LibraryMonitor detects database changes,
           refreshes the episode list for all shows
           
        3. Episode Detection: When PlaybackMonitor reports a playing episode:
           - For random shows: picks next random episode from combined deck
           - For sequential shows: advances to next episode in order
           - Stores next episode info in 'temp' window properties
           
        4. Playback Progress: Every POSITION_CHECK_INTERVAL_TICKS cycles,
           checks if playback has passed the completion threshold:
           - If passed: swaps 'temp' data to the show's actual properties
           - Sets nextprompt_trigger for end-of-episode prompt
           - Removes show from list if no more episodes
        """
        assert self._monitor is not None
        assert self._player is not None
        assert self._episode_tracker is not None
        service_heartbeat()

        self._pending_next_episode = False

        # Each step runs in its own guard: a step that keeps failing (the
        # shared database being down, say) must not skip the playback
        # tracking that follows it on every tick.
        try:
            self._run_step("library_update", self._process_library_update)
            self._run_step("settings_sync", self._check_settings_sync)
            self._run_step("shared_db_sync", self._check_shared_db_sync)
            self._run_step("clone_sync", self._check_clone_sync)
            self._run_step("clone_edits", self._check_clone_edits)
            self._run_step("clone_updates", self._tick_clone_updater)
            self._run_step("force_sync", self._process_force_sync)
            self._run_step("sync_pending", self._process_sync_pending_shows)
            self._run_step("regenerate_request", self._process_regenerate_request)
            self._run_step("episode_playback", self._process_playing_episode)
            self._run_step("playback_position", self._process_playback_position)
            self._run_step("playback_abandoned", self._process_playback_abandoned)
            # Last, so the file sees every pick this tick moved.
            self._run_step("random_picks", self._record_random_picks)
        finally:
            # Reset per-cycle state
            self._player._playing_showid = False
            self._is_random_show = False

    def _record_random_picks(self) -> None:
        """Keep random_picks.json in step with this box's random-order picks."""
        self._random_pick_recorder.record(self._settings.random_order_shows)

    def _is_video_playing(self) -> bool:
        """Whether any video is playing right now.

        Not ``_player._playing_showid``: that flag is set once on AV start
        and cleared at the end of every tick, so it cannot tell whether
        playback is still going.
        """
        return bool(self._player and self._player.isPlayingVideo())

    def _run_step(self, step: str, fn: Callable[[], None]) -> None:
        """Run one tick step, logging a failure without stopping the tick.

        A step that fails on every tick logs its traceback once per
        STEP_ERROR_LOG_INTERVAL_S, with the number of failures suppressed
        since the last line.
        """
        try:
            fn()
        except Exception:
            if self._step_errors is None:
                self._step_errors = {}
            now = time.monotonic()
            last, suppressed = self._step_errors.get(step, (None, 0))
            if last is not None and now - last < STEP_ERROR_LOG_INTERVAL_S:
                self._step_errors[step] = (last, suppressed + 1)
                return
            self._step_errors[step] = (now, 0)
            self._log.exception(
                "Service tick step failed",
                event="service.step_error",
                step=step,
                suppressed=suppressed,
            )

    def _process_library_update(self) -> None:
        """Refresh every show once a library scan's cooldown has elapsed."""
        assert self._monitor is not None
        if self._monitor.consume_scan_update():
            self._log.info(
                "Scan cooldown elapsed, refreshing episode list",
                event="library.cooldown_elapsed"
            )
            self._retrieve_all_show_ids()
            self.refresh_show_episodes(showids=self._all_shows_list, bulk=True)
            # A fresh Addon: see load_initial_settings.
            validate_show_selections(
                set(self._all_shows_list), xbmcaddon.Addon(), self._log
            )

    def _process_regenerate_request(self) -> None:
        """Regenerate the playlist when the continuation prompt asks for it."""
        if self._window.getProperty(PROP_PLAYLIST_REGENERATE) == 'true':
            self._window.setProperty(PROP_PLAYLIST_REGENERATE, 'false')
            self._regenerate_playlist()

    def _process_playing_episode(self) -> None:
        """Pick up a tracked show's episode that has started playing."""
        assert self._player is not None
        if (self._player._playing_showid and
                self._player._playing_showid in self._state.shows_with_next_episodes):
            self._process_episode_playback()

    def _process_playback_position(self) -> None:
        """Check whether the playing episode has passed the watched point."""
        if self._state.target:
            self._check_playback_position()

    def _process_playback_abandoned(self) -> None:
        """Detect playback stopped before the watched threshold."""
        if (self._state.target and self._current_show_id and
                not xbmc.Player().isPlayingVideo()):
            self._handle_playback_abandoned()

    def _process_episode_playback(self) -> None:
        """
        Process episode playback detection.

        When PlaybackMonitor detects an episode is playing, this method:
        - Retrieves the current ondeck/offdeck lists
        - Determines the next episode (random or sequential)
        - Caches the next episode data in 'temp' properties
        - Sets up the target time for swap over
        """
        assert self._player is not None
        self._log.debug(
            "Episode playback detected",
            show_id=self._player._playing_showid
        )
        
        self._current_show_id = self._player._playing_showid
        
        # Retrieve ondeck and offdeck lists from window properties
        retrieved_ondeck_string = self._window.getProperty(
            f"EasyTV.{self._current_show_id}.ondeck_list"
        )
        retrieved_offdeck_string = self._window.getProperty(
            f"EasyTV.{self._current_show_id}.offdeck_list"
        )
        
        try:
            ondeck_list = ast.literal_eval(retrieved_ondeck_string)
        except (ValueError, SyntaxError):
            ondeck_list = []
        
        try:
            offdeck_list = ast.literal_eval(retrieved_offdeck_string)
        except (ValueError, SyntaxError):
            offdeck_list = []
        
        # Get episode counts, adjusting for the currently playing episode
        temp_watched_count = int(
            self._window.getProperty(f"EasyTV.{self._current_show_id}.CountWatchedEps")
            .replace("''", '0') or '0'
        ) + 1
        temp_unwatched_count = max(0, int(
            self._window.getProperty(f"EasyTV.{self._current_show_id}.CountUnwatchedEps")
            .replace("''", '0') or '0'
        ) - 1)
        
        self._log.debug("On-deck list retrieved", ondeck=retrieved_ondeck_string)
        
        if self._current_show_id in self._settings.random_order_shows:
            self._process_random_show_episode(
                ondeck_list, offdeck_list, temp_watched_count, temp_unwatched_count
            )
        else:
            self._process_sequential_show_episode(
                ondeck_list, offdeck_list, temp_watched_count, temp_unwatched_count
            )
        
        if self._pending_next_episode:
            self._log.debug("Next episode queued", episode_id=self._pending_next_episode)
        
        # Set up next prompt info if needed
        self._prepare_next_prompt_info()
        
        # Set the target time for swap over
        self._set_playback_target()
        
        # Reset player state so this section doesn't run again
        self._player._playing_showid = False
    
    def _process_random_show_episode(
        self,
        ondeck_list: List[int],
        offdeck_list: List[int],
        watched_count: int,
        unwatched_count: int,
    ) -> None:
        """
        Process playback for a random-order show.
        
        For random shows, both ondeck and offdeck episodes are combined
        into a single pool that gets shuffled.
        
        Args:
            ondeck_list: Episodes after current position.
            offdeck_list: Skipped episodes before current position.
            watched_count: Updated watched episode count.
            unwatched_count: Updated unwatched episode count.
        """
        assert self._player is not None
        assert self._episode_tracker is not None
        combined_episode_list = offdeck_list + ondeck_list

        if not combined_episode_list:
            return

        if self._player._playing_epid not in combined_episode_list:
            self._log.warning(
                "Playing episode not in tracked list (random show)",
                event="playback.fallback",
                show_id=self._current_show_id,
                episode_id=self._player._playing_epid
            )
            self._pending_next_episode = False
            return
        
        self._log.debug("Random show episode found in ondeck")
        
        # Remove currently playing episode from the appropriate list
        if self._player._playing_epid in ondeck_list:
            ondeck_list.remove(self._player._playing_epid)
        else:
            offdeck_list.remove(self._player._playing_epid)
        
        # Shuffle remaining episodes and pick next
        combined_episode_list = offdeck_list + ondeck_list
        random.shuffle(combined_episode_list)
        self._pending_next_episode = combined_episode_list[0]
        
        self._is_random_show = True
        
        # Cache next episode in temp properties
        self._episode_tracker.cache_next_episode(
            self._pending_next_episode, 'temp',
            ondeck_list, offdeck_list,
            unwatched_count, watched_count,
            is_skipped=False
        )

    def _process_sequential_show_episode(
        self,
        ondeck_list: List[int],
        offdeck_list: List[int],
        watched_count: int,
        unwatched_count: int,
    ) -> None:
        """
        Process playback for a sequential-order show.
        
        For sequential shows, only ondeck episodes are considered.
        The next episode is always the one immediately following
        the currently playing episode.
        
        Args:
            ondeck_list: Episodes after current position.
            offdeck_list: Skipped episodes (stored but not used).
            watched_count: Updated watched episode count.
            unwatched_count: Updated unwatched episode count.
        """
        assert self._player is not None
        assert self._episode_tracker is not None
        combined_episode_list = ondeck_list

        if not combined_episode_list:
            return
        
        if self._player._playing_epid not in combined_episode_list:
            self._log.warning(
                "Playing episode not in ondeck list",
                event="playback.fallback",
                show_id=self._current_show_id,
                episode_id=self._player._playing_epid
            )
            if not combined_episode_list:
                self._pending_next_episode = False
                return
            # Still prepare the next episode from ondeck head
            self._pending_next_episode = combined_episode_list[0]
            new_ondeck = [int(x) for x in combined_episode_list]
            self._episode_tracker.cache_next_episode(
                self._pending_next_episode, 'temp',
                new_ondeck, offdeck_list,
                unwatched_count, watched_count,
                is_skipped=False
            )
            self._log.debug(
                "Fallback: next episode from ondeck head",
                episode_id=self._pending_next_episode, ondeck=new_ondeck
            )
            return
        
        episode_index = combined_episode_list.index(self._player._playing_epid)
        self._log.debug("Episode found in ondeck list", position=episode_index)
        
        if episode_index != len(combined_episode_list) - 1:
            # Not the last episode - queue the next one
            self._pending_next_episode = combined_episode_list[episode_index + 1]
            new_ondeck = [int(x) for x in combined_episode_list[episode_index + 1:]]
            
            # Cache next episode in temp properties
            self._episode_tracker.cache_next_episode(
                self._pending_next_episode, 'temp',
                new_ondeck, offdeck_list,
                unwatched_count, watched_count,
                is_skipped=False
            )
            
            self._log.debug(
                "Next episode prepared",
                episode_id=self._pending_next_episode,
                new_ondeck=new_ondeck
            )
        else:
            # Last episode in list - mark show for removal
            self._log.debug("Last episode in list, marking show for removal")
            self._eject = True
    
    def _prepare_next_prompt_info(self) -> None:
        """
        Prepare next episode prompt information.
        
        If next prompts are enabled and we have a pending next episode,
        fetch the episode details for the prompt dialog.
        """
        if not self._settings.nextprompt:
            return
        if not self._pending_next_episode:
            return
        if self._eject:
            return
        if self._is_random_show:
            return
        
        cp_details = json_query(
            build_episode_prompt_info_query(int(self._pending_next_episode)), True
        )
        
        self._log.debug("Prompt episode details", details=cp_details)
        
        if 'episodedetails' in cp_details:
            self._state.nextprompt_info = cp_details['episodedetails']
    
    def _set_playback_target(self) -> None:
        """
        Set the playback position target for swap over.
        
        Polls for the video duration and calculates the target position
        (completion threshold) at which to swap episode data.
        """
        tick = 0
        while not self._state.target and tick < TARGET_DETECTION_MAX_TICKS:
            self._state.target = (
                runtime_converter(xbmc.getInfoLabel('VideoPlayer.Duration')) *
                self._playback_complete_threshold
            )
            tick += 1
            xbmc.sleep(TARGET_DETECTION_SLEEP_MS)
        
        self._log.debug(
            "Target detection complete",
            ticks=tick,
            target_seconds=self._state.target
        )
    
    def _check_playback_position(self) -> None:
        """
        Check playback position for swap over.

        Called every cycle when a target is set. Only actually checks
        position every POSITION_CHECK_INTERVAL_TICKS cycles to avoid
        excessive polling.
        """
        assert self._player is not None
        assert self._episode_tracker is not None
        self._position_check_count = (
            (self._position_check_count + 1) % POSITION_CHECK_INTERVAL_TICKS
        )
        
        if self._position_check_count != 0:
            return
        
        current_position = runtime_converter(xbmc.getInfoLabel('VideoPlayer.Time'))
        
        if current_position <= self._state.target:
            return
        
        self._log.debug(
            "Playback threshold exceeded",
            prompt_info=self._state.nextprompt_info
        )
        
        self._complete_episode_tracking()

    def _complete_episode_tracking(self) -> None:
        """Complete episode tracking: swap data, set prompt trigger, reset state.

        Called either by _check_playback_position (normal polling path) or by
        _on_playing_episode_watched (fallback when watched notification fires
        before the position check catches the threshold).
        """
        assert self._player is not None
        assert self._episode_tracker is not None

        # Trigger next episode prompt if configured.
        # Must be set BEFORE transition_to_next_episode, which can take
        # hundreds of ms for smart playlist I/O.  During that window
        # onPlayBackEnded may fire on the player thread and capture
        # _nextprompt_trigger — if we haven't set it yet the prompt is lost.
        if self._settings.nextprompt and self._state.nextprompt_info:
            self._log.debug("Next prompt trigger set")
            self._player._nextprompt_trigger = True

        # Handle show completion (no more episodes)
        if self._eject:
            self._remove_from_shows_with_next_episodes(self._current_show_id)
            self._current_show_id = False
            self._eject = False

        # Perform swap over
        if self._current_show_id:
            self._episode_tracker.transition_to_next_episode(self._current_show_id)
            self._log.debug("Episode data swapped")

        # Reset state
        self._current_show_id = False
        self._pending_next_episode = False
        self._state.target = False

    def _handle_playback_abandoned(self) -> None:
        """Handle playback stopped before watched threshold.

        When the user stops an episode mid-playback, the daemon never re-caches
        the episode data because no playcount change occurs. This leaves
        PercentPlayed stale (showing the pre-playback value).

        Re-caches the current show's episode to pick up the updated resume
        bookmark, then cleans up the leaked tracking state.
        """
        show_id = self._current_show_id
        self._log.debug("Playback abandoned, refreshing resume data",
                        event="playback.abandoned", show_id=show_id)

        # Refresh the show to update PercentPlayed from new resume bookmark
        self.refresh_show_episodes(showids=show_id)

        # Clean up tracking state
        self._current_show_id = False
        self._pending_next_episode = False
        self._state.target = False

    def _on_playing_episode_watched(self, show_id: int, episode_id: int) -> None:
        """Fallback threshold handler — Kodi marked a tracked episode as watched.

        The daemon's position check polls every 5 seconds. If the library refresh
        (triggered by this same watched notification) blocks the daemon loop, the
        position check misses the threshold. This callback provides a parallel
        signal: Kodi's watched detection guarantees the threshold was met.
        """
        assert self._player is not None
        if (self._current_show_id == show_id and
                self._state.target and
                self._player._playing_epid == episode_id):
            self._log.debug(
                "Watched notification completing tracking (position check fallback)",
                event="playback.watched_fallback",
                show_id=show_id, episode_id=episode_id
            )
            self._complete_episode_tracking()

    # =========================================================================
    # Show Management Methods
    # =========================================================================
    
    def _remove_from_shows_with_next_episodes(self, show_id: int) -> None:
        """
        Remove a show from the tracked shows list.
        
        Called when a show has no more unwatched episodes.
        Also updates smart playlists to remove the show.
        
        Args:
            show_id: The TV show ID to remove.
        """
        if show_id in self._state.shows_with_next_episodes:
            self._state.shows_with_next_episodes.remove(show_id)
            self._log.debug(
                "Show removed from tracking",
                show_id=show_id,
                total_tracked=len(self._state.shows_with_next_episodes)
            )
            self._window.setProperty(
                PROP_SHOWS_WITH_NEXT_EPISODES,
                str(self._state.shows_with_next_episodes)
            )
        
        self._update_smartplaylist(show_id, remove=True)
    
    def _add_to_shows_with_next_episodes(self, show_id: int) -> None:
        """
        Add a show to the tracked shows list.
        
        Args:
            show_id: The TV show ID to add.
        """
        if show_id not in self._state.shows_with_next_episodes:
            self._state.shows_with_next_episodes.append(show_id)
            self._log.debug(
                "Show added to tracking",
                show_id=show_id,
                total_tracked=len(self._state.shows_with_next_episodes)
            )
            self._window.setProperty(
                PROP_SHOWS_WITH_NEXT_EPISODES,
                str(self._state.shows_with_next_episodes)
            )
    
    def _check_shared_db_sync(self, force: bool = False) -> None:
        """
        Periodic check for shows added/removed by other instances.

        Called every tick from _process_events(). Uses a tick counter to
        only perform the actual DB check every SYNC_CHECK_INTERVAL_TICKS
        (~5 minutes). Gated behind multi-instance sync setting.

        When the shareddb global revision has changed, reconciles the
        daemon's tracked show list:
        - Shows in DB but not tracked locally are processed via
          refresh_show_episodes (queries Kodi, caches properties,
          updates playlists).
        - Shows tracked locally but removed from DB are removed,
          unless they still have episodes in Kodi (local is fresher).
        """
        if not self._sync_enabled:
            return

        # On-open trigger (force=True) runs immediately, bypassing only the
        # periodic tick counter. All other gates below still apply.
        if not force:
            self._sync_tick_counter += 1
            if self._sync_tick_counter < SYNC_CHECK_INTERVAL_TICKS:
                return

        # Checked before the counter resets, so a check skipped for playback
        # runs on the first idle tick instead of five minutes later.
        # The check is retried on every tick while video plays, so log the
        # wait once rather than ten times a second.
        if self._is_video_playing():
            if not self._sync_skip_logged:
                self._log.debug(
                    "Skipping shared DB sync (playback active)",
                    event="sync.daemon_skip_playback",
                )
                self._sync_skip_logged = True
            return
        self._sync_skip_logged = False
        self._sync_tick_counter = 0

        storage = get_storage()
        if not isinstance(storage, SharedDatabaseStorage):
            return
        if not storage.is_available():
            return

        current_rev = storage.db.get_global_rev()

        if current_rev == self._last_sync_rev:
            self._log.debug(
                "Shared DB revision unchanged",
                event="sync.daemon_unchanged",
                rev=current_rev,
            )
            self._last_sync_rev = current_rev
            return

        self._log.debug(
            "Shared DB revision check",
            event="sync.daemon_check",
            current_rev=current_rev,
            last_rev=self._last_sync_rev,
        )

        local_ids = set(self._state.shows_with_next_episodes)
        try:
            sync_result = storage.sync_tracked_shows(local_ids)
        except Exception:
            self._log.exception(
                "Failed to fetch tracked show IDs",
                event="sync.daemon_error",
            )
            return

        added = sync_result.added
        removed = sync_result.removed
        revision = sync_result.revision

        if added:
            self._log.info(
                "Shows added from shared DB (daemon)",
                event="sync.daemon_added",
                show_ids=sorted(added),
                count=len(added),
            )
            self.refresh_show_episodes(showids=sorted(added), bulk=False)

        if removed:
            # Keep iff the show still has unwatched episodes in THIS library
            # (C1: a peer dropping its row must not remove a show we still own).
            # Use the fresh predicate, NOT the stale _all_shows_list, and do not
            # mutate _all_shows_list here.
            kodi_ids = query_unwatched_show_ids()
            safe_to_remove = removed - kodi_ids
            if safe_to_remove:
                self._log.info(
                    "Shows removed per shared DB (daemon)",
                    event="sync.daemon_removed",
                    show_ids=sorted(safe_to_remove),
                    count=len(safe_to_remove),
                )
                for show_id in safe_to_remove:
                    self._remove_from_shows_with_next_episodes(show_id)

        # Shows tracked on both sides whose row changed on another instance
        # (on-deck advance, resume point, or counts). The revision bumps but
        # the add/remove sets do not catch them, so consume them locally.
        self._consume_remote_changes(local_ids, storage)

        self._last_sync_rev = revision

    def _consume_remote_changes(
        self,
        local_snapshot: Set[int],
        storage: "SharedDatabaseStorage",
    ) -> None:
        """
        Apply rows changed on another instance for locally-tracked shows.

        Detection: any show whose shared-DB row was written at or after the
        last-applied updated_at watermark. This catches on-deck advances,
        resume-point changes, and count changes uniformly, unlike the old
        on-deck-id comparison.

        Apply (read-only, no rebroadcast):
        - storage.get_ondeck_bulk(refresh_display=True) updates this instance's
          window properties from the shared Kodi library (resume state and
          counts for same-episode shows, full display refresh for advanced
          shows). It performs no DB write.
        - _update_smartplaylist re-derives the category from those properties.
          The playlist writer is content-checked, so an already-correct entry
          is a no-op (safe for shared playlist files).

        Never calls set_ondeck, so it does not bump the revision or fight the
        originating instance. Random-order shows are adopted verbatim.

        Args:
            local_snapshot: Show IDs tracked locally before this sync's
                add/remove reconciliation (added shows are handled there).
            storage: The shared-database storage backend.
        """
        changed_ids, new_watermark = storage.db.get_show_ids_updated_since(
            self._last_sync_updated_at
        )
        if new_watermark is not None:
            self._last_sync_updated_at = new_watermark

        changed_tracked = sorted(changed_ids & local_snapshot)
        if not changed_tracked:
            return

        self._log.info(
            "Show changes consumed from shared DB (daemon)",
            event="sync.daemon_consumed",
            show_ids=changed_tracked,
            count=len(changed_tracked),
        )

        # Read-only window-property refresh from the shared Kodi library.
        storage.get_ondeck_bulk(changed_tracked, refresh_display=True)

        # Re-derive smart playlist category, but only for shows whose
        # properties actually moved. The watermark query is inclusive (>=), so
        # the show sitting exactly on the watermark is re-consumed on every
        # sync forever; re-deriving its category costs a full playlist
        # extraction each time, and a show that was already current cannot
        # have changed category.
        refreshed = storage.last_refreshed_show_ids
        skipped = len(changed_tracked) - len(refreshed)
        if skipped:
            self._log.debug(
                "Consumed shows already current, no re-categorisation",
                event="sync.daemon_consume_noop",
                count=skipped,
            )
        for show_id in changed_tracked:
            if show_id in refreshed:
                self._update_smartplaylist(show_id, quiet=True)

    def _process_sync_pending_shows(self) -> None:
        """
        Process shows flagged by clone UI sync for daemon integration.

        The clone's sync_show_list_from_shared_db sets a window property
        with comma-separated show IDs when it discovers new shows. This
        method picks up that flag within one event loop tick (~100ms),
        clears it, and processes any shows not already tracked.
        """
        if not self._sync_enabled:
            return

        pending = self._window.getProperty(PROP_SYNC_PENDING_SHOWS)
        if not pending:
            return

        self._window.clearProperty(PROP_SYNC_PENDING_SHOWS)

        tracked = set(self._state.shows_with_next_episodes)
        new_ids = []
        for part in pending.split(','):
            part = part.strip()
            if not part:
                continue
            try:
                show_id = int(part)
            except ValueError:
                continue
            if show_id not in tracked:
                new_ids.append(show_id)

        if not new_ids:
            return

        self._log.debug(
            "Processed pending sync shows",
            event="sync.pending_processed",
            show_ids=new_ids,
            count=len(new_ids),
        )
        self.refresh_show_episodes(showids=new_ids, bulk=False)

    def _process_force_sync(self) -> None:
        """
        Run an immediate shared DB sync when the UI requests one.

        The UI sets PROP_FORCE_SYNC on launch (the on-open trigger) so a
        consuming instance reflects cross-instance changes right away instead
        of waiting for the next periodic tick. Picked up within one event-loop
        tick (~100ms) and cleared.
        """
        if not self._window.getProperty(PROP_FORCE_SYNC):
            return
        self._window.clearProperty(PROP_FORCE_SYNC)
        # Settings first: a received random-order list changes which rows
        # the tracking sync below has to read. Clones last, so opening
        # EasyTV waits for the main add-on and its episodes first.
        self._check_settings_sync(force=True)
        self._check_shared_db_sync(force=True)
        self._check_clone_sync()

    # -- settings sync -----------------------------------------------------

    def _create_shared_settings(self) -> SharedSettings:
        """Settings sync on the tracking connection, or its own while that fell back."""
        from resources.lib.data.shared_db import SharedDatabase
        storage = get_storage()
        db = storage.db if isinstance(storage, SharedDatabaseStorage) else SharedDatabase()
        profile = xbmcvfs.translatePath(self._addon.getAddonInfo('profile'))
        os.makedirs(profile, exist_ok=True)
        # A clone is synced only on the main add-on's own version.
        version = self._addon.getAddonInfo('version')
        return SharedSettings(
            db=db,
            state_path=os.path.join(profile, SYNC_STATE_FILENAME),
            db_name=db.database_name,
            is_playing=self._is_video_playing,
            settings_ui_open=_settings_screen_open,
            addon_factory=xbmcaddon.Addon,
            window=self._window,
            notify=self._notify_settings_received,
            clone_factory=xbmcaddon.Addon,
            availability=lambda addon_id: clone_availability(addon_id, version),
            settings_mtime=clone_settings_mtime,
            heartbeat=service_heartbeat,
        )

    def _notify_settings_received(self, group: str, count: int) -> None:
        """Tell the user a join changed settings; ``group`` is a group or a clone id."""
        if group in GROUP_NAME_IDS:
            name = lang(GROUP_NAME_IDS[group])
            path = self._addon.getAddonInfo('path')
        else:
            try:
                clone = xbmcaddon.Addon(group)
                name = clean_name(clone.getAddonInfo('name'), group)
                path = clone.getAddonInfo('path')
            except Exception as e:
                # Disabled or removed since its settings changed: the sync
                # itself went through, only the notice is lost.
                self._log.debug("Clone notification not shown",
                                event="settings_sync.notify_error", addon_id=group,
                                error=str(e))
                return
        xbmcgui.Dialog().notification(
            'EasyTV', lang(32817) % (name, count), os.path.join(path, 'icon.png'),
            NOTIFICATION_DURATION_MS)

    def _publish_sync_status(self) -> None:
        """Say how settings sync is doing, for the Shared settings window."""
        if self._shared_settings is None:
            return
        state, waiting = self._shared_settings.status()
        self._window.setProperty(PROP_SYNC_STATE, state)
        self._window.setProperty(PROP_SYNC_WAITING, str(waiting))
        self._window.setProperty(PROP_SYNC_CHECKED, self._shared_settings.checked)
        box, groups = self._shared_settings.sharing()
        self._window.setProperty(PROP_SYNC_BOX, box)
        self._window.setProperty(PROP_SYNC_GROUPS, ','.join(groups))
        self._window.setProperty(PROP_SYNC_CLONES, ','.join(self._shared_settings.sharing_clones()))
        self._window.setProperty(PROP_SYNC_CLONES_READY,
                                 'true' if self._shared_settings.clones_checked else '')

    def _start_settings_sync(self) -> None:
        """Start settings sync when multi-instance sync is on; never raises."""
        if not get_bool_setting(SETTING_MULTI_INSTANCE_SYNC):
            return
        try:
            component = self._create_shared_settings()
        except Exception:
            self._log.exception("Settings sync could not start",
                                event="settings_sync.create_error")
            return
        self._shared_settings = component
        self._settings_sync_ticks = 0
        set_local_write_hook(component.local_write)
        component.start()
        self._publish_sync_status()

    def _stop_settings_sync(self) -> None:
        set_local_write_hook(None)
        if self._shared_settings is not None:
            self._shared_settings.stop()
        self._shared_settings = None
        for prop in (PROP_SYNC_STATE, PROP_SYNC_CHECKED, PROP_SYNC_WAITING,
                     PROP_SYNC_BOX, PROP_SYNC_GROUPS, PROP_SYNC_CLONES, PROP_SYNC_CLONES_READY):
            self._window.clearProperty(prop)

    def _random_picks_writable(self) -> bool:
        """
        Whether random-order picks may be written to shared storage.

        Not until settings sync has read the shared values since this box
        started: until then its random-order list may be out of date, and a
        pick for a show another box took out of random order would overwrite
        that box's next episode.
        """
        return self._shared_settings is None or self._shared_settings.reconciled

    def _check_settings_sync(self, force: bool = False) -> None:
        """Receive and send synced settings every SETTINGS_SYNC_INTERVAL_TICKS."""
        component = self._shared_settings
        if component is None:
            return
        if not force:
            self._settings_sync_ticks += 1
            if self._settings_sync_ticks < SETTINGS_SYNC_INTERVAL_TICKS:
                return
        self._settings_sync_ticks = 0
        received = component.check()
        self._clone_sync_due = True
        self._publish_sync_status()
        if received:
            self._apply_received_settings(set(received))

    def _check_clone_sync(self) -> None:
        """Sync the shared clones once after each settings check."""
        component = self._shared_settings
        if component is None or not self._clone_sync_due:
            return
        self._clone_sync_due = False
        component.check_clones()
        self._apply_clone_changes()
        self._publish_sync_status()

    def _make_clone_updater(self) -> CloneUpdater:
        return make_clone_updater(str(self._addon.getAddonInfo('path')),
                                  self._addon.getAddonInfo('version'))

    def _tick_clone_updater(self) -> None:
        if self._clone_updater is not None:
            self._clone_updater.tick()

    def _check_clone_edits(self) -> None:
        """Send shared clones' edits every CLONE_WATCH_INTERVAL_TICKS."""
        component = self._shared_settings
        if component is None:
            return
        self._clone_watch_ticks += 1
        if self._clone_watch_ticks < CLONE_WATCH_INTERVAL_TICKS:
            return
        self._clone_watch_ticks = 0
        if component.check_clone_edits():
            self._apply_clone_changes()
            self._publish_sync_status()

    def _apply_clone_changes(self) -> None:
        """
        Refresh the settings screen texts of clones whose settings changed.

        A clone's settings are its own: the service's settings and next
        episodes never depend on them.
        """
        component = self._shared_settings
        if component is None:
            return
        for addon_id in component.take_applied_clones():
            try:
                init_display_settings(xbmcaddon.Addon(addon_id), clone=True)
            except Exception as e:
                # A clone removed or disabled meanwhile; the next change
                # refreshes it.
                self._log.debug("Clone display settings not refreshed",
                                event="settings_sync.clone_error", addon_id=addon_id,
                                error=str(e))

    def _apply_received_settings(self, keys: Set[str]) -> None:
        """Act on settings another box saved, now written to this box."""
        # Read after the check: when Kodi's settings callback already handled
        # these writes, it reloaded and refreshed, and nothing differs here.
        old_specials = self._settings.include_positioned_specials
        self._reload_settings(received_keys=keys)
        if keys & (SHOW_DICT_KEYS | GENRE_LIST_KEYS):
            # The settings screen shows these lists as a count or as names
            # it does not work out itself.
            init_display_settings(xbmcaddon.Addon())
        if self._settings.received_random_changes:
            self._adopt_shared_rows(self._settings.received_random_changes)
        if old_specials != self._settings.include_positioned_specials:
            self._log.info(
                "Positioned specials setting changed, refreshing all shows",
                event="settings.specials_toggle",
                enabled=self._settings.include_positioned_specials,
            )
            self.refresh_show_episodes(showids=self._all_shows_list, bulk=True)

    def _adopt_shared_rows(self, show_ids: List[int]) -> None:
        """
        Take the next episode another box stored for shows it moved in or out
        of random order.

        That box picked (or went back to the sequential episode) and wrote
        the row before it sent the setting, so this box reads the row and
        writes nothing: writing its own pick would make the boxes disagree.
        """
        storage = get_storage()
        if not isinstance(storage, SharedDatabaseStorage):
            # Tracking fell back to this box alone: no shared row to read.
            self.refresh_show_episodes(showids=list(show_ids))
            return
        storage.get_ondeck_bulk(list(show_ids), refresh_display=True)
        refreshed = storage.last_refreshed_show_ids
        for show_id in show_ids:
            if show_id in refreshed:
                self._update_smartplaylist(show_id, quiet=True)

    def _reload_settings(self, received_keys: Optional[Set[str]] = None) -> None:
        assert self._episode_tracker is not None
        self._settings = load_settings(
            firstrun=False,
            window=self._window,
            addon=self._addon,
            logger=self._log,
            on_add_random_show=self._add_to_shows_with_next_episodes,
            on_reshuffle_random_shows=self._reshuffle_random_order_shows,
            on_store_next_ep=self._episode_tracker.cache_next_episode,
            on_remove_show=self._remove_from_shows_with_next_episodes,
            on_update_smartplaylist=self._update_smartplaylist,
            shows_with_next_episodes=self._state.shows_with_next_episodes,
            received_keys=received_keys,
        )
        StructuredLogger.set_debug_enabled(self._settings.keep_logs)

    def _reshuffle_random_order_shows(self, shows: List[int]) -> None:
        """
        Pick a new random episode for each of the given shows.

        Called when shows are added to random order, so a show that only
        had its next episode in sequence gets a random pick at once. Picks
        from the combined ondeck+offdeck pool and caches the result.

        Args:
            shows: Show IDs to give a new random pick.
        """
        assert self._episode_tracker is not None
        self._log.debug("Shuffle started", shows=shows)

        for random_show in shows:
            # Get ondeck and offdeck lists
            try:
                temp_ondeck_list = ast.literal_eval(
                    self._window.getProperty(f"EasyTV.{random_show}.ondeck_list")
                )
            except (ValueError, SyntaxError):
                temp_ondeck_list = []
            
            try:
                temp_offdeck_list = ast.literal_eval(
                    self._window.getProperty(f"EasyTV.{random_show}.offdeck_list")
                )
            except (ValueError, SyntaxError):
                temp_offdeck_list = []
            
            ep = self._window.getProperty(f"EasyTV.{random_show}.EpisodeID")
            
            if not ep:
                continue
            
            temp_watched_count = self._window.getProperty(
                f"EasyTV.{random_show}.CountWatchedEps"
            ).replace("''", '0')
            temp_unwatched_count = self._window.getProperty(
                f"EasyTV.{random_show}.CountUnwatchedEps"
            ).replace("''", '0')
            
            temp_combined_episodes = temp_ondeck_list + temp_offdeck_list
            if not temp_combined_episodes:
                continue
            
            # Choose new random episode
            random.shuffle(temp_combined_episodes)
            random_episode_id = temp_combined_episodes[0]
            
            # Cache the new random episode
            self._episode_tracker.cache_next_episode(
                random_episode_id, random_show,
                temp_ondeck_list, temp_offdeck_list,
                temp_unwatched_count, temp_watched_count,
                is_skipped=False
            )
        
        self._log.debug("Shuffle completed")
    
    def _regenerate_playlist(self) -> None:
        """
        Regenerate a random playlist from stored configuration.
        
        Called when the user accepts the playlist continuation prompt.
        Retrieves the stored config from window properties and rebuilds
        the playlist with the same settings.
        """
        self._log.info("Regenerating playlist", event="playlist.regenerate")
        
        # Get stored config
        config_json = self._window.getProperty(PROP_PLAYLIST_CONFIG)
        if not config_json:
            self._log.warning("No stored playlist config found")
            return
        
        try:
            playlist_state = json.loads(config_json)
        except ValueError as e:  # Covers json.JSONDecodeError (subclass of ValueError)
            self._log.warning("Failed to parse playlist config", error=str(e))
            self._window.clearProperty(PROP_PLAYLIST_CONFIG)
            return
        
        # Import here to avoid potential circular imports at module level
        from resources.lib.playback.random_player import (
            build_random_playlist,
            deserialize_playlist_config,
        )

        population = playlist_state.get('population', {'none': ''})
        random_order_shows = playlist_state.get('random_order_shows', [])
        config = deserialize_playlist_config(playlist_state.get('config', {}))
        addon_id = playlist_state.get('addon_id')

        # Rebuild the playlist
        build_random_playlist(
            population=population,
            random_order_shows=random_order_shows,
            config=config,
            logger=self._log,
            addon_id=addon_id
        )
        
        self._log.info("Playlist regenerated", event="playlist.regenerated")
    
    def _check_playlist_format_version(self) -> None:
        """
        Check playlist format version and migrate if needed.
        
        If the stored format version doesn't match the current version,
        deletes all existing playlists so they will be regenerated fresh
        during bulk_refresh.
        
        This ensures playlists are always in the current format after
        addon updates that change the playlist structure.
        """
        if not self._settings.maintainsmartplaylist:
            return
        
        stored_version = load_playlist_format_version()
        
        if stored_version != PLAYLIST_FORMAT_VERSION:
            self._log.info(
                "Playlist format version mismatch, migrating",
                event="playlist.version_mismatch",
                stored_version=stored_version,
                current_version=PLAYLIST_FORMAT_VERSION
            )
            
            # Delete old playlists
            deleted_count = delete_easytv_playlists()
            
            # Save new version (will be confirmed after bulk_refresh completes)
            addon_version = self._addon.getAddonInfo('version')
            save_playlist_format_version(PLAYLIST_FORMAT_VERSION, addon_version)
            
            self._log.info(
                "Playlist migration complete",
                event="playlist.migration_complete",
                deleted_count=deleted_count,
                new_version=PLAYLIST_FORMAT_VERSION
            )
        else:
            self._log.debug(
                "Playlist format version OK",
                version=PLAYLIST_FORMAT_VERSION
            )
    
    def _initial_library_scan(self) -> None:
        """
        Perform initial library scan with retry logic.
        
        On fresh addon install, the database may not be immediately accessible
        even if Kodi is running. This method retries the scan until shows are
        found or the maximum retries are exhausted.
        
        The scan will succeed immediately if:
        - Database is ready and has shows with unwatched episodes
        
        The scan will retry if:
        - Database returns empty results (may not be ready yet)
        
        The scan will give up if:
        - Maximum retries exhausted (user may have no unwatched episodes)
        - Kodi abort requested
        """
        assert self._monitor is not None
        self._log.debug("Starting initial library scan")
        
        # Check playlist format version before bulk refresh
        self._check_playlist_format_version()
        
        for attempt in range(DB_STARTUP_MAX_RETRIES):
            # Check for abort
            if self._monitor.abortRequested():
                self._log.debug("Library scan aborted")
                self._window.setProperty(PROP_SHOWS_WITH_NEXT_EPISODES, "[]")
                return
            
            # Query for shows with unwatched episodes
            result = json_query(get_unwatched_shows_query(), True)
            
            if 'tvshows' in result and len(result['tvshows']) > 0:
                # Found shows - populate the list
                self._all_shows_list = [
                    show['tvshowid'] for show in result['tvshows']
                ]
                self._log.info(
                    "Library scan complete",
                    event="service.library_ready",
                    shows_found=len(self._all_shows_list),
                    attempts=attempt + 1
                )
                # Load episode data for all shows
                self.refresh_show_episodes(showids=self._all_shows_list, bulk=True)
                return
            
            # No shows found - wait and retry
            if attempt < DB_STARTUP_MAX_RETRIES - 1:
                self._log.debug(
                    "No shows found, retrying",
                    attempt=attempt + 1,
                    max_attempts=DB_STARTUP_MAX_RETRIES
                )
                xbmc.sleep(DB_STARTUP_CHECK_INTERVAL_MS)
        
        # Exhausted retries - user may have no unwatched episodes
        self._log.info(
            "Library scan found no shows",
            event="service.library_empty",
            max_retries=DB_STARTUP_MAX_RETRIES
        )
        self._all_shows_list = []
        self._window.setProperty(PROP_SHOWS_WITH_NEXT_EPISODES, "[]")
    
    def _retrieve_all_show_ids(self) -> None:
        """
        Retrieve all TV show IDs from the Kodi library.
        
        Queries Kodi for all shows with unwatched episodes and
        stores their IDs in _all_shows_list.
        """
        with log_timing(self._log, "retrieve_show_ids"):
            result = json_query(get_unwatched_shows_query(), True)
            
            if 'tvshows' not in result:
                self._all_shows_list = []
            else:
                self._all_shows_list = [
                    show['tvshowid'] for show in result['tvshows']
                ]
            
            self._log.debug("TV shows retrieved", count=len(self._all_shows_list))
    
    def _update_analysis_caches(
        self,
        episodes_by_show: Dict[int, List[Dict[str, Any]]],
        timer: Any,
    ) -> None:
        """
        Publish per-show durations and per-episode runtimes from the caches.

        Only shows whose episode count changed (or that have no data yet)
        are queried for stream details; the cache store decides whether the
        caches come from the shared database or the local JSON files.
        """
        db = (cast(SharedDatabaseStorage, get_storage()).db
              if is_shared_storage() else None)
        loaded = load_analysis_caches(db)
        duration_cache = loaded.duration

        # Count episodes per show
        current_episode_counts: Dict[int, int] = {
            show_id: len(eps) for show_id, eps in episodes_by_show.items()
        }

        # Extract show titles from first episode of each show (for cache readability)
        show_titles: Dict[int, str] = {
            show_id: eps[0].get('showtitle', '')
            for show_id, eps in episodes_by_show.items()
            if eps
        }

        # Determine which shows need recalculation/requery
        shows_needing_calc = get_shows_needing_calculation(
            duration_cache, current_episode_counts, show_titles
        )

        sd_cache = loaded.streamdetails
        episode_ids: Dict[int, Set[int]] = {
            show_id: {ep['episodeid'] for ep in eps if 'episodeid' in ep}
            for show_id, eps in episodes_by_show.items()
        }
        shows_needing_sd = get_shows_needing_streamdetails(
            sd_cache, current_episode_counts, episode_ids
        )
        shows_to_query = shows_needing_calc | shows_needing_sd

        if timer is not None:
            timer.mark("cache_compare")

        # Query streamdetails for shows that either cache needs
        new_durations: Dict[int, int] = {}
        new_streamdetails: Dict[int, Dict[int, Dict[str, Any]]] = {}
        if shows_to_query:
            for show_id in shows_to_query:
                service_heartbeat()
                ep_result = json_query(
                    build_show_episodes_with_streamdetails_query(show_id),
                    True
                )
                episodes_with_stream = ep_result.get('episodes', [])
                if show_id in shows_needing_calc:
                    median = calculate_median_duration(episodes_with_stream)
                    new_durations[show_id] = median
                new_streamdetails[show_id] = extract_episode_streamdetails(
                    episodes_with_stream
                )

            self._log.debug(
                "Streamdetails queries complete",
                shows_queried=len(shows_to_query),
                duration_recalculated=len(new_durations),
                streamdetails_extracted=len(new_streamdetails)
            )

        if timer is not None:
            timer.mark("streamdetails_query")

        # Build updated cache (merges old + new, prunes removed shows)
        updated_cache = build_updated_cache(
            duration_cache, current_episode_counts, new_durations, show_titles
        )

        # Write all durations to window properties
        cached_shows = updated_cache.get('shows', {})
        for show_id in current_episode_counts.keys():
            show_id_str = str(show_id)
            if show_id_str in cached_shows:
                duration = cached_shows[show_id_str].get('median_seconds', 0)
            elif show_id in new_durations:
                # Show calculated but not cached (median was 0)
                duration = new_durations[show_id]
            else:
                duration = 0
            prop_key = f"EasyTV.{show_id}.{PROP_DURATION}"
            self._window.setProperty(prop_key, str(duration))

        self._log.debug(
            "Duration cache updated",
            total_shows=len(current_episode_counts),
            cached_shows=len(cached_shows),
            shows_recalculated=len(new_durations)
        )

        if timer is not None:
            timer.mark("duration_save")

        # Build and save streamdetails cache (per-episode stream info)
        updated_sd_cache = build_updated_streamdetails_cache(
            sd_cache, current_episode_counts, new_streamdetails
        )

        # Set per-episode runtime window properties
        ep_runtime_set = 0
        for show_id in current_episode_counts.keys():
            ep_id_str = self._window.getProperty(
                f"EasyTV.{show_id}.EpisodeID"
            )
            if ep_id_str:
                try:
                    duration = get_episode_duration(
                        updated_sd_cache, show_id, int(ep_id_str)
                    )
                except (ValueError, TypeError):
                    continue
                if duration:
                    self._window.setProperty(
                        f"EasyTV.{show_id}.{PROP_EP_RUNTIME}",
                        str(duration)
                    )
                    ep_runtime_set += 1

        if timer is not None:
            timer.mark("streamdetails_apply")

        save_analysis_caches(
            db, loaded,
            duration=updated_cache, duration_changed=set(new_durations),
            streamdetails=updated_sd_cache,
            streamdetails_changed=set(new_streamdetails),
        )

        sd_ep_count = sum(
            len(s.get('episodes', {}))
            for s in updated_sd_cache.get('shows', {}).values()
        )
        self._log.debug(
            "Streamdetails cache updated",
            total_shows=len(current_episode_counts),
            episodes_cached=sd_ep_count,
            shows_requeried=len(new_streamdetails),
            ep_runtime_set=ep_runtime_set
        )

        if timer is not None:
            timer.mark("streamdetails_save")

    def refresh_show_episodes(
        self,
        showids: Optional[Union[List[int], int]] = None,
        bulk: bool = False,
    ) -> None:
        """
        Refresh next episodes; see ``_refresh_show_episodes``.

        A bulk refresh that fails part-way leaves its playlist batch
        unwritten: a flush rebuilds every playlist from the shows collected
        so far, so writing a partial batch would drop shows from them.
        """
        try:
            self._refresh_show_episodes(showids=showids, bulk=bulk)
        finally:
            if bulk and is_batch_mode():
                discard_playlist_batch()

    def _refresh_show_episodes(
        self,
        showids: Optional[Union[List[int], int]] = None,
        bulk: bool = False,
    ) -> None:
        """
        Retrieve and process next episodes for the specified TV shows.
        
        Determines the "on-deck" episode for each show and stores
        all relevant metadata in Kodi window properties.
        
        Episode Classification (ondeck vs offdeck):
            - ondeck: Episodes that are sequential "next" episodes
            - offdeck: Unwatched episodes before current position (skipped)
        
        Episode Selection Logic:
            - Random shows: Combine ondeck + offdeck, shuffle, pick first
            - Sequential with ondeck: Pick first ondeck episode
            - Sequential with ONLY offdeck: Pick earliest skipped episode,
              mark as is_skipped=True for UI indication
        
        Args:
            showids: List of show IDs to process, single ID, or None.
            bulk: If True, suppress per-show debug logging (for startup/library scans).
        """
        assert self._episode_tracker is not None
        # Normalize showids to a list
        if showids is None:
            showids = []
        showids = showids if isinstance(showids, list) else [showids]
        
        if not bulk:
            self._log.debug("Processing episodes for shows", show_count=len(showids))
        
        # Use timing context for both bulk and non-bulk operations
        timing_ctx = (
            log_timing(self._log, "bulk_refresh", show_count=len(showids))
            if bulk else log_timing(self._log, "show_refresh", show_count=len(showids))
        )
        
        with timing_ctx as timer:
            # Get shows sorted by last played
            lshows_result = json_query(get_shows_by_lastplayed_query(), True)
            
            if 'tvshows' not in lshows_result:
                show_lw = []
                show_years: Dict[int, int] = {}
                show_genres: Dict[int, str] = {}
            else:
                show_lw = [
                    x['tvshowid'] for x in lshows_result['tvshows']
                    if x['tvshowid'] in showids
                ]
                # Extract show years for ID recovery (multi-instance sync)
                show_years = {
                    x['tvshowid']: x.get('year', 0)
                    for x in lshows_result['tvshows']
                    if x['tvshowid'] in showids
                }
                # Extract show genres (list of strings → comma-separated)
                show_genres = {
                    x['tvshowid']: ', '.join(x.get('genre', []))
                    for x in lshows_result['tvshows']
                    if x['tvshowid'] in showids
                }

            # Store show years and genres in window properties
            for show_id, year in show_years.items():
                self._window.setProperty(f"EasyTV.{show_id}.Year", str(year) if year else '')
            for show_id, genre in show_genres.items():
                self._window.setProperty(
                    f"EasyTV.{show_id}.{PROP_GENRE}", genre
                )

            # Shows that were tracked but no longer have a next episode.
            # Per-show: requested ids that fell out of show_lw (fully watched).
            # Bulk: tracked minus the fresh unwatched set (bulk's `showids`
            # IS the playcount=0 set, so intersecting with it yields nothing).
            tracked_now: Set[int] = set(self._state.shows_with_next_episodes)
            if bulk:
                dropped: Set[int] = tracked_now - query_unwatched_show_ids()
            else:
                dropped = (tracked_now & set(showids)) - set(show_lw)
            to_delete: Set[int] = set(dropped)

            # Mark end of show query phase
            if timer is not None:
                timer.mark("show_query")
            
            # Start batch mode for playlist writes in bulk mode
            # Only if at least one playlist type is enabled
            if bulk and (self._settings.playlist_export_episodes or 
                         self._settings.playlist_export_tvshows):
                start_playlist_batch()
            
            # Timing instrumentation for processing breakdown
            _proc_shows_iterated = 0
            _proc_shows_with_eps = 0
            _proc_shows_unchanged = 0
            # Summed in seconds: each show takes well under a millisecond on
            # an idle box, so per-show whole milliseconds would add up to 0.
            _proc_cache_time = 0.0
            _proc_logic_time = 0.0
            
            # Batch database writes during bulk refresh
            storage = get_storage()
            # The loop below writes every show's window properties, so the
            # preload only reads the rows.
            batch_ctx = (storage.batch_write(show_lw, update_window=False)
                         if bulk else contextlib.nullcontext())
            
            with batch_ctx:
                # Kodi's episodes are read after the batch read the shared
                # rows. Rows the batch finds unchanged are marked current
                # (SyncedAt), and a peer writes its row only after reading
                # its new resume point from Kodi: read in this order, a row
                # can only describe Kodi state this box reads afterwards.
                # One query for all shows; without streamdetails, which the
                # duration cache fills separately.
                episodes_by_show: Dict[int, List[Dict[str, Any]]] = {}
                if bulk and show_lw:
                    showids_set = set(show_lw)
                    all_episodes_result = json_query(
                        build_all_episodes_no_streamdetails_query(), True)
                    for ep in all_episodes_result.get('episodes', []):
                        show_id = ep['tvshowid']
                        if show_id in showids_set:
                            episodes_by_show.setdefault(show_id, []).append(ep)
                if timer is not None:
                    timer.mark("episode_query")

                # Current pick of each random-order show, read once. A show
                # keeps it while that episode is unwatched, so a restart or a
                # library scan on any box does not move it. When the shared
                # rows cannot be read, this box's own picks stand in and no
                # random-order pick is written through: re-picking from a
                # failed read would overwrite picks it never saw.
                random_ids = [
                    sid for sid in show_lw
                    if sid in self._settings.random_order_shows
                ]
                current_picks: Dict[int, int] = {}
                write_random_through = self._random_picks_writable()
                picks_read_failed = False
                if random_ids:
                    shared_picks = storage.get_current_picks(random_ids)
                    if shared_picks is None:
                        current_picks = read_local_picks(random_ids)
                        write_random_through = False
                        picks_read_failed = True
                    else:
                        current_picks = shared_picks
                picks_kept = picks_made = 0

                for my_showid in show_lw:
                    _proc_shows_iterated += 1
                    _logic_start = time.perf_counter()
                    service_heartbeat()
                    
                    # Get episodes: from pre-fetched bulk data or per-show query
                    if bulk:
                        eps = episodes_by_show.get(my_showid, [])
                    else:
                        ep_result = json_query(build_show_episodes_query(my_showid), True)
                        if 'episodes' not in ep_result:
                            continue
                        eps = ep_result['episodes']
                    
                    if not eps:
                        continue
                    
                    _proc_shows_with_eps += 1
                    all_unplayed = []
                    season = FIRST_REGULAR_SEASON
                    episode = EPISODE_INITIAL_VALUE
                    watched_showcount = 0
                    on_deck_epid: Optional[int] = None
                    
                    # Find highest watched episode and collect unwatched
                    for ep in eps:
                        if ep['playcount'] != 0:
                            watched_showcount += 1
                            if ((ep['season'] == season and ep['episode'] > episode) or
                                    ep['season'] > season):
                                season = ep['season']
                                episode = ep['episode']
                        else:
                            all_unplayed.append(ep)
                    
                    # Sort by season/episode before dedup to ensure multi-episode files
                    # consistently select the lowest episode number as representative
                    all_unplayed.sort(key=lambda x: get_episode_sort_key(
                        x, self._settings.include_positioned_specials
                    ))
                    
                    # Remove duplicate files (double episodes) using set for O(1) lookup
                    seen_files: Set[str] = set()
                    unique_unplayed = []
                    for ep in all_unplayed:
                        if ep['file'] and ep['file'] not in seen_files:
                            seen_files.add(ep['file'])
                            unique_unplayed.append(ep)
                    all_unplayed = unique_unplayed
                    del seen_files, unique_unplayed
                    
                    # Separate into ondeck and offdeck using sort keys
                    # Reference point: last watched episode (regular episode format)
                    last_watched_key = (season, episode, 0, episode)
                    include_specials = self._settings.include_positioned_specials
                    
                    unordered_ondeck_eps = [
                        x for x in all_unplayed
                        if get_episode_sort_key(x, include_specials) > last_watched_key
                    ]
                    # Use set for O(1) lookup instead of O(n) list membership
                    ondeck_ep_ids = {ep['episodeid'] for ep in unordered_ondeck_eps}
                    offdeck_eps = [
                        x for x in all_unplayed
                        if x['episodeid'] not in ondeck_ep_ids
                    ]
                    
                    # Calculate counts
                    count_eps = len(eps)
                    count_weps = watched_showcount
                    count_uweps = count_eps - count_weps
                    
                    # Sort ondeck by sort key (handles positioned specials)
                    ondeck_eps = [
                        ep for ep in sorted(
                            unordered_ondeck_eps,
                            key=lambda x: get_episode_sort_key(x, include_specials)
                        )
                        if ep
                    ]
                    
                    if not ondeck_eps and not offdeck_eps:
                        if my_showid in self._state.shows_with_next_episodes:
                            self._remove_from_shows_with_next_episodes(my_showid)
                        to_delete.add(my_showid)
                        continue
                    
                    # Determine if this is a skipped episode selection
                    is_skipped_episode = False
                    selected_ep_data: Optional[Dict[str, Any]] = None
                    
                    # Select the next episode
                    is_random_show = my_showid in self._settings.random_order_shows
                    if is_random_show:
                        combined_deck_list = ondeck_eps + offdeck_eps
                        kept_id = current_picks.get(my_showid)
                        kept = next(
                            (ep for ep in combined_deck_list
                             if ep['episodeid'] == kept_id),
                            None,
                        )
                        if kept is not None:
                            picks_kept += 1
                        else:
                            # Watched, gone from the pool, or never picked.
                            random.shuffle(combined_deck_list)
                            kept = combined_deck_list[0]
                            picks_made += 1
                        on_deck_epid = kept['episodeid']
                        selected_ep_data = kept if bulk else None
                    elif ondeck_eps:
                        # Sequential show with ondeck episodes: pick first
                        on_deck_epid = ondeck_eps[0]['episodeid']
                        selected_ep_data = ondeck_eps[0] if bulk else None
                    else:
                        # Sequential show with ONLY offdeck episodes: pick earliest skipped
                        # (offdeck_eps is already sorted by season/episode from earlier sort)
                        on_deck_epid = offdeck_eps[0]['episodeid']
                        selected_ep_data = offdeck_eps[0] if bulk else None
                        is_skipped_episode = True
                        if not bulk:
                            self._log.debug(
                                "Selecting skipped episode (no ondeck available)",
                                show_id=my_showid,
                                episode_id=on_deck_epid
                            )
                    
                    # Build episode ID lists
                    on_deck_list = [
                        x['episodeid'] for x in ondeck_eps
                    ] if ondeck_eps else []
                    off_deck_list = [
                        x['episodeid'] for x in offdeck_eps
                    ] if offdeck_eps else []
                    
                    # Track logic time (everything before cache)
                    _proc_logic_time += time.perf_counter() - _logic_start
                    
                    # Cache episode data in window properties
                    _cache_start = time.perf_counter()
                    written = self._episode_tracker.cache_next_episode(
                        cast(int, on_deck_epid), my_showid,
                        on_deck_list, off_deck_list,
                        count_uweps, count_weps,
                        is_skipped=is_skipped_episode,
                        quiet=bulk,
                        ep_data=selected_ep_data,
                        write_through=write_random_through or not is_random_show,
                    )
                    _proc_cache_time += time.perf_counter() - _cache_start
                    if written is False:
                        _proc_shows_unchanged += 1
                    
                    # Add to tracked shows
                    if my_showid not in self._state.shows_with_next_episodes:
                        self._state.shows_with_next_episodes.append(my_showid)

            if random_ids:
                self._log.debug(
                    "Random-order picks",
                    event="random_pick.refresh",
                    kept=picks_kept,
                    repicked=picks_made,
                    read_failed=picks_read_failed,
                    written_through=write_random_through,
                )

            # Drop fully-watched shows from the local list (the no-episodes
            # branch already removed its own shows inside the loop).
            for show_id in dropped:
                self._remove_from_shows_with_next_episodes(show_id)

            # Delete the shared rows once, outside the batch transaction, only
            # on the shared backend. Then advance our local sync revision so the
            # delete's rev bump does not trigger a spurious self-sync.
            if to_delete and is_shared_storage():
                shared_storage = cast(SharedDatabaseStorage, storage)
                shared_storage.db.delete_show_tracking(list(to_delete))
                storage.mark_refreshed(shared_storage.db.get_global_rev())

            # Another instance wrote these shows while the batch ran, so their
            # shared rows are newer than what this refresh derived and were
            # left alone. Read each again from Kodi, which by now has that
            # instance's change, so this box's properties match its row.
            conflicts = storage.batch_conflicts() if bulk else set()
            if conflicts:
                self._log.info("Shows changed by another instance during refresh",
                               event="sync.refresh_conflict",
                               count=len(conflicts))
                self.refresh_show_episodes(showids=sorted(conflicts))

            # Log processing breakdown
            if bulk:
                self._log.debug(
                    "Processing loop breakdown",
                    shows_iterated=_proc_shows_iterated,
                    shows_with_episodes=_proc_shows_with_eps,
                    shows_unchanged=_proc_shows_unchanged,
                    logic_ms=round(_proc_logic_time * 1000, 1),
                    cache_ms=round(_proc_cache_time * 1000, 1)
                )
            
            # Mark end of main processing loop (for bulk timing breakdown)
            if timer is not None:
                timer.mark("processing")
            
            # Episode durations and stream details (bulk mode only)
            if bulk and episodes_by_show:
                self._update_analysis_caches(episodes_by_show, timer)

            # Flush batched playlist writes
            if bulk and (self._settings.playlist_export_episodes or 
                         self._settings.playlist_export_tvshows):
                # Build filter set if filtering is enabled
                filter_show_ids = None
                if self._settings.smartplaylist_filter_enabled:
                    playlist_path = self._settings.user_playlist_path
                    if playlist_path and playlist_path not in ('none', 'empty', ''):
                        filter_show_ids = set(
                            extract_showids_from_playlist(playlist_path, silent=True)
                        )
                
                flush_playlist_batch(
                    episode_enabled=self._settings.playlist_export_episodes,
                    tvshow_enabled=self._settings.playlist_export_tvshows,
                    filter_show_ids=filter_show_ids
                )
                if timer is not None:
                    timer.mark("playlists")
            
            # Update window property with tracked shows
            self._window.setProperty(
                PROP_SHOWS_WITH_NEXT_EPISODES,
                str(self._state.shows_with_next_episodes)
            )
        
        if not bulk:
            self._log.debug("Episode processing complete")
    
    # =========================================================================
    # Smart Playlist Management
    # =========================================================================
    
    def _update_smartplaylist(
        self,
        tvshowid: Union[int, str],
        remove: bool = False,
        quiet: bool = False,
    ) -> None:
        """
        Update smart playlists for a TV show.
        
        Maintains two sets of five smart playlists (Episode and TVShow types):
        - "All Shows": Every show with an ondeck episode
        - "Continue Watching": Shows where next episode > 1
        - "Start Fresh": Shows where next episode = 1
        - "Show Premieres": Shows at S01E01 (brand new shows)
        - "Season Premieres": Shows at S02E01+ (new season)
        
        Args:
            tvshowid: The TV show ID.
            remove: If True, remove show from all playlists.
            quiet: If True, suppress debug logging (for bulk operations).
        """
        # Check if at least one playlist type is enabled
        episode_enabled = self._settings.playlist_export_episodes
        tvshow_enabled = self._settings.playlist_export_tvshows
        
        if not (episode_enabled or tvshow_enabled) or tvshowid == 'temp':
            return
        
        # Ensure tvshowid is an integer for playlist operations
        try:
            show_id = int(tvshowid)
        except (ValueError, TypeError):
            if not quiet:
                self._log.debug(
                    "Smart playlist update skipped - invalid show ID",
                    show_id=tvshowid
                )
            return
        
        # Check filter for non-batch mode (batch mode handles filtering in flush)
        if not is_batch_mode() and self._settings.smartplaylist_filter_enabled:
            playlist_path = self._settings.user_playlist_path
            if playlist_path and playlist_path not in ('none', 'empty', ''):
                allowed_shows = set(
                    extract_showids_from_playlist(playlist_path, silent=True)
                )
                if show_id not in allowed_shows:
                    if not quiet:
                        self._log.debug(
                            "Smart playlist update skipped - show not in filter",
                            show_id=show_id
                        )
                    return
        
        show_data = fetch_show_episode_data(show_id)
        if not show_data:
            if not quiet:
                self._log.debug(
                    "Smart playlist update skipped - no show data",
                    show_id=show_id
                )
            return
        
        filename = show_data['filename']
        show_title = show_data['show_title']
        episode_number = show_data['episode_number']
        season_number = show_data['season_number']
        has_resume = show_data['has_resume']

        if remove:
            remove_show_from_all_playlists(
                show_id,
                episode_enabled=episode_enabled,
                tvshow_enabled=tvshow_enabled,
                quiet=quiet
            )
            if not quiet:
                self._log.debug(
                    "Show removed from smart playlists",
                    show_id=show_id
                )
        else:
            category = get_show_category(episode_number, has_resume=has_resume)
            premiere_category = get_premiere_category(season_number, episode_number, has_resume=has_resume)
            
            update_show_in_playlists(
                show_id,
                filename,
                show_title,
                category,
                premiere_category,
                episode_enabled=episode_enabled,
                tvshow_enabled=tvshow_enabled,
                quiet=quiet
            )
            if not quiet:
                self._log.debug(
                    "Show added to smart playlists",
                    show_id=show_id,
                    category=category,
                    premiere_category=premiere_category
                )
    
    # =========================================================================
    # Settings and Callbacks
    # =========================================================================
    
    def _get_playback_settings(self) -> PlaybackSettings:
        """
        Get current playback settings for PlaybackMonitor.
        
        Returns:
            PlaybackSettings with current configuration.
        """
        return PlaybackSettings(
            previous_episode_check=self._settings.previous_episode_check,
            nextprompt=self._settings.nextprompt,
            nextprompt_in_playlist=self._settings.nextprompt_in_playlist,
            playlist_notifications=self._settings.playlist_notifications,
            resume_partials_tv=self._settings.resume_partials_tv,
            resume_partials_movies=self._settings.resume_partials_movies,
            movies_random_start=get_bool_setting('movies_random_start'),
            promptdefaultaction=self._settings.promptdefaultaction,
            promptduration=self._settings.promptduration,
            playlist_continuation=self._settings.playlist_continuation,
            playlist_continuation_duration=self._settings.playlist_continuation_duration,
            playlist_continuation_default_action=self._settings.playlist_continuation_default_action,
        )
    
    def _on_settings_changed(self) -> None:
        """
        Handle settings changes from LibraryMonitor.

        Reloads all settings and updates component configurations.
        """
        # Written by settings sync, not the user: handled as received, and
        # never sent back.
        received_keys = _received_marker(self._window.getProperty(PROP_SYNC_APPLYING))

        # Store old values before reload for change detection
        old_maintainsmartplaylist = self._settings.maintainsmartplaylist
        old_include_positioned_specials = self._settings.include_positioned_specials
        
        # Check if multi_instance_sync setting changed
        new_sync_enabled = get_bool_setting(SETTING_MULTI_INSTANCE_SYNC)
        sync_changed = new_sync_enabled != self._sync_enabled
        
        if sync_changed:
            self._log.info(
                "Multi-instance sync setting changed",
                event="settings.sync_toggle",
                enabled=new_sync_enabled
            )
            if not new_sync_enabled:
                from resources.lib.data.shared_db import SharedDatabase
                SharedDatabase.clear_advertised_config(reason="setting_disabled")
                self._stop_settings_sync()
            reset_storage()
            self._sync_enabled = new_sync_enabled
            if new_sync_enabled:
                self._sync_tick_counter = 0
                self._last_sync_rev = 0
                self._last_sync_updated_at = None
                # Joining adopts the values other boxes saved, so this save's
                # synced settings are treated as received, not as edits.
                self._start_settings_sync()
                received_keys = set(SYNCED_IDS)

        self._reload_settings(received_keys=received_keys)

        # Re-initialize storage if sync setting was just enabled
        if sync_changed and new_sync_enabled:
            self._initialize_storage()
            init_display_settings(xbmcaddon.Addon())
        
        # Check if smart playlist setting was just enabled
        # Now self._settings has the new value, so _update_smartplaylist will work
        if not old_maintainsmartplaylist and self._settings.maintainsmartplaylist:
            self._log.info(
                "Smart playlist enabled, updating all shows",
                event="smartplaylist.enable",
                show_count=len(self._state.shows_with_next_episodes)
            )
            for show_id in self._state.shows_with_next_episodes:
                self._update_smartplaylist(show_id, quiet=True)
        
        # Check if positioned specials setting changed
        if old_include_positioned_specials != self._settings.include_positioned_specials:
            self._log.info(
                "Positioned specials setting changed, refreshing all shows",
                event="settings.specials_toggle",
                enabled=self._settings.include_positioned_specials
            )
            self.refresh_show_episodes(showids=self._all_shows_list, bulk=True)

        if received_keys and self._settings.received_random_changes:
            self._adopt_shared_rows(self._settings.received_random_changes)

        # Last, so a send happens only after this box acted on the change.
        if self._shared_settings is not None and not received_keys:
            merged = self._shared_settings.on_local_change()
            # Other boxes' changes merged into the send: handled now, so
            # the settings callback for that write finds nothing new.
            if merged:
                self._apply_received_settings(set(merged))
            self._apply_clone_changes()
            # After the last settings write: the Shared settings window takes
            # this as the sign that it may write again.
            self._publish_sync_status()

    def load_initial_settings(self) -> None:
        """
        Load initial settings at service startup.
        
        Called before initialize() to ensure settings are available
        for component creation.
        """
        # A fresh Addon each time: Kodi gives every Addon object its own copy
        # of the settings, and a write through one saves that whole copy, so
        # the service's startup object would put back values written since
        # (by settings sync, or the user in the settings dialog).
        self._settings = load_settings(
            firstrun=True,
            window=self._window,
            addon=xbmcaddon.Addon(),
            logger=self._log,
            on_add_random_show=self._add_to_shows_with_next_episodes,
            on_reshuffle_random_shows=self._reshuffle_random_order_shows,
            on_store_next_ep=lambda *_args: None,  # Not ready yet
            on_remove_show=self._remove_from_shows_with_next_episodes,
            on_update_smartplaylist=lambda *_args: None,  # Not ready yet
            shows_with_next_episodes=self._state.shows_with_next_episodes,
        )
        
        self._log.info("Initial settings loaded", event="settings.load")
    
    def _initialize_storage(self) -> None:
        """
        Initialize storage backend and perform migration if needed.
        
        When multi-instance sync is first enabled and the shared database
        is empty, migrate existing window property data to the database.
        Uses atomic locking to handle race conditions when multiple
        instances start simultaneously.
        
        When database already has data, validate stored show IDs against
        current Kodi library and migrate/cleanup as needed.
        """
        storage = get_storage()
        
        # Only perform migration for shared database storage
        if not isinstance(storage, SharedDatabaseStorage):
            return
        
        # Check if database is empty (first-time enable)
        if storage.db.is_empty():
            # First-time migration: move window props to database
            self._migrate_to_shared_storage(storage)
        else:
            # Database has existing data - validate IDs against current library
            self._validate_storage_ids(storage)
            self._prune_shared_cache_rows(storage)

        # Seed the change-detection watermark so the first post-startup sync
        # only consumes rows written after now (local state is current after
        # the startup refresh / migration above).
        self._last_sync_updated_at = storage.db.get_max_updated_at()
    
    def _migrate_to_shared_storage(self, storage: SharedDatabaseStorage) -> None:
        """
        Migrate window property data to shared database (first-time enable).
        
        Args:
            storage: The SharedDatabaseStorage instance.
        """
        import os
        import socket
        
        # Check if we have any data to migrate
        if not self._state.shows_with_next_episodes:
            self._log.debug("No local data to migrate")
            return
        
        # Generate unique instance ID for migration lock
        instance_id = f"{socket.gethostname()}-{os.getpid()}"
        
        # Try to claim migration lock (first-writer-wins)
        if storage.db.try_claim_migration(instance_id):
            try:
                self._log.info(
                    "Starting migration to shared database",
                    event="storage.migration_start",
                    instance_id=instance_id,
                    show_count=len(self._state.shows_with_next_episodes)
                )
                
                migrated_count = 0
                with storage.batch_write(
                    list(self._state.shows_with_next_episodes)
                ):
                    for show_id in self._state.shows_with_next_episodes:
                        # Get data from window properties
                        episode_id_str = self._window.getProperty(f"EasyTV.{show_id}.EpisodeID")
                        if not episode_id_str:
                            continue
                        
                        ondeck_str = self._window.getProperty(f"EasyTV.{show_id}.ondeck_list")
                        offdeck_str = self._window.getProperty(f"EasyTV.{show_id}.offdeck_list")
                        watched_str = self._window.getProperty(f"EasyTV.{show_id}.CountWatchedEps")
                        unwatched_str = self._window.getProperty(f"EasyTV.{show_id}.CountUnwatchedEps")
                        show_title = self._window.getProperty(f"EasyTV.{show_id}.TVshowTitle")
                        year_str = self._window.getProperty(f"EasyTV.{show_id}.Year")
                        
                        try:
                            ondeck_list = ast.literal_eval(ondeck_str) if ondeck_str else []
                        except (ValueError, SyntaxError):
                            ondeck_list = []
                        
                        try:
                            offdeck_list = ast.literal_eval(offdeck_str) if offdeck_str else []
                        except (ValueError, SyntaxError):
                            offdeck_list = []
                        
                        try:
                            watched_count = int(watched_str) if watched_str else 0
                        except ValueError:
                            watched_count = 0
                        
                        try:
                            unwatched_count = int(unwatched_str) if unwatched_str else 0
                        except ValueError:
                            unwatched_count = 0
                        
                        try:
                            show_year = int(year_str) if year_str else None
                        except ValueError:
                            show_year = None
                        
                        # Write to shared storage
                        try:
                            storage.set_ondeck(show_id, {
                                'show_title': show_title,
                                'show_year': show_year,
                                'ondeck_episode_id': int(episode_id_str),
                                'ondeck_list': ondeck_list,
                                'offdeck_list': offdeck_list,
                                'watched_count': watched_count,
                                'unwatched_count': unwatched_count,
                            })
                            migrated_count += 1
                        except Exception as e:
                            self._log.warning(
                                "Failed to migrate show",
                                event="storage.migration_show_error",
                                show_id=show_id,
                                error=str(e)
                            )
                
                self._log.info(
                    "Migration to shared database complete",
                    event="storage.migration_complete",
                    migrated_count=migrated_count
                )
                
            finally:
                storage.db.release_migration_lock()
        else:
            self._log.info(
                "Migration handled by another instance",
                event="storage.migration_skipped"
            )
    
    def _prune_shared_cache_rows(self, storage: SharedDatabaseStorage) -> None:
        """
        Remove shared analysis rows of shows that are no longer in the library.

        Uses every show id in the library, not only shows with unwatched
        episodes: a fully watched show keeps its rows. Tracking-based orphan
        cleanup cannot do this, because a finished show has no tracking row.
        A failed or empty library query removes nothing.
        """
        result = json_query(build_all_show_ids_query(), True)
        library_ids = {show['tvshowid'] for show in result.get('tvshows', [])
                       if 'tvshowid' in show}
        if not library_ids:
            return
        try:
            storage.db.delete_cache_rows_not_in(library_ids)
        except Exception as e:
            self._log.warning("Could not remove analysis rows of removed shows",
                              event="storage.cache_prune_error", error=str(e))

    def _validate_storage_ids(self, storage: SharedDatabaseStorage) -> None:
        """
        Validate stored show IDs against current Kodi library.
        
        Handles library rebuilds where show IDs may have shifted.
        Shows are matched by title+year, and orphaned shows are cleaned up.
        
        Args:
            storage: The SharedDatabaseStorage instance.
        """
        # Build current_shows dictionary from window properties
        # Format: {show_id: (title, year)}
        current_shows: Dict[int, Tuple[str, Optional[int]]] = {}
        
        for show_id in self._all_shows_list:
            title = self._window.getProperty(f"EasyTV.{show_id}.TVshowTitle")
            year_str = self._window.getProperty(f"EasyTV.{show_id}.Year")
            
            try:
                year = int(year_str) if year_str else None
            except ValueError:
                year = None
            
            # Only include shows with titles (indicates they were processed)
            if title:
                current_shows[show_id] = (title, year)
        
        if not current_shows:
            self._log.debug("No current shows to validate against")
            return
        
        try:
            migrated, orphaned, valid = storage.db.validate_and_migrate_ids(current_shows)
            
            if migrated > 0 or orphaned > 0:
                self._log.info(
                    "Show ID validation completed",
                    event="storage.id_validation",
                    valid=valid,
                    migrated=migrated,
                    orphaned=orphaned
                )
            else:
                self._log.debug(
                    "Show ID validation completed, all IDs valid",
                    valid=valid
                )
                
        except Exception as e:
            self._log.warning(
                "Show ID validation failed",
                event="storage.id_validation_error",
                error=str(e)
            )
