import { useSalesLocale } from "../useSalesLocale";
/**
 * Net sales over time: this period as a line with a faint fill, the comparison period as a
 * dashed muted line aligned by day of the period. Pointing at the chart, or the arrow keys,
 * shows both real dates and exact amounts; the same data is available as a table.
 */
import { useId, useLayoutEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import {
  areaPath,
  axisLabel,
  axisTicks,
  dateTicks,
  exact,
  linePath,
  lineRuns,
  nearest,
  pointX,
  rangeText,
  type Point,
  type Series,
} from "../dashboard";

const HEIGHT = 206;

function when(start: string | null, end: string | null): string {
  return start && end ? rangeText(start, end) : "";
}

function Amount({ value, currency, orders }: { value: string | null; currency: string; orders?: number | null }) {
  const { ar, t } = useSalesLocale();
  if (value === null) return <>{t("No data")}</>;
  return (
    <>
      {currency} {exact(value)}
      {orders != null ? <small> · {ar ? `${orders} طلب` : orders === 1 ? "1 order" : `${orders} orders`}</small> : null}
    </>
  );
}

export function SalesChart({
  series,
  currency,
  current,
  previous,
}: {
  series: Series;
  currency: string;
  /** Legend names, e.g. June and May. */
  current: string;
  previous: string | null;
}) {
  const { t } = useSalesLocale();
  const [table, setTable] = useState(false);
  const { points } = series;
  return (
    <>
      <div className="dash-ph">
        <div>
          <h2>{t(series.title)}</h2>
          <span className="sub">{currency}</span>
        </div>
        <span className="grow" />
        <ul className="dash-legend" aria-label={t("Legend")}>
          <li>
            <i className="now" aria-hidden /> {current}
          </li>
          {previous ? (
            <li>
              <i className="then" aria-hidden /> {previous}
            </li>
          ) : null}
        </ul>
        <button type="button" className="linklike small" aria-pressed={table} onClick={() => setTable((t) => !t)}>
          {table ? t("Chart") : t("Table")}
        </button>
      </div>
      {table ? (
        <div className="tw dash-data" tabIndex={0} role="region" aria-label={`${t(series.title)}, table`}>
          <table>
            <thead>
              <tr>
                <th scope="col">{series.grain === "week" ? t("Week") : t("Date")}</th>
                <th scope="col" className="n">{current}</th>
                {previous ? <th scope="col">{t("Compared with")}</th> : null}
                {previous ? <th scope="col" className="n">{previous}</th> : null}
              </tr>
            </thead>
            <tbody>
              {points.map((p, i) => (
                <tr key={i}>
                  <td>{t(when(p.start, p.end)) || "—"}</td>
                  <td className="n">{p.value === null ? "—" : exact(p.value)}</td>
                  {previous ? <td>{t(when(p.previous_start, p.previous_end)) || "—"}</td> : null}
                  {previous ? <td className="n">{p.previous === null ? "—" : exact(p.previous)}</td> : null}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <Plot points={points} title={t(series.title)} currency={currency} current={current} previous={previous} />
      )}
    </>
  );
}

function Plot({
  points,
  title,
  currency,
  current,
  previous,
}: {
  points: Point[];
  title: string;
  currency: string;
  current: string;
  previous: string | null;
}) {
  const { ar, t } = useSalesLocale();
  const box = useRef<HTMLDivElement>(null);
  const fill = useId();
  const [width, setWidth] = useState(0);
  const [at, setAt] = useState<number | null>(null);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const measure = () => setWidth(el.clientWidth);
    measure();
    const seen = new ResizeObserver(measure);
    seen.observe(el);
    return () => seen.disconnect();
  }, []);

  const top = Math.max(0, ...points.flatMap((p) => [Number(p.value ?? 0), Number(p.previous ?? 0)]));
  const ticks = axisTicks(top);
  const max = ticks[ticks.length - 1] ?? 1;
  const plot = { left: 46, right: Math.max(60, width - 14), top: 10, bottom: HEIGHT - 26 };
  const y = (v: number) => plot.bottom - (v / max) * (plot.bottom - plot.top);
  const now = lineRuns(points.map((p) => p.value), max, plot);
  const then = previous ? lineRuns(points.map((p) => p.previous), max, plot) : [];
  const dated = points.filter((p) => p.start !== null).length;
  const shown = dateTicks(dated, Math.floor((plot.right - plot.left) / 84));
  const chosen = at === null ? null : points[at];
  const x = at === null ? 0 : pointX(at, points.length, plot);

  const move = (e: PointerEvent<SVGSVGElement>) =>
    setAt(nearest(e.clientX - e.currentTarget.getBoundingClientRect().left, points.length, plot));
  const key = (e: KeyboardEvent) => {
    const last = points.length - 1;
    const to = { ArrowLeft: (at ?? last + 1) - 1, ArrowRight: (at ?? -1) + 1, Home: 0, End: last }[e.key];
    if (e.key === "Escape" && at !== null) {
      e.stopPropagation();
      setAt(null);
    }
    if (to === undefined) return;
    e.preventDefault();
    setAt(Math.max(0, Math.min(last, to)));
  };

  return (
    // The plot always reads left to right, as the dates do.
    <div className="dash-plot" ref={box} dir="ltr">
      {width > 0 ? (
        <svg
          width={width}
          height={HEIGHT}
          role="img"
          tabIndex={0}
          aria-label={ar ? `${title}، ${current}. استخدم مفاتيح الأسهم لقراءة القيم أو افتح الجدول.` : `${title}, ${current}${previous ? ` with ${previous} for comparison` : ""}. Use the arrow keys to read each value, or open the table.`}
          onPointerMove={move}
          onPointerDown={move}
          onPointerLeave={() => setAt(null)}
          onKeyDown={key}
          onBlur={() => setAt(null)}
        >
          <defs>
            <linearGradient id={fill} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0" className="fill-a" />
              <stop offset="1" className="fill-b" />
            </linearGradient>
          </defs>
          {ticks.map((t) => (
            <g key={t}>
              <line className={t === 0 ? "axis" : "grid"} x1={plot.left} x2={plot.right} y1={y(t)} y2={y(t)} />
              <text className="tick" x={plot.left - 10} y={y(t) + 4} textAnchor="end">
                {axisLabel(t)}
              </text>
            </g>
          ))}
          {shown.map((i) => (
            <text
              key={i}
              className="tick"
              x={pointX(i, points.length, plot)}
              y={HEIGHT - 8}
              textAnchor={points.length === 1 ? "middle" : i === 0 ? "start" : i === points.length - 1 ? "end" : "middle"}
            >
              {t(points[i]?.label ?? "")}
            </text>
          ))}
          {now.map((run, i) => (
            <path key={`a${i}`} d={areaPath(run, plot.bottom)} fill={`url(#${fill})`} />
          ))}
          {then.map((run, i) => (
            <path key={`p${i}`} className="then" d={linePath(run)} />
          ))}
          {now.map((run, i) =>
            run.length === 1 && run[0] ? (
              <circle key={`n${i}`} className="dot" cx={run[0].x} cy={run[0].y} r={4} />
            ) : (
              <path key={`n${i}`} className="now" d={linePath(run)} />
            ),
          )}
          {chosen ? (
            <g>
              <line className="cross" x1={x} x2={x} y1={plot.top} y2={plot.bottom} />
              {previous && chosen.previous !== null ? <circle className="dot then" cx={x} cy={y(Number(chosen.previous))} r={4} /> : null}
              {chosen.value !== null ? <circle className="dot" cx={x} cy={y(Number(chosen.value))} r={4.5} /> : null}
            </g>
          ) : null}
        </svg>
      ) : null}
      {chosen ? (
        <div className={`dash-tip${x > width / 2 ? " left" : ""}`} style={{ left: x }} role="status">
          <div>
            <i className="now" aria-hidden />
            <span>{t(when(chosen.start, chosen.end)) || `No such day in ${current}`}</span>
            <b>{chosen.start ? <Amount value={chosen.value} currency={currency} orders={chosen.orders} /> : null}</b>
          </div>
          {previous ? (
            <div>
              <i className="then" aria-hidden />
              <span>{t(when(chosen.previous_start, chosen.previous_end)) || `No such day in ${previous}`}</span>
              <b>{chosen.previous_start ? <Amount value={chosen.previous} currency={currency} /> : null}</b>
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
