"""The poll thread of one provider: its feeds' jobs on one deadline queue."""

import heapq
import time

from desk_runtime.lifecycle import wait_for_stop
from desk_runtime.logging_config import get_logger
from market_data_service.config import FAILED_JOB_RETRY_SECONDS, settings

log = get_logger(settings.runtime.service_name)


def run_jobs(provider, jobs):
    """Runs each job when it is due until the process stops.

    A job does its due work and returns the seconds until it should run again. Jobs due at the
    same moment run in the given order; a job that raises runs again after a short delay. The
    queue belongs to this thread: feed state other threads change is read by the jobs.
    """
    queue = [(time.monotonic(), position, job) for position, job in enumerate(jobs)]
    heapq.heapify(queue)
    while True:
        due, position, job = queue[0]
        if wait_for_stop(max(0.0, due - time.monotonic())):
            return
        try:
            delay = job()
        except Exception:
            log.exception("feed_job_failed", provider=provider, job=job.__qualname__)
            delay = FAILED_JOB_RETRY_SECONDS
        heapq.heapreplace(queue, (time.monotonic() + delay, position, job))
