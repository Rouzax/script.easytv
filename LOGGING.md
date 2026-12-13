# EasyTV Logging Guide

**Version:** 1.1  
**Last Updated:** 2026-01-26

This guide covers the logging system in EasyTV for both users and developers.

---

## For Users

### Enabling Debug Logging

1. Go to **Settings** → **Advanced** → **Debugging**
2. Enable **"Enable debug logging"**
3. Reproduce the issue you're troubleshooting
4. Find the log file at: `special://profile/addon_data/script.easytv/logs/easytv.log`

### Log File Location

The debug log is stored separately from Kodi's main log:

| Platform  | Typical Path                                                                           |
| --------- | -------------------------------------------------------------------------------------- |
| Windows   | `%APPDATA%\Kodi\userdata\addon_data\script.easytv\logs\easytv.log`                     |
| Linux     | `~/.kodi/userdata/addon_data/script.easytv/logs/easytv.log`                            |
| macOS     | `~/Library/Application Support/Kodi/userdata/addon_data/script.easytv/logs/easytv.log` |
| LibreELEC | `/storage/.kodi/userdata/addon_data/script.easytv/logs/easytv.log`                     |

### Log File Management

- Maximum file size: **500KB**
- Rotated files: `easytv.1.log`, `easytv.2.log`, `easytv.3.log`
- Older files are automatically deleted when rotated

### What Gets Logged Where

| Log Level   | When Debug OFF | When Debug ON         |
| ----------- | -------------- | --------------------- |
| **ERROR**   | Kodi log only  | Kodi log + easytv.log |
| **WARNING** | Kodi log only  | Kodi log + easytv.log |
| **INFO**    | Kodi log only  | Kodi log + easytv.log |
| **DEBUG**   | Not logged     | easytv.log only       |

This design keeps Kodi's log clean while giving you detailed debug information in a separate file.

---

## For Developers

### Architecture Overview

EasyTV uses a custom `StructuredLogger` class that provides:

1. **Dual output** — INFO/WARNING/ERROR go to Kodi log; DEBUG goes to file only
2. **Structured logging** — Key-value pairs for machine-readable context
3. **Event naming** — Consistent `domain.action` event taxonomy
4. **Thread safety** — All file operations are lock-protected
5. **Automatic rotation** — Files rotate at 500KB

### Getting a Logger

```python
from resources.lib.utils import get_logger

log = get_logger('module_name')
```

Logger names by package:

| Package      | Logger Name                                      |
| ------------ | ------------------------------------------------ |
| `service/`   | `'daemon'` or `'service'`                        |
| `ui/`        | `'ui'`, `'wizard'`                                |
| `data/`      | `'data'`, `'shareddb'`, `'storage'`              |
| `playback/`  | `'playback'`                                     |
| Entry points | `'default'`, `'clone'`, `'selector'`, `'export'`, `'clear_sync'` |

### Log Levels

#### ERROR — Operation Failed

Use when an operation cannot complete. Always include `event=` with `.fail` suffix.

```python
log.error("Playlist write failed", 
          event="playlist.fail", 
          playlist=name, show=showname)
```

For exceptions, use `log.exception()` to auto-capture stack trace:

```python
try:
    risky_operation()
except Exception:
    log.exception("Operation failed", event="operation.fail", id=123)
```

#### WARNING — Unexpected but Handled

Use for fallback paths, missing data that's recovered, or unusual conditions.

```python
log.warning("Episode not in expected list", 
            event="playback.fallback",
            show_id=show_id, episode_id=ep_id)
```

#### INFO — Significant Events

Use for lifecycle events and user-visible actions. These appear in Kodi's log.

```python
log.info("Service started", event="service.start", version="4.0.9")
log.info("Playlist created", event="playlist.create", item_count=10)
```

#### DEBUG — Developer Details

Use freely for troubleshooting. Never appears in Kodi's log.

```python
log.debug("Processing shows", count=47)
log.debug("Episode found in ondeck list", position=3)
```

### Event Naming Convention

Events follow the pattern: `domain.action`

| Domain     | Used For            | Example Events                                       |
| ---------- | ------------------- | ---------------------------------------------------- |
| `service`  | Service lifecycle   | `service.start`, `service.stop`, `service.init`      |
| `settings` | Configuration       | `settings.load`, `settings.migrate`, `settings.id_shift`, `settings.validation_complete`, `settings.orphan_cleanup`, `settings.sync_toggle`, `settings.show_entry_dropped` |
| `library`  | Kodi library        | `library.refresh`, `library.fallback`                |
| `playback` | Video playback      | `playback.start`, `playback.fallback`                |
| `playlist` | Playlist operations | `playlist.create`, `playlist.start`, `playlist.fail` |
| `next`     | Next episode logic  | `next.pick`, `next.fallback`                         |
| `clone`    | Clone operations    | `clone.create`, `clone.fail`, `clone.update`, `clone.update_fail`, `clone.build_fail`, `clone.register_fail`, `clone.icon_fail`, `clone.adopt`, `clone.install`, `clone.install_fail`, `clone.name_unsafe`, `clone.auto_update`, `clone.auto_update_fail`, `clone.auto_update_list_fail` |
| `export`   | Episode export      | `export.start`, `export.complete`, `export.fail`     |
| `ui`       | User interface      | `ui.open`, `ui.select`, `ui.surprise`, `ui.fallback` |
| `selector` | Show selector, guided-question genre preset picker | `selector.save`, `selector.crash`, `selector.genres_open`, `selector.genres_save` |
| `shareddb` | Shared DB sync      | `shareddb.connect`, `shareddb.backoff`, `shareddb.write` |
| `storage`  | Storage abstraction | `storage.init_local`, `storage.init_shared`, `storage.reset` |
| `sync`     | Multi-instance sync | `sync.added`, `sync.daemon_check`, `sync.clear_requested` |
| `wizard`   | Guided flow (logger `'wizard'`) | `wizard.start`, `wizard.step`, `wizard.complete`, `wizard.cancel` |
| `filter`   | Guided flow candidate filtering (`filter.step`/`filter.apply` always logger `'data'`; `filter.base_set` logs under the caller's logger) | `filter.base_set`, `filter.step`, `filter.apply` |

### When to Add Logging

Add **INFO** logging for:
- Service/addon lifecycle events (start, stop, shutdown)
- User-initiated actions that complete successfully
- Configuration changes

Add **WARNING** logging for:
- Fallback paths taken (missing data, using defaults)
- Recoverable errors
- Unexpected but handled conditions

Add **ERROR** logging for:
- Operations that fail and cannot be recovered
- File I/O failures
- Critical missing dependencies

Add **DEBUG** logging for:
- Function entry with key parameters
- Loop iterations and counts
- Algorithm decisions
- Data transformations
- Timing information

### Timing Operations

Use `log_timing()` for expensive operations:

```python
from resources.lib.utils import get_logger, log_timing

log = get_logger('daemon')

with log_timing(log, "retrieve_show_ids"):
    result = json_query(get_unwatched_shows_query(), True)
```

This logs operation start and duration at DEBUG level.

For operations with multiple phases, use the `timer.mark()` method:

```python
with log_timing(log, "bulk_refresh", show_count=277) as timer:
    # Phase 1: Query shows
    result = json_query(get_shows_by_lastplayed_query(), True)
    timer.mark("show_query")
    
    # Phase 2: Query episodes
    episodes = json_query(build_all_episodes_query(), True)
    timer.mark("episode_query")
    
    # Phase 3: Process data
    process_episodes(episodes)
    timer.mark("processing")

# Logs: bulk_refresh completed | duration_ms=1500, show_count=277,
#       show_query_ms=50, episode_query_ms=800, processing_ms=650
```

### Standard Timing Events

The following timing events are defined in the daemon module:

| Event | Description | Phases |
|-------|-------------|--------|
| `bulk_refresh` | Startup/rescan with all shows | `show_query_ms`, `episode_query_ms`, `processing_ms`, `playlists_ms` |
| `show_refresh` | Single show refresh (playback tracking) | `show_query_ms`, `episode_query_ms`, `processing_ms` |
| `retrieve_show_ids` | Fetching show IDs from library | (no phases) |

**Example bulk_refresh output:**
```
bulk_refresh completed | duration_ms=1500, show_count=277,
    show_query_ms=50, episode_query_ms=800, processing_ms=600, playlists_ms=50
```

**Example show_refresh output:**
```
show_refresh completed | duration_ms=45, show_count=1,
    show_query_ms=10, episode_query_ms=20, processing_ms=15
```

### Module Docstrings

Every module with logging should include a Logging section:

```python
"""
Module description here.

Logging:
    Logger: 'module_name'
    Key events:
        - domain.action (LEVEL): Description
        - domain.other (LEVEL): Description
    See LOGGING.md for full guidelines.
"""
```

### Anti-Patterns to Avoid

❌ **Don't log sensitive data:**
```python
# BAD
log.debug("User credentials", password=user_password)
```

❌ **Don't use print():**
```python
# BAD
print("Debug info")

# GOOD
log.debug("Debug info")
```

❌ **Don't forget event= for INFO/WARNING/ERROR:**
```python
# BAD - missing event
log.info("Service started")

# GOOD
log.info("Service started", event="service.start")
```

❌ **Don't use error() in except blocks:**
```python
# BAD - loses stack trace
except Exception as e:
    log.error("Failed", error=str(e))

# GOOD - captures full trace
except Exception:
    log.exception("Failed", event="operation.fail")
```

❌ **Don't log in tight loops without throttling:**
```python
# BAD - floods log
for item in thousands_of_items:
    log.debug("Processing", item=item)

# GOOD - log summary
log.debug("Processing items", count=len(items))
for item in items:
    process(item)
log.debug("Processing complete")
```

### Log Output Format

#### Kodi Log
```
[EasyTV.module] message | event=domain.action, key=value, ...
```

#### easytv.log File
```
2025-01-15 14:45:12.401 [INFO ] [EasyTV.module] message | event=domain.action, key=value
2025-01-15 14:45:12.402 [DEBUG] [EasyTV.module] developer details | count=47
```

---

## Multi-Instance Sync Events

The multi-instance sync feature introduces several new logging domains for tracking database synchronization across Kodi devices.

### shareddb Events (Logger: 'shareddb')

Database connection and operations.

| Event | Level | Description |
|-------|-------|-------------|
| `shareddb.connect` | INFO | Connected to MySQL/MariaDB |
| `shareddb.reconnect` | INFO | Connection recovered after disconnect |
| `shareddb.backoff` | WARNING | Connection failed, backing off 30s |
| `shareddb.backoff_active` | WARNING | Still in backoff period |
| `shareddb.config_found` | DEBUG | Found advancedsettings.xml |
| `shareddb.config_error` | WARNING | Failed to parse advancedsettings.xml |
| `shareddb.no_video_db` | WARNING | Kodi video database not found |
| `shareddb.found_video_db` | DEBUG | Located Kodi video database |
| `shareddb.init_separate` | INFO | Using dedicated easytv database |
| `shareddb.init_fallback` | INFO | Using Kodi DB (CREATE DATABASE denied) |
| `shareddb.init_prefixed` | INFO | Using prefixed tables in Kodi DB |
| `shareddb.init_retry` | WARNING | Schema setup failed for a reason other than permissions; the connection is dropped and setup is retried on the next attempt |
| `shareddb.schema_migrate` | INFO | Schema migration applied |
| `shareddb.migration_claimed` | INFO | Migration lock acquired |
| `shareddb.migration_lock_stolen` | WARNING | Stale lock stolen (crashed instance) |
| `shareddb.migration_skipped` | INFO | Another instance is migrating |
| `shareddb.migration_complete` | INFO | Migration lock released |
| `shareddb.id_recovered` | INFO | Show ID recovered via title+year |
| `shareddb.orphans_deleted` | INFO | Orphaned shows cleaned up |
| `shareddb.validate_complete` | INFO | ID validation completed |
| `shareddb.clear` | INFO | All sync data cleared |
| `shareddb.clear_error` | ERROR | Failed to clear sync data |
| `shareddb.batch_release_error` | WARNING | A full refresh whose writes all clashed could not end its transaction; another instance writing those shows may wait. Field: `error` |
| `shareddb.cache_tables_error` | WARNING | The shared episode-analysis tables could not be created; local caches are used. Field: `error` |
| `shareddb.settings_tables_error` | WARNING | The synced-settings tables could not be created; settings are not synced, tracking and the shared caches keep working. Field: `error` |
| `shareddb.cache_cleanup_error` | WARNING | Shared analysis rows of removed or moved shows could not be deleted; the library check at the next start removes them. Fields: `count`, `error` |
| `shareddb.write_conflict` | DEBUG | A full refresh left a show's row alone because another instance wrote it since the refresh read it. Field: `show_id` |

### storage Events (Logger: 'storage')

Storage abstraction layer.

| Event | Level | Description |
|-------|-------|-------------|
| `storage.init_local` | INFO | Using window property storage |
| `storage.init_shared` | INFO | Using shared database storage |
| `storage.pymysql_missing` | WARNING | pymysql not installed, falling back |
| `storage.clear_stale` | DEBUG | Cleared props for show deleted elsewhere |
| `storage.reset` | INFO | Storage singleton reset |
| `storage.refresh_show` | DEBUG | Per-show sync refresh branch (see below) |
| `storage.refresh_summary` | DEBUG | Branch counts for one bounded refresh |
| `storage.resume_refresh_failed` | WARNING | Resume query failed, stale progress kept |
| `storage.picks_read_error` | WARNING | The shared rows could not be read for the random-order keep-pick check; this refresh keeps each box's local pick and writes no random-order pick to the shared DB. Fields: `error`, `count` |
| `storage.cache_prune_error` | WARNING | Logger 'daemon'. Shared episode-analysis rows of shows no longer in the library could not be removed at startup; they are tried again at the next start. Field: `error` |

`get_ondeck_bulk(refresh_display=True)` decides per show whether to query
Kodi. That decision is what determines whether a peer picks up a resume
point, so it is logged as a `branch` field:

| Branch | Meaning |
|--------|---------|
| `skipped_synced` | `SyncedAt == updated_at`, treated as already current, no Kodi call. A full refresh (at startup or after a library scan) sets `SyncedAt` for every row it found unchanged |
| `first_encounter` | No marker yet but props already match the DB on-deck: resume and percentage re-read from Kodi, marker seeded |
| `display_refresh` | On-deck changed elsewhere, full episode refresh from Kodi |
| `resume_refresh` | Same episode, row changed, resume and percentage re-read from Kodi |
| `refresh_failed` | A Kodi query failed, previous properties kept |

Only the refreshing branches emit a per-show `storage.refresh_show` line;
`skipped_synced` and `first_encounter` appear as counts in `storage.refresh_summary`, so a
200-show browse stays at one line. A show that repeatedly reports
`skipped_synced` while its progress looks stale means `updated_at` is not
advancing on the writing instance.

### cache Events (Logger: 'data')

Episode-analysis caches (durations and stream details), stored in the shared database when sync is on.

| Event | Level | Description |
|-------|-------|-------------|
| `cache.seed` | INFO | Shows the shared caches lacked were added from this device's local caches. Fields: `duration`, `streamdetails` |
| `cache.rows_invalid` | WARNING | Shared cache rows or episodes failed validation and were dropped; those shows are analysed again. Fields: `duration_rows`, `streamdetails_rows`, `episodes` |
| `cache.shared_load_error` | WARNING | Shared caches could not be read; the local caches are used for this refresh. Field: `error` |
| `cache.shared_save` | DEBUG | Re-analysed shows written to a shared cache. Fields: `table`, `shows` |
| `cache.shared_save_error` | WARNING | Writing re-analysed shows to a shared cache failed; the local copy is still saved. Fields: `table`, `shows`, `error` |

`playlist.batch_discarded` (WARNING, Logger: 'data') is logged when a full refresh fails part-way: the smart playlist files keep their previous content instead of being rebuilt from part of the library.

### service Events for Multi-Instance Sync (Logger: 'service')

| Event | Level | Description |
|-------|-------|-------------|
| `service.db_warmup` | DEBUG | The database library loaded on a background thread started with the service, so settings sync does not wait for it at startup. Field: `duration_ms` |
| `service.db_warmup_failed` | DEBUG | That background load failed; settings sync and storage load it again and report the cause. Field: `error` |

### sync Events

Multi-instance show synchronization and data management.

**Clone/browse sync** (Logger: 'data'):

| Event | Level | Description |
|-------|-------|-------------|
| `sync.added` | INFO | Shows discovered from shared DB by clone/browse |
| `sync.removed` | INFO | Shows removed per shared DB by clone/browse |
| `sync.add_error` | ERROR | Failed to fetch added show data |
| `sync.error` | ERROR | Show list sync failed |

**Daemon periodic sync** (Logger: 'daemon'):

| Event | Level | Description |
|-------|-------|-------------|
| `sync.daemon_check` | DEBUG | Shared DB revision changed, reconciling |
| `sync.daemon_unchanged` | DEBUG | Shared DB revision unchanged, no action |
| `sync.daemon_added` | INFO | Shows added to daemon from shared DB |
| `sync.daemon_removed` | INFO | Shows removed from daemon per shared DB |
| `sync.daemon_consumed` | INFO | Shows pulled from the shared DB for refresh (intent, not outcome: see `storage.refresh_summary` for what was actually re-read) |
| `sync.refresh_conflict` | INFO | Shows another instance wrote during a full refresh; each is read again from Kodi. Field: `count` |
| `sync.daemon_consume_noop` | DEBUG | Consumed shows that were already current, re-categorisation skipped |
| `sync.daemon_skip_playback` | DEBUG | Periodic sync skipped (playback active) |
| `sync.daemon_error` | ERROR | Failed to fetch tracked show IDs |
| `sync.pending_processed` | DEBUG | Processed pending shows flagged by clone |

**Clear sync data** (Logger: 'clear_sync'):

| Event | Level | Description |
|-------|-------|-------------|
| `sync.clear_requested` | INFO | User initiated clear operation |
| `sync.clear_success` | INFO | Data cleared successfully |
| `sync.clear_failed` | WARNING | Clear operation failed |
| `sync.clear_cancelled` | INFO | User cancelled clear dialog |

### Timing Events for Sync Operations

The following operations are instrumented with `log_timing`:

| Operation | Logger | Description |
|-----------|--------|-------------|
| `shareddb.schema_init` | shareddb | Database schema creation |
| `shareddb.write` | shareddb | Show tracking write |
| `shareddb.bulk_read` | shareddb | Bulk show data fetch |
| `shareddb.validate_ids` | shareddb | ID validation after rebuild |
| `shareddb.migration_claim` | shareddb | Migration lock acquisition |

---

## Guided Flow Events

The guided flow (Settings → EasyTV → Guided questions) asks up to six mood questions before Browse Mode or Random Playlist Mode and narrows the candidate shows accordingly. See `docs/guided-questions.md` for user-facing behavior.

### wizard Events (Logger: 'wizard', except where noted)

| Event | Level | Description |
|-------|-------|-------------|
| `wizard.start` | INFO | Guided flow started; logs the enabled steps and candidate count |
| `wizard.step` | DEBUG | User answered one question |
| `wizard.cancel` | INFO | User cancelled the flow (from a question, or from the zero-result "Adjust answers" prompt) |
| `wizard.complete` | INFO | Flow completed; logs result and candidate counts |
| `wizard.empty_base` | INFO | The pre-wizard candidate set (population, episode selection, premieres already applied) was already empty; the flow returns immediately with no matches |
| `wizard.not_applicable` (logger `'default'`, in `ui/main.py` `main_entry`) | DEBUG | Guided flow skipped because the launch is a movies-only playlist |
| `wizard.save_fail` (logger `'storage'`, in `data/storage.py`) | WARNING | Remembered answers could not be written to `wizard_answers.json` |

### filter Events (`data/show_filters.py`)

| Event | Level | Description |
|-------|-------|-------------|
| `filter.base_set` | DEBUG | Base candidate show ids resolved from population, episode selection, and premiere settings, before any guided question is applied. Logs under whatever logger the caller supplied to `resolve_candidate_show_ids`, not a fixed logger name; currently that's `'default'`, since the guided flow (its only caller) always passes the UI entry point's logger |
| `filter.step` | DEBUG | One mood filter (genre, duration, year, rating, depth) applied; logs the remaining count. Only logged for the final filter pass, not the per-question cumulative counts. Always logger `'data'` (`apply_show_filters` uses the module's own logger, not a caller-supplied one) |
| `filter.apply` | DEBUG | All configured mood filters applied to a show list; logs input and result counts. Always logger `'data'`, same as `filter.step` |

`browse.inprogress_error` (WARNING) is the shared in-progress lookup (`fetch_inprogress_episode_ids`) used by the premiere filter; the guided flow's `filter.base_set` resolution, Browse Mode, and the random playlist builder all route through this one function and share this one event name, but each passes its own caller-supplied logger through rather than a fixed `'data'` logger. Currently that resolves to `'default'` from the guided flow and from an interactive Browse Mode or Random Playlist launch (both go through `main.py`'s UI entry point), and to `'daemon'` when the random playlist builder is invoked from the background service's playlist-continuation regeneration path (`service/daemon.py`).

---

## Skin-Adaptive Font Events

Font-substitution workaround for the Estuary-only skin font bug ([kodi#28534](https://github.com/xbmc/xbmc/issues/28534)); generates a per-skin adapted dialog XML on demand.

### skinfont Events (Logger: 'ui')

| Event | Level | Description |
|-------|-------|-------------|
| `skinfont.generate` | INFO | Generated adapted dialog XML for a skin |
| `skinfont.fallback` | WARNING | Generation unavailable, using shipped path |
| `skinfont.error` | ERROR | Unexpected font generation error, using shipped path |
| `skinfont.bad_id` | WARNING | Rejected invalid addon_id |
| `skinfont.skip` | DEBUG | Skin Font.xml unreadable or oversized, using shipped path |

---

## Library Text Events

`json_query` replaces invalid UTF-8 in JSON-RPC results with U+FFFD before any caller sees it, because handing a lone surrogate back to a Kodi string API crashes Kodi. These events point at the library item that holds the bad text.

### jsonrpc Events (Logger: 'data')

| Event | Level | Description |
|-------|-------|-------------|
| `jsonrpc.invalid_utf8` | DEBUG | A string in the result held invalid UTF-8 and was replaced. Fields: `method`, `field` (path within the result), the enclosing item's integer `*id` fields (such as `episodeid`, `tvshowid`), and `item` (its title or label). Emitted only when a replacement happened and debug logging is on |

---

### settings_sync Events (Logger: 'settings')

Settings kept the same on every box (random-order shows, positioned specials). This box's sync state lives in `addon_data/script.easytv/sync_state.json`.

| Event | Level | Description |
|-------|-------|-------------|
| `settings_sync.switch` | INFO | The user turned a setting group or a clone on or off in the Shared settings window (logger `'ui'`). Fields: `group` or `addon_id`, `on` |
| `settings_sync.missing_capped` | WARNING | Other devices share more clones not installed here than the Shared settings window lists (logger `'ui'`). Fields: `listed`, `left_out` |
| `settings_sync.switch_slow` | WARNING | The service had not joined or left the group or clone after 10 s (logger `'ui'`); it does so at its next check. Fields: `group` (a group or clone id), `waited_ms` |
| `settings_sync.view_error` | WARNING | The Shared settings window could not read the shared database (logger `'shareddb'`). Fields: `read`, `error` |
| `settings_sync.end_read_fail` | DEBUG | After a Shared settings window read, its transaction could not be ended, usually because the connection had already broken (logger `'shareddb'`). Field: `error` (exception type) |
| `settings_sync.start` | INFO | Startup reconcile finished before the first library scan. Fields: `applied` (settings changed), `rev` |
| `settings_sync.start_failed` | WARNING | The shared settings could not be read at start; local values are used, and random-order picks from startup refreshes and library scans are not written to the shared database until the first successful check. Field: `error` |
| `settings_sync.caught_up` | INFO | The first check that could read the shared settings after a `settings_sync.start_failed` start; from here on random-order picks are written to the shared database again. Field: `rev` |
| `settings_sync.create_error` | ERROR | Settings sync could not be set up (logger `'daemon'`); the service runs without it. Stack trace included |
| `settings_sync.join` | INFO | This box joined a group of shared settings. Fields: `group`, `changed` (old and new value per setting the join changed, or none) |
| `settings_sync.leave` | INFO | A group was switched off; its values stay, and are no longer sent or received. Field: `group` |
| `settings_sync.receive` | INFO | Settings another box saved were applied here. Fields: `keys`, `rev` |
| `settings_sync.stop_error` | DEBUG | Sync was switched off, but this device could not be taken off the other devices' lists; it disappears there after 30 days. Field: `error` |
| `settings_sync.send` | INFO | A user edit was sent to the other boxes. Fields: `key`, `rev` |
| `settings_sync.send_failed` | WARNING | Edits could not be sent and are kept to send later. Fields: `keys`, `error` |
| `settings_sync.unsent_found` | INFO | A setting changed while the database was down at start, or while sync was off, was found and will be sent. Field: `key` |
| `settings_sync.pending_lost` | INFO | An unsent edit was dropped: another box changed the same setting first (fields `key`, `seen_rev`), or the sync data was cleared (field `reason=epoch`) |
| `settings_sync.value_rejected` | WARNING | A value in the shared database failed validation and was not applied; logged once per setting and revision. Fields: `key`, `rev`, `length` |
| `settings_sync.apply_deferred` | DEBUG | An apply was put off because a video is playing or a settings screen (any add-on's settings dialog or information screen) is open. Fields: `key`, `rev` |
| `settings_sync.apply_retry` | DEBUG / WARNING | A written value did not read back as stored and will be retried; WARNING from the fifth try. Fields: `key`, `tries` |
| `settings_sync.id_move` | INFO / DEBUG | Show id changes after a library rebuild written to the shared list (INFO, fields `key`, `moves`, `rev`), or not written (DEBUG, fields `key`, `error`) |
| `settings_sync.epoch_changed` | INFO | The shared sync data was cleared, or an older database backup was put back; this box joins again |
| `settings_sync.box_conflict` | WARNING | Another box already uses this box's id (a copied system image); a new id was made. Fields: `old_box_id`, `box_id` |
| `settings_sync.check_error` | WARNING | A background check, or recording one of EasyTV's own setting rewrites, failed; logged once until it works again. Fields: `error`, sometimes `key` |
| `settings_sync.check_recovered` | INFO | Background checks work again; for a clone, field `addon_id` |
| `settings_sync.clone_paused` | INFO | A shared clone can't be synced now, also when an update or a disable starts during its run; its state is kept and it catches up once it can. Fields: `addon_id`, `reason` (`other_version`, `disabled` or `missing`) |
| `settings_sync.clone_resumed` | INFO | A paused shared clone can be synced again, for example after its update; it catches up at this check. Fields: `addon_id`, `was` (the reason it was paused) |
| `settings_sync.clone_error` | WARNING / DEBUG | One clone's sync failed; the other clones go on. WARNING once until it works again (fields `addon_id`, `error`); DEBUG when a clone's settings screen texts could not be refreshed (logger `'daemon'`) |
| `settings_sync.settings_lost` | WARNING | An add-on that had joined lost its settings file (the marker `sync_joined` is gone on two checks in a row): it joins again and the shared values win. Field: `addon_id` for a clone |
| `settings_sync.notify_error` | DEBUG | The notice about a clone's changed settings was not shown: the clone was disabled or removed meanwhile (logger `'daemon'`). Fields: `addon_id`, `error` |

Events about a clone carry its `addon_id`; the others are about the main add-on.

### sync_state Events (Logger: 'settings')

| Event | Level | Description |
|-------|-------|-------------|
| `sync_state.load_error` | WARNING | `sync_state.json` could not be read; this box joins again and takes the shared values. Field: `error` |
| `sync_state.save_error` | WARNING | `sync_state.json` could not be written. Field: `error` |
| `sync_state.box_regenerated` | WARNING | This box's id was replaced because its network address changed (a copied system image or new hardware). Field: `box_id` (the new id; the name and network address are not logged) |

### settings Events for Synced Settings (Logger: 'daemon')

| Event | Level | Description |
|-------|-------|-------------|
| `settings.random_received` | DEBUG | A random-order list from another box was applied; the shows it added or removed take the next episode that box stored. Field: `changed` |

## Random-Order Pick Events

Each random-order show keeps its current pick until that episode is watched or leaves the show's pool. Adding a show to random order picks one for it at once. The service keeps a copy of the picks in `addon_data/script.easytv/random_picks.json`, so a Kodi restart finds the same picks.

### random_picks Events (Logger: 'data')

| Event | Level | Description |
|-------|-------|-------------|
| `random_picks.load_error` | WARNING | `random_picks.json` could not be read; the service starts without saved picks and makes new ones. Fields: `error` |
| `random_picks.save` | DEBUG | The picks changed and were written. Fields: `count` |
| `random_picks.save_error` | WARNING | The picks could not be written; the previous file is left in place. Fields: `error` |

### random_pick Events (Logger: 'daemon')

| Event | Level | Description |
|-------|-------|-------------|
| `random_pick.refresh` | DEBUG | One refresh's random-order picks: `kept` (pick still unwatched), `repicked` (watched, gone, or none yet), `read_failed` (the shared rows could not be read, so local picks were kept), `written_through` (false when the picks stayed on this box: the read failed, or settings sync has not read the shared values since start) |

---

## Troubleshooting

### Log File Not Created

1. Check that debug logging is enabled in settings
2. Verify the addon_data directory exists and is writable
3. Check Kodi's log for initialization errors

### Log File Too Large

The file auto-rotates at 500KB. If you're generating logs faster than expected, check for:
- Tight loops with logging
- Repeated operations that should be batched

### Missing Expected Logs

- **DEBUG** logs only appear when debug logging is enabled
- Check you're looking at the right file (easytv.log vs kodi.log)
- Verify the logger name matches what you expect

---

*For more information, see the [EasyTV README](README.md) and source code.*
