"""The API owns SQLite and downloads. Only a private file spool crosses containers."""

import asyncio
import secrets
import time
from pathlib import Path

from .arxiv import IDENTIFIER

MAX_TEXT = 8 * 1024 * 1024
TIMEOUT = 180
FORMAT = "markitdown-v1"


def lookup(store, key):
    with store.db() as db:
        return db.execute("SELECT * FROM jobs WHERE id=? AND version=?", (key, FORMAT)).fetchone()


def describe(row):
    if not row:
        return {"status": "conversion_available"}
    reply = {"status": row["status"]}
    if row["status"] in ("queued", "running"):
        reply["retry_after_seconds"] = 8
    if row["reason"]:
        reply["reason"] = row["reason"]
    return reply


def enqueue(store, key):
    if not IDENTIFIER.fullmatch(key) or not store.paper(key):
        return {"status": "unknown_paper"}
    now = time.time()
    with store.db(True) as db:
        row = db.execute("SELECT * FROM jobs WHERE id=?", (key,)).fetchone()
        if (
            row
            and row["version"] == FORMAT
            and (row["status"] != "failed" or row["updated"] > now - 300)
        ):
            return describe(row)
        db.execute(
            """INSERT OR REPLACE INTO jobs(id,job,status,updated,version)
                      VALUES(?,?,'queued',?,?)""",
            (key, secrets.token_hex(16), now, FORMAT),
        )
    return {"status": "queued", "retry_after_seconds": 8}


def publish(path: Path, data: bytes):
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def finish(store, job, markdown=None, reason=None):
    with store.db(True) as db:
        db.execute(
            "UPDATE jobs SET status=?,markdown=?,reason=?,updated=? WHERE job=?",
            ("failed" if reason else "ready", markdown, reason, time.time(), job),
        )
    for suffix in ("pdf", "tmp", "md", "error", "part"):
        (store.cfg.work / f"{job}.{suffix}").unlink(missing_ok=True)


async def tick(store, source):
    with store.db(True) as db:
        row = db.execute("""SELECT job,id,status,updated FROM jobs WHERE status IN ('queued','running')
                       ORDER BY status DESC,updated LIMIT 1""").fetchone()
        if not row:
            return
        job = row["job"]
        if row["status"] == "queued":
            db.execute("UPDATE jobs SET status='running',updated=? WHERE job=?", (time.time(), job))
    base = store.cfg.work / job
    result = base.with_suffix(".md")
    if result.is_file() and not result.is_symlink() and result.stat().st_size <= MAX_TEXT:
        text = result.read_text(encoding="utf-8", errors="replace").strip()
        if text:
            finish(store, job, markdown=text)
            return
    if result.exists() or base.with_suffix(".error").exists():
        finish(store, job, reason="No usable text or conversion limit reached")
        return
    if row["status"] == "running" and time.time() - row["updated"] > TIMEOUT:
        finish(store, job, reason="Converter timed out or unavailable")
        return
    # A restart during download leaves a running job without a published PDF.
    if not base.with_suffix(".pdf").exists():
        try:
            async with asyncio.timeout(45):
                pdf = await source.article(row["id"], "pdf")
            if b"%PDF-" not in pdf[:1024]:
                raise ValueError("Invalid PDF")
            publish(base.with_suffix(".pdf"), pdf)
        except Exception:
            finish(store, job, reason="PDF unavailable or download limit reached")
