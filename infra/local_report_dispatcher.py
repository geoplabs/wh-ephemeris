"""Run the production report outbox handler against LocalStack.

This small development runner invokes the same scheduled reconciliation path
used by EventBridge in production. It is deliberately not included in the
production image or Terraform deployment.
"""

from __future__ import annotations

import logging
import os
import signal
import sys
import threading
import time
from pathlib import Path


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "lambda"))

from report_dispatcher import handler  # noqa: E402


LOGGER = logging.getLogger("whathoroscope.local_report_dispatcher")
STOP = threading.Event()


def _stop(_signum: int, _frame: object) -> None:
    STOP.set()


def main() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    interval = max(1, min(300, int(os.getenv("REPORT_DISPATCH_INTERVAL_SECONDS", "5"))))
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    LOGGER.info("local report outbox dispatcher started interval_seconds=%s", interval)
    while not STOP.is_set():
        try:
            result = handler({"source": "aws.events"}, None)
            LOGGER.info(
                "local report outbox reconciliation sent=%s recovered=%s",
                result.get("sent_count", 0),
                result.get("recovered_expired_jobs", 0),
            )
        except Exception:
            LOGGER.exception("local report outbox reconciliation failed")
        STOP.wait(interval)
    LOGGER.info("local report outbox dispatcher stopped")


if __name__ == "__main__":
    main()
