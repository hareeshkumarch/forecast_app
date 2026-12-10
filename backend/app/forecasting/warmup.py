from __future__ import annotations

from datetime import date

import numpy as np

from app.forecasting.availability import optional_model_status
from app.forecasting.engine import ForecastInput, SeriesInput, run_forecast
from app.forecasting.frequency import add_periods
from app.models.enums import ForecastFrequency

REHEARSAL_WEEKS = 60
REHEARSAL_START = date(2024, 1, 1)
REHEARSAL_OPTIONS: dict[str, object] = {
    "gbm_max_depth": 3,
    "gbm_learning_rate": 0.1,
    "sarimax_order": [1, 0, 0],
}


def rehearse() -> None:
    optional_model_status()
    steps = np.arange(REHEARSAL_WEEKS)
    run_forecast(
        ForecastInput(
            series=SeriesInput(
                periods=[
                    add_periods(REHEARSAL_START, int(step), ForecastFrequency.WEEKLY)
                    for step in steps
                ],
                values=[
                    float(value) for value in 100 + 10 * np.sin(steps * np.pi / 6.5) + steps % 5
                ],
            ),
            frequency=ForecastFrequency.WEEKLY,
            horizon=4,
            max_folds=1,
            model_options=dict(REHEARSAL_OPTIONS),
        )
    )
