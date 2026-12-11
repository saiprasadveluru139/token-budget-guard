/**
 * Runnable demo for the TypeScript port: the same scenario as the
 * Python demo — calls settle against a 1,000-token budget, the model
 * downgrades at the soft cap, and a later call is refused at the hard
 * cap with no model call made for it.
 *
 * Run with: npm run demo
 */

import {
  BudgetExceededError,
  BudgetPolicy,
  BudgetScope,
  TokenBudgetGuard,
  runGuardedModelCall,
} from "../src/index";

async function main(): Promise<void> {
  const guard = new TokenBudgetGuard(
    new BudgetPolicy({
      tokenBudgetForThePeriod: 1000,
      softCapFraction: 0.8,
      downgradeModelName: "small-model",
      maximumOutputTokensPerCall: 100,
    }),
  );
  const scope = new BudgetScope({
    userIdentifier: "demo-user",
    featureName: "chat",
  });

  const simulatedActualUsagePerCall = [420, 400, 150, 100];

  for (const [
    callIndex,
    simulatedActualUsage,
  ] of simulatedActualUsagePerCall.entries()) {
    try {
      const result = await runGuardedModelCall({
        budgetGuard: guard,
        scope,
        requestedModelName: "big-model",
        promptText: "Summarize this support conversation for me.",
        maximumOutputTokens: 100,
        modelCallFunction: async () => ({
          answer: "a simulated answer",
          usage: { total_tokens: simulatedActualUsage },
        }),
      });
      const status = guard.getBudgetStatus(scope);
      console.log(
        `call ${callIndex + 1}: model=${result.modelNameUsed} ` +
          `settled=${result.settledTokenCount} ` +
          `total settled=${status.settledTokenCount} remaining=${status.remainingTokenCount}`,
      );
    } catch (error) {
      if (error instanceof BudgetExceededError) {
        console.log(
          `call ${callIndex + 1}: REFUSED before any model call — ${error.message}`,
        );
      } else {
        throw error;
      }
    }
  }
}

void main();
