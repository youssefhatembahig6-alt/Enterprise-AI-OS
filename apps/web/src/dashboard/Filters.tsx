import { useSalesLocale } from "../useSalesLocale";
/** The Sales overview controls: region, currency (only when there are several) and dates.
 * Options come from the data this account may read; nothing is offered that the server
 * did not list. */
import { useState } from "react";
import { rangeProblem, rangeText, type Coverage, type Period, type Region } from "../dashboard";
import { moveRows } from "../shell/moveRows";
import { Popover } from "../shell/Popover";
import { Icon } from "../shell/ui";

function Choice({ label, on, onPick }: { label: string; on: boolean; onPick: () => void }) {
  const { t, language } = useSalesLocale();
  return (
    <button type="button" role="radio" aria-checked={on} data-row data-autofocus={on || undefined} {...language} className="dash-opt" onClick={onPick}>
      <span>{t(label)}</span>
      {on ? <Icon k="check" size={15} /> : null}
    </button>
  );
}

export function RegionFilter({ regions, value, onChange }: { regions: Region[]; value: Region | null; onChange: (v: string | null) => void }) {
  const { t, language } = useSalesLocale();
  const label = value?.label ?? t("All regions");
  return (
    <Popover
      label={`${t("Region")}: ${t(label)}`}
      className="dash-pill"
      panelLabel={t("Region")}
      panelClass="dash-pop"
      trigger={
        <>
          <span className="t">{t(label)}</span>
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
          <div {...language} role="radiogroup" aria-label={t("Region")} onKeyDown={moveRows}>
            <Choice label={t("All regions")} on={!value} onPick={() => pick(null)} />
            {regions.map((r) => (
              <Choice key={r.value} label={t(r.label)} on={value?.value === r.value} onPick={() => pick(r.value)} />
            ))}
          </div>
        );
      }}
    </Popover>
  );
}

export function CurrencyFilter({ currencies, value, onChange }: { currencies: string[]; value: string; onChange: (v: string) => void }) {
  const { t, language } = useSalesLocale();
  return (
    <Popover
      label={`${t("Currency")}: ${value}`}
      className="dash-pill"
      panelLabel={t("Currency")}
      panelClass="dash-pop"
      trigger={
        <>
          <span className="t">{value}</span>
          <Icon k="chev" size={15} />
        </>
      }
    >
      {(close) => (
        <div {...language} role="radiogroup" aria-label={t("Currency")} onKeyDown={moveRows}>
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
  const { t } = useSalesLocale();
  const label = period ? rangeText(period.start, period.end) : t("Choose dates");
  return (
    <Popover
      label={`${t("Dates")}: ${t(label)}`}
      className="dash-pill"
      panelLabel={t("Dates")}
      panelClass="dash-pop dates"
      trigger={
        <>
          <Icon k="day" size={17} />
          <span className="t">{t(label)}</span>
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
  const { t, language } = useSalesLocale();
  const [start, setStart] = useState(period?.start ?? "");
  const [end, setEnd] = useState(period?.end ?? "");
  const [tried, setTried] = useState(false);
  const problem = rangeProblem(start, end, coverage);
  return (
    <div {...language} onKeyDown={(e) => !(e.target instanceof HTMLInputElement) && moveRows(e)}>
      {months.length ? (
        <>
          <p className="cap">{t("Complete months")}</p>
          <div className="months" role="radiogroup" aria-label={t("Complete months")}>
            {months.map((m) => (
              <Choice key={m.start} label={t(m.label)} on={m.start === period?.start && m.end === period.end} onPick={() => onPick(m.start, m.end)} />
            ))}
          </div>
        </>
      ) : null}
      <p className="cap">{t("Custom range")}</p>
      <form
        noValidate
        onSubmit={(e) => {
          e.preventDefault();
          setTried(true);
          if (!problem) onPick(start, end);
        }}
      >
        <label>
          {t("From")}
          <input type="date" value={start} min={coverage?.first} max={coverage?.last} onChange={(e) => setStart(e.target.value)} />
        </label>
        <label>
          {t("To")}
          <input type="date" value={end} min={coverage?.first} max={coverage?.last} onChange={(e) => setEnd(e.target.value)} />
        </label>
        <button type="submit" className="btn p sm">
          {t("Apply")}
        </button>
      </form>
      {tried && problem ? (
        <p className="dash-note crit" role="alert">
          {t(problem)}
        </p>
      ) : null}
    </div>
  );
}
