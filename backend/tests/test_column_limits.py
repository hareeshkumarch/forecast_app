from __future__ import annotations

import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import polars as pl
from httpx import AsyncClient

from app.core.config import MAX_COVARIATES, MAX_GROUPING_DEPTH
from app.schema.resolve import propose

BACKEND = Path(__file__).resolve().parents[1]


def test_the_limits_come_from_the_environment() -> None:
    probe = (
        "from app.schemas.dataset import MappingAcceptRequest as M;"
        "from app.schemas.forecast import ForecastRunRequest as F;"
        "from app.schema import keys;"
        "fields = M.model_fields;"
        "print(fields['series_keys'].metadata[0].max_length,"
        " fields['covariates'].metadata[0].max_length,"
        " F.model_fields['group_by'].metadata[0].max_length,"
        " keys.MAX_KEY_CANDIDATES)"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        check=True,
        cwd=str(BACKEND),
        env={**os.environ, "MAX_GROUPING_DEPTH": "8", "MAX_COVARIATES": "40"},
    )

    assert result.stdout.split() == ["8", "40", "8", "8"]


def test_a_wide_file_keeps_more_than_eight_drivers() -> None:
    drivers = [f"driver_{index}" for index in range(12)]
    start = date(2023, 1, 1)
    frame = pl.DataFrame(
        {
            "week": [start + timedelta(weeks=step) for step in range(60)],
            "sales": [100.0 + step for step in range(60)],
            **{
                name: [round(step * 1.37 + offset * 0.11 + 0.5, 2) for step in range(60)]
                for offset, name in enumerate(drivers)
            },
        }
    )

    proposal, _ = propose(frame)

    assert len(proposal.covariates) > 8
    assert len(proposal.covariates) <= MAX_COVARIATES


async def test_the_app_is_told_the_limits_it_enforces(client: AsyncClient) -> None:
    response = await client.get("/api/health/capabilities")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["max_grouping_depth"] == MAX_GROUPING_DEPTH
    assert body["max_covariates"] == MAX_COVARIATES
