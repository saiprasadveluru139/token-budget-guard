/**
 * Run one model call under the guard, in a single helper.
 *
 * The reserve → settle pattern from TokenBudgetGuard takes four steps by
 * hand (choose the model, reserve, call, settle or release). This module
 * wraps those steps for the common case — one prompt in, one response
 * out — so a call site reads as one call and cannot forget to release
 * the reservation when the call fails. Unlike the synchronous Python
 * helper, this one is async, because TypeScript model clients are
 * promise-based; the reservation is still taken synchronously before
 * the call starts.
 */

import { BudgetReservation, TokenBudgetGuard } from "./budget_guard";
import { BudgetScope } from "./budget_policy";

export interface ModelCallArguments {
  modelName: string;
  maximumOutputTokens: number | null;
}

export type ModelCallFunction<ModelResponse> = (
  callArguments: ModelCallArguments,
) => Promise<ModelResponse> | ModelResponse;

export type ActualUsageExtractorFunction<ModelResponse> = (
  modelResponse: ModelResponse,
) => number | null;

export interface GuardedModelCallResult<ModelResponse> {
  modelResponse: ModelResponse;
  modelNameUsed: string;
  settledTokenCount: number;
  usageWasReportedByTheProvider: boolean;
}

/**
 * Read a provider-reported total token count off a response, if any.
 *
 * The mapping shape is recognised, matching the common provider
 * clients: `response.usage.total_tokens` on a plain JSON response body.
 * Anything else — including a response with no usage at all — returns
 * null rather than throwing, so the caller can fall back to settling
 * with the reserved amount.
 */
export function extractReportedTotalTokenCount(
  modelResponse: unknown,
): number | null {
  try {
    if (modelResponse !== null && typeof modelResponse === "object") {
      const usageRecord = (modelResponse as { usage?: unknown }).usage;
      if (usageRecord !== null && typeof usageRecord === "object") {
        const totalTokenCount = (usageRecord as { total_tokens?: unknown })
          .total_tokens;
        if (
          typeof totalTokenCount === "number" &&
          Number.isInteger(totalTokenCount)
        ) {
          return totalTokenCount;
        }
      }
    }
  } catch {
    return null;
  }
  return null;
}

export interface RunGuardedModelCallArguments<ModelResponse> {
  budgetGuard: TokenBudgetGuard;
  scope: BudgetScope;
  requestedModelName: string;
  promptText: string;
  maximumOutputTokens: number;
  modelCallFunction: ModelCallFunction<ModelResponse>;
  actualUsageExtractor?: ActualUsageExtractorFunction<ModelResponse>;
}

/**
 * Reserve, call, and settle one model call under the budget guard.
 *
 * Rejects with BudgetExceededError before the call function is invoked
 * when the reservation would pass the hard cap, and with
 * ModelNotAllowedError for a model outside the allowlist. If the call
 * function itself throws or rejects, the reservation is released in
 * full and the error propagates unchanged.
 *
 * After a successful call, the reservation is settled with the usage
 * the provider reported, read by `actualUsageExtractor` when one is
 * supplied and by extractReportedTotalTokenCount otherwise. When no
 * usage can be read (or the extractor fails), the reservation is
 * settled at the full reserved amount — the conservative choice, so an
 * unreported call is never free — and the result's
 * `usageWasReportedByTheProvider` is false.
 */
export async function runGuardedModelCall<ModelResponse>(
  callArguments: RunGuardedModelCallArguments<ModelResponse>,
): Promise<GuardedModelCallResult<ModelResponse>> {
  const { budgetGuard, scope } = callArguments;
  const modelNameToUse = budgetGuard.chooseModelForCall(
    scope,
    callArguments.requestedModelName,
  );
  const reservation: BudgetReservation = budgetGuard.reserveForPromptText(
    scope,
    modelNameToUse,
    callArguments.promptText,
    callArguments.maximumOutputTokens,
  );
  let modelResponse: ModelResponse;
  try {
    modelResponse = await callArguments.modelCallFunction({
      modelName: modelNameToUse,
      maximumOutputTokens: budgetGuard.effectiveMaximumOutputTokens(
        callArguments.maximumOutputTokens,
      ),
    });
  } catch (callError) {
    budgetGuard.release(reservation);
    throw callError;
  }
  const usageExtractor =
    callArguments.actualUsageExtractor ?? extractReportedTotalTokenCount;
  let reportedTotalTokenCount: number | null;
  try {
    reportedTotalTokenCount = usageExtractor(modelResponse);
  } catch {
    reportedTotalTokenCount = null;
  }
  if (reportedTotalTokenCount === null) {
    budgetGuard.settle(reservation, reservation.reservedTokenCount);
    return {
      modelResponse,
      modelNameUsed: modelNameToUse,
      settledTokenCount: reservation.reservedTokenCount,
      usageWasReportedByTheProvider: false,
    };
  }
  budgetGuard.settle(reservation, reportedTotalTokenCount);
  return {
    modelResponse,
    modelNameUsed: modelNameToUse,
    settledTokenCount: reportedTotalTokenCount,
    usageWasReportedByTheProvider: true,
  };
}
