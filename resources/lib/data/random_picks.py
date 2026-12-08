"""
EasyTV random-order picks kept on the box.

A random-order show's current pick lives in the Home window property
EasyTV.<show_id>.EpisodeID, which Kodi drops on restart. This module keeps a
copy in addon_data so the next start finds the same pick instead of making a
new one.

File:
    Location: special://profile/addon_data/<addon id>/random_picks.json

    The main add-on's file is written by the background service; a clone,
    which has no service, keeps its own picks in its own addon_data
    (see clone_picks.py).

    Format:
        {"version": 1, "picks": {"123": 4567}}

    A missing or unreadable file means "no picks yet".

Logging:
    Logger: 'data' (via get_logger)
    Key events:
        - random_picks.load_error (WARNING): File unreadable, starting without picks
        - random_picks.save (DEBUG): Picks written
        - random_picks.save_error (WARNING): Picks could not be written
    See LOGGING.md for full guidelines.
"""
from __future__ import annotations

import json
import os
from typing import Dict, Iterable, List, Optional

import xbmcgui
import xbmcvfs

from resources.lib.constants import (
    DEFAULT_ADDON_ID,
    KODI_HOME_WINDOW_ID,
    PROPERTY_PREFIX,
    RANDOM_PICKS_FILENAME,
    RANDOM_PICKS_VERSION,
)
from resources.lib.utils import get_logger

log = get_logger('data')

WINDOW = xbmcgui.Window(KODI_HOME_WINDOW_ID)

_picks_file_paths: Dict[str, str] = {}


def get_picks_file_path(addon_id: str = DEFAULT_ADDON_ID) -> str:
    """Filesystem path of an add-on's random_picks.json, creating addon_data if needed."""
    path = _picks_file_paths.get(addon_id)
    if path is None:
        data_dir = xbmcvfs.translatePath(f"special://profile/addon_data/{addon_id}/")
        if not xbmcvfs.exists(data_dir):
            xbmcvfs.mkdirs(data_dir)
        path = _picks_file_paths[addon_id] = os.path.join(data_dir, RANDOM_PICKS_FILENAME)
    return path


def _as_id(value: object) -> Optional[int]:
    """An int id from a JSON key or value; None for anything else."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return None
    return None


def load_random_picks(addon_id: str = DEFAULT_ADDON_ID) -> Dict[int, int]:
    """The saved picks as {show_id: episode_id}; {} when there are none."""
    path = get_picks_file_path(addon_id)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        log.warning("Random picks file unreadable", event="random_picks.load_error",
                    error=str(e))
        return {}
    raw = data.get('picks') if isinstance(data, dict) else None
    if not isinstance(raw, dict):
        return {}
    picks: Dict[int, int] = {}
    for key, value in raw.items():
        show_id, episode_id = _as_id(key), _as_id(value)
        if show_id is not None and episode_id is not None and not isinstance(value, str):
            picks[show_id] = episode_id
    return picks


def save_random_picks(picks: Dict[int, int], addon_id: str = DEFAULT_ADDON_ID) -> bool:
    """Write the picks atomically. Returns False on failure; never raises."""
    path = get_picks_file_path(addon_id)
    tmp_path = f"{path}.tmp"
    try:
        payload = json.dumps({
            'version': RANDOM_PICKS_VERSION,
            'picks': {str(k): v for k, v in sorted(picks.items())},
        })
        with open(tmp_path, 'w', encoding='utf-8') as f:
            f.write(payload)
        # A crash mid-write must leave the previous file, not a truncated one.
        os.replace(tmp_path, path)
    except (OSError, TypeError, ValueError) as e:
        log.warning("Random picks could not be saved", event="random_picks.save_error",
                    error=str(e))
        return False
    log.debug("Random picks saved", event="random_picks.save", count=len(picks))
    return True


def _window_pick(show_id: int) -> Optional[int]:
    return _as_id(WINDOW.getProperty(f"{PROPERTY_PREFIX}.{show_id}.EpisodeID"))


def read_local_picks(show_ids: Iterable[int]) -> Dict[int, int]:
    """This box's current picks: the window property, else the saved file."""
    saved: Optional[Dict[int, int]] = None
    picks: Dict[int, int] = {}
    for show_id in show_ids:
        episode_id = _window_pick(show_id)
        if episode_id is None:
            if saved is None:
                saved = load_random_picks()
            episode_id = saved.get(show_id)
        if episode_id is not None:
            picks[show_id] = episode_id
    return picks


class RandomPickRecorder:
    """Keeps random_picks.json in step with the window properties.

    Recording from the window properties covers every path that moves a
    pick (refresh, reshuffle, the switch to the next episode after one is
    watched) without each of them having to save.
    """

    def __init__(self) -> None:
        self._saved: Optional[Dict[int, int]] = None
        # The picks whose save last failed. record() runs every tick, so a
        # save that keeps failing (read-only or full disk) is retried only
        # once the picks change, not ten times a second.
        self._failed: Optional[Dict[int, int]] = None

    def record(self, random_show_ids: List[int]) -> None:
        """Save the current picks of ``random_show_ids`` when they changed."""
        if self._saved is None:
            self._saved = load_random_picks()
        current: Dict[int, int] = {}
        for show_id in random_show_ids:
            episode_id = _window_pick(show_id)
            if episode_id is None:
                # Not refreshed yet this session: keep what the file holds.
                episode_id = self._saved.get(show_id)
            if episode_id is not None:
                current[show_id] = episode_id
        if current == self._saved or current == self._failed:
            return
        if save_random_picks(current):
            self._saved = current
            self._failed = None
        else:
            self._failed = current
