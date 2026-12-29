import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

from . import reports, internal, jobs, worker


@asynccontextmanager
async def lifespan(app: FastAPI):
    reports.initialize()
    with worker.pool(worker.LocalQueue(), int(os.getenv("SPECULIX_WORKERS","2"))):
        yield


app = FastAPI(title="Speculix M", lifespan=lifespan)
app.include_router(reports.router)
app.include_router(jobs.router)
app.include_router(internal.router)


@app.get("/api/health")
def health():
    return {"status": "ok"}
