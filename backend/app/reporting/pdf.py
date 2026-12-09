from __future__ import annotations

import uuid
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.database.base import utcnow
from app.datasets.profiler import is_currency_like
from app.forecasting import decisions
from app.forecasting.decisions import GRADE_MEANING, Decision, Grade
from app.forecasting.drivers import PERIOD_WORDS
from app.forecasting.frequency import comparison_window
from app.forecasting.metrics import accuracy_from_wmape, intervals_held
from app.models.entities import ForecastRun
from app.models.enums import MeasureAggregation
from app.reporting.charts import ForecastChart, PlanBand, RiskChart, ScoreChart
from app.reporting.palette import (
    ACCENT,
    BAND,
    CHIP,
    COMMIT,
    FAINT,
    INK,
    MUTED,
    PREPARE,
    RULE,
)

if TYPE_CHECKING:
    from app.reporting.combined import CombinedMeasure, CombinedReport

TOP_LINE = "Total"

RISK_BARS = 12
CHART_HEIGHT = 46 * mm
PLAN_HEIGHT = 26 * mm
MAX_ACTIONS = 4

DIRECTIONAL_SHARE = 0.5

MARGIN = 16 * mm

SIDE_BY_SIDE = 3
HEADER_CHARS = 18


def _styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()["Normal"]
    return {
        "title": ParagraphStyle(
            "title", parent=base, fontName="Helvetica-Bold", fontSize=17, leading=21, textColor=INK
        ),
        "subtitle": ParagraphStyle(
            "subtitle", parent=base, fontSize=9, leading=13, textColor=FAINT, spaceAfter=10
        ),
        "section": ParagraphStyle(
            "section",
            parent=base,
            fontName="Helvetica-Bold",
            fontSize=7.5,
            leading=11,
            textColor=MUTED,
            spaceBefore=14,
            spaceAfter=5,
            alignment=TA_LEFT,
        ),
        "body": ParagraphStyle("body", parent=base, fontSize=8.5, leading=12, textColor=MUTED),
        "lede": ParagraphStyle("lede", parent=base, fontSize=10, leading=14, textColor=INK),
        "action": ParagraphStyle(
            "action", parent=base, fontName="Helvetica-Bold", fontSize=9, leading=12, textColor=INK
        ),
        "actionWhy": ParagraphStyle(
            "actionWhy", parent=base, fontSize=8, leading=11, textColor=MUTED, spaceBefore=1.5
        ),
        "rank": ParagraphStyle(
            "rank",
            parent=base,
            fontName="Helvetica-Bold",
            fontSize=9,
            leading=12,
            textColor=FAINT,
        ),
        "cell": ParagraphStyle("cell", parent=base, fontSize=8, leading=10.5, textColor=INK),
        "cellRight": ParagraphStyle(
            "cellRight", parent=base, fontSize=8, leading=10.5, textColor=INK, alignment=TA_RIGHT
        ),
    }


WRAP_OVER = 24


def _number(value: Any, digits: int = 0) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):,.{digits}f}"
    except (TypeError, ValueError):
        return str(value)


def _magnitude(value: Any) -> str:
    if value is None:
        return "—"
    try:
        magnitude = abs(float(value))
    except (TypeError, ValueError):
        return str(value)
    if magnitude >= 100:
        return _number(value, 0)
    if magnitude >= 1:
        return _number(value, 1)
    return _number(value, 3)


def _percent(value: Any, digits: int = 1) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):.{digits}f}%"
    except (TypeError, ValueError):
        return str(value)


def _signed(value: Any) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):+.1f}%"
    except (TypeError, ValueError):
        return str(value)


def _leading(run: ForecastRun) -> str:
    columns = run.leading_columns or []
    if not columns:
        return "the target's own history only"

    singular, plural = PERIOD_WORDS.get(run.frequency, ("period", "periods"))
    parts = []
    for column in columns:
        lag = int(column.get("lag", 0))
        parts.append(
            f"{column.get('name', '?')} from {lag} {singular if lag == 1 else plural} earlier"
        )
    return "; ".join(parts)


def _when(value: date | None) -> str:
    return value.isoformat() if value else "—"


def _table(
    header: list[str],
    body: list[list[str]],
    widths: list[float],
    style: dict[str, ParagraphStyle] | None = None,
) -> Table:
    if style is not None:
        body = [
            [
                Paragraph(cell, style["cell"] if column == 0 else style["cellRight"])
                if column == 0 or len(cell) > WRAP_OVER
                else cell
                for column, cell in enumerate(row)
            ]
            for row in body
        ]

    table = Table([header, *body], colWidths=widths, repeatRows=1, hAlign="LEFT")
    table.setStyle(
        TableStyle(
            [
                ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 7.5),
                ("TEXTCOLOR", (0, 0), (-1, 0), MUTED),
                ("FONT", (0, 1), (-1, -1), "Helvetica", 8),
                ("TEXTCOLOR", (0, 1), (-1, -1), INK),
                ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LINEBELOW", (0, 0), (-1, 0), 0.6, RULE),
                ("LINEBELOW", (0, 1), (-1, -2), 0.3, RULE),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, BAND]),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    return table


def _chrome(canvas: Any, document: Any, run_name: str, footnote: str) -> None:
    canvas.saveState()
    width, height = A4

    canvas.setStrokeColor(ACCENT)
    canvas.setLineWidth(2.0)
    canvas.line(MARGIN, height - 10 * mm, MARGIN + 14 * mm, height - 10 * mm)

    canvas.setStrokeColor(RULE)
    canvas.setLineWidth(0.5)
    canvas.line(MARGIN, 12 * mm, width - MARGIN, 12 * mm)

    canvas.setFont("Helvetica", 7)
    canvas.setFillColor(FAINT)
    canvas.drawString(MARGIN, 8 * mm, run_name[:70])
    if footnote:
        canvas.drawCentredString(width / 2, 8 * mm, footnote)
    canvas.drawRightString(width - MARGIN, 8 * mm, f"Page {document.page}")
    canvas.restoreState()


def build(
    path: Path,
    run: ForecastRun,
    rows: list[dict[str, Any]],
    sheets: dict[str, list[dict[str, Any]]],
    *,
    max_rows: int,
) -> None:
    style = _styles()
    width = A4[0] - 2 * MARGIN
    story: list[Any] = []

    currency = is_currency_like(run.target_column)
    unit = f"{run.target_column}{' (currency)' if currency else ''}"

    story.append(Paragraph(run.name, style["title"]))
    story.append(
        Paragraph(
            f"{run.frequency.value.title()} · {run.horizon} periods ahead · "
            f"generated {utcnow():%d %b %Y %H:%M} UTC",
            style["subtitle"],
        )
    )

    decision = _decision_for(run, rows, sheets)
    if decision is not None:
        story.extend(_decision_section(decision, run, width, currency, style))

    chart = _forecast_chart(rows, run, width, currency)
    if chart is not None:
        story.append(Paragraph("THE FORECAST", style["section"]))
        story.append(
            Paragraph(
                f"History to {_when(run.history_end)}, then {run.horizon} "
                f"{'period' if run.horizon == 1 else 'periods'} ahead. The band is the "
                f"{run.confidence_level * 100:.0f}% interval: the forecast is one line "
                "through it, not a promise.",
                style["body"],
            )
        )
        story.append(Spacer(1, 5))
        story.append(chart)
        story.append(Spacer(1, 10))
    story.extend(_scorecard_section(run, rows, width, currency, style))
    story.extend(_lineage_section(sheets.get("lineage") or [], width, style))

    metrics = sheets.get("metrics") or []
    if metrics:
        story.append(Paragraph("MEASURED ACCURACY", style["section"]))
        story.append(
            Paragraph(
                "Every figure below comes from backtesting: the model was refitted on earlier "
                "windows and scored against periods it had not seen — what the method can be "
                "expected to do, rather than what this forecast turned out to do.",
                style["body"],
            )
        )
        story.append(Spacer(1, 5))
        story.append(
            _table(
                ["Metric", "Value", "Previous run"],
                [
                    [
                        _humanise(m["name"]),
                        _percent(m["value"]) if m["unit"] == "percent" else _number(m["value"], 2),
                        (
                            _percent(m["previous_value"])
                            if m["unit"] == "percent"
                            else _number(m["previous_value"], 2)
                        ),
                    ]
                    for m in metrics
                ],
                [width - 68 * mm, 34 * mm, 34 * mm],
                style,
            )
        )

    series = sheets.get("series") or []
    if series:
        shown = series[:max_rows]
        concentration = decision.concentration if decision is not None else None
        story.append(
            KeepTogether(
                [
                    Paragraph("SERIES AT RISK", style["section"]),
                    Paragraph(
                        "Forecast multiplied by the error measured on that series — the ones "
                        "worth a week's attention, largest first. A series with no measured "
                        "error was apportioned from its parent rather than fitted.",
                        style["body"],
                    ),
                    Spacer(1, 6),
                    RiskChart(
                        rows=[
                            (str(row.get("series", "")), float(row.get("value_at_risk") or 0.0))
                            for row in shown
                            if row.get("value_at_risk")
                        ][:RISK_BARS],
                        width=width,
                        height=min(len(shown), RISK_BARS) * 6 * mm,
                        currency=currency,
                        cut=concentration.count if concentration is not None else None,
                    ),
                ]
            )
        )
        if len(series) > RISK_BARS:
            story.append(Spacer(1, 5))
            story.append(
                Paragraph(
                    f"The {RISK_BARS} largest of {len(series):,} series. Every series, with "
                    "its forecast and measured error, is in the CSV and Excel exports.",
                    style["body"],
                )
            )

    drivers = sheets.get("drivers") or []
    if drivers:
        story.append(
            KeepTogether(
                [
                    Paragraph("WHAT IS MOVING IT", style["section"]),
                    Paragraph(
                        "Each driver's share of the movement this forecast explains, in "
                        "the measure's own units. Shares are relative to one another, not "
                        "to the total.",
                        style["body"],
                    ),
                    Spacer(1, 6),
                    _table(
                        ["Driver", "Impact", "Share", "Direction"],
                        [
                            [
                                str(row.get("driver", "")),
                                _magnitude(row.get("impact")),
                                _percent(row.get("impact_pct")),
                                str(row.get("direction") or "—"),
                            ]
                            for row in drivers[:max_rows]
                        ],
                        [width - 96 * mm, 32 * mm, 32 * mm, 32 * mm],
                        style,
                    ),
                ]
            )
        )

    story.extend(_method_section(run, unit, width, style))

    story.append(Spacer(1, 10))
    story.append(
        Paragraph(
            "<b>Where the numbers are.</b> This report is the picture. Every period, every "
            "series and every breakdown — with lower and upper bounds, best and worst case — "
            "is in the CSV and Excel exports of this same run, which are built to be opened "
            "in a spreadsheet rather than read on a page.",
            style["body"],
        )
    )

    document = SimpleDocTemplate(
        str(path),
        pagesize=A4,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=MARGIN,
        bottomMargin=20 * mm,
        title=run.name,
        author="Forecast Hub",
        subject=f"Forecast for {run.target_column}",
    )

    footnote = "" if decision is None else GRADE_MEANING[decision.grade]

    def decorate(canvas: Any, doc: Any) -> None:
        _chrome(canvas, doc, run.name, footnote)

    document.build(story, onFirstPage=decorate, onLaterPages=decorate)


def build_combined(
    path: Path,
    report: CombinedReport,
    rows: dict[uuid.UUID, list[dict[str, Any]]],
    *,
    max_rows: int,
) -> None:
    style = _styles()
    width = A4[0] - 2 * MARGIN
    included = report.included
    reference = included[0][1]
    grain = " and ".join(reference.group_by) if reference.group_by else "one overall total"

    story: list[Any] = [
        Paragraph(escape(report.title), style["title"]),
        Paragraph(
            f"{len(included)} of {len(report.measures)} measures · "
            f"{reference.frequency.value.title()} · broken down by {escape(grain)} · "
            f"generated {utcnow():%d %b %Y %H:%M} UTC",
            style["subtitle"],
        ),
        Paragraph("WHAT IS IN THIS REPORT", style["section"]),
        Paragraph(
            "Each measure keeps its own unit and its own validation. Only finished runs that "
            "share this report's time step and breakdown are combined; any other run is listed "
            "with the reason it was left out.",
            style["body"],
        ),
        Spacer(1, 5),
        _table(
            ["Measure", "In this report"],
            [
                [
                    f"<b>{escape(measure.label)}</b><br/>"
                    f"{escape(measure.run.name if measure.run is not None else 'No run')} · "
                    + escape(
                        measure.validation.summary
                        if measure.validation is not None
                        else measure.reason or "—"
                    ),
                    measure.inclusion.value.title(),
                ]
                for measure in report.measures
            ],
            [width - 34 * mm, 34 * mm],
            style,
        ),
    ]

    aligned = [
        table
        for start in range(0, len(included), SIDE_BY_SIDE)
        if (table := _side_by_side(included[start : start + SIDE_BY_SIDE], rows, width, max_rows))
        is not None
    ]
    if aligned:
        story.append(Paragraph("SIDE BY SIDE", style["section"]))
        story.append(
            Paragraph(
                "The overall total of each measure for every period ahead, aligned on the same "
                "dates. Every series and every period of history is in the CSV export.",
                style["body"],
            )
        )
        for table in aligned:
            story.extend([Spacer(1, 5), table])

    for measure, run in included:
        measure_rows = rows.get(run.id, [])
        top_line = [row for row in measure_rows if row.get("series", TOP_LINE) == TOP_LINE]
        actuals = [row for row in top_line if row.get("actual") is not None]
        ahead = [
            row
            for row in top_line
            if row.get("kind") == "forecast" and row.get("forecast") is not None
        ]

        forecasts = [float(row["forecast"]) for row in ahead]
        summed = run.aggregation is MeasureAggregation.SUM
        section: list[Any] = [
            Paragraph(escape(measure.label).upper(), style["section"]),
            Paragraph(
                f"{escape(run.name)}. History to {_when(run.history_end)}, then {run.horizon} "
                f"{'period' if run.horizon == 1 else 'periods'} ahead with a "
                f"{run.confidence_level * 100:.0f}% interval.",
                style["body"],
            ),
        ]
        chart = _forecast_chart(measure_rows, run, width, is_currency_like(run.target_column))
        if chart is not None:
            section.extend([Spacer(1, 5), chart])
        section.append(Spacer(1, 6))
        section.append(
            _table(
                ["", ""],
                [
                    ["Latest actual", _magnitude(actuals[-1]["actual"]) if actuals else "—"],
                    [
                        "Forecast over the horizon" if summed else "Average forecast ahead",
                        _magnitude(sum(forecasts) if summed else sum(forecasts) / len(forecasts))
                        if forecasts
                        else "—",
                    ],
                    [
                        "Validation",
                        measure.validation.summary if measure.validation is not None else "—",
                    ],
                ],
                [56 * mm, width - 56 * mm],
                style,
            )
        )
        story.append(KeepTogether(section))

    document = SimpleDocTemplate(
        str(path),
        pagesize=A4,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=MARGIN,
        bottomMargin=20 * mm,
        title=report.title,
        author="Forecast Hub",
        subject="Combined forecast report",
    )

    def decorate(canvas: Any, doc: Any) -> None:
        _chrome(canvas, doc, report.title, "")

    document.build(story, onFirstPage=decorate, onLaterPages=decorate)


def _side_by_side(
    chunk: list[tuple[CombinedMeasure, ForecastRun]],
    rows: dict[uuid.UUID, list[dict[str, Any]]],
    width: float,
    max_rows: int,
) -> Table | None:
    ahead: dict[uuid.UUID, dict[str, dict[str, Any]]] = {
        run.id: {
            str(row["period"]): row
            for row in rows.get(run.id, [])
            if row.get("series", TOP_LINE) == TOP_LINE and row.get("kind") == "forecast"
        }
        for _, run in chunk
    }
    periods = sorted({period for by_period in ahead.values() for period in by_period})
    if not periods:
        return None

    def clipped(text: str) -> str:
        return text if len(text) <= HEADER_CHARS else f"{text[: HEADER_CHARS - 1]}…"

    header = ["Period"]
    for measure, run in chunk:
        header.extend([clipped(measure.label), f"{run.confidence_level * 100:.0f}% range"])

    body: list[list[str]] = []
    for period in periods[:max_rows]:
        line = [period]
        for _, run in chunk:
            row = ahead[run.id].get(period)
            if row is None:
                line.extend(["—", "—"])
                continue
            bounded = row.get("lower_bound") is not None and row.get("upper_bound") is not None
            line.extend(
                [
                    _magnitude(row.get("forecast")),
                    f"{_magnitude(row['lower_bound'])} to {_magnitude(row['upper_bound'])}"
                    if bounded
                    else "—",
                ]
            )
        body.append(line)

    column = (width - 24 * mm) / (2 * len(chunk))
    return _table(header, body, [24 * mm, *([column] * (2 * len(chunk)))], _styles())


GRADE_WORD: dict[Grade, str] = {
    Grade.PLANNABLE: "PLANNABLE",
    Grade.DIRECTIONAL: "DIRECTIONAL",
    Grade.INDICATIVE: "INDICATIVE",
}


def _decision_for(
    run: ForecastRun, rows: list[dict[str, Any]], sheets: dict[str, list[dict[str, Any]]]
) -> Decision | None:
    ahead = [
        row
        for row in rows
        if row.get("series", TOP_LINE) == TOP_LINE
        and row.get("kind") == "forecast"
        and row.get("forecast") is not None
    ]
    periods = [
        decisions.Period(
            period=date.fromisoformat(str(row["period"])),
            forecast=float(row["forecast"]),
            lower=None if row.get("lower_bound") is None else float(row["lower_bound"]),
            upper=None if row.get("upper_bound") is None else float(row["upper_bound"]),
            worst=None if row.get("worst_case") is None else float(row["worst_case"]),
        )
        for row in sorted(ahead, key=lambda row: str(row.get("period", "")))
    ]

    backtested = next(
        (m["value"] for m in sheets.get("metrics") or [] if m.get("name") == "accuracy"), None
    )
    realized = None if run.realized_wmape is None else accuracy_from_wmape(run.realized_wmape)
    accuracy = realized if realized is not None else backtested

    return decisions.decide(
        periods,
        frequency=run.frequency,
        confidence_level=run.confidence_level,
        accuracy=None if accuracy is None else float(accuracy),
        at_risk=[
            (str(row.get("series", "")), float(row["value_at_risk"]))
            for row in sheets.get("series") or []
            if row.get("value_at_risk") is not None
        ],
        realized_bias=run.realized_bias,
        realized_wmape=run.realized_wmape,
        realized_coverage=run.realized_coverage,
    )


def _grade_banner(decision: Decision, width: float, style: dict[str, ParagraphStyle]) -> Table:
    table = Table(
        [
            [
                Paragraph(f"<b>{GRADE_WORD[decision.grade]}</b>", style["action"]),
                Paragraph(decision.meaning, style["body"]),
            ]
        ],
        colWidths=[30 * mm, width - 30 * mm],
        hAlign="LEFT",
    )
    tone = {Grade.PLANNABLE: COMMIT, Grade.DIRECTIONAL: PREPARE, Grade.INDICATIVE: ACCENT}
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), CHIP),
                ("LINEBEFORE", (0, 0), (0, -1), 2.0, tone[decision.grade]),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("LEFTPADDING", (0, 0), (-1, -1), 7),
                ("RIGHTPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    return table


def _actions_table(
    decision: Decision, width: float, style: dict[str, ParagraphStyle]
) -> Table | None:
    shown = decision.actions[:MAX_ACTIONS]
    if not shown:
        return None

    table = Table(
        [
            [
                Paragraph(f"{index + 1}", style["rank"]),
                [
                    Paragraph(action.headline, style["action"]),
                    Paragraph(action.detail, style["actionWhy"]),
                ],
            ]
            for index, action in enumerate(shown)
        ],
        colWidths=[8 * mm, width - 8 * mm],
        hAlign="LEFT",
    )
    table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LINEBELOW", (0, 0), (-1, -2), 0.3, RULE),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return table


def _decision_section(
    decision: Decision,
    run: ForecastRun,
    width: float,
    currency: bool,
    style: dict[str, ParagraphStyle],
) -> list[Any]:
    singular, plural = PERIOD_WORDS.get(run.frequency, ("period", "periods"))
    horizon = decision.horizon
    money = "currency" if currency else run.target_column

    reach = (
        f"The band holds across all {run.horizon} {plural}."
        if horizon.covers_run
        else (
            f"Period numbers hold for {horizon.periods} "
            f"{singular if horizon.periods == 1 else plural}"
            + (f", to {_when(horizon.through)}" if horizon.through else "")
            + f" — past that the range is too wide to split {singular} by {singular}."
        )
        if horizon.periods
        else "The band is too wide for period-level planning anywhere in this horizon."
    )

    out: list[Any] = [
        Paragraph("THE DECISION", style["section"]),
        _grade_banner(decision, width, style),
        Spacer(1, 9),
        PlanBand(
            commit=decision.commit,
            base=decision.base,
            prepare=decision.prepare,
            width=width,
            height=PLAN_HEIGHT,
            currency=currency,
        ),
        Paragraph(
            f"Totals over the horizon, in {money}. Commit to the lower bound: at a "
            f"{run.confidence_level * 100:.0f}% interval, demand clears it in about "
            f"{_clearing(run.confidence_level)} {plural} in ten. Be ready for the upper "
            f"bound — that is capacity, not commitment. {reach}",
            style["body"],
        ),
        Spacer(1, 10),
    ]

    actions = _actions_table(decision, width, style)
    if actions is not None:
        out.extend([Paragraph("DO THIS", style["section"]), actions])
    return out


def _clearing(confidence_level: float) -> str:
    return f"{round((1.0 - (1.0 - confidence_level) / 2.0) * 10)}"


def _method_section(
    run: ForecastRun,
    unit: str,
    width: float,
    style: dict[str, ParagraphStyle],
) -> list[Any]:
    out: list[Any] = [Paragraph("HOW THIS FORECAST WAS MADE", style["section"])]
    grain = ", ".join(run.group_by) if run.group_by else "one total series"
    out.append(
        _table(
            ["", ""],
            [
                [
                    "Model selected",
                    _humanise(run.selected_model.value if run.selected_model else None),
                ],
                ["Why", run.selection_rationale or "—"],
                ["Measure", unit],
                ["Also read", _leading(run)],
                ["Forecast grain", grain],
                ["Series forecast", _number(run.series_count or 1)],
                ["History", f"{_when(run.history_start)} to {_when(run.history_end)}"],
                ["Horizon", f"{_when(run.forecast_start)} to {_when(run.forecast_end)}"],
                ["Interval", f"{run.confidence_level * 100:.0f}% confidence"],
                ["Missing periods", run.gap_fill.value],
                ["Duplicate periods", f"combined by {run.aggregation.value}"],
            ],
            [42 * mm, width - 42 * mm],
            style,
        )
    )

    if run.used_fallback and run.fallback_reason:
        out.append(Spacer(1, 6))
        out.append(
            Paragraph(
                f"<b>Read with care.</b> {run.fallback_reason}",
                ParagraphStyle("warn", parent=style["body"], textColor=ACCENT),
            )
        )
    return out


def _scorecard_section(
    run: ForecastRun,
    rows: list[dict[str, Any]],
    width: float,
    currency: bool,
    style: dict[str, ParagraphStyle],
) -> list[Any]:
    if run.scored_at is None or not run.scored_periods:
        return []

    graded = _graded_periods(rows)
    if not graded:
        return []

    accuracy = None if run.realized_wmape is None else accuracy_from_wmape(run.realized_wmape)
    forecast_total = sum(forecast for _, forecast, _ in graded)
    actual_total = sum(actual for _, _, actual in graded)

    measures = [
        ["Accuracy", _percent(accuracy)],
        ["Error (wMAPE)", _percent(run.realized_wmape)],
        ["Average miss", _number(run.realized_mae)],
        ["Bias", _signed(run.realized_bias)],
        ["Periods graded", f"{run.scored_periods} of {run.horizon}"],
        ["Forecast", _number(forecast_total)],
        ["Actual", _number(actual_total)],
    ]
    if run.realized_coverage is not None:
        measures.insert(
            4,
            [
                f"Inside the {run.confidence_level * 100:.0f}% interval",
                _percent(run.realized_coverage, 0),
            ],
        )

    lede = (
        "Measured against what happened, not against a backtest. "
        f"{'Every period' if run.scored_periods >= run.horizon else 'Only the periods'} "
        "that had finished when this was scored is included; a period still being "
        "lived through is left out rather than compared against part of itself, and "
        "a finished period the source has no result for is left out rather than "
        "counted as zero."
    )
    verdict = _verdict(run)

    return [
        KeepTogether(
            [
                Paragraph("HOW THIS FORECAST ACTUALLY DID", style["section"]),
                Paragraph(lede, style["body"]),
                Spacer(1, 6),
                ScoreChart(
                    rows=graded,
                    width=width,
                    height=CHART_HEIGHT,
                    currency=currency,
                ),
            ]
        ),
        Spacer(1, 8),
        _table(["", ""], measures, [56 * mm, width - 56 * mm], style),
        *(
            [
                Spacer(1, 6),
                Paragraph(
                    verdict,
                    ParagraphStyle("verdict", parent=style["body"], textColor=ACCENT),
                ),
            ]
            if verdict
            else []
        ),
    ]


def _lineage_section(
    lineage: list[dict[str, Any]], width: float, style: dict[str, ParagraphStyle]
) -> list[Any]:
    if not lineage:
        return []
    return [
        KeepTogether(
            [
                Paragraph("WHERE THE NUMBERS CAME FROM", style["section"]),
                Paragraph(
                    "Each source is named by its dataset, its version and the first characters "
                    "of the SHA-256 of its stored file, so the same inputs can be found again.",
                    style["body"],
                ),
                Spacer(1, 5),
                _table(
                    ["", "Source", "Detail"],
                    [
                        [escape(str(row[key])) for key in ("role", "source", "detail")]
                        for row in lineage
                    ],
                    [30 * mm, 62 * mm, width - 92 * mm],
                    style,
                ),
            ]
        ),
        Spacer(1, 10),
    ]


def _graded_periods(rows: list[dict[str, Any]]) -> list[tuple[date, float, float]]:
    graded = [
        (
            date.fromisoformat(str(row["period"])),
            float(row["forecast"]),
            float(row["actual"]),
        )
        for row in rows
        if row.get("series", TOP_LINE) == TOP_LINE
        and row.get("kind") == "forecast"
        and row.get("forecast") is not None
        and row.get("actual") is not None
    ]
    return sorted(graded, key=lambda graded_row: graded_row[0])


def _verdict(run: ForecastRun) -> str:
    parts: list[str] = []

    bias, error = run.realized_bias, run.realized_wmape
    if bias is not None and error and abs(bias) >= error * DIRECTIONAL_SHARE:
        direction = "high" if bias > 0 else "low"
        parts.append(
            f"It ran {direction} by {abs(bias):.1f}% overall — with "
            f"{min(abs(bias) / error, 1.0) * 100:.0f}% of the error pointing the same way, this "
            "is a lean to correct rather than scatter to live with."
        )

    if intervals_held(run.realized_coverage, run.confidence_level) is False:
        parts.append(
            f"Actuals landed inside the {run.confidence_level * 100:.0f}% interval "
            f"{run.realized_coverage or 0.0:.0f}% of the time, so the interval was narrower "
            "than it claimed."
        )

    return " ".join(parts)


def _forecast_chart(
    rows: list[dict[str, Any]], run: ForecastRun, width: float, currency: bool
) -> ForecastChart | None:
    top_line = [row for row in rows if row.get("series", TOP_LINE) == TOP_LINE]

    history = [
        (date.fromisoformat(str(row["period"])), float(row["actual"]))
        for row in top_line
        if row.get("kind") == "actual" and row.get("actual") is not None
    ]
    context = 2 * comparison_window(run.frequency, len(history))
    history = history[-context:] if len(history) > context else history

    horizon = [
        (date.fromisoformat(str(row["period"])), float(row["forecast"]))
        for row in top_line
        if row.get("kind") == "forecast" and row.get("forecast") is not None
    ]
    if len(history) + len(horizon) < 2:
        return None

    ahead = [row for row in top_line if row.get("kind") == "forecast"]
    lower = [float(row["lower_bound"]) for row in ahead if row.get("lower_bound") is not None]
    upper = [float(row["upper_bound"]) for row in ahead if row.get("upper_bound") is not None]
    complete = len(lower) == len(upper) == len(horizon)

    realized = [
        None if row.get("actual") is None else float(row["actual"])
        for row in sorted(ahead, key=lambda row: str(row.get("period", "")))
    ]

    return ForecastChart(
        history=history,
        forecast=horizon,
        lower=lower if complete else [],
        upper=upper if complete else [],
        width=width,
        height=CHART_HEIGHT,
        currency=currency,
        realized=realized if any(value is not None for value in realized) else [],
    )


def _humanise(value: str | None) -> str:
    if not value:
        return "—"
    return value.replace("_", " ").replace(" pct", " %").strip().capitalize()
