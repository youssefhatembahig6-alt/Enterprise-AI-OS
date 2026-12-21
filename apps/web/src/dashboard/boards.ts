export const boards = {
  executive: "Executive",
  sales: "Sales",
  finance: "Finance",
  hr: "HR",
  operations: "Operations",
  engineering: "Engineering",
  legal: "Legal",
  support: "Customer Support",
  administration: "Administration",
};
export type Board = keyof typeof boards;
export interface Section {
  board: Board;
  title: string;
  period: string;
  note: string;
  currency: string | null;
  shared_live?: boolean;
  published_at?: string | null;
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
  const home = department === "executive-management" ? "executive" : department === "customer-support" ? "support" : department;
  if (chosen && options.includes(chosen)) return chosen;
  return options.find(k => k === home) ?? (data.sales ? "sales" : options[0]);
}

export function sectionsFor(data: Catalog, board: Board) {
  const items = data.sections.filter(s => s.board === board);
  if (board === "sales") items.sort((a,b) =>
    Number(b.title === "Monthly sales") - Number(a.title === "Monthly sales") || b.period.localeCompare(a.period));
  const priority = ["Business performance", "Strategic priorities", "Riyadh expansion", "Order fulfillment", "Office staffing"];
  if (board === "executive" || board === "operations") items.sort((a,b) => priority.indexOf(a.title) - priority.indexOf(b.title));
  return items;
}

// A period can have both an independently readable report and an owner share.
export function reportKey(s: Section) {
  return JSON.stringify([s.board, s.title, s.period, s.currency, s.shared_live ?? false, s.published_at ?? null]);
}
