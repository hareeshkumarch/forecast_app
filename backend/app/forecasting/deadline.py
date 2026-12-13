from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


class FitDeadlineExceeded(Exception):
    pass


@dataclass(frozen=True, slots=True)
class FitDeadline:
    at: float
    interrupts: bool = True

    def passed(self) -> bool:
        return time.monotonic() >= self.at


_ACTIVE: ContextVar[FitDeadline | None] = ContextVar("fit_deadline", default=None)


@contextmanager
def fitting_until(at: float | None, *, interrupts: bool = True) -> Iterator[None]:
    token = _ACTIVE.set(None if at is None else FitDeadline(at, interrupts))
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def out_of_time() -> bool:
    active = _ACTIVE.get()
    return active is not None and active.passed()


def optimiser_watch() -> dict[str, Callable[[object], None]]:
    active = _ACTIVE.get()
    if active is None or not active.interrupts:
        return {}

    def stop_when_out_of_time(_parameters: object) -> None:
        if active.passed():
            raise FitDeadlineExceeded("The fit was still optimising when its time ran out.")

    return {"callback": stop_when_out_of_time}
