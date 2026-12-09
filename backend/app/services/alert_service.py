from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import mailer
from app.core.config import settings
from app.core.errors import NotFoundError
from app.database.base import utcnow
from app.forecasting.frequency import add_periods, period_start
from app.models.entities import (
    Alert,
    ConnectorSync,
    Dataset,
    ForecastPlan,
    ForecastPoint,
    ForecastRun,
)
from app.models.enums import (
    AlertKind,
    AlertSeverity,
    ForecastFrequency,
    PointKind,
    RunStatus,
    SyncState,
)
from app.services.job_runner import as_utc
from app.services.scoring_service import Scorecard

PLAN = "plan"
RUN = "run"
SYNC = "connector_sync"
TERMINAL = (RunStatus.COMPLETED, RunStatus.FAILED)
MAX_ALERTS = 200


@dataclass(slots=True)
class Finding:
    kind: AlertKind
    severity: AlertSeverity
    subject_type: str
    subject_id: uuid.UUID
    title: str
    message: str
    event: str
    run_id: uuid.UUID | None = None

    @property
    def fingerprint(self) -> str:
        return f"{self.kind.value}:{self.subject_type}:{self.subject_id}"


@dataclass(slots=True)
class AlertPass:
    opened: list[Alert] = field(default_factory=list)
    repeated: list[Alert] = field(default_factory=list)
    resolved: list[Alert] = field(default_factory=list)


async def list_alerts(
    session: AsyncSession, *, include_resolved: bool = False, limit: int = MAX_ALERTS
) -> list[Alert]:
    query = select(Alert)
    if not include_resolved:
        query = query.where(Alert.resolved_at.is_(None))
    query = query.order_by(
        case((Alert.resolved_at.is_(None), 0), else_=1),
        case((Alert.acknowledged_at.is_(None), 0), else_=1),
        case((Alert.severity == AlertSeverity.CRITICAL, 0), else_=1),
        Alert.last_seen_at.desc(),
        Alert.id,
    )
    return list(await session.scalars(query.limit(limit)))


async def acknowledge(session: AsyncSession, alert_id: uuid.UUID) -> Alert:
    alert = await session.get(Alert, alert_id)
    if alert is None:
        raise NotFoundError(f"No alert with id {alert_id}.")
    if alert.acknowledged_at is None:
        alert.acknowledged_at = utcnow()
        await session.flush()
    return alert


async def evaluate(session: AsyncSession) -> AlertPass:
    now = utcnow()
    open_alerts = {
        alert.fingerprint: alert
        for alert in await session.scalars(select(Alert).where(Alert.resolved_at.is_(None)))
    }
    watched = {
        (alert.kind, alert.subject_id)
        for alert in open_alerts.values()
        if alert.subject_type == RUN
    }
    findings = [
        *await _plan_findings(session, now),
        *await _run_findings(session, now, watched),
        *await _sync_findings(session, now),
    ]

    outcome = AlertPass()
    found = {finding.fingerprint: finding for finding in findings}
    for fingerprint, finding in found.items():
        alert = open_alerts.get(fingerprint)
        if alert is None:
            alert = Alert(
                kind=finding.kind,
                severity=finding.severity,
                subject_type=finding.subject_type,
                subject_id=finding.subject_id,
                fingerprint=fingerprint,
                title=finding.title[:300],
                message=finding.message,
                run_id=finding.run_id,
                last_event=finding.event[:120],
                occurrences=1,
                first_seen_at=now,
                last_seen_at=now,
            )
            session.add(alert)
            outcome.opened.append(alert)
            continue

        alert.title = finding.title[:300]
        alert.message = finding.message
        alert.severity = finding.severity
        if alert.last_event != finding.event[:120]:
            alert.last_event = finding.event[:120]
            alert.run_id = finding.run_id
            alert.occurrences += 1
            alert.last_seen_at = now
            if alert.acknowledged_at is not None:
                alert.acknowledged_at = None
                outcome.repeated.append(alert)

    for fingerprint, alert in open_alerts.items():
        if fingerprint not in found:
            alert.resolved_at = now
            outcome.resolved.append(alert)

    _notify(session, [*outcome.opened, *outcome.repeated])
    await session.flush()
    return outcome


async def _plan_findings(session: AsyncSession, now: datetime) -> list[Finding]:
    findings: list[Finding] = []
    plans = await session.scalars(select(ForecastPlan).where(ForecastPlan.enabled.is_(True)))
    for plan in plans:
        latest = await session.scalar(
            select(ForecastRun)
            .where(ForecastRun.plan_id == plan.id, ForecastRun.status.in_(TERMINAL))
            .order_by(ForecastRun.created_at.desc(), ForecastRun.id.desc())
            .limit(1)
        )
        failed_to_start = plan.last_error is not None and (
            latest is None
            or plan.last_error_at is None
            or as_utc(plan.last_error_at) >= as_utc(latest.created_at)
        )
        if failed_to_start:
            findings.append(
                Finding(
                    kind=AlertKind.RUN_FAILED,
                    severity=AlertSeverity.CRITICAL,
                    subject_type=PLAN,
                    subject_id=plan.id,
                    title=f"'{plan.name}' could not start its forecast",
                    message=plan.last_error or "",
                    event=f"start:{plan.last_error_at.isoformat() if plan.last_error_at else ''}",
                )
            )
        elif latest is not None and latest.status is RunStatus.FAILED:
            findings.append(_failed(PLAN, plan.id, f"'{plan.name}' forecast failed", latest))

        scored = await session.scalar(
            select(ForecastRun)
            .where(ForecastRun.plan_id == plan.id, ForecastRun.scored_at.is_not(None))
            .order_by(ForecastRun.created_at.desc(), ForecastRun.id.desc())
            .limit(1)
        )
        if scored is not None:
            drift = await _drift(session, PLAN, plan.id, f"'{plan.name}' is drifting", scored)
            if drift is not None:
                findings.append(drift)

        if plan.interval_minutes is not None or plan.on_new_data:
            stale = await _stale_plan(session, plan, latest, now.date())
            if stale is not None:
                findings.append(stale)
    return findings


async def _run_findings(
    session: AsyncSession, now: datetime, watched: set[tuple[AlertKind, uuid.UUID]]
) -> list[Finding]:
    since = now - timedelta(hours=settings.alert_lookback_hours)
    failed_ids = {subject for kind, subject in watched if kind is AlertKind.RUN_FAILED}
    drifting_ids = {subject for kind, subject in watched if kind is AlertKind.DRIFT}

    failed = await session.scalars(
        select(ForecastRun).where(
            ForecastRun.plan_id.is_(None),
            ForecastRun.status == RunStatus.FAILED,
            (ForecastRun.updated_at >= since) | ForecastRun.id.in_(failed_ids),
        )
    )
    findings: list[Finding] = []
    for run in failed:
        retried = await session.scalar(
            select(ForecastRun.id).where(ForecastRun.retry_of_run_id == run.id).limit(1)
        )
        if retried is None and not await _superseded(session, run):
            findings.append(_failed(RUN, run.id, f"'{run.name}' failed", run))

    scored = await session.scalars(
        select(ForecastRun).where(
            ForecastRun.plan_id.is_(None),
            ForecastRun.status == RunStatus.COMPLETED,
            ForecastRun.scored_at.is_not(None),
            (ForecastRun.scored_at >= since) | ForecastRun.id.in_(drifting_ids),
        )
    )
    for run in scored:
        if await _superseded(session, run):
            continue
        drift = await _drift(session, RUN, run.id, f"'{run.name}' is drifting", run)
        if drift is not None:
            findings.append(drift)
    return findings


async def _sync_findings(session: AsyncSession, now: datetime) -> list[Finding]:
    findings: list[Finding] = []
    rows = await session.execute(
        select(ConnectorSync, Dataset.name).join(Dataset, Dataset.id == ConnectorSync.dataset_id)
    )
    for sync, dataset_name in rows:
        if sync.state is SyncState.NEEDS_REVIEW:
            findings.append(
                Finding(
                    kind=AlertKind.STALE_INPUT,
                    severity=AlertSeverity.WARNING,
                    subject_type=SYNC,
                    subject_id=sync.id,
                    title=f"'{dataset_name}' sync is waiting for review",
                    message=sync.review_reason
                    or "The source changed shape, so new rows are held back until it is reviewed.",
                    event="review",
                )
            )
        elif (
            sync.state is SyncState.FAILING
            and sync.consecutive_failures >= settings.alert_sync_failures
        ):
            findings.append(
                Finding(
                    kind=AlertKind.STALE_INPUT,
                    severity=AlertSeverity.CRITICAL,
                    subject_type=SYNC,
                    subject_id=sync.id,
                    title=f"'{dataset_name}' sync keeps failing",
                    message=(
                        f"The last {sync.consecutive_failures} attempts failed. "
                        f"{sync.last_error or ''}"
                    ).strip(),
                    event="failing",
                )
            )
        elif sync.interval_minutes is not None and _overdue(sync, now):
            findings.append(
                Finding(
                    kind=AlertKind.STALE_INPUT,
                    severity=AlertSeverity.WARNING,
                    subject_type=SYNC,
                    subject_id=sync.id,
                    title=f"'{dataset_name}' has not synced on schedule",
                    message=(
                        "No sync has succeeded "
                        + (
                            f"since {as_utc(sync.last_success_at):%Y-%m-%d %H:%M} UTC"
                            if sync.last_success_at
                            else "yet"
                        )
                        + f", although it is set to run every {sync.interval_minutes} minutes."
                    ),
                    event="overdue",
                )
            )
    return findings


def _overdue(sync: ConnectorSync, now: datetime) -> bool:
    last = sync.last_success_at or sync.created_at
    allowance = timedelta(minutes=max(3 * (sync.interval_minutes or 0), 60))
    return last is not None and as_utc(last) + allowance < now


async def _stale_plan(
    session: AsyncSession, plan: ForecastPlan, latest: ForecastRun | None, today: date
) -> Finding | None:
    dataset = await session.get(Dataset, plan.dataset_id)
    if dataset is None or dataset.date_range_end is None:
        return None
    frequency = (
        latest.frequency
        if latest is not None
        else _frequency(plan.settings.get("frequency")) or dataset.frequency
    )
    if frequency is None:
        return None
    end = dataset.date_range_end
    if add_periods(period_start(end, frequency), settings.alert_stale_periods + 1, frequency) > (
        period_start(today, frequency)
    ):
        return None
    return Finding(
        kind=AlertKind.STALE_INPUT,
        severity=AlertSeverity.WARNING,
        subject_type=PLAN,
        subject_id=plan.id,
        title=f"'{plan.name}' is forecasting from old data",
        message=(
            f"'{dataset.name}' ends on {end.isoformat()}, more than "
            f"{settings.alert_stale_periods} {frequency.value} period(s) ago, so each new "
            "forecast starts from the same history."
        ),
        event="stale",
    )


def _frequency(value: object) -> ForecastFrequency | None:
    try:
        return ForecastFrequency(str(value)) if value else None
    except ValueError:
        return None


def _failed(subject_type: str, subject_id: uuid.UUID, title: str, run: ForecastRun) -> Finding:
    return Finding(
        kind=AlertKind.RUN_FAILED,
        severity=AlertSeverity.CRITICAL,
        subject_type=subject_type,
        subject_id=subject_id,
        title=title,
        message=run.error_message or "The forecast stopped without a recorded reason.",
        event=f"run:{run.id}",
        run_id=run.id,
    )


async def _drift(
    session: AsyncSession,
    subject_type: str,
    subject_id: uuid.UUID,
    title: str,
    run: ForecastRun,
) -> Finding | None:
    if run.scored_periods < settings.drift_alert_periods:
        return None
    forecast_total, actual_total = (
        await session.execute(
            select(
                func.coalesce(func.sum(ForecastPoint.forecast), 0.0),
                func.coalesce(func.sum(ForecastPoint.actual), 0.0),
            ).where(
                ForecastPoint.run_id == run.id,
                ForecastPoint.kind == PointKind.FORECAST,
                ForecastPoint.series_id.is_(None),
                ForecastPoint.actual.is_not(None),
            )
        )
    ).one()
    card = Scorecard(
        run_id=run.id,
        scored_periods=run.scored_periods,
        forecast_total=float(forecast_total),
        actual_total=float(actual_total),
        wmape=run.realized_wmape,
        mae=run.realized_mae,
    )
    if not card.is_drifted:
        return None

    signal = card.tracking_signal
    direction = "above" if card.forecast_total > card.actual_total else "below"
    measures = [
        f"tracking signal {signal:+.1f} (limit ±{settings.drift_tracking_signal_limit:g})"
        if signal is not None
        else None,
        f"wMAPE {card.wmape:.1f}% (limit {settings.drift_wmape_limit:g}%)"
        if card.wmape is not None
        else None,
    ]
    return Finding(
        kind=AlertKind.DRIFT,
        severity=AlertSeverity.WARNING,
        subject_type=subject_type,
        subject_id=subject_id,
        title=title,
        message=(
            f"Over {run.scored_periods} scored period(s) '{run.name}' ran {direction} actuals: "
            f"{', '.join(measure for measure in measures if measure)}."
        ),
        event=f"{run.id}:{run.scored_through.isoformat() if run.scored_through else ''}",
        run_id=run.id,
    )


async def _superseded(session: AsyncSession, run: ForecastRun) -> bool:
    newer = await session.scalar(
        select(ForecastRun.id)
        .where(
            ForecastRun.dataset_id == run.dataset_id,
            ForecastRun.target_column == run.target_column,
            ForecastRun.status == RunStatus.COMPLETED,
            ForecastRun.created_at > run.created_at,
        )
        .limit(1)
    )
    return newer is not None


def _notify(session: AsyncSession, alerts: Iterable[Alert]) -> None:
    recipients = list(settings.alert_emails)
    if not recipients or not settings.smtp_configured:
        return
    for alert in alerts:
        mailer.queue(
            session,
            recipients,
            f"[Forecast alert] {alert.title}",
            f"{alert.title}\n\n{alert.message}\n\n"
            f"Seen {alert.occurrences} time(s), first at "
            f"{as_utc(alert.first_seen_at):%Y-%m-%d %H:%M} UTC.",
        )
