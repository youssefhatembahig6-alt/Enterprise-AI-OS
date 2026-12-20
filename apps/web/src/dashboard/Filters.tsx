/** The Sales overview controls: region, currency (only when there are several) and dates.
 * Options come from the data this account may read; nothing is offered that the server
 * did not list. */
import { useState } from "react";
import { rangeProblem, rangeText, type Coverage, type Period, type Region } from "../dashboard";
import { moveRows } from "../shell/moveRows";
import { Popover } from "../shell/Popover";
import { Icon } from "../shell/ui";

function Choice({ label, on, onPick }: { label: string; on: boolean; onPick: () => void }) {
  return (
    <button type="button" role="radio" aria-checked={on} data-row data-autofocus={on || undefined} className="dash-opt" onClick={onPick}>
      <span>{label}</span>
      {on ? <Icon k="check" size={15} /> : null}
    </button>
  );
}

export function RegionFilter({ regions, value, onChange }: { regions: Region[]; value: Region | null; onChange: (v: string | null) => void }) {
  const label = value?.label ?? "All regions";
  return (
    <Popover
      label={`Region: ${label}`}
      className="dash-pill"
      panelLabel="Region"
      panelClass="dash-pop"
      trigger={
        <>
          <span className="t">{label}</span>
          <Icon k="chev" size={15} />
        </>
      }
    >
      {(close) => {
        const pick = (v: string | null) => {
          close();
          onChange(v);
        };
        return (
          <div role="radiogroup" aria-label="Region" onKeyDown={moveRows}>
            <Choice label="All regions" on={!value} onPick={() => pick(null)} />
            {regions.map((r) => (
              <Choice key={r.value} label={r.label} on={value?.value === r.value} onPick={() => pick(r.value)} />
            ))}
          </div>
        );
      }}
    </Popover>
  );
}

export function CurrencyFilter({ currencies, value, onChange }: { currencies: string[]; value: string; onChange: (v: string) => void }) {
  return (
    <Popover
      label={`Currency: ${value}`}
      className="dash-pill"
      panelLabel="Currency"
      panelClass="dash-pop"
      trigger={
        <>
          <span className="t">{value}</span>
          <Icon k="chev" size={15} />
        </>
      }
    >
      {(close) => (
        <div role="radiogroup" aria-label="Currency" onKeyDown={moveRows}>
          {currencies.map((c) => (
            <Choice
              key={c}
              label={c}
              on={c === value}
              onPick={() => {
                close();
                onChange(c);
              }}
            />
          ))}
        </div>
      )}
    </Popover>
  );
}

export function DateFilter({
  period,
  months,
  coverage,
  onChange,
}: {
  period: { start: string; end: string } | null;
  months: Period[];
  coverage: Coverage | null;
  onChange: (start: string, end: string) => void;
}) {
  const label = period ? rangeText(period.start, period.end) : "Choose dates";
  return (
    <Popover
      label={`Dates: ${label}`}
      className="dash-pill"
      panelLabel="Dates"
      panelClass="dash-pop dates"
      trigger={
        <>
          <Icon k="day" size={17} />
          <span className="t">{label}</span>
          <Icon k="chev" size={15} />
        </>
      }
    >
      {(close) => (
        <DatePanel
          period={period}
          months={months}
          coverage={coverage}
          onPick={(start, end) => {
            close();
            onChange(start, end);
          }}
        />
      )}
    </Popover>
  );
}

function DatePanel({
  period,
  months,
  coverage,
  onPick,
}: {
  period: { start: string; end: string } | null;
  months: Period[];
  coverage: Coverage | null;
  onPick: (start: string, end: string) => void;
}) {
  const [start, setStart] = useState(period?.start ?? "");
  const [end, setEnd] = useState(period?.end ?? "");
  const [tried, setTried] = useState(false);
  const problem = rangeProblem(start, end, coverage);
  return (
    <div onKeyDown={(e) => !(e.target instanceof HTMLInputElement) && moveRows(e)}>
      {months.length ? (
        <>
          <p className="cap">Complete months</p>
          <div className="months" role="radiogroup" aria-label="Complete months">
            {months.map((m) => (
              <Choice key={m.start} label={m.label} on={m.start === period?.start && m.end === period.end} onPick={() => onPick(m.start, m.end)} />
            ))}
          </div>
        </>
      ) : null}
      <p className="cap">Custom range</p>
      <form
        noValidate
        onSubmit={(e) => {
          e.preventDefault();
          setTried(true);
          if (!problem) onPick(start, end);
        }}
      >
        <label>
          From
          <input type="date" value={start} min={coverage?.first} max={coverage?.last} onChange={(e) => setStart(e.target.value)} />
        </label>
        <label>
          To
          <input type="date" value={end} min={coverage?.first} max={coverage?.last} onChange={(e) => setEnd(e.target.value)} />
        </label>
        <button type="submit" className="btn p sm">
          Apply
        </button>
      </form>
      {tried && problem ? (
        <p className="dash-note crit" role="alert">
          {problem}
        </p>
      ) : null}
    </div>
  );
}
