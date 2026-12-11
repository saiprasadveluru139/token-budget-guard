"""Storage backends for budget usage.

A backend persists, per scope, the settled token total, the outstanding
reservations, and when the current budget period started. Four backends
ship in this version: an in-memory backend for tests and single-process
use, a SQLite backend for a durable single-host deployment, a Postgres
backend for a shared durable deployment, and a Redis backend for a shared
low-latency deployment. The Postgres and Redis backends accept the
client or connection the application already has, so this package adds
no database driver dependency of its own. All backends implement the
same small protocol, so an application can also supply its own backend
without changing the guard.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from typing import Callable, Protocol

from .budget_policy import BudgetUsageSnapshot


class BudgetStorageBackend(Protocol):
    def load_usage_snapshot(self, storage_key: str) -> BudgetUsageSnapshot | None: ...

    def save_usage_snapshot(self, storage_key: str, usage_snapshot: BudgetUsageSnapshot) -> None: ...


def _snapshot_to_serialized_text(usage_snapshot: BudgetUsageSnapshot) -> str:
    return json.dumps(
        {
            "settled_token_count": usage_snapshot.settled_token_count,
            "reserved_token_count": usage_snapshot.reserved_token_count,
            "period_started_at_timestamp": usage_snapshot.period_started_at_timestamp,
            "reservation_records_by_identifier": usage_snapshot.reservation_records_by_identifier,
        }
    )


def _snapshot_from_serialized_text(serialized_text: str) -> BudgetUsageSnapshot:
    parsed = json.loads(serialized_text)
    return BudgetUsageSnapshot(
        settled_token_count=int(parsed["settled_token_count"]),
        reserved_token_count=int(parsed["reserved_token_count"]),
        period_started_at_timestamp=float(parsed["period_started_at_timestamp"]),
        reservation_records_by_identifier=dict(parsed["reservation_records_by_identifier"]),
    )


class InMemoryBudgetStorage:
    """Keeps usage in process memory. Lost when the process exits."""

    def __init__(self) -> None:
        self._serialized_snapshots_by_storage_key: dict[str, str] = {}
        self.storage_lock = threading.Lock()

    def load_usage_snapshot(self, storage_key: str) -> BudgetUsageSnapshot | None:
        serialized_text = self._serialized_snapshots_by_storage_key.get(storage_key)
        if serialized_text is None:
            return None
        return _snapshot_from_serialized_text(serialized_text)

    def save_usage_snapshot(self, storage_key: str, usage_snapshot: BudgetUsageSnapshot) -> None:
        self._serialized_snapshots_by_storage_key[storage_key] = _snapshot_to_serialized_text(usage_snapshot)


class SqliteBudgetStorage:
    """Keeps usage in a SQLite database file, durable across restarts."""

    def __init__(self, database_file_path: str) -> None:
        self._database_file_path = database_file_path
        self.storage_lock = threading.Lock()
        with self._open_connection() as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS budget_usage_snapshots ("
                "storage_key TEXT PRIMARY KEY, serialized_snapshot TEXT NOT NULL)"
            )

    def _open_connection(self) -> sqlite3.Connection:
        return sqlite3.connect(self._database_file_path)

    def load_usage_snapshot(self, storage_key: str) -> BudgetUsageSnapshot | None:
        with self._open_connection() as connection:
            row = connection.execute(
                "SELECT serialized_snapshot FROM budget_usage_snapshots WHERE storage_key = ?",
                (storage_key,),
            ).fetchone()
        if row is None:
            return None
        return _snapshot_from_serialized_text(row[0])

    def save_usage_snapshot(self, storage_key: str, usage_snapshot: BudgetUsageSnapshot) -> None:
        with self._open_connection() as connection:
            connection.execute(
                "INSERT INTO budget_usage_snapshots (storage_key, serialized_snapshot) VALUES (?, ?) "
                "ON CONFLICT(storage_key) DO UPDATE SET serialized_snapshot = excluded.serialized_snapshot",
                (storage_key, _snapshot_to_serialized_text(usage_snapshot)),
            )


class RedisBudgetStorage:
    """Keeps usage in Redis, shared across every process using that Redis.

    Pass any client with the ``redis.Redis`` interface this class uses —
    ``get(key)`` returning ``bytes``, ``str`` or ``None``, and
    ``set(key, value)`` — for example a real ``redis.Redis`` instance.
    This package does not import ``redis`` itself; the application brings
    its own configured client, with its own host, credentials, and TLS.

    Snapshots are stored as one key per budget scope under a configurable
    prefix. Note the guard updates a scope by loading its snapshot,
    changing it, and saving it back: the per-instance ``storage_lock``
    serialises that sequence inside one process, but it is not a
    distributed lock across processes. For a scope shared by many
    processes at high write contention, expect the same last-writer-wins
    behaviour as any load-modify-save store; the backend is intended for
    the common case where reservations for one scope are not hammered
    from many processes at the exact same instant.
    """

    def __init__(self, redis_client, key_prefix: str = "token-budget-guard:") -> None:
        self._redis_client = redis_client
        self._key_prefix = key_prefix
        self.storage_lock = threading.Lock()

    def _full_key(self, storage_key: str) -> str:
        return f"{self._key_prefix}{storage_key}"

    def load_usage_snapshot(self, storage_key: str) -> BudgetUsageSnapshot | None:
        stored_value = self._redis_client.get(self._full_key(storage_key))
        if stored_value is None:
            return None
        if isinstance(stored_value, bytes):
            stored_value = stored_value.decode("utf-8")
        return _snapshot_from_serialized_text(str(stored_value))

    def save_usage_snapshot(self, storage_key: str, usage_snapshot: BudgetUsageSnapshot) -> None:
        self._redis_client.set(
            self._full_key(storage_key),
            _snapshot_to_serialized_text(usage_snapshot),
        )


class PostgresBudgetStorage:
    """Keeps usage in a Postgres table, shared and durable.

    Pass a connection factory: a zero-argument callable returning a
    DB-API-style connection with ``cursor()``, ``commit()``, and
    ``close()``, whose cursor supports ``execute(sql, parameters)`` with
    ``%s`` placeholders and ``fetchone()`` — the shape both ``psycopg``
    (version 3) and ``psycopg2`` provide. This package imports no
    Postgres driver itself; the application brings its own connection
    (for example a small pool wrapper) with its own credentials.

    The table is created on first use if it does not exist. The same
    load-modify-save note as :class:`RedisBudgetStorage` applies: the
    lock serialises updates inside one process, not across processes.
    """

    def __init__(
        self,
        connection_factory: Callable[[], object],
        table_name: str = "token_budget_guard_usage_snapshots",
    ) -> None:
        if not table_name.replace("_", "").isalnum():
            raise ValueError("table_name must contain only letters, digits, and underscores.")
        self._connection_factory = connection_factory
        self._table_name = table_name
        self.storage_lock = threading.Lock()
        connection = self._connection_factory()
        try:
            cursor = connection.cursor()
            cursor.execute(
                f"CREATE TABLE IF NOT EXISTS {self._table_name} ("
                "storage_key TEXT PRIMARY KEY, serialized_snapshot TEXT NOT NULL)"
            )
            connection.commit()
        finally:
            connection.close()

    def load_usage_snapshot(self, storage_key: str) -> BudgetUsageSnapshot | None:
        connection = self._connection_factory()
        try:
            cursor = connection.cursor()
            cursor.execute(
                f"SELECT serialized_snapshot FROM {self._table_name} WHERE storage_key = %s",
                (storage_key,),
            )
            row = cursor.fetchone()
        finally:
            connection.close()
        if row is None:
            return None
        return _snapshot_from_serialized_text(str(row[0]))

    def save_usage_snapshot(self, storage_key: str, usage_snapshot: BudgetUsageSnapshot) -> None:
        connection = self._connection_factory()
        try:
            cursor = connection.cursor()
            cursor.execute(
                f"INSERT INTO {self._table_name} (storage_key, serialized_snapshot) VALUES (%s, %s) "
                "ON CONFLICT (storage_key) DO UPDATE SET serialized_snapshot = EXCLUDED.serialized_snapshot",
                (storage_key, _snapshot_to_serialized_text(usage_snapshot)),
            )
            connection.commit()
        finally:
            connection.close()
