from __future__ import annotations

import hashlib
import uuid
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.sql import PostgresAdapter, SqlServerAdapter
from app.core.config import settings
from app.core.errors import ConnectorError
from app.core.permissions import Permission, permission_for
from app.database.base import utcnow
from app.models.entities import ConnectorSync, Dataset, SyncAttempt
from app.models.enums import SyncMode, SyncOutcome, SyncState
from app.services import lineage_service, sync_service

REGIONS = ("North", "South", "West")
MONTHS = 24
HOURLY = 60


def _months(count: int) -> list[date]:
    months, current = [], date(2022, 1, 1)
    for _ in range(count):
        months.append(current)
        current = (current.replace(day=28) + timedelta(days=4)).replace(day=1)
    return months


def _rows(count: int, *, measure: str = "revenue", bump: dict[date, float] | None = None) -> str:
    lines = [f"date,region,{measure}"]
    for index, month in enumerate(_months(count)):
        for offset, region in enumerate(REGIONS):
            value = 100 + index * 3 + offset * 40 + (bump or {}).get(month, 0.0)
            lines.append(f"{month.isoformat()},{region},{value:.1f}")
    return "\n".join(lines) + "\n"


def _source(name: str, content: str) -> Path:
    settings.ensure_directories()
    path = settings.uploads_dir / name
    path.write_text(content, encoding="utf-8")
    return path


async def _connected(
    client: AsyncClient, file_name: str, *, sync: dict[str, Any] | None = None
) -> dict[str, Any]:
    created = await client.post(
        "/api/connectors",
        json={
            "name": f"Feed {uuid.uuid4().hex[:6]}",
            "type": "csv",
            "config": {"file_path": file_name},
        },
    )
    assert created.status_code == 201, created.text
    imported = await client.post(
        f"/api/connectors/{created.json()['id']}/import",
        json={"dataset_name": "Synced sales", "sync": sync},
    )
    assert imported.status_code == 201, imported.text
    return imported.json()


async def _the_sync(client: AsyncClient) -> dict[str, Any]:
    syncs = (await client.get("/api/connector-syncs")).json()
    assert len(syncs) == 1
    return syncs[0]


async def _run(client: AsyncClient, sync_id: str, **body: Any) -> dict[str, Any]:
    response = await client.post(f"/api/connector-syncs/{sync_id}/run", json=body)
    assert response.status_code == 200, response.text
    return response.json()


async def _versions(client: AsyncClient, dataset_id: str) -> list[dict[str, Any]]:
    return (await client.get(f"/api/datasets/{dataset_id}/versions")).json()


async def _stored(dataset_id: str) -> pl.DataFrame:
    from app.database.session import SessionFactory

    async with SessionFactory() as session:
        dataset = await session.get(Dataset, uuid.UUID(dataset_id))
        assert dataset is not None
        return pl.read_parquet(dataset.parquet_path)


async def test_an_import_kept_in_sync_starts_from_its_latest_cursor(client: AsyncClient) -> None:
    _source("sync-start.csv", _rows(MONTHS))
    dataset = await _connected(
        client, "sync-start.csv", sync={"interval_minutes": HOURLY, "cursor_column": "date"}
    )

    sync = await _the_sync(client)
    assert sync["dataset_id"] == dataset["id"]
    assert sync["cursor_value"] == _months(MONTHS)[-1].isoformat()
    assert sync["state"] == SyncState.HEALTHY.value
    assert sync["interval_minutes"] == HOURLY
    assert sync["next_run_at"] is not None
    assert sync["last_success_at"] is not None

    attempts = (await client.get(f"/api/connector-syncs/{sync['id']}/attempts")).json()
    assert [attempt["mode"] for attempt in attempts] == [SyncMode.INITIAL.value]
    assert attempts[0]["outcome"] == SyncOutcome.PUBLISHED.value
    assert attempts[0]["version_id"] == (await _versions(client, dataset["id"]))[0]["id"]


async def test_new_rows_publish_a_new_version_and_the_old_one_stays_readable(
    client: AsyncClient,
) -> None:
    source = _source("sync-grow.csv", _rows(MONTHS))
    dataset = await _connected(
        client, "sync-grow.csv", sync={"interval_minutes": HOURLY, "cursor_column": "date"}
    )
    sync = await _the_sync(client)
    first = (await _versions(client, dataset["id"]))[0]

    source.write_text(_rows(MONTHS + 2), encoding="utf-8")
    attempt = await _run(client, sync["id"])

    assert attempt["outcome"] == SyncOutcome.PUBLISHED.value
    assert attempt["mode"] == SyncMode.MANUAL.value
    assert attempt["rows_fetched"] == 2 * len(REGIONS)
    assert attempt["rows_total"] == (MONTHS + 2) * len(REGIONS)
    assert attempt["cursor_from"] == _months(MONTHS)[-1].isoformat()
    assert attempt["cursor_to"] == _months(MONTHS + 2)[-1].isoformat()

    versions = await _versions(client, dataset["id"])
    assert [version["number"] for version in versions] == [2, 1]
    assert attempt["version_id"] == versions[0]["id"]
    assert versions[0]["row_count"] == (MONTHS + 2) * len(REGIONS)

    from app.database.session import SessionFactory

    async with SessionFactory() as session:
        pinned = await lineage_service.versions_of(session, uuid.UUID(dataset["id"]))
        old = next(version for version in pinned if version.number == 1)
        assert old.parquet_path != pinned[0].parquet_path
        assert Path(old.parquet_path).exists(), "a run pinned to version 1 must still find it"
        assert (
            hashlib.sha256(Path(old.parquet_path).read_bytes()).hexdigest()
            == first["content_sha256"]
        )

    stored = await _stored(dataset["id"])
    assert stored.height == (MONTHS + 2) * len(REGIONS)
    assert stored["date"].dtype == pl.Date

    refreshed = await _the_sync(client)
    assert refreshed["cursor_value"] == _months(MONTHS + 2)[-1].isoformat()
    assert refreshed["state"] == SyncState.HEALTHY.value


async def test_late_rows_at_the_last_date_are_added_only_once(client: AsyncClient) -> None:
    source = _source("late.csv", _rows(MONTHS))
    dataset = await _connected(
        client, source.name, sync={"interval_minutes": HOURLY, "cursor_column": "date"}
    )
    sync = await _the_sync(client)
    latest = _months(MONTHS)[-1]
    source.write_text(_rows(MONTHS) + f"{latest},East,99.5\n", encoding="utf-8")
    result = await _run(client, sync["id"])
    assert result["outcome"] == SyncOutcome.PUBLISHED.value, result
    assert result["rows_fetched"] == 1
    assert (await _run(client, sync["id"]))["outcome"] == SyncOutcome.UNCHANGED.value
    stored = await _stored(dataset["id"])
    assert stored.height == MONTHS * len(REGIONS) + 1
    assert stored.filter(pl.col("region") == "East")["revenue"].item() == 99.5
    source.write_text(
        _rows(MONTHS, bump={latest: 5}) + f"{latest},East,99.5\n{latest},East,100.0\n",
        encoding="utf-8",
    )
    rejected = await _run(client, sync["id"])
    assert rejected["outcome"] == SyncOutcome.FAILED.value
    assert "backfill" in rejected["message"]
    assert (await _stored(dataset["id"])).equals(stored)


async def test_a_sync_with_nothing_new_publishes_nothing(client: AsyncClient) -> None:
    _source("sync-quiet.csv", _rows(MONTHS))
    dataset = await _connected(
        client, "sync-quiet.csv", sync={"interval_minutes": HOURLY, "cursor_column": "date"}
    )
    sync = await _the_sync(client)

    attempt = await _run(client, sync["id"])

    assert attempt["outcome"] == SyncOutcome.UNCHANGED.value
    assert attempt["rows_fetched"] == 0
    assert attempt["version_id"] is None
    assert len(await _versions(client, dataset["id"])) == 1


async def test_a_full_reload_without_a_cursor_replaces_the_data(client: AsyncClient) -> None:
    source = _source("sync-full.csv", _rows(MONTHS))
    dataset = await _connected(client, "sync-full.csv", sync={"interval_minutes": HOURLY})
    sync = await _the_sync(client)
    assert sync["cursor_column"] is None

    assert (await _run(client, sync["id"]))["outcome"] == SyncOutcome.UNCHANGED.value

    source.write_text(_rows(MONTHS - 1), encoding="utf-8")
    attempt = await _run(client, sync["id"])

    assert attempt["outcome"] == SyncOutcome.PUBLISHED.value
    assert (await _stored(dataset["id"])).height == (MONTHS - 1) * len(REGIONS)


async def test_a_backfill_reloads_rows_the_cursor_had_already_passed(client: AsyncClient) -> None:
    source = _source("sync-backfill.csv", _rows(MONTHS))
    dataset = await _connected(
        client, "sync-backfill.csv", sync={"interval_minutes": HOURLY, "cursor_column": "date"}
    )
    sync = await _the_sync(client)
    corrected = _months(MONTHS)[-3]
    source.write_text(_rows(MONTHS, bump={corrected: 1000.0}), encoding="utf-8")

    assert (await _run(client, sync["id"]))["outcome"] == SyncOutcome.UNCHANGED.value

    since = _months(MONTHS)[-4].isoformat()
    attempt = await _run(client, sync["id"], since=since)

    assert attempt["mode"] == SyncMode.BACKFILL.value
    assert attempt["outcome"] == SyncOutcome.PUBLISHED.value
    assert attempt["cursor_from"] == since
    assert attempt["rows_fetched"] == 3 * len(REGIONS)

    stored = await _stored(dataset["id"])
    assert stored.height == MONTHS * len(
        REGIONS
    ), "a backfill replaces rows, it does not repeat them"
    north = stored.filter((pl.col("date") == corrected) & (pl.col("region") == "North"))
    assert north["revenue"].item() == pytest.approx(100 + (MONTHS - 3) * 3 + 1000.0)


async def test_a_backfill_date_that_is_not_a_date_is_refused(client: AsyncClient) -> None:
    _source("sync-bad-since.csv", _rows(MONTHS))
    await _connected(
        client, "sync-bad-since.csv", sync={"interval_minutes": HOURLY, "cursor_column": "date"}
    )
    sync = await _the_sync(client)

    response = await client.post(
        f"/api/connector-syncs/{sync['id']}/run", json={"since": "last tuesday"}
    )

    assert response.status_code == 422
    assert (await _the_sync(client))["consecutive_failures"] == 0


async def test_a_missing_required_column_asks_for_review_and_publishes_nothing(
    client: AsyncClient,
) -> None:
    source = _source("sync-drift.csv", _rows(MONTHS))
    dataset = await _connected(
        client, "sync-drift.csv", sync={"interval_minutes": HOURLY, "cursor_column": "date"}
    )
    sync = await _the_sync(client)
    target = dataset["target_column"]
    assert target == "revenue"

    source.write_text(_rows(MONTHS + 1, measure="sales"), encoding="utf-8")
    attempt = await _run(client, sync["id"])

    assert attempt["outcome"] == SyncOutcome.NEEDS_REVIEW.value
    assert "'revenue'" in attempt["message"]
    assert "New in the source: sales." in attempt["message"]
    assert len(await _versions(client, dataset["id"])) == 1
    assert (await _stored(dataset["id"])).height == MONTHS * len(REGIONS)

    flagged = await _the_sync(client)
    assert flagged["state"] == SyncState.NEEDS_REVIEW.value
    assert "'revenue'" in flagged["review_reason"]
    assert flagged["cursor_value"] == _months(MONTHS)[-1].isoformat()

    await _make_due(flagged["id"])
    assert await sync_service.run_due() == 0, "a sync waiting on review is not retried on its own"

    accepted = await _run(client, sync["id"], accept_schema=True)
    assert accepted["outcome"] == SyncOutcome.PUBLISHED.value
    detail = (await client.get(f"/api/datasets/{dataset['id']}")).json()
    assert detail["target_column"] == "sales"
    assert len(await _versions(client, dataset["id"])) == 2

    settled = await _the_sync(client)
    assert settled["state"] == SyncState.HEALTHY.value
    assert settled["review_reason"] is None


async def test_a_target_that_stops_being_numeric_asks_for_review(client: AsyncClient) -> None:
    source = _source("sync-kind.csv", _rows(MONTHS))
    await _connected(
        client, "sync-kind.csv", sync={"interval_minutes": HOURLY, "cursor_column": "date"}
    )
    sync = await _the_sync(client)

    worded = [
        line if index == 0 else f"{line.rsplit(',', 1)[0]},band {index % 7}"
        for index, line in enumerate(_rows(MONTHS + 1).splitlines())
    ]
    source.write_text("\n".join(worded) + "\n", encoding="utf-8")
    attempt = await _run(client, sync["id"])

    assert attempt["outcome"] == SyncOutcome.NEEDS_REVIEW.value
    assert "now holds text values instead of numeric" in attempt["message"]


async def test_failures_back_off_and_a_success_clears_them(client: AsyncClient) -> None:
    source = _source("sync-fail.csv", _rows(MONTHS))
    await _connected(
        client, "sync-fail.csv", sync={"interval_minutes": HOURLY, "cursor_column": "date"}
    )
    sync = await _the_sync(client)
    content = source.read_text(encoding="utf-8")
    source.unlink()

    first = await _run(client, sync["id"])
    assert first["outcome"] == SyncOutcome.FAILED.value
    assert "No file found" in first["message"]
    failing = await _the_sync(client)
    assert failing["state"] == SyncState.FAILING.value
    assert failing["consecutive_failures"] == 1
    assert failing["last_error"] == first["message"]
    assert _minutes_until(failing["next_run_at"], first["finished_at"]) == pytest.approx(5, abs=0.1)

    await _run(client, sync["id"])
    second = await _the_sync(client)
    assert second["consecutive_failures"] == 2
    assert _minutes_until(second["next_run_at"], second["last_attempt_at"]) == pytest.approx(
        10, abs=0.1
    )

    source.write_text(content, encoding="utf-8")
    assert (await _run(client, sync["id"]))["outcome"] == SyncOutcome.UNCHANGED.value
    healed = await _the_sync(client)
    assert healed["state"] == SyncState.HEALTHY.value
    assert healed["consecutive_failures"] == 0
    assert healed["last_error"] is None
    assert _minutes_until(healed["next_run_at"], healed["last_attempt_at"]) == pytest.approx(
        HOURLY, abs=0.1
    )


async def test_due_syncs_run_on_their_own(client: AsyncClient) -> None:
    source = _source("sync-due.csv", _rows(MONTHS))
    dataset = await _connected(
        client, "sync-due.csv", sync={"interval_minutes": HOURLY, "cursor_column": "date"}
    )
    sync = await _the_sync(client)
    source.write_text(_rows(MONTHS + 1), encoding="utf-8")

    assert await sync_service.run_due() == 0, "nothing is due until its interval has passed"
    await _make_due(sync["id"])
    assert await sync_service.run_due() == 1

    attempts = (await client.get(f"/api/connector-syncs/{sync['id']}/attempts")).json()
    assert attempts[0]["mode"] == SyncMode.SCHEDULED.value
    assert attempts[0]["outcome"] == SyncOutcome.PUBLISHED.value
    assert len(await _versions(client, dataset["id"])) == 2


async def test_a_sync_that_is_already_running_is_not_started_twice(
    client: AsyncClient, session: AsyncSession
) -> None:
    _source("sync-busy.csv", _rows(MONTHS))
    await _connected(
        client, "sync-busy.csv", sync={"interval_minutes": HOURLY, "cursor_column": "date"}
    )
    sync = await _the_sync(client)
    await session.execute(
        update(ConnectorSync)
        .where(ConnectorSync.id == uuid.UUID(sync["id"]))
        .values(running_since=utcnow())
    )
    await session.commit()

    response = await client.post(f"/api/connector-syncs/{sync['id']}/run", json={})
    assert response.status_code == 409
    assert (await _the_sync(client))["running"] is True

    await session.execute(
        update(ConnectorSync)
        .where(ConnectorSync.id == uuid.UUID(sync["id"]))
        .values(running_since=utcnow() - sync_service.LEASE - timedelta(minutes=1))
    )
    await session.commit()
    assert (await _the_sync(client))["running"] is False
    assert (await _run(client, sync["id"]))["outcome"] == SyncOutcome.UNCHANGED.value


async def test_a_cursor_that_is_not_in_the_source_is_refused_before_anything_is_kept(
    client: AsyncClient, session: AsyncSession
) -> None:
    _source("sync-no-cursor.csv", _rows(MONTHS))
    created = await client.post(
        "/api/connectors",
        json={"name": "No cursor", "type": "csv", "config": {"file_path": "sync-no-cursor.csv"}},
    )
    response = await client.post(
        f"/api/connectors/{created.json()['id']}/import",
        json={"sync": {"interval_minutes": HOURLY, "cursor_column": "updated_at"}},
    )

    assert response.status_code == 422
    assert "updated_at" in response.json()["error"]["message"]
    assert (await session.scalars(select(Dataset))).all() == []


async def test_initial_sync_rejects_a_truncated_source(
    client: AsyncClient, session: AsyncSession
) -> None:
    _source("capped.csv", _rows(MONTHS))
    created = await client.post(
        "/api/connectors",
        json={"name": "Capped", "type": "csv", "config": {"file_path": "capped.csv"}},
    )
    response = await client.post(
        f"/api/connectors/{created.json()['id']}/import",
        json={"row_limit": 10, "sync": {"interval_minutes": HOURLY, "cursor_column": "date"}},
    )
    assert response.status_code == 400
    assert "row limit" in response.json()["error"]["message"]
    assert await session.scalar(select(Dataset.id)) is None


async def test_a_capped_reload_preserves_the_last_complete_version(client: AsyncClient) -> None:
    source = _source("capped-reload.csv", _rows(MONTHS))
    dataset = await _connected(client, source.name, sync={"interval_minutes": HOURLY})
    sync = await _the_sync(client)
    response = await client.patch(
        f"/api/connector-syncs/{sync['id']}", json={"row_limit": MONTHS * len(REGIONS)}
    )
    assert response.status_code == 200
    assert (await _run(client, sync["id"]))["outcome"] == SyncOutcome.UNCHANGED.value
    source.write_text(_rows(MONTHS + 1, bump={_months(1)[0]: 50}), encoding="utf-8")
    result = await _run(client, sync["id"])
    assert result["outcome"] == SyncOutcome.FAILED.value
    assert "row limit" in result["message"]
    assert len(await _versions(client, dataset["id"])) == 1
    assert (await _stored(dataset["id"]))["revenue"][0] == 100


async def test_a_partial_backfill_cannot_remove_a_month(client: AsyncClient) -> None:
    source = _source("partial.csv", _rows(MONTHS))
    dataset = await _connected(
        client, source.name, sync={"interval_minutes": HOURLY, "cursor_column": "date"}
    )
    sync = await _the_sync(client)
    months = _months(MONTHS)
    rows = _rows(MONTHS + 1).splitlines()
    source.write_text(
        "\n".join(row for row in rows if not row.startswith(months[-2].isoformat())),
        encoding="utf-8",
    )
    result = await _run(client, sync["id"], since=months[-4].isoformat())
    assert result["outcome"] == SyncOutcome.FAILED.value
    assert "remove stored rows" in result["message"]
    assert (await _the_sync(client))["cursor_value"] == sync["cursor_value"]
    assert len(await _versions(client, dataset["id"])) == 1


def test_backfill_protects_configured_series_even_when_totals_match(tmp_path: Path) -> None:
    stored = tmp_path / "warehouse.parquet"
    pl.DataFrame({"seq": [1, 2, 2], "site": ["a", "a", "b"]}).write_parquet(stored)
    with pytest.raises(ConnectorError, match="remove stored rows"):
        sync_service._merge(
            str(stored),
            pl.DataFrame({"seq": [2, 2], "site": ["a", "a"]}),
            required={"seq": "cursor column", "site": "series key"},
            cursor="seq",
            bound="1",
            backfill=True,
            strict=True,
        )


def test_ordered_pages_never_split_a_cursor_group() -> None:
    page = sync_service._complete_page
    assert page(pl.DataFrame({"k": [1, 2, 2, 3]}), "k", 3)["k"].to_list() == [1, 2, 2]
    assert page(pl.DataFrame({"k": [1, 2, 2, 2]}), "k", 3)["k"].to_list() == [1]
    with pytest.raises(ConnectorError, match="row limit"):
        page(pl.DataFrame({"k": [2, 2, 2, 2]}), "k", 3)


def test_incremental_merge_preserves_decimals_and_skips_idle_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stored = tmp_path / "stored.parquet"
    old = pl.DataFrame({"seq": [1, 2], "amount": [5, 6]})
    old.write_parquet(stored)

    def merge(frame: pl.DataFrame) -> sync_service.Merge:
        return sync_service._merge(
            str(stored),
            frame,
            required={"seq": "cursor", "amount": "target"},
            cursor="seq",
            bound="2",
            backfill=False,
            strict=True,
        )

    result = merge(pl.DataFrame({"seq": [2, 3], "amount": [6.0, 7.75]}))
    assert result.frame is not None
    assert result.frame["amount"].to_list() == [5.0, 6.0, 7.75]
    monkeypatch.setattr(pl, "read_parquet", lambda *_: pytest.fail("read entire history"))
    assert merge(old.clear()).frame is None
    assert merge(old).frame is None


async def test_a_sync_can_be_paused_changed_and_stopped(client: AsyncClient) -> None:
    _source("sync-edit.csv", _rows(MONTHS))
    dataset = await _connected(
        client, "sync-edit.csv", sync={"interval_minutes": HOURLY, "cursor_column": "date"}
    )
    sync = await _the_sync(client)

    paused = await client.patch(
        f"/api/connector-syncs/{sync['id']}", json={"interval_minutes": None}
    )
    assert paused.status_code == 200
    assert paused.json()["interval_minutes"] is None
    assert paused.json()["next_run_at"] is None

    refused = await client.patch(
        f"/api/connector-syncs/{sync['id']}", json={"cursor_column": "missing"}
    )
    assert refused.status_code == 422

    recursored = await client.patch(
        f"/api/connector-syncs/{sync['id']}", json={"cursor_column": None}
    )
    assert recursored.json()["cursor_column"] is None
    assert recursored.json()["cursor_value"] is None

    assert (await client.delete(f"/api/connector-syncs/{sync['id']}")).status_code == 204
    assert (await client.get("/api/connector-syncs")).json() == []
    assert (await client.get(f"/api/datasets/{dataset['id']}")).status_code == 200
    assert (await client.get(f"/api/connector-syncs/{sync['id']}")).status_code == 404


async def test_deleting_a_synced_dataset_removes_every_version_file(client: AsyncClient) -> None:
    source = _source("sync-delete.csv", _rows(MONTHS))
    dataset = await _connected(
        client, "sync-delete.csv", sync={"interval_minutes": HOURLY, "cursor_column": "date"}
    )
    sync = await _the_sync(client)
    source.write_text(_rows(MONTHS + 1), encoding="utf-8")
    await _run(client, sync["id"])

    from app.database.session import SessionFactory

    async with SessionFactory() as session:
        paths = [
            Path(version.parquet_path)
            for version in await lineage_service.versions_of(session, uuid.UUID(dataset["id"]))
        ]
    assert len(set(paths)) == 2 and all(path.exists() for path in paths)

    assert (await client.delete(f"/api/datasets/{dataset['id']}")).status_code == 204
    assert not any(path.exists() for path in paths)
    assert (await client.get("/api/connector-syncs")).json() == []


async def test_every_attempt_is_recorded_with_its_outcome(
    client: AsyncClient, session: AsyncSession
) -> None:
    source = _source("sync-history.csv", _rows(MONTHS))
    await _connected(
        client, "sync-history.csv", sync={"interval_minutes": HOURLY, "cursor_column": "date"}
    )
    sync = await _the_sync(client)
    await _run(client, sync["id"])
    source.write_text(_rows(MONTHS + 1), encoding="utf-8")
    await _run(client, sync["id"])

    outcomes = list(
        await session.scalars(
            select(SyncAttempt.outcome)
            .where(SyncAttempt.sync_id == uuid.UUID(sync["id"]))
            .order_by(SyncAttempt.started_at)
        )
    )
    assert outcomes == [SyncOutcome.PUBLISHED, SyncOutcome.UNCHANGED, SyncOutcome.PUBLISHED]


class _Cursor:
    def __init__(self, seen: list[tuple[str, tuple[object, ...]]]) -> None:
        self.seen = seen
        self.description = [("day",), ("units",)]

    def execute(self, sql: str, params: tuple[object, ...] = ()) -> None:
        self.seen.append((sql, params))

    def fetchall(self) -> list[tuple[object, ...]]:
        return []

    def close(self) -> None:
        pass


class _Connection:
    def __init__(self, seen: list[tuple[str, tuple[object, ...]]]) -> None:
        self.seen = seen

    def cursor(self) -> _Cursor:
        return _Cursor(self.seen)

    def close(self) -> None:
        pass


def _captured(
    adapter_cls: type[PostgresAdapter] | type[SqlServerAdapter], **kwargs: Any
) -> tuple[pl.DataFrame, list[tuple[str, tuple[object, ...]]]]:
    seen: list[tuple[str, tuple[object, ...]]] = []
    adapter = adapter_cls({"host": "db.example.com"}, {})
    adapter._connect = lambda: _Connection(seen)  # type: ignore[method-assign]
    frame = adapter.fetch_after(limit=100, cursor_column="day", **kwargs)
    return frame, seen


def test_sql_sources_filter_on_the_cursor_in_the_database() -> None:
    frame, seen = _captured(
        PostgresAdapter,
        schema=None,
        table=None,
        query="SELECT day, units FROM sales WHERE sku LIKE 'A%'",
        after="2024-03-01",
    )

    assert frame.height == 0 and frame.columns == ["day", "units"]
    [(sql, params)] = seen
    assert params == ("2024-03-01",)
    assert "LIKE 'A%%'" in sql, "a literal percent must survive the driver's parameter syntax"
    assert 'WHERE "day" > %s ORDER BY "day" LIMIT 100' in sql


def test_sql_server_orders_by_the_cursor_when_it_pages() -> None:
    _, seen = _captured(SqlServerAdapter, schema="dbo", table="sales", query=None, after=None)

    [(sql, params)] = seen
    assert params == ()
    assert sql == (
        "SELECT * FROM [dbo].[sales] ORDER BY [day] OFFSET 0 ROWS FETCH NEXT 100 ROWS ONLY"
    )


def test_changing_a_sync_needs_the_connector_permission() -> None:
    for method in ("POST", "PATCH", "DELETE"):
        assert permission_for(method, "/api/connector-syncs/abc/run") is Permission.CONNECTOR_MANAGE
    assert permission_for("GET", "/api/connector-syncs") is Permission.READ


async def _make_due(sync_id: str) -> None:
    from app.database.session import session_scope

    async with session_scope() as session:
        await session.execute(
            update(ConnectorSync)
            .where(ConnectorSync.id == uuid.UUID(sync_id))
            .values(next_run_at=utcnow() - timedelta(minutes=1))
        )


def _minutes_until(later: str, earlier: str) -> float:
    from datetime import datetime

    from app.services.job_runner import as_utc

    gap = as_utc(datetime.fromisoformat(later)) - as_utc(datetime.fromisoformat(earlier))
    return gap.total_seconds() / 60
