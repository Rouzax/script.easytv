"""Tests for resources/lib/data/shared_db.py — get_tracked_show_ids."""
import re
import sys
from unittest.mock import MagicMock, patch

import pytest


def _make_shared_db(table_prefix="etv_"):
    """Create a SharedDatabase instance with mocked internals."""
    from resources.lib.data.shared_db import SharedDatabase
    db = SharedDatabase.__new__(SharedDatabase)
    mock_conn = MagicMock()
    db._conn = mock_conn
    db._table_prefix = table_prefix
    db._cache_tables_ready = False
    db._settings_tables_ready = False
    # _get_connection returns _conn after ping/reconnect; we shortcut it
    db._get_connection = MagicMock(return_value=mock_conn)

    return db, mock_conn


class TestGetTrackedShowIds:
    """Tests for SharedDatabase.get_tracked_show_ids()."""

    def test_returns_show_ids_and_revision(self):
        db, mock_conn = _make_shared_db()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_cursor.fetchall.return_value = [
            (101, 5),
            (202, 5),
            (303, 5),
        ]

        show_ids, revision = db.get_tracked_show_ids()

        assert show_ids == {101, 202, 303}
        assert revision == 5
        mock_conn.commit.assert_called_once()
        mock_cursor.close.assert_called_once()

    def test_empty_table_returns_empty_set(self):
        db, mock_conn = _make_shared_db()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_cursor.fetchall.return_value = []

        # Mock get_global_rev for the fallback path
        db.get_global_rev = MagicMock(return_value=7)

        show_ids, revision = db.get_tracked_show_ids()

        assert show_ids == set()
        assert revision == 7
        db.get_global_rev.assert_called_once()
        mock_cursor.close.assert_called_once()

    def test_single_show(self):
        db, mock_conn = _make_shared_db()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_cursor.fetchall.return_value = [(42, 3)]

        show_ids, revision = db.get_tracked_show_ids()

        assert show_ids == {42}
        assert revision == 3

    def test_revision_taken_from_first_row(self):
        """All rows have the same revision via CROSS JOIN; we take row[0][1]."""
        db, mock_conn = _make_shared_db()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_cursor.fetchall.return_value = [
            (1, 10),
            (2, 10),
        ]

        _, revision = db.get_tracked_show_ids()
        assert revision == 10

    def test_uses_correct_table_names(self):
        db, mock_conn = _make_shared_db(table_prefix="myprefix_")
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_cursor.fetchall.return_value = [(1, 1)]

        db.get_tracked_show_ids()

        sql = mock_cursor.execute.call_args[0][0]
        assert 'myprefix_show_tracking' in sql
        assert 'myprefix_sync_metadata' in sql

    def test_cursor_closed_on_exception(self):
        db, mock_conn = _make_shared_db()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_cursor.execute.side_effect = Exception("DB error")

        with pytest.raises(Exception, match="DB error"):
            db.get_tracked_show_ids()

        mock_cursor.close.assert_called_once()


class TestGetMaxUpdatedAt:
    """Tests for SharedDatabase.get_max_updated_at()."""

    def test_returns_max_value(self):
        db, mock_conn = _make_shared_db()
        cur = MagicMock()
        mock_conn.cursor.return_value = cur
        cur.fetchone.return_value = ("2026-06-23 22:00:00",)

        assert db.get_max_updated_at() == "2026-06-23 22:00:00"
        cur.close.assert_called_once()

    def test_empty_table_returns_none(self):
        db, mock_conn = _make_shared_db()
        cur = MagicMock()
        mock_conn.cursor.return_value = cur
        cur.fetchone.return_value = (None,)

        assert db.get_max_updated_at() is None


class TestGetShowIdsUpdatedSince:
    """Tests for SharedDatabase.get_show_ids_updated_since()."""

    def test_returns_changed_ids_and_max_watermark(self):
        db, mock_conn = _make_shared_db()
        cur = MagicMock()
        mock_conn.cursor.return_value = cur
        cur.fetchall.return_value = [
            (101, "2026-06-23 21:00:00"),
            (202, "2026-06-23 21:05:00"),
        ]

        ids, watermark = db.get_show_ids_updated_since("2026-06-23 20:00:00")

        assert ids == {101, 202}
        assert watermark == "2026-06-23 21:05:00"
        cur.close.assert_called_once()

    def test_no_rows_keeps_since_watermark(self):
        db, mock_conn = _make_shared_db()
        cur = MagicMock()
        mock_conn.cursor.return_value = cur
        cur.fetchall.return_value = []

        ids, watermark = db.get_show_ids_updated_since("2026-06-23 20:00:00")

        assert ids == set()
        assert watermark == "2026-06-23 20:00:00"

    def test_none_since_returns_baseline_and_no_ids(self):
        db, _mock_conn = _make_shared_db()
        db.get_max_updated_at = MagicMock(return_value="2026-06-23 22:00:00")

        ids, watermark = db.get_show_ids_updated_since(None)

        assert ids == set()
        assert watermark == "2026-06-23 22:00:00"
        db.get_max_updated_at.assert_called_once()

    def test_uses_prefixed_table_and_idx_query(self):
        db, mock_conn = _make_shared_db(table_prefix="myp_")
        cur = MagicMock()
        mock_conn.cursor.return_value = cur
        cur.fetchall.return_value = [(1, "2026-06-23 21:00:00")]

        db.get_show_ids_updated_since("2026-06-23 20:00:00")

        sql = cur.execute.call_args[0][0]
        assert "myp_show_tracking" in sql
        assert "updated_at >= %s" in sql


class TestValidateAndMigrateIds:
    """Tests for SharedDatabase.validate_and_migrate_ids()."""

    def test_valid_show_unchanged(self):
        """Show with matching ID + title is counted as valid."""
        db, mock_conn = _make_shared_db()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        # get_all_stored_shows returns one show
        db.get_all_stored_shows = MagicMock(return_value={
            100: ("Breaking Bad", 2008),
        })

        current_shows = {100: ("Breaking Bad", 2008)}

        migrated, orphaned, valid = db.validate_and_migrate_ids(current_shows)

        assert valid == 1
        assert migrated == 0
        assert orphaned == 0

    def test_stale_entry_deleted_when_target_already_exists(self):
        """Stale entry whose title+year matches an already-valid row is deleted, not migrated."""
        db, mock_conn = _make_shared_db()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        # DB has two rows for same show: stale 186 and valid 430
        db.get_all_stored_shows = MagicMock(return_value={
            186: ("ONE PIECE", 2023),
            430: ("ONE PIECE", 2023),
        })
        db.delete_show_tracking = MagicMock(return_value=1)
        db.migrate_show_id = MagicMock(return_value=True)

        # Current library only has show 430
        current_shows = {430: ("ONE PIECE", 2023)}

        migrated, orphaned, valid = db.validate_and_migrate_ids(current_shows)

        assert valid == 1      # show 430 is valid
        assert orphaned == 1   # show 186 is orphaned
        assert migrated == 0   # no migration attempted
        # migrate_show_id must NOT be called (would cause duplicate key)
        db.migrate_show_id.assert_not_called()
        # 186 should be in the deleted orphans
        db.delete_show_tracking.assert_called_once()
        deleted_ids = db.delete_show_tracking.call_args[0][0]
        assert 186 in deleted_ids

    def test_legitimate_migration_still_works(self):
        """Show whose ID shifted (no existing row at target) migrates normally."""
        db, mock_conn = _make_shared_db()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        # DB has show 50 ("The Office", 2005) but library now has it at 75
        db.get_all_stored_shows = MagicMock(return_value={
            50: ("The Office", 2005),
        })
        db.migrate_show_id = MagicMock(return_value=True)
        db.delete_show_tracking = MagicMock(return_value=0)

        current_shows = {75: ("The Office", 2005)}

        migrated, orphaned, valid = db.validate_and_migrate_ids(current_shows)

        assert migrated == 1
        assert orphaned == 0
        assert valid == 0
        db.migrate_show_id.assert_called_once_with(50, 75, clear_episode_lists=True)


class TestIsAvailableDoesNotMutateAdvertisedConfig:
    """
    Regression: clones share window properties with the main service.
    is_available() must never clear PROP_SHARED_DB_NAME / PROP_SHARED_DB_TABLE_PREFIX
    on connection failure; those are owned by the main service, and clearing them
    from a clone process permanently disables sync until the main service restarts.
    See RCA dated 2026-04-07.
    """

    @pytest.fixture(autouse=True)
    def _reset_backoff(self):
        """Reset class-level backoff state so tests don't bleed into each other."""
        from resources.lib.data.shared_db import SharedDatabase
        SharedDatabase._last_failure_time = 0
        SharedDatabase._backoff_notified = False
        yield
        SharedDatabase._last_failure_time = 0
        SharedDatabase._backoff_notified = False

    def test_pymysql_import_error_does_not_clear_advertised_config(self, mocker):
        """Real ImportError path: clone tries to connect, pymysql missing, advertisement preserved."""
        import sys

        from resources.lib.constants import (
            PROP_SHARED_DB_NAME,
            PROP_SHARED_DB_TABLE_PREFIX,
        )
        from resources.lib.data import shared_db as shared_db_mod
        from resources.lib.data.shared_db import SharedDatabase

        # Capture clearProperty calls; getProperty is unused on the failure path
        mock_window = mocker.patch.object(shared_db_mod, 'WINDOW')
        cleared_keys = []
        mock_window.clearProperty.side_effect = lambda key: cleared_keys.append(key)

        # Force a real ImportError on `import pymysql` inside _connect()
        saved = sys.modules.get('pymysql', 'NOT_PRESENT')
        sys.modules['pymysql'] = None
        try:
            db = SharedDatabase()
            db._easytv_db_name = 'easytv_mastervideo'
            db._table_prefix = ''
            result = db.is_available()
        finally:
            if saved == 'NOT_PRESENT':
                sys.modules.pop('pymysql', None)
            else:
                sys.modules['pymysql'] = saved

        assert result is False, "is_available should return False when pymysql missing"
        assert PROP_SHARED_DB_NAME not in cleared_keys, (
            "is_available must not clear PROP_SHARED_DB_NAME; it's owned by main service"
        )
        assert PROP_SHARED_DB_TABLE_PREFIX not in cleared_keys, (
            "is_available must not clear PROP_SHARED_DB_TABLE_PREFIX; it's owned by main service"
        )

    def test_pymysql_import_error_does_not_clear_sync_rev(self, mocker):
        """sync_rev is local cache state of the main service; clones must not clear it."""
        import sys

        from resources.lib.data import shared_db as shared_db_mod
        from resources.lib.data.shared_db import SharedDatabase

        mock_window = mocker.patch.object(shared_db_mod, 'WINDOW')
        cleared_keys = []
        mock_window.clearProperty.side_effect = lambda key: cleared_keys.append(key)

        saved = sys.modules.get('pymysql', 'NOT_PRESENT')
        sys.modules['pymysql'] = None
        try:
            db = SharedDatabase()
            db.is_available()
        finally:
            if saved == 'NOT_PRESENT':
                sys.modules.pop('pymysql', None)
            else:
                sys.modules['pymysql'] = saved

        assert "EasyTV.sync_rev" not in cleared_keys, (
            "is_available must not clear EasyTV.sync_rev; it's main-service-owned cache state"
        )


class TestForAdvertised:
    """A connection to the database the main add-on's service advertises."""

    @pytest.mark.parametrize("prefix, separate", [("", True), ("easytv_", False)])
    def test_sets_up_the_advertised_database(self, prefix, separate):
        from resources.lib.data.shared_db import SharedDatabase
        db = SharedDatabase.for_advertised("easytv_my-videos", prefix)
        assert db is not None
        assert db._easytv_db_name == "easytv_my-videos"
        assert db._table_prefix == prefix
        assert db._use_separate_db is separate
        # The service owns the tables.
        assert db._schema_initialized

    @pytest.mark.parametrize("name, prefix", [
        ("", ""),
        ("easytv_db", "x; DROP TABLE t; --"),
        ("easytv_db", "other_"),
    ])
    def test_refuses_what_the_service_never_advertises(self, name, prefix):
        # The prefix goes into SQL text; anything else on the box can set
        # the property.
        from resources.lib.data.shared_db import SharedDatabase
        assert SharedDatabase.for_advertised(name, prefix) is None


class TestGetShowTrackingBulkWithRev:
    """Tests for SharedDatabase.get_show_tracking_bulk_with_rev()."""

    def test_returns_updated_at_per_show(self):
        db, mock_conn = _make_shared_db()
        cur = MagicMock()
        mock_conn.cursor.return_value = cur
        cur.fetchall.return_value = [{
            'show_id': 42,
            'show_title': 'X',
            'show_year': 2020,
            'ondeck_episode_id': 100,
            'ondeck_list': '[100]',
            'offdeck_list': '[]',
            'watched_count': 1,
            'unwatched_count': 5,
            'updated_at': '2026-06-24 10:00:00',
            'current_rev': 7,
        }]

        # The method imports pymysql.cursors for a DictCursor; mock it so the
        # test runs without pymysql installed (e.g. CI), matching how the other
        # connection internals are mocked here.
        fake_pymysql = MagicMock()
        with patch.dict(
            sys.modules,
            {'pymysql': fake_pymysql, 'pymysql.cursors': fake_pymysql.cursors},
        ):
            data, rev = db.get_show_tracking_bulk_with_rev([42])

        assert rev == 7
        assert data[42]['updated_at'] == '2026-06-24 10:00:00'
        assert data[42]['ondeck_episode_id'] == 100


class TestDeleteBumpsRevision:
    """Tests that delete_show_tracking bumps global_rev when rows are deleted."""

    def test_bumps_global_rev_when_rows_deleted(self):
        db, mock_conn = _make_shared_db()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        mock_cursor.rowcount = 2
        db.delete_show_tracking([11, 12])

        sql_calls = " ".join(c.args[0] for c in mock_cursor.execute.call_args_list)
        assert "global_rev" in sql_calls

    def test_no_rev_bump_when_no_rows_deleted(self):
        db, mock_conn = _make_shared_db()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        mock_cursor.rowcount = 0
        db.delete_show_tracking([99])

        sql_calls = " ".join(c.args[0] for c in mock_cursor.execute.call_args_list)
        assert "global_rev" not in sql_calls

    def test_returns_deleted_count(self):
        db, mock_conn = _make_shared_db()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor

        mock_cursor.rowcount = 3
        result = db.delete_show_tracking([1, 2, 3])

        assert result == 3


class TestSetShowTrackingChangeSignal:
    """set_show_tracking must make updated_at a reliable change signal.

    MariaDB skips an ON DUPLICATE KEY UPDATE whose values are all identical
    to the stored row, so ON UPDATE CURRENT_TIMESTAMP never fires. A
    resume-only refresh rewrites the same on-deck id, lists and counts, so
    without an explicit assignment the row looks unchanged to every peer and
    the resume point never propagates.
    """

    def _write(self, db, mock_conn):
        cur = MagicMock()
        mock_conn.cursor.return_value = cur
        cur.fetchone.return_value = (42,)
        db.set_show_tracking(1, {
            'show_title': 'All Her Fault',
            'show_year': 2025,
            'ondeck_episode_id': 5947,
            'ondeck_list': [5947],
            'offdeck_list': [],
            'watched_count': 7,
            'unwatched_count': 1,
        })
        return cur

    def test_upsert_forces_updated_at_to_advance(self):
        db, mock_conn = _make_shared_db()
        db._batch_active = False
        db._batch_preload = None

        cur = self._write(db, mock_conn)

        upsert = cur.execute.call_args_list[0].args[0]
        assert "updated_at = CURRENT_TIMESTAMP(3)" in upsert

    def test_updated_at_assignment_is_inside_the_upsert(self):
        db, mock_conn = _make_shared_db()
        db._batch_active = False
        db._batch_preload = None

        cur = self._write(db, mock_conn)

        upsert = cur.execute.call_args_list[0].args[0]
        clause = upsert.split("ON DUPLICATE KEY UPDATE", 1)[1]
        assert "updated_at" in clause


class TestSchemaMillisecondPrecision:
    """updated_at needs sub-second resolution.

    The browse refresh gate compares SyncedAt == updated_at exactly. At
    whole-second resolution two writes inside one second share a timestamp,
    so a peer that consumed the first silently skips the second.
    """

    def test_create_tables_declares_millisecond_updated_at(self):
        db, _mock_conn = _make_shared_db()
        cur = MagicMock()

        db._create_tables(cur)

        show_tracking = cur.execute.call_args_list[0].args[0]
        assert "TIMESTAMP(3)" in show_tracking
        assert "CURRENT_TIMESTAMP(3)" in show_tracking

    def test_migration_widens_updated_at_precision(self):
        db, mock_conn = _make_shared_db()
        cur = MagicMock()
        mock_conn.cursor.return_value = cur
        cur.fetchone.return_value = (1,)

        db._migrate_schema()

        sql = " ".join(c.args[0] for c in cur.execute.call_args_list)
        assert "ALTER TABLE" in sql
        assert "TIMESTAMP(3)" in sql

    def test_migration_is_skipped_when_already_current(self):
        from resources.lib.constants import EASYTV_SCHEMA_VERSION

        db, mock_conn = _make_shared_db()
        cur = MagicMock()
        mock_conn.cursor.return_value = cur
        cur.fetchone.return_value = (EASYTV_SCHEMA_VERSION,)

        db._migrate_schema()

        sql = " ".join(c.args[0] for c in cur.execute.call_args_list)
        assert "ALTER TABLE" not in sql


class TestSetShowTrackingChangeDetection:
    """Tests for the batch skip predicate in SharedDatabase.set_show_tracking().

    A show whose episode set changes without its on-deck episode moving (a gap
    episode scanned in mid-season, say) must still be written. Comparing only
    ondeck_episode_id froze such rows indefinitely, so the added episode never
    reached the on-deck list on any instance.
    """

    def _make_batching_db(self, existing):
        db, mock_conn = _make_shared_db()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        db._batch_active = True
        db._batch_preload = {387: existing}
        db._batch_current_rev = 7
        db._batch_stats = db._reset_batch_stats()
        db._batch_write_count = 0
        return db, mock_cursor

    def _existing_row(self):
        return {
            'show_title': 'Years and Years',
            'show_year': 2019,
            'ondeck_episode_id': 4153,
            'ondeck_list': [4153, 4154, 4155, 4156, 4157],
            'offdeck_list': [],
            'watched_count': 0,
            'unwatched_count': 5,
        }

    def _payload(self, **overrides):
        data = {
            'show_title': 'Years and Years',
            'show_year': 2019,
            'ondeck_episode_id': 4153,
            'ondeck_list': [4153, 4154, 4155, 4156, 4157],
            'offdeck_list': [],
            'watched_count': 0,
            'unwatched_count': 5,
        }
        data.update(overrides)
        return data

    def test_identical_payload_is_still_skipped(self):
        """The batching optimisation must survive: no change, no write."""
        db, mock_cursor = self._make_batching_db(self._existing_row())

        db.set_show_tracking(387, self._payload())

        mock_cursor.execute.assert_not_called()
        assert db._batch_stats['skipped'] == 1

    def test_new_episode_in_ondeck_list_is_written(self):
        """A gap episode added mid-season leaves ondeck_episode_id untouched."""
        db, mock_cursor = self._make_batching_db(self._existing_row())

        db.set_show_tracking(387, self._payload(
            ondeck_list=[4153, 4154, 4155, 6311, 4156, 4157],
            unwatched_count=6,
        ))

        mock_cursor.execute.assert_called_once()
        assert db._batch_stats['skipped'] == 0

    def test_changed_offdeck_list_is_written(self):
        db, mock_cursor = self._make_batching_db(self._existing_row())

        db.set_show_tracking(387, self._payload(offdeck_list=[9001]))

        mock_cursor.execute.assert_called_once()

    def test_changed_watched_count_is_written(self):
        db, mock_cursor = self._make_batching_db(self._existing_row())

        db.set_show_tracking(387, self._payload(watched_count=2))

        mock_cursor.execute.assert_called_once()

    def test_changed_ondeck_episode_is_still_written(self):
        db, mock_cursor = self._make_batching_db(self._existing_row())

        db.set_show_tracking(387, self._payload(ondeck_episode_id=4154))

        mock_cursor.execute.assert_called_once()


class TestConnectTimeouts:
    """A half-dead database server must not hang the service thread."""

    def test_connect_sets_connect_read_and_write_timeouts(self):
        from resources.lib.constants import (
            SHARED_DB_CONNECT_TIMEOUT_S,
            SHARED_DB_IO_TIMEOUT_S,
        )
        from resources.lib.data.shared_db import SharedDatabase

        db = SharedDatabase()
        db._config = {"host": "db", "port": 3306, "user": "u", "password": "p"}
        db._schema_initialized = True  # connection settings only
        fake = MagicMock()
        with patch.dict(sys.modules, {"pymysql": fake}):
            db._connect()

        kwargs = fake.connect.call_args.kwargs
        assert kwargs["connect_timeout"] == SHARED_DB_CONNECT_TIMEOUT_S
        assert kwargs["read_timeout"] == SHARED_DB_IO_TIMEOUT_S
        assert kwargs["write_timeout"] == SHARED_DB_IO_TIMEOUT_S
        # pymysql's own defaults are a 10 s connect timeout and none at all
        # for reads and writes.
        assert 0 < SHARED_DB_CONNECT_TIMEOUT_S <= 10
        assert 0 < SHARED_DB_IO_TIMEOUT_S


class TestWritesStartAFreshTransaction:
    """Every write path ends any read transaction before its first statement.

    Reads commit before reading but leave their own transaction open, so the
    connection keeps that read's snapshot. On MariaDB with
    innodb_snapshot_isolation (on in newer releases) a write in that same
    transaction fails with error 1020 when another instance changed a row it
    touches since the read, and the global_rev bump every write makes is such
    a row. Verified against MariaDB 12.3: read show_tracking, a peer bumps
    global_rev, then the revision UPDATE fails unless a commit comes first.
    """

    def _record(self, mock_conn):
        calls = []
        cursor = MagicMock()
        cursor.rowcount = 1
        cursor.fetchone.return_value = (5,)
        cursor.fetchall.return_value = []
        cursor.execute.side_effect = lambda *a, **k: calls.append("execute")
        mock_conn.cursor.return_value = cursor
        mock_conn.commit.side_effect = lambda: calls.append("commit")
        return calls

    def _row(self):
        return {'show_title': 'Barry', 'show_year': 2018,
                'ondeck_episode_id': 16, 'ondeck_list': [16],
                'offdeck_list': [], 'watched_count': 1, 'unwatched_count': 1}

    def test_set_show_tracking(self):
        db, conn = _make_shared_db()
        db._batch_active = False
        db._batch_preload = None
        calls = self._record(conn)
        db.set_show_tracking(7, self._row())
        assert calls[0] == "commit", calls

    def test_delete_show_tracking(self):
        db, conn = _make_shared_db()
        calls = self._record(conn)
        db.delete_show_tracking([7])
        assert calls[0] == "commit", calls

    def test_migrate_show_id(self):
        db, conn = _make_shared_db()
        calls = self._record(conn)
        db.migrate_show_id(7, 8)
        assert calls[0] == "commit", calls

    def test_clear_all_data(self):
        db, conn = _make_shared_db()
        calls = self._record(conn)
        db.clear_all_data()
        assert calls[0] == "commit", calls

    def test_try_claim_migration(self):
        db, conn = _make_shared_db()
        calls = self._record(conn)
        db.try_claim_migration("box-1")
        assert calls[0] == "commit", calls

    def test_release_migration_lock(self):
        db, conn = _make_shared_db()
        calls = self._record(conn)
        db.release_migration_lock()
        assert calls[0] == "commit", calls

    def test_batch_commits_once_before_its_first_write(self):
        db, conn = _make_shared_db()
        calls = self._record(conn)
        with db.batch_write():
            db.set_show_tracking(7, self._row())
            db.set_show_tracking(8, self._row())
        # One fresh start, two upserts, then the finalize bump and its commit.
        assert calls[:3] == ["commit", "execute", "execute"], calls
        assert calls.count("commit") == 2, calls

    def test_batch_with_only_skipped_writes_opens_no_connection(self):
        db, conn = _make_shared_db()
        calls = self._record(conn)
        with db.batch_write(preload={7: self._row()}, current_rev=5):
            db.set_show_tracking(7, self._row())
        assert calls == []
        db._get_connection.assert_not_called()


class _DbError(Exception):
    """Stands in for pymysql errors, which carry the MySQL code as args[0]."""


def _db_failing_with(exc, first_only=False):
    """SharedDatabase whose first cursor.execute raises ``exc``.

    With ``first_only`` later statements succeed, so the fallback path
    can run to completion.
    """
    db, conn = _make_shared_db(table_prefix="")
    db._config = {'name': 'MyVideos'}
    db._use_separate_db = False
    db._easytv_db_name = ""
    cursor = MagicMock()
    calls = {'n': 0}

    def execute(*_args, **_kwargs):
        calls['n'] += 1
        if calls['n'] == 1 or not first_only:
            raise exc

    cursor.execute.side_effect = execute
    conn.cursor.return_value = cursor
    return db, conn


class TestSchemaInitFallback:
    """Only a refused permission moves EasyTV into Kodi's video database."""

    def test_transient_error_does_not_fall_back(self):
        from resources.lib.constants import EASYTV_TABLE_PREFIX
        db, conn = _db_failing_with(_DbError(2013, "Lost connection"))
        with pytest.raises(_DbError):
            db._initialize_schema()
        conn.select_db.assert_not_called()
        assert db._table_prefix != EASYTV_TABLE_PREFIX

    @pytest.mark.parametrize("code", [1044, 1142, 1227])
    def test_privilege_error_falls_back_to_kodi_db(self, code, mocker):
        from resources.lib.constants import EASYTV_TABLE_PREFIX
        db, conn = _db_failing_with(_DbError(code, "denied"), first_only=True)
        mocker.patch.object(db, "_find_kodi_video_database", return_value="MyVideos131")
        mocker.patch.object(db, "_create_tables")
        mocker.patch.object(db, "_migrate_schema")
        db._initialize_schema()
        conn.select_db.assert_called_with("MyVideos131")
        assert db._table_prefix == EASYTV_TABLE_PREFIX

    def test_failed_setup_drops_the_connection_so_setup_is_retried(self):
        from resources.lib.data.shared_db import SharedDatabase

        db = SharedDatabase()
        db._config = {"host": "db", "port": 3306, "user": "u", "password": "p"}
        fake = MagicMock()
        conn = fake.connect.return_value
        with patch.dict(sys.modules, {"pymysql": fake}), \
                patch.object(db, "_initialize_schema",
                             side_effect=_DbError(2013, "Lost connection")):
            with pytest.raises(_DbError):
                db._connect()
        assert db._conn is None
        assert db._schema_initialized is False
        conn.close.assert_called_once()


class TestBatchWriteKeepsPeerRows:
    """A full refresh never overwrites a row another box wrote meanwhile.

    The refresh derives each row from Kodi and its preload; a peer that marks
    an episode watched between that read and this write has newer data.
    Verified against MariaDB 12.3 with innodb_snapshot_isolation on: inside
    the batch transaction, an UPDATE whose updated_at condition no longer
    matches affects 0 rows without error, a duplicate INSERT fails only that
    statement (1062), and the transaction commits the other writes.
    """

    UPDATED = '2026-12-08 08:00:00.123'

    def _row(self, **changes):
        row = {'show_title': 'Barry', 'show_year': 2018,
               'ondeck_episode_id': 16, 'ondeck_list': [16, 17],
               'offdeck_list': [], 'watched_count': 1, 'unwatched_count': 2}
        row.update(changes)
        return row

    def _db(self, rowcount=1, execute_error=None):
        db, conn = _make_shared_db()
        cursor = MagicMock()
        cursor.rowcount = rowcount
        if execute_error is not None:
            cursor.execute.side_effect = execute_error
        conn.cursor.return_value = cursor
        return db, conn, cursor

    def test_changed_row_is_written_only_if_unchanged_since_the_preload(self):
        db, _, cursor = self._db(rowcount=1)
        preload = {7: self._row(updated_at=self.UPDATED)}
        with db.batch_write(preload=preload, current_rev=5):
            db.set_show_tracking(7, self._row(ondeck_episode_id=17))
        sql, params = cursor.execute.call_args_list[0].args
        assert sql.lstrip().startswith("UPDATE")
        assert "updated_at = %s" in sql
        assert params[-2:] == (7, self.UPDATED)
        assert db.batch_conflicts == set()

    def test_row_a_peer_rewrote_is_left_alone_and_reported(self):
        db, conn, _ = self._db(rowcount=0)
        preload = {7: self._row(updated_at=self.UPDATED)}
        with db.batch_write(preload=preload, current_rev=5):
            db.set_show_tracking(7, self._row(ondeck_episode_id=17))
        assert db.batch_conflicts == {7}
        # Not a write: no revision bump for it. The one rollback only ends
        # the clash-only transaction; there is nothing of ours to undo.
        assert db.batch_final_rev is None
        conn.rollback.assert_called_once()

    def test_show_a_peer_added_first_is_reported_not_raised(self):
        db, conn, _ = self._db(execute_error=_DbError(1062, "Duplicate entry"))
        with db.batch_write(preload={}, current_rev=5):
            db.set_show_tracking(7, self._row())
        assert db.batch_conflicts == {7}
        conn.rollback.assert_called_once()

    def test_other_insert_errors_still_raise(self):
        db, _, _ = self._db(execute_error=_DbError(1146, "Table doesn't exist"))
        with pytest.raises(_DbError):
            with db.batch_write(preload={}, current_rev=5):
                db.set_show_tracking(7, self._row())

    def test_conflicts_start_empty_for_each_batch(self):
        db, _, _ = self._db(rowcount=0)
        preload = {7: self._row(updated_at=self.UPDATED)}
        with db.batch_write(preload=preload, current_rev=5):
            db.set_show_tracking(7, self._row(ondeck_episode_id=17))
        with db.batch_write(preload=preload, current_rev=5):
            pass
        assert db.batch_conflicts == set()

    def test_write_outside_a_batch_is_unconditional(self):
        db, _, cursor = self._db(rowcount=1)
        cursor.fetchone.return_value = (6,)
        db._batch_active = False
        db._batch_preload = None
        db.set_show_tracking(7, self._row())
        assert cursor.execute.call_args_list[0].args[0].lstrip().startswith("INSERT")


class TestBatchFinalizeAfterPeerActivity:
    """What a batch tells its caller when another box was busy meanwhile."""

    def _row(self, **changes):
        row = {'show_title': 'Barry', 'show_year': 2018,
               'ondeck_episode_id': 16, 'ondeck_list': [16, 17],
               'offdeck_list': [], 'watched_count': 1, 'unwatched_count': 2}
        row.update(changes)
        return row

    def _db(self, rowcounts, final_rev):
        db, conn = _make_shared_db()
        cursor = MagicMock()
        counts = iter(rowcounts)

        def execute(*_a, **_k):
            cursor.rowcount = next(counts, 1)
        cursor.execute.side_effect = execute
        cursor.fetchone.return_value = (final_rev,)
        conn.cursor.return_value = cursor
        return db, conn, cursor

    def test_new_show_counts_as_a_write(self):
        db, _, cursor = self._db([1], final_rev=6)
        with db.batch_write(preload={}, current_rev=5):
            db.set_show_tracking(7, self._row())
        sql = cursor.execute.call_args_list[0].args[0]
        assert "ON DUPLICATE KEY" not in sql
        assert db.batch_final_rev == 6
        assert db.batch_peer_wrote is False

    def test_clash_after_a_write_still_commits_the_write(self):
        db, conn, cursor = self._db([1, 0], final_rev=6)
        preload = {7: self._row(updated_at='t7'), 8: self._row(updated_at='t8')}
        with db.batch_write(preload=preload, current_rev=5):
            db.set_show_tracking(7, self._row(watched_count=2))
            db.set_show_tracking(8, self._row(watched_count=2))
        bump_sql, bump_params = cursor.execute.call_args_list[2].args
        assert "global_rev" in bump_sql and bump_params == (1,)
        conn.commit.assert_called()
        assert db.batch_conflicts == {8}

    def test_peer_write_during_the_batch_is_reported(self):
        # One write of ours, but the revision moved by two: someone else wrote.
        db, _, _ = self._db([1], final_rev=7)
        preload = {7: self._row(updated_at='t7')}
        with db.batch_write(preload=preload, current_rev=5):
            db.set_show_tracking(7, self._row(watched_count=2))
        assert db.batch_peer_wrote is True

    def test_batch_of_only_clashes_releases_its_locks(self):
        db, conn, _ = self._db([0], final_rev=5)
        preload = {7: self._row(updated_at='t7')}
        with db.batch_write(preload=preload, current_rev=5):
            db.set_show_tracking(7, self._row(watched_count=2))
        conn.rollback.assert_called_once()
        assert db.batch_final_rev is None


def _recording_db():
    """SharedDatabase whose cursor records every SQL statement it runs."""
    db, conn = _make_shared_db()
    cursor = MagicMock()
    conn.cursor.return_value = cursor
    return db, conn, cursor


def _sql(cursor) -> list:
    return [" ".join(str(c.args[0]).split()) for c in cursor.execute.call_args_list
            + cursor.executemany.call_args_list if c.args]


class TestCacheTables:
    """Shared duration and stream-details caches (one row per show)."""

    def test_cache_tables_are_created_in_their_own_step(self):
        db, conn, cursor = _recording_db()

        def execute(sql, *_a, **_k):
            if "duration_cache" in sql:
                raise _DbError(1142, "denied")
        cursor.execute.side_effect = execute

        db._create_cache_tables()

        assert db.cache_tables_ready is False

    def test_cache_tables_ready_after_creation(self):
        db, conn, cursor = _recording_db()
        db._create_cache_tables()
        assert db.cache_tables_ready is True
        sql = " ".join(_sql(cursor))
        assert "CREATE TABLE IF NOT EXISTS etv_duration_cache" in sql
        assert "CREATE TABLE IF NOT EXISTS etv_streamdetails_cache" in sql

    def test_write_cache_rows_does_not_bump_any_revision(self):
        db, conn, cursor = _recording_db()
        db.write_cache_rows("duration_cache", {5: {
            "title": "A", "median_seconds": 1800, "episode_count": 10,
            "calculated_at": "2026-12-08T10:00:00"}})
        sql = " ".join(_sql(cursor))
        assert "global_rev" not in sql and "settings_rev" not in sql
        assert "ON DUPLICATE KEY UPDATE" in sql
        assert conn.commit.call_count >= 1

    def test_only_missing_uses_insert_ignore(self):
        db, conn, cursor = _recording_db()
        db.write_cache_rows("streamdetails_cache",
                            {5: {"episode_count": 1, "episodes": {"9": {"duration": 60}}}},
                            only_missing=True)
        sql = _sql(cursor)
        assert sql and sql[-1].startswith("INSERT IGNORE INTO etv_streamdetails_cache")
        sent = cursor.executemany.call_args.args[1]
        assert sent == [(5, 1, '{"9":{"duration":60}}')]

    def test_get_cache_rows_commits_before_reading(self):
        db, conn, cursor = _recording_db()
        order = []
        conn.commit.side_effect = lambda: order.append("commit")
        cursor.execute.side_effect = lambda *a, **k: order.append("execute")
        cursor.fetchall.return_value = [(5, 1, '{"9":{"duration":60}}')]

        rows = db.get_cache_rows("streamdetails_cache")

        assert order[0] == "commit"
        assert rows == {5: {"episode_count": 1, "episodes": {"9": {"duration": 60}}}}

    def test_unparsable_episodes_payload_reads_as_none(self):
        db, conn, cursor = _recording_db()
        cursor.fetchall.return_value = [(5, 1, "{not json")]
        assert db.get_cache_rows("streamdetails_cache") == {
            5: {"episode_count": 1, "episodes": None}}

    def test_unknown_table_name_is_refused(self):
        db, _conn, _cursor = _recording_db()
        with pytest.raises(ValueError):
            db.get_cache_rows("show_tracking")
        with pytest.raises(ValueError):
            db.write_cache_rows("show_tracking", {1: {}})

    def test_orphans_and_migrated_old_ids_lose_cache_rows(self):
        db, _conn, _cursor = _recording_db()
        db._cache_tables_ready = True
        db.get_all_stored_shows = MagicMock(return_value={
            9: ("Gone", 2001), 4: ("Moved", 2002), 1: ("Kept", 2003)})
        db.migrate_show_id = MagicMock(return_value=True)
        db.delete_show_tracking = MagicMock(return_value=1)
        db.delete_cache_rows = MagicMock()

        db.validate_and_migrate_ids({40: ("Moved", 2002), 1: ("Kept", 2003)})

        db.delete_cache_rows.assert_called_once()
        assert sorted(db.delete_cache_rows.call_args.args[0]) == [4, 9]

    def test_cache_row_cleanup_failure_does_not_stop_validation(self):
        db, _conn, _cursor = _recording_db()
        db._cache_tables_ready = True
        db.get_all_stored_shows = MagicMock(return_value={9: ("Gone", 2001)})
        db.delete_show_tracking = MagicMock(return_value=1)
        db.delete_cache_rows = MagicMock(side_effect=_DbError(2013, "lost"))

        assert db.validate_and_migrate_ids({1: ("Kept", 2003)}) == (0, 1, 0)

    def test_fully_watched_show_keeps_cache_row(self):
        db, _conn, cursor = _recording_db()
        cursor.rowcount = 1
        db.delete_show_tracking([7])
        assert not any("_cache" in s for s in _sql(cursor))

    def test_delete_cache_rows_clears_both_tables(self):
        db, conn, cursor = _recording_db()
        db.delete_cache_rows([4, 9])
        sql = " ".join(_sql(cursor))
        assert "DELETE FROM etv_duration_cache" in sql
        assert "DELETE FROM etv_streamdetails_cache" in sql
        assert "global_rev" not in sql

    def test_clear_all_data_empties_cache_tables(self):
        db, conn, cursor = _recording_db()
        db._cache_tables_ready = True
        db.clear_all_data()
        sql = _sql(cursor)
        assert "DELETE FROM etv_duration_cache" in sql
        assert "DELETE FROM etv_streamdetails_cache" in sql
        assert sql.index("DELETE FROM etv_show_tracking") < sql.index("DELETE FROM etv_duration_cache")


class TestCacheRowSelection:
    """Reading only what a box lacks keeps a warm start as fast as before."""

    def test_get_cache_counts_reads_no_payload(self):
        db, conn, cursor = _recording_db()
        cursor.fetchall.return_value = [(5, 10), (6, 3)]
        assert db.get_cache_counts("streamdetails_cache") == {5: 10, 6: 3}
        sql = _sql(cursor)[-1]
        assert sql == "SELECT show_id, episode_count FROM etv_streamdetails_cache"
        assert conn.commit.call_count >= 1

    def test_get_cache_rows_for_some_shows(self):
        db, conn, cursor = _recording_db()
        cursor.fetchall.return_value = [(6, 3, "{}")]
        db.get_cache_rows("streamdetails_cache", show_ids=[6, 7])
        assert _sql(cursor)[-1].endswith("WHERE show_id IN (%s,%s)")
        assert cursor.execute.call_args.args[1] == [6, 7]

    def test_no_show_ids_reads_nothing(self):
        db, conn, cursor = _recording_db()
        assert db.get_cache_rows("streamdetails_cache", show_ids=[]) == {}
        cursor.execute.assert_not_called()


class TestCacheRowsOutsideTheLibrary:
    def test_rows_of_shows_not_in_the_library_are_deleted(self):
        db, conn, cursor = _recording_db()
        db._cache_tables_ready = True
        db.delete_cache_rows_not_in({4, 9})
        sql = _sql(cursor)
        assert "DELETE FROM etv_duration_cache WHERE show_id NOT IN (%s,%s)" in sql
        assert "DELETE FROM etv_streamdetails_cache WHERE show_id NOT IN (%s,%s)" in sql
        assert conn.commit.call_count >= 1

    def test_empty_library_deletes_nothing(self):
        db, conn, cursor = _recording_db()
        db._cache_tables_ready = True
        db.delete_cache_rows_not_in(set())
        cursor.execute.assert_not_called()


def _settings_db():
    db, conn, cursor = _recording_db()
    db._settings_tables_ready = True
    return db, conn, cursor


def _events(conn, cursor):
    """SQL statements and commits/rollbacks in the order they happened."""
    order = []
    cursor.execute.side_effect = lambda sql, *a, **k: order.append(" ".join(str(sql).split()))
    conn.commit.side_effect = lambda: order.append("COMMIT")
    conn.rollback.side_effect = lambda: order.append("ROLLBACK")
    return order


class TestSettingsTables:
    """Shared settings rows with an ordered revision (sync step 4)."""

    def test_creates_settings_tables_and_meta_rows(self):
        db, conn, cursor = _recording_db()
        db._create_settings_tables()
        sql = " ".join(_sql(cursor))
        assert "CREATE TABLE IF NOT EXISTS etv_shared_settings" in sql
        assert "CREATE TABLE IF NOT EXISTS etv_sync_boxes" in sql
        assert "INSERT IGNORE INTO etv_sync_metadata" in sql
        # Above the rows that are there: an older backup put back over this
        # database can take the counter away and leave the rows.
        assert ("SELECT 'settings_rev', COALESCE(MAX(rev), 0) FROM etv_shared_settings"
                in re.sub(r"\s+", " ", sql))
        assert "'epoch'" in sql
        assert db._settings_tables_ready is True

    def test_settings_table_failure_leaves_tracking_alone(self, caplog):
        db, conn, cursor = _recording_db()

        def execute(sql, *_a, **_k):
            if "shared_settings" in sql:
                raise _DbError(1142, "denied")
        cursor.execute.side_effect = execute
        with patch("resources.lib.data.shared_db.log") as log:
            db._create_settings_tables()
        assert db._settings_tables_ready is False
        assert log.warning.call_args.kwargs["event"] == "shareddb.settings_tables_error"

    def test_ensure_settings_tables_retries_a_failed_creation_quietly(self):
        db, conn, cursor = _recording_db()
        db._schema_initialized = True
        fail = [True]

        def execute(sql, *_a, **_k):
            if fail[0] and "shared_settings" in sql:
                raise _DbError(1205, "lock wait timeout")
        cursor.execute.side_effect = execute
        with patch("resources.lib.data.shared_db.log") as log:
            db._create_settings_tables()
            assert db.ensure_settings_tables() is False
            assert log.warning.call_count == 1  # the retry is not logged as a warning
            fail[0] = False
            assert db.ensure_settings_tables() is True
        assert db._settings_tables_ready is True

    def test_ensure_settings_tables_before_connect_does_nothing(self):
        db, conn, cursor = _recording_db()
        db._schema_initialized = False
        assert db.ensure_settings_tables() is False
        cursor.execute.assert_not_called()

    def test_write_setting_bumps_rev_then_writes_row_in_one_transaction(self):
        db, conn, cursor = _settings_db()
        order = _events(conn, cursor)
        cursor.fetchone.return_value = (7,)
        cursor.rowcount = 1
        rev = db.write_setting("script.easytv", "random_order_shows", "{}", "box-a")
        assert rev == 8
        body = order[order.index("COMMIT") + 1:]  # after the write connection's opening commit
        assert "settings_rev" in body[0] and "FOR UPDATE" in body[0]
        assert body[1].startswith("UPDATE etv_sync_metadata")
        assert body[2].startswith("INSERT INTO etv_shared_settings")
        assert "ON DUPLICATE KEY UPDATE" in body[2]
        assert body[3:] == ["COMMIT"]

    def test_conditional_write_that_lost_returns_none(self):
        db, conn, cursor = _settings_db()
        order = _events(conn, cursor)
        cursor.fetchone.return_value = (9,)
        cursor.rowcount = 0
        rev = db.write_setting("script.easytv", "random_order_shows", "{}", "box-a",
                               if_rev_at_most=5)
        assert rev is None
        upsert = [s for s in order if s.startswith("INSERT INTO etv_shared_settings")][0]
        assert "IF(rev <= %s" in upsert
        assert order[-1] == "ROLLBACK"

    def test_seed_setting_returns_the_stored_row(self):
        db, conn, cursor = _settings_db()
        order = _events(conn, cursor)
        cursor.fetchone.side_effect = [(3,), ("stored", 2)]
        cursor.rowcount = 0
        value, rev = db.seed_setting("script.easytv", "include_positioned_specials",
                                     "true", "box-a")
        assert (value, rev) == ("stored", 2)
        assert any(s.startswith("INSERT IGNORE INTO etv_shared_settings") for s in order)
        assert order[-1].startswith("SELECT value, rev FROM etv_shared_settings")

    def test_clear_all_data_new_epoch_keeps_settings_rev(self):
        db, conn, cursor = _settings_db()
        db.clear_all_data()
        sql = _sql(cursor)
        assert "DELETE FROM etv_shared_settings" in sql
        assert "DELETE FROM etv_sync_boxes" in sql
        assert any("'epoch'" in s for s in sql)
        assert not any("settings_rev" in s for s in sql)

    def test_reads_commit_first(self):
        for call in (lambda db: db.get_settings_meta(),
                     lambda db: db.get_setting_rows("script.easytv", ["a"], 0),
                     lambda db: db.get_box_fingerprint("box-a")):
            db, conn, cursor = _settings_db()
            order = _events(conn, cursor)
            cursor.fetchall.return_value = []
            cursor.fetchone.return_value = None
            call(db)
            assert order[0] == "COMMIT" and order[1].startswith("SELECT")

    def test_end_read_ends_the_transaction(self):
        # A window that keeps its connection while a dialog is open would
        # otherwise keep its read view open on the shared server.
        db, conn, cursor = _settings_db()
        db._conn = conn
        conn.commit.reset_mock()
        db.end_read()
        conn.commit.assert_called_once()
        db._conn = None
        db.end_read()

    def test_get_setting_rows_filters_by_rev(self):
        db, conn, cursor = _settings_db()
        cursor.fetchall.return_value = [("random_order_shows", "{}", 12)]
        rows = db.get_setting_rows("script.easytv",
                                   ["random_order_shows", "include_positioned_specials"], 10)
        assert rows == {"random_order_shows": ("{}", 12)}
        sql, params = cursor.execute.call_args.args
        assert "rev > %s" in sql and params[-1] == 10

    def test_get_settings_meta(self):
        db, conn, cursor = _settings_db()
        cursor.fetchall.return_value = [("settings_rev", 14, None), ("epoch", 0, "abc")]
        assert db.get_settings_meta() == (14, "abc")

    def test_creates_box_groups_table(self):
        db, conn, cursor = _recording_db()
        db._create_settings_tables()
        assert "CREATE TABLE IF NOT EXISTS etv_sync_box_groups" in " ".join(_sql(cursor))

    def test_clear_all_data_empties_box_groups(self):
        db, conn, cursor = _settings_db()
        db.clear_all_data()
        assert "DELETE FROM etv_sync_box_groups" in _sql(cursor)

    def test_box_groups_replace_this_boxs_rows(self):
        db, conn, cursor = _settings_db()
        order = _events(conn, cursor)
        db.set_box_groups("box-a", ["tracking", "look"])
        body = order[order.index("COMMIT") + 1:]
        assert body[0].startswith("DELETE FROM etv_sync_box_groups WHERE box_id = %s")
        assert all(s.startswith("INSERT INTO etv_sync_box_groups") for s in body[1:-1])
        assert body[-1] == "COMMIT"
        inserted = [c.args[1] for c in cursor.execute.call_args_list if "INSERT" in c.args[0]]
        assert inserted == [("box-a", "tracking"), ("box-a", "look")]

    def test_box_groups_failure_rolls_back(self):
        db, conn, cursor = _settings_db()
        cursor.execute.side_effect = _DbError(1205, "lock wait timeout")
        with pytest.raises(_DbError):
            db.set_box_groups("box-a", ["look"])
        conn.rollback.assert_called()

    def _devices(self, rows, clone_rows=()):
        db, conn, cursor = _settings_db()
        cursor.fetchall.side_effect = [rows, list(clone_rows)]
        return db.get_devices(), cursor

    def test_devices_carry_names_and_groups(self):
        devices, _ = self._devices([
            ("a", "Living room|AA:BB", "look"), ("a", "Living room|AA:BB", "tracking"),
            ("b", "Bedroom|", None)])
        assert [d[:3] for d in devices] == [("a", "Living room", frozenset({"look", "tracking"})),
                                            ("b", "Bedroom", frozenset())]

    def test_device_names_are_cleaned(self):
        names = [d.name for d in self._devices([
            ("a", "A|B\x00\nC|AA:BB", None), ("b", "x" * 255, None), ("c", None, None),
            ("d", " |AA", None), ("e", "bad\ud800name|", None)])[0]]
        assert names == ["A|BC", "x" * 64, "Kodi", "Kodi (2)", "badname"]

    def test_duplicate_device_names_are_numbered(self):
        names = [d.name for d in self._devices([
            ("a", "Kodi|1", None), ("b", "Den|2", None), ("c", "Kodi|3", None),
            ("d", "Kodi|4", None)])[0]]
        assert names == ["Kodi", "Den", "Kodi (2)", "Kodi (3)"]

    def test_unknown_groups_are_ignored(self):
        devices, _ = self._devices([("a", "Den|1", "look"), ("a", "Den|1", "x'; DROP")])
        assert devices[0].groups == frozenset({"look"})

    def test_devices_unseen_for_30_days_are_not_listed(self):
        _, cursor = self._devices([])
        sql, params = cursor.execute.call_args_list[0].args
        assert "last_seen >" in sql and "INTERVAL %s DAY" in sql and params == (30,)

    def test_creates_box_clones_table(self):
        db, conn, cursor = _recording_db()
        db._create_settings_tables()
        sql = " ".join(_sql(cursor))
        assert "CREATE TABLE IF NOT EXISTS etv_sync_box_clones" in sql
        assert "addon_id VARCHAR(100)" in " ".join(sql.split())

    def test_clear_all_data_empties_box_clones(self):
        db, conn, cursor = _settings_db()
        db.clear_all_data()
        assert "DELETE FROM etv_sync_box_clones" in _sql(cursor)

    def test_box_clones_replace_this_boxs_rows(self):
        db, conn, cursor = _settings_db()
        order = _events(conn, cursor)
        db.set_box_clones("box-a", {"script.easytv.kids": "Kids", "script.easytv.den": "Den"})
        body = order[order.index("COMMIT") + 1:]
        assert body[0].startswith("DELETE FROM etv_sync_box_clones WHERE box_id = %s")
        assert all(s.startswith("INSERT INTO etv_sync_box_clones") for s in body[1:-1])
        assert body[-1] == "COMMIT"
        inserted = [c.args[1] for c in cursor.execute.call_args_list if "INSERT" in c.args[0]]
        assert inserted == [("box-a", "script.easytv.den", "Den"),
                            ("box-a", "script.easytv.kids", "Kids")]

    def test_box_clones_failure_rolls_back(self):
        db, conn, cursor = _settings_db()
        cursor.execute.side_effect = _DbError(1205, "lock wait timeout")
        with pytest.raises(_DbError):
            db.set_box_clones("box-a", {"script.easytv.kids": "Kids"})
        conn.rollback.assert_called()

    def test_devices_list_their_clones(self):
        devices, cursor = self._devices(
            [("a", "Den|1", "look"), ("b", "Bedroom|2", None)],
            [("a", "script.easytv.kids", "Kids"), ("b", "script.easytv.kids", "Kids"),
             ("b", "script.easytv.news", "News")])
        assert devices[0].clones == {"script.easytv.kids": "Kids"}
        assert devices[1].clones == {"script.easytv.kids": "Kids", "script.easytv.news": "News"}
        assert "sync_box_clones" in cursor.execute.call_args_list[1].args[0]

    def test_device_clones_are_cleaned(self):
        devices, _ = self._devices(
            [("a", "Den|1", None)],
            [("a", "script.easytv/../x", "Bad"), ("a", "script.easytv.A", "Bad"),
             ("a", "script.easytv." + "a" * 200, "Bad"), ("a", "script.easytv.ok", "[B]Ok\x07"),
             ("a", "script.easytv.blank", None), ("z", "script.easytv.gone", "Gone")])
        assert devices[0].clones == {"script.easytv.ok": "BOk",
                                     "script.easytv.blank": "script.easytv.blank"}

    def test_device_without_clones_is_still_listed(self):
        devices, _ = self._devices([("a", "Den|1", None)])
        assert devices[0].clones == {}
        assert devices[0].groups == frozenset()

    def test_device_names_lose_label_codes(self):
        names = [d.name for d in self._devices([("a", "[COLOR red]Den[/COLOR]|1", None)])[0]]
        assert names == ["COLOR redDen/COLOR"]

    def test_touch_box_upserts(self):
        db, conn, cursor = _settings_db()
        db.touch_box("box-a", "fp")
        sql = _sql(cursor)
        assert sql[0].startswith("INSERT INTO etv_sync_boxes")
        assert "ON DUPLICATE KEY UPDATE" in sql[0]
