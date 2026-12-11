/**
 * The guard itself: reserve before the call, settle after it.
 *
 * The pattern is the one a payment hold uses:
 *
 * 1. `reserve` — before calling the model, reserve the estimated cost
 *    of the call (prompt estimate + the output tokens you are about to
 *    allow). If the reservation would pass the hard budget cap, it is
 *    refused and no model call should be made.
 * 2. `settle` — after the call, settle the reservation with the actual
 *    token usage the provider reported. The difference is released.
 * 3. `release` — if the call never happened or failed before usage was
 *    reported, release the reservation in full.
 *
 * Reserving first is what makes the budget hold under concurrency: ten
 * simultaneous calls each see the other nine's reservations, so they
 * cannot all slip under the cap at once. (JavaScript's single thread
 * makes each load-modify-save sequence atomic within one process as
 * long as no await happens inside it — this class never awaits.)
 */

import { randomUUID } from "node:crypto";

import {
  BudgetPolicy,
  BudgetScope,
  BudgetUsageSnapshot,
} from "./budget_policy";
import {
  BudgetStorageBackend,
  InMemoryBudgetStorage,
} from "./budget_storage";
import {
  TokenCountingFunction,
  estimateTokenCount,
} from "./token_counting";

/** A reservation would push the scope past its hard budget cap. */
export class BudgetExceededError extends Error {
  constructor(
    readonly scope: BudgetScope,
    readonly requestedTokenCount: number,
    readonly remainingTokenCount: number,
  ) {
    super(
      `Token budget exceeded: this call needs ${requestedTokenCount} tokens but only ` +
        `${remainingTokenCount} remain in the current period.`,
    );
    this.name = "BudgetExceededError";
  }
}

/** The requested model is not on the policy's allowlist. */
export class ModelNotAllowedError extends Error {
  constructor(
    readonly modelName: string,
    readonly allowedModelNames: readonly string[],
  ) {
    super(
      `Model '${modelName}' is not allowed by this budget policy. ` +
        `Allowed models: ${allowedModelNames.join(", ")}.`,
    );
    this.name = "ModelNotAllowedError";
  }
}

/** A settle or release named a reservation that does not exist. */
export class UnknownReservationError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "UnknownReservationError";
  }
}

export interface BudgetReservation {
  reservationIdentifier: string;
  scope: BudgetScope;
  reservedTokenCount: number;
  modelName: string;
}

export interface BudgetStatus {
  scope: BudgetScope;
  settledTokenCount: number;
  reservedTokenCount: number;
  tokenBudgetForThePeriod: number;
  remainingTokenCount: number;
  softCapReached: boolean;
}

export interface TokenBudgetGuardOptions {
  storageBackend?: BudgetStorageBackend;
  tokenCountingFunction?: TokenCountingFunction;
  currentTimeFunction?: () => number;
}

/** Enforces one BudgetPolicy over a storage backend. */
export class TokenBudgetGuard {
  private readonly budgetPolicy: BudgetPolicy;
  private readonly storageBackend: BudgetStorageBackend;
  private readonly tokenCountingFunction: TokenCountingFunction;
  private readonly currentTimeFunction: () => number;

  constructor(budgetPolicy: BudgetPolicy, options: TokenBudgetGuardOptions = {}) {
    this.budgetPolicy = budgetPolicy;
    this.storageBackend = options.storageBackend ?? new InMemoryBudgetStorage();
    this.tokenCountingFunction =
      options.tokenCountingFunction ?? estimateTokenCount;
    this.currentTimeFunction =
      options.currentTimeFunction ?? (() => Date.now() / 1000);
  }

  // -- model selection ---------------------------------------------------

  checkModelIsAllowed(modelName: string): void {
    if (!this.budgetPolicy.isModelAllowed(modelName)) {
      throw new ModelNotAllowedError(
        modelName,
        this.budgetPolicy.allowedModelNames,
      );
    }
  }

  /** Apply the server-set per-call output cap to a caller's request. */
  effectiveMaximumOutputTokens(
    requestedMaximumOutputTokens: number | null,
  ): number | null {
    const policyCap = this.budgetPolicy.maximumOutputTokensPerCall;
    if (policyCap === null) {
      return requestedMaximumOutputTokens;
    }
    if (requestedMaximumOutputTokens === null) {
      return policyCap;
    }
    return Math.min(requestedMaximumOutputTokens, policyCap);
  }

  /**
   * Return the model a call should use, downgrading past the soft cap.
   *
   * Throws ModelNotAllowedError for a model outside the allowlist
   * (including a configured downgrade model that is not on it), and
   * BudgetExceededError once the hard cap is reached.
   */
  chooseModelForCall(scope: BudgetScope, requestedModelName: string): string {
    this.checkModelIsAllowed(requestedModelName);
    const usageSnapshot = this.loadCurrentUsageSnapshot(scope);
    const status = this.statusFromSnapshot(scope, usageSnapshot);
    if (status.remainingTokenCount <= 0) {
      throw new BudgetExceededError(scope, 1, 0);
    }
    const downgradeModelName = this.budgetPolicy.downgradeModelName;
    if (
      status.softCapReached &&
      downgradeModelName &&
      downgradeModelName !== requestedModelName
    ) {
      this.checkModelIsAllowed(downgradeModelName);
      return downgradeModelName;
    }
    return requestedModelName;
  }

  // -- reserve / settle / release ----------------------------------------

  reserve(
    scope: BudgetScope,
    modelName: string,
    estimatedPromptTokenCount: number,
    maximumOutputTokens: number,
  ): BudgetReservation {
    if (estimatedPromptTokenCount < 0) {
      throw new Error("estimatedPromptTokenCount must not be negative.");
    }
    const effectiveMaximumOutputTokens =
      this.effectiveMaximumOutputTokens(maximumOutputTokens);
    if (
      effectiveMaximumOutputTokens === null ||
      effectiveMaximumOutputTokens <= 0
    ) {
      throw new Error(
        "A reservation needs a positive maximum output token count.",
      );
    }
    this.checkModelIsAllowed(modelName);
    const totalReservedTokenCount =
      estimatedPromptTokenCount + effectiveMaximumOutputTokens;
    const usageSnapshot = this.loadCurrentUsageSnapshot(scope);
    const remainingTokenCount =
      this.budgetPolicy.tokenBudgetForThePeriod -
      usageSnapshot.totalCommittedTokenCount;
    if (totalReservedTokenCount > remainingTokenCount) {
      throw new BudgetExceededError(
        scope,
        totalReservedTokenCount,
        Math.max(remainingTokenCount, 0),
      );
    }
    const reservationIdentifier = randomUUID().replaceAll("-", "");
    usageSnapshot.reservationRecordsByIdentifier[reservationIdentifier] = {
      reservedTokenCount: totalReservedTokenCount,
      modelName,
    };
    usageSnapshot.reservedTokenCount += totalReservedTokenCount;
    this.storageBackend.saveUsageSnapshot(scope.storageKey, usageSnapshot);
    return {
      reservationIdentifier,
      scope,
      reservedTokenCount: totalReservedTokenCount,
      modelName,
    };
  }

  /** Reserve using the configured token counting function on raw text. */
  reserveForPromptText(
    scope: BudgetScope,
    modelName: string,
    promptText: string,
    maximumOutputTokens: number,
  ): BudgetReservation {
    return this.reserve(
      scope,
      modelName,
      this.tokenCountingFunction(promptText),
      maximumOutputTokens,
    );
  }

  /** Settle a reservation with the provider's reported actual usage. */
  settle(reservation: BudgetReservation, actualTotalTokenCount: number): void {
    if (actualTotalTokenCount < 0) {
      throw new Error("actualTotalTokenCount must not be negative.");
    }
    const usageSnapshot = this.loadCurrentUsageSnapshot(reservation.scope);
    const reservationRecord = this.takeReservationRecord(
      usageSnapshot,
      reservation,
    );
    usageSnapshot.reservedTokenCount -= reservationRecord.reservedTokenCount;
    usageSnapshot.settledTokenCount += actualTotalTokenCount;
    this.storageBackend.saveUsageSnapshot(
      reservation.scope.storageKey,
      usageSnapshot,
    );
  }

  /** Release a reservation in full when no usage will be settled. */
  release(reservation: BudgetReservation): void {
    const usageSnapshot = this.loadCurrentUsageSnapshot(reservation.scope);
    const reservationRecord = this.takeReservationRecord(
      usageSnapshot,
      reservation,
    );
    usageSnapshot.reservedTokenCount -= reservationRecord.reservedTokenCount;
    this.storageBackend.saveUsageSnapshot(
      reservation.scope.storageKey,
      usageSnapshot,
    );
  }

  // -- status --------------------------------------------------------------

  getBudgetStatus(scope: BudgetScope): BudgetStatus {
    const usageSnapshot = this.loadCurrentUsageSnapshot(scope);
    return this.statusFromSnapshot(scope, usageSnapshot);
  }

  private statusFromSnapshot(
    scope: BudgetScope,
    usageSnapshot: BudgetUsageSnapshot,
  ): BudgetStatus {
    const remainingTokenCount = Math.max(
      this.budgetPolicy.tokenBudgetForThePeriod -
        usageSnapshot.totalCommittedTokenCount,
      0,
    );
    return {
      scope,
      settledTokenCount: usageSnapshot.settledTokenCount,
      reservedTokenCount: usageSnapshot.reservedTokenCount,
      tokenBudgetForThePeriod: this.budgetPolicy.tokenBudgetForThePeriod,
      remainingTokenCount,
      softCapReached:
        usageSnapshot.totalCommittedTokenCount >=
        this.budgetPolicy.softCapTokenCount,
    };
  }

  // -- internals -----------------------------------------------------------

  private takeReservationRecord(
    usageSnapshot: BudgetUsageSnapshot,
    reservation: BudgetReservation,
  ): { reservedTokenCount: number; modelName: string } {
    const reservationRecord =
      usageSnapshot.reservationRecordsByIdentifier[
        reservation.reservationIdentifier
      ];
    if (reservationRecord === undefined) {
      throw new UnknownReservationError(
        `No outstanding reservation with identifier ${reservation.reservationIdentifier}.`,
      );
    }
    delete usageSnapshot.reservationRecordsByIdentifier[
      reservation.reservationIdentifier
    ];
    return reservationRecord;
  }

  private loadCurrentUsageSnapshot(scope: BudgetScope): BudgetUsageSnapshot {
    const usageSnapshot = this.storageBackend.loadUsageSnapshot(
      scope.storageKey,
    );
    const currentTimestamp = this.currentTimeFunction();
    if (usageSnapshot === null) {
      const freshSnapshot = new BudgetUsageSnapshot();
      freshSnapshot.periodStartedAtTimestamp = currentTimestamp;
      return freshSnapshot;
    }
    const periodInSeconds = this.budgetPolicy.budgetPeriodInSeconds;
    if (
      periodInSeconds !== null &&
      currentTimestamp >=
        usageSnapshot.periodStartedAtTimestamp + periodInSeconds
    ) {
      // The period has rolled over. Outstanding reservations from the
      // old period are dropped with it; a caller settling one of them
      // afterwards gets an UnknownReservationError and can re-check
      // status instead of corrupting the new period's totals.
      const freshSnapshot = new BudgetUsageSnapshot();
      freshSnapshot.periodStartedAtTimestamp = currentTimestamp;
      this.storageBackend.saveUsageSnapshot(scope.storageKey, freshSnapshot);
      return freshSnapshot;
    }
    return usageSnapshot;
  }
}
