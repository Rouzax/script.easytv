"""
EasyTV random-order picks for clones.

A clone has no background service, so it picks a show's on-deck episode in
its own script process from the pools the main service publishes
(EasyTV.<show_id>.ondeck_list / offdeck_list). For a show in the clone's
random-order list the pick follows one rule, so it stays put until watched:

    1. The main add-on also has the show in random order and its pick is
       still in the pool: use it, so clone and main show the same episode.
    2. Else the clone's saved pick is still in the pool: keep it.
    3. Else pick at random from the pool.

The clone's picks are saved in its own addon_data (random_picks.json via
random_picks.py), never in the main add-on's file. Shows outside the clone's
random-order list keep the sequential rule: first on-deck, else first
off-deck episode.

Logging:
    Logger: 'data' (via get_logger)
    Key events: none of its own; random_picks.py logs loads and saves.
    See LOGGING.md for full guidelines.
"""
from __future__ import annotations

import ast
import random
from typing import Dict, List, Optional, Set

import xbmcgui

from resources.lib.constants import KODI_HOME_WINDOW_ID, PROPERTY_PREFIX
from resources.lib.data.random_picks import load_random_picks, save_random_picks

WINDOW = xbmcgui.Window(KODI_HOME_WINDOW_ID)


def choose_clone_pick(
    pool: List[int],
    main_is_random: bool,
    main_pick: Optional[int],
    saved_pick: Optional[int],
) -> Optional[int]:
    """The episode a clone shows for one of its random-order shows.

    pool is the show's unwatched episodes (on-deck then off-deck); None when
    it is empty.
    """
    if not pool:
        return None
    if main_is_random and main_pick in pool:
        return main_pick
    if saved_pick in pool:
        return saved_pick
    return random.choice(pool)


def _main_random_shows() -> Set[int]:
    """The main add-on's random-order shows; empty when unset or unreadable."""
    try:
        shows = ast.literal_eval(WINDOW.getProperty(f"{PROPERTY_PREFIX}.random_order_shows") or "[]")
        return {int(s) for s in shows}
    except (ValueError, SyntaxError, TypeError):
        return set()


def _main_pick(show_id: int) -> Optional[int]:
    try:
        return int(WINDOW.getProperty(f"{PROPERTY_PREFIX}.{show_id}.EpisodeID"))
    except ValueError:
        return None


class ClonePicks:
    """One clone's on-deck picks for a Browse render or a playlist build.

    Call pick() per show, then save() once: it writes the clone's file only
    when a pick changed or a saved show has left the clone's random-order list.
    """

    def __init__(self, addon_id: str, random_order_shows: List[int]) -> None:
        self._addon_id = addon_id
        self._random = set(random_order_shows)
        self._main_random: Optional[Set[int]] = None
        self._saved: Optional[Dict[int, int]] = None
        self._picks: Dict[int, int] = {}
        self._changed = False

    def _load(self) -> Dict[int, int]:
        if self._saved is None:
            self._saved = load_random_picks(self._addon_id)
            self._picks = {s: e for s, e in self._saved.items() if s in self._random}
            self._changed = len(self._picks) != len(self._saved)
        return self._saved

    def pick(self, show_id: int, ondeck: List[int], offdeck: List[int]) -> Optional[int]:
        """The show's on-deck episode id for this clone; None when nothing is unwatched."""
        if show_id not in self._random:
            if ondeck:
                return ondeck[0]
            return offdeck[0] if offdeck else None
        if self._main_random is None:
            self._main_random = _main_random_shows()
        self._load()
        chosen = choose_clone_pick(list(ondeck) + list(offdeck),
                                   show_id in self._main_random,
                                   _main_pick(show_id), self._picks.get(show_id))
        if chosen is not None and chosen != self._picks.get(show_id):
            self._picks[show_id] = chosen
            self._changed = True
        return chosen

    def save(self) -> None:
        """Write the clone's picks if anything changed."""
        # Loading here also prunes shows that left the clone's random-order
        # list when no random-order show was picked in this run.
        self._load()
        if self._changed and save_random_picks(self._picks, self._addon_id):
            self._changed = False
