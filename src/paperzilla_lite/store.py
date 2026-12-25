"""Persistent per-installation state. No connection is shared across threads."""

import json
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime
from itertools import islice
from typing import Literal
from zoneinfo import ZoneInfo

from .config import SUBJECT_NAMES, Profile, Settings, digest
from .guidance import FIRST_QUESTION

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS checkpoints(subject TEXT PRIMARY KEY, stamp TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS papers(
 id TEXT PRIMARY KEY, title TEXT NOT NULL, authors TEXT NOT NULL, abstract TEXT NOT NULL,
 categories TEXT NOT NULL, stamp TEXT NOT NULL, edition TEXT NOT NULL, withdrawn INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS by_day ON papers(edition);
CREATE TABLE IF NOT EXISTS decisions(
 id TEXT REFERENCES papers(id) ON DELETE CASCADE, revision TEXT,
 tier INTEGER, interest TEXT, reason TEXT, PRIMARY KEY(id,revision));
CREATE TABLE IF NOT EXISTS usage(day TEXT PRIMARY KEY, chars INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS vectors(
 id TEXT PRIMARY KEY REFERENCES papers(id) ON DELETE CASCADE, encoder TEXT, embedding BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS rankings(
 id TEXT REFERENCES papers(id) ON DELETE CASCADE, revision TEXT,
 pool TEXT, semantic_rank INTEGER, keyword_rank INTEGER, rrf REAL, PRIMARY KEY(id,revision));
CREATE TABLE IF NOT EXISTS checks(
 id TEXT REFERENCES papers(id) ON DELETE CASCADE, revision TEXT,
 initial TEXT, state TEXT, source TEXT, evidence TEXT, PRIMARY KEY(id,revision));
CREATE TABLE IF NOT EXISTS model_usage(
 day TEXT, revision TEXT, stage TEXT, chars INTEGER, input_tokens INTEGER,
 output_tokens INTEGER, cached_tokens INTEGER, reasoning_tokens INTEGER);
CREATE TABLE IF NOT EXISTS jobs(
 id TEXT PRIMARY KEY REFERENCES papers(id) ON DELETE CASCADE, job TEXT UNIQUE,
 status TEXT, updated REAL, reason TEXT, version TEXT, markdown TEXT);
CREATE TABLE IF NOT EXISTS clients(id TEXT PRIMARY KEY, metadata TEXT, expires INTEGER);
CREATE TABLE IF NOT EXISTS grants(id TEXT PRIMARY KEY, client TEXT, name TEXT, created INTEGER);
CREATE TABLE IF NOT EXISTS credentials(
 hash TEXT PRIMARY KEY, kind TEXT, client TEXT, payload TEXT, expires INTEGER,
 grant_id TEXT REFERENCES grants(id) ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS credential_expiry ON credentials(expires);
"""
SETUP = {
    "status": "setup_required",
    "question": FIRST_QUESTION,
    "example": "I want to know whether coding agents help teams maintain real projects.",
    "next": "Ask one question at a time. Suggest subjects, exclusions, brief length and a local time. Confirm once before saving.",
}
PREPARING = {"status": "preparing", "retry_after_seconds": 8}


def issue_message(issue):
    if issue.startswith("collection_failed_"):
        return "Could not reach arXiv for " + issue.removeprefix("collection_failed_") + "."
    if issue.startswith("gap_before_"):
        return (
            "The server could not recover papers before " + issue.removeprefix("gap_before_") + "."
        )
    return {
        "daily_input_limit": "Today's model input limit was reached. Checking resumes tomorrow.",
        "provider_error": "The model request failed. Check the provider settings on the server.",
        "invalid_verdicts": "The model did not return a usable decision for every paper.",
        "embedding_error": "Local ranking failed. Check the installed MiniLM files and runtime.",
        "article_retry": "Full text is temporarily unavailable. Lite will retry.",
    }.get(issue, "Collection was interrupted. Check the server logs if this continues.")


def match_reason(row):
    """Keep the explanation limited to the evidence actually validated in the article."""
    state = row["check_state"]
    if not state:
        return row["reason"]
    if state == "pending":
        return "Waiting for a full-text check."
    if state == "unavailable":
        return "Full text was unavailable. The abstract alone was inconclusive."
    if row["tier"] == -1 or not row["evidence"]:
        return "The selected passages did not resolve the match."
    return f"From the selected passage — “{row['evidence']}”"


class Store:
    def __init__(self, cfg: Settings):
        self.cfg = cfg
        cfg.data.mkdir(parents=True, exist_ok=True, mode=0o700)
        cfg.work.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = cfg.data / "lite.sqlite3"
        with self.db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def db(self, write=False):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def get(self, key, default=None):
        with self.db() as db:
            row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, **items):
        with self.db(True) as db:
            db.executemany(
                "INSERT OR REPLACE INTO settings VALUES (?,?)",
                [(k, json.dumps(v)) for k, v in items.items()],
            )

    def profile(self):
        raw = self.get("profile")
        return Profile.model_validate(raw) if raw else None

    def save(self, p: Profile):
        old = self.profile()
        if old != p:
            changes = {"profile": p.model_dump()}
            if (
                old is None
                or old.subjects != p.subjects
                or old.revision(self.cfg) != p.revision(self.cfg)
            ):
                changes.update(run=PREPARING, due=0)
            if old is None or old.subjects != p.subjects or old.timezone != p.timezone:
                changes.update(covered_days=[], preview=None)
            self.put(**changes)
        return self.describe()

    def describe(self):
        p = self.profile()
        if not p:
            return SETUP
        return {
            "profile": p.model_dump(),
            "subjects": {code: SUBJECT_NAMES[code] for code in p.subjects},
            "run": self.get("run"),
            "next": "Use list_papers without a date for today. Scheduling a chat is a separate step in the client.",
        }

    def paper(self, paper_id):
        with self.db() as db:
            return db.execute(
                "SELECT * FROM papers WHERE id=? AND withdrawn=0", (paper_id,)
            ).fetchone()

    def candidates(
        self, p: Profile, day: str, *, since: str | None = None, matches_only=False, limit=None
    ):
        """One edition or an inclusive range, newest first, in the same order as the brief."""
        with self.db() as db:
            rows = db.execute(
                """SELECT p.*,d.tier,d.interest,d.reason,r.pool,r.rrf,r.semantic_rank,r.keyword_rank,
                          c.state AS check_state,c.source,c.evidence FROM papers p
                LEFT JOIN decisions d ON d.id=p.id AND d.revision=:revision
                LEFT JOIN rankings r ON r.id=p.id AND r.revision=:revision
                LEFT JOIN checks c ON c.id=p.id AND c.revision=:revision
                WHERE p.edition BETWEEN :start AND :end AND p.withdrawn=0
                  AND (:minimum IS NULL OR d.tier >= :minimum)
                ORDER BY p.edition DESC,d.tier DESC,r.rrf DESC,p.id""",
                {
                    "revision": p.revision(self.cfg),
                    "start": since or day,
                    "end": day,
                    "minimum": p.minimum_tier if matches_only else None,
                },
            )
            # Apply the limit after filtering cross-listed papers against the current subjects.
            watched = set(p.subjects)
            selected = (
                r
                for r in rows
                if any(c in watched or c.split(".")[0] in watched for c in r["categories"].split())
            )
            return list(islice(selected, limit))

    def empty_edition(self, day, p, run):
        """Only report a quiet day if collection actually covered that local date."""
        zone = ZoneInfo(p.timezone)
        if day in self.get("covered_days", []):
            return "no_publications", {}
        preview = self.get("preview")
        if not preview and run.get("preview_source_day") and run.get("checked"):
            # A preview can predate the per-edition coverage record on upgrade.
            checked = datetime.fromisoformat(run["checked"]).astimezone(zone)
            preview = {"source": run["preview_source_day"], "edition": checked.date().isoformat()}
        if preview and day == preview["source"]:
            return "outside_coverage", {
                "next": f"Dates select local briefs. Read the preview with date={preview['edition']}."
            }
        if day >= datetime.now(zone).date().isoformat():
            return "not_yet_available", {"next": "Check after collection for that local date."}
        return "outside_coverage", {"next": "No collection record for this local brief date."}

    def listing(
        self,
        day: str | None = None,
        scope: Literal["matches", "all"] = "matches",
        cursor: str | None = None,
    ):
        p = self.profile()
        if not p:
            return SETUP
        day = day or datetime.now(ZoneInfo(p.timezone)).date().isoformat()
        rows = self.candidates(p, day)
        screened = sum(r["tier"] is not None for r in rows)
        ranked = sum(r["rrf"] is not None for r in rows)
        filtered = sum(r["rrf"] == 0 and r["tier"] is None for r in rows)
        uncertain = sum(r["tier"] == -1 for r in rows)
        checked = sum(r["check_state"] in ("html", "markdown") for r in rows)
        selected = [r for r in rows if scope == "all" or (r["tier"] or 0) >= p.minimum_tier]
        stamp = digest(
            json.dumps(
                [
                    day,
                    scope,
                    p.revision(self.cfg),
                    [(r["id"], r["tier"], r["rrf"], r["check_state"]) for r in selected],
                ]
            )
        )[:16]
        start = 0
        if cursor:
            sig, _, n = cursor.partition(".")
            if sig != stamp or not n.isdecimal() or len(n) > 8:
                return {"status": "list_changed", "next": "Restart pagination."}
            start = int(n)
            if not 0 < start < len(selected) or start % 20:
                return {"status": "list_changed", "next": "Restart pagination."}
        end = start + 20
        results = [
            {
                "id": r["id"],
                "title": r["title"],
                "interest": r["interest"],
                "reason": match_reason(r),
                "tier": {-1: "uncertain", 0: "irrelevant", 1: "adjacent", 2: "direct"}.get(
                    r["tier"], "filtered" if r["rrf"] == 0 else "unscreened"
                ),
                "ranking": {
                    "semantic": r["semantic_rank"],
                    "keyword": r["keyword_rank"],
                    "rrf": r["rrf"],
                },
                "full_text": {
                    "status": r["check_state"],
                    "source": r["source"],
                    "evidence": r["evidence"],
                }
                if r["check_state"]
                else None,
                "url": "https://arxiv.org/abs/" + r["id"],
            }
            for r in selected[start:end]
        ]
        run = self.get("run", {})
        status = run.get("status", "preparing")
        hints = {}
        preview = self.get("preview")
        if preview and day == preview["edition"]:
            hints["preview_source_day"] = preview["source"]
        elif run.get("preview_source_day") and run.get("checked"):
            checked = datetime.fromisoformat(run["checked"]).astimezone(ZoneInfo(p.timezone))
            if day == checked.date().isoformat():
                hints["preview_source_day"] = run["preview_source_day"]
        if status == "preparing":
            hints["retry_after_seconds"] = PREPARING["retry_after_seconds"]
            hints["next"] = "Still checking papers. Results may change. Try again shortly."
        elif status == "ready":
            if not rows:
                status, hints = self.empty_edition(day, p, run)
            elif screened + filtered < len(rows) or any(
                r["check_state"] == "pending" for r in rows
            ):
                status = "incomplete"
            elif not results and uncertain:
                status = "unresolved"
                hints["next"] = (
                    "Potential matches still lack sufficient evidence. Inspect uncertain papers with scope=all."
                )
            elif not results:
                status = "no_matches"
        if status == "no_matches":
            hints["next"] = (
                "No papers met your criteria. Offer to inspect near misses with scope=all."
            )
        elif status == "no_publications":
            hints["next"] = "No new papers in the watched subjects for this brief."
        elif status == "incomplete":
            hints["next"] = (
                "Report partial coverage and the number screened. Lite will retry automatically."
            )
            hints["problems"] = [issue_message(issue) for issue in run.get("issues", [])]
        return dict(
            status=status,
            date=day,
            total=len(rows),
            screened=screened,
            ranked=ranked,
            shortlisted=ranked - filtered,
            filtered=filtered,
            full_text_checked=checked,
            uncertain=uncertain,
            count=len(selected),
            next_cursor=f"{stamp}.{end}" if end < len(selected) else None,
            papers=results,
            coverage=run,
            brief=p.brief,
            **hints,
        )

    def reserve(self, day, size):
        with self.db(True) as db:
            db.execute("INSERT OR IGNORE INTO usage VALUES (?,0)", (day,))
            return (
                db.execute(
                    "UPDATE usage SET chars=chars+? WHERE day=? AND chars+?<=?",
                    (size, day, size, self.cfg.daily_limit),
                ).rowcount
                == 1
            )

    def prune(self, cutoff):
        with self.db(True) as db:
            db.execute("DELETE FROM papers WHERE edition<?", (cutoff,))
            db.execute("DELETE FROM usage WHERE day<?", (cutoff,))
            db.execute("DELETE FROM model_usage WHERE day<?", (cutoff,))
            db.execute("DELETE FROM credentials WHERE expires<?", (time.time(),))
            db.execute(
                "DELETE FROM grants WHERE NOT EXISTS (SELECT 1 FROM credentials WHERE grant_id=grants.id)"
            )
            db.execute(
                "DELETE FROM clients WHERE expires<? AND id NOT IN (SELECT client FROM grants)",
                (time.time(),),
            )
