from __future__ import annotations

from collections.abc import Iterable
from typing import cast

import polars as pl

from app.core.config import MAX_GROUPING_DEPTH
from app.datasets.profiler import DatasetProfileResult, natural_aggregation, profile_frame
from app.forecasting.frequency import APPROX_DAYS
from app.models.enums import ForecastFrequency, MeasureAggregation
from app.schema.contract import (
    CONFIDENCE_FLOOR,
    MIN_MARGIN,
    ROLE_COVARIATE,
    ROLE_DATE,
    ROLE_DIMENSION,
    ROLE_TARGET,
    SOURCE_INFERRED,
    SOURCE_OVERRIDE,
    SOURCE_REMEMBERED,
    MappingProposal,
    MappingWarning,
    RoleCandidate,
    schema_fingerprint,
)
from app.schema.keys import MAX_KEY_CANDIDATES, KeyResolution, resolve_keys
from app.schema.layout import LayoutResult, normalise_layout
from app.schema.recall import Recall
from app.schema.roles import rank_roles

MAX_COVARIATES = 8


def fingerprint_of(frame: pl.DataFrame) -> str:
    return schema_fingerprint([(name, str(dtype)) for name, dtype in frame.schema.items()])


def prepare(
    frame: pl.DataFrame, *, day_first: bool | None = None
) -> tuple[pl.DataFrame, DatasetProfileResult, LayoutResult]:
    layout = normalise_layout(frame)
    profiled = profile_frame(layout.frame, day_first=day_first)
    working = profiled.normalised if profiled.normalised is not None else layout.frame
    return working, profiled, layout


def propose(
    frame: pl.DataFrame,
    *,
    day_first: bool | None = None,
    remembered: Recall | None = None,
    overrides: dict[str, object] | None = None,
) -> tuple[MappingProposal, pl.DataFrame]:
    fingerprint = fingerprint_of(frame)
    working, profiled, layout = prepare(frame, day_first=day_first)
    candidates = rank_roles(working, profiled.columns)

    warnings = list(layout.warnings)
    date_col = _best(candidates[ROLE_DATE])
    target_col = _best(candidates[ROLE_TARGET])

    if date_col is None:
        warnings.append(
            MappingWarning(
                code="no_date_column",
                message="No column in this file parses as dates, so no series can be built from it.",
            )
        )
    if target_col is None:
        warnings.append(
            MappingWarning(
                code="no_target_column",
                message="No column in this file reads as a number to forecast.",
            )
        )

    for role in (ROLE_DATE, ROLE_TARGET):
        contested = _contested(candidates[role])
        if contested is not None:
            warnings.append(contested)

    keys = (
        resolve_keys(working, date_col, [c.column for c in candidates[ROLE_DIMENSION]])
        if date_col is not None
        else None
    )
    series_keys = list(keys.series_keys) if keys else []

    if keys is not None and keys.needs_aggregation:
        warnings.extend(_duplicate_grain(keys))

    covariates = [
        candidate.column
        for candidate in candidates[ROLE_COVARIATE]
        if candidate.column not in {target_col, date_col, *series_keys}
    ][:MAX_COVARIATES]

    proposal = MappingProposal(
        date_col=date_col,
        target_col=target_col,
        series_keys=series_keys,
        covariates=covariates,
        frequency=profiled.detected_frequency,
        aggregation=natural_aggregation(target_col) if target_col else None,
        confidence=_confidence(candidates, keys.duplicate_rows if keys else 0),
        warnings=warnings,
        fingerprint=fingerprint,
        layout=layout.layout,
        hierarchy=list(keys.hierarchy) if keys else [],
        candidates=candidates,
        source=SOURCE_INFERRED,
        requires_aggregation_choice=bool(keys and keys.needs_aggregation),
        series_count=keys.series_count if keys else 1,
    )

    if profiled.detected_frequency is None:
        proposal.frequency = ForecastFrequency.MONTHLY
        proposal.warnings.append(
            MappingWarning(
                code="frequency_not_inferred",
                message=(
                    "The gaps between periods are not regular, so the frequency could not be "
                    "read from the file. Monthly is proposed — confirm or change it."
                ),
                columns=(date_col,) if date_col else (),
            )
        )
        proposal.confidence = min(proposal.confidence, CONFIDENCE_FLOOR - 0.01)
    elif profiled.frequency_uncertain:
        proposal.warnings.append(
            MappingWarning(
                code="frequency_from_calendar",
                message=(
                    "The dates are not spaced a day, a week, a month or a quarter apart. "
                    f"{profiled.detected_frequency.value.capitalize()} is proposed because each "
                    "date falls in a different period, so no rows are combined — confirm or "
                    "change it."
                ),
                columns=(date_col,) if date_col else (),
            )
        )

    if remembered is not None:
        _apply_recall(proposal, remembered, profiled.detected_frequency)
    if overrides:
        apply_override(proposal, overrides, source=SOURCE_OVERRIDE)

    return proposal, working


def _apply_recall(
    proposal: MappingProposal, remembered: Recall, detected: ForecastFrequency | None
) -> None:
    apply_override(proposal, remembered.fields, source=SOURCE_REMEMBERED)

    frequency, conflict = recalled_frequency(remembered.fields.get("frequency"), detected)
    proposal.frequency = frequency or proposal.frequency
    if conflict is not None:
        proposal.warnings.append(conflict)

    if len(proposal.series_keys) > MAX_GROUPING_DEPTH:
        proposal.warnings.append(
            MappingWarning(
                code="remembered_keys_too_deep",
                message=(
                    f"The saved mapping splits series by {len(proposal.series_keys)} columns, "
                    f"and a forecast can split by at most {MAX_GROUPING_DEPTH}. Choose which "
                    "to keep; combining them silently would merge different series."
                ),
                columns=tuple(proposal.series_keys),
            )
        )

    if remembered.exact:
        return

    named = tuple(
        str(value) for key in ("date_col", "target_col") if (value := remembered.fields.get(key))
    )

    if remembered.same_columns:
        proposal.warnings.append(
            MappingWarning(
                code="remembered_across_a_type_change",
                message=(
                    "This file has the same columns as the last one, read as different types "
                    "— a whole number where there was a decimal, or the other way round. The "
                    "mapping saved for it was used."
                ),
                columns=named,
            )
        )
        return

    proposal.confidence = round(min(proposal.confidence, remembered.similarity), 3)
    proposal.warnings.append(
        MappingWarning(
            code="remembered_from_a_similar_file",
            message=(
                "No mapping is stored for this exact file, so the one saved for a file "
                f"sharing {remembered.similarity:.0%} of its columns was used. Check the date "
                "and target columns before running a forecast."
            ),
            columns=named,
        )
    )

    if remembered.missing:
        proposal.warnings.append(
            MappingWarning(
                code="remembered_columns_missing",
                message=(
                    "The stored mapping also named "
                    + ", ".join(f"'{name}'" for name in remembered.missing)
                    + ", which this file does not have. Everything else was carried over."
                ),
                columns=remembered.missing,
            )
        )


def recalled_frequency(
    saved: object | None, detected: ForecastFrequency | None
) -> tuple[ForecastFrequency | None, MappingWarning | None]:
    if not saved:
        return detected, None
    chosen = ForecastFrequency(str(saved))
    if detected is None or chosen is detected:
        return chosen, None
    if APPROX_DAYS[chosen] < APPROX_DAYS[detected]:
        return detected, MappingWarning(
            code="remembered_frequency_too_fine",
            message=(
                f"The saved mapping forecasts {chosen.value}, but the dates in this file are "
                f"{detected.value}, so {detected.value} is used instead."
            ),
        )
    return chosen, MappingWarning(
        code="remembered_frequency_coarser",
        message=(
            f"The dates in this file are {detected.value}, and the saved mapping forecasts "
            f"{chosen.value}, which combines the {detected.value} rows into {chosen.value} "
            f"totals. Keep {chosen.value} if that is intended, or switch to {detected.value}."
        ),
    )


def apply_override(
    proposal: MappingProposal, override: dict[str, object], *, source: str = SOURCE_OVERRIDE
) -> MappingProposal:
    if value := override.get("date_col"):
        proposal.date_col = str(value)
    if value := override.get("target_col"):
        proposal.target_col = str(value)
    if (keys := override.get("series_keys")) is not None:
        proposal.series_keys = [str(key) for key in cast("Iterable[object]", keys)]
    if (covariates := override.get("covariates")) is not None:
        proposal.covariates = [str(name) for name in cast("Iterable[object]", covariates)]
    if value := override.get("frequency"):
        proposal.frequency = ForecastFrequency(str(value))
    if value := override.get("aggregation"):
        proposal.aggregation = MeasureAggregation(str(value))
        proposal.requires_aggregation_choice = False

    proposal.source = source
    proposal.confidence = 1.0 if proposal.complete else proposal.confidence
    return proposal


def _duplicate_grain(keys: KeyResolution) -> list[MappingWarning]:
    tried = (
        f"after trying up to {MAX_GROUPING_DEPTH} of {_listed(keys.considered)} together as keys"
        if keys.considered
        else "and no column reads as a series key"
    )
    warnings = [
        MappingWarning(
            code="duplicate_grain",
            message=(
                f"{keys.duplicate_rows} row(s) still share a period {tried}. Choose how to "
                "combine them — sum, mean or last — or fix the file."
            ),
            columns=tuple(keys.series_keys),
        )
    ]
    if keys.skipped:
        warnings.append(
            MappingWarning(
                code="key_search_limited",
                message=(
                    f"{_listed(keys.skipped)} ranked below the {MAX_KEY_CANDIDATES} dimension "
                    "columns tried in combination, so each was only tried on its own. Choose "
                    "any that identifies a series as a series key before combining rows."
                ),
                columns=tuple(keys.skipped),
            )
        )
    return warnings


def _listed(names: list[str]) -> str:
    return ", ".join(f"'{name}'" for name in names)


def _best(candidates: list[RoleCandidate]) -> str | None:
    return candidates[0].column if candidates else None


def _contested(candidates: list[RoleCandidate]) -> MappingWarning | None:
    if len(candidates) < 2:
        return None
    best, runner_up = candidates[0], candidates[1]
    if best.confidence - runner_up.confidence >= MIN_MARGIN:
        return None
    return MappingWarning(
        code=f"contested_{best.role}",
        message=(
            f"'{best.column}' scored {best.confidence:.2f} and '{runner_up.column}' scored "
            f"{runner_up.confidence:.2f} for the {best.role} column — too close to choose "
            "between them without being told."
        ),
        columns=(best.column, runner_up.column),
    )


def _confidence(candidates: dict[str, list[RoleCandidate]], duplicate_rows: int) -> float:
    scores = []
    for role in (ROLE_DATE, ROLE_TARGET):
        ranked = candidates[role]
        if not ranked:
            return 0.0
        margin = ranked[0].confidence - (ranked[1].confidence if len(ranked) > 1 else 0.0)
        scores.append(ranked[0].confidence * (1.0 if margin >= MIN_MARGIN else 0.85))

    confidence = min(scores)
    return round(confidence * (0.8 if duplicate_rows else 1.0), 3)
