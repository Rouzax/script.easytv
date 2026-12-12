#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#
#  Copyright (C) 2024-2026 Rouzax
#
#  SPDX-License-Identifier: GPL-3.0-or-later
#  See LICENSE.txt for more information.
#

"""
Shared database module for multi-instance sync.

Provides connection management and CRUD operations for the shared MySQL/MariaDB
database used to synchronize ondeck state across multiple Kodi instances.

Architecture:
    - Primary: Creates namespaced database `easytv_{kodi_base_name}`
    - Fallback: Uses prefixed tables in Kodi's video database if CREATE DATABASE denied

Key Features:
    - Atomic writes using LAST_INSERT_ID pattern
    - Consistent reads using CROSS JOIN
    - Connection pooling with ping/reconnect
    - Backoff after connection failures (30s)
    - TTL-based migration lock for crash recovery
    - Batch write mode with deferred commit for O(1) fsync overhead

Logging:
    Logger name: 'shareddb'
    Key events:
        - shareddb.connect: Connection established
        - shareddb.reconnect: Connection recovered
        - shareddb.backoff: Connection failed, entering backoff
        - shareddb.init_separate: Using separate easytv database
        - shareddb.init_prefixed: Using prefixed tables in Kodi DB
        - shareddb.write: Show tracking data saved (non-batch mode)
        - shareddb.write_slow: Slow write detected during batch (≥50ms)
        - shareddb.write_error: Write operation failed
        - shareddb.reselect_error: Failed to re-select database after reconnect
        - shareddb.batch_complete: Batch write summary with stats
        - shareddb.batch_finalize_error: Failed to commit batch transaction
        - shareddb.migration_claimed: Migration lock acquired
        - shareddb.migration_stolen: Stale migration lock stolen
        - shareddb.schema_migrate: Schema migration applied
        - shareddb.cache_tables_error: Shared cache tables unavailable
        - shareddb.settings_tables_error: Synced-settings tables unavailable
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import socket
import time
import xml.etree.ElementTree as ET
from types import MappingProxyType
from typing import (
    TYPE_CHECKING,
    Any,
    Dict,
    FrozenSet,
    Generator,
    List,
    Mapping,
    NamedTuple,
    Optional,
    Sequence,
    Set,
    Tuple,
)

import xbmcgui
import xbmcvfs

from resources.lib.constants import (
    EASYTV_DB_BACKOFF_SECONDS,
    EASYTV_DB_PREFIX,
    EASYTV_MIGRATION_LOCK_TTL_MINUTES,
    EASYTV_SCHEMA_VERSION,
    EASYTV_TABLE_PREFIX,
    KODI_DEFAULT_VIDEO_DB_NAME,
    KODI_HOME_WINDOW_ID,
    PROP_SHARED_DB_NAME,
    PROP_SHARED_DB_TABLE_PREFIX,
    SHARED_DB_CONNECT_TIMEOUT_S,
    SHARED_DB_IO_TIMEOUT_S,
)
from resources.lib.data.clones import clean_name
from resources.lib.data.settings_sync import GROUPS, is_clone_id
from resources.lib.utils import get_logger, log_timing

# MySQL error codes for a refused privilege: database access denied (1044),
# table command denied (1142), and missing global privilege (1227).
PRIVILEGE_ERROR_CODES = frozenset({1044, 1142, 1227})


def _is_privilege_error(exc: BaseException) -> bool:
    """Whether ``exc`` is a MySQL error for a refused privilege."""
    return bool(exc.args) and exc.args[0] in PRIVILEGE_ERROR_CODES


if TYPE_CHECKING:
    from pymysql import Connection


# Columns of each shared cache table after show_id, in insert order. Also the
# allow-list of cache table names that may appear in SQL text.
_CACHE_COLUMNS: Dict[str, Tuple[str, ...]] = {
    'duration_cache': ('title', 'median_seconds', 'episode_count', 'calculated_at'),
    'streamdetails_cache': ('episode_count', 'episodes'),
}

log = get_logger('shareddb')

_DEFAULT_DEVICE_NAME = 'Kodi'


class Device(NamedTuple):
    """One box that uses this shared database, safe to show to the user."""
    box_id: str
    name: str
    groups: FrozenSet[str]
    # Clone id to its cleaned name: the clones this box shares.
    clones: Mapping[str, str] = MappingProxyType({})


def _device_name(fingerprint: Any) -> str:
    """The Kodi device name in a stored fingerprint (``'<name>|<MAC>'``), cleaned."""
    return clean_name(str(fingerprint or '').rsplit('|', 1)[0], _DEFAULT_DEVICE_NAME)

# Window for storing sync revision
WINDOW = xbmcgui.Window(KODI_HOME_WINDOW_ID)

# Threshold for logging slow writes during batch operations (milliseconds)
SLOW_WRITE_THRESHOLD_MS = 50


def tracking_fields(data: Dict[str, Any]) -> Tuple[Any, ...]:
    """The fields that decide whether a show's row needs rewriting.

    Uses the same defaults the upsert applies, so a payload that omits an
    optional field compares equal to a stored row holding that default.
    """
    return (
        data.get('ondeck_episode_id'),
        list(data.get('ondeck_list') or []),
        list(data.get('offdeck_list') or []),
        data.get('watched_count', 0),
        data.get('unwatched_count', 0),
    )


class SharedDatabase:
    """
    Manages connection to shared MySQL/MariaDB database for multi-instance sync.
    
    The database stores ondeck/offdeck state for TV shows, allowing multiple
    Kodi instances to stay synchronized. Uses a global revision counter for
    O(1) staleness detection.
    
    Connection Strategy:
        - Persistent connection with ping/reconnect
        - 30-second backoff after connection failure
        - One-time notification per backoff cycle
        - Staleness on reconnect handled by revision comparison in
          storage.needs_refresh(), not by clearing sync_rev
    
    Schema Strategy:
        1. Try to create namespaced database `easytv_{kodi_base_name}`
        2. If permission denied, fall back to prefixed tables in Kodi video DB
    
    Example:
        db = SharedDatabase()
        if db.is_available():
            new_rev = db.set_show_tracking(123, {...})
            data, rev = db.get_show_tracking_bulk_with_rev([123, 456])
    """
    
    # Class-level backoff state (shared across instances for consistent behavior)
    _last_failure_time: float = 0
    _backoff_notified: bool = False
    
    # advancedsettings.xml paths to check (in order of preference)
    ADVANCEDSETTINGS_PATHS = [
        'special://userdata/advancedsettings.xml',     # Most common
        'special://profile/advancedsettings.xml',      # Profile-specific
        'special://masterprofile/advancedsettings.xml'  # Master profile
    ]
    
    # Class-level instance counter for debugging
    _instance_count: int = 0
    
    def __init__(self) -> None:
        """Initialize the shared database manager."""
        SharedDatabase._instance_count += 1
        self._instance_id = SharedDatabase._instance_count
        log.debug("SharedDatabase instance created",
                 event="shareddb.instance_created",
                 instance_id=self._instance_id)
        
        self._conn: Optional[Connection] = None
        self._config: Optional[Dict[str, Any]] = None
        self._use_separate_db: bool = True
        self._table_prefix: str = ""
        self._easytv_db_name: str = ""
        self._schema_initialized: bool = False
        # Batch write state
        self._batch_active: bool = False
        self._batch_stats: Dict[str, Any] = self._reset_batch_stats()
        self._batch_preload: Optional[Dict[int, Dict[str, Any]]] = None
        self._batch_current_rev: int = 0
        self._batch_write_count: int = 0
        self._batch_final_rev: Optional[int] = None
        self._batch_conflicts: Set[int] = set()
        self._batch_peer_wrote: bool = False
        self._cache_tables_ready: bool = False
        self._settings_tables_ready: bool = False
    
    @classmethod
    def for_advertised(cls, db_name: str, prefix: str) -> Optional["SharedDatabase"]:
        """
        A connection to the database the main add-on's service advertises.

        Schema setup is skipped: the service owns the tables. None for a
        name or prefix the service never advertises; the prefix goes into
        SQL text, and any add-on on the box can set the property. The name
        comes from advancedsettings.xml and is only passed to select_db.
        """
        if not db_name or prefix not in ("", EASYTV_TABLE_PREFIX):
            return None
        db = cls()
        db._easytv_db_name = db_name
        db._table_prefix = prefix
        db._use_separate_db = prefix == ""
        db._schema_initialized = True
        return db

    def is_available(self) -> bool:
        """
        Check if database is available, respecting backoff period.
        
        Returns:
            True if database is available and connected, False otherwise.
        """
        # Check backoff
        elapsed = time.time() - SharedDatabase._last_failure_time
        if elapsed < EASYTV_DB_BACKOFF_SECONDS:
            # In backoff period - notify once per cycle
            if not SharedDatabase._backoff_notified:
                remaining = int(EASYTV_DB_BACKOFF_SECONDS - elapsed)
                log.warning("Database unavailable, using local cache",
                           event="shareddb.backoff_active",
                           remaining_seconds=remaining)
                SharedDatabase._backoff_notified = True
            return False
        
        try:
            self._get_connection()
            SharedDatabase._backoff_notified = False  # Reset for next failure
            log.debug("is_available check passed", event="shareddb.available_check")
            return True
        except Exception as e:
            SharedDatabase._last_failure_time = time.time()
            log.warning("Database unavailable, backing off",
                       event="shareddb.backoff",
                       backoff_seconds=EASYTV_DB_BACKOFF_SECONDS,
                       error=str(e),
                       error_type=type(e).__name__)
            return False
    
    def _reset_batch_stats(self) -> Dict[str, Any]:
        """
        Reset and return batch statistics dictionary.
        
        Returns:
            Fresh statistics dictionary with zeroed counters.
        """
        return {
            'count': 0,
            'skipped': 0,
            'conflicts': 0,
            'slow_count': 0,
            'total_ms': 0.0,
            'max_ms': 0.0,
        }
    
    @property
    def batch_final_rev(self) -> Optional[int]:
        """
        The final global revision after a batch completes.
        
        Set by _batch_finalize() when at least one write occurred.
        None if the batch had zero actual writes (all skipped or empty).
        Only valid immediately after a batch_write() context exits.
        """
        return self._batch_final_rev

    @property
    def batch_conflicts(self) -> Set[int]:
        """
        Shows the last batch did not write because another instance had
        rewritten (or first created) their row since the batch's preload.

        Their rows hold that instance's newer data; the caller re-derives
        these shows from Kodi instead. Valid after a batch_write() exits.
        """
        return set(self._batch_conflicts)

    @property
    def batch_peer_wrote(self) -> bool:
        """
        Whether another instance wrote while the last batch ran.

        The batch's final revision then includes that write, so a caller
        recording it as "seen" would hide the change. Valid after a
        batch_write() exits that wrote at least one row.
        """
        return self._batch_peer_wrote
    
    @contextlib.contextmanager
    def batch_write(
        self,
        preload: Optional[Dict[int, Dict[str, Any]]] = None,
        current_rev: int = 0
    ) -> Generator[None, None, None]:
        """
        Context manager for batch write operations with deferred commit.
        
        All writes within the batch share a single database transaction.
        Individual set_show_tracking() calls execute their UPSERT SQL but
        skip the per-write revision UPDATE and commit. On exit,
        _batch_finalize() performs a single revision bump and commit for
        all writes, reducing fsync overhead from O(N) to O(1).
        
        Individual DEBUG logs are suppressed unless the operation is slow
        (≥50ms) or errors.
        
        When preload is provided, a write is skipped when its tracking
        fields (see tracking_fields) match the preloaded row, and a row
        another instance wrote since the preload is not overwritten (see
        set_show_tracking and batch_conflicts).
        
        After the context exits, batch_final_rev contains the new global
        revision (or None if no writes occurred).
        
        Args:
            preload: Optional dict of {show_id: existing_data} from bulk read.
                    When provided, unchanged writes are skipped.
            current_rev: The current global revision (from bulk read).
                        Returned for skipped writes to avoid extra queries.
        
        Example:
            # Without preload (migration): all writes proceed
            with db.batch_write():
                for show_id, data in shows.items():
                    db.set_show_tracking(show_id, data)
            final_rev = db.batch_final_rev  # New revision or None
            
            # With preload (startup): unchanged writes skipped
            existing, rev = db.get_show_tracking_bulk_with_rev(show_ids)
            with db.batch_write(preload=existing, current_rev=rev):
                for show_id, data in shows.items():
                    db.set_show_tracking(show_id, data)
        """
        self._batch_active = True
        self._batch_stats = self._reset_batch_stats()
        self._batch_preload = preload
        self._batch_current_rev = current_rev
        self._batch_write_count = 0
        self._batch_final_rev = None
        self._batch_conflicts = set()
        self._batch_peer_wrote = False
        
        try:
            yield
        except Exception:
            # Error during batch — previous writes were rolled back by
            # set_show_tracking's except handler. Reset write count so
            # _batch_finalize skips the revision bump (no data to commit).
            self._batch_write_count = 0
            raise
        finally:
            self._batch_finalize()
            self._batch_active = False
            self._batch_preload = None
            self._batch_current_rev = 0
            self._batch_write_count = 0
    
    def _batch_finalize(self) -> None:
        """
        Finalize a batch by committing all deferred writes in one transaction.
        
        If any writes occurred (_batch_write_count > 0), performs a single
        revision bump by the total write count, commits once, and stores
        the final revision in _batch_final_rev.
        
        If no writes occurred (all skipped or empty batch), no database
        operations are performed and _batch_final_rev remains None.
        
        Also logs the batch summary statistics.
        """
        stats = self._batch_stats
        
        if self._batch_write_count > 0:
            try:
                conn = self._get_connection()
                cursor = conn.cursor()
                try:
                    # Single revision bump for all writes
                    cursor.execute(f"""
                        UPDATE {self._table('sync_metadata')}
                        SET int_value = LAST_INSERT_ID(int_value + %s)
                        WHERE key_name = 'global_rev'
                    """, (self._batch_write_count,))
                    
                    conn.commit()
                    
                    cursor.execute("SELECT LAST_INSERT_ID()")
                    row = cursor.fetchone()
                    assert row is not None
                    self._batch_final_rev = row[0]
                    self._batch_peer_wrote = (
                        row[0] - self._batch_write_count != self._batch_current_rev)
                finally:
                    cursor.close()
            except Exception:
                log.exception(
                    "Batch finalize failed",
                    event="shareddb.batch_finalize_error",
                    write_count=self._batch_write_count
                )
                try:
                    conn.rollback()
                except Exception:
                    pass
                raise
        
        elif self._batch_conflicts:
            # Nothing to commit, but the clashing statements still hold row
            # locks on the other instance's rows: a 0-row UPDATE keeps its
            # lock and a failed INSERT a shared one. End the transaction so
            # that instance's next write to those shows does not wait.
            try:
                self._get_connection().rollback()
            except Exception as e:
                log.warning("Could not end clash-only batch",
                            event="shareddb.batch_release_error", error=str(e))

        # Log batch summary
        if stats['count'] > 0 or stats['skipped'] > 0 or stats['conflicts'] > 0:
            avg_ms = stats['total_ms'] / stats['count'] if stats['count'] > 0 else 0
            log.debug(
                "Batch write complete",
                event="shareddb.batch_complete",
                writes=stats['count'],
                skipped=stats['skipped'],
                conflicts=stats['conflicts'],
                slow_writes=stats['slow_count'],
                threshold_ms=SLOW_WRITE_THRESHOLD_MS,
                avg_ms=round(avg_ms, 1),
                max_ms=round(stats['max_ms'], 1),
                total_ms=round(stats['total_ms'], 1),
                final_rev=self._batch_final_rev
            )
    
    def _get_connection(self) -> "Connection":
        """
        Get or create database connection with reconnect support.
        
        After a reconnect (either via ping or fresh _connect), the
        database session state is lost. Re-selects the EasyTV database
        when schema was previously initialized.
        
        Returns:
            Active database connection.
        
        Raises:
            Exception: If connection cannot be established.
        """
        if self._conn is None:
            self._connect()
        else:
            try:
                self._conn.ping(reconnect=True)
            except Exception:
                log.info("Reconnecting to database", event="shareddb.reconnect")
                self._connect()
            # After ping(reconnect=True) or _connect() on an already-initialized
            # instance, the new TCP session has no database selected. Re-select it.
            self._ensure_db_selected()
        assert self._conn is not None
        return self._conn
    
    def _write_connection(self) -> "Connection":
        """
        Get the connection for a write, outside any earlier read's transaction.

        Reads commit before reading but leave their own transaction open, so
        the connection keeps that read's snapshot until the next commit. On
        MariaDB with innodb_snapshot_isolation (on in newer releases) a write
        in that transaction fails with error 1020 once another instance has
        changed a row it touches, and every write bumps the shared global_rev
        row. Committing first gives the write a transaction of its own.
        """
        conn = self._get_connection()
        conn.commit()
        return conn

    def _ensure_db_selected(self) -> None:
        """
        Re-select the EasyTV database after a connection reconnect.
        
        ping(reconnect=True) silently re-establishes the TCP connection
        and re-authenticates, but the new session has no database selected.
        Similarly, _connect() skips _initialize_schema() when
        _schema_initialized is already True. In both cases, queries using
        unqualified table names fail with error 1046 ("No database selected").
        
        This method restores the session-level database selection. It is a
        no-op before initial schema setup (when _easytv_db_name is empty).
        """
        if self._schema_initialized and self._easytv_db_name and self._conn:
            try:
                self._conn.select_db(self._easytv_db_name)
            except Exception as e:
                log.warning(
                    "Failed to re-select database after reconnect",
                    event="shareddb.reselect_error",
                    database=self._easytv_db_name,
                    error=str(e)
                )
    
    def _connect(self) -> None:
        """
        Establish connection to the database.
        
        Parses advancedsettings.xml to get connection parameters,
        connects to MySQL/MariaDB, and initializes schema if needed.
        
        Raises:
            ImportError: If pymysql is not available.
            RuntimeError: If no MySQL configuration found in advancedsettings.xml.
            Exception: If connection fails.
        """
        try:
            import pymysql
        except ImportError:
            raise ImportError("pymysql not available")
        
        if self._config is None:
            self._config = self._parse_advancedsettings()
            if self._config is None:
                raise RuntimeError(
                    "No MySQL video database configuration found in advancedsettings.xml"
                )
        
        self._conn = pymysql.connect(
            host=self._config['host'],
            port=self._config['port'],
            user=self._config['user'],
            password=self._config['password'],
            charset='utf8mb4',
            autocommit=False,
            connect_timeout=SHARED_DB_CONNECT_TIMEOUT_S,
            read_timeout=SHARED_DB_IO_TIMEOUT_S,
            write_timeout=SHARED_DB_IO_TIMEOUT_S,
        )
        
        log.info("Connected to database",
                event="shareddb.connect",
                host=self._config['host'],
                port=self._config['port'])
        
        # Initialize schema on first connection
        if not self._schema_initialized:
            try:
                self._initialize_schema()
            except Exception:
                # A connection left open here would be reused by the next
                # _get_connection() without running setup again.
                conn, self._conn = self._conn, None
                try:
                    conn.close()
                except Exception:
                    pass
                raise
            self._schema_initialized = True
            self.advertise_config()
            log.debug("Schema initialization complete, returning connection",
                     event="shareddb.connect_complete",
                     use_separate_db=self._use_separate_db,
                     table_prefix=self._table_prefix,
                     db_name=self._easytv_db_name)
    
    def _parse_advancedsettings(self) -> Optional[Dict[str, Any]]:
        """
        Parse MySQL config from advancedsettings.xml.
        
        Checks multiple paths in order of preference to find Kodi's
        video database configuration.
        
        Returns:
            Dictionary with host, port, user, password, name keys,
            or None if no configuration found.
        """
        for path in self.ADVANCEDSETTINGS_PATHS:
            real_path = xbmcvfs.translatePath(path)
            if xbmcvfs.exists(real_path):
                try:
                    tree = ET.parse(real_path)
                    root = tree.getroot()
                    video_db = root.find('.//videodatabase')
                    if video_db is not None:
                        # Extract type - only proceed for mysql
                        db_type = video_db.findtext('type', '').lower()
                        if db_type != 'mysql':
                            continue
                        
                        config = {
                            'host': video_db.findtext('host', 'localhost'),
                            'port': int(video_db.findtext('port', '3306')),
                            'user': video_db.findtext('user', 'kodi'),
                            'password': video_db.findtext('pass', ''),
                            'name': video_db.findtext('name', KODI_DEFAULT_VIDEO_DB_NAME),
                        }
                        log.debug("Found advancedsettings.xml",
                                 event="shareddb.config_found",
                                 path=path,
                                 host=config['host'],
                                 name=config['name'])
                        return config
                except Exception as e:
                    log.warning("Failed to parse advancedsettings.xml",
                               event="shareddb.config_error",
                               path=path, error=str(e))
        
        return None
    
    def _find_kodi_video_database(self, base_name: Optional[str] = None) -> Optional[str]:
        """
        Find the actual Kodi video database name.
        
        Kodi creates databases as {base_name}{version}, e.g.:
        - Default: MyVideos131 (Kodi 21 Omega)
        - Custom <name>mastervideo</name>: mastervideo131
        
        Uses numeric sorting to find the highest version (e.g., 131 > 99).
        
        Args:
            base_name: The database base name from advancedsettings.xml,
                      or None for default (MyVideos).
        
        Returns:
            The actual database name (highest version found), or None if not found.
        """
        if not base_name:
            base_name = KODI_DEFAULT_VIDEO_DB_NAME
        
        conn = self._get_connection()
        cursor = conn.cursor()
        
        try:
            # Query for databases matching the base name pattern
            cursor.execute("SHOW DATABASES LIKE %s", (f"{base_name}%",))
            databases = [row[0] for row in cursor.fetchall()]
            
            if not databases:
                log.warning("No Kodi video database found",
                           event="shareddb.no_video_db",
                           base_name=base_name)
                return None
            
            def extract_version(db_name: str) -> int:
                """Extract trailing numeric version from database name."""
                match = re.search(r'(\d+)$', db_name)
                return int(match.group(1)) if match else 0
            
            # Use max() with key function for correct numeric comparison
            best_db = max(databases, key=extract_version)
            best_version = extract_version(best_db)
            
            log.debug("Found Kodi video database",
                     event="shareddb.found_video_db",
                     database=best_db,
                     version=best_version,
                     candidates_count=len(databases))
            
            return best_db
            
        finally:
            cursor.close()
    
    def _initialize_schema(self) -> None:
        """
        Create EasyTV tables, with fallback to Kodi video database.
        
        Strategy:
            1. Try to create namespaced 'easytv_{kodi_base_name}' database
            2. If a step is refused for lack of privileges (CREATE DATABASE,
               CREATE TABLE, INSERT), fall back to tables in Kodi's video
               database
            3. Any other error (lost connection, lock wait) is re-raised, so
               the next connection retries setup instead of moving this box
               to a store the other boxes do not use
        """
        with log_timing(log, "shareddb.schema_init"):
            conn = self._get_connection()
            cursor = conn.cursor()
            
            # Get Kodi DB base name for namespacing
            assert self._config is not None
            kodi_base_name = self._config.get('name', KODI_DEFAULT_VIDEO_DB_NAME).lower()
            easytv_db_name = f"{EASYTV_DB_PREFIX}{kodi_base_name}"
            
            try:
                # Try to create our namespaced database AND initialize tables
                log.debug("Attempting to create/select easytv database",
                         event="shareddb.init_step", step="create_db")
                cursor.execute(f"CREATE DATABASE IF NOT EXISTS `{easytv_db_name}`")
                conn.select_db(easytv_db_name)
                self._use_separate_db = True
                self._table_prefix = ""
                self._easytv_db_name = easytv_db_name
                
                # Create tables and initial data - if this fails, we fall back
                log.debug("Creating tables",
                         event="shareddb.init_step", step="create_tables")
                self._create_tables(cursor)
                
                # Probe write: verify we actually have INSERT/UPDATE access
                # This catches the case where DB exists but user lacks privileges
                # Use INSERT...ON DUPLICATE KEY which requires INSERT privilege
                log.debug("Probing write access",
                         event="shareddb.init_step", step="probe_write")
                cursor.execute(f"""
                    INSERT INTO {self._table('sync_metadata')} 
                    (key_name, int_value) VALUES ('_probe', 0)
                    ON DUPLICATE KEY UPDATE int_value = 0
                """)
                # Clean up probe row
                cursor.execute(f"""
                    DELETE FROM {self._table('sync_metadata')} 
                    WHERE key_name = '_probe'
                """)
                
                log.debug("Committing transaction",
                         event="shareddb.init_step", step="commit")
                conn.commit()
                
                # Run schema migrations - also inside try to catch permission errors
                log.debug("Running schema migrations",
                         event="shareddb.init_step", step="migrate")
                self._migrate_schema()
                
                log.debug("Schema init try block completed successfully",
                         event="shareddb.init_step", step="try_complete")
                
                log.info("Using separate easytv database",
                        event="shareddb.init_separate",
                        database=easytv_db_name)
                
            except Exception as e:
                # Rollback any partial work
                try:
                    conn.rollback()
                except Exception:
                    pass

                if not _is_privilege_error(e):
                    cursor.close()
                    log.warning("Schema setup failed, will retry",
                                event="shareddb.init_retry",
                                error=str(e))
                    raise

                log.info("Cannot use separate easytv database, falling back to Kodi video DB",
                        event="shareddb.init_fallback",
                        error=str(e))
                
                # Reset state for fallback
                self._use_separate_db = False
                self._table_prefix = EASYTV_TABLE_PREFIX
                
                # Find the actual Kodi video database using the base name
                assert self._config is not None
                kodi_video_db = self._find_kodi_video_database(self._config.get('name'))
                if not kodi_video_db:
                    cursor.close()
                    raise RuntimeError(
                        f"Could not find Kodi video database with base name "
                        f"'{self._config.get('name', KODI_DEFAULT_VIDEO_DB_NAME)}'"
                    )
                
                # Use select_db() instead of f-string SQL to avoid injection risks
                conn.select_db(kodi_video_db)
                self._easytv_db_name = kodi_video_db
                
                # Create tables in Kodi video database with prefix
                self._create_tables(cursor)
                conn.commit()
                
                # Run migrations for fallback DB too
                self._migrate_schema()
                
                log.info("Using Kodi video database with prefix",
                        event="shareddb.init_prefixed",
                        database=kodi_video_db,
                        prefix=self._table_prefix)
            
            cursor.close()
        self._create_cache_tables()
        self._create_settings_tables()
    
    def advertise_config(self) -> None:
        """Advertise DB location via window properties for clone access."""
        WINDOW.setProperty(PROP_SHARED_DB_NAME, self._easytv_db_name)
        WINDOW.setProperty(PROP_SHARED_DB_TABLE_PREFIX, self._table_prefix)
        log.info("Shared DB config advertised",
                 event="shareddb.advertise",
                 db_name=self._easytv_db_name,
                 table_prefix=self._table_prefix or "(none)")

    @staticmethod
    def clear_advertised_config(reason: str = "unknown") -> None:
        """Clear advertised DB config from window properties."""
        WINDOW.clearProperty(PROP_SHARED_DB_NAME)
        WINDOW.clearProperty(PROP_SHARED_DB_TABLE_PREFIX)
        log.info("Shared DB config cleared",
                 event="shareddb.advertise_clear",
                 reason=reason)

    def _create_tables(self, cursor: Any) -> None:
        """
        Create the required tables for sync.
        
        Args:
            cursor: Database cursor to use for execution.
        """
        # Create show_tracking table
        cursor.execute(f"""
            CREATE TABLE IF NOT EXISTS {self._table('show_tracking')} (
                show_id           INT PRIMARY KEY,
                show_title        VARCHAR(255) NOT NULL,
                show_year         INT,
                ondeck_episode_id INT NOT NULL,
                ondeck_list       JSON,
                offdeck_list      JSON,
                watched_count     INT DEFAULT 0,
                unwatched_count   INT DEFAULT 0,
                updated_at        TIMESTAMP(3) DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
                INDEX idx_title_year (show_title, show_year),
                INDEX idx_updated (updated_at)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """)
        
        # Create sync_metadata table with BIGINT UNSIGNED for revision
        cursor.execute(f"""
            CREATE TABLE IF NOT EXISTS {self._table('sync_metadata')} (
                key_name   VARCHAR(50) PRIMARY KEY,
                int_value  BIGINT UNSIGNED DEFAULT 0,
                str_value  VARCHAR(255),
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """)
        
        # Initialize global_rev if not exists
        cursor.execute(f"""
            INSERT IGNORE INTO {self._table('sync_metadata')} 
            (key_name, int_value) VALUES ('global_rev', 0)
        """)
        
        # Initialize schema_version if not exists
        cursor.execute(f"""
            INSERT IGNORE INTO {self._table('sync_metadata')} 
            (key_name, int_value) VALUES ('schema_version', %s)
        """, (EASYTV_SCHEMA_VERSION,))
    
    def _create_cache_tables(self) -> None:
        """
        Create the shared analysis cache tables, apart from the tracking schema.

        A failure here only disables cache sharing: tracking keeps working
        and the bulk refresh uses the local JSON caches.
        """
        conn = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(f"""
                CREATE TABLE IF NOT EXISTS {self._table('duration_cache')} (
                    show_id        INT PRIMARY KEY,
                    title          VARCHAR(255),
                    median_seconds INT,
                    episode_count  INT,
                    calculated_at  VARCHAR(32)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """)
            cursor.execute(f"""
                CREATE TABLE IF NOT EXISTS {self._table('streamdetails_cache')} (
                    show_id       INT PRIMARY KEY,
                    episode_count INT,
                    episodes      JSON
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """)
            conn.commit()
            self._cache_tables_ready = True
        except Exception as e:
            self._cache_tables_ready = False
            log.warning("Shared cache tables unavailable, using local caches",
                        event="shareddb.cache_tables_error", error=str(e))
        finally:
            cursor.close()

    @property
    def cache_tables_ready(self) -> bool:
        """True once the shared analysis cache tables exist on this store."""
        return self._cache_tables_ready

    def _create_settings_tables(self, retry: bool = False) -> None:
        """
        Create the synced-settings tables, apart from the tracking schema.

        A failure here only disables settings sync: tracking and the
        shared caches keep working. ``retry`` marks a later attempt, which
        is logged at DEBUG: settings sync retries on every check.
        """
        conn = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(f"""
                CREATE TABLE IF NOT EXISTS {self._table('shared_settings')} (
                    addon_id   VARCHAR(100) NOT NULL,
                    setting_id VARCHAR(100) NOT NULL,
                    value      MEDIUMTEXT,
                    rev        BIGINT UNSIGNED NOT NULL,
                    updated_at TIMESTAMP(3) DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3),
                    updated_by CHAR(36),
                    PRIMARY KEY (addon_id, setting_id),
                    INDEX idx_rev (rev)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """)
            cursor.execute(f"""
                CREATE TABLE IF NOT EXISTS {self._table('sync_boxes')} (
                    box_id      CHAR(36) PRIMARY KEY,
                    fingerprint VARCHAR(255),
                    last_seen   TIMESTAMP(3) DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """)
            cursor.execute(f"""
                CREATE TABLE IF NOT EXISTS {self._table('sync_box_groups')} (
                    box_id   CHAR(36) NOT NULL,
                    group_id VARCHAR(32) NOT NULL,
                    PRIMARY KEY (box_id, group_id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """)
            # The name lets a device list clones it does not have.
            cursor.execute(f"""
                CREATE TABLE IF NOT EXISTS {self._table('sync_box_clones')} (
                    box_id   CHAR(36) NOT NULL,
                    addon_id VARCHAR(100) NOT NULL,
                    name     VARCHAR(64),
                    PRIMARY KEY (box_id, addon_id)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """)
            # Not simply 0: an older backup put back over this database can take
            # the counter away and leave the rows, and a change numbered below
            # them would never reach the other boxes.
            cursor.execute(f"""
                INSERT IGNORE INTO {self._table('sync_metadata')} (key_name, int_value)
                SELECT 'settings_rev', COALESCE(MAX(rev), 0)
                FROM {self._table('shared_settings')}
            """)
            # The epoch changes when the sync data is cleared, which tells
            # every box to join again instead of trusting its saved state.
            cursor.execute(f"""
                INSERT IGNORE INTO {self._table('sync_metadata')}
                (key_name, str_value) VALUES ('epoch', %s)
            """, (secrets.token_hex(16),))
            conn.commit()
            self._settings_tables_ready = True
        except Exception as e:
            self._settings_tables_ready = False
            (log.debug if retry else log.warning)(
                "Shared settings tables unavailable, settings sync off",
                event="shareddb.settings_tables_error", error=str(e))
        finally:
            cursor.close()

    def ensure_settings_tables(self) -> bool:
        """
        Whether the synced-settings tables can be used, creating them again
        when that failed at connect (a lock timeout, say), so settings sync
        is not off for the rest of the session.
        """
        if not self._settings_tables_ready and self._schema_initialized:
            self._create_settings_tables(retry=True)
        return self._settings_tables_ready

    @property
    def database_name(self) -> str:
        """Name of the database holding EasyTV's tables (known once connected)."""
        return self._easytv_db_name

    def get_settings_meta(self) -> Tuple[int, str]:
        """Return ``(settings_rev, epoch)``. Errors propagate."""
        conn = self._get_connection()
        conn.commit()
        cursor = conn.cursor()
        try:
            cursor.execute(
                f"SELECT key_name, int_value, str_value FROM {self._table('sync_metadata')}"
                " WHERE key_name IN ('settings_rev', 'epoch')")
            rev, epoch = 0, ''
            for key, int_value, str_value in cursor.fetchall():
                if key == 'settings_rev':
                    rev = int(int_value or 0)
                else:
                    epoch = str(str_value or '')
            return rev, epoch
        finally:
            cursor.close()

    def get_setting_rows(
        self,
        addon_id: str,
        setting_ids: Sequence[str],
        since_rev: int = 0,
    ) -> Dict[str, Tuple[str, int]]:
        """
        Rows of the given settings with a revision above ``since_rev``.

        Values are returned unvalidated: rows are untrusted input, checked
        by the caller. Errors propagate.
        """
        if not setting_ids:
            return {}
        conn = self._get_connection()
        conn.commit()
        cursor = conn.cursor()
        try:
            cursor.execute(
                f"SELECT setting_id, value, rev FROM {self._table('shared_settings')}"
                f" WHERE addon_id = %s AND setting_id IN ({','.join(['%s'] * len(setting_ids))})"
                " AND rev > %s",
                (addon_id, *setting_ids, int(since_rev)))
            return {str(sid): (value, int(rev)) for sid, value, rev in cursor.fetchall()}
        finally:
            cursor.close()

    def _next_settings_rev(self, cursor: Any) -> int:
        # The row lock orders concurrent writers: each one gets the next
        # revision, so a box that read up to N has seen every write <= N.
        cursor.execute(
            f"SELECT int_value FROM {self._table('sync_metadata')}"
            " WHERE key_name = 'settings_rev' FOR UPDATE")
        row = cursor.fetchone()
        return int(row[0] if row else 0) + 1

    def _set_settings_rev(self, cursor: Any, rev: int) -> None:
        cursor.execute(
            f"UPDATE {self._table('sync_metadata')} SET int_value = %s"
            " WHERE key_name = 'settings_rev'", (rev,))

    def write_setting(
        self,
        addon_id: str,
        setting_id: str,
        value: str,
        box_id: str,
        if_rev_at_most: Optional[int] = None,
    ) -> Optional[int]:
        """
        Store a setting under the next revision, in one transaction.

        With ``if_rev_at_most`` the row is only replaced while its revision
        is still at most that value (another box has not written since);
        otherwise nothing changes and None is returned. Errors propagate.

        Returns:
            The new revision, or None when the conditional write lost.
        """
        conn = self._write_connection()
        cursor = conn.cursor()
        try:
            rev = self._next_settings_rev(cursor)
            self._set_settings_rev(cursor, rev)
            sql = (f"INSERT INTO {self._table('shared_settings')}"
                   " (addon_id, setting_id, value, rev, updated_by)"
                   " VALUES (%s, %s, %s, %s, %s) ON DUPLICATE KEY UPDATE ")
            params: List[Any] = [addon_id, setting_id, value, rev, box_id]
            if if_rev_at_most is None:
                sql += ("value = VALUES(value), updated_by = VALUES(updated_by),"
                        " rev = VALUES(rev)")
            else:
                # rev is assigned last: MariaDB evaluates the assignments in
                # order, so the earlier conditions still see the old rev.
                sql += ("value = IF(rev <= %s, VALUES(value), value),"
                        " updated_by = IF(rev <= %s, VALUES(updated_by), updated_by),"
                        " rev = IF(rev <= %s, VALUES(rev), rev)")
                params += [int(if_rev_at_most)] * 3
            cursor.execute(sql, params)
            if cursor.rowcount == 0:
                conn.rollback()
                return None
            conn.commit()
            return rev
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()

    def seed_setting(
        self,
        addon_id: str,
        setting_id: str,
        value: str,
        box_id: str,
    ) -> Tuple[str, int]:
        """
        Store a setting only when no box has stored it yet; return the row.

        The returned ``(value, rev)`` is what the database holds afterwards:
        this box's value when the seed landed, another box's otherwise.
        Errors propagate.
        """
        conn = self._write_connection()
        cursor = conn.cursor()
        try:
            rev = self._next_settings_rev(cursor)
            cursor.execute(
                f"INSERT IGNORE INTO {self._table('shared_settings')}"
                " (addon_id, setting_id, value, rev, updated_by) VALUES (%s, %s, %s, %s, %s)",
                (addon_id, setting_id, value, rev, box_id))
            if cursor.rowcount:
                self._set_settings_rev(cursor, rev)
                conn.commit()
            else:
                conn.rollback()
            # Both branches ended the transaction, so this read sees the
            # row another box committed when the seed was ignored.
            cursor.execute(
                f"SELECT value, rev FROM {self._table('shared_settings')}"
                " WHERE addon_id = %s AND setting_id = %s", (addon_id, setting_id))
            row = cursor.fetchone()
            if row is None:
                raise RuntimeError(f"Seeded setting {setting_id} not found")
            return row[0], int(row[1])
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()

    def get_box_fingerprint(self, box_id: str) -> Optional[str]:
        """The fingerprint stored for a box id, or None. Errors propagate."""
        conn = self._get_connection()
        conn.commit()
        cursor = conn.cursor()
        try:
            cursor.execute(
                f"SELECT fingerprint FROM {self._table('sync_boxes')} WHERE box_id = %s",
                (box_id,))
            row = cursor.fetchone()
            return row[0] if row else None
        finally:
            cursor.close()

    def touch_box(self, box_id: str, fingerprint: str) -> None:
        """Record this box and when it was last seen. Errors propagate."""
        conn = self._write_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                f"INSERT INTO {self._table('sync_boxes')} (box_id, fingerprint)"
                " VALUES (%s, %s) ON DUPLICATE KEY UPDATE"
                " fingerprint = VALUES(fingerprint), last_seen = CURRENT_TIMESTAMP(3)",
                (box_id, fingerprint))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()

    def set_box_groups(self, box_id: str, groups: Sequence[str]) -> None:
        """Record which setting groups this box shares. Errors propagate."""
        conn = self._write_connection()
        cursor = conn.cursor()
        try:
            table = self._table('sync_box_groups')
            cursor.execute(f"DELETE FROM {table} WHERE box_id = %s", (box_id,))
            for group in groups:
                cursor.execute(
                    f"INSERT INTO {table} (box_id, group_id) VALUES (%s, %s)", (box_id, group))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()

    def set_box_clones(self, box_id: str, clones: Mapping[str, str]) -> None:
        """Record which clones (id to name) this box shares. Errors propagate."""
        conn = self._write_connection()
        cursor = conn.cursor()
        try:
            table = self._table('sync_box_clones')
            cursor.execute(f"DELETE FROM {table} WHERE box_id = %s", (box_id,))
            for addon_id in sorted(clones):
                cursor.execute(
                    f"INSERT INTO {table} (box_id, addon_id, name) VALUES (%s, %s, %s)",
                    (box_id, addon_id, clean_name(clones[addon_id], addon_id)))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()

    def get_devices(self, active_days: int = 30) -> List[Device]:
        """
        The boxes seen in the last ``active_days`` days, with their groups
        and clones.

        Names come from other boxes, so they are cleaned; equal names are
        numbered in box id order. Unknown groups and invalid clone ids are
        left out. Errors propagate.
        """
        conn = self._get_connection()
        conn.commit()
        cursor = conn.cursor()
        try:
            cursor.execute(
                f"SELECT b.box_id, b.fingerprint, g.group_id FROM {self._table('sync_boxes')} b"
                f" LEFT JOIN {self._table('sync_box_groups')} g ON g.box_id = b.box_id"
                " WHERE b.last_seen > CURRENT_TIMESTAMP(3) - INTERVAL %s DAY"
                " ORDER BY b.box_id", (active_days,))
            rows = cursor.fetchall()
            cursor.execute(
                f"SELECT box_id, addon_id, name FROM {self._table('sync_box_clones')}"
                " ORDER BY box_id, addon_id")
            clone_rows = cursor.fetchall()
        finally:
            cursor.close()
        names: Dict[str, str] = {}
        groups: Dict[str, Set[str]] = {}
        for box_id, fingerprint, group in rows:
            names[box_id] = _device_name(fingerprint)
            groups.setdefault(box_id, set())
            if group in GROUPS:
                groups[box_id].add(group)
        clones: Dict[str, Dict[str, str]] = {}
        for box_id, addon_id, name in clone_rows:
            if box_id in names and is_clone_id(addon_id):
                clones.setdefault(box_id, {})[addon_id] = clean_name(str(name or ''), addon_id)
        seen: Dict[str, int] = {}
        devices: List[Device] = []
        for box_id, name in names.items():
            seen[name] = seen.get(name, 0) + 1
            shown = name if seen[name] == 1 else f"{name} ({seen[name]})"
            devices.append(Device(str(box_id), shown, frozenset(groups[box_id]),
                                  MappingProxyType(clones.get(box_id, {}))))
        return devices

    def _cache_table(self, table: str) -> str:
        # Table names go into SQL text, so only the two cache tables pass.
        if table not in _CACHE_COLUMNS:
            raise ValueError(f"Not a cache table: {table}")
        return self._table(table)

    def get_cache_counts(self, table: str) -> Dict[int, int]:
        """Episode count per show in a shared cache table (no payload read)."""
        name = self._cache_table(table)
        conn = self._get_connection()
        conn.commit()
        cursor = conn.cursor()
        try:
            cursor.execute(f"SELECT show_id, episode_count FROM {name}")
            return {int(show_id): count for show_id, count in cursor.fetchall()}
        finally:
            cursor.close()

    def get_cache_rows(
        self,
        table: str,
        show_ids: Optional[List[int]] = None,
    ) -> Dict[int, Dict[str, Any]]:
        """
        Read rows of a shared cache table, keyed by show id.

        Reads every row, or only ``show_ids`` when given (an empty list
        reads nothing).

        Values are returned unvalidated (rows are untrusted input; the
        cache store checks them). An episodes payload that is not valid
        JSON reads as None. Database errors propagate.
        """
        name = self._cache_table(table)
        columns = _CACHE_COLUMNS[table]
        if show_ids is not None and not show_ids:
            return {}
        sql = f"SELECT show_id, {', '.join(columns)} FROM {name}"
        params: List[int] = []
        if show_ids is not None:
            params = [int(i) for i in show_ids]
            sql += f" WHERE show_id IN ({','.join(['%s'] * len(params))})"
        conn = self._get_connection()
        conn.commit()
        cursor = conn.cursor()
        try:
            if params:
                cursor.execute(sql, params)
            else:
                cursor.execute(sql)
            rows: Dict[int, Dict[str, Any]] = {}
            for show_id, *values in cursor.fetchall():
                row = dict(zip(columns, values))
                if 'episodes' in row:
                    try:
                        row['episodes'] = json.loads(row['episodes'])
                    except (TypeError, ValueError):
                        row['episodes'] = None
                rows[int(show_id)] = row
            return rows
        finally:
            cursor.close()

    def write_cache_rows(
        self,
        table: str,
        rows: Dict[int, Dict[str, Any]],
        only_missing: bool = False,
    ) -> int:
        """
        Store cache rows for the given shows in one transaction.

        Upserts by default; with ``only_missing`` existing rows win
        (seeding). Cache writes bump no revision: peers read the tables at
        their next bulk refresh, not through the change signal.
        Database errors propagate.

        Returns:
            Number of rows sent.
        """
        name = self._cache_table(table)
        if not rows:
            return 0
        columns = _CACHE_COLUMNS[table]
        params = []
        for show_id, row in rows.items():
            values = [row.get(c) for c in columns]
            if table == 'streamdetails_cache':
                values[-1] = json.dumps(row.get('episodes') or {},
                                        separators=(",", ":"))
            params.append((int(show_id), *values))
        placeholders = ", ".join(["%s"] * (len(columns) + 1))
        verb = "INSERT IGNORE INTO" if only_missing else "INSERT INTO"
        sql = f"{verb} {name} (show_id, {', '.join(columns)}) VALUES ({placeholders})"
        if not only_missing:
            sql += " ON DUPLICATE KEY UPDATE " + ", ".join(
                f"{c} = VALUES({c})" for c in columns)
        conn = self._write_connection()
        cursor = conn.cursor()
        try:
            cursor.executemany(sql, params)
            conn.commit()
            return len(params)
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()

    def delete_cache_rows(self, show_ids: List[int]) -> None:
        """Delete both caches' rows for the given shows. Errors propagate."""
        if not show_ids:
            return
        placeholders = ",".join(["%s"] * len(show_ids))
        conn = self._write_connection()
        cursor = conn.cursor()
        try:
            for table in _CACHE_COLUMNS:
                cursor.execute(
                    f"DELETE FROM {self._table(table)} WHERE show_id IN ({placeholders})",
                    list(show_ids))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()

    def delete_cache_rows_not_in(self, library_ids: Set[int]) -> None:
        """
        Delete both caches' rows of shows not in ``library_ids``.

        An empty set deletes nothing, so a failed library query cannot
        empty the caches. Errors propagate.
        """
        if not library_ids or not self._cache_tables_ready:
            return
        ids = sorted(int(i) for i in library_ids)
        placeholders = ",".join(["%s"] * len(ids))
        conn = self._write_connection()
        cursor = conn.cursor()
        try:
            for table in _CACHE_COLUMNS:
                cursor.execute(
                    f"DELETE FROM {self._table(table)} WHERE show_id NOT IN ({placeholders})",
                    ids)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()

    def _table(self, name: str) -> str:
        """
        Get the full table name with optional prefix.
        
        Args:
            name: Base table name (e.g., 'show_tracking').
        
        Returns:
            Full table name with prefix if using fallback mode.
        """
        return f"{self._table_prefix}{name}"
    
    def _migrate_schema(self) -> None:
        """
        Apply schema migrations if needed.
        
        Checks current schema version and applies any pending migrations.
        Currently a placeholder for future schema changes.
        """
        conn = self._get_connection()
        cursor = conn.cursor()
        
        try:
            cursor.execute(f"""
                SELECT int_value FROM {self._table('sync_metadata')}
                WHERE key_name = 'schema_version'
            """)
            row = cursor.fetchone()
            current_version = int(row[0]) if row else 0
            
            if current_version >= EASYTV_SCHEMA_VERSION:
                return
            
            log.info("Migrating schema",
                    event="shareddb.schema_migrate",
                    from_version=current_version,
                    to_version=EASYTV_SCHEMA_VERSION)
            
            if current_version < 2:
                self._migrate_v1_to_v2(cursor)
                current_version = 2

            # Update version marker
            cursor.execute(f"""
                INSERT INTO {self._table('sync_metadata')} (key_name, int_value)
                VALUES ('schema_version', %s)
                ON DUPLICATE KEY UPDATE int_value = VALUES(int_value)
            """, (EASYTV_SCHEMA_VERSION,))
            
            conn.commit()

        finally:
            cursor.close()

    def _migrate_v1_to_v2(self, cursor: Any) -> None:
        """
        Widen show_tracking.updated_at to millisecond precision.

        v1 stored whole seconds, which is too coarse for the change signal:
        two writes to the same show inside one second share a timestamp, so
        a peer that already consumed the first skips the second and keeps
        showing stale properties.

        Widening precision is additive and mixed-version safe. An instance
        still running v1 writes second-resolution values that simply store
        as `.000`, and both versions read the column fine.

        Args:
            cursor: Database cursor to use for execution.
        """
        cursor.execute(f"""
            ALTER TABLE {self._table('show_tracking')}
            MODIFY updated_at TIMESTAMP(3) NULL
                DEFAULT CURRENT_TIMESTAMP(3)
                ON UPDATE CURRENT_TIMESTAMP(3)
        """)
        log.info("Widened updated_at to millisecond precision",
                 event="shareddb.schema_migrate_v2",
                 table=self._table('show_tracking'))

    # =========================================================================
    # Read Operations
    # =========================================================================
    
    def get_global_rev(self) -> int:
        """
        Get current global revision. Fast scalar query (~0.5ms).
        
        Commits any pending transaction first to ensure we see the latest
        data written by other instances (required due to autocommit=False
        and MariaDB's REPEATABLE READ isolation level).
        
        Returns:
            The current global revision number, or 0 if not set.
        """
        conn = self._get_connection()
        # End any implicit transaction to get a fresh snapshot
        # Without this, we'd see stale data from when the connection
        # first started reading (REPEATABLE READ isolation)
        conn.commit()
        cursor = conn.cursor()
        try:
            cursor.execute(f"""
                SELECT int_value FROM {self._table('sync_metadata')} 
                WHERE key_name = 'global_rev'
            """)
            row = cursor.fetchone()
            return row[0] if row else 0
        finally:
            cursor.close()
    
    def get_show_tracking(self, show_id: int) -> Optional[Dict[str, Any]]:
        """
        Get tracking data for a single show.
        
        Commits any pending transaction first to ensure we see the latest
        data written by other instances.
        
        Args:
            show_id: The Kodi TV show ID.
        
        Returns:
            Dictionary with show data, or None if not found.
        """
        conn = self._get_connection()
        # End any implicit transaction to get a fresh snapshot
        conn.commit()
        cursor = conn.cursor()
        
        try:
            cursor.execute(f"""
                SELECT show_title, show_year, ondeck_episode_id,
                       ondeck_list, offdeck_list, watched_count, unwatched_count
                FROM {self._table('show_tracking')}
                WHERE show_id = %s
            """, (show_id,))
            
            row = cursor.fetchone()
            if not row:
                return None
            
            return {
                'show_title': row[0],
                'show_year': row[1],
                'ondeck_episode_id': row[2],
                'ondeck_list': json.loads(row[3] or '[]'),
                'offdeck_list': json.loads(row[4] or '[]'),
                'watched_count': row[5],
                'unwatched_count': row[6],
            }
            
        finally:
            cursor.close()
    
    def get_show_tracking_bulk_with_rev(
        self,
        show_ids: List[int]
    ) -> Tuple[Dict[int, Dict[str, Any]], int]:
        """
        Bulk fetch show tracking data with consistent revision snapshot.
        
        Uses CROSS JOIN to get revision and data in a single query,
        ensuring consistency even if a write happens during the read.
        
        Commits any pending transaction first to ensure we see the latest
        data written by other instances.
        
        Args:
            show_ids: List of Kodi TV show IDs to fetch.
        
        Returns:
            Tuple of (data_dict, revision_at_time_of_read) where:
                - data_dict: {show_id: {show data}}
                - revision: The global_rev at time of read
        """
        if not show_ids:
            return {}, self.get_global_rev()
        
        with log_timing(log, "shareddb.bulk_read", show_count=len(show_ids)):
            try:
                import pymysql.cursors
            except ImportError:
                log.warning("pymysql.cursors not available for bulk read",
                            event="shareddb.import_error")
                return {}, 0
            
            conn = self._get_connection()
            # End any implicit transaction to get a fresh snapshot
            # Without this, we'd see stale data from when the connection
            # first started reading (REPEATABLE READ isolation)
            conn.commit()
            cursor = conn.cursor(pymysql.cursors.DictCursor)
            
            try:
                placeholders = ",".join(["%s"] * len(show_ids))
                
                # Single query with CROSS JOIN for consistent snapshot
                cursor.execute(f"""
                    SELECT st.*, m.int_value AS current_rev
                    FROM {self._table('show_tracking')} st
                    CROSS JOIN (
                        SELECT int_value FROM {self._table('sync_metadata')} 
                        WHERE key_name = 'global_rev'
                    ) m
                    WHERE st.show_id IN ({placeholders})
                """, show_ids)
                
                rows = cursor.fetchall()
                
                # Extract revision from first row, or query separately if no results
                if rows:
                    revision = rows[0]['current_rev']
                else:
                    revision = self.get_global_rev()
                
                # Build result dict
                result = {}
                for row in rows:
                    show_id = row['show_id']
                    result[show_id] = {
                        'show_title': row['show_title'],
                        'show_year': row['show_year'],
                        'ondeck_episode_id': row['ondeck_episode_id'],
                        'ondeck_list': json.loads(row['ondeck_list'] or '[]'),
                        'offdeck_list': json.loads(row['offdeck_list'] or '[]'),
                        'watched_count': row['watched_count'],
                        'unwatched_count': row['unwatched_count'],
                        'updated_at': row['updated_at'],
                    }
                
                return result, revision
                
            finally:
                cursor.close()
    
    def get_all_stored_shows(self) -> Dict[int, Tuple[str, Optional[int]]]:
        """
        Get all stored shows with their title and year.
        
        Used for ID validation/migration when library is rebuilt.
        Commits any pending transaction first to ensure we see the latest data.
        
        Returns:
            Dictionary mapping show_id to (title, year) tuple.
        """
        conn = self._get_connection()
        conn.commit()  # Fresh snapshot
        cursor = conn.cursor()
        
        try:
            cursor.execute(f"""
                SELECT show_id, show_title, show_year
                FROM {self._table('show_tracking')}
            """)
            
            return {
                row[0]: (row[1], row[2])
                for row in cursor.fetchall()
            }
            
        finally:
            cursor.close()
    
    def get_tracked_show_ids(self) -> Tuple[Set[int], int]:
        """
        Get all tracked show IDs with consistent revision snapshot.

        Lightweight query returning only the set of show IDs currently
        tracked in the shared database. Used by consumers to discover
        shows added or removed by other instances.

        Returns:
            Tuple of (show_id_set, revision) where:
                - show_id_set: Set of all tracked show IDs
                - revision: The global_rev at time of read
        """
        conn = self._get_connection()
        conn.commit()  # Fresh snapshot
        cursor = conn.cursor()

        try:
            cursor.execute(f"""
                SELECT st.show_id, m.int_value AS current_rev
                FROM {self._table('show_tracking')} st
                CROSS JOIN (
                    SELECT int_value FROM {self._table('sync_metadata')}
                    WHERE key_name = 'global_rev'
                ) m
            """)

            rows = cursor.fetchall()

            if rows:
                show_ids = {row[0] for row in rows}
                revision = rows[0][1]
            else:
                show_ids = set()
                revision = self.get_global_rev()

            return show_ids, revision

        finally:
            cursor.close()

    def get_max_updated_at(self) -> Optional[Any]:
        """
        Get the maximum updated_at timestamp across all tracked shows.

        Used to seed the change-detection watermark at startup so the first
        post-startup sync only consumes rows written afterwards.

        Returns:
            The maximum updated_at value, or None if the table is empty.
        """
        conn = self._get_connection()
        conn.commit()  # Fresh snapshot
        cursor = conn.cursor()
        try:
            cursor.execute(
                f"SELECT MAX(updated_at) FROM {self._table('show_tracking')}"
            )
            row = cursor.fetchone()
            return row[0] if row else None
        finally:
            cursor.close()

    def get_show_ids_updated_since(
        self, since: Optional[Any]
    ) -> Tuple[Set[int], Optional[Any]]:
        """
        Get show IDs whose tracking row changed at or after a timestamp.

        Uses the idx_updated index. Comparison is inclusive (>=), so the row
        sitting exactly on the watermark is re-pulled on every sync and
        consumers must apply changes idempotently. Millisecond resolution
        keeps that boundary to a single row rather than everything written
        in the same second.

        Args:
            since: The watermark (a server-side updated_at value), or None.
                   When None, no rows are returned and the current maximum
                   timestamp is returned as the baseline.

        Returns:
            Tuple of (changed_show_ids, new_watermark) where new_watermark
            is the maximum updated_at among the returned rows, or `since`
            when no rows changed.
        """
        if since is None:
            return set(), self.get_max_updated_at()

        conn = self._get_connection()
        conn.commit()  # Fresh snapshot
        cursor = conn.cursor()
        try:
            cursor.execute(f"""
                SELECT show_id, updated_at
                FROM {self._table('show_tracking')}
                WHERE updated_at >= %s
            """, (since,))
            rows = cursor.fetchall()
            if not rows:
                return set(), since
            show_ids = {row[0] for row in rows}
            new_watermark = max(row[1] for row in rows)
            return show_ids, new_watermark
        finally:
            cursor.close()

    def is_empty(self) -> bool:
        """
        Check if database has no show tracking data.
        
        Returns:
            True if no shows are stored, False otherwise.
        """
        conn = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(f"SELECT COUNT(*) FROM {self._table('show_tracking')}")
            row = cursor.fetchone()
            assert row is not None
            return row[0] == 0
        finally:
            cursor.close()
    
    # =========================================================================
    # Write Operations
    # =========================================================================
    
    def set_show_tracking(self, show_id: int, data: Dict[str, Any]) -> int:
        """
        Store show tracking data with atomic revision increment.
        
        Uses LAST_INSERT_ID(expr) pattern to atomically increment revision
        and capture the new value without an extra query.

        The upsert assigns updated_at explicitly rather than relying on the
        column's ON UPDATE clause. MariaDB treats an ON DUPLICATE KEY UPDATE
        whose values all match the stored row as a no-op and leaves ON UPDATE
        timestamps untouched, so a resume-only refresh (same on-deck id, same
        lists, same counts) would otherwise leave updated_at unchanged and no
        peer would ever learn the resume point moved.

        In batch mode (within a batch_write() context):
        - With a preload, writes only rows nobody changed since it: an
          existing row while its updated_at is still the preloaded one, a
          new row only if no other instance created it first. A row that
          fails this is left alone and listed in batch_conflicts
        - Defers the revision UPDATE and commit
          to _batch_finalize(), which performs a single commit for all writes
        - Returns _batch_current_rev as a sentinel value
        - Individual DEBUG logs are suppressed unless slow (≥50ms)
        
        Outside batch mode:
        - Executes UPSERT + revision UPDATE + commit immediately
        - Returns the new global revision
        
        Args:
            show_id: The Kodi TV show ID.
            data: Dictionary containing:
                - show_title: str
                - show_year: int (optional)
                - ondeck_episode_id: int
                - ondeck_list: List[int] (optional)
                - offdeck_list: List[int] (optional)
                - watched_count: int (optional)
                - unwatched_count: int (optional)
        
        Returns:
            The new global revision after this write, or _batch_current_rev
            in batch mode (sentinel — real revision set by _batch_finalize).
        
        Raises:
            Exception: If write fails (connection rolls back).
        """
        # Skip unchanged writes in batch mode with preload.
        #
        # Every tracking field is compared, not just ondeck_episode_id: a show
        # can gain or lose episodes without its on-deck episode moving (a gap
        # episode scanned in mid-season is the common case). Comparing the id
        # alone declared those rows unchanged forever, so the new episode never
        # reached ondeck_list on any instance and random-order shows could never
        # pick it. show_title/show_year are deliberately excluded: they do not
        # affect playback and callers do not always carry them.
        if self._batch_active and self._batch_preload is not None:
            existing = self._batch_preload.get(show_id)
            if existing and tracking_fields(existing) == tracking_fields(data):
                self._batch_stats['skipped'] += 1
                return self._batch_current_rev
        
        if 'ondeck_episode_id' not in data:
            raise ValueError("set_show_tracking: missing required field 'ondeck_episode_id'")

        start_time = time.time()
        # A batch shares one transaction: only its first real write starts it,
        # so earlier upserts of the same batch are never committed early.
        if self._batch_active and self._batch_write_count > 0:
            conn = self._get_connection()
        else:
            conn = self._write_connection()
        cursor = conn.cursor()
        
        # Inside a refresh batch the row was derived from the preload and an
        # earlier Kodi read. Another instance that marked an episode watched
        # since then holds newer data, so the batch writes only rows nobody
        # changed since the preload: an existing row only while its updated_at
        # is still the preloaded one, a new row only if nobody created it.
        # Outside a batch the write follows this instance's own playback and
        # stays an unconditional upsert.
        batch_preload = self._batch_preload if self._batch_active else None
        preloaded = (batch_preload or {}).get(show_id) or {}
        expected_updated_at = preloaded.get('updated_at')
        conditional = batch_preload is not None and (
            bool(expected_updated_at) or not preloaded)
        values = (
            data.get('show_title', ''),
            data.get('show_year'),
            data['ondeck_episode_id'],
            json.dumps(data.get('ondeck_list', [])),
            json.dumps(data.get('offdeck_list', [])),
            data.get('watched_count', 0),
            data.get('unwatched_count', 0),
        )

        try:
            if conditional and expected_updated_at:
                cursor.execute(f"""
                    UPDATE {self._table('show_tracking')} SET
                        show_title = %s, show_year = %s, ondeck_episode_id = %s,
                        ondeck_list = %s, offdeck_list = %s,
                        watched_count = %s, unwatched_count = %s,
                        updated_at = CURRENT_TIMESTAMP(3)
                    WHERE show_id = %s AND updated_at = %s
                """, values + (show_id, expected_updated_at))
                if cursor.rowcount == 0:
                    return self._batch_conflict(show_id)
            elif conditional:
                try:
                    cursor.execute(f"""
                        INSERT INTO {self._table('show_tracking')}
                            (show_id, show_title, show_year, ondeck_episode_id,
                             ondeck_list, offdeck_list, watched_count,
                             unwatched_count)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """, (show_id,) + values)
                except Exception as e:
                    # 1062: duplicate key. Fails only this statement; the
                    # batch transaction and its other writes carry on.
                    if e.args[:1] != (1062,):
                        raise
                    return self._batch_conflict(show_id)
            else:
                self._upsert_show_tracking(cursor, show_id, values)
            
            # Calculate elapsed time
            elapsed_ms = (time.time() - start_time) * 1000
            is_slow = elapsed_ms >= SLOW_WRITE_THRESHOLD_MS
            
            if self._batch_active:
                # Batch mode: defer revision bump and commit to _batch_finalize
                self._batch_write_count += 1
                self._batch_stats['count'] += 1
                self._batch_stats['total_ms'] += elapsed_ms
                self._batch_stats['max_ms'] = max(
                    self._batch_stats['max_ms'], elapsed_ms
                )
                if is_slow:
                    self._batch_stats['slow_count'] += 1
                    log.debug("Slow write detected",
                             event="shareddb.write_slow",
                             show_id=show_id,
                             elapsed_ms=round(elapsed_ms, 1),
                             threshold_ms=SLOW_WRITE_THRESHOLD_MS)
                return self._batch_current_rev
            
            # Non-batch: immediate revision bump and commit
            cursor.execute(f"""
                UPDATE {self._table('sync_metadata')} 
                SET int_value = LAST_INSERT_ID(int_value + 1) 
                WHERE key_name = 'global_rev'
            """)
            
            conn.commit()
            
            cursor.execute("SELECT LAST_INSERT_ID()")
            row = cursor.fetchone()
            assert row is not None
            new_rev = row[0]
            
            log.debug("Show tracking saved",
                     event="shareddb.write",
                     show_id=show_id,
                     new_revision=new_rev,
                     elapsed_ms=round(elapsed_ms, 1))
            
            return new_rev
                     
        except Exception as e:
            conn.rollback()
            SharedDatabase._last_failure_time = time.time()
            # Always log errors, regardless of batch mode
            log.warning("Failed to save show tracking",
                       event="shareddb.write_error",
                       show_id=show_id,
                       error=str(e))
            raise
        finally:
            cursor.close()
    
    def _upsert_show_tracking(self, cursor: Any, show_id: int,
                              values: Tuple[Any, ...]) -> None:
        """Insert or overwrite one show's row, moving its updated_at."""
        cursor.execute(f"""
            INSERT INTO {self._table('show_tracking')}
                (show_id, show_title, show_year, ondeck_episode_id,
                 ondeck_list, offdeck_list, watched_count, unwatched_count)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                show_title = VALUES(show_title),
                show_year = VALUES(show_year),
                ondeck_episode_id = VALUES(ondeck_episode_id),
                ondeck_list = VALUES(ondeck_list),
                offdeck_list = VALUES(offdeck_list),
                watched_count = VALUES(watched_count),
                unwatched_count = VALUES(unwatched_count),
                updated_at = CURRENT_TIMESTAMP(3)
        """, (show_id,) + values)

    def _batch_conflict(self, show_id: int) -> int:
        """Record a batch write skipped because another instance got there first."""
        self._batch_conflicts.add(show_id)
        self._batch_stats['conflicts'] += 1
        log.debug("Row changed by another instance, not overwritten",
                  event="shareddb.write_conflict", show_id=show_id)
        return self._batch_current_rev

    def delete_show_tracking(self, show_ids: List[int]) -> int:
        """
        Delete tracking data for specified shows.
        
        Args:
            show_ids: List of show IDs to delete.
        
        Returns:
            Number of rows deleted.
        """
        if not show_ids:
            return 0
        
        conn = self._write_connection()
        cursor = conn.cursor()
        
        try:
            placeholders = ",".join(["%s"] * len(show_ids))
            cursor.execute(f"""
                DELETE FROM {self._table('show_tracking')}
                WHERE show_id IN ({placeholders})
            """, show_ids)
            
            deleted = cursor.rowcount
            if deleted > 0:
                # A deletion changes shared state; bump the revision so
                # peer daemons (rev-gated sync) reconcile. Gated on rowcount
                # so a no-op delete cannot sustain a cross-instance cascade.
                cursor.execute(f"""
                    UPDATE {self._table('sync_metadata')}
                    SET int_value = LAST_INSERT_ID(int_value + 1)
                    WHERE key_name = 'global_rev'
                """)
            conn.commit()
            
            log.debug("Deleted show tracking",
                     deleted_count=deleted,
                     show_ids=show_ids[:5])  # Log first 5 for brevity
            
            return deleted
            
        finally:
            cursor.close()
    
    def migrate_show_id(
        self,
        old_id: int,
        new_id: int,
        clear_episode_lists: bool = True
    ) -> bool:
        """
        Migrate a show's tracking data to a new ID.
        
        Used when library rebuild causes show IDs to shift.
        Optionally clears episode lists since episode IDs also shift.
        
        Args:
            old_id: The previous show ID.
            new_id: The new show ID.
            clear_episode_lists: If True, clear ondeck_list and offdeck_list
                                (episode IDs are also invalid after rebuild).
        
        Returns:
            True if migration succeeded, False if old_id not found.
        """
        conn = self._write_connection()
        cursor = conn.cursor()
        
        try:
            if clear_episode_lists:
                # Update ID and clear episode lists
                cursor.execute(f"""
                    UPDATE {self._table('show_tracking')}
                    SET show_id = %s, ondeck_list = '[]', offdeck_list = '[]'
                    WHERE show_id = %s
                """, (new_id, old_id))
            else:
                # Just update ID
                cursor.execute(f"""
                    UPDATE {self._table('show_tracking')}
                    SET show_id = %s
                    WHERE show_id = %s
                """, (new_id, old_id))
            
            success = cursor.rowcount > 0
            conn.commit()
            
            if success:
                log.info("Migrated show ID",
                        event="shareddb.id_migrated",
                        old_id=old_id,
                        new_id=new_id,
                        cleared_episodes=clear_episode_lists)
            
            return success
            
        finally:
            cursor.close()
    
    def validate_and_migrate_ids(
        self,
        current_shows: Dict[int, Tuple[str, Optional[int]]]
    ) -> Tuple[int, int, int]:
        """
        Validate stored show IDs against current Kodi library.
        
        Handles library rebuilds where show IDs may have shifted:
        - Shows with matching ID + title + year are considered valid
        - Shows with mismatched ID but matching title + year are migrated
        - Shows with no match in current library are orphaned and deleted
        
        For migrated shows, episode lists are cleared since episode IDs
        also shift during library rebuilds. The caller should trigger
        recomputation for these shows.
        
        Args:
            current_shows: Dictionary mapping current show IDs to (title, year).
                          This should come from the Kodi library query.
        
        Returns:
            Tuple of (migrated_count, orphaned_count, valid_count).
        """
        with log_timing(log, "shareddb.validate_ids", 
                       current_show_count=len(current_shows)):
            # Get all stored shows from database
            stored_shows = self.get_all_stored_shows()
            
            if not stored_shows:
                return 0, 0, 0
            
            # Build reverse lookup: (title_lower, year) -> new_id
            # Use lowercase title for case-insensitive matching
            title_year_to_new_id: Dict[Tuple[str, Optional[int]], int] = {
                (title.lower() if title else '', year): show_id
                for show_id, (title, year) in current_shows.items()
            }
            
            # Build set of stored IDs to detect duplicate-target scenarios
            stored_ids = set(stored_shows.keys())

            valid_count = 0
            migrated_count = 0
            orphaned_ids: List[int] = []
            # Stream-details payloads are keyed by episode ids, which a
            # rebuild changes too, so a migrated show's cache rows are
            # dropped and recomputed rather than moved.
            moved_ids: List[int] = []

            for stored_id, (stored_title, stored_year) in stored_shows.items():
                # Check if stored ID still exists with same title+year
                if stored_id in current_shows:
                    current_title, _current_year = current_shows[stored_id]
                    # Verify title matches (case-insensitive)
                    if (current_title and stored_title and
                        current_title.lower() == stored_title.lower()):
                        # Valid: same ID, same title
                        valid_count += 1
                        continue

                # ID doesn't match - try to find by title+year
                lookup_key = (
                    stored_title.lower() if stored_title else '',
                    stored_year
                )
                new_id = title_year_to_new_id.get(lookup_key)

                if new_id is not None and new_id != stored_id:
                    # Check if target ID already has a row in the DB
                    if new_id in stored_ids:
                        # Target already exists (valid row) - this entry is
                        # a stale duplicate, treat as orphan
                        orphaned_ids.append(stored_id)
                        log.info("Stale duplicate removed",
                                event="shareddb.stale_duplicate",
                                stale_id=stored_id,
                                valid_id=new_id,
                                title=stored_title)
                    elif self.migrate_show_id(stored_id, new_id, clear_episode_lists=True):
                        # Found match with different ID - migrate
                        migrated_count += 1
                        moved_ids.append(stored_id)
                        log.info("Show ID migrated via title+year",
                                event="shareddb.id_recovered",
                                old_id=stored_id,
                                new_id=new_id,
                                title=stored_title,
                                year=stored_year)
                    else:
                        # Migration failed (shouldn't happen, but handle it)
                        orphaned_ids.append(stored_id)
                else:
                    # No match found - show was deleted from library
                    orphaned_ids.append(stored_id)
            
            # Delete orphaned shows
            if orphaned_ids:
                deleted = self.delete_show_tracking(orphaned_ids)
                log.info("Orphaned shows cleaned up",
                        event="shareddb.orphans_deleted",
                        orphaned_count=deleted,
                        orphaned_ids=orphaned_ids[:10])  # Log first 10
            
            stale_cache_ids = orphaned_ids + moved_ids
            if stale_cache_ids and self._cache_tables_ready:
                try:
                    self.delete_cache_rows(stale_cache_ids)
                except Exception as e:
                    log.warning("Could not remove stale cache rows",
                                event="shareddb.cache_cleanup_error",
                                error=str(e), count=len(stale_cache_ids))

            orphaned_count = len(orphaned_ids)
            
            log.info("ID validation complete",
                    event="shareddb.validate_complete",
                    valid=valid_count,
                    migrated=migrated_count,
                    orphaned=orphaned_count)
            
            return migrated_count, orphaned_count, valid_count
    
    def clear_all_data(self) -> None:
        """
        Clear all EasyTV sync data from the database.
        
        Used for troubleshooting or when user wants to fully reset.
        Resets global_rev to 0 and removes all show tracking, the shared
        analysis caches and the synced settings; a new epoch makes every
        box join again.
        """
        conn = self._write_connection()
        cursor = conn.cursor()
        
        try:
            cursor.execute(f"DELETE FROM {self._table('show_tracking')}")
            if self._cache_tables_ready:
                for table in _CACHE_COLUMNS:
                    cursor.execute(f"DELETE FROM {self._table(table)}")
            if self._settings_tables_ready:
                # settings_rev is kept: boxes compare revisions, and a
                # revision that went back would hide later writes.
                cursor.execute(f"DELETE FROM {self._table('shared_settings')}")
                cursor.execute(f"DELETE FROM {self._table('sync_boxes')}")
                cursor.execute(f"DELETE FROM {self._table('sync_box_groups')}")
                cursor.execute(f"DELETE FROM {self._table('sync_box_clones')}")
                cursor.execute(f"""
                    INSERT INTO {self._table('sync_metadata')} (key_name, str_value)
                    VALUES ('epoch', %s) ON DUPLICATE KEY UPDATE str_value = VALUES(str_value)
                """, (secrets.token_hex(16),))
            cursor.execute(f"""
                UPDATE {self._table('sync_metadata')} 
                SET int_value = 0 
                WHERE key_name = 'global_rev'
            """)
            conn.commit()
            log.info("All sync data cleared", event="shareddb.clear")
        except Exception:
            conn.rollback()
            log.exception("Failed to clear sync data", event="shareddb.clear_error")
            raise
        finally:
            cursor.close()
    
    # =========================================================================
    # Migration Lock Operations
    # =========================================================================
    
    def try_claim_migration(self, instance_id: Optional[str] = None) -> bool:
        """
        Attempt to claim migration rights atomically.
        
        Uses conditional UPDATE + INSERT IGNORE with rowcount checks
        to ensure exactly one winner. Server-side time calculation
        avoids clock skew issues between clients.
        
        Args:
            instance_id: Unique identifier for this instance.
                        Defaults to hostname-pid.
        
        Returns:
            True if this instance should perform migration.
        """
        if instance_id is None:
            instance_id = f"{socket.gethostname()}-{os.getpid()}"
        
        with log_timing(log, "shareddb.migration_claim", instance_id=instance_id):
            conn = self._write_connection()
            cursor = conn.cursor()
            
            try:
                # Step 1: Try to steal a stale lock (atomic, server-side time)
                cursor.execute(f"""
                    UPDATE {self._table('sync_metadata')}
                    SET str_value = %s, updated_at = NOW()
                    WHERE key_name = 'migration_lock'
                      AND updated_at < NOW() - INTERVAL %s MINUTE
                """, (instance_id, EASYTV_MIGRATION_LOCK_TTL_MINUTES))
                
                if cursor.rowcount > 0:
                    conn.commit()
                    log.warning("Stole stale migration lock",
                               event="shareddb.migration_lock_stolen",
                               instance_id=instance_id,
                               ttl_minutes=EASYTV_MIGRATION_LOCK_TTL_MINUTES)
                    return True
                
                # Step 2: Try to create new lock (only succeeds if no row exists)
                cursor.execute(f"""
                    INSERT IGNORE INTO {self._table('sync_metadata')} 
                    (key_name, str_value, updated_at)
                    VALUES ('migration_lock', %s, NOW())
                """, (instance_id,))
                
                if cursor.rowcount > 0:
                    conn.commit()
                    log.info("Claimed migration lock",
                            event="shareddb.migration_claimed",
                            instance_id=instance_id)
                    return True
                
                # Lock exists and is fresh - someone else has it
                conn.rollback()  # Release any implicit locks
                log.info("Migration in progress by another instance",
                        event="shareddb.migration_skipped")
                return False
                
            finally:
                cursor.close()
    
    def release_migration_lock(self) -> None:
        """Release migration lock after completion."""
        conn = self._write_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(f"""
                DELETE FROM {self._table('sync_metadata')}
                WHERE key_name = 'migration_lock'
            """)
            conn.commit()
            log.info("Released migration lock", event="shareddb.migration_complete")
        finally:
            cursor.close()
    
    # =========================================================================
    # Lifecycle
    # =========================================================================
    
    def end_read(self) -> None:
        """
        End the open read transaction, keeping the connection.

        Reads start a fresh one and leave it open. A script that keeps its
        connection while a dialog waits for the user would hold that read
        view, and old row versions with it, on the shared server.
        """
        if self._conn is not None:
            self._conn.commit()

    def close(self) -> None:
        """Close the database connection."""
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None
            log.debug("Database connection closed")
    
    @property
    def easytv_db_name(self) -> str:
        """Get the name of the EasyTV database being used."""
        return self._easytv_db_name
    
    @property
    def is_using_separate_db(self) -> bool:
        """Check if using separate easytv database vs prefixed tables."""
        return self._use_separate_db
