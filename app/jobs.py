"""SQLite is the source of truth for both embedded and external workers."""
import json
from urllib.parse import quote
import secrets
import time
import zipfile
from collections import Counter
from contextlib import closing
from tempfile import SpooledTemporaryFile

from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import StreamingResponse

from .reports import connect
from . import storage

router = APIRouter(prefix="/api/reports", tags=["PDF jobs"])
MAX_ATTEMPTS = 4
LEASE_SECONDS = 90
MAX_BYTES = 2_000_000


def claim():
    """Lease one student atomically. Rendering never holds a database lock."""
    now = time.time()
    with closing(connect()) as db, db:
        due = "status IN ('pending','processing') AND available<=?"
        if not db.execute("SELECT 1 FROM pdf_jobs WHERE " + due + " LIMIT 1", (now,)).fetchone():
            return None
        db.execute("BEGIN IMMEDIATE")
        db.execute("""
          UPDATE pdf_jobs SET status='failed', finished=?, error='Worker timed out', lease=NULL
          WHERE status='processing' AND available<=? AND attempts>=?
        """, (now, now, MAX_ATTEMPTS))
        row = db.execute("""
          SELECT j.report_id,r.name,r.grade,r.roll,r.scores,r.next_step,b.event,b.style
          FROM pdf_jobs j JOIN reports r ON j.report_id=r.id JOIN batches b ON r.batch_id=b.id
          WHERE """ + due + " ORDER BY available, j.report_id LIMIT 1", (now,)).fetchone()
        if not row:
            return None
        token = secrets.token_hex(24)
        db.execute("""
          UPDATE pdf_jobs SET status='processing', attempts=attempts+1, started=?,
            available=?, lease=?, error=NULL WHERE report_id=?
        """, (now, now+LEASE_SECONDS, token, row["report_id"]))
        return {**row, "scores": json.loads(row["scores"]), "lease": token}


def finish(report_id, lease, pdf=None):
    """Fence stale workers, including jobs deleted and recreated with the same ID."""
    now = time.time()
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""
            SELECT attempts,started,id,batch_id,name,roll FROM pdf_jobs
            JOIN reports ON id=report_id WHERE report_id=? AND lease=?
            AND status='processing' AND available>?
        """, (report_id, lease, now)).fetchone()
        if not row:
            return False
        if pdf and len(pdf) <= MAX_BYTES and pdf.startswith(b"%PDF-") and pdf.rstrip().endswith(b"%%EOF"):
            try:
                name = storage.write(row, pdf)
            except OSError:
                pdf = None
            else:
                db.execute("INSERT INTO pdf_files VALUES (?,?)", (report_id, name))
                status, error = "completed", None
        else:
            pdf = None
        if pdf is None:
            status = "pending" if row["attempts"] < MAX_ATTEMPTS else "failed"
            error = "PDF generation failed"
        db.execute("""
            UPDATE pdf_jobs SET status=?, lease=NULL, available=?, error=?, finished=?,
              duration_ms=? WHERE report_id=?
        """, (status, now+2**(row["attempts"]-1), error, None if status=="pending" else now,
              max(0, round((now-row["started"])*1000)), report_id))
        return True


def check_batch(db, batch_id):
    if not db.execute("SELECT 1 FROM batches WHERE id=?", (batch_id,)).fetchone():
        raise HTTPException(404, "Batch not found")


@router.get("/{batch_id}/jobs")
def progress(batch_id: int):
    with closing(connect()) as db:
        rows = db.execute("""
          SELECT report_id,status,attempts,error,duration_ms,finished FROM pdf_jobs
          JOIN reports ON reports.id=report_id WHERE batch_id=? ORDER BY report_id
        """, (batch_id,)).fetchall()
        if not rows:
            check_batch(db, batch_id)
    counts = Counter(pending=0, processing=0, completed=0, failed=0, cancelled=0)
    counts.update(r["status"] for r in rows)
    active = counts["processing"] + counts["pending"]
    status = ("processing" if counts["processing"] else "pending" if active else
              "failed" if counts["failed"] else "cancelled" if counts["cancelled"] else "completed")
    return {"total":len(rows), "counts":counts, "status":status,
            "finished":None if active else max((r["finished"] for r in rows), default=None),
            "jobs":[dict(r) for r in rows]}


@router.post("/{batch_id}/cancel")
def cancel(batch_id: int):
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        check_batch(db, batch_id)
        count = db.execute("""
          UPDATE pdf_jobs SET status='cancelled',finished=?,lease=NULL,error=NULL
          WHERE status IN ('pending','processing')
          AND report_id IN (SELECT id FROM reports WHERE batch_id=?)
        """, (time.time(),batch_id)).rowcount
    return {"cancelled":count}


@router.post("/{batch_id}/retry")
def retry(batch_id: int):
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        check_batch(db, batch_id)
        count = db.execute("""
          UPDATE pdf_jobs SET status='pending',available=0,attempts=0,finished=NULL,
            started=NULL,error=NULL,duration_ms=NULL WHERE status IN ('failed','cancelled')
            AND report_id IN (SELECT id FROM reports WHERE batch_id=?)
        """, (batch_id,)).rowcount
    return {"queued":count}


def read_pdf(row):
    try:
        return (storage.directory() / row["filename"]).read_bytes()
    except FileNotFoundError:
        raise HTTPException(409, "PDF file missing from report storage")


@router.get("/{batch_id}/jobs/{report_id}/pdf")
def download(batch_id: int, report_id: int):
    with closing(connect()) as db:
        row = db.execute("""
          SELECT id,filename FROM reports LEFT JOIN pdf_files ON report_id=id
          WHERE batch_id=? AND id=?
        """, (batch_id,report_id)).fetchone()
        if not row:
            raise HTTPException(404, "Student report not found")
        if not row["filename"]:
            raise HTTPException(409, "PDF is not ready")
        return Response(read_pdf(row),media_type="application/pdf",headers={
            "Content-Disposition":"attachment; filename*=UTF-8''" + quote(row["filename"]), "Cache-Control":"no-store"})


@router.get("/{batch_id}/download")
def archive(batch_id: int):
    # Bound RAM and release the SQLite snapshot before streaming to a slow client.
    output = SpooledTemporaryFile(max_size=4*1024*1024)
    try:
        with closing(connect()) as db, zipfile.ZipFile(output, "w") as z:
            check_batch(db, batch_id)
            for row in db.execute("""
                SELECT id,filename FROM reports JOIN pdf_files ON report_id=id
                WHERE batch_id=? ORDER BY id
            """, (batch_id,)):
                z.writestr(row["filename"], read_pdf(row))
            if not z.filelist:
                raise HTTPException(409, "No completed PDFs yet")
        output.seek(0)
    except Exception:
        output.close()
        raise

    def chunks():
        with output:
            while chunk := output.read(65536):
                yield chunk

    return StreamingResponse(chunks(), media_type="application/zip", headers={
        "Content-Disposition":f'attachment; filename="reports-{batch_id}.zip"', "Cache-Control":"no-store"})
