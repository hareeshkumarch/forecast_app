from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations, pairwise

import polars as pl

from app.core.config import MAX_GROUPING_DEPTH

MAX_KEY_CANDIDATES = max(6, MAX_GROUPING_DEPTH)


@dataclass(slots=True)
class KeyResolution:
    series_keys: list[str] = field(default_factory=list)
    hierarchy: list[str] = field(default_factory=list)
    duplicate_rows: int = 0
    series_count: int = 1
    considered: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    @property
    def needs_aggregation(self) -> bool:
        return self.duplicate_rows > 0


def resolve_keys(frame: pl.DataFrame, date_column: str, dimensions: list[str]) -> KeyResolution:
    if date_column not in frame.columns:
        return KeyResolution()

    present = [name for name in dimensions if name in frame.columns]
    considered = present[:MAX_KEY_CANDIDATES]
    skipped = present[MAX_KEY_CANDIDATES:]

    if _duplicate_rows(frame, [date_column]) == 0:
        return KeyResolution(considered=considered, skipped=skipped)

    cardinality = {name: int(frame[name].n_unique()) for name in present}
    dates = int(frame[date_column].n_unique())
    rows = frame.height

    best: tuple[str, ...] | None = None
    closest: tuple[int, tuple[str, ...]] | None = None
    for width in range(1, min(MAX_GROUPING_DEPTH, len(present)) + 1):
        exact: list[tuple[str, ...]] = []
        for subset in combinations(present if width == 1 else considered, width):
            if not _could_separate(cardinality, subset, dates, rows):
                continue
            duplicates = _duplicate_rows(frame, [date_column, *subset])
            if duplicates == 0:
                exact.append(subset)
            elif closest is None or duplicates < closest[0]:
                closest = (duplicates, subset)
        if exact:
            best = min(exact, key=lambda subset: (_series_count(frame, subset), subset))
            break

    if best is None:
        best = closest[1] if closest else tuple(considered[:MAX_GROUPING_DEPTH])

    keys = list(best)
    lineage = _lineage(frame, keys, considered)
    nested = lineage if len(lineage) <= MAX_GROUPING_DEPTH else []

    return KeyResolution(
        series_keys=nested or keys,
        hierarchy=nested,
        duplicate_rows=_duplicate_rows(frame, [date_column, *keys]),
        series_count=_series_count(frame, best) if keys else 1,
        considered=considered,
        skipped=skipped,
    )


def _lineage(frame: pl.DataFrame, keys: list[str], considered: list[str]) -> list[str]:
    if not keys:
        return []
    ancestors = [
        name for name in considered if name not in keys and _determined_by(frame, keys, name)
    ]
    return detect_hierarchy(frame, [*ancestors, *keys])


def _determined_by(frame: pl.DataFrame, keys: list[str], column: str) -> bool:
    fanned = frame.group_by(keys).agg(pl.col(column).n_unique().alias("values"))
    return fanned.height > 0 and bool((fanned["values"] <= 1).all())


def detect_hierarchy(frame: pl.DataFrame, keys: list[str]) -> list[str]:
    if len(keys) < 2:
        return []

    ordered = sorted(keys, key=lambda name: (frame[name].n_unique(), name))
    for parent, child in pairwise(ordered):
        if not _contains(frame, parent=parent, child=child):
            return []
    return ordered


def _contains(frame: pl.DataFrame, *, parent: str, child: str) -> bool:
    fanned = frame.group_by(child).agg(pl.col(parent).n_unique().alias("parents"))
    if fanned.height == 0:
        return False
    return bool((fanned["parents"] <= 1).all())


def _could_separate(
    cardinality: dict[str, int], subset: tuple[str, ...], dates: int, rows: int
) -> bool:
    available = dates
    for name in subset:
        available *= max(1, cardinality.get(name, 1))
        if available >= rows:
            return True
    return available >= rows


def _duplicate_rows(frame: pl.DataFrame, keys: list[str]) -> int:
    counted = frame.group_by(keys).len()
    return int(
        counted.filter(pl.col("len") > 1)["len"].sum() - counted.filter(pl.col("len") > 1).height
    )


def _series_count(frame: pl.DataFrame, keys: tuple[str, ...]) -> int:
    if not keys:
        return 1
    return int(frame.select(list(keys)).unique().height)
