# token-budget-guard — TypeScript

The TypeScript port of `token-budget-guard`: per-user, per-feature,
per-tenant token budgets enforced inside your own application — reserve
tokens before a model call, settle the actual usage after it, with no
gateway or proxy to run. It follows the Python package's rules exactly
(same policy and scope types, same reserve → settle semantics, same
snapshot field names on disk), with full descriptive names throughout.

Not published to npm yet — build it from this repository:

```bash
cd typescript
npm install
npm test
npm run demo
```

## Quickstart

```ts
import {
  BudgetPolicy,
  BudgetScope,
  TokenBudgetGuard,
  runGuardedModelCall,
} from "token-budget-guard";

const guard = new TokenBudgetGuard(
  new BudgetPolicy({
    tokenBudgetForThePeriod: 100_000, // per period, per scope
    budgetPeriodInSeconds: 86_400, // a daily budget
    maximumOutputTokensPerCall: 1_000, // server-set cap on max tokens
  }),
);
const scope = new BudgetScope({
  userIdentifier: "user-42",
  featureName: "summarize",
});

const result = await runGuardedModelCall({
  budgetGuard: guard,
  scope,
  requestedModelName: "your-model-name",
  promptText,
  maximumOutputTokens: 1_000,
  modelCallFunction: async ({ modelName, maximumOutputTokens }) =>
    callYourModel(modelName, promptText, maximumOutputTokens),
});
const answer = result.modelResponse;
```

`runGuardedModelCall` chooses the model (with soft-cap downgrade),
reserves, calls, and settles with the provider-reported
`usage.total_tokens` when the response carries one; when no usage can
be read it settles at the full reserved amount, so an unreported call
is never free. If the call throws, the reservation is released in full.
The lower-level `reserve` / `settle` / `release` methods on
`TokenBudgetGuard` are there when you need the steps by hand.

## Storage backends

- `InMemoryBudgetStorage` — tests and single-process use.
- `FileBudgetStorage` — one JSON file, durable across restarts on a
  single host.
- `KeyValueBudgetStorage` — a shared store such as Redis, through any
  client with a synchronous `get`/`set` shape that you supply; this
  package imports no store driver itself.

The Python package additionally ships SQLite and Postgres backends.
Both languages share the same honest limit: a scope is updated by
loading its snapshot, changing it, and saving it back — serialised
inside one process, not a distributed lock across processes.
