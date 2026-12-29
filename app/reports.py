import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Annotated, Literal

from . import storage

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

router = APIRouter(prefix="/api/reports", tags=["Report history"])
DEFAULT_DB = Path(__file__).resolve().parents[1] / "data" / "reports.sqlite3"
Score = Annotated[int, Field(strict=True, ge=0, le=100)]


class Student(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=48)
    grade: str = Field(min_length=1, max_length=12)
    roll: str = Field(min_length=1, max_length=20)
    scores: list[Score] = Field(min_length=7, max_length=7)
    next_step: str = Field(max_length=100, default="")


class Batch(BaseModel):
    event: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
    source: Literal["CSV", "Manual"]
    style: Literal["classic", "minimal"] = "classic"
    students: list[Student] = Field(min_length=1, max_length=500)


def connect():
    path = Path(os.getenv("SPECULIX_DB", DEFAULT_DB))
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def initialize():
    with closing(connect()) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("""
          CREATE TABLE IF NOT EXISTS batches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            event TEXT NOT NULL, source TEXT NOT NULL, style TEXT NOT NULL
          );
          CREATE TABLE IF NOT EXISTS reports (
            id INTEGER PRIMARY KEY,
            batch_id INTEGER NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
            name TEXT NOT NULL, grade TEXT NOT NULL, roll TEXT NOT NULL,
            scores TEXT NOT NULL, next_step TEXT NOT NULL
          );
          CREATE INDEX IF NOT EXISTS reports_batch ON reports(batch_id);
          CREATE TABLE IF NOT EXISTS pdf_jobs (
            report_id INTEGER PRIMARY KEY REFERENCES reports(id) ON DELETE CASCADE,
            status TEXT NOT NULL DEFAULT 'pending',
            attempts INTEGER NOT NULL DEFAULT 0,
            available REAL NOT NULL DEFAULT 0,
            lease TEXT, started REAL, finished REAL, error TEXT, duration_ms INTEGER
          );
          CREATE INDEX IF NOT EXISTS pdf_ready ON pdf_jobs(status, available);
          INSERT OR IGNORE INTO pdf_jobs(report_id) SELECT id FROM reports;
        """)
        with db:
            storage.initialize(db)


@router.post("", status_code=201)
def save(batch: Batch):
    with closing(connect()) as db, db:
        batch_id = db.execute(
            "INSERT INTO batches(event,source,style) VALUES (?,?,?)",
            (batch.event, batch.source, batch.style),
        ).lastrowid
        db.executemany(
            "INSERT INTO reports(batch_id,name,grade,roll,scores,next_step) VALUES (?,?,?,?,?,?)",
            [(batch_id, s.name, s.grade, s.roll, json.dumps(s.scores), s.next_step)
             for s in batch.students],
        )
        db.execute("INSERT INTO pdf_jobs(report_id) SELECT id FROM reports WHERE batch_id=?", (batch_id,))
    return {"id": batch_id}


@router.get("")
def history(q: str = Query("", max_length=100), offset: int = Query(0, ge=0),
            limit: int = Query(15, ge=1, le=100)):
    match = """
        FROM batches b WHERE ? = '' OR instr(lower(b.event),lower(?))
        OR EXISTS (SELECT 1 FROM reports r WHERE r.batch_id=b.id AND
          (instr(lower(r.name),lower(?)) OR instr(lower(r.roll),lower(?))))
    """
    args = (q.strip(),) * 4
    with closing(connect()) as db:
        total = db.execute("SELECT count(*) " + match, args).fetchone()[0]
        count = db.execute("SELECT count(*) FROM reports").fetchone()[0]
        items = db.execute("""
          SELECT b.*, (SELECT count(*) FROM reports WHERE batch_id=b.id) AS size,
            (SELECT count(*) FROM reports r JOIN pdf_jobs j ON j.report_id=r.id
             WHERE r.batch_id=b.id AND j.status='completed') AS ready,
            (SELECT count(*) FROM reports r JOIN pdf_jobs j ON j.report_id=r.id
             WHERE r.batch_id=b.id AND j.status IN ('pending','processing')) AS active,
            (SELECT name FROM reports WHERE batch_id=b.id ORDER BY id LIMIT 1) AS first_name
          """ + match + " ORDER BY b.id DESC LIMIT ? OFFSET ?", (*args, limit, offset))
        return {"items": [dict(item) for item in items], "total": total, "reports": count}


@router.get("/{batch_id}")
def detail(batch_id: int):
    with closing(connect()) as db:
        batch = db.execute("SELECT * FROM batches WHERE id=?", (batch_id,)).fetchone()
        if not batch:
            raise HTTPException(404, "Batch not found")
        students = db.execute("""
            SELECT name,grade,roll,scores,next_step FROM reports WHERE batch_id=? ORDER BY id
        """, (batch_id,))
        return {**batch, "students": [{**r, "scores": json.loads(r["scores"])} for r in students]}


@router.delete("/{batch_id}", status_code=204)
def delete(batch_id: int):
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        files = db.execute("""SELECT filename FROM pdf_files JOIN reports ON report_id=id
                              WHERE batch_id=?""", (batch_id,)).fetchall()
        if not db.execute("DELETE FROM batches WHERE id=?", (batch_id,)).rowcount:
            raise HTTPException(404, "Batch not found")
    for row in files:
        (storage.directory() / row["filename"]).unlink(missing_ok=True)
