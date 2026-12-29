import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import reports, internal, jobs, worker


@asynccontextmanager
async def lifespan(app: FastAPI):
    reports.initialize()
    with worker.pool(worker.LocalQueue(), int(os.getenv("SPECULIX_WORKERS","2"))):
        yield


app = FastAPI(title="Speculix M", lifespan=lifespan)

cors_origins = [
    origin.strip().rstrip("/")
    for origin in os.getenv(
        "SPECULIX_CORS_ORIGINS", "https://speculix-m-frontend.amplify.app"
    ).split(",")
    if origin.strip()
]
if cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=["Content-Disposition"],
    )

app.include_router(reports.router)
app.include_router(jobs.router)
app.include_router(internal.router)


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/ping")
def ping():
    return {"status": "ok"}
