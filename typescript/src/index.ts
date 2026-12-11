/**
 * token-budget-guard (TypeScript): per-user token budgets inside your
 * own application — reserve tokens before a model call, settle the
 * actual usage after it, with no gateway or proxy to run. This is the
 * TypeScript port of the Python package: the same policy, scope,
 * reserve/settle semantics, and snapshot field names.
 */

export {
  BudgetExceededError,
  ModelNotAllowedError,
  TokenBudgetGuard,
  UnknownReservationError,
} from "./budget_guard";
export type {
  BudgetReservation,
  BudgetStatus,
  TokenBudgetGuardOptions,
} from "./budget_guard";
export {
  BudgetPolicy,
  BudgetScope,
  BudgetUsageSnapshot,
} from "./budget_policy";
export type {
  BudgetPolicyParts,
  BudgetScopeParts,
  ReservationRecord,
} from "./budget_policy";
export {
  FileBudgetStorage,
  InMemoryBudgetStorage,
  KeyValueBudgetStorage,
  snapshotFromSerializedText,
  snapshotToSerializedText,
} from "./budget_storage";
export type {
  BudgetStorageBackend,
  KeyValueClient,
} from "./budget_storage";
export {
  extractReportedTotalTokenCount,
  runGuardedModelCall,
} from "./guarded_model_call";
export type {
  ActualUsageExtractorFunction,
  GuardedModelCallResult,
  ModelCallArguments,
  ModelCallFunction,
  RunGuardedModelCallArguments,
} from "./guarded_model_call";
export {
  CHARACTERS_PER_TOKEN_ESTIMATE,
  estimateTokenCount,
  estimateTokenCountForMessages,
} from "./token_counting";
export type {
  ChatMessage,
  TokenCountingFunction,
} from "./token_counting";
