/** Up and Down (and Home, End) move between the controls marked data-row. */
export function moveRows(e: { key: string; preventDefault: () => void; currentTarget: HTMLElement }): void {
  if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(e.key)) return;
  const typing = document.activeElement instanceof HTMLInputElement;
  if (typing && (e.key === "Home" || e.key === "End")) return; // the caret's own keys
  const rows = [...e.currentTarget.querySelectorAll<HTMLElement>("[data-row]:not(:disabled)")];
  if (!rows.length) return;
  e.preventDefault();
  const now = rows.indexOf(document.activeElement as HTMLElement);
  const search = e.currentTarget.querySelector<HTMLElement>("[data-autofocus]");
  if (e.key === "ArrowUp" && now === 0 && search) return search.focus();
  const to = e.key === "Home" ? 0 : e.key === "End" ? rows.length - 1 : e.key === "ArrowDown" ? Math.min(rows.length - 1, now + 1) : Math.max(0, now - 1);
  rows[to]?.focus();
}
