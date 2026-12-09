from __future__ import annotations

import csv
import io
import re
import uuid
from datetime import date

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.database.sample_data import generate_csv_bytes
from app.forecasting.decisions import Grade
from app.models.entities import Dataset, ForecastRun
from app.models.enums import ForecastFrequency, RunStatus
from app.reporting import combined
from app.services import batch_service, dataset_service, forecast_service


async def _panel(session: AsyncSession) -> Dataset:
    dataset, _profile = await dataset_service.create_from_upload(
        session, generate_csv_bytes(), "panel.csv", name="Panel"
    )
    await session.commit()
    return dataset


async def _batch(
    session: AsyncSession, *, name: str = "Plan", run: bool = True
) -> tuple[uuid.UUID, list[uuid.UUID]]:
    dataset = await _panel(session)
    batch, runs = await batch_service.create_batch(
        session,
        dataset_id=dataset.id,
        name=name,
        measures=[
            {"target_column": "revenue", "aggregation": "sum", "unit": "USD"},
            {"target_column": "units_sold", "aggregation": "sum", "unit": "units"},
        ],
        group_by=["region"],
        horizon=3,
        max_folds=1,
    )
    batch_id, run_ids = batch.id, [run.id for run in runs]
    await session.commit()
    if run:
        for run_id in run_ids:
            assert await forecast_service.execute_run(run_id) is RunStatus.COMPLETED
    session.expire_all()
    return batch_id, run_ids


async def _run(session: AsyncSession, dataset_id: uuid.UUID, **settings: object) -> uuid.UUID:
    run = await forecast_service.create_run(
        session, dataset_id=dataset_id, horizon=3, max_folds=1, **settings
    )
    run_id = run.id
    await session.commit()
    assert await forecast_service.execute_run(run_id) is RunStatus.COMPLETED
    return run_id


def _csv(text: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(text)))


async def test_a_finished_batch_combines_every_measure_with_its_unit_and_validation(
    client, session: AsyncSession
) -> None:
    batch_id, run_ids = await _batch(session)

    response = await client.get("/api/reports/combined", params={"batch_id": str(batch_id)})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["title"] == "Plan"
    assert body["frequency"] == "monthly"
    assert body["group_by"] == ["region"]
    assert body["exportable"] is True
    assert [m["label"] for m in body["measures"]] == ["revenue (USD)", "units_sold (units)"]
    assert [m["run_id"] for m in body["measures"]] == [str(run_id) for run_id in run_ids]
    assert {m["inclusion"] for m in body["measures"]} == {"included"}
    assert all(
        m["validation"]["grade"] in {"plannable", "directional", "indicative"}
        for m in body["measures"]
    )
    assert all(m["validation"]["summary"] for m in body["measures"])


async def test_the_combined_csv_aligns_each_measure_on_series_and_period(
    client, session: AsyncSession
) -> None:
    batch_id, _run_ids = await _batch(session)

    response = await client.get(
        "/api/reports/combined/export", params={"batch_id": str(batch_id), "format": "csv"}
    )

    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    assert "Plan-combined.csv" in response.headers["content-disposition"]
    rows = _csv(response.text)
    assert {row["status"] for row in rows} == {"included"}
    assert {(row["measure"], row["unit"]) for row in rows} == {
        ("revenue", "USD"),
        ("units_sold", "units"),
    }
    assert {row["kind"] for row in rows} == {"actual", "forecast"}
    assert rows[0]["series"] == "Total"

    keys = [(row["series"], row["period"], row["kind"]) for row in rows]
    for index in range(0, len(rows), 2):
        assert keys[index] == keys[index + 1]
        assert [rows[index]["measure"], rows[index + 1]["measure"]] == ["revenue", "units_sold"]

    ahead = [row for row in rows if row["kind"] == "forecast"]
    assert ahead and all(
        row["forecast"] and row["lower_bound"] and row["upper_bound"] for row in ahead
    )
    assert all(row["actual"] for row in rows if row["kind"] == "actual")
    (pinned,) = {row["input_version"] for row in rows}
    assert re.fullmatch(r"Panel v1 · [0-9a-f]{12}", pinned), "both measures trained on one version"
    assert not list(settings.exports_dir.glob("combined-*"))


async def test_a_batch_still_running_is_reported_with_what_is_missing(
    client, session: AsyncSession
) -> None:
    batch_id, run_ids = await _batch(session)
    pending = await session.get(ForecastRun, run_ids[1])
    assert pending is not None
    pending.status = RunStatus.PENDING
    await session.commit()

    preview = (await client.get("/api/reports/combined", params={"batch_id": str(batch_id)})).json()
    exported = await client.get(
        "/api/reports/combined/export", params={"batch_id": str(batch_id), "format": "csv"}
    )

    assert [(m["inclusion"], m["reason"]) for m in preview["measures"]] == [
        ("included", None),
        ("incomplete", "Waiting to start."),
    ]
    assert preview["measures"][1]["validation"] is None
    rows = _csv(exported.text)
    assert rows[0]["status"] == "incomplete"
    assert rows[0]["measure"] == "units_sold"
    assert rows[0]["note"] == "Waiting to start."
    assert rows[0]["period"] == ""
    assert {row["measure"] for row in rows[1:]} == {"revenue"}


async def test_the_combined_pdf_is_built_for_a_partly_finished_batch(
    client, session: AsyncSession
) -> None:
    batch_id, run_ids = await _batch(session)
    failed = await session.get(ForecastRun, run_ids[1])
    assert failed is not None
    failed.status = RunStatus.FAILED
    failed.error_message = "Not enough history."
    await session.commit()

    response = await client.get(
        "/api/reports/combined/export", params={"batch_id": str(batch_id), "format": "pdf"}
    )

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    assert response.content.startswith(b"%PDF")
    assert not list(settings.exports_dir.glob("combined-*"))


async def test_runs_that_do_not_line_up_are_left_out_with_the_reason(
    client, session: AsyncSession
) -> None:
    dataset = await _panel(session)
    dataset_id = dataset.id
    grouped = await _run(session, dataset_id, target_column="revenue", group_by=["region"])
    total = await _run(session, dataset_id, target_column="units_sold", group_by=[])
    quarterly = await _run(
        session,
        dataset_id,
        target_column="units_sold",
        group_by=["region"],
        frequency=ForecastFrequency.QUARTERLY,
    )
    again = await _run(session, dataset_id, target_column="revenue", group_by=["region"])

    response = await client.get(
        "/api/reports/combined",
        params={"run_ids": [str(grouped), str(total), str(quarterly), str(again)]},
    )

    assert response.status_code == 200, response.text
    measures = response.json()["measures"]
    assert [m["inclusion"] for m in measures] == [
        "included",
        "incompatible",
        "incompatible",
        "incompatible",
    ]
    assert "Broken down by nothing" in measures[1]["reason"]
    assert "region" in measures[1]["reason"]
    assert "quarterly while this report is monthly" in measures[2]["reason"]
    assert "revenue is already in this report" in measures[3]["reason"]
    assert response.json()["title"] == "Combined plan: revenue, units_sold"


async def test_a_selection_must_name_a_batch_or_several_known_runs(
    client, session: AsyncSession
) -> None:
    _batch_id, run_ids = await _batch(session, run=False)
    one = str(run_ids[0])

    neither = await client.get("/api/reports/combined")
    both = await client.get(
        "/api/reports/combined", params={"batch_id": str(uuid.uuid4()), "run_ids": [one]}
    )
    single = await client.get("/api/reports/combined", params={"run_ids": [one, one]})
    unknown = await client.get(
        "/api/reports/combined", params={"run_ids": [one, str(uuid.uuid4())]}
    )
    too_many = await client.get(
        "/api/reports/combined",
        params={"run_ids": [str(uuid.uuid4()) for _ in range(combined.MAX_COMBINED_RUNS + 1)]},
    )
    missing_batch = await client.get(
        "/api/reports/combined", params={"batch_id": str(uuid.uuid4())}
    )

    assert neither.status_code == 422
    assert both.status_code == 422
    assert single.status_code == 422
    assert "at least two runs" in single.json()["error"]["message"]
    assert unknown.status_code == 404
    assert too_many.status_code == 422
    assert missing_batch.status_code == 404


async def test_nothing_finished_means_nothing_to_export(client, session: AsyncSession) -> None:
    batch_id, _run_ids = await _batch(session, run=False)

    preview = await client.get("/api/reports/combined", params={"batch_id": str(batch_id)})
    exported = await client.get(
        "/api/reports/combined/export", params={"batch_id": str(batch_id), "format": "pdf"}
    )

    assert preview.json()["exportable"] is False
    assert preview.json()["frequency"] is None
    assert exported.status_code == 422
    assert "None of these runs" in exported.json()["error"]["message"]


async def test_text_that_reads_as_a_formula_is_disarmed_in_the_csv(
    client, session: AsyncSession
) -> None:
    batch_id, _run_ids = await _batch(session, name="=HYPERLINK(1)")

    response = await client.get(
        "/api/reports/combined/export", params={"batch_id": str(batch_id), "format": "csv"}
    )

    runs = {row["run"] for row in _csv(response.text)}
    assert runs == {"'=HYPERLINK(1) · revenue", "'=HYPERLINK(1) · units_sold"}


def test_validation_prefers_actuals_then_backtesting() -> None:
    run = ForecastRun(realized_wmape=12.0, scored_through=date(2024, 6, 1))
    scored = combined._validation(run, backtested=50.0)
    backtested = combined._validation(ForecastRun(), backtested=60.0)
    unmeasured = combined._validation(ForecastRun(), backtested=None)
    hopeless = combined._validation(ForecastRun(realized_wmape=140.0), backtested=None)

    assert (scored.grade, scored.basis, scored.accuracy) == (
        Grade.PLANNABLE,
        combined.ValidationBasis.ACTUALS,
        88.0,
    )
    assert scored.summary == "Plannable: 88% accurate against actuals through 2024-06-01"
    assert (backtested.grade, backtested.basis) == (
        Grade.DIRECTIONAL,
        combined.ValidationBasis.BACKTEST,
    )
    assert backtested.summary == "Directional: 60% accurate in backtesting"
    assert unmeasured.grade is Grade.INDICATIVE
    assert unmeasured.summary == "Indicative: accuracy not measured yet"
    assert (hopeless.grade, hopeless.accuracy) == (Grade.INDICATIVE, 0.0)
