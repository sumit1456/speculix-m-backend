"""Private PDF files, shared by the API and local queue workers."""
import os
import unicodedata
from pathlib import Path
from tempfile import NamedTemporaryFile


def directory():
    return Path(os.environ.get("SPECULIX_REPORTS_DIR", Path(__file__).resolve().parents[2] / "reports"))


def component(value, fallback):
    # Keep non-Latin names and combining marks. Bound bytes, not just characters.
    cleaned = "".join(
        ch if ch in "-'" or unicodedata.category(ch)[0] in "LMN" else " "
        for ch in unicodedata.normalize("NFC", value)
    )
    return "_".join(cleaned.split()).encode()[:100].decode(errors="ignore").strip("-_'") or fallback


def filename(row):
    name = component(row["name"], "Student")
    roll = component(row["roll"], "roll")
    return f'{name}_{roll}_B{row["batch_id"]}_R{row["id"]}.pdf'


def write(row, data):
    folder = directory()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    name = filename(row)
    with NamedTemporaryFile(dir=folder, delete=False) as temp:
        try:
            temp.write(data)
            temp.flush()
            os.fsync(temp.fileno())
            temp.close()
            os.replace(temp.name, folder / name)
        finally:
            Path(temp.name).unlink(missing_ok=True)
    return name


def initialize(db):
    directory().mkdir(mode=0o700, parents=True, exist_ok=True)
    db.execute("BEGIN IMMEDIATE")
    legacy = any(row["name"] == "content" for row in db.execute("PRAGMA table_info(pdf_files)"))
    if legacy:
        db.execute("ALTER TABLE pdf_files RENAME TO legacy_pdfs")
    db.execute("""CREATE TABLE IF NOT EXISTS pdf_files (
        report_id INTEGER PRIMARY KEY REFERENCES pdf_jobs(report_id) ON DELETE CASCADE,
        filename TEXT NOT NULL UNIQUE
    )""")
    if legacy:
        for row in db.execute("""SELECT r.id,r.batch_id,r.name,r.roll,f.content FROM reports r
                                 JOIN legacy_pdfs f ON r.id=f.report_id"""):
            db.execute("INSERT INTO pdf_files VALUES (?,?)", (row["id"],write(row,row["content"])))
        db.execute("DROP TABLE legacy_pdfs")
