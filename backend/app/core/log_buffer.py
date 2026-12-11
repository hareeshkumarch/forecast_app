from __future__ import annotations

import logging
import threading
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import count

CAPACITY = 2000
_MESSAGE_LIMIT = 4000
_TRACEBACK_LIMIT = 8000
_TRACEBACK = logging.Formatter()


@dataclass(frozen=True, slots=True)
class LogEntry:
    id: int
    at: datetime
    level: str
    levelno: int
    logger: str
    request_id: str
    message: str
    exception: str | None


class LogBuffer(logging.Handler):
    def __init__(self, capacity: int = CAPACITY) -> None:
        super().__init__()
        self.capacity = capacity
        self._entries: deque[LogEntry] = deque(maxlen=capacity)
        self._ids = count(1)
        self._guard = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = record.getMessage()[:_MESSAGE_LIMIT]
            exception = (
                _TRACEBACK.formatException(record.exc_info)[-_TRACEBACK_LIMIT:]
                if record.exc_info
                else None
            )
        except Exception:
            self.handleError(record)
            return
        with self._guard:
            self._entries.append(
                LogEntry(
                    id=next(self._ids),
                    at=datetime.fromtimestamp(record.created, UTC),
                    level=record.levelname,
                    levelno=record.levelno,
                    logger=record.name,
                    request_id=str(getattr(record, "request_id", "-")),
                    message=message,
                    exception=exception,
                )
            )

    def recent(
        self, *, level: int = logging.NOTSET, search: str | None = None, limit: int = 200
    ) -> list[LogEntry]:
        with self._guard:
            entries = list(self._entries)
        needle = (search or "").strip().lower()
        found: list[LogEntry] = []
        for entry in reversed(entries):
            if entry.levelno < level:
                continue
            if needle and needle not in _haystack(entry):
                continue
            found.append(entry)
            if len(found) == limit:
                break
        return found


def _haystack(entry: LogEntry) -> str:
    return "\n".join((entry.message, entry.logger, entry.request_id, entry.exception or "")).lower()


buffer = LogBuffer()
