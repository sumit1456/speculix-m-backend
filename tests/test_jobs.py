from io import BytesIO
import time
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from app import jobs, reports, worker
from app.main import app


def batch(n):
    return dict(event="Test",source="CSV",students=[
        dict(name=f"Student {i}",grade="8",roll=f"{i:03}",scores=[88,69,60,82,33,50,98])
        for i in range(n)])


@pytest.fixture
def local(tmp_path,monkeypatch):
    monkeypatch.setenv("SPECULIX_DB",str(tmp_path/"jobs.db"))
    monkeypatch.setenv("SPECULIX_WORKERS","0")
    monkeypatch.delenv("SPECULIX_WORKER_TOKEN",raising=False)
    with TestClient(app) as client:
        yield client


def test_hundred(local):
    started=time.monotonic()
    assert local.post("/api/reports",json=batch(100)).status_code==201
    with worker.pool(worker.LocalQueue(),2):
        while time.monotonic()-started<30:
            progress=jobs.progress(1)
            if progress["status"]=="completed":
                break
            time.sleep(.05)
    assert progress["counts"]["completed"]==100
    assert all(j["attempts"]==1 for j in progress["jobs"])
    response=local.get("/api/reports/1/download")
    with ZipFile(BytesIO(response.content)) as z:
        assert len(set(z.namelist()))==100
        assert z.testzip() is None
        for name in z.namelist():
            pdf=z.read(name)
            assert pdf.startswith(b"%PDF-") and pdf.rstrip().endswith(b"%%EOF")
    print("100 reports + ZIP:",round(time.monotonic()-started,2),"s",len(response.content),"bytes")
    assert local.get("/api/reports/1/jobs/1/pdf").content.startswith(b"%PDF")
    assert local.get("/api/reports/2/jobs/1/pdf").status_code==404
    assert local.delete("/api/reports/1").status_code==204
    with reports.connect() as db:
        for table in ("pdf_jobs","pdf_files"):
            assert db.execute("SELECT count(*) FROM "+table).fetchone()[0]==0


def test_recovery_cancel_partial(local):
    local.post("/api/reports",json=batch(3))
    assert local.get("/api/reports/1/download").status_code==409
    old=jobs.claim()
    with reports.connect() as db:
        db.execute("UPDATE pdf_jobs SET available=-1 WHERE report_id=1")
    reports.initialize()
    new=jobs.claim()
    assert old["report_id"]==new["report_id"]==1
    assert not jobs.finish(1,old["lease"])
    assert jobs.finish(1,new["lease"],worker.render(new))
    late=jobs.claim()
    assert local.post("/api/reports/1/cancel").json()=={"cancelled":2}
    assert not jobs.finish(late["report_id"],late["lease"])
    with ZipFile(BytesIO(local.get("/api/reports/1/download").content)) as z:
        assert z.namelist()==["Student_0_000_B1_R1.pdf"]
    assert local.post("/api/reports/1/retry").json()=={"queued":2}
    assert jobs.progress(1)["counts"]["completed"]==1


def test_retries(local):
    local.post("/api/reports",json=batch(1))
    for i in range(4):
        with reports.connect() as db:
            db.execute("UPDATE pdf_jobs SET available=0")
        job=jobs.claim()
        jobs.finish(1,job["lease"])
    assert jobs.claim() is None
    assert jobs.progress(1)["counts"]["failed"]==1
    assert jobs.retry(1)=={"queued":1}


def test_remote(local,monkeypatch):
    local.post("/api/reports",json=batch(1))
    path="/internal/pdf/claim"
    assert local.post(path).status_code==404
    token="test-only"*5
    monkeypatch.setenv("SPECULIX_WORKER_TOKEN",token)
    assert local.post(path).status_code==401
    def post(url,**kwargs):
        kwargs.pop("timeout")
        kwargs.pop("trust_env")
        return local.post(url.removeprefix("http://api:8000"),**kwargs)
    monkeypatch.setattr(worker.httpx2,"post",post)
    queue=worker.RemoteQueue("http://api:8000",token)
    assert worker.process_one(queue)
    assert not worker.process_one(queue)
    assert local.get("/api/reports/1/jobs").json()["counts"]["completed"]==1


def test_student_filenames(local, tmp_path):
    from urllib.parse import unquote
    data = batch(2)
    for student in data["students"]:
        student.update(name="आर्या Shah /../", roll="A/01")
    local.post("/api/reports",json=data)
    for _ in range(2):
        assert worker.process_one(worker.LocalQueue())
    folder = tmp_path / "reports"
    names = {p.name for p in folder.iterdir()}
    assert len(names)==2 and all(name.startswith("आर्या_Shah_A_01_") for name in names)
    with ZipFile(BytesIO(local.get("/api/reports/1/download").content)) as z:
        assert set(z.namelist())==names
    pdf=local.get("/api/reports/1/jobs/1/pdf")
    name=unquote(pdf.headers["content-disposition"].split("''")[1])
    assert name in names and (folder/name).read_bytes()==pdf.content
    assert local.delete("/api/reports/1").status_code==204
    assert not list(folder.iterdir())


def test_legacy_pdf_migration(local,tmp_path):
    local.post("/api/reports",json=batch(1))
    pdf=worker.render(jobs.claim())
    with reports.connect() as db:
        db.execute("DROP TABLE pdf_files")
        db.execute("CREATE TABLE pdf_files(report_id INTEGER PRIMARY KEY, content BLOB NOT NULL)")
        db.execute("INSERT INTO pdf_files VALUES (1,?)",(pdf,))
        db.execute("UPDATE pdf_jobs SET status='completed'")
    reports.initialize()
    reports.initialize()
    assert (tmp_path/"reports"/"Student_0_000_B1_R1.pdf").read_bytes()==pdf
    assert local.get("/api/reports/1/jobs/1/pdf").content==pdf
