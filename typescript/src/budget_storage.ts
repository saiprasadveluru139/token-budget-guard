/**
 * Storage backends for budget usage.
 *
 * A backend persists, per scope, the settled token total, the
 * outstanding reservations, and when the current budget period started.
 * Three backends ship in the TypeScript package: an in-memory backend
 * for tests and single-process use, a file backend for a durable
 * single-host deployment, and a key-value client backend that keeps
 * usage in a shared store such as Redis through any client with a
 * synchronous get/set shape. All backends implement the same small
 * interface, so an application can also supply its own backend without
 * changing the guard. (The Python package additionally ships SQLite and
 * Postgres backends.)
 */

import { readFileSync, renameSync, writeFileSync } from "node:fs";

import { BudgetUsageSnapshot } from "./budget_policy";

export interface BudgetStorageBackend {
  loadUsageSnapshot(storageKey: string): BudgetUsageSnapshot | null;
  saveUsageSnapshot(
    storageKey: string,
    usageSnapshot: BudgetUsageSnapshot,
  ): void;
}

interface SerializedBudgetUsageSnapshot {
  settled_token_count: number;
  reserved_token_count: number;
  period_started_at_timestamp: number;
  reservation_records_by_identifier: Record<
    string,
    { reserved_token_count: number; model_name: string }
  >;
}

/**
 * Serialize a snapshot to the same JSON field names the Python package
 * writes, so a snapshot document means the same thing in both languages.
 */
export function snapshotToSerializedText(
  usageSnapshot: BudgetUsageSnapshot,
): string {
  const serialized: SerializedBudgetUsageSnapshot = {
    settled_token_count: usageSnapshot.settledTokenCount,
    reserved_token_count: usageSnapshot.reservedTokenCount,
    period_started_at_timestamp: usageSnapshot.periodStartedAtTimestamp,
    reservation_records_by_identifier: Object.fromEntries(
      Object.entries(usageSnapshot.reservationRecordsByIdentifier).map(
        ([reservationIdentifier, reservationRecord]) => [
          reservationIdentifier,
          {
            reserved_token_count: reservationRecord.reservedTokenCount,
            model_name: reservationRecord.modelName,
          },
        ],
      ),
    ),
  };
  return JSON.stringify(serialized);
}

export function snapshotFromSerializedText(
  serializedText: string,
): BudgetUsageSnapshot {
  const parsed = JSON.parse(
    serializedText,
  ) as SerializedBudgetUsageSnapshot;
  const usageSnapshot = new BudgetUsageSnapshot();
  usageSnapshot.settledTokenCount = Number(parsed.settled_token_count);
  usageSnapshot.reservedTokenCount = Number(parsed.reserved_token_count);
  usageSnapshot.periodStartedAtTimestamp = Number(
    parsed.period_started_at_timestamp,
  );
  usageSnapshot.reservationRecordsByIdentifier = Object.fromEntries(
    Object.entries(parsed.reservation_records_by_identifier ?? {}).map(
      ([reservationIdentifier, reservationRecord]) => [
        reservationIdentifier,
        {
          reservedTokenCount: Number(
            reservationRecord.reserved_token_count,
          ),
          modelName: String(reservationRecord.model_name),
        },
      ],
    ),
  );
  return usageSnapshot;
}

/** Keeps usage in process memory. Lost when the process exits. */
export class InMemoryBudgetStorage implements BudgetStorageBackend {
  private readonly serializedSnapshotsByStorageKey = new Map<
    string,
    string
  >();

  loadUsageSnapshot(storageKey: string): BudgetUsageSnapshot | null {
    const serializedText =
      this.serializedSnapshotsByStorageKey.get(storageKey);
    if (serializedText === undefined) {
      return null;
    }
    return snapshotFromSerializedText(serializedText);
  }

  saveUsageSnapshot(
    storageKey: string,
    usageSnapshot: BudgetUsageSnapshot,
  ): void {
    this.serializedSnapshotsByStorageKey.set(
      storageKey,
      snapshotToSerializedText(usageSnapshot),
    );
  }
}

/**
 * Keeps usage in one JSON file, durable across restarts.
 *
 * The whole snapshot map is rewritten on each save (to a temporary file
 * renamed over the target, so a crash mid-write cannot leave a torn
 * file). That is the right shape for a single host with modest write
 * rates; a high-write deployment should use the key-value client
 * backend or the Python package's Postgres backend instead.
 */
export class FileBudgetStorage implements BudgetStorageBackend {
  constructor(private readonly databaseFilePath: string) {}

  loadUsageSnapshot(storageKey: string): BudgetUsageSnapshot | null {
    const serializedText = this.readSnapshotMap().get(storageKey);
    if (serializedText === undefined) {
      return null;
    }
    return snapshotFromSerializedText(serializedText);
  }

  saveUsageSnapshot(
    storageKey: string,
    usageSnapshot: BudgetUsageSnapshot,
  ): void {
    const snapshotMap = this.readSnapshotMap();
    snapshotMap.set(storageKey, snapshotToSerializedText(usageSnapshot));
    const temporaryFilePath = `${this.databaseFilePath}.tmp`;
    writeFileSync(
      temporaryFilePath,
      JSON.stringify(Object.fromEntries(snapshotMap)),
      "utf-8",
    );
    renameSync(temporaryFilePath, this.databaseFilePath);
  }

  private readSnapshotMap(): Map<string, string> {
    let fileText: string;
    try {
      fileText = readFileSync(this.databaseFilePath, "utf-8");
    } catch {
      return new Map();
    }
    if (!fileText.trim()) {
      return new Map();
    }
    return new Map(Object.entries(JSON.parse(fileText) as Record<string, string>));
  }
}

/** The synchronous get/set shape a key-value client must provide. */
export interface KeyValueClient {
  get(key: string): string | Buffer | null;
  set(key: string, value: string): unknown;
}

/**
 * Keeps usage in a shared key-value store (for example Redis), shared
 * across every process using that store.
 *
 * Pass any client with a synchronous `get(key)` returning a string,
 * Buffer, or null, and `set(key, value)` — the shape a synchronous
 * Redis-style client provides. This package imports no store driver
 * itself; the application brings its own configured client, with its
 * own host, credentials, and TLS. (Applications using the asynchronous
 * `redis` npm client can use the Python package's Redis backend, or
 * supply their own BudgetStorageBackend.)
 *
 * Snapshots are stored as one key per budget scope under a configurable
 * prefix. Note the guard updates a scope by loading its snapshot,
 * changing it, and saving it back: that sequence is serialised inside
 * one process, but it is not a distributed lock across processes — the
 * same honest limit as the Python package's shared backends.
 */
export class KeyValueBudgetStorage implements BudgetStorageBackend {
  constructor(
    private readonly keyValueClient: KeyValueClient,
    private readonly keyPrefix = "token-budget-guard:",
  ) {}

  loadUsageSnapshot(storageKey: string): BudgetUsageSnapshot | null {
    const storedValue = this.keyValueClient.get(
      this.fullKey(storageKey),
    );
    if (storedValue === null || storedValue === undefined) {
      return null;
    }
    return snapshotFromSerializedText(storedValue.toString());
  }

  saveUsageSnapshot(
    storageKey: string,
    usageSnapshot: BudgetUsageSnapshot,
  ): void {
    this.keyValueClient.set(
      this.fullKey(storageKey),
      snapshotToSerializedText(usageSnapshot),
    );
  }

  private fullKey(storageKey: string): string {
    return `${this.keyPrefix}${storageKey}`;
  }
}
