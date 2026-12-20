/** The small pieces of the Sales overview page. Each shows what the server sent. */
import type { ReactNode } from "react";
import {
  barWidth,
  changeView,
  COLUMNS,
  dayText,
  exact,
  metricText,
  type Breakdown,
  type Change,
  type Insight,
  type Metric,
  type Product,
  type Day,
  type TableKind,
  type TopTable,
} from "../dashboard";
import { Icon } from "../shell/ui";

export function ChangeText({ change, against }: { change: Change; against: string | null }) {
  const v = changeView(change, against);
  return (
    <span className={`dash-change ${v.tone}`} title={v.full}>
      {v.tone === "up" || v.tone === "down" ? (
        <>
          <span aria-hidden>{v.tone === "up" ? "↑" : "↓"} </span>
          <span className="sr-only">{v.tone === "up" ? "Up " : "Down "}</span>
        </>
      ) : null}
      {v.text}
    </span>
  );
}

export function Metrics({ metrics, currency, against }: { metrics: Metric[]; currency: string; against: string | null }) {
  return (
    <dl className="dash-card dash-kpis">
      {metrics.map((m) => {
        const t = metricText(m, currency);
        const valid = m.change.percent !== null;
        return (
          <div key={m.key}>
            <dt>{m.label}</dt>
            <dd className="v" title={t.full}>
              <span aria-hidden={t.short !== t.full || undefined}>{t.short}</span>
              {t.short !== t.full ? <span className="sr-only">{t.full}</span> : null}
            </dd>
            <dd className="c">
              <ChangeText change={m.change} against={against} />
              {valid && against ? <span> vs {against}</span> : null}
            </dd>
            {m.note ? <dd className="note">{m.note}</dd> : null}
          </div>
        );
      })}
    </dl>
  );
}

export function BreakdownPanel({
  data,
  currency,
  region,
  onRegion,
}: {
  data: Breakdown;
  currency: string;
  region: string | null;
  onRegion: (value: string | null) => void;
}) {
  const values = data.items.map((i) => i.value);
  return (
    <>
      <div className="dash-ph">
        <div>
          <h2>{data.title}</h2>
          <span className="sub">{currency}</span>
        </div>
        <span className="grow" />
        {region ? (
          <button type="button" className="linklike small" onClick={() => onRegion(null)}>
            Show all regions
          </button>
        ) : null}
      </div>
      <ul className="dash-bars">
        {data.items.map((i) => {
          const on = region !== null && i.filter === region;
          const body = (
            <>
              <span className="l">{i.label}</span>
              <span className="track" aria-hidden>
                <span style={{ inlineSize: `${barWidth(i.value, values)}%` }} />
              </span>
              <span className="v">{exact(i.value)}</span>
            </>
          );
          const title = `${i.label}: ${currency} ${exact(i.value)}, ${i.orders} orders${i.share ? `, ${i.share}% of net sales` : ""}`;
          return (
            <li key={i.key} className={region && !on ? "dim" : undefined}>
              {i.filter ? (
                <button type="button" aria-pressed={on} title={title} onClick={() => onRegion(on ? null : i.filter)}>
                  {body}
                </button>
              ) : (
                <div title={title}>{body}</div>
              )}
            </li>
          );
        })}
      </ul>
      {data.note ? <p className="dash-note">{data.note}</p> : null}
    </>
  );
}

export function RowsTable({
  kind,
  products,
  days,
  currency,
  against,
  sort,
  onSort,
  label,
}: {
  kind: TableKind;
  products: Product[];
  days: Day[];
  currency: string;
  against: string | null;
  sort?: { sort: string; order: "asc" | "desc" };
  onSort?: (key: string) => void;
  label: string;
}) {
  const columns = COLUMNS[kind].filter((c) => c.key !== "change" || against !== null);
  const head = (key: string, text: string): ReactNode => (key === "change" ? `vs ${against}` : text);
  return (
    <div className="tw">
      <table className="dash-table" aria-label={label}>
        <thead>
          <tr>
            {columns.map((c) => {
              const on = sort?.sort === c.key;
              return (
                <th key={c.key} scope="col" className={c.n ? "n" : undefined} aria-sort={on ? (sort.order === "asc" ? "ascending" : "descending") : undefined}>
                  {onSort && c.sort ? (
                    <button type="button" onClick={() => onSort(c.key)}>
                      {head(c.key, c.label)} <span aria-hidden>{on ? (sort.order === "asc" ? "↑" : "↓") : "↕"}</span>
                    </button>
                  ) : (
                    head(c.key, c.label)
                  )}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {kind === "products"
            ? products.map((p) => (
                <tr key={p.product}>
                  <td title={p.skus.join(", ")}>
                    <bdi>{p.product}</bdi>
                  </td>
                  <td className="n">{exact(String(p.units))}</td>
                  <td className="n">
                    {currency} {exact(p.net_sales)}
                  </td>
                  {against !== null ? (
                    <td className="n">
                      <ChangeText change={p.change} against={against} />
                    </td>
                  ) : null}
                </tr>
              ))
            : days.map((d) => (
                <tr key={d.day}>
                  <td>{dayText(d.day)}</td>
                  <td className="n">{exact(String(d.orders))}</td>
                  <td className="n">
                    {currency} {exact(d.net_sales)}
                  </td>
                  <td className="n">{d.average === null ? "—" : `${currency} ${exact(d.average)}`}</td>
                </tr>
              ))}
        </tbody>
      </table>
    </div>
  );
}

export function TopPanel({ table, currency, against, onAll }: { table: TopTable; currency: string; against: string | null; onAll: () => void }) {
  const empty = table.products.length + table.days.length === 0;
  return (
    <>
      <div className="dash-ph">
        <h2>{table.title}</h2>
        <span className="grow" />
        {!empty ? (
          <button type="button" className="linklike accent" aria-haspopup="dialog" onClick={onAll}>
            View all <Icon k="out" size={14} />
          </button>
        ) : null}
      </div>
      {empty ? (
        <p className="dash-note">No fulfilled sales to list in this view.</p>
      ) : (
        <RowsTable kind={table.kind} products={table.products} days={table.days} currency={currency} against={against} label={table.title} />
      )}
      {table.reason ? <p className="dash-note">{table.reason}</p> : null}
    </>
  );
}

export function InsightPanel({
  insight,
  source,
  onEvidence,
  onInvestigate,
}: {
  insight: Insight | null;
  source: string;
  onEvidence: () => void;
  onInvestigate: (question: string) => void;
}) {
  return (
    <div className="dash-insight">
      <p className="tag">
        <Icon k="spark" size={18} /> {insight?.label ?? "Data insight"}
      </p>
      {insight ? (
        <>
          <h2 className="head">{insight.headline}</h2>
          <p className="body">{insight.text}</p>
        </>
      ) : (
        <p className="body">There is not enough comparable data in this view for a finding.</p>
      )}
      <button type="button" className="linklike under" aria-haspopup="dialog" onClick={onEvidence}>
        {source} · Evidence <Icon k="out" size={13} />
      </button>
      {insight ? (
        <button type="button" className="dash-go" onClick={() => onInvestigate(insight.question)}>
          Investigate with AI <span aria-hidden className="arrow">→</span>
        </button>
      ) : null}
    </div>
  );
}
