/**
 * Pages of the audit tab. One request at a time: the check is synchronous, so a second
 * click that arrives before React re-renders the disabled button cannot ask for the same
 * cursor again. The cursor only moves when its page arrives, so a failure can be retried.
 */
import type { AuditEvent } from "./admin.js";

export interface AuditPage {
  events: AuditEvent[];
  next_cursor: string | null;
}

export interface AuditPagerState {
  events: AuditEvent[];
  loading: boolean;
  error: string | null;
  /** False once the last page has arrived. */
  more: boolean;
}

export interface AuditPager {
  getState: () => AuditPagerState;
  subscribe: (listener: () => void) => () => void;
  /** Load the next page: the first one, the next older one, or the one that failed. */
  load: () => Promise<void>;
}

export function createAuditPager(
  fetchPage: (cursor?: string) => Promise<AuditPage>,
  describeError: (err: unknown) => string,
): AuditPager {
  let state: AuditPagerState = { events: [], loading: false, error: null, more: true };
  let cursor: string | undefined;
  const listeners = new Set<() => void>();
  const update = (change: Partial<AuditPagerState>) => {
    state = { ...state, ...change };
    for (const listener of listeners) listener();
  };
  return {
    getState: () => state,
    subscribe: (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    load: async () => {
      if (state.loading || !state.more) return;
      update({ loading: true, error: null });
      try {
        const page = await fetchPage(cursor);
        cursor = page.next_cursor ?? undefined;
        update({
          events: [...state.events, ...page.events],
          more: Boolean(page.next_cursor),
          loading: false,
        });
      } catch (err) {
        update({ error: describeError(err), loading: false });
      }
    },
  };
}
