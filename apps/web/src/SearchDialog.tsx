import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { ago, searchRows, type SearchRow } from "./chatSearch";
import type { Conversation } from "./chatState";
import { history, type FoundConversation } from "./history";

/** Search in the middle of the window: the employee's chats, by title and by the questions
 * asked in them. The server searches the questions of this employee only. */
export function SearchDialog({
  token,
  conversations,
  onOpen,
  onClose,
}: {
  token: string;
  conversations: Conversation[];
  onOpen: (row: SearchRow) => void;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [query, setQuery] = useState("");
  const [found, setFound] = useState<{ query: string; items: FoundConversation[]; failed: boolean } | null>(null);
  const [at, setAt] = useState(0);
  const text = query.trim();
  const searched = found?.query === text ? found : null; // an older reply is not for these words
  const rows = searchRows(conversations, text, text && searched ? searched.items : []);
  const current = Math.min(at, rows.length - 1);

  useEffect(() => {
    const box = dialog.current;
    box?.showModal(); // the browser keeps the focus inside and gives it back on closing
    return () => box?.close();
  }, []);

  useEffect(() => {
    if (!text) return;
    let live = true;
    const show = (items: FoundConversation[], failed: boolean) => live && setFound({ query: text, items, failed });
    const timer = setTimeout(() => {
      history.search(token, text).then(
        (items) => show(items, false),
        () => show([], true),
      );
    }, 200);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [token, text]);

  useEffect(() => {
    dialog.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: "nearest" });
  }, [current]);

  const onKey = (e: KeyboardEvent) => {
    if (e.nativeEvent.isComposing) return;
    const row = rows[current];
    if (e.key === "ArrowDown") setAt(Math.min(current + 1, rows.length - 1));
    else if (e.key === "ArrowUp") setAt(Math.max(current - 1, 0));
    else if (e.key === "Enter" && row) onOpen(row);
    else return;
    e.preventDefault();
  };

  const note = searched?.failed
    ? "The questions inside chats could not be searched. Only titles are shown."
    : rows.length > 0
      ? null
      : !text
        ? "Your saved chats appear here."
        : searched
          ? "No chats match."
          : "Searching…";
  return (
    <dialog
      ref={dialog}
      className="searchbox"
      aria-label="Search chats"
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose(); // outside the box
      }}
    >
      <div className="inner">
        <input
          autoFocus
          value={query}
          maxLength={200}
          placeholder="Search for conversations…"
          autoComplete="off"
          role="combobox"
          aria-label="Search chats"
          aria-expanded
          aria-controls="found-chats"
          aria-activedescendant={rows.length ? `found-${current}` : undefined}
          onChange={(e) => {
            setQuery(e.target.value);
            setAt(0);
          }}
          onKeyDown={onKey}
        />
        {note ? (
          <p className="side-empty" role="status">
            {note}
          </p>
        ) : null}
        <ul id="found-chats" role="listbox" aria-label="Chats">
          {rows.map((r, i) => (
            <li
              key={r.serverId}
              id={`found-${i}`}
              role="option"
              aria-selected={i === current}
              onMouseMove={() => setAt(i)}
              onClick={() => onOpen(r)}
            >
              <svg className="i" viewBox="0 0 24 24" aria-hidden>
                <path d="M4 5h16v11H9l-5 4z" />
              </svg>
              <span className="t" dir="auto">
                {r.title}
              </span>
              {r.question ? (
                <span className="q" dir="auto">
                  {r.question}
                </span>
              ) : null}
              <span className="sp" />
              <time>{ago(r.updatedAt, Date.now())}</time>
            </li>
          ))}
        </ul>
      </div>
    </dialog>
  );
}
