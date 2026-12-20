export const boards = {
  executive: "Executive",
  sales: "Sales",
  finance: "Finance",
  hr: "HR",
  operations: "Operations",
};
export type Board = keyof typeof boards;
export interface Section {
  board: Board;
  title: string;
  period: string;
  note: string;
  currency: string | null;
  metrics: Record<string, string>;
  columns: string[];
  rows: string[][];
  chart: number[];
  sources: string[];
}
export interface Catalog {
  sales: boolean;
  sections: Section[];
  fetched_at: string;
}

export function available(data: Catalog): Board[] {
  return (Object.keys(boards) as Board[]).filter(
    k => (k === "sales" && data.sales) || data.sections.some(s => s.board === k)
  );
}

// Department sets the initial selection only. The server controls the list.
export function initialBoard(data: Catalog, department: string | null, chosen?: Board) {
  const options = available(data);
  const home = department === "executive-management" ? "executive" : department;
  if (chosen && options.includes(chosen)) return chosen;
  return options.find(k => k === home) ?? (data.sales ? "sales" : options[0]);
}

export function sectionsFor(data: Catalog, board: Board) {
  const items = data.sections.filter(s => s.board === board);
  if (board === "sales") items.sort((a,b) => b.period.localeCompare(a.period));
  if (board === "executive") items.sort((a,b) => Number(a.title === "Riyadh expansion") - Number(b.title === "Riyadh expansion"));
  return items;
}
