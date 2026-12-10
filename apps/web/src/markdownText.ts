/**
 * Review Dec 10 2026 (F10): cited passages of Markdown documents showed raw markup
 * ("**Approval:**", "## Leave", "- item"). For display only, simple Markdown is turned
 * into plain reading text; the character offsets shown under the passage stay those of the
 * raw document text, which is what the citation and its hash cover.
 */

const HEADING = /^[ \t]{0,3}#{1,6}[ \t]+/;
const BULLET = /^([ \t]*)[-*+][ \t]+/;
const EMPHASIS = /(\*\*|__)(?=\S)([^\n]*?\S)\1/g;
const CODE = /`([^`\n]+)`/g;
const RULE = /^[ \t]*([-*_])([ \t]*\1){2,}[ \t]*$/;

/**
 * One displayed piece of a passage. ``atLineStart`` says whether the piece begins a line
 * (the previous piece was empty or ended with a newline), so a "# " or "- " in the middle
 * of a line is left alone.
 */
export function plainMarkdown(text: string, atLineStart = true): string {
  const lines = text.split("\n").map((line, i) => {
    if (i === 0 && !atLineStart) return line;
    if (RULE.test(line)) return "";
    return line.replace(HEADING, "").replace(BULLET, "$1• ");
  });
  return lines.join("\n").replace(EMPHASIS, "$2").replace(CODE, "$1");
}

/** Whether a piece of text that follows ``previous`` starts a new line. */
export function startsLine(previous: string): boolean {
  return previous === "" || previous.endsWith("\n");
}

/** Only Markdown documents are rewritten; other text is shown exactly as stored. */
export function isMarkdownFile(filename: string | null | undefined): boolean {
  return /\.(md|markdown)$/i.test(filename ?? "");
}
