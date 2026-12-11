"""Storage backends for budget usage.

A backend persists, per scope, the settled token total, the outstanding
reservations, and when the current budget period started. Two backends ship
in this version: an in-memory backend for tests and single-process use, and
a SQLite backend for a durable single-host deployment. Both implement the
same small protocol, so an application can supply its own backend (for
example backed by Postgres or Redis) without changing the guard.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from typing import Protocol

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
