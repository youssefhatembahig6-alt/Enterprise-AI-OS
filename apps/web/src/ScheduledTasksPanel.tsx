import { Alert, Button, Card, Field, StatusPill } from "@eaios/ui";
import { useCallback, useEffect, useState } from "react";
import { actions, type Recipient, type Schedule, type TaskFields } from "./actions";
import { ApiError } from "./api";
import {
  blankTask,
  DAYS,
  EVERY_DAY,
  repeatOf,
  ruleText,
  runResult,
  SUN,
  SUN_THU,
  taskFields,
  type Repeat,
} from "./scheduledTasks";

function message(err: unknown): string {
  if (err instanceof ApiError) return err.status === 401 ? "Your session has ended. Sign in again." : err.message;
  return "Could not reach the API.";
}

const SELECT = "h-10 rounded-md border border-border bg-transparent px-3 text-sm";

function TaskForm({
  initial,
  recipients,
  editing,
  busy,
  onSave,
  onCancel,
}: {
  initial: TaskFields;
  recipients: Recipient[];
  editing: boolean;
  busy: boolean;
  onSave: (t: TaskFields) => void;
  onCancel: () => void;
}) {
  const [t, setT] = useState<TaskFields>(initial);
  const [repeat, setRepeat] = useState<Repeat>(repeatOf(initial.weekdays));
  useEffect(() => {
    setT(initial);
    setRepeat(repeatOf(initial.weekdays));
  }, [initial]);
  const set = (patch: Partial<TaskFields>) => setT((cur) => ({ ...cur, ...patch }));
  const manager = recipients.find((r) => r.is_my_manager);
  const to = t.toManager ? "manager" : (t.recipientUserId ?? "");
  const toName = t.toManager
    ? manager
      ? `${manager.display_name} (your manager)`
      : "your manager"
    : (recipients.find((r) => r.user_id === t.recipientUserId)?.display_name ?? "the recipient");
  const ready = t.question.trim().length > 0 && (t.toManager ? Boolean(manager) : Boolean(t.recipientUserId)) && t.weekdays > 0;

  const chooseRepeat = (r: Repeat) => {
    setRepeat(r);
    if (r === "daily") set({ weekdays: EVERY_DAY });
    if (r === "workdays") set({ weekdays: SUN_THU });
    if (r === "weekly") set({ weekdays: DAYS.some((d) => d.bit === t.weekdays) ? t.weekdays : SUN });
  };

  return (
    <form
      className="flex flex-col gap-4"
      aria-label={editing ? "Edit scheduled task" : "New scheduled task"}
      onSubmit={(e) => {
        e.preventDefault();
        if (ready) onSave(t);
      }}
    >
      <Field
        id="task-title"
        label="Name (optional)"
        placeholder="Daily sales for my manager"
        maxLength={120}
        value={t.title ?? ""}
        onChange={(e) => set({ title: e.target.value })}
      />
      <div className="flex flex-col gap-1.5">
        <label htmlFor="task-question" className="text-sm font-medium">
          What should the assistant send?
        </label>
        <textarea
          id="task-question"
          className="min-h-20 rounded-md border border-border bg-bg px-3 py-2 text-sm"
          placeholder="Yesterday's net fulfilled sales"
          maxLength={2000}
          value={t.question}
          onChange={(e) => set({ question: e.target.value })}
        />
        <p className="text-xs text-muted-fg">
          A sales report question with a period that moves with each run, such as “yesterday's sales” or “sales for
          last week”. The assistant answers it with your access at that moment and attaches the verified report as a
          PDF.
        </p>
      </div>
      <div className="flex flex-col gap-1.5">
        <label htmlFor="task-to" className="text-sm font-medium">
          Send to
        </label>
        <select
          id="task-to"
          className={SELECT}
          value={to}
          onChange={(e) =>
            e.target.value === "manager"
              ? set({ toManager: true, recipientUserId: null })
              : set({ toManager: false, recipientUserId: e.target.value || null })
          }
        >
          <option value="">Choose a person…</option>
          <option value="manager" disabled={!manager}>
            {manager ? `My manager: ${manager.display_name}` : "My manager (not set: ask an administrator)"}
          </option>
          {recipients.map((r) => (
            <option key={r.user_id} value={r.user_id}>
              {r.display_name} ({r.email})
            </option>
          ))}
        </select>
        {t.toManager ? (
          <p className="text-xs text-muted-fg">
            Each run goes to whoever is your manager at that time, so it follows changes an administrator makes.
          </p>
        ) : null}
      </div>
      <fieldset className="flex flex-col gap-2">
        <legend className="mb-1.5 text-sm font-medium">When</legend>
        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Repeat"
            className={SELECT}
            value={repeat}
            onChange={(e) => chooseRepeat(e.target.value as Repeat)}
          >
            <option value="daily">Every day</option>
            <option value="workdays">Working days (Sun–Thu)</option>
            <option value="weekly">Once a week</option>
            <option value="custom">Chosen days</option>
          </select>
          {repeat === "weekly" ? (
            <select
              aria-label="Day of the week"
              className={SELECT}
              value={t.weekdays}
              onChange={(e) => set({ weekdays: Number(e.target.value) })}
            >
              {DAYS.map((d) => (
                <option key={d.bit} value={d.bit}>
                  on {d.long}
                </option>
              ))}
            </select>
          ) : null}
          <label className="flex items-center gap-2 text-sm">
            at
            <input
              type="time"
              aria-label="Time"
              className={SELECT}
              required
              value={t.runTime}
              onChange={(e) => set({ runTime: e.target.value || "08:00" })}
            />
          </label>
          <span className="text-xs text-muted-fg">{t.timezone.replace(/_/g, " ")} time</span>
        </div>
        {repeat === "custom" ? (
          <div className="flex flex-wrap gap-3" role="group" aria-label="Days">
            {DAYS.map((d) => (
              <label key={d.bit} className="flex items-center gap-1.5 text-sm">
                <input
                  type="checkbox"
                  checked={(t.weekdays & d.bit) !== 0}
                  onChange={(e) => set({ weekdays: e.target.checked ? t.weekdays | d.bit : t.weekdays & ~d.bit })}
                />
                {d.short}
              </label>
            ))}
          </div>
        ) : null}
      </fieldset>
      <div className="flex flex-col gap-1.5 rounded-md border border-border p-3">
        <label className="flex items-start gap-2 text-sm font-medium">
          <input
            type="checkbox"
            className="mt-1"
            checked={t.autoSend}
            onChange={(e) => set({ autoSend: e.target.checked })}
          />
          Send automatically, without asking me each time
        </label>
        <p className="text-xs text-muted-fg">
          {t.autoSend ? (
            <>
              By saving, you approve sending each run's verified report to <b>{toName}</b> without a review. Before
              every send the app checks again that you and the recipient may see the report. If a check fails, or the
              report cannot be verified, nothing is sent and this page says why.
            </>
          ) : (
            <>Each run prepares the email and waits in Approvals until you approve it and press Send now.</>
          )}
        </p>
      </div>
      <div className="flex gap-2">
        <Button type="submit" disabled={busy || !ready}>
          {editing ? "Save changes" : "Save task"}
        </Button>
        <Button type="button" variant="secondary" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

function TaskRow({
  task,
  token,
  busy,
  onEdit,
  onAct,
}: {
  task: Schedule;
  token: string;
  busy: boolean;
  onEdit: () => void;
  onAct: (fn: () => Promise<unknown>) => void;
}) {
  const [history, setHistory] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const last = task.occurrences[0];
  const running = task.occurrences.some((o) => o.status === "running");
  const result = last ? runResult(last) : null;
  return (
    <li className="flex flex-col gap-2 rounded-md border border-border p-4 text-sm" data-task={task.schedule_id}>
      <div className="flex flex-wrap items-center gap-2">
        <StatusPill tone={task.active ? "ok" : "unknown"}>{task.active ? "Active" : "Paused"}</StatusPill>
        <StatusPill tone={task.auto_send ? "warn" : "unknown"}>
          {task.auto_send ? "Sends automatically" : "Review each time"}
        </StatusPill>
        <span className="font-medium">{task.title || task.question}</span>
      </div>
      {task.title ? <p className="text-muted-fg">“{task.question}”</p> : null}
      <p className="text-xs text-muted-fg">
        {ruleText(task)}
        {task.timezone ? ` (${task.timezone.replace(/_/g, " ")})` : ""} · to {task.recipient.display_name}
        {task.to_manager ? " (your manager)" : ""}
        {task.active ? ` · next ${new Date(task.next_run_at).toLocaleString()}` : ""}
      </p>
      {result && last ? (
        <p className="text-xs">
          Last run {new Date(last.finished_at ?? last.due_at).toLocaleString()}
          {last.manual ? " (run now)" : ""}: <StatusPill tone={result.tone}>{result.text}</StatusPill>
        </p>
      ) : (
        <p className="text-xs text-muted-fg">Not run yet.</p>
      )}
      <div className="flex flex-wrap gap-2">
        <Button
          variant="secondary"
          className="h-8 px-3 text-xs"
          disabled={busy || running}
          title={running ? "This task is running now" : "Run once now; the next time stays the same"}
          onClick={() => onAct(() => actions.runNow(token, task.schedule_id))}
        >
          {running ? "Running…" : "Run now"}
        </Button>
        <Button
          variant="secondary"
          className="h-8 px-3 text-xs"
          disabled={busy}
          onClick={() =>
            onAct(() => (task.active ? actions.deactivate(token, task.schedule_id) : actions.activate(token, task.schedule_id)))
          }
        >
          {task.active ? "Pause" : "Resume"}
        </Button>
        <Button variant="secondary" className="h-8 px-3 text-xs" disabled={busy} onClick={onEdit}>
          Edit
        </Button>
        {task.occurrences.length > 1 ? (
          <Button
            variant="secondary"
            className="h-8 px-3 text-xs"
            aria-expanded={history}
            onClick={() => setHistory((h) => !h)}
          >
            {history ? "Hide history" : `History (${task.occurrences.length})`}
          </Button>
        ) : null}
        {confirmDelete ? (
          <span className="flex items-center gap-2 text-xs">
            Delete this task?
            <Button
              className="h-8 px-3 text-xs"
              disabled={busy}
              onClick={() => onAct(() => actions.deleteTask(token, task.schedule_id))}
            >
              Delete
            </Button>
            <Button variant="secondary" className="h-8 px-3 text-xs" onClick={() => setConfirmDelete(false)}>
              Keep
            </Button>
          </span>
        ) : (
          <Button variant="secondary" className="h-8 px-3 text-xs" disabled={busy} onClick={() => setConfirmDelete(true)}>
            Delete
          </Button>
        )}
      </div>
      {history ? (
        <ul className="flex flex-col gap-1 border-t border-border pt-2 text-xs">
          {task.occurrences.map((o) => {
            const r = runResult(o);
            return (
              <li key={o.occurrence_id}>
                {new Date(o.finished_at ?? o.due_at).toLocaleString()}
                {o.manual ? " (run now)" : ""}: <StatusPill tone={r.tone}>{r.text}</StatusPill>
              </li>
            );
          })}
        </ul>
      ) : null}
    </li>
  );
}

/**
 * Scheduled tasks: the assistant answers a sales question on a schedule and emails the
 * verified report, after the owner's review or, when the owner chose it, without one
 * (ADR 0603). `prefill` comes from a recurring request typed in the chat; it only fills
 * the form.
 */
export function ScheduledTasksPanel({
  token,
  prefill,
  onPrefillUsed,
}: {
  token: string;
  prefill: TaskFields | null;
  onPrefillUsed: () => void;
}) {
  const [tasks, setTasks] = useState<Schedule[]>([]);
  const [recipients, setRecipients] = useState<Recipient[]>([]);
  const [form, setForm] = useState<{ initial: TaskFields; id: string | null } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [loaded, setLoaded] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const [t, r] = await Promise.all([actions.schedules(token), actions.recipients(token)]);
      setTasks(t);
      setRecipients(r);
      setLoaded(true);
    } catch (err) {
      setError(message(err));
    }
  }, [token]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    if (!prefill) return;
    setForm({ initial: prefill, id: null });
    setNotice("Check the task the assistant filled in from your message, then save it. Nothing is scheduled until you do.");
    onPrefillUsed();
  }, [prefill, onPrefillUsed]);

  // Runs and deliveries happen in the background: refresh while anything is in flight.
  const inFlight = tasks.some((t) =>
    t.occurrences.some(
      (o) => o.status === "running" || (o.status === "sent" && !["delivered", "blocked", "failed"].includes(o.email_status ?? "")),
    ),
  );
  useEffect(() => {
    if (!inFlight) return;
    const timer = setTimeout(() => void refresh(), 3000);
    return () => clearTimeout(timer);
  }, [inFlight, tasks, refresh]);

  const act = (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    void fn()
      .then(refresh, (err: unknown) => setError(message(err)))
      .finally(() => setBusy(false));
  };

  const save = (t: TaskFields) =>
    act(async () => {
      if (form?.id) await actions.updateTask(token, form.id, t);
      else await actions.createTask(token, t);
      setForm(null);
      setNotice(null);
    });

  return (
    <>
      {error ? <Alert>{error}</Alert> : null}
      {form ? (
        <Card title={form.id ? "Edit scheduled task" : "New scheduled task"}>
          {notice ? (
            <p className="mb-4 text-sm text-muted-fg" role="status">
              {notice}
            </p>
          ) : null}
          <TaskForm
            initial={form.initial}
            recipients={recipients}
            editing={form.id !== null}
            busy={busy}
            onSave={save}
            onCancel={() => {
              setForm(null);
              setNotice(null);
            }}
          />
        </Card>
      ) : (
        <div>
          <Button onClick={() => setForm({ initial: blankTask(), id: null })}>New task</Button>
        </div>
      )}
      <Card title="Your scheduled tasks">
        {!loaded ? <p className="text-sm text-muted-fg">Loading…</p> : null}
        {loaded && tasks.length === 0 ? (
          <p className="text-sm text-muted-fg">
            No tasks yet. Press <b>New task</b>, or tell the assistant in the chat, for example “every day at 9 send my
            manager yesterday's sales”.
          </p>
        ) : null}
        <ul className="flex flex-col gap-3">
          {tasks.map((task) => (
            <TaskRow
              key={task.schedule_id}
              task={task}
              busy={busy}
              onEdit={() => {
                setNotice(null);
                setForm({ initial: taskFields(task), id: task.schedule_id });
              }}
              token={token}
              onAct={act}
            />
          ))}
        </ul>
      </Card>
    </>
  );
}
