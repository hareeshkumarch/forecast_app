from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from collections.abc import Sequence

from app.core.errors import AppError
from app.core.logging import configure_logging
from app.database.session import session_scope
from app.services import artifact_service, forecast_service


def _say(payload: dict[str, object]) -> None:
    sys.stdout.write(json.dumps(payload, indent=2, default=str) + "\n")


async def check() -> int:
    async with session_scope() as session:
        report = await artifact_service.check(session)
    _say(report.as_dict())
    return 0 if report.recoverable and not report.unrecoverable else 1


async def push() -> int:
    async with session_scope() as session:
        tracked = await artifact_service.track_untracked(session)
        pushed = await artifact_service.push_pending(session, limit=1_000_000)
    _say(
        {
            "tracked": tracked,
            "stored": pushed.stored,
            "missing": pushed.missing,
            "failed": pushed.failed,
        }
    )
    return 0 if not (pushed.missing or pushed.failed) else 1


async def restore() -> int:
    async with session_scope() as session:
        outcome = await artifact_service.restore_all(session)
    _say({"present": outcome.present, "restored": outcome.restored, "failed": outcome.failed})
    return 0 if not outcome.failed else 1


async def reproduce(run_id: uuid.UUID) -> int:
    async with session_scope() as session:
        result = await forecast_service.reproduce(session, run_id)
    _say(
        {
            "run_id": result.run_id,
            "dataset_version": result.version,
            "model": result.model,
            "reproduced_model": result.reproduced_model,
            "periods": result.periods,
            "max_relative_difference": result.max_difference,
            "matched": result.matched,
        }
    )
    return 0 if result.matched else 1


def parse(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m app.recovery",
        description=(
            "Check, copy and restore the dataset versions and exports the database refers to, "
            "and reproduce a past forecast from them."
        ),
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="Say whether every referenced file has a copy in the bucket.")
    commands.add_parser("push", help="Copy every referenced file the bucket does not hold yet.")
    commands.add_parser("restore", help="Fetch every referenced file this instance is missing.")
    again = commands.add_parser(
        "reproduce", help="Run a completed forecast again from its pinned version and compare."
    )
    again.add_argument("run_id", type=uuid.UUID)
    return parser.parse_args(argv)


async def run(arguments: argparse.Namespace) -> int:
    try:
        if arguments.command == "reproduce":
            return await reproduce(arguments.run_id)
        return await {"check": check, "push": push, "restore": restore}[arguments.command]()
    except AppError as exc:
        _say({"error": exc.message})
        return 1


def main(argv: Sequence[str] | None = None) -> int:
    arguments = parse(argv)
    configure_logging()
    return asyncio.run(run(arguments))


if __name__ == "__main__":
    sys.exit(main())
