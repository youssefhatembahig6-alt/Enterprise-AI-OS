import { useSalesLocale } from "./useSalesLocale";
/**
 * The signed-in app in the NileTech Assistant shell (ui-demo/eaios-interactive-prototype.html):
 * top bar (Studio), labelled rail (Atlas) or floating dock (Oasis) | conversations | Ask or a
 * page | Sources and media panel. The skin only changes the CSS (shell.css); this component
 * and its state are the same in all three, so switching skins keeps the open chat, the
 * draft, the panel and the page.
 *
 * Every question is one POST /api/v1/chat with the signed-in user's token. There is no
 * source picker: the server's orchestrator chooses the handler (General, Documents, Sales
 * report, Contracts or Code) and each answer shows which one replied. The server checks
 * access, verifies the answer and re-checks access whenever a citation is opened.
 *
 * Chats are saved by the server for this employee only (M8) and listed under Recent after
 * a reload or a new sign-in. Every time a chat is reopened (from Recent, or by coming back
 * to Ask from another page) its saved answers are hidden at once and replayed from their
 * runs, so access is checked again and revoked content never reappears; Delete removes a
 * chat after confirmation. The Files, Approvals, Activity and Settings pages are passed in
 * by App and kept mounted so their state survives navigation.
 */

import { Fragment, useCallback, useEffect, useLayoutEffect, useMemo, useReducer, useRef, useState, type CSSProperties, type KeyboardEvent as ReactKeyboardEvent, type MouseEvent as ReactMouseEvent, type PointerEvent as ReactPointerEvent, type ReactNode } from "react";
import { api, ApiError, TEST_ALLOW_FAKE_MODEL, type Identity } from "./api";
import { canSend, composerNotice, mayBeBrief, statusButton, type CheckOutcome } from "./modelStatusView";
import { overLimit } from "./questionLimit";
import {
  activeConversation,
  canRevalidate,
  chatReducer,
  isLive,
  INITIAL_CHAT,
  unopened,
  type Conversation,
  type Turn,
} from "./chatState";
import { actions, type Schedule } from "./actions";
import { history } from "./history";
import { cancelChatRequest, cancelReport, recalculateBrief, type ChatStart, type SourceScope } from "./reports";
import { approvalCovers, NO_CONSULTANT_SOURCE, usableSources, webRefusal, type ConsultantInput, type ConsultantSource, type WebApproval } from "./consultant";
import { integrations, liveAvailability } from "./integrations";
import { ConnectorMenu } from "./ConnectorMenu";
import { ConnectorPage } from "./Connectors";
import { viewRequest, type DashboardView, type Filters } from "./dashboard";
import { DashboardWorkspace } from "./dashboard/Workspace";
import { desktop } from "./desktop";
import { chooseOne, pickerRows, toggleMany, type PickerMode } from "./sourcePicker";
import { useIntegrationsStatus } from "./useIntegrationsStatus";
import { changeViewChat, dropViewChat, moveViewChat, openViewChat, restoreViewChat, type ViewChats } from "./viewChats";
import { ViewChips } from "./shell/ViewChips";
import { GoogleCards } from "./GoogleCards";
import { useGoogleStatus } from "./useGoogleStatus";
import { driveScopeReady } from "./google";
import { askNext, executeChatTurn, replayRun } from "./runStream";
import { answerDocuments, clarifyView, EMPTY_RUN, newRequestId, type RunView } from "./runView";
import { nextQueued, quoteFrom, withoutChat, type Queued } from "./quoteQueue";
import { SearchDialog } from "./SearchDialog";
import { copyText } from "./clipboard";
import { useVoiceInput } from "./useVoiceInput";
import { withTranscript } from "./voice";
import { startTrail, stepTo, visit, type Place, type Trail } from "./trail";
import type { SearchRow } from "./chatSearch";
import type { TaskFields } from "./actions";
import { ruleText } from "./scheduledTasks";
import { dragTarget, keyWidth, maxWidth, readWidth, SIDE_DEFAULT, SIDE_MIN, writeWidth } from "./sideWidth";
import { Answer } from "./shell/Answer";
import { Composer, COMPOSER_ID, ConsultantToggle, SourcesPicker } from "./shell/Composer";
import { SourcesPanel } from "./shell/SourcesPanel";
import { TurnNavigator } from "./shell/TurnNavigator";
import { formatDateHeading, sameLocalDay } from "./chatTime";
import { initials } from "./shell/initials";
import { isArabic } from "./shell/text";
import { useToast } from "./shell/toast";
import { Icon, type IconName } from "./shell/ui";

export type ShellView = "chat" | "dashboard" | "connectors" | "files" | "approvals" | "tasks" | "activity" | "settings";

const EMPTY_TURNS: Turn[] = [];
const NARROW = "(max-width: 900px)";
const CONFIRM_OFFLINE_MS = 5_000;


function shortName(name: string): string {
  // Display name without its parenthetical note, e.g. "Sales Reader (unauthorized …)".
  return name.replace(/\(.*?\)/g, "").trim() || name;
}

/** The access chips in the scope bar: department, clearance and administrator rights. */
function scopeChips(identity: Identity): { text: string; warn?: boolean }[] {
  const dept = identity.attributes.department;
  const clearance = identity.attributes.clearance;
  const admin = identity.capabilities.some((c) => c.capability.endsWith(".admin"));
  const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
  return [
    { text: dept ? dept.toLowerCase() : "no department" },
    ...(clearance ? [{ text: `up to ${cap(clearance)}` }] : []),
    ...(admin ? [{ text: "admin", warn: true }] : []),
  ];
}

function greeting(now = new Date()): string {
  const h = now.getHours();
  return h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
}

function ModelNote({ check, sendable }: { check: CheckOutcome; sendable: boolean }) {
  const notice = composerNotice(check, sendable);
  if (notice === "checking") {
    return (
      <p className="cnote" role="status">
        Checking model connection…
      </p>
    );
  }
  if (notice === "offline") {
    return (
      <p className="cnote crit" role="status">
        The model is offline. Reconnect the model gateway or restart its Colab session. Your saved chats stay
        available.
      </p>
    );
  }
  return null;
}

// Hidden sidebar: a visual preference kept on this computer (never a token, ADR 0101).
const SIDE_KEY = "eaios-sidebar-hidden";
function readSideHidden(): boolean {
  try {
    return window.localStorage.getItem(SIDE_KEY) === "1";
  } catch {
    return false;
  }
}
function writeSideHidden(hidden: boolean): void {
  try {
    if (hidden) window.localStorage.setItem(SIDE_KEY, "1");
    else window.localStorage.removeItem(SIDE_KEY);
  } catch {
    /* storage unavailable: the choice lasts for this window only */
  }
}

export function ChatPage({
  token,
  identity,
  modelLabel,
  canEmail,
  showActivity,
  enabledConnectors,
  consultantOn = false,
  view,
  onNavigate,
  pages,
  onDraftPrepared,
  onScheduleTask,
  onSignOut,
  onSessionEnded,
}: {
  token: string;
  identity: Identity;
  /** e.g. "API unreachable" when the backend cannot be reached. */
  modelLabel: string | null;
  canEmail: boolean;
  showActivity: boolean;
  enabledConnectors?: string[];
  /** PR 1: the organization has the AI Business Consultant on. */
  consultantOn?: boolean;
  view: ShellView;
  onNavigate: (view: ShellView) => void;
  pages: Record<Exclude<ShellView, "chat" | "connectors" | "dashboard">, ReactNode>;
  /** "Send email" prepared a draft for that exact report: show it in Approvals. */
  onDraftPrepared: (draftId: string) => void;
  /** A recurring request in the chat ("every day send my manager..."): open the
   * Scheduled tasks form filled in from it. Nothing is scheduled until it is saved. */
  onScheduleTask: (fields: TaskFields) => void;
  onSignOut: () => void;
  /** The server refused the session. Must be stable (it is an effect dependency). */
  onSessionEnded: () => void;
  /** The composer's paperclip: upload documents (Files), or say why it is unavailable. */
}) {
  const toast = useToast();
  const { t: salesText } = useSalesLocale();
  const [state, dispatch] = useReducer(chatReducer, INITIAL_CHAT);
  // The latest state for callbacks that resolve later (a chat's history loading).
  const stateRef = useRef(state);
  stateRef.current = state;
  // The ordinary draft and quote, shared by every chat that was not opened from the dashboard.
  const [sharedDraft, setSharedDraft] = useState("");
  const [sharedQuote, setSharedQuote] = useState<string | null>(null);
  // Chats opened from the dashboard keep their own draft and view (viewChats.ts).
  const [viewChats, setViewChats] = useState<ViewChats>({});
  const [newKey, setNewKey] = useState(""); // the unsent one shown on the new chat screen
  const chatKey = state.activeId ?? newKey;
  const ownChat = viewChats[chatKey] ?? null;
  const draft = ownChat ? ownChat.draft : sharedDraft;
  const quote = ownChat ? ownChat.quote : sharedQuote;
  const chatRef = useRef({ key: chatKey, chats: viewChats });
  chatRef.current = { key: chatKey, chats: viewChats };
  const setDraft = useCallback((next: string | ((d: string) => string)) => {
    const { key, chats } = chatRef.current;
    if (!chats[key]) return setSharedDraft(next);
    setViewChats((all) => {
      const now = all[key];
      return now ? { ...all, [key]: { ...now, draft: typeof next === "string" ? next : next(now.draft) } } : all;
    });
  }, []);
  const setQuote = useCallback((next: string | null) => {
    const { key, chats } = chatRef.current;
    if (!chats[key]) return setSharedQuote(next);
    setViewChats((all) => changeViewChat(all, key, { quote: next }) ?? all);
  }, []);
  const latestView = activeConversation(state)?.turns.at(-1)?.view.dashboard;
  useEffect(() => {
    if (state.activeId && latestView) setViewChats((all) => restoreViewChat(all, state.activeId as string, latestView));
  }, [state.activeId, latestView]);
  // The dashboard's filters and its unsent question, kept while other pages are open.
  const [dashFilters, setDashFilters] = useState<Filters>({});
  const [dashDraft, setDashDraft] = useState("");
  // ADR 0604: the tenant's Google connection, and where the next answer may come from.
  const { status: googleStatus, refresh: refreshGoogle, failed: googleFailed } = useGoogleStatus(token);
  const driveReady = driveScopeReady(googleStatus);
  const [sources, setSources] = useState<SourceScope>("company");
  // PR 1: explicit Consultant mode; automatic routing never chooses it.
  const [consult, setConsult] = useState(false);
  const [consultSources, setConsultSources] = useState<ConsultantSource[]>(["documents", "policies", "sales_reports"]);
  const live = useIntegrationsStatus(token);
  const liveSources = useMemo(() => (live.status ? liveAvailability(live.status) : {}), [live.status]);
  const { refresh: refreshLive } = live;
  const usable = useMemo(() => usableSources(consultSources, liveSources), [consultSources, liveSources]);
  const [webQuery, setWebQuery] = useState("");
  const [webApproval, setWebApproval] = useState<WebApproval | null>(null);
  // The server screens the query and issues a single-use approval (purpose "consultant").
  const requestWebApproval = useCallback(
    async (query: string): Promise<WebApproval> => {
      try {
        const a = await integrations.approveWeb(token, query, "consultant");
        return { query: a.query, approval_id: a.approval_id, expires_at: a.expires_at };
      } catch (err) {
        throw new Error(webRefusal(err instanceof ApiError ? err.code : undefined));
      }
    },
    [token],
  );
  useEffect(() => {
    if (consult && consultantOn) refreshLive();
  }, [consult, consultantOn, refreshLive]);
  useEffect(() => {
    if (!consultantOn && consult) setConsult(false);
  }, [consultantOn, consult]);
  useEffect(() => {
    if (!driveReady && sources === "drive") setSources("company"); // never a silent wider scope later
  }, [driveReady, sources]);
  // Voice: the transcript joins what is typed; the employee checks it, then sends it.
  const voice = useVoiceInput(token, (heard) => {
    setDraft((d) => withTranscript(d, heard.text));
    window.setTimeout(() => document.getElementById(COMPOSER_ID)?.focus(), 0);
  });
  // Quote: chat text the next question quotes. Queue: questions typed while an answer was
  // still coming (Ctrl+Enter), asked in order when the chat is free.
  const [queue, setQueue] = useState<Queued[]>([]);
  const [chains, setChains] = useState(0); // messages whose questions are still being asked
  // Selected chat text, offered by a button beside it or by the right-click menu (``menu``).
  const [picked, setPicked] = useState<{ text: string; x: number; y: number; menu: boolean } | null>(null);
  const threadRef = useRef<HTMLDivElement | null>(null);
  const [feedEl, setFeedEl] = useState<HTMLDivElement | null>(null);
  // Recents: the server's list of this employee's chats, and the row awaiting a Delete confirmation.
  const [historyNote, setHistoryNote] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [open, setOpen] = useState(false); // narrow screens: rail + sidebar drawer
  const [menuOpen, setMenuOpen] = useState(false);
  const [searching, setSearching] = useState(false);
  const [panelOpen, setPanelOpen] = useState(false);
  const [sideHidden, setSideHidden] = useState(readSideHidden);
  // Narrow screens show the conversations as a drawer; the same button opens and closes it.
  const [narrow, setNarrow] = useState(() => typeof window !== "undefined" && window.matchMedia(NARROW).matches);
  useEffect(() => {
    const mq = window.matchMedia(NARROW);
    const on = () => setNarrow(mq.matches);
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
  useEffect(() => writeSideHidden(sideHidden), [sideHidden]);
  // Sidebar width, dragged by the handle on its right edge (wide screens only).
  const [sideWidth, setSideWidth] = useState(readWidth);
  const [resizing, setResizing] = useState(false);
  useEffect(() => writeWidth(sideWidth), [sideWidth]);
  const sideRef = useRef<HTMLElement | null>(null);
  const startResize = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    e.preventDefault();
    const left = sideRef.current?.getBoundingClientRect().left ?? 56;
    const before = sideWidth;
    let hidden = false;
    setResizing(true);
    // Window listeners: the handle disappears with the sidebar when a drag hides it.
    const move = (ev: PointerEvent) => {
      if (hidden) return; // until the button is released (no text selection meanwhile)
      const target = dragTarget(ev.clientX - left, window.innerWidth);
      if (target.hide) {
        // Hidden, not shrunk: "Show the sidebar" brings it back at its earlier width.
        hidden = true;
        setSideWidth(before);
        setSideHidden(true);
        return;
      }
      setSideWidth(target.width);
    };
    const stop = () => {
      setResizing(false);
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", stop);
      window.removeEventListener("pointercancel", stop);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", stop);
    window.addEventListener("pointercancel", stop);
  };
  const resizeKey = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    const next = keyWidth(sideWidth, e.key, e.shiftKey, window.innerWidth);
    if (next === null) return;
    e.preventDefault();
    setSideWidth(next);
  };
  const [ptab, setPtab] = useState<"sources" | "media">("sources");
  const [focus, setFocus] = useState<{ turnId: string; citationId: string } | null>(null);
  // Each explicit open bumps the counter, remounting the detail view so it fetches again
  // (and the server re-checks access). 0 / missing = collapsed.
  const [opens, setOpens] = useState<Record<string, number>>({});
  const [openDocument, setOpenDocument] = useState<string | null>(null); // Media tab
  const shownDocuments = useRef(new Set<string>()); // turns whose document was opened once
  const controllers = useRef(new Map<string, AbortController>());
  // M8: the model status button. Checked on sign-in, every 30 s and when clicked (a click
  // skips the server's short cache). "Connected" only after the backend confirmed the
  // pinned model and authenticated gateway access (modelStatusView.ts).
  // (The served model is no longer echoed under answers; the status button shows it.)
  const [check, setCheck] = useState<CheckOutcome>({ kind: "checking" });
  const checkSeq = useRef(0);
  // The last result shown, and whether one failure after it is being checked again.
  const settled = useRef<CheckOutcome>({ kind: "checking" });
  const held = useRef(false);
  const again = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const recheck = useCallback(
    (refresh: boolean) => {
      const seq = ++checkSeq.current;
      clearTimeout(again.current);
      if (refresh) setCheck({ kind: "checking" });
      const settle = (outcome: CheckOutcome) => {
        if (seq !== checkSeq.current) return;
        if (!refresh && !held.current && mayBeBrief(settled.current, outcome, TEST_ALLOW_FAKE_MODEL)) {
          held.current = true;
          again.current = setTimeout(() => recheck(false), CONFIRM_OFFLINE_MS);
          return;
        }
        held.current = false;
        settled.current = outcome;
        setCheck(outcome);
        if (outcome.kind === "session_ended") onSessionEnded();
      };
      // Checking a failure again must not read the server's cached answer.
      api.modelStatus(token, refresh || held.current).then(
        (s) => settle({ kind: "status", status: s }),
        (err: unknown) =>
          settle({ kind: err instanceof ApiError && err.status === 401 ? "session_ended" : "backend_offline" }),
      );
    },
    [token, onSessionEnded],
  );
  useEffect(() => {
    const seq = checkSeq; // the ref object (not a rendered node); bumping it drops late replies
    recheck(false);
    const timer = setInterval(() => recheck(false), 30_000);
    return () => {
      seq.current++;
      clearInterval(timer);
      clearTimeout(again.current);
    };
  }, [recheck]);
  const button = statusButton(check, TEST_ALLOW_FAKE_MODEL);
  // Real-model only: a new question can be sent only while the backend has verified the
  // pinned Qwen model (authenticated readiness). Saved chats stay readable either way.
  const sendable = canSend(check, TEST_ALLOW_FAKE_MODEL);
  const threadEnd = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const live = controllers.current;
    return () => live.forEach((c) => c.abort());
  }, []);

  // Saved chats: listed once per sign-in (the token changes on every sign-in).
  useEffect(() => {
    let live = true;
    history.list(token).then(
      (items) => {
        if (!live) return;
        setHistoryNote(null);
        dispatch({
          type: "saved",
          items: items.map((c) => ({ serverId: c.conversation_id, title: c.title, updatedAt: c.updated_at })),
        });
      },
      () => live && setHistoryNote("Saved chats could not be loaded."),
    );
    return () => {
      live = false;
    };
  }, [token]);

  const conversation = activeConversation(state);
  const turns = conversation?.turns ?? EMPTY_TURNS;
  const lastTurn = turns[turns.length - 1] ?? null;
  const sourceCount = turns.reduce((n, t) => n + t.view.citations.length, 0);
  const documents = answerDocuments(turns);

  // A new answer that quotes a document shows that document beside it. Not for a reopened
  // chat, and not where the panel would cover the answer (the width used in shell.css).
  const newest = documents[0];
  useEffect(() => {
    if (!newest || newest.turnId !== lastTurn?.id || newest.turnId.startsWith("s-")) return;
    if (shownDocuments.current.has(newest.turnId)) return;
    shownDocuments.current.add(newest.turnId);
    if (!window.matchMedia("(min-width: 1181px)").matches) return;
    setOpenDocument(newest.key);
    setPtab("media");
    setPanelOpen(true);
  }, [newest, lastTurn?.id]);

  useEffect(() => {
    threadEnd.current?.scrollIntoView({ block: "end" });
  }, [turns.length, lastTurn?.view.done, lastTurn?.view.steps.length]);

  const go = (v: ShellView) => {
    setMenuOpen(false);
    setOpen(false);
    onNavigate(v);
  };

  const connectorProps = {
    token, status: googleStatus, refresh: refreshGoogle, failed: googleFailed,
    enabled: enabledConnectors, canAdmin: identity.capabilities.some(c => c.capability === "resource.admin"),
    navigate: go,
  };

  const ask = useCallback(
    (
      question: string,
      quoted: string | null = null,
      // The dashboard view to ask about (default: the open chat's own), and whether the
      // question starts a new chat whatever is open. A queued one leaves the text box alone.
      { view: asked, fresh = false, queued = false }: { view?: DashboardView | null; fresh?: boolean; queued?: boolean } = {},
    ) => {
      const text = question.trim();
      if (!text || !sendable || overLimit(text)) return; // never sent shortened
      const current = fresh ? null : activeConversation(state);
      const conversationId = current?.id ?? `local-${newRequestId()}`;
      const key = current?.id ?? newKey;
      const dashboardView = asked !== undefined ? asked : (viewChats[key]?.view ?? null);
      // No source is ever used in place of the ones the employee turned off.
      if (!dashboardView && consult && consultantOn && usable.length === 0) return;
      let serverId = current?.serverId ?? null;
      const scope: SourceScope = sources === "drive" && driveReady ? "drive" : "company";
      const consultInput: ConsultantInput | null =
        consult && consultantOn && !dashboardView
          ? {
              sources: usable,
              // One approved query per approval: sent with this question, then voided.
              ...(usable.includes("web_search") && approvalCovers(webApproval, webQuery)
                ? { web_query: webApproval.query, web_approval_id: webApproval.approval_id }
                : {}),
            }
          : null;
      if (consultInput?.web_query) setWebApproval(null);
      // One message may hold several questions: the server answers the first and names the
      // others, which are asked here one after another in the same chat.
      const turn = async (asked: string, quiet: boolean, cited: string | null = null): Promise<string[]> => {
        const turnId = `t-${newRequestId()}`;
        const startedAtMs = performance.now();
        dispatch({
          type: "ask",
          conversationId,
          turnId,
          question: asked,
          view: EMPTY_RUN,
          at: new Date().toISOString(),
          startedAtMs,
          quiet,
          quote: cited,
          dashboard: dashboardView,
        });
        const controller = new AbortController();
        controllers.current.set(turnId, controller);
        let started: ChatStart | null = null;
        let last: RunView | null = null;
        const failure = await executeChatTurn(
          token,
          asked,
          serverId,
          controller.signal,
          (next) => {
            last = next;
            dispatch({ type: "view", conversationId, turnId, view: next });
          },
          () => {}, // drafts are prepared explicitly with "Send email" under the report
          (start) => {
            started = start;
            if (!start.conversationId) return;
            serverId = start.conversationId;
            dispatch({ type: "bind", conversationId, serverId });
          },
          cited,
          scope,
          consultInput,
          dashboardView ? viewRequest(dashboardView) : null,
        );
        if (controllers.current.get(turnId) === controller) controllers.current.delete(turnId);
        if (controller.signal.aborted) return [];
        dispatch({
          type: "finish",
          conversationId,
          turnId,
          failure,
          finishedAt: new Date().toISOString(),
          durationMs: Math.max(0, performance.now() - startedAtMs),
        });
        return quiet ? [] : askNext(started, last, failure);
      };
      if (fresh) {
        if (dashboardView) setViewChats((all) => openViewChat(all, conversationId, dashboardView));
      } else {
        if (!queued) {
          setDraft("");
          setQuote(null);
        }
        if (!current) {
          setViewChats((all) => moveViewChat(all, key, conversationId));
          setNewKey("");
        }
      }
      setChains((n) => n + 1);
      void (async () => {
        try {
          for (const next of await turn(text, false, quoted)) {
            if (!stateRef.current.conversations.some((c) => c.id === conversationId)) return;
            await turn(next, true);
          }
        } finally {
          setChains((n) => n - 1);
        }
      })();
    },
    [state, token, sendable, sources, driveReady, consult, consultantOn, usable, webQuery, webApproval, viewChats, newKey, setDraft, setQuote],
  );

  // Reopen a chat (every time, not only the first): hide its saved answers at once, fetch
  // its turns again, then replay each answer from its run. The server re-checks current
  // access while replaying, so an answer the employee may no longer see stays hidden.
  // A clarifying question has no run.
  /** PR 1: a brief recalculated with the employee's changed assumptions becomes a new
   * turn of the same chat; its stream is read like any run (access re-checked). */
  const recalculateTurn = useCallback(
    async (turn: Turn, changes: { id: string; value: string }[]): Promise<string | null> => {
      const runId = turn.view.runId;
      const current = activeConversation(stateRef.current);
      if (!runId || !current) return "This brief cannot be recalculated.";
      let started: { runId: string; conversationId: string | null };
      try {
        started = await recalculateBrief(token, runId, changes, newRequestId());
      } catch (err) {
        return err instanceof ApiError ? err.message : "Could not reach the API.";
      }
      const labels = turn.view.brief?.assumptions ?? [];
      const asked = `Recalculate with ${changes
        .map((c) => `${labels.find((a) => a.id === c.id)?.label ?? c.id} = ${c.value}`)
        .join("; ")}`;
      const turnId = `t-${newRequestId()}`;
      const startedAtMs = performance.now();
      dispatch({
        type: "ask", conversationId: current.id, turnId, question: asked,
        view: { ...EMPTY_RUN, runId: started.runId }, at: new Date().toISOString(),
        startedAtMs, quiet: false, quote: null,
      });
      const controller = new AbortController();
      controllers.current.set(turnId, controller);
      const failure = await replayRun(token, started.runId, controller.signal, (next) =>
        dispatch({ type: "view", conversationId: current.id, turnId, view: next }),
      );
      if (controllers.current.get(turnId) === controller) controllers.current.delete(turnId);
      dispatch({
        type: "finish", conversationId: current.id, turnId, failure,
        finishedAt: new Date().toISOString(), durationMs: Math.max(0, performance.now() - startedAtMs),
      });
      return null;
    },
    [token],
  );

  const reopen = useCallback(
    (conversation: Conversation) => {
      if (!canRevalidate(conversation) || !conversation.serverId) return;
      const conversationId = conversation.id;
      // A newer reply still streaming here keeps running; only saved answers are re-checked.
      conversation.turns.filter((t) => !isLive(t)).forEach((t) => controllers.current.get(t.id)?.abort());
      dispatch({ type: "revalidating", conversationId });
      setOpens({});
      setFocus(null);
      history.get(token, conversation.serverId).then(
        (detail) => {
          const turns: Turn[] = detail.turns.map((t) => ({
            id: `s-${t.turn_id}`,
            question: t.question,
            quote: t.quote ?? null,
            quoteHidden: t.quote_hidden ?? false,
            view: t.run_id
              ? { ...EMPTY_RUN, runId: t.run_id, handler: t.handler, handlerLabel: t.handler_label }
              : clarifyView(t.reply ?? ""),
            failure: null,
            running: Boolean(t.run_id),
            reopening: Boolean(t.run_id),
            createdAt: t.created_at ?? null,
            finishedAt: t.finished_at ?? null,
            durationMs: t.duration_ms ?? null,
          }));
          // Replies produced in this page and not hidden by the reopen (still streaming, or
          // finished while the history was loading) are kept as they are, not replayed.
          const current = stateRef.current.conversations.find((c) => c.id === conversationId);
          const liveRuns = new Set(
            (current?.turns ?? [])
              .filter((t) => t.view.runId && !t.reopening && !t.id.startsWith("s-"))
              .map((t) => t.view.runId),
          );
          dispatch({ type: "opened", conversationId, turns });
          for (const t of turns) {
            const runId = t.view.runId;
            if (!runId || liveRuns.has(runId)) continue; // live replies are not replayed
            const controller = new AbortController();
            controllers.current.get(t.id)?.abort();
            controllers.current.set(t.id, controller);
            void replayRun(token, runId, controller.signal, (next) =>
              dispatch({
                type: "view",
                conversationId,
                turnId: t.id,
                view: { ...next, handler: next.handler ?? t.view.handler, handlerLabel: next.handlerLabel ?? t.view.handlerLabel },
              }),
            ).then((failure) => {
              if (controllers.current.get(t.id) === controller) controllers.current.delete(t.id);
              if (controller.signal.aborted) return;
              dispatch({ type: "finish", conversationId, turnId: t.id, failure });
            });
          }
        },
        (err: unknown) => {
          if (err instanceof ApiError && err.status === 404) {
            dispatch({ type: "removed", conversationId });
            setQueue((q) => withoutChat(q, conversationId));
            setHistoryNote("That chat is no longer available.");
          } else {
            setHistoryNote("The chat could not be opened. Try again.");
          }
        },
      );
    },
    [token],
  );

  const removeSaved = async (conversation: Conversation) => {
    setConfirming(null);
    if (conversation.serverId) {
      try {
        await history.remove(token, conversation.serverId);
      } catch (err) {
        if (!(err instanceof ApiError && err.status === 404)) {
          setHistoryNote("The chat could not be deleted. Try again.");
          return;
        }
      }
    }
    conversation.turns.forEach((t) => controllers.current.get(t.id)?.abort());
    dispatch({ type: "removed", conversationId: conversation.id });
    setQueue((q) => withoutChat(q, conversation.id));
    setViewChats((all) => dropViewChat(all, conversation.id));
    setHistoryNote(null);
    toast("Chat deleted");
  };

  const cancel = async (turn: Turn) => {
    const { runId, requestId } = turn.view;
    try {
      if (runId) await cancelReport(token, runId);
      else if (requestId) await cancelChatRequest(token, requestId); // no run yet
    } catch {
      /* the run's own events report the outcome */
    }
  };

  // A citation click focuses its card and opens it: the passage or evidence is fetched
  // from the server at that moment, so the reader's current access is checked.
  const openCitation = (turnId: string, citationId: string) => {
    const key = `${turnId}/${citationId}`;
    setFocus({ turnId, citationId });
    setOpens((o) => ({ ...o, [key]: (o[key] ?? 0) + 1 }));
    setPtab("sources");
    setPanelOpen(true);
  };

  const closePanel = () => {
    setPanelOpen(false);
    setOpens({});
    setOpenDocument(null);
    setFocus(null);
  };

  const openChat = (c: Conversation) => {
    dispatch({ type: "select", id: c.id });
    reopen(c);
    setFocus(null);
    go("chat");
  };

  const openFound = (row: SearchRow) => {
    setSearching(false);
    const item = { serverId: row.serverId, title: row.title, updatedAt: row.updatedAt };
    dispatch({ type: "found", item }); // nothing changes when Recents already has it
    openChat(state.conversations.find((c) => c.serverId === row.serverId) ?? unopened(item));
  };

  const newChat = () => {
    dispatch({ type: "new" });
    setNewKey(""); // the ordinary draft is there again
    setFocus(null);
    go("chat");
  };

  // Investigate with AI: a new chat with the question ready to edit, limited to the view.
  // Nothing is sent yet, and the draft of every other chat stays as it is.
  const investigate = (question: string, about: DashboardView) => {
    const key = `view-${newRequestId()}`;
    setViewChats((all) => openViewChat(all, key, about, question));
    setNewKey(key);
    dispatch({ type: "new" });
    setFocus(null);
    go("chat");
    window.setTimeout(() => document.getElementById(COMPOSER_ID)?.focus(), 0);
  };
  const askAboutView = (question: string, about: DashboardView) => {
    ask(question, null, { view: about, fresh: true });
    setDashDraft("");
    setFocus(null);
    go("chat");
  };

  // Back and forward (top bar, Alt+Left and Alt+Right) between the pages and chats opened
  // since sign-in. The trail follows what is on screen, however it was opened.
  const [trail, setTrail] = useState<Trail<ShellView>>(() => startTrail({ view, chat: null }));
  const place: Place<ShellView> = { view, chat: view === "chat" ? state.activeId : null };
  useEffect(() => {
    setTrail((t) => visit(t, { view: place.view, chat: place.chat }));
  }, [place.view, place.chat]);
  const chatExists = (id: string) => state.conversations.some((c) => c.id === id);
  const target = { back: stepTo(trail, -1, chatExists), forward: stepTo(trail, 1, chatExists) };
  const travel = (way: "back" | "forward") => {
    const at = target[way];
    const to = at === null ? undefined : trail.places[at];
    if (at === null || !to) return;
    setTrail({ ...trail, at });
    if (to.view === "chat") {
      const chat = state.conversations.find((c) => c.id === to.chat);
      if (chat) {
        dispatch({ type: "select", id: chat.id });
        reopen(chat); // access is checked again, as from Recents
      } else {
        dispatch({ type: "new" });
      }
      setFocus(null);
    }
    go(to.view);
  };
  const travelRef = useRef(travel);
  travelRef.current = travel;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setSearching(true);
        return;
      }
      if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key === ".") {
        e.preventDefault();
        if (window.matchMedia(NARROW).matches) setOpen((o) => !o);
        else setSideHidden((h) => !h);
        return;
      }
      // On a Mac, Option with an arrow moves the cursor by a word.
      if (!e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || navigator.platform.startsWith("Mac")) return;
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
      e.preventDefault(); // a browser would leave the app, which signs the employee out
      if (document.querySelector("dialog[open]")) return;
      travelRef.current(e.key === "ArrowLeft" ? "back" : "forward");
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const short = shortName(identity.display_name);
  const anyRunning = turns.some((t) => t.running);
  const busy = anyRunning || chains > 0;
  // Stop: cancels this chat's running answers, also while the server still reads a question.
  const runningHere = turns.filter((t) => t.running && !t.view.done);
  const stopRuns = runningHere.filter((t) => (t.view.runId || t.view.requestId) && !t.reopening);
  const onStop = runningHere.length === 0 ? undefined : stopRuns.length === 0 ? null : () => stopRuns.forEach((t) => void cancel(t));
  const activeId = state.activeId;

  // The next queued question of this chat, as soon as it is free again. One that has no
  // usable Consultant source stays queued: ask() would refuse it and the text would be lost.
  const sourceMissing = consult && consultantOn && usable.length === 0;
  // Web search alone is a source only once its exact query is approved.
  const queueWaits =
    consult && consultantOn && !usable.some((s) => s !== "web_search" || approvalCovers(webApproval, webQuery));
  useEffect(() => {
    const found = nextQueued(queue, activeId, busy || !sendable, queueWaits);
    if (!found) return;
    setQueue(found.rest);
    ask(found.next.question, found.next.quote, { view: found.next.dashboard ?? null, queued: true });
  }, [queue, activeId, busy, sendable, queueWaits, ask]);

  const queueDraft = () => {
    const text = draft.trim();
    if (!text || !activeId || overLimit(text)) return;
    setQueue((q) => [...q, { id: newRequestId(), conversationId: activeId, question: text, quote, dashboard: ownChat?.view ?? null }]);
    setDraft("");
    setQuote(null);
    toast("Queued — it will be asked next");
  };

  /** Raw text selected inside the chat, or null (the browser's own menu is then shown). */
  const selectedInThread = (): { text: string; rect: DOMRect } | null => {
    const selection = window.getSelection();
    const root = threadRef.current;
    if (!selection || selection.isCollapsed || selection.rangeCount === 0 || !root) return null;
    const range = selection.getRangeAt(0);
    if (!root.contains(range.commonAncestorContainer)) return null;
    const text = selection.toString();
    return text.trim() ? { text, rect: range.getBoundingClientRect() } : null;
  };
  const onThreadMouseUp = (e: ReactMouseEvent) => {
    if (e.button !== 0) return; // a right-click opens the menu instead
    window.setTimeout(() => {
      const found = selectedInThread();
      setPicked((p) => (found ? { text: found.text, x: found.rect.left + found.rect.width / 2, y: found.rect.top, menu: false } : p?.menu ? p : null));
    }, 0);
  };
  const onThreadContextMenu = (e: ReactMouseEvent) => {
    const found = selectedInThread();
    if (!found) return;
    e.preventDefault(); // also keeps the desktop app's own menu closed
    setPicked({ text: found.text, x: Math.min(e.clientX, window.innerWidth - 150), y: Math.min(e.clientY, window.innerHeight - 90), menu: true });
  };
  const quotePicked = () => {
    const text = picked ? quoteFrom(picked.text) : null;
    setPicked(null);
    if (!text) return;
    setQuote(text);
    window.getSelection()?.removeAllRanges();
    document.getElementById(COMPOSER_ID)?.focus();
  };
  const copyPicked = () => {
    // Copied before the menu closes, while the selection is still there.
    if (picked) void copyText(picked.text);
    setPicked(null);
  };
  useEffect(() => {
    if (!picked) return;
    const close = () => setPicked(null);
    const onDown = (e: MouseEvent) => {
      if (!(e.target instanceof Element && e.target.closest(".pick"))) close();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") close();
    };
    const onSelection = () => {
      if (!picked.menu && window.getSelection()?.isCollapsed) close();
    };
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    window.addEventListener("scroll", close, true);
    window.addEventListener("resize", close);
    document.addEventListener("selectionchange", onSelection);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("scroll", close, true);
      window.removeEventListener("resize", close);
      document.removeEventListener("selectionchange", onSelection);
    };
  }, [picked]);
  useEffect(() => setPicked(null), [activeId, view]);
  const recents = state.conversations;
  const firstName = short.split(/\s+/)[0] ?? short;
  const brand = `${identity.tenant.name.replace(/\s+(Solutions|Inc\.?|Ltd\.?|LLC)$/i, "")} Assistant`;

  // Approvals badge: drafts waiting for this employee's approval (actions pack only).
  const [pending, setPending] = useState(0);
  // The sidebar's "Scheduled" list: this employee's scheduled tasks.
  const [schedules, setSchedules] = useState<Schedule[] | null>(null);
  useEffect(() => {
    if (!canEmail) return;
    let live = true;
    const load = () => {
      actions.drafts(token).then(
        (d) => live && setPending(d.filter((x) => x.status === "draft").length),
        () => undefined, // the badge is extra; Approvals shows the real list and its errors
      );
      actions.schedules(token).then(
        (s) => live && setSchedules(s),
        () => live && setSchedules(null),
      );
    };
    load();
    const timer = setInterval(load, 60_000);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, [token, canEmail, view]);

  // Account menu (#menu): placed under the avatar, or above it when there is no room.
  const meRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const [menuAt, setMenuAt] = useState<{ left: number; top: number } | null>(null);
  useLayoutEffect(() => {
    if (!menuOpen) return;
    const r = meRef.current?.getBoundingClientRect();
    const h = menuRef.current?.offsetHeight ?? 160;
    if (!r) return;
    const w = 250;
    setMenuAt({
      left: Math.min(window.innerWidth - w - 8, Math.max(8, r.left)),
      top: r.bottom + h + 8 < window.innerHeight ? r.bottom + 6 : r.top - h - 6,
    });
  }, [menuOpen]);
  useEffect(() => {
    if (!menuOpen) return;
    const close = (e: MouseEvent) => {
      if (!(e.target instanceof Element && (e.target.closest(".menu") || e.target.closest(".me")))) setMenuOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setMenuOpen(false);
    window.addEventListener("mousedown", close);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", close);
      window.removeEventListener("keydown", onKey);
    };
  }, [menuOpen]);

  const navButton = (v: ShellView, icon: IconName, label: string, badge = 0) => (
    <button
      type="button"
      title={label}
      aria-current={view === v ? "page" : undefined}
      onClick={() => {
        // Coming back to Ask from another page reopens the open chat (access re-checked).
        if (v === "chat" && view !== "chat" && conversation) reopen(conversation);
        go(v);
      }}
    >
      <Icon k={icon} />
      <span className="lbl">{label}</span>
      {badge ? (
        <span className="badge" aria-label={`${badge} waiting`}>
          {badge}
        </span>
      ) : null}
    </button>
  );

  const showPanel = panelOpen && view === "chat";
  const sideShown = narrow ? open : !sideHidden;
  const quoteText = (text: string) => {
    const q = quoteFrom(text);
    if (!q) return;
    setQuote(q);
    document.getElementById(COMPOSER_ID)?.focus();
  };
  const askOrQueue = (question: string, quoted: string | null, about: DashboardView | null) => {
    if (!activeId || !busy) {
      ask(question, quoted, { view: about });
      return;
    }
    setQueue((q) => [...q, { id: newRequestId(), conversationId: activeId, question, quote: quoted, dashboard: about }]);
    toast("Queued — it will be asked next");
  };

  // Consultant with every source off: nothing is sent, and no source is used in their place.
  const noSource = sourceMissing && !ownChat?.view ? NO_CONSULTANT_SOURCE : null;
  const connectorMenu = (mode: PickerMode) => (
    <ConnectorMenu
      mode={mode}
      consultantOn={consultantOn}
      rows={pickerRows({
        mode,
        sources,
        consultSources,
        consultantOn,
        google: googleStatus,
        integrations: live.status,
        enabled: enabledConnectors,
        canAdmin: connectorProps.canAdmin,
        desktop: desktop() !== null,
      })}
      onPick={(key) => (mode === "consultant" ? setConsultSources((now) => toggleMany(now, key)) : setSources((now) => chooseOne(now, key)))}
      loading={live.state === "loading" && !live.status}
      failed={live.state === "failed" || googleFailed}
      onOpen={() => {
        refreshLive();
        void refreshGoogle();
      }}
      onManage={go}
      warning={mode === "consultant" ? noSource : null}
      web={
        mode === "consultant" && usable.includes("web_search")
          ? { query: webQuery, onQuery: setWebQuery, approval: webApproval, onApproval: setWebApproval, request: requestWebApproval }
          : null
      }
    />
  );

  return (
    <div
      className={`eaios-shell app${showPanel ? " panel-open" : ""}${open ? " open" : ""}${sideHidden ? " side-hidden" : ""}${resizing ? " resizing" : ""}`}
      style={sideWidth !== SIDE_DEFAULT ? ({ "--side-w": `${sideWidth}px` } as CSSProperties) : undefined}
    >
      <div className="navctl" role="toolbar" aria-label="Sidebar and history">
        <button
          type="button"
          className="ib"
          aria-label={sideShown ? "Hide the conversations" : "Show the conversations"}
          title={`${sideShown ? "Hide" : "Show"} the conversations (Ctrl+.)`}
          aria-expanded={sideShown}
          aria-controls="eaios-side"
          onClick={() => (narrow ? setOpen((o) => !o) : setSideHidden((h) => !h))}
        >
          <Icon k="sidebar" />
        </button>
        <span className="sep" aria-hidden />
        {(["back", "forward"] as const).map((way) => (
          <button
            key={way}
            type="button"
            className="ib"
            aria-label={way === "back" ? "Back" : "Forward"}
            title={way === "back" ? "Back (Alt+Left)" : "Forward (Alt+Right)"}
            disabled={target[way] === null}
            onClick={() => travel(way)}
          >
            <Icon k={way} />
          </button>
        ))}
      </div>
      <header className="top">
        <div className="brand">
          <span className="logo" aria-hidden>
            {(identity.tenant.name || "A").slice(0, 1).toUpperCase()}
          </span>
          <span className="bt">{brand}</span>
        </div>
        <nav className="nav" aria-label="Main">
          {navButton("chat", "ask", "Ask")}
          {navButton("dashboard", "grid", salesText("Dashboard"))}
          {navButton("files", "files", "Files")}
          {navButton("connectors", "plug", "Connectors")}
          {navButton("approvals", "appr", "Approvals", canEmail ? pending : 0)}
          {canEmail ? navButton("tasks", "cal", "Scheduled tasks") : null}
          {showActivity ? navButton("activity", "act", "Activity") : null}
          {navButton("settings", "gear", "Settings")}
        </nav>
        <span className="grow" />
        {modelLabel ? <span className="chip crit">{modelLabel}</span> : null}
        <button
          type="button"
          className={`chip status ${button.tone === "unknown" ? "pending" : button.tone}`}
          title={`${button.title} — click to check again`}
          aria-label={`Model status: ${button.label}. ${button.title}`}
          aria-live="polite"
          onClick={() => recheck(true)}
        >
          <span className="dot" aria-hidden />
          <span className="lbl">{button.label}</span>
        </button>
        <button
          ref={meRef}
          type="button"
          className="avatar me"
          aria-label="Account menu"
          aria-haspopup="menu"
          aria-expanded={menuOpen}
          onClick={() => setMenuOpen((m) => !m)}
        >
          {initials(identity.display_name)}
        </button>
      </header>
      {menuOpen ? (
        <div
          ref={menuRef}
          className="menu"
          role="menu"
          aria-label="Account"
          style={menuAt ? { left: menuAt.left, top: menuAt.top } : { visibility: "hidden" }}
        >
          <div className="who">
            <b>{identity.display_name}</b>
            <small>
              {identity.roles.join(", ") || "member"} · {identity.tenant.name}
            </small>
            <small>{identity.email}</small>
          </div>
          <button type="button" role="menuitem" onClick={() => go("settings")}>
            <Icon k="gear" /> Settings
          </button>
          <button type="button" role="menuitem" onClick={onSignOut}>
            <Icon k="lock" /> Sign out
          </button>
        </div>
      ) : null}

      <aside className="chats" id="eaios-side" aria-label="Conversations" ref={sideRef}>
        <div
          className="side-resize"
          role="separator"
          aria-orientation="vertical"
          aria-label="Resize the sidebar"
          aria-controls="eaios-side"
          aria-valuemin={SIDE_MIN}
          aria-valuemax={maxWidth(typeof window === "undefined" ? 1280 : window.innerWidth)}
          aria-valuenow={sideWidth}
          title="Drag to resize. Double-click to reset."
          tabIndex={0}
          onPointerDown={startResize}
          onDoubleClick={() => setSideWidth(SIDE_DEFAULT)}
          onKeyDown={resizeKey}
        />
        <div className="chats-head">
          <div className="brand2">{brand}</div>
          <div className="row2">
            <button type="button" className="btn p" onClick={newChat}>
              <Icon k="plus" />
              New chat
            </button>
            <button type="button" className="btn" title="Search chats (Ctrl+K)" aria-haspopup="dialog" onClick={() => setSearching(true)}>
              <Icon k="search" />
              Search
            </button>
          </div>
        </div>
        <div className="chat-list">
          <div className="sec">Recent</div>
          {historyNote ? (
            <p className="side-note" role="status">
              {historyNote}
            </p>
          ) : null}
          {recents.length === 0 ? <p className="side-note">Your saved chats appear here.</p> : null}
          {recents.map((c) =>
            confirming === c.id ? (
              <div key={c.id} className="ci confirm" role="group" aria-label={`Delete chat: ${c.title}`}>
                <span className="t" dir="auto">Delete “{c.title}”?</span>
                <button type="button" className="btn sm danger" onClick={() => void removeSaved(c)}>
                  Delete
                </button>
                <button type="button" className="btn sm" onClick={() => setConfirming(null)}>
                  Keep
                </button>
              </div>
            ) : (
              <div
                key={c.id}
                className={`ci${view === "chat" && c.id === state.activeId ? " cur" : ""}`}
                data-conversation={c.serverId ?? undefined}
              >
                <button
                  type="button"
                  className="open"
                  aria-current={view === "chat" && c.id === state.activeId ? "page" : undefined}
                  disabled={!c.serverId && c.turns.some((t) => t.running)}
                  onClick={() => openChat(c)}
                >
                  {c.turns.some((t) => t.running) ? <span className="spin" aria-label="Answering" /> : null}
                  <span className="t" dir={isArabic(c.title) ? "rtl" : "ltr"}>
                    {c.title}
                  </span>
                </button>
                <button
                  type="button"
                  className="x"
                  aria-label={`Delete chat: ${c.title}`}
                  title="Delete chat"
                  disabled={!c.serverId}
                  onClick={() => setConfirming(c.id)}
                >
                  <Icon k="trash" />
                </button>
              </div>
            ),
          )}
        </div>
        {canEmail ? (
          <div className="sched-mini">
            <div className="sec">Scheduled</div>
            {schedules === null ? (
              <div className="b">Could not load scheduled tasks.</div>
            ) : schedules.length === 0 ? (
              <div className="b">No scheduled tasks yet.</div>
            ) : (
              schedules.slice(0, 4).map((s) => (
                <button key={s.schedule_id} type="button" className="b" onClick={() => go("tasks")}>
                  <Icon k="clock" />
                  <span>
                    {s.title || s.question} · {ruleText(s)}
                    {s.active ? "" : " (paused)"}
                  </span>
                </button>
              ))
            )}
          </div>
        ) : null}
      </aside>
      {searching ? (
        <SearchDialog token={token} conversations={state.conversations} onOpen={openFound} onClose={() => setSearching(false)} />
      ) : null}
      <div className="scrim" aria-hidden onClick={() => setOpen(false)} />

      <main className="main">
        <section className="ask-view" hidden={view !== "chat"} aria-label="Ask">
          <div className="scope">
            <Icon k="lock" />
            <span>
              Limited to what <b>{firstName}</b> can open:
            </span>
            {scopeChips(identity).map((c) => (
              <span key={c.text} className={`chip${c.warn ? " warn" : ""}`}>
                {c.text}
              </span>
            ))}
            <span className="grow" />
            <button
              type="button"
              className="btn sm"
              aria-pressed={panelOpen}
              aria-controls="eaios-panel"
              onClick={() => (panelOpen ? closePanel() : setPanelOpen(true))}
            >
              <Icon k="panel" /> Sources {sourceCount ? <b>{sourceCount}</b> : null}
            </button>
          </div>
          <div className="feed-wrap">
            <div
              ref={setFeedEl}
              className={`feed${conversation ? "" : " is-empty"}${turns.length >= 2 ? " has-nav" : ""}`}
              aria-label="Conversation"
            >
              <div className="feed-in" ref={threadRef} onMouseUp={onThreadMouseUp} onContextMenu={onThreadContextMenu}>
                {!conversation ? (
                  <div className="empty">
                    <h2>
                      {greeting()}, {firstName}
                    </h2>
                    <p className="muted">
                      Ask about company data and documents. Every answer shows its sources and is limited to what you can open.
                    </p>
                    <GoogleCards token={token} status={googleStatus} refresh={refreshGoogle} failed={googleFailed} />
                  </div>
                ) : (
                  turns.map((turn, index) => {
                    const prev = index > 0 ? turns[index - 1] : null;
                    const showDay =
                      Boolean(turn.createdAt) &&
                      (index === 0 || !sameLocalDay(prev?.createdAt, turn.createdAt));
                    const dayHeading = showDay ? formatDateHeading(
                      turn.createdAt, new Date(), isArabic(turn.question) ? "ar" : navigator.language,
                    ) : null;
                    return (
                      <Fragment key={turn.id}>
                        {dayHeading ? (
                          <div className="day-sep" role="separator" aria-label={dayHeading}>
                            <span>{dayHeading}</span>
                          </div>
                        ) : null}
                        <Answer
                          turn={turn}
                          focused={focus?.turnId === turn.id ? focus.citationId : null}
                          onCite={(id) => openCitation(turn.id, id)}
                          onCancel={() => void cancel(turn)}
                          canEmail={canEmail}
                          token={token}
                          onDraftPrepared={(id) => {
                            toast("Draft waiting in Approvals");
                            onDraftPrepared(id);
                          }}
                          onQuote={quoteText}
                          onRetry={() => askOrQueue(turn.question, turn.quote ?? null, turn.dashboard ?? turn.view.dashboard ?? null)}
                          onCopied={(ok) => toast(ok ? "Answer copied" : "Could not copy: the clipboard is not available here")}
                          onSchedule={onScheduleTask}
                          gmail={googleStatus?.gmail ?? null}
                          onRecalculate={(changes) => recalculateTurn(turn, changes)}
                        />
                      </Fragment>
                    );
                  })
                )}
                <div ref={threadEnd} />
              </div>
            </div>
            <TurnNavigator turns={turns} scrollContainer={feedEl} />
          </div>
          <Composer
            value={draft}
            onChange={setDraft}
            disabled={!sendable}
            onSubmit={() => ask(draft, quote)}
            busy={busy && Boolean(activeId)}
            onQueue={queueDraft}
            queued={queue.filter((q) => q.conversationId === activeId)}
            onUnqueue={(id) => setQueue((q) => q.filter((item) => item.id !== id))}
            quote={quote}
            onClearQuote={() => setQuote(null)}
            onStop={onStop}
            voice={voice}
            notes={<ModelNote check={check} sendable={sendable} />}
            blocked={noSource}
            context={ownChat?.view ? <ViewChips view={ownChat.view} onChange={(v) => setViewChats((all) => changeViewChat(all, chatKey, { view: v }) ?? all)} /> : null}
            picker={<>
              {view === "chat" && connectorMenu(ownChat?.view ? "view" : consult && consultantOn ? "consultant" : "normal")}
              {consultantOn && !ownChat?.view ? (
                <ConsultantToggle
                  on={consult}
                  onChange={setConsult}
                  sources={consultSources}
                  onSources={setConsultSources}
                  live={liveSources}
                  webQuery={webQuery}
                  onWebQuery={setWebQuery}
                  webApproval={webApproval}
                  onWebApproval={setWebApproval}
                  requestWebApproval={requestWebApproval}
                />
              ) : null}
              {googleStatus?.available && !ownChat?.view && !(consult && consultantOn) ? (
                <SourcesPicker
                  value={sources}
                  onChange={setSources}
                  driveReady={driveReady}
                  driveNote={
                    driveReady
                      ? "Only the connected folder's PDFs you can open"
                      : googleStatus.drive.state === "connected"
                        ? "Waiting for the folder to finish syncing"
                        : "Connect Google Drive first"
                  }
                />
              ) : null}
            </>}
          />
          {picked ? (
            <div
              className={picked.menu ? "pick at-cursor" : "pick"}
              role="menu"
              aria-label="Selected text"
              style={{ left: picked.x, top: picked.y }}
              onMouseDown={(e) => e.preventDefault()}
            >
              <button type="button" role="menuitem" className={picked.menu ? undefined : "btn p sm"} onClick={quotePicked}>
                ❝ Quote
              </button>
              {picked.menu ? (
                <button type="button" role="menuitem" onClick={copyPicked}>
                  <Icon k="copy" /> Copy
                </button>
              ) : null}
            </div>
          ) : null}
        </section>

        {view === "dashboard" && <section className="other-view dash-view" aria-label={salesText("Dashboard")}>
          <DashboardWorkspace
            identity={identity}
            token={token}
            filters={dashFilters}
            onFilters={setDashFilters}
            draft={dashDraft}
            onDraft={setDashDraft}
            sendable={sendable}
            onAsk={askAboutView}
            onInvestigate={investigate}
            onSessionEnded={onSessionEnded}
            picker={connectorMenu("view")}
          />
        </section>}
        {view === "connectors" && <section className="other-view">
          <ConnectorPage {...connectorProps} />
        </section>}
        {(Object.keys(pages) as Exclude<ShellView, "chat" | "connectors" | "dashboard">[]).map((key) => (
          <section key={key} className="other-view" hidden={view !== key}>
            {pages[key]}
          </section>
        ))}
      </main>

      <SourcesPanel
        token={token}
        turns={turns}
        documents={documents}
        tab={ptab}
        onTab={setPtab}
        focus={focus}
        opens={opens}
        onOpenCitation={openCitation}
        openDocument={openDocument}
        onToggleDocument={(key) => setOpenDocument(openDocument === key ? null : key)}
        onClose={closePanel}
      />
    </div>
  );
}
