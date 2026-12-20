/**
 * The exact text a web search may send, and its single-use approval. Shown in the Consultant
 * menu and in the connector menu while Web search is on: without an approval the switch alone
 * searches nothing.
 */
import { useRef, useState } from "react";
import { approvalCovers, webApprovalText, type WebApproval } from "../consultant";

export interface WebApprovalProps {
  query: string;
  onQuery: (q: string) => void;
  approval: WebApproval | null;
  onApproval: (a: WebApproval | null) => void;
  /** Asks the server for a single-use approval of exactly this text; resolves to the
   *  approval, or rejects with the refusal shown to the employee. */
  request: (query: string) => Promise<WebApproval>;
}

export function WebApprovalField({ query, onQuery, approval, onApproval, request }: WebApprovalProps) {
  const [approving, setApproving] = useState(false);
  const [refusal, setRefusal] = useState<string | null>(null);
  // The pressed button is replaced by the result, so focus goes to the field and the menu
  // keeps its keys (Escape closes it).
  const field = useRef<HTMLInputElement>(null);
  const approve = async () => {
    field.current?.focus();
    setApproving(true);
    setRefusal(null);
    try {
      onApproval(await request(query));
    } catch (e) {
      setRefusal(e instanceof Error ? e.message : String(e));
    } finally {
      setApproving(false);
    }
  };
  return (
    <div className="scope-sub web-approval" role="group" aria-label="Web search query">
      <label>
        <span>Public query (no company, customer or people names, no amounts or links)</span>
        <input
          ref={field}
          value={query}
          maxLength={200}
          dir="auto"
          onKeyDown={(e) => {
            if (e.key === "Enter") e.preventDefault(); // never sends the chat question
          }}
          onChange={(e) => {
            onQuery(e.target.value);
            onApproval(null); // any edit needs a fresh approval
            setRefusal(null);
          }}
        />
      </label>
      {query.trim().length < 3 ? (
        <small className="muted">Without an approved query, nothing is searched.</small>
      ) : approvalCovers(approval, query) ? (
        <small role="status">
          Approved for the next question only (one search, expires in 10 minutes).{" "}
          <button type="button" className="btn sm" onClick={() => { field.current?.focus(); onApproval(null); }}>
            Withdraw
          </button>
        </small>
      ) : (
        <p className="muted">
          {webApprovalText(query)}{" "}
          <button type="button" className="btn sm" disabled={approving} aria-busy={approving} onClick={() => void approve()}>
            {approving ? "Checking…" : "Approve this query"}
          </button>
          {refusal ? <span role="alert"> {refusal}</span> : null}
        </p>
      )}
    </div>
  );
}
