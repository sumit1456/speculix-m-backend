import os
import secrets

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from . import jobs


def authorize(authorization: str = Header("")):
    token = os.getenv("SPECULIX_WORKER_TOKEN", "")
    if len(token) < 32:
        raise HTTPException(404)
    if not secrets.compare_digest(authorization.encode(), ("Bearer "+token).encode()):
        raise HTTPException(401)


router = APIRouter(prefix="/internal/pdf", dependencies=[Depends(authorize)], include_in_schema=False)


@router.post("/claim")
def claim():
    return jobs.claim()


@router.post("/{report_id}")
async def complete(report_id: int, request: Request, x_lease: str = Header()):
    payload = bytearray()
    async for chunk in request.stream():
        if len(payload)+len(chunk) > jobs.MAX_BYTES:
            raise HTTPException(413)
        payload.extend(chunk)
    if not await run_in_threadpool(jobs.finish, report_id, x_lease, bytes(payload)):
        raise HTTPException(409, "Job lease expired or revoked")
    return {"accepted":True}
