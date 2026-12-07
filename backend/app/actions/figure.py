"""The data figure of a verified sales report PDF (Matplotlib, headless).

The figure is drawn only from the published result's table: bar lengths come from the
numeric cell ``value`` and every figure printed on the chart is the cell's own ``display``
string, so a label can never differ from the table. Only periods present in the table
are plotted. Order count stays in the table (a count, not money).

* One period: a horizontal stacked bar of net sales and tax, with gross sales printed
  as the total. If net + tax does not equal gross exactly, or a value is negative, the
  three amounts are drawn as separate bars instead, so the stack never implies a total
  the table does not show.
* Two or more periods: grouped bars comparing net and gross sales across the periods.
* A planned analysis (``result["chart"]``): the bars, line, bars with a line, grouped bars or
  pie that its plan chose. Its labels are short forms of the cell values (80.9M); the exact
  figures are in the table beside it.
"""

from __future__ import annotations

import io
import threading
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

import matplotlib

matplotlib.use("Agg")  # headless: never a display or GUI toolkit

from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter

FONT_FAMILY = ["Noto Sans", "Noto Sans Arabic", "DejaVu Sans"]
NET, TAX, GROSS = "net_sales", "tax_amount", "gross_sales"
PLOTTED = (NET, TAX, GROSS)
# Colour-blind safe pair (Okabe-Ito blue and orange) with a neutral for the total.
NET_COLOUR, TAX_COLOUR, GROSS_COLOUR = "#0072B2", "#E69F00", "#555555"
PERIOD_COLOURS = ("#0072B2", "#E69F00", "#009E73", "#CC79A7", "#56B4E9", "#D55E00")
# Figures are built with the object API (no pyplot state). Matplotlib's rcParams and font
# cache are still process-wide, so one figure is drawn at a time.
_DRAW_LOCK = threading.Lock()


class FigureUnavailable(Exception):
    """The table does not hold the money columns a figure needs."""


@dataclass(frozen=True, slots=True)
class Bar:
    """One plotted amount: the numeric value and the exact label from the table."""

    period: str
    column: str
    value: Decimal
    display: str


@dataclass(frozen=True, slots=True)
class FigureSpec:
    kind: str  # "single_stacked" | "single_separate" | "comparison"
    periods: tuple[str, ...]
    currency: str
    bars: tuple[Bar, ...]
    all_zero: bool
    caption: str
    names: dict[str, str]  # column key -> the table's own column label

    def labels(self) -> list[str]:
        """Every amount label printed on the chart, in drawing order."""

        return [b.display for b in self.bars]


@dataclass(frozen=True, slots=True)
class RenderedFigure:
    spec: FigureSpec
    png: bytes


def _number(value: Any) -> Decimal:
    if isinstance(value, bool):
        raise FigureUnavailable("not a number")
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise FigureUnavailable("not a number") from exc
    if not number.is_finite():
        raise FigureUnavailable("not finite")
    return number


def period_labels(result: dict[str, Any]) -> list[str]:
    rows = result["table"]["rows"]
    labels = result["table"].get("row_labels")
    if labels:
        return [str(x) for x in labels]
    period = result.get("period") or {}
    return [str(period.get("label") or "Reported period")] * len(rows)


def build_spec(result: dict[str, Any], figure_number: int = 1) -> FigureSpec:
    try:
        rows = result["table"]["rows"]
        currency = str(result["definition"]["currency"])
    except (KeyError, TypeError) as exc:
        raise FigureUnavailable("no table") from exc
    periods = period_labels(result)
    if not rows or len(periods) != len(rows):
        raise FigureUnavailable("no rows")
    names = {
        str(c.get("key")): str(c.get("label") or c.get("key"))
        for c in result["table"].get("columns") or []
    }
    cells: list[dict[str, Bar]] = []
    for period, row in zip(periods, rows, strict=True):
        found = {
            c["column"]: Bar(period, c["column"], _number(c["value"]), str(c["display"]))
            for c in row
            if c.get("column") in PLOTTED
        }
        if set(found) != set(PLOTTED):
            raise FigureUnavailable("missing money columns")
        cells.append(found)

    values = [b.value for row in cells for b in row.values()]
    all_zero = all(v == 0 for v in values)
    n = figure_number
    if len(cells) == 1:
        row = cells[0]
        period = periods[0]
        stackable = (
            row[NET].value >= 0
            and row[TAX].value >= 0
            and row[NET].value + row[TAX].value == row[GROSS].value
        )
        if stackable:
            caption = f"Figure {n}. Net sales and tax, {period} ({currency}). " + (
                f"All amounts are zero (gross sales {row[GROSS].display})."
                if all_zero
                else f"The full bar is gross sales: {row[GROSS].display}."
            )
            return FigureSpec(
                "single_stacked",
                (period,),
                currency,
                (row[NET], row[TAX], row[GROSS]),
                all_zero,
                caption,
                names,
            )
        caption = (
            f"Figure {n}. Net sales, tax and gross sales, {period} ({currency}). "
            "Shown as separate bars because the amounts do not form a simple stack."
        )
        return FigureSpec(
            "single_separate",
            (period,),
            currency,
            (row[NET], row[TAX], row[GROSS]),
            all_zero,
            caption,
            names,
        )
    listed = ", ".join(periods[:-1]) + f" and {periods[-1]}"
    caption = f"Figure {n}. Net and gross sales, {listed} ({currency})." + (
        " All amounts are zero." if all_zero else ""
    )
    bars = tuple(row[c] for c in (NET, GROSS) for row in cells)
    return FigureSpec("comparison", tuple(periods), currency, bars, all_zero, caption, names)


def _axis_formatter() -> FuncFormatter:
    def fmt(x: float, _pos: int) -> str:
        return f"{x:,.0f}"

    return FuncFormatter(fmt)


def _style(fig: Figure) -> None:
    fig.patch.set_facecolor("white")
    for ax in fig.axes:
        ax.spines[["top", "right"]].set_visible(False)
        ax.tick_params(labelsize=8.5, colors="#333333")
        ax.grid(axis="x" if ax.get_ylabel() == "" else "y", color="#e3e3e3", linewidth=0.6)
        ax.set_axisbelow(True)


def _zero_note(ax: Any) -> None:
    ax.text(
        0.5,
        0.5,
        "All plotted amounts are zero for this report.",
        transform=ax.transAxes,
        ha="center",
        va="center",
        fontsize=10,
        color="#333333",
        bbox={"boxstyle": "round,pad=0.5", "fc": "#f6f6f6", "ec": "#bbbbbb"},
    )


def _draw_single_stacked(spec: FigureSpec) -> Figure:
    net, tax, gross = spec.bars
    fig = Figure(figsize=(7.2, 2.3), dpi=200)
    ax = fig.subplots()
    y = [0]
    ax.barh(y, [float(net.value)], color=NET_COLOUR, height=0.5, label=spec.names.get(NET, NET))
    ax.barh(
        y,
        [float(tax.value)],
        left=[float(net.value)],
        color=TAX_COLOUR,
        height=0.5,
        label=spec.names.get(TAX, TAX),
    )
    ax.set_yticks(y, [spec.periods[0]])
    ax.set_xlabel(f"Amount ({spec.currency})", fontsize=9)
    ax.xaxis.set_major_formatter(_axis_formatter())
    total = float(gross.value)
    ax.set_xlim(0, total * 1.02 if total > 0 else 1)
    ax.set_ylim(-0.75, 1.05)
    if spec.all_zero:
        ax.set_xticks([0])
        _zero_note(ax)
    else:
        if net.value > 0:
            ax.text(
                float(net.value) / 2,
                0,
                net.display,
                ha="center",
                va="center",
                color="white",
                fontsize=8,
                fontweight="bold",
            )
        # The tax slice is usually thin: label it beneath the bar.
        ax.annotate(
            f"{spec.names.get(TAX, TAX)}: {tax.display}",
            xy=(float(net.value) + float(tax.value) / 2, -0.25),
            xytext=(float(net.value) + float(tax.value) / 2, -0.55),
            ha="right" if net.value > tax.value else "left",
            va="center",
            fontsize=8,
            color="#333333",
            arrowprops={"arrowstyle": "-", "color": "#777777", "lw": 0.7},
        )
        ax.annotate(
            f"{spec.names.get(GROSS, GROSS)} = total: {gross.display}",
            xy=(total, 0.25),
            xytext=(total, 0.62),
            ha="right",
            va="bottom",
            fontsize=8.5,
            fontweight="bold",
            color="#222222",
            arrowprops={"arrowstyle": "-", "color": GROSS_COLOUR, "lw": 0.8},
        )
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncol=2, frameon=False, fontsize=8)
    _style(fig)
    fig.tight_layout()
    return fig


def _draw_single_separate(spec: FigureSpec) -> Figure:
    fig = Figure(figsize=(7.2, 2.6), dpi=200)
    ax = fig.subplots()
    names = [spec.names.get(c, c) for c in (NET, TAX, GROSS)]
    colours = [NET_COLOUR, TAX_COLOUR, GROSS_COLOUR]
    y = list(range(len(spec.bars)))[::-1]
    values = [float(b.value) for b in spec.bars]
    ax.barh(y, values, color=colours, height=0.6)
    ax.set_yticks(y, names)
    ax.axvline(0, color="#777777", linewidth=0.8)
    ax.set_xlabel(f"Amount ({spec.currency}), {spec.periods[0]}", fontsize=9)
    ax.xaxis.set_major_formatter(_axis_formatter())
    if spec.all_zero:
        ax.set_xticks([0])
        _zero_note(ax)
    else:
        for yy, bar in zip(y, spec.bars, strict=True):
            ax.text(
                float(bar.value),
                yy,
                f" {bar.display} ",
                va="center",
                ha="left" if bar.value >= 0 else "right",
                fontsize=8,
            )
        ax.margins(x=0.35)
    _style(fig)
    fig.tight_layout()
    return fig


def _draw_comparison(spec: FigureSpec) -> Figure:
    periods = spec.periods
    metrics = [(NET, spec.names.get(NET, NET)), (GROSS, spec.names.get(GROSS, GROSS))]
    fig = Figure(figsize=(7.2, 3.4), dpi=200)
    ax = fig.subplots()
    width = 0.8 / len(periods)
    by_key = {(b.column, b.period): b for b in spec.bars}
    top = max([float(b.value) for b in spec.bars] + [0.0])
    bottom = min([float(b.value) for b in spec.bars] + [0.0])
    for i, period in enumerate(periods):
        xs = [m + (i - (len(periods) - 1) / 2) * width for m in range(len(metrics))]
        bars = [by_key[(key, period)] for key, _ in metrics]
        ax.bar(
            xs,
            [float(b.value) for b in bars],
            width=width * 0.92,
            color=PERIOD_COLOURS[i % len(PERIOD_COLOURS)],
            label=period,
        )
        if not spec.all_zero:
            for x, b in zip(xs, bars, strict=True):
                ax.text(
                    x,
                    float(b.value),
                    b.display,
                    ha="center",
                    va="bottom" if b.value >= 0 else "top",
                    fontsize=7 if len(periods) > 2 else 7.5,
                    rotation=0 if len(periods) <= 2 else 90,
                )
    ax.set_xticks(range(len(metrics)), [label for _, label in metrics])
    ax.set_ylabel(f"Amount ({spec.currency})", fontsize=9)
    ax.yaxis.set_major_formatter(_axis_formatter())
    if spec.all_zero:
        ax.set_ylim(0, 1)
        ax.set_yticks([0])
        _zero_note(ax)
    else:
        span = (top - bottom) or 1.0
        ax.set_ylim(bottom - (0.12 * span if bottom < 0 else 0), top + 0.14 * span)
    ax.axhline(0, color="#777777", linewidth=0.8)
    ax.legend(
        fontsize=8,
        frameon=False,
        loc="lower left",
        bbox_to_anchor=(0, 1.02),
        ncol=min(len(periods), 4),
    )
    _style(fig)
    fig.tight_layout()
    return fig


# -- planned analyses (app.reporting.analysis): the chart the plan chose ------------------

ANALYSIS_KINDS = ("bars", "line", "bars_line", "grouped_bars", "pie")


def compact(value: Decimal, money: bool) -> str:
    """A short chart label made from the cell's value (the table keeps the exact figure)."""

    size = abs(value)
    for limit, suffix in ((Decimal(10**9), "B"), (Decimal(10**6), "M"), (Decimal(10**3), "K")):
        if size >= limit and money:
            return f"{value / limit:,.1f}{suffix}"
    return f"{value:,.0f}" if not money or size >= 100 else f"{value:,.2f}"


def _column(result: dict[str, Any], key: str) -> tuple[list[Decimal], str, bool]:
    names = {str(c["key"]): c for c in result["table"].get("columns") or []}
    if key not in names:
        raise FigureUnavailable("chart column missing")
    values = []
    for row in result["table"]["rows"]:
        cell = next((c for c in row if c.get("column") == key), None)
        if cell is None:
            raise FigureUnavailable("chart cell missing")
        values.append(_number(cell["value"]))
    return values, str(names[key].get("label") or key), names[key].get("type") == "money"


def analysis_spec(result: dict[str, Any], figure_number: int = 1) -> FigureSpec:
    chart = result.get("chart") or {}
    kind = str(chart.get("kind"))
    if kind not in ANALYSIS_KINDS:
        raise FigureUnavailable("no chart for this analysis")
    labels = [str(x) for x in result["table"].get("row_labels") or []]
    if len(labels) != len(result["table"]["rows"]) or not labels:
        raise FigureUnavailable("no rows")
    currency = str(result["definition"]["currency"])
    values, name, money = _column(result, str(chart.get("bars")))
    bars = tuple(
        Bar(label, str(chart.get("bars")), v, compact(v, money))
        for label, v in zip(labels, values, strict=True)
    )
    line_name = ""
    if kind == "bars_line" and chart.get("line"):
        _values, line_name, _money = _column(result, str(chart["line"]))
    notes = " ".join(str(n) for n in chart.get("notes") or [])
    unit = f" ({currency})" if money else ""
    what = f"{name}{unit}" + (f" and {line_name.lower()}" if line_name else "")
    caption = f"Figure {figure_number}. {what}, {result.get('title') or ''}".rstrip(", ") + "."
    if notes:
        caption += f" {notes}"
    caption += " Exact figures are in the table."
    return FigureSpec(
        kind,
        tuple(labels),
        currency,
        bars,
        all(v == 0 for v in values),
        caption,
        {str(chart.get("bars")): name, **({str(chart["line"]): line_name} if line_name else {})},
    )


def _draw_analysis(spec: FigureSpec, result: dict[str, Any]) -> Figure:  # noqa: PLR0915
    chart = result["chart"]
    labels = list(spec.periods)
    values = [float(b.value) for b in spec.bars]
    money = spec.names.get(str(chart.get("bars")), "")
    many = len(labels) > 8
    fig = Figure(figsize=(7.2, 3.8 if not many else max(3.8, 0.28 * len(labels) + 1)), dpi=200)
    ax = fig.subplots()
    if spec.kind == "pie":
        total = sum(values) or 1.0
        wedges = ax.pie(
            values,
            colors=[PERIOD_COLOURS[i % len(PERIOD_COLOURS)] for i in range(len(values))],
            startangle=90,
            counterclock=False,
            wedgeprops={"width": 0.42, "edgecolor": "white"},
        )[0]
        ax.legend(
            wedges,
            [
                f"{name}: {b.display} ({v / total * 100:.1f}%)"
                for name, b, v in zip(labels, spec.bars, values, strict=True)
            ],
            loc="center left",
            bbox_to_anchor=(1.0, 0.5),
            frameon=False,
            fontsize=8,
        )
        ax.set_aspect("equal")
        fig.tight_layout()
        return fig
    if spec.kind == "grouped_bars":
        xs = list(dict.fromkeys(str(x) for x in chart.get("x") or []))
        series = list(dict.fromkeys(str(s) for s in chart.get("series") or []))
        if not xs or not series:
            raise FigureUnavailable("grouped bars need two splits")
        by = {
            (str(x), str(s)): b
            for x, s, b in zip(chart["x"], chart["series"], spec.bars, strict=True)
        }
        width = 0.8 / len(series)
        for i, name in enumerate(series):
            pos = [j + (i - (len(series) - 1) / 2) * width for j in range(len(xs))]
            heights = [float(by[(x, name)].value) if (x, name) in by else 0.0 for x in xs]
            ax.bar(
                pos,
                heights,
                width=width * 0.92,
                label=name,
                color=PERIOD_COLOURS[i % len(PERIOD_COLOURS)],
            )
        ax.set_xticks(
            range(len(xs)),
            xs,
            rotation=30 if len(xs) > 5 else 0,
            ha="right" if len(xs) > 5 else "center",
        )
        ax.legend(
            fontsize=8,
            frameon=False,
            loc="lower left",
            bbox_to_anchor=(0, 1.02),
            ncol=min(len(series), 5),
        )
    elif many and spec.kind == "bars":
        y = list(range(len(labels)))[::-1]
        ax.barh(y, values, color=NET_COLOUR, height=0.65)
        ax.set_yticks(y, labels, fontsize=7.5)
        for yy, b in zip(y, spec.bars, strict=True):
            ax.text(float(b.value), yy, f" {b.display}", va="center", fontsize=7)
        ax.xaxis.set_major_formatter(_axis_formatter())
        ax.margins(x=0.15)
    else:
        x = list(range(len(labels)))
        if spec.kind == "line":
            ax.plot(x, values, color=NET_COLOUR, marker="o", linewidth=2)
        else:
            ax.bar(x, values, color=NET_COLOUR, width=0.6, label=money)
        for xx, b in zip(x, spec.bars, strict=True):
            ax.annotate(
                b.display,
                (xx, float(b.value)),
                textcoords="offset points",
                xytext=(0, 4),
                ha="center",
                fontsize=7.5,
            )
        ax.set_xticks(
            x,
            labels,
            rotation=30 if len(labels) > 6 else 0,
            ha="right" if len(labels) > 6 else "center",
            fontsize=8,
        )
        if spec.kind == "bars_line" and chart.get("line"):
            counts, line_name, _money = _column(result, str(chart["line"]))
            right = ax.twinx()
            right.plot(
                x,
                [float(c) for c in counts],
                color=TAX_COLOUR,
                marker="o",
                linewidth=2,
                label=line_name,
            )
            for xx, c in zip(x, counts, strict=True):
                right.annotate(
                    f"{int(c):,}",
                    (xx, float(c)),
                    textcoords="offset points",
                    xytext=(0, 6),
                    ha="center",
                    fontsize=7,
                    color="#8a5a00",
                )
            right.set_ylim(0, max(float(c) for c in counts) * 1.25 or 1)
            right.spines[["top"]].set_visible(False)
            right.tick_params(labelsize=8, colors="#8a5a00")
            handles = ax.get_legend_handles_labels()[0] + right.get_legend_handles_labels()[0]
            ax.legend(
                handles,
                [money, line_name],
                fontsize=8,
                frameon=False,
                loc="lower left",
                bbox_to_anchor=(0, 1.02),
                ncol=2,
            )
        top = max([*values, 0.0])
        ax.set_ylim(min([*values, 0.0]), top * 1.15 if top > 0 else 1)
        ax.yaxis.set_major_formatter(_axis_formatter())
    if spec.kind != "pie" and not many:
        ax.set_ylabel(money, fontsize=9)
    _style(fig)
    fig.tight_layout()
    return fig


def charted(result: dict[str, Any]) -> dict[str, Any]:
    """The rows a figure draws: an analysis's whole-period total row stays in the table only
    (a total drawn next to its parts would dwarf them)."""

    chart = result.get("chart") or {}
    table = result.get("table") or {}
    rows, shown = table.get("rows") or [], chart.get("groups")
    if not isinstance(shown, int) or isinstance(shown, bool) or not 0 < shown < len(rows):
        return result
    labels = list(table.get("row_labels") or [])[:shown]
    return {**result, "table": {**table, "rows": rows[:shown], "row_labels": labels}}


def render_figure(result: dict[str, Any], figure_number: int = 1) -> RenderedFigure:
    result = charted(result)
    planned = (result.get("chart") or {}).get("kind") in ANALYSIS_KINDS
    spec = analysis_spec(result, figure_number) if planned else build_spec(result, figure_number)
    with _DRAW_LOCK, matplotlib.rc_context({"font.family": FONT_FAMILY}):
        if planned:
            fig = _draw_analysis(spec, result)
        elif spec.kind == "single_stacked":
            fig = _draw_single_stacked(spec)
        elif spec.kind == "single_separate":
            fig = _draw_single_separate(spec)
        else:
            fig = _draw_comparison(spec)
        buffer = io.BytesIO()
        # No timestamp or software metadata: the same result draws the same bytes.
        fig.savefig(buffer, format="png", metadata={"Software": None})
    return RenderedFigure(spec, buffer.getvalue())
