"""Run python -m app.worker to consume jobs independently of FastAPI."""
import logging
import os
import signal
import threading
from contextlib import contextmanager
from urllib.parse import urlparse

import httpx2

from . import jobs, reports
from .pdf import render

log = logging.getLogger(__name__)


class LocalQueue:
    claim = staticmethod(jobs.claim)
    finish = staticmethod(jobs.finish)


class RemoteQueue:
    """Only the API host touches SQLite. Remote consumers use private worker routes."""
    def __init__(self, url, token):
        parsed = urlparse(url)
        if parsed.scheme != "https" and not (
            parsed.scheme == "http" and parsed.hostname in {"localhost","127.0.0.1","api"}
        ):
            raise ValueError("Use HTTPS for remote workers")
        if not token or len(token) < 32:
            raise ValueError("Set SPECULIX_WORKER_TOKEN to a shared secret of at least 32 characters")
        self.url = url.rstrip("/") + "/internal/pdf"
        self.headers = {"Authorization":"Bearer " + token}

    def claim(self):
        res = httpx2.post(self.url+"/claim", headers=self.headers, timeout=15, trust_env=False)
        res.raise_for_status()
        return res.json()

    def finish(self, report_id, lease, pdf):
        res = httpx2.post(f"{self.url}/{report_id}", content=pdf or b"",
                          headers={**self.headers,"X-Lease":lease,"Content-Type":"application/pdf"},
                          timeout=15, trust_env=False)
        if res.status_code == 409:
            return False
        res.raise_for_status()
        return True


def process_one(queue):
    job = queue.claim()
    if job is None:
        return False
    try:
        pdf = render(job)
    except Exception:
        log.exception("Rendering failed for report %s", job["report_id"])
        pdf = None
    queue.finish(job["report_id"],job["lease"],pdf)
    return True


def consume(queue, stop):
    while not stop.is_set():
        try:
            if not process_one(queue):
                stop.wait(1)
        except Exception:
            log.exception("PDF queue unavailable")
            stop.wait(5)


@contextmanager
def pool(queue, count):
    if not 0 <= count <= 16:
        raise ValueError("SPECULIX_WORKERS must be between 0 and 16")
    stop = threading.Event()
    threads = [threading.Thread(target=consume, args=(queue,stop), daemon=True,
                                name=f"pdf-{i}") for i in range(count)]
    for thread in threads:
        thread.start()
    try:
        yield
    finally:
        stop.set()
        for thread in threads:
            thread.join(timeout=16)


def main():
    url = os.getenv("SPECULIX_API_URL")
    if url:
        queue = RemoteQueue(url,os.getenv("SPECULIX_WORKER_TOKEN"))
    else:
        reports.initialize()
        queue = LocalQueue()
    count = int(os.getenv("SPECULIX_WORKERS","2"))
    if not count:
        raise ValueError("A standalone worker needs at least one consumer")
    shutdown = threading.Event()
    for sig in (signal.SIGTERM,signal.SIGINT):
        signal.signal(sig,lambda *_: shutdown.set())
    with pool(queue,count):
        shutdown.wait()


if __name__ == "__main__":
    main()
