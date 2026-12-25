"""Private subscriptions to the matches already screened for this reader."""

import hashlib
import json
import re
import secrets
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from html import escape
from uuid import uuid4
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

from starlette.responses import Response

from .config import digest
from .store import match_reason

TITLE = "Paperzilla Lite"
DESCRIPTION = "Recent arXiv papers matching your interests"
MEDIA = {"atom": "application/atom+xml", "rss": "application/rss+xml"}
INVALID_XML = re.compile(r"[^\x09\x0A\x0D\x20-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]")


def manage_feed(store, action):
    """Only the local CLI issues a secret. Keep the feed ID stable across key rotations."""
    with store.db(True) as db:
        if action == "disable":
            db.execute("DELETE FROM settings WHERE key='feed'")
            return "Both feed links are disabled."
        if not db.execute("SELECT 1 FROM settings WHERE key='password'").fetchone():
            raise SystemExit("Run setup before creating a feed.")
        row = db.execute("SELECT value FROM settings WHERE key='feed'").fetchone()
        if row and action == "create":
            raise SystemExit("Already enabled. Use 'feed rotate' to replace both private links.")
        feed = (
            json.loads(row[0])
            if row
            else {
                "id": uuid4().urn,
                "created": datetime.now(UTC).isoformat(timespec="seconds"),
            }
        )
        token = secrets.token_urlsafe(32)
        feed["hash"] = digest(token)
        db.execute("INSERT OR REPLACE INTO settings VALUES ('feed',?)", (json.dumps(feed),))

    hint = ""
    if store.cfg.origin.startswith("http://"):
        hint = "Use a local reader or open an SSH tunnel first. See docs/server.md.\n"
    return (
        "Paste one private link into a trusted reader. Anyone with it can read your matches.\n"
        f"{hint}"
        "These links are shown only once.\n\n"
        f"Atom  {store.cfg.origin}/feed.atom?token={token}\n"
        f"RSS   {store.cfg.origin}/feed.rss?token={token}"
    )


def recent(store):
    profile = store.profile()
    if not profile:
        return []
    zone = ZoneInfo(profile.timezone)
    today = datetime.now(zone).date()
    rows = store.candidates(
        profile,
        today.isoformat(),
        since=(today - timedelta(days=29)).isoformat(),
        matches_only=True,
        limit=100,
    )
    # The server records a local brief date, not the paper's original publication time.
    return [
        (row, datetime.fromisoformat(row["edition"]).replace(tzinfo=zone).astimezone(UTC))
        for row in rows
    ]


def description(row):
    # Both formats embed HTML inside XML. Only our own paragraph markup is trusted.
    label = "Direct match" if row["tier"] == 2 else "Related work"
    reason = match_reason(row)
    detail = f" — {escape(reason)}" if reason else ""
    return f"<p><strong>{label}</strong>{detail}</p><p>{escape(row['abstract'])}</p>"


def atom(feed, papers):
    root = ET.Element("feed", xmlns="http://www.w3.org/2005/Atom")
    ET.SubElement(root, "id").text = feed["id"]
    ET.SubElement(root, "title").text = TITLE
    ET.SubElement(root, "subtitle").text = DESCRIPTION
    ET.SubElement(ET.SubElement(root, "author"), "name").text = TITLE
    updated = datetime.fromisoformat(feed["created"])
    if papers:
        updated = max(updated, papers[0][1])
    ET.SubElement(root, "updated").text = updated.isoformat()
    # Omit rel=self so the private URL never appears in the XML.
    for row, date in papers:
        url = "https://arxiv.org/abs/" + row["id"]
        entry = ET.SubElement(root, "entry")
        ET.SubElement(entry, "id").text = url
        ET.SubElement(entry, "link", href=url, rel="alternate")
        ET.SubElement(entry, "title").text = row["title"]
        ET.SubElement(entry, "updated").text = date.isoformat()
        if row["authors"]:
            ET.SubElement(ET.SubElement(entry, "author"), "name").text = row["authors"]
        ET.SubElement(entry, "summary", type="html").text = description(row)
    return root


def rss(papers):
    root = ET.Element("rss", version="2.0", attrib={"xmlns:dc": "http://purl.org/dc/elements/1.1/"})
    channel = ET.SubElement(root, "channel")
    ET.SubElement(channel, "title").text = TITLE
    ET.SubElement(channel, "link").text = "https://arxiv.org/"
    ET.SubElement(channel, "description").text = DESCRIPTION
    for row, date in papers:
        url = "https://arxiv.org/abs/" + row["id"]
        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "guid", isPermaLink="true").text = url
        ET.SubElement(item, "link").text = url
        ET.SubElement(item, "title").text = row["title"]
        ET.SubElement(item, "pubDate").text = format_datetime(date, usegmt=True)
        if row["authors"]:
            ET.SubElement(item, "dc:creator").text = row["authors"]
        ET.SubElement(item, "description").text = description(row)
    return root


def feed_handler(store, kind):
    def serve(request):
        tokens = request.query_params.getlist("token")
        feed = store.get("feed")
        if (
            not feed
            or len(tokens) != 1
            or not secrets.compare_digest(feed["hash"], digest(tokens[0]))
        ):
            return Response(status_code=404, headers={"Cache-Control": "no-store"})

        papers = recent(store)
        root = atom(feed, papers) if kind == "atom" else rss(papers)
        xml = ET.tostring(root, encoding="unicode", xml_declaration=True)
        body = INVALID_XML.sub("", xml).encode()
        etag = f'"{hashlib.sha256(body).hexdigest()}"'
        headers = {
            "ETag": etag,
            "Cache-Control": "private, no-cache",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
            "X-Robots-Tag": "noindex",
        }
        tags = request.headers.get("if-none-match", "").split(",")
        if any(tag.strip().removeprefix("W/") in ("*", etag) for tag in tags):
            return Response(status_code=304, headers=headers)
        return Response(body, media_type=MEDIA[kind], headers=headers)

    return serve
