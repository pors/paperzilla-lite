"""One scheduler per installation. The stdio transport never starts another one."""

import asyncio
import logging
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from .jobs import tick
from .matching import screen
from .store import PREPARING

log = logging.getLogger(__name__)


async def refresh(store, source, http, now=None):
    now = now or datetime.now(UTC)
    profile = store.profile()
    if not profile:
        return
    local = now.astimezone(ZoneInfo(profile.timezone))
    today = local.date().isoformat()
    edition = (
        local.date() + timedelta(days=int(local.strftime("%H:%M") >= profile.morning))
    ).isoformat()
    earliest = now.date() - timedelta(days=6)
    with store.db() as db:
        stamps = dict(db.execute("SELECT subject,stamp FROM checkpoints"))
    issues = []
    store.put(run={**PREPARING, "started": now.isoformat()})
    new = {}
    withdrawn = set()
    checkpoints = []
    for subject in profile.subjects:
        last = date.fromisoformat(stamps[subject]) if subject in stamps else earliest
        if last < earliest:
            issues.append("gap_before_" + earliest.isoformat())
        try:
            records, removed, stamp = await source.collect(subject, max(earliest, last))
        except Exception as exc:
            log.warning("Collection failed for %s (%s)", subject, type(exc).__name__)
            issues.append("collection_failed_" + subject)
            continue
        new.update((r[0], r) for r in records)
        withdrawn.update(removed)
        checkpoints.append((subject, stamp.isoformat()))
    preview = not stamps or not any(s in stamps for s in profile.subjects)
    latest = max((r[-1] for r in new.values() if r[0] not in withdrawn), default=None)
    with store.db(True) as db:
        for record in new.values():
            if preview and record[-1] != latest:
                continue
            db.execute(
                """INSERT OR IGNORE INTO papers(id,title,authors,abstract,categories,stamp,edition)
                      VALUES(?,?,?,?,?,?,?)""",
                (*record, today if preview else edition),
            )
        db.executemany("UPDATE papers SET withdrawn=1 WHERE id=?", [(k,) for k in withdrawn])
        db.executemany("INSERT OR REPLACE INTO checkpoints VALUES (?,?)", checkpoints)
        # Revisit any interrupted or budget-limited batch during the recovery window.
        dates = {
            r[0]
            for r in db.execute(
                "SELECT DISTINCT edition FROM papers WHERE edition>=?", (earliest.isoformat(),)
            )
        }
    error = await screen(store, source, http, profile, dates, today)
    if error:
        issues.append(error)
    if store.profile() != profile:
        store.put(due=0, run=PREPARING)
        return
    coverage = {}
    if not issues:
        cutoff = (local.date() - timedelta(days=29)).isoformat()
        store.prune(cutoff)
        days = {day for day in store.get("covered_days", []) if day >= cutoff}
        coverage["covered_days"] = sorted(days | {today})
        if (previous := store.get("preview")) and previous["edition"] < cutoff:
            coverage["preview"] = None
    # Preserve the source date even when a later batch has to retry.
    if preview and latest:
        coverage["preview"] = {"source": latest, "edition": today}
    run = {
        "status": "incomplete" if issues else "ready",
        "issues": issues,
        "checked": now.isoformat(),
        "subjects": profile.subjects,
        "next_edition": edition,
    }
    if preview:
        run["preview_source_day"] = latest
    # Poll lightly for delayed arXiv updates. Never repeat a paid decision.
    interval = 1800 if issues else 6 * 3600
    eastern = now.astimezone(ZoneInfo("America/New_York"))
    expected = eastern.replace(hour=23, minute=15, second=0, microsecond=0)
    if expected <= eastern:
        expected += timedelta(days=1)
    store.put(run=run, due=min(now.timestamp() + interval, expected.timestamp()), **coverage)


async def monitor(store, source, http):
    while True:
        try:
            if store.profile() and store.get("due", 0) <= datetime.now(UTC).timestamp():
                await refresh(store, source, http)
        except Exception as exc:
            log.error("Monitoring interrupted (%s)", type(exc).__name__)
            store.put(
                run={"status": "incomplete", "issues": ["worker_error"]},
                due=datetime.now(UTC).timestamp() + 300,
            )
        await asyncio.sleep(5)


async def conversions(store, source):
    while True:
        try:
            await tick(store, source)
        except Exception as exc:
            log.error("Conversion queue interrupted (%s)", type(exc).__name__)
        await asyncio.sleep(2)
