/** The budget policy: how much each scope may spend, and on which models. */

export interface BudgetScopeParts {
  userIdentifier?: string;
  featureName?: string;
  tenantIdentifier?: string;
}

/**
 * Identifies whose budget a model call draws from.
 *
 * A scope is the combination of a user, a feature, and a tenant. Any part
 * may be left empty, but at least one part must be set, so every call is
 * attributed to something.
 */
export class BudgetScope {
  readonly userIdentifier: string;
  readonly featureName: string;
  readonly tenantIdentifier: string;

  constructor(parts: BudgetScopeParts = {}) {
    this.userIdentifier = parts.userIdentifier ?? "";
    this.featureName = parts.featureName ?? "";
    this.tenantIdentifier = parts.tenantIdentifier ?? "";
    if (
      !this.userIdentifier &&
      !this.featureName &&
      !this.tenantIdentifier
    ) {
      throw new Error(
        "A budget scope needs at least one of userIdentifier, " +
          "featureName, or tenantIdentifier.",
      );
    }
  }

  /** The key this scope's usage snapshot is stored under. */
  get storageKey(): string {
    return (
      `tenant=${this.tenantIdentifier}\n` +
      `user=${this.userIdentifier}\n` +
      `feature=${this.featureName}`
    );
  }
}

export interface BudgetPolicyParts {
  tokenBudgetForThePeriod: number;
  budgetPeriodInSeconds?: number | null;
  softCapFraction?: number;
  allowedModelNames?: readonly string[];
  downgradeModelName?: string | null;
  maximumOutputTokensPerCall?: number | null;
}

/**
 * The rules one budget is enforced with.
 *
 * `tokenBudgetForThePeriod` is the hard cap: reservations that would push
 * reserved-plus-settled usage past it are refused before the model call
 * happens. `budgetPeriodInSeconds` controls when usage resets; leave it
 * null for a budget that never resets on its own.
 *
 * `softCapFraction` (0 to 1) is where the downgrade behaviour starts:
 * once settled-plus-reserved usage reaches that fraction of the budget,
 * TokenBudgetGuard.chooseModelForCall returns the downgrade model instead
 * of the requested one, when a downgrade is configured.
 *
 * An empty `allowedModelNames` means every model is allowed.
 * `maximumOutputTokensPerCall` caps the output tokens a caller may
 * request, so one call cannot ask for an unbounded completion.
 */
export class BudgetPolicy {
  readonly tokenBudgetForThePeriod: number;
  readonly budgetPeriodInSeconds: number | null;
  readonly softCapFraction: number;
  readonly allowedModelNames: readonly string[];
  readonly downgradeModelName: string | null;
  readonly maximumOutputTokensPerCall: number | null;

  constructor(parts: BudgetPolicyParts) {
    this.tokenBudgetForThePeriod = parts.tokenBudgetForThePeriod;
    this.budgetPeriodInSeconds = parts.budgetPeriodInSeconds ?? null;
    this.softCapFraction = parts.softCapFraction ?? 0.8;
    this.allowedModelNames = parts.allowedModelNames ?? [];
    this.downgradeModelName = parts.downgradeModelName ?? null;
    this.maximumOutputTokensPerCall =
      parts.maximumOutputTokensPerCall ?? null;
    if (this.tokenBudgetForThePeriod <= 0) {
      throw new Error("tokenBudgetForThePeriod must be positive.");
    }
    if (
      this.budgetPeriodInSeconds !== null &&
      this.budgetPeriodInSeconds <= 0
    ) {
      throw new Error("budgetPeriodInSeconds must be positive when set.");
    }
    if (!(this.softCapFraction > 0 && this.softCapFraction <= 1)) {
      throw new Error(
        "softCapFraction must be greater than 0 and at most 1.",
      );
    }
    if (
      this.maximumOutputTokensPerCall !== null &&
      this.maximumOutputTokensPerCall <= 0
    ) {
      throw new Error(
        "maximumOutputTokensPerCall must be positive when set.",
      );
    }
    if (this.downgradeModelName !== null && !this.downgradeModelName) {
      throw new Error("downgradeModelName must not be an empty string.");
    }
  }

  isModelAllowed(modelName: string): boolean {
    return (
      this.allowedModelNames.length === 0 ||
      this.allowedModelNames.includes(modelName)
    );
  }

  get softCapTokenCount(): number {
    return this.tokenBudgetForThePeriod * this.softCapFraction;
  }
}

export interface ReservationRecord {
  reservedTokenCount: number;
  modelName: string;
}

/** Settled and reserved token totals for one scope in one period. */
export class BudgetUsageSnapshot {
  settledTokenCount = 0;
  reservedTokenCount = 0;
  periodStartedAtTimestamp = 0;
  reservationRecordsByIdentifier: Record<string, ReservationRecord> = {};

  get totalCommittedTokenCount(): number {
    return this.settledTokenCount + this.reservedTokenCount;
  }
}
