from __future__ import annotations

import asyncio
import multiprocessing
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass, field
from datetime import datetime, timezone

try:
    from datetime import UTC
except ImportError:
    UTC = timezone.utc  # noqa: UP017
from typing import Any

from app.core.config import settings
from app.core.logging import get_logger
from app.core.workspace import active as active_workspace
from app.models.enums import RunStatus

logger = get_logger(__name__)


_QUEUE_MAXSIZE = 64
_LATEST_MAXSIZE = 2_048


def as_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


@dataclass(slots=True)
class ProgressEvent:
    run_id: uuid.UUID
    status: RunStatus
    progress: float
    stage: str
    message: str | None = None
    selected_model: str | None = None
    error: str | None = None
    queue_ahead: int | None = None
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": str(self.run_id),
            "status": self.status.value,
            "progress": round(self.progress, 4),
            "stage": self.stage,
            "message": self.message,
            "selected_model": self.selected_model,
            "error": self.error,
            "queue_ahead": self.queue_ahead,
            "updated_at": self.updated_at.isoformat(),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> ProgressEvent:
        raw_updated = payload.get("updated_at")
        return cls(
            run_id=uuid.UUID(str(payload["run_id"])),
            status=RunStatus(payload["status"]),
            progress=float(payload["progress"]),
            stage=str(payload["stage"]),
            message=payload.get("message"),
            selected_model=payload.get("selected_model"),
            error=payload.get("error"),
            queue_ahead=(
                int(payload["queue_ahead"]) if payload.get("queue_ahead") is not None else None
            ),
            updated_at=as_utc(datetime.fromisoformat(raw_updated))
            if raw_updated
            else datetime.now(UTC),
        )


@dataclass
class ProgressBus:
    _subscribers: dict[uuid.UUID, set[asyncio.Queue[ProgressEvent]]] = field(default_factory=dict)

    _latest: dict[uuid.UUID, ProgressEvent] = field(default_factory=dict)

    def publish(self, event: ProgressEvent) -> None:
        current = self._latest.get(event.run_id)
        if current is not None:
            terminal = (RunStatus.COMPLETED, RunStatus.FAILED)
            if current.status in terminal:
                return
            if event.status not in terminal and (
                event.progress < current.progress or event.updated_at <= current.updated_at
            ):
                logger.debug("Ignored an out-of-order progress frame for run %s", event.run_id)
                return
        self._latest.pop(event.run_id, None)
        self._latest[event.run_id] = event
        self._trim_latest()
        for queue in list(self._subscribers.get(event.run_id, ())):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                try:
                    queue.get_nowait()
                    queue.put_nowait(event)
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    logger.debug("Dropped a progress frame for run %s", event.run_id)

    def latest(self, run_id: uuid.UUID) -> ProgressEvent | None:
        return self._latest.get(run_id)

    async def subscribe(self, run_id: uuid.UUID) -> AsyncGenerator[ProgressEvent, None]:
        queue: asyncio.Queue[ProgressEvent] = asyncio.Queue(maxsize=_QUEUE_MAXSIZE)
        self._subscribers.setdefault(run_id, set()).add(queue)

        try:
            replay = self._latest.get(run_id)
            if replay is not None:
                yield replay
                if replay.status in (RunStatus.COMPLETED, RunStatus.FAILED):
                    return

            while True:
                event = await queue.get()
                yield event
                if event.status in (RunStatus.COMPLETED, RunStatus.FAILED):
                    return
        finally:
            subscribers = self._subscribers.get(run_id)
            if subscribers is not None:
                subscribers.discard(queue)
                if not subscribers:
                    self._subscribers.pop(run_id, None)
            self._trim_latest()

    def forget(self, run_id: uuid.UUID) -> None:
        self._latest.pop(run_id, None)
        self._subscribers.pop(run_id, None)

    def _trim_latest(self) -> None:
        if len(self._latest) <= _LATEST_MAXSIZE:
            return
        terminal = (RunStatus.COMPLETED, RunStatus.FAILED)
        for run_id, event in list(self._latest.items()):
            if len(self._latest) <= _LATEST_MAXSIZE:
                break
            if event.status in terminal and not self._subscribers.get(run_id):
                self._latest.pop(run_id, None)


progress_bus = ProgressBus()


_worker_channel: Any | None = None


_STOP = None


_BLAS_THREAD_VARS = (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
)


def _pin_blas_threads() -> None:
    explicit = bool(os.environ.get("FORECAST_BLAS_THREADS", "").strip())
    threads = str(max(1, settings.forecast_blas_threads))
    for name in _BLAS_THREAD_VARS:
        if explicit:
            os.environ[name] = threads
        else:
            os.environ.setdefault(name, threads)


WARM_UP_FRAME = "warm_up"


@dataclass(frozen=True, slots=True)
class WarmUp:
    pid: int
    seconds: float
    error: str | None = None


def _adopt_channel(channel: Any, warm: bool = False) -> None:
    global _worker_channel
    if hasattr(os, "setpgrp"):
        os.setpgrp()
    _pin_blas_threads()
    _worker_channel = channel
    if warm:
        _report_warm_up(_warm_up())


def _warm_up() -> WarmUp:
    started = time.perf_counter()
    error: str | None = None
    try:
        from app.forecasting.warmup import rehearse

        rehearse()
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    return WarmUp(os.getpid(), round(time.perf_counter() - started, 3), error)


def _report_warm_up(report: WarmUp) -> None:
    if _worker_channel is None:
        return
    try:
        _worker_channel.put_nowait(
            {WARM_UP_FRAME: {"pid": report.pid, "seconds": report.seconds, "error": report.error}}
        )
    except Exception:
        logger.debug("Could not report this worker's warm-up", exc_info=True)


def _deliver(payload: dict[str, Any]) -> None:
    try:
        progress_bus.publish(ProgressEvent.from_dict(payload))
    except Exception:
        logger.debug("Discarded a malformed progress frame from a worker", exc_info=True)


def publish_progress(event: ProgressEvent) -> None:
    progress_bus.publish(event)

    if _worker_channel is not None:
        try:
            _worker_channel.put_nowait(event.to_dict())
        except Exception:
            logger.debug("Could not forward progress to the parent", exc_info=True)

    if settings.distributed:
        try:
            from celery import current_task

            task_id = getattr(getattr(current_task, "request", None), "id", None)
            if task_id:
                current_task.update_state(state="PROGRESS", meta=event.to_dict())
        except Exception:
            logger.debug("Could not update Celery progress metadata", exc_info=True)

    if settings.progress_channel_url:
        _publish_over_the_channel(event)


_channel_publishes: set[asyncio.Future[None]] = set()
_channel_sender: ThreadPoolExecutor | None = None


def _publish_over_the_channel(event: ProgressEvent) -> None:
    from app.services.progress_relay import publish_from_worker

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        publish_from_worker(event)
        return

    global _channel_sender
    if _channel_sender is None:
        _channel_sender = ThreadPoolExecutor(max_workers=1, thread_name_prefix="progress")

    future = loop.run_in_executor(_channel_sender, publish_from_worker, event)
    _channel_publishes.add(future)
    future.add_done_callback(_channel_publishes.discard)


async def flush_channel_publishes() -> None:
    loop = asyncio.get_running_loop()
    while True:
        pending = [
            future
            for future in tuple(_channel_publishes)
            if not future.done() and future.get_loop() is loop
        ]
        if not pending:
            return
        await asyncio.gather(*pending, return_exceptions=True)


def still_running() -> list[asyncio.Task[Any]]:
    from app.services import forecast_service

    return [task for task in forecast_service.in_flight() if not task.done()]


MODEL_SEARCH = "model"
SERIES_CHUNK = "series"


FIT_TIMED_OUT = (
    "The forecast took longer than the configured limit. Try a shorter horizon or fewer "
    "validation folds."
)
SERIES_TIMED_OUT = "Fitting this series ran out of time."
WORKER_LOST = (
    "The forecast worker stopped unexpectedly, most likely because it ran out of memory. "
    "Try fewer candidate models or a shorter history."
)


class ShuttingDown(RuntimeError): ...


class FitTimedOut(TimeoutError): ...


class WorkerLost(RuntimeError): ...


@dataclass(slots=True)
class Waiting:
    run_id: uuid.UUID
    kind: str
    queued_at: float
    sequence: int
    admitted: asyncio.Future[None]
    workspace_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class SlotSnapshot:
    run_id: uuid.UUID
    running: int
    waiting: int
    ahead: int
    waiting_since: float | None


class Scheduler:
    def __init__(self) -> None:
        self._slots = 0
        self._held: dict[uuid.UUID, int] = {}
        self._owners: dict[uuid.UUID, uuid.UUID | None] = {}
        self._waiting: list[Waiting] = []
        self._sequence = 0
        self._closed = False

    @property
    def slots(self) -> int:
        return self._slots or max(1, settings.forecast_workers)

    @property
    def running(self) -> int:
        return sum(self._held.values())

    @property
    def queued(self) -> int:
        return len(self._waiting)

    def _held_by_workspace(self, workspace_id: uuid.UUID | None) -> int:
        return sum(
            count
            for run_id, count in self._held.items()
            if self._owners.get(run_id) == workspace_id
        )

    def _priority(self, waiter: Waiting) -> tuple[int, int, int]:
        return (
            self._held_by_workspace(waiter.workspace_id),
            self._held.get(waiter.run_id, 0),
            waiter.sequence,
        )

    def _ahead_of(self, waiter: Waiting) -> int:
        mine = self._priority(waiter)
        return sum(1 for other in self._waiting if self._priority(other) < mine)

    def snapshot(self) -> list[SlotSnapshot]:
        runs = set(self._held) | {waiter.run_id for waiter in self._waiting}
        rows = []
        for run_id in runs:
            mine = [waiter for waiter in self._waiting if waiter.run_id == run_id]
            first = min(mine, key=lambda waiter: waiter.sequence, default=None)
            rows.append(
                SlotSnapshot(
                    run_id=run_id,
                    running=self._held.get(run_id, 0),
                    waiting=len(mine),
                    ahead=self._ahead_of(first) if first is not None else 0,
                    waiting_since=first.queued_at if first is not None else None,
                )
            )
        return sorted(rows, key=lambda row: (-row.running, row.ahead))

    def position_of(self, run_id: uuid.UUID) -> int | None:
        mine = [waiter for waiter in self._waiting if waiter.run_id == run_id]
        if not mine:
            return None
        return self._ahead_of(min(mine, key=lambda waiter: waiter.sequence))

    async def acquire(
        self,
        run_id: uuid.UUID,
        kind: str,
        on_wait: Callable[[int], Awaitable[None]] | None = None,
    ) -> None:
        if self._closed:
            raise ShuttingDown(
                "This server is restarting and is not starting new model work. The run is "
                "retryable and will say so."
            )

        workspace_id = active_workspace()
        if not self._waiting and self.running < self.slots:
            self._held[run_id] = self._held.get(run_id, 0) + 1
            self._owners[run_id] = workspace_id
            return

        self._sequence += 1
        waiter = Waiting(
            run_id=run_id,
            kind=kind,
            queued_at=time.monotonic(),
            sequence=self._sequence,
            admitted=asyncio.get_running_loop().create_future(),
            workspace_id=workspace_id,
        )
        self._waiting.append(waiter)
        try:
            _announce_wait(self)
            if on_wait is not None:
                try:
                    await on_wait(self._ahead_of(waiter))
                except Exception:
                    logger.warning(
                        "Could not announce the queue position for run %s.",
                        run_id,
                        exc_info=True,
                    )
            await waiter.admitted
        except BaseException:
            if waiter in self._waiting:
                self._waiting.remove(waiter)
            elif waiter.admitted.done() and not waiter.admitted.cancelled():
                self._release(run_id)
            raise

    def release(self, run_id: uuid.UUID) -> None:
        self._release(run_id)

    def _release(self, run_id: uuid.UUID) -> None:
        remaining = self._held.get(run_id, 0) - 1
        if remaining > 0:
            self._held[run_id] = remaining
        else:
            self._held.pop(run_id, None)
            self._owners.pop(run_id, None)
        self._promote()

    def _promote(self) -> None:
        promoted = False
        while self._waiting and self.running < self.slots:
            waiter = min(self._waiting, key=self._priority)
            self._waiting.remove(waiter)
            if waiter.admitted.done():
                continue
            self._held[waiter.run_id] = self._held.get(waiter.run_id, 0) + 1
            self._owners[waiter.run_id] = waiter.workspace_id
            waiter.admitted.set_result(None)
            promoted = True
        if promoted or self._waiting:
            _announce_wait(self)

    def close(self) -> None:
        self._closed = True
        for waiter in self._waiting:
            if not waiter.admitted.done():
                waiter.admitted.cancel()
        self._waiting.clear()

    @property
    def closed(self) -> bool:
        return self._closed

    def forget_all(self) -> None:
        for waiter in self._waiting:
            if not waiter.admitted.done():
                waiter.admitted.cancel()
        self._waiting.clear()
        self._held.clear()
        self._owners.clear()
        self._closed = False


scheduler = Scheduler()


announce_wait: Any | None = None


def _announce_wait(current: Scheduler) -> None:
    if announce_wait is None:
        return
    seen: set[uuid.UUID] = set()
    for waiter in current._waiting:
        if waiter.kind != MODEL_SEARCH or waiter.run_id in seen:
            continue
        seen.add(waiter.run_id)
        try:
            announce_wait(waiter.run_id, current._ahead_of(waiter), current.slots)
        except Exception:
            logger.debug("Could not announce a queue position", exc_info=True)


def _in_daemonic_process() -> bool:
    return bool(multiprocessing.current_process().daemon)


TASKKILL_TIMEOUT_SECONDS = 5.0


def _kill_worker(pid: int) -> None:
    if sys.platform == "win32":
        _kill_tree_on_windows(pid)
        return
    try:
        os.killpg(pid, signal.SIGKILL)
        return
    except (AttributeError, OSError):
        pass
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        logger.debug("Forecast worker %d had already exited", pid, exc_info=True)


def _kill_tree_on_windows(pid: int) -> None:
    try:
        finished = subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            timeout=TASKKILL_TIMEOUT_SECONDS,
            check=False,
        )
        if finished.returncode == 0:
            return
    except (OSError, subprocess.SubprocessError):
        logger.debug("taskkill could not end forecast worker %d", pid, exc_info=True)
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        logger.debug("Forecast worker %d had already exited", pid, exc_info=True)


class ExecutorRegistry:
    def __init__(self) -> None:
        self._idle: list[ProcessPoolExecutor] = []
        self._busy: set[ProcessPoolExecutor] = set()
        self._context: Any | None = None
        self._channel: Any | None = None
        self._drain: threading.Thread | None = None
        self.warmups: dict[int, WarmUp] = {}
        self.replaced = 0

    @property
    def inline(self) -> bool:
        return settings.distributed or _in_daemonic_process()

    @property
    def started(self) -> bool:
        return self._context is not None

    @property
    def _workers(self) -> int:
        return max(1, settings.forecast_workers)

    def start(self) -> None:
        if self.started or self.inline:
            return
        workers = self._workers
        self._context = multiprocessing.get_context("spawn")
        self._channel = self._context.Queue(maxsize=_QUEUE_MAXSIZE * workers)
        self.warmups = {}
        self._idle = [self._spawn() for _ in range(workers)]
        logger.info("Started forecast process pool with %d worker(s).", workers)
        self.start_relay()

    def _spawn(self) -> ProcessPoolExecutor:
        executor = ProcessPoolExecutor(
            max_workers=1,
            mp_context=self._context,
            initializer=_adopt_channel,
            initargs=(self._channel, settings.forecast_warmup),
        )
        if settings.forecast_warmup:
            executor.submit(os.getpid)
        return executor

    def _checkout(self) -> ProcessPoolExecutor:
        if not self.started:
            self.start()
        executor = self._idle.pop() if self._idle else self._spawn()
        self._busy.add(executor)
        return executor

    def _checkin(self, executor: ProcessPoolExecutor) -> None:
        self._busy.discard(executor)
        if self.started and len(self._idle) < self._workers:
            self._idle.append(executor)
        else:
            executor.shutdown(wait=False, cancel_futures=True)

    def _retire(self, executor: ProcessPoolExecutor) -> None:
        self._busy.discard(executor)
        processes = dict(getattr(executor, "_processes", None) or {})
        for pid in processes:
            self.warmups.pop(pid, None)
            _kill_worker(pid)
        executor.shutdown(wait=False, cancel_futures=True)
        if not self.started:
            return
        self.replaced += 1
        if len(self._idle) + len(self._busy) < self._workers:
            self._idle.append(self._spawn())
        logger.warning("Replaced a forecast worker after a stuck, cancelled or crashed fit.")

    def _receive(self, payload: dict[str, Any]) -> None:
        if WARM_UP_FRAME in payload:
            self._record_warm_up(WarmUp(**payload[WARM_UP_FRAME]))
        else:
            _deliver(payload)

    def _record_warm_up(self, report: WarmUp) -> None:
        self.warmups[report.pid] = report
        if report.error:
            logger.warning(
                "Forecast worker %d could not finish warming up after %.2fs (%s); its first "
                "forecast will load what it needs as it goes.",
                report.pid,
                report.seconds,
                report.error,
            )
        else:
            logger.info("Forecast worker %d warmed up in %.2fs.", report.pid, report.seconds)

    def start_relay(self) -> None:
        if self._channel is None or self._drain is not None:
            return

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        channel = self._channel

        def pump() -> None:
            while True:
                try:
                    payload = channel.get()
                except (OSError, ValueError, EOFError):
                    return
                if payload is _STOP:
                    return
                try:
                    loop.call_soon_threadsafe(self._receive, payload)
                except RuntimeError:
                    return

        self._drain = threading.Thread(target=pump, name="progress-drain", daemon=True)
        self._drain.start()
        logger.info("Relaying worker progress into this process.")

    async def drain(self, seconds: float) -> int:
        if seconds <= 0:
            await flush_channel_publishes()
            return scheduler.running + len(still_running())

        scheduler.close()
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            outstanding = scheduler.running + len(still_running())
            if outstanding == 0:
                await flush_channel_publishes()
                return 0
            logger.info(
                "Waiting for %d forecast(s) to finish before shutting down (%.0fs left).",
                outstanding,
                deadline - time.monotonic(),
            )
            pending = still_running()
            if pending:
                await asyncio.wait(pending, timeout=min(2.0, deadline - time.monotonic()))
            else:
                await asyncio.sleep(min(2.0, max(0.0, deadline - time.monotonic())))
        await flush_channel_publishes()
        return scheduler.running + len(still_running())

    def shutdown(self) -> None:
        global _channel_sender
        sender, _channel_sender = _channel_sender, None
        if sender is not None:
            sender.shutdown(wait=False)
        channel, self._channel = self._channel, None
        if channel is not None:
            try:
                channel.put_nowait(_STOP)
            except Exception:
                logger.debug("Could not signal the progress drain", exc_info=True)
        self._drain = None
        if not self.started:
            return
        self._context = None
        for executor in list(self._busy):
            self._retire(executor)
        idle, self._idle = self._idle, []
        for executor in idle:
            executor.shutdown(wait=False, cancel_futures=True)
        logger.info("Forecast process pool shut down.")

    async def run(self, func: Any, *args: Any) -> Any:
        if self.inline:
            return func(*args)

        executor = self._checkout()
        try:
            future = executor.submit(func, *args)
        except BrokenProcessPool:
            self._retire(executor)
            executor = self._checkout()
            future = executor.submit(func, *args)
        try:
            return await asyncio.wait_for(
                asyncio.wrap_future(future), settings.forecast_task_soft_time_limit
            )
        except BrokenProcessPool as exc:
            raise WorkerLost(WORKER_LOST) from exc
        except TimeoutError as exc:
            if future.done():
                raise
            raise FitTimedOut(FIT_TIMED_OUT) from exc
        finally:
            if future.done() and (
                future.cancelled() or not isinstance(future.exception(), BrokenProcessPool)
            ):
                self._checkin(executor)
            else:
                self._retire(executor)

    async def run_for(
        self,
        run_id: uuid.UUID,
        kind: str,
        func: Any,
        *args: Any,
        on_wait: Callable[[int], Awaitable[None]] | None = None,
        on_start: Callable[[], Awaitable[None]] | None = None,
    ) -> Any:
        if self.inline:
            if on_start is not None:
                await on_start()
            return func(*args)

        await scheduler.acquire(run_id, kind, on_wait)
        try:
            if on_start is not None:
                await on_start()
            return await self.run(func, *args)
        finally:
            scheduler.release(run_id)


executors = ExecutorRegistry()
