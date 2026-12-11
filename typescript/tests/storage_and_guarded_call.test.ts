import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";

import {
  BudgetPolicy,
  BudgetScope,
  FileBudgetStorage,
  KeyValueBudgetStorage,
  TokenBudgetGuard,
  extractReportedTotalTokenCount,
  runGuardedModelCall,
  snapshotFromSerializedText,
  snapshotToSerializedText,
} from "../src/index";
import { BudgetUsageSnapshot } from "../src/budget_policy";

const scope = new BudgetScope({ userIdentifier: "user-7" });
const policy = new BudgetPolicy({ tokenBudgetForThePeriod: 600 });

test("the file backend keeps usage across guard instances", () => {
  const temporaryDirectory = mkdtempSync(join(tmpdir(), "tbg-"));
  const databaseFilePath = join(temporaryDirectory, "budget.json");
  try {
    const firstGuard = new TokenBudgetGuard(policy, {
      storageBackend: new FileBudgetStorage(databaseFilePath),
    });
    const reservation = firstGuard.reserve(scope, "model-a", 100, 150);
    firstGuard.settle(reservation, 250);
    const secondGuard = new TokenBudgetGuard(policy, {
      storageBackend: new FileBudgetStorage(databaseFilePath),
    });
    assert.equal(secondGuard.getBudgetStatus(scope).settledTokenCount, 250);
  } finally {
    rmSync(temporaryDirectory, { recursive: true, force: true });
  }
});

test("two guards sharing one key-value store see each other's usage", () => {
  const storedValues = new Map<string, string>();
  const sharedClient = {
    get: (key: string) => storedValues.get(key) ?? null,
    set: (key: string, value: string) => {
      storedValues.set(key, value);
    },
  };
  const firstGuard = new TokenBudgetGuard(policy, {
    storageBackend: new KeyValueBudgetStorage(sharedClient),
  });
  const secondGuard = new TokenBudgetGuard(policy, {
    storageBackend: new KeyValueBudgetStorage(sharedClient),
  });
  for (const guard of [firstGuard, secondGuard]) {
    const reservation = guard.reserve(scope, "model-a", 100, 150);
    guard.settle(reservation, 250);
  }
  assert.equal(firstGuard.getBudgetStatus(scope).settledTokenCount, 500);
  assert.equal(firstGuard.getBudgetStatus(scope).remainingTokenCount, 100);
});

test("snapshot serialization uses the Python package's field names", () => {
  const usageSnapshot = new BudgetUsageSnapshot();
  usageSnapshot.settledTokenCount = 12;
  usageSnapshot.reservedTokenCount = 3;
  usageSnapshot.periodStartedAtTimestamp = 99.5;
  usageSnapshot.reservationRecordsByIdentifier["abc"] = {
    reservedTokenCount: 3,
    modelName: "model-a",
  };
  const serializedText = snapshotToSerializedText(usageSnapshot);
  const parsed = JSON.parse(serializedText) as Record<string, unknown>;
  assert.equal(parsed.settled_token_count, 12);
  assert.deepEqual(parsed.reservation_records_by_identifier, {
    abc: { reserved_token_count: 3, model_name: "model-a" },
  });
  const restored = snapshotFromSerializedText(serializedText);
  assert.equal(restored.totalCommittedTokenCount, 15);
  assert.equal(
    restored.reservationRecordsByIdentifier["abc"].modelName,
    "model-a",
  );
});

test("extractReportedTotalTokenCount reads the JSON usage shape", () => {
  assert.equal(
    extractReportedTotalTokenCount({ usage: { total_tokens: 42 } }),
    42,
  );
  assert.equal(extractReportedTotalTokenCount({ text: "hi" }), null);
  assert.equal(extractReportedTotalTokenCount("plain string"), null);
});

test("runGuardedModelCall settles with the reported usage", async () => {
  const guard = new TokenBudgetGuard(
    new BudgetPolicy({ tokenBudgetForThePeriod: 1000 }),
  );
  const result = await runGuardedModelCall({
    budgetGuard: guard,
    scope,
    requestedModelName: "model-a",
    promptText: "hello",
    maximumOutputTokens: 100,
    modelCallFunction: async () => ({
      answer: "world",
      usage: { total_tokens: 37 },
    }),
  });
  assert.equal(result.settledTokenCount, 37);
  assert.equal(result.usageWasReportedByTheProvider, true);
  assert.equal(guard.getBudgetStatus(scope).settledTokenCount, 37);
});

test("runGuardedModelCall settles at the reserved amount when usage is unreported", async () => {
  const guard = new TokenBudgetGuard(
    new BudgetPolicy({ tokenBudgetForThePeriod: 1000 }),
  );
  const result = await runGuardedModelCall({
    budgetGuard: guard,
    scope,
    requestedModelName: "model-a",
    promptText: "abcd",
    maximumOutputTokens: 100,
    modelCallFunction: async () => "no usage here",
  });
  assert.equal(result.settledTokenCount, 101);
  assert.equal(result.usageWasReportedByTheProvider, false);
});

test("runGuardedModelCall releases the reservation when the call fails", async () => {
  const guard = new TokenBudgetGuard(
    new BudgetPolicy({ tokenBudgetForThePeriod: 1000 }),
  );
  await assert.rejects(
    runGuardedModelCall({
      budgetGuard: guard,
      scope,
      requestedModelName: "model-a",
      promptText: "hello",
      maximumOutputTokens: 100,
      modelCallFunction: async () => {
        throw new Error("provider is down");
      },
    }),
    /provider is down/,
  );
  const status = guard.getBudgetStatus(scope);
  assert.equal(status.reservedTokenCount, 0);
  assert.equal(status.settledTokenCount, 0);
});
