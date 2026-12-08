#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
#  Copyright (C) 2024-2026 Rouzax
#
#  SPDX-License-Identifier: GPL-3.0-or-later
#  See LICENSE.txt for more information.
#
"""
Analysis cache store for EasyTV.

Decides where the bulk refresh loads the duration and stream-details caches
from and saves them to. With multi-instance sync on, the caches live in the
shared database, so one box's analysis serves every box; the local JSON
files are kept as a mirror and read only when the database cannot be used.
Without sync, the JSON files are used exactly as before.

Database rows are untrusted input (another EasyTV version, corruption, or
anyone holding the database credentials can write them), so every row is
checked before use. An invalid row is dropped, which makes the bulk refresh
analyse that show again; an invalid episode inside a valid row is dropped on
its own, so one bad stream value cannot make a show re-analyse forever.

Logging:
    Logger: 'data' (via get_logger)
    Key events:
        - cache.rows_invalid (WARNING): Invalid shared cache rows or episodes dropped
        - cache.seed (INFO): Shows missing from the shared caches added from local JSON
        - cache.shared_load_error (WARNING): Shared caches unreadable, local JSON used
        - cache.shared_save (DEBUG): Recomputed shows written to the shared caches
        - cache.shared_save_error (WARNING): Shared cache write failed
    See LOGGING.md for full guidelines.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Dict, Optional, Set

from resources.lib.constants import DURATION_CACHE_VERSION, STREAMDETAILS_CACHE_VERSION
from resources.lib.data.duration_cache import load_duration_cache, save_duration_cache
from resources.lib.data.streamdetails_cache import (
    load_streamdetails_cache,
    save_streamdetails_cache,
)
from resources.lib.utils import get_logger

if TYPE_CHECKING:
    from resources.lib.data.shared_db import SharedDatabase

log = get_logger('data')

MAX_SECONDS = 86_400
MAX_CHANNELS = 32
MAX_COUNT = 100_000
MAX_EPISODES = 20_000
MAX_SUBTITLES = 100
MAX_FIELD_CHARS = 64
# The title is informational and real titles exceed the field limit, so it
# is held to the column width instead.
MAX_TITLE_CHARS = 255

_STREAM_TEXT_FIELDS = ('resolution', 'video_codec', 'hdr', 'audio_codec')


@dataclass
class AnalysisCaches:
    """Caches for one bulk refresh, in the JSON file shape."""
    duration: Dict[str, Any]
    streamdetails: Dict[str, Any]
    local_duration: Dict[str, Any]
    local_streamdetails: Dict[str, Any]
    shared: bool
    # Per table: shows the database lacks (filled from this box's JSON for
    # this refresh) and shows whose database row failed validation.
    missing: Dict[str, Set[int]] = field(default_factory=dict)
    invalid: Dict[str, Set[int]] = field(default_factory=dict)


def _is_number(value: Any, high: int) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and 0 <= value <= high)


def _is_text(value: Any, limit: int) -> bool:
    if not isinstance(value, str) or len(value) >= limit:
        return False
    try:
        value.encode('utf-8')
    except UnicodeEncodeError:
        return False
    return True


def valid_duration_row(row: Any) -> Optional[Dict[str, Any]]:
    """Return a checked duration entry, or None when the row is unusable."""
    if not isinstance(row, dict):
        return None
    if not _is_number(row.get('median_seconds'), MAX_SECONDS):
        return None
    if not _is_number(row.get('episode_count'), MAX_COUNT):
        return None
    title = row.get('title')
    calculated_at = row.get('calculated_at')
    return {
        'title': title if _is_text(title, MAX_TITLE_CHARS + 1) else '',
        'median_seconds': row['median_seconds'],
        'episode_count': row['episode_count'],
        'calculated_at': (calculated_at
                          if _is_text(calculated_at, MAX_FIELD_CHARS) else ''),
    }


def _valid_episode(info: Any) -> bool:
    if not isinstance(info, dict):
        return False
    if not _is_number(info.get('duration'), MAX_SECONDS):
        return False
    if not _is_number(info.get('channels'), MAX_CHANNELS):
        return False
    if not all(_is_text(info.get(f), MAX_FIELD_CHARS) for f in _STREAM_TEXT_FIELDS):
        return False
    subtitles = info.get('subtitles')
    return (isinstance(subtitles, list) and len(subtitles) <= MAX_SUBTITLES
            and all(_is_text(s, MAX_FIELD_CHARS) for s in subtitles))


def _is_id(key: Any) -> bool:
    try:
        int(key)
    except (TypeError, ValueError):
        return False
    return True


def valid_streamdetails_row(row: Any) -> Optional[Dict[str, Any]]:
    """
    Return a checked stream-details entry, or None when the row is unusable.

    Invalid episodes are left out of the returned entry.
    """
    if not isinstance(row, dict):
        return None
    if not _is_number(row.get('episode_count'), MAX_COUNT):
        return None
    episodes = row.get('episodes')
    if not isinstance(episodes, dict) or len(episodes) > MAX_EPISODES:
        return None
    return {
        'episode_count': row['episode_count'],
        'episodes': {str(k): v for k, v in episodes.items()
                     if _is_id(k) and _valid_episode(v)},
    }


def _checked(
    rows: Dict[Any, Any],
    check: Callable[[Any], Optional[Dict[str, Any]]],
    episodes_of: Optional[Callable[[Any], int]] = None,
) -> tuple[Dict[int, Dict[str, Any]], Set[int], int]:
    """Checked rows keyed by int id, the ids of dropped rows, dropped episodes."""
    kept: Dict[int, Dict[str, Any]] = {}
    dropped_rows: Set[int] = set()
    dropped_episodes = 0
    for key, row in rows.items():
        entry = check(row) if _is_id(key) else None
        if entry is None:
            if _is_id(key):
                dropped_rows.add(int(key))
            continue
        if episodes_of is not None:
            dropped_episodes += episodes_of(row) - len(entry['episodes'])
        kept[int(key)] = entry
    return kept, dropped_rows, dropped_episodes


def _episode_count(row: Any) -> int:
    return len(row['episodes'])


def _as_cache(version: int, shows: Dict[int, Dict[str, Any]]) -> Dict[str, Any]:
    return {'version': version, 'shows': {str(k): v for k, v in shows.items()}}


def load_analysis_caches(db: Optional[SharedDatabase]) -> AnalysisCaches:
    """
    Load both caches for a bulk refresh. Writes nothing.

    Shared mode returns the database's rows, plus this box's own entry for
    any show whose database row is missing or invalid; those shows are
    written back by ``save_analysis_caches``, from the refreshed cache, so
    only shows still in the library with their current episode count reach
    the database. Any database error falls back to the JSON files for this
    refresh.
    """
    local_duration = load_duration_cache()
    local_streamdetails = load_streamdetails_cache()
    json_only = AnalysisCaches(local_duration, local_streamdetails,
                               local_duration, local_streamdetails, False)
    if db is None or not db.cache_tables_ready:
        return json_only

    try:
        duration, bad_d, _ = _checked(
            db.get_cache_rows('duration_cache'), valid_duration_row)
        local_d, _, _ = _checked(
            {k: v for k, v in local_duration.get('shows', {}).items()
             if not _is_id(k) or int(k) not in duration},
            valid_duration_row)
        missing_d = set(local_d) - bad_d
        duration.update(local_d)

        # Stream-details payloads are large. A show whose shared row has the
        # same episode count as this box's own entry was analysed from the
        # same library, so the local payload is used and the shared one is
        # not read; only shows this box lacks or counts differently are.
        local_sd_shows = local_streamdetails.get('shows', {})
        db_counts = db.get_cache_counts('streamdetails_cache')
        reused: Dict[int, Dict[str, Any]] = {}
        to_read = []
        for show_id, count in db_counts.items():
            entry = local_sd_shows.get(str(show_id))
            if (isinstance(entry, dict) and entry.get('episodes')
                    and entry.get('episode_count') == count):
                reused[show_id] = entry
            else:
                to_read.append(show_id)
        streamdetails, bad_s, bad_eps = _checked(
            db.get_cache_rows('streamdetails_cache', show_ids=to_read)
            if to_read else {},
            valid_streamdetails_row, _episode_count)
        streamdetails.update(reused)
        local_s, _, _ = _checked(
            {k: v for k, v in local_sd_shows.items()
             if not _is_id(k) or int(k) not in streamdetails},
            valid_streamdetails_row, _episode_count)
        missing_s = set(local_s) - set(db_counts)
        streamdetails.update(local_s)

        if bad_d or bad_s or bad_eps:
            log.warning("Invalid shared cache rows dropped",
                        event="cache.rows_invalid", duration_rows=len(bad_d),
                        streamdetails_rows=len(bad_s), episodes=bad_eps)
    except Exception as e:
        log.warning("Shared caches unavailable, using local caches",
                    event="cache.shared_load_error", error=str(e))
        return json_only

    return AnalysisCaches(
        _as_cache(DURATION_CACHE_VERSION, duration),
        _as_cache(STREAMDETAILS_CACHE_VERSION, streamdetails),
        local_duration, local_streamdetails, True,
        missing={'duration_cache': missing_d, 'streamdetails_cache': missing_s},
        invalid={'duration_cache': bad_d, 'streamdetails_cache': bad_s})


def save_analysis_caches(
    db: Optional[SharedDatabase],
    loaded: AnalysisCaches,
    duration: Dict[str, Any],
    duration_changed: Set[int],
    streamdetails: Dict[str, Any],
    streamdetails_changed: Set[int],
) -> None:
    """
    Save the caches after a bulk refresh. Never raises.

    Written to the database, from the refreshed (pruned) cache: shows
    recomputed in this refresh and shows whose database row was invalid
    (upsert), and shows the database lacked (seeding; a row another box
    wrote meanwhile wins). Nothing is pruned there: removing rows of shows
    that left the library belongs to the shared database. The JSON mirror
    is rewritten when something changed or when it no longer matches.
    """
    if not loaded.shared or db is None:
        if duration_changed:
            save_duration_cache(duration)
        if streamdetails_changed:
            save_streamdetails_cache(streamdetails)
        return

    seeded: Dict[str, int] = {}
    for table, data, changed in (
            ('duration_cache', duration, duration_changed),
            ('streamdetails_cache', streamdetails, streamdetails_changed)):
        shows = data.get('shows', {})
        upsert_ids = set(changed) | loaded.invalid.get(table, set())
        seed_ids = loaded.missing.get(table, set()) - upsert_ids
        for ids, only_missing in ((upsert_ids, False), (seed_ids, True)):
            rows = {k: shows[str(k)] for k in ids if str(k) in shows}
            if not rows:
                continue
            try:
                db.write_cache_rows(table, rows, only_missing=only_missing)
                if only_missing:
                    seeded[table] = len(rows)
                else:
                    log.debug("Shared cache updated", event="cache.shared_save",
                              table=table, shows=len(rows))
            except Exception as e:
                log.warning("Shared cache write failed",
                            event="cache.shared_save_error",
                            table=table, shows=len(rows), error=str(e))
    if seeded:
        log.info("Shared caches seeded from local caches", event="cache.seed",
                 duration=seeded.get('duration_cache', 0),
                 streamdetails=seeded.get('streamdetails_cache', 0))

    if duration_changed or duration.get('shows') != loaded.local_duration.get('shows'):
        save_duration_cache(duration)
    if (streamdetails_changed
            or streamdetails.get('shows') != loaded.local_streamdetails.get('shows')):
        save_streamdetails_cache(streamdetails)
