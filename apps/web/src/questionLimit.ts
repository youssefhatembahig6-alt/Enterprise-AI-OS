/**
 * The longest question the chat API accepts (backend `ChatRequest.question`, max_length
 * 1000, counted in code points). The composer keeps the whole draft, however long, so a
 * pasted text is never cut silently: past the limit it says so and nothing can be sent
 * until the employee shortens it. Type-free, so it runs under node:test.
 */

export const MAX_QUESTION_CHARS = 1000;
/** From here on the composer shows how much room is left. */
export const SHOW_COUNT_FROM = 900;

/** The length the server counts: code points of the question as it is sent (trimmed). */
export function questionLength(draft: string): number {
  return [...draft.trim()].length;
}

export function overLimit(draft: string): boolean {
  return questionLength(draft) > MAX_QUESTION_CHARS;
}

export interface LimitNote {
  text: string;
  over: boolean;
}

/** The line under the composer, or null while the draft is well within the limit. */
export function limitNote(draft: string): LimitNote | null {
  const length = questionLength(draft);
  if (length > MAX_QUESTION_CHARS) {
    const extra = length - MAX_QUESTION_CHARS;
    return {
      over: true,
      text: `${length.toLocaleString("en-US")} / ${MAX_QUESTION_CHARS.toLocaleString("en-US")} characters. Shorten the question by ${extra.toLocaleString("en-US")} character${extra === 1 ? "" : "s"} to send it; nothing has been cut.`,
    };
  }
  if (length >= SHOW_COUNT_FROM) {
    return { over: false, text: `${length.toLocaleString("en-US")} / ${MAX_QUESTION_CHARS.toLocaleString("en-US")} characters` };
  }
  return null;
}
