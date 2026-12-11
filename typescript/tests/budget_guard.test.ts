import assert from "node:assert/strict";
import { test } from "node:test";

import {
  BudgetExceededError,
  BudgetPolicy,
  BudgetScope,
  ModelNotAllowedError,
  TokenBudgetGuard,
  UnknownReservationError,
  estimateTokenCount,
  estimateTokenCountForMessages,
} from "../src/index";

const scope = new BudgetScope({
  userIdentifier: "user-42",
  featureName: "summarize",
});

test("token counting follows the documented heuristic", () => {
  assert.equal(estimateTokenCount(""), 0);
  assert.equal(estimateTokenCount("abcd"), 1);
  assert.equal(estimateTokenCount("abcde"), 2);
  assert.equal(
    estimateTokenCountForMessages([
      { role: "user", content: "hello world" },
    ]),
    4 + 3 + 1,
  );
});

test("a scope needs at least one identifying part", () => {
  assert.throws(() => new BudgetScope({}), /at least one/);
  assert.equal(
    scope.storageKey,
    "tenant=\nuser=user-42\nfeature=summarize",
  );
});

test("reserve then settle replaces the hold with actual usage", () => {
  const guard = new TokenBudgetGuard(
    new BudgetPolicy({ tokenBudgetForThePeriod: 1000 }),
  );
  const reservation = guard.reserve(scope, "model-a", 100, 400);
  assert.equal(reservation.reservedTokenCount, 500);
  let status = guard.getBudgetStatus(scope);
  assert.equal(status.reservedTokenCount, 500);
  assert.equal(status.remainingTokenCount, 500);
  guard.settle(reservation, 320);
  status = guard.getBudgetStatus(scope);
  assert.equal(status.settledTokenCount, 320);
  assert.equal(status.reservedTokenCount, 0);
  assert.equal(status.remainingTokenCount, 680);
});

test("release frees the whole hold", () => {
  const guard = new TokenBudgetGuard(
    new BudgetPolicy({ tokenBudgetForThePeriod: 1000 }),
  );
  const reservation = guard.reserve(scope, "model-a", 100, 400);
  guard.release(reservation);
  const status = guard.getBudgetStatus(scope);
  assert.equal(status.reservedTokenCount, 0);
  assert.equal(status.remainingTokenCount, 1000);
});

test("a reservation past the hard cap is refused before any call", () => {
  const guard = new TokenBudgetGuard(
    new BudgetPolicy({ tokenBudgetForThePeriod: 300 }),
  );
  assert.throws(
    () => guard.reserve(scope, "model-a", 100, 400),
    (error: unknown) =>
      error instanceof BudgetExceededError &&
      error.requestedTokenCount === 500 &&
      error.remainingTokenCount === 300,
  );
});

test("settling an unknown reservation is an error", () => {
  const guard = new TokenBudgetGuard(
    new BudgetPolicy({ tokenBudgetForThePeriod: 1000 }),
  );
  const reservation = guard.reserve(scope, "model-a", 10, 10);
  guard.release(reservation);
  assert.throws(
    () => guard.settle(reservation, 5),
    UnknownReservationError,
  );
});

test("the allowlist refuses other models before the call", () => {
  const guard = new TokenBudgetGuard(
    new BudgetPolicy({
      tokenBudgetForThePeriod: 1000,
      allowedModelNames: ["model-a"],
    }),
  );
  assert.throws(
    () => guard.reserve(scope, "model-b", 10, 10),
    ModelNotAllowedError,
  );
});

test("the per-call cap limits the reserved output tokens", () => {
  const guard = new TokenBudgetGuard(
    new BudgetPolicy({
      tokenBudgetForThePeriod: 1000,
      maximumOutputTokensPerCall: 100,
    }),
  );
  const reservation = guard.reserve(scope, "model-a", 50, 900);
  assert.equal(reservation.reservedTokenCount, 150);
});

test("past the soft cap the guard downgrades the model", () => {
  const guard = new TokenBudgetGuard(
    new BudgetPolicy({
      tokenBudgetForThePeriod: 1000,
      softCapFraction: 0.8,
      downgradeModelName: "small-model",
    }),
  );
  const reservation = guard.reserve(scope, "big-model", 400, 400);
  guard.settle(reservation, 800);
  assert.equal(guard.chooseModelForCall(scope, "big-model"), "small-model");
});

test("usage resets when the period rolls over", () => {
  let currentTimestamp = 1000;
  const guard = new TokenBudgetGuard(
    new BudgetPolicy({
      tokenBudgetForThePeriod: 1000,
      budgetPeriodInSeconds: 60,
    }),
    { currentTimeFunction: () => currentTimestamp },
  );
  const reservation = guard.reserve(scope, "model-a", 100, 400);
  guard.settle(reservation, 500);
  currentTimestamp += 61;
  const status = guard.getBudgetStatus(scope);
  assert.equal(status.settledTokenCount, 0);
  assert.equal(status.remainingTokenCount, 1000);
});

test("reserveForPromptText uses the counting function", () => {
  const guard = new TokenBudgetGuard(
    new BudgetPolicy({ tokenBudgetForThePeriod: 1000 }),
  );
  const reservation = guard.reserveForPromptText(
    scope,
    "model-a",
    "x".repeat(40),
    100,
  );
  assert.equal(reservation.reservedTokenCount, 110);
});
