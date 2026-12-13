import type { Citation } from "../reports";
import { citationKind } from "../runView";

export function citationName(c: Citation): string {
  if (citationKind(c) === "document") return `${c.repository ? `${c.repository}/` : ""}${c.title ?? "Document"}`;
  return c.label ?? c.column ?? "Query result";
}

export function citationMeta(c: Citation): string {
  if (citationKind(c) === "evidence") return `SQL evidence · row ${(c.row ?? 0) + 1} · ${c.column}`;
  return [
    `version ${c.version}`,
    c.page ? `page ${c.page}` : null,
    c.line_start ? `lines ${c.line_start}–${c.line_end}` : null,
    c.heading_path?.length && !c.repository ? c.heading_path.join(" › ") : null,
  ]
    .filter(Boolean)
    .join(" · ");
}
