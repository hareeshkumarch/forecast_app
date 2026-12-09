from __future__ import annotations

import uuid
from collections import defaultdict

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0037"
down_revision: str | None = "0036"
branch_labels: str | None = None
depends_on: str | None = None

JSON_TYPE = sa.JSON().with_variant(JSONB(), "postgresql")

RUN_REFERENCES = (
    ("dataset_version_id", "dataset_versions", "ix_forecast_runs_dataset_version"),
    ("scored_version_id", "dataset_versions", "ix_forecast_runs_scored_version"),
    ("actuals_feed_id", "actuals_feeds", "ix_forecast_runs_actuals_feed"),
)


def upgrade() -> None:
    op.add_column("datasets", sa.Column("content_sha256", sa.String(64), nullable=True))

    op.create_table(
        "dataset_versions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "dataset_id",
            sa.Uuid(),
            sa.ForeignKey("datasets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("content_sha256", sa.String(64), nullable=False),
        sa.Column("config_sha256", sa.String(64), nullable=False),
        sa.Column("config", JSON_TYPE, nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("date_range_start", sa.Date(), nullable=True),
        sa.Column("date_range_end", sa.Date(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("dataset_id", "number", name="uq_dataset_versions_number"),
        sa.UniqueConstraint(
            "dataset_id", "content_sha256", "config_sha256", name="uq_dataset_versions_digest"
        ),
    )

    op.create_table(
        "actuals_feeds",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "dataset_id",
            sa.Uuid(),
            sa.ForeignKey("datasets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(300), nullable=False),
        sa.Column("time_column", sa.String(200), nullable=False),
        sa.Column("target_column", sa.String(200), nullable=False),
        sa.Column("frequency", sa.String(32), nullable=False),
        sa.Column("aggregation", sa.String(32), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint(
            "dataset_id",
            "time_column",
            "target_column",
            "frequency",
            "aggregation",
            name="uq_actuals_feeds_measure",
        ),
    )

    op.add_column(
        "actual_observations",
        sa.Column(
            "feed_id",
            sa.Uuid(),
            sa.ForeignKey(
                "actuals_feeds.id", name="actual_observations_feed_id_fkey", ondelete="CASCADE"
            ),
            nullable=True,
        ),
    )
    op.drop_constraint("uq_actual_observations_reading", "actual_observations", type_="unique")
    op.drop_index("ix_actual_observations_lookup", table_name="actual_observations")
    op.drop_index("ix_actual_observations_revised", table_name="actual_observations")
    op.create_unique_constraint(
        "uq_actual_observations_reading",
        "actual_observations",
        ["feed_id", "series_key", "target_date", "revised_at"],
    )
    op.create_index(
        "ix_actual_observations_lookup",
        "actual_observations",
        ["feed_id", "series_key", "target_date"],
    )
    op.create_index(
        "ix_actual_observations_revised", "actual_observations", ["feed_id", "revised_at"]
    )
    op.create_index("ix_actual_observations_dataset", "actual_observations", ["dataset_id"])

    for column, table, index in RUN_REFERENCES:
        op.add_column(
            "forecast_runs",
            sa.Column(
                column,
                sa.Uuid(),
                sa.ForeignKey(
                    f"{table}.id", name=f"forecast_runs_{column}_fkey", ondelete="SET NULL"
                ),
                nullable=True,
            ),
        )
        op.create_index(index, "forecast_runs", [column])
    op.add_column("forecast_runs", sa.Column("actuals_check", sa.String(32), nullable=True))

    _feed_scored_runs()


def _feed_scored_runs() -> None:
    bind = op.get_bind()
    scored = bind.execute(
        sa.text(
            "SELECT id, dataset_id, time_column, target_column, frequency, aggregation "
            "FROM forecast_runs WHERE scored_at IS NOT NULL"
        )
    ).all()

    feeds: dict[tuple[object, ...], uuid.UUID] = {}
    for run_id, dataset_id, time_column, target_column, frequency, aggregation in scored:
        measure = (dataset_id, time_column, target_column, frequency, aggregation)
        if measure not in feeds:
            feeds[measure] = uuid.uuid4()
            bind.execute(
                sa.text(
                    "INSERT INTO actuals_feeds "
                    "(id, dataset_id, name, time_column, target_column, frequency, aggregation) "
                    "VALUES (:id, :dataset_id, :name, :time_column, :target_column, "
                    ":frequency, :aggregation)"
                ),
                {
                    "id": feeds[measure],
                    "dataset_id": dataset_id,
                    "name": f"{target_column} actuals ({frequency}, {aggregation})"[:300],
                    "time_column": time_column,
                    "target_column": target_column,
                    "frequency": frequency,
                    "aggregation": aggregation,
                },
            )
        bind.execute(
            sa.text("UPDATE forecast_runs SET actuals_feed_id = :feed WHERE id = :run"),
            {"feed": feeds[measure], "run": run_id},
        )

    by_dataset: dict[object, list[uuid.UUID]] = defaultdict(list)
    for measure, feed_id in feeds.items():
        by_dataset[measure[0]].append(feed_id)

    for dataset_id, feed_ids in by_dataset.items():
        if len(feed_ids) == 1:
            bind.execute(
                sa.text(
                    "UPDATE actual_observations SET feed_id = :feed WHERE dataset_id = :dataset"
                ),
                {"feed": feed_ids[0], "dataset": dataset_id},
            )


def downgrade() -> None:
    op.drop_column("forecast_runs", "actuals_check")
    for column, _, index in reversed(RUN_REFERENCES):
        op.drop_index(index, table_name="forecast_runs")
        op.drop_column("forecast_runs", column)

    op.drop_index("ix_actual_observations_dataset", table_name="actual_observations")
    op.drop_index("ix_actual_observations_revised", table_name="actual_observations")
    op.drop_index("ix_actual_observations_lookup", table_name="actual_observations")
    op.drop_constraint("uq_actual_observations_reading", "actual_observations", type_="unique")
    op.create_unique_constraint(
        "uq_actual_observations_reading",
        "actual_observations",
        ["dataset_id", "series_key", "target_date", "revised_at"],
    )
    op.create_index(
        "ix_actual_observations_lookup",
        "actual_observations",
        ["dataset_id", "series_key", "target_date"],
    )
    op.create_index(
        "ix_actual_observations_revised", "actual_observations", ["dataset_id", "revised_at"]
    )
    op.drop_column("actual_observations", "feed_id")

    op.drop_table("actuals_feeds")
    op.drop_table("dataset_versions")
    op.drop_column("datasets", "content_sha256")
