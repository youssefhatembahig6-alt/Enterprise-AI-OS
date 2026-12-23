/**
 * The Sources and Media panel (prototype .panel). Sources lists every citation of the open
 * chat, grouped by question; a citation click focuses its card and fetches its passage or
 * SQL evidence from the server at that moment, so the reader's current access is checked.
 * Media lists the documents the answers used, each opened in full with the passage marked.
 */
import { useEffect, useRef, useState } from "react";
import type { Turn } from "../chatState";
import type { Citation } from "../reports";
import { citationKind, citationNumber, type AnswerDocument } from "../runView";
import { EvidenceDetail, PassageDetail } from "../sourceViews";
import { citationMeta, citationName } from "./citations";
import { isArabic } from "./text";
import { Icon } from "./ui";

/** What an Arabic quote says in English, for a reader of an English answer. */
function QuoteTranslation({ citation }: { citation: Citation }) {
  return citation.translation ? (
    <p className="qtrans muted" dir="ltr">
      Machine translation: {citation.translation}
    </p>
  ) : null;
}

function SourceCard({
  token,
  runId,
  citation,
  n,
  on,
  openCount,
  onOpen,
}: {
  token: string;
  runId: string | null;
  citation: Citation;
  n: number;
  on: boolean;
  openCount: number;
  onOpen: () => void;
}) {
  const ref = useRef<HTMLDivElement | null>(null);
  const [flash, setFlash] = useState(false);
  useEffect(() => {
    if (!on) return;
    ref.current?.scrollIntoView({ block: "center", behavior: "smooth" });
    setFlash(true);
    const t = window.setTimeout(() => setFlash(false), 1400);
    return () => window.clearTimeout(t);
  }, [on, openCount]);
  const doc = citationKind(citation) === "document";
  return (
    <div ref={ref} className={`src${flash ? " flash" : ""}${on ? " on" : ""}`}>
      <div className="sh">
        <span className="cite">{n}</span>
        <Icon k={doc ? "book" : "db"} />
        <b title={citationName(citation)}>{citationName(citation)}</b>
      </div>
      <div className="sdet muted">{citationMeta(citation)}</div>
      {openCount > 0 ? (
        <div key={openCount} className="sbody">
          {doc && runId ? (
            <PassageDetail token={token} runId={runId} citation={citation} />
          ) : !doc ? (
            <EvidenceDetail token={token} citation={citation} compact />
          ) : (
            <p className="muted">This source cannot be opened yet.</p>
          )}
        </div>
      ) : (
        <>
          {doc && citation.quote ? (
            <div className="squote" dir="auto">
              “<mark>{citation.quote}</mark>”
            </div>
          ) : null}
          <QuoteTranslation citation={citation} />
          <button type="button" className="btn sm sbtn" onClick={onOpen}>
            {doc ? "Open passage" : "Show SQL"}
          </button>
        </>
      )}
    </div>
  );
}

/** Media tab: one document an answer used, with the quoted passage marked. */
function DocumentCard({
  token,
  document,
  open,
  onToggle,
}: {
  token: string;
  document: AnswerDocument;
  open: boolean;
  onToggle: () => void;
}) {
  const { citation, runId, numbers } = document;
  return (
    <div className={`src${open ? " on" : ""}`}>
      <div className="sh">
        <Icon k="book" />
        <b title={citationName(citation)}>{citationName(citation)}</b>
      </div>
      <div className="muted small">
        version {citation.version} · cited as {numbers.join(", ")}
      </div>
      {open ? (
        <div key={`${runId}/${citation.citation_id}`} className="sbody">
          <PassageDetail token={token} runId={runId} citation={citation} whole />
        </div>
      ) : citation.quote ? (
        <div className="mquote" dir="auto">
          <mark>{citation.quote}</mark>
        </div>
      ) : null}
      {open ? null : <QuoteTranslation citation={citation} />}
      <button type="button" className="btn sm sbtn" aria-expanded={open} onClick={onToggle}>
        {open ? "Close document" : "Open document"}
      </button>
    </div>
  );
}

export function SourcesPanel({
  token,
  turns,
  documents,
  tab,
  onTab,
  focus,
  opens,
  onOpenCitation,
  openDocument,
  onToggleDocument,
  onClose,
}: {
  token: string;
  turns: readonly Turn[];
  documents: AnswerDocument[];
  tab: "sources" | "media";
  onTab: (t: "sources" | "media") => void;
  focus: { turnId: string; citationId: string } | null;
  opens: Record<string, number>;
  onOpenCitation: (turnId: string, citationId: string) => void;
  openDocument: string | null;
  onToggleDocument: (key: string) => void;
  onClose: () => void;
}) {
  const count = turns.reduce((n, t) => n + t.view.citations.length, 0);
  return (
    <aside className="panel" id="eaios-panel" aria-label="Sources and media">
      <div className="ph">
        <div className="seg" role="tablist" aria-label="Panel tabs">
          <button type="button" role="tab" aria-selected={tab === "sources"} onClick={() => onTab("sources")}>
            Sources {count}
          </button>
          <button type="button" role="tab" aria-selected={tab === "media"} onClick={() => onTab("media")}>
            Media {documents.length}
          </button>
        </div>
        <span className="grow" />
        <button type="button" className="ib" aria-label="Close panel" title="Close panel" onClick={onClose}>
          <Icon k="x" />
        </button>
      </div>
      <div className="pb" role="tabpanel">
        {tab === "media" ? (
          documents.length === 0 ? (
            <p className="muted">Documents used in an answer appear here, with the quoted passage highlighted.</p>
          ) : (
            documents.map((d) => (
              <DocumentCard key={d.key} token={token} document={d} open={openDocument === d.key} onToggle={() => onToggleDocument(d.key)} />
            ))
          )
        ) : count === 0 ? (
          <p className="muted">Sources used in this chat appear here. Click a numbered citation in an answer to jump to it.</p>
        ) : (
          <>
            <p className="muted pnote">Opening a source asks the server again, so your current access is checked.</p>
            {turns
              .filter((t) => t.view.citations.length > 0)
              .map((t) => (
                <div key={t.id} className="pgroup">
                  <div className="pg" dir={isArabic(t.question) ? "rtl" : undefined}>
                    {t.question}
                  </div>
                  {t.view.citations.map((c) => {
                    const key = `${t.id}/${c.citation_id}`;
                    return (
                      <SourceCard
                        key={key}
                        token={token}
                        runId={t.view.runId}
                        citation={c}
                        n={citationNumber(t.view, c.citation_id)}
                        on={focus?.turnId === t.id && focus.citationId === c.citation_id}
                        openCount={opens[key] ?? 0}
                        onOpen={() => onOpenCitation(t.id, c.citation_id)}
                      />
                    );
                  })}
                </div>
              ))}
          </>
        )}
      </div>
    </aside>
  );
}
