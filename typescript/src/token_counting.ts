/**
 * Estimate how many tokens a piece of text will use.
 *
 * Exact token counts depend on the model's tokenizer, which this library
 * does not bundle. The default estimator is the same documented,
 * deterministic heuristic as the Python package: roughly four characters
 * per token for English-like text, with a minimum of one token for any
 * non-empty text. Callers who need exact counts can pass their own
 * counting function to TokenBudgetGuard.
 */

export const CHARACTERS_PER_TOKEN_ESTIMATE = 4;

export function estimateTokenCount(text: string): number {
  if (!text) {
    return 0;
  }
  return Math.max(
    1,
    Math.ceil(text.length / CHARACTERS_PER_TOKEN_ESTIMATE),
  );
}

export interface ChatMessage {
  role?: unknown;
  content?: unknown;
}

/**
 * Estimate the token count of chat-style messages. Each message
 * contributes the estimate for its content text (string content, or the
 * text parts of a content list) plus a small fixed per-message overhead
 * for the role and framing — the same rule as the Python package.
 */
export function estimateTokenCountForMessages(
  messages: Iterable<ChatMessage>,
): number {
  const perMessageOverheadTokens = 4;
  let totalTokenCount = 0;
  for (const message of messages) {
    totalTokenCount += perMessageOverheadTokens;
    const content = message.content ?? "";
    if (typeof content === "string") {
      totalTokenCount += estimateTokenCount(content);
    } else if (Array.isArray(content)) {
      for (const contentPart of content) {
        if (
          contentPart !== null &&
          typeof contentPart === "object" &&
          typeof (contentPart as { text?: unknown }).text === "string"
        ) {
          totalTokenCount += estimateTokenCount(
            (contentPart as { text: string }).text,
          );
        }
      }
    }
    if (typeof message.role === "string") {
      totalTokenCount += estimateTokenCount(message.role);
    }
  }
  return totalTokenCount;
}

export type TokenCountingFunction = (text: string) => number;
