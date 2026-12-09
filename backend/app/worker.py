"""The background worker: works out attendance days from the jobs the server queues.

    .venv/bin/python -m app.worker                 # runs until stopped (Ctrl-C or SIGTERM)
    .venv/bin/python -m app.worker --once          # does what is due, then exits
    .venv/bin/python -m app.worker --interval 10   # seconds between passes (default 5)

Run it next to the server (same database, same environment). Without it the
server still takes punches, but the day records, the live board and the
exception queue stop moving. Several workers are safe: a job is held by one at
a time, and one that dies is picked up again after ten minutes.
"""

import argparse
import logging
import signal
import sys
import threading
from types import FrameType

from app.core.db import engine, migrate
from app.core.logging import configure_logging
from app.modules.outbox import service as outbox
from app.modules.timesheets import service as timesheets

log = logging.getLogger("trustpunch.worker")
BATCH = 20
MAX_PASSES_ONCE = 1000


def _pass() -> dict[str, int]:
    with engine().connect() as conn:
        return timesheets.work(conn, limit=BATCH)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.worker")
    parser.add_argument("--once", action="store_true", help="do what is due and exit")
    parser.add_argument("--interval", type=float, default=5.0, help="seconds between passes")
    args = parser.parse_args(argv)
    if args.interval <= 0:
        parser.error("--interval must be more than zero")

    configure_logging()
    migrate()
    stop = threading.Event()

    def _stop(_signal: int, _frame: FrameType | None) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    total = {"queued": 0, "done": 0, "failed": 0}
    passes = 0
    while not stop.is_set():
        try:
            result = _pass()
        except Exception as e:  # noqa: BLE001 - a bad pass (database busy...) must not end the worker
            log.error("worker pass failed", extra={"error": type(e).__name__})
            result = {"queued": 0, "done": 0, "failed": 0}
            if args.once:
                return 1
        passes += 1
        for key, value in result.items():
            total[key] += value
        busy = result["done"] + result["failed"] >= BATCH
        if args.once:
            if (result["done"] + result["failed"] == 0 and result["queued"] == 0) or (
                passes >= MAX_PASSES_ONCE
            ):
                break
        elif not busy:
            stop.wait(args.interval)
    with engine().connect() as conn:
        left = outbox.counts(conn)
    print(
        f"worker: {total['done']} jobs done, {total['failed']} failed this run; "
        f"{left['waiting']} waiting, {left['failed']} given up",
        file=sys.stderr if args.once else sys.stdout,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
