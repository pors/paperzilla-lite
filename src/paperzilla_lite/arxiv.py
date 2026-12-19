"""Incremental OAI-PMH collection and version-pinned article downloads."""

import asyncio
import re
import time
from datetime import date, timedelta
from email.utils import parsedate_to_datetime

import httpx
from defusedxml.ElementTree import fromstring

from .config import SUBJECTS

IDENTIFIER = re.compile(r"[0-9]{4}\.[0-9]{4,5}v[1-9][0-9]*")
ENDPOINT = "https://oaipmh.arxiv.org/oai"


class SourceError(Exception):
    pass


def parse_page(data: bytes, since: date):
    root = fromstring(data)
    err = root.find("{*}error")
    if err is not None and err.get("code") != "noRecordsMatch":
        raise SourceError("OAI request failed")
    if err is None and root.find("{*}ListRecords") is None:
        raise SourceError("Unexpected OAI document")
    response_day = date.fromisoformat(root.findtext("{*}responseDate")[:10])
    records = []
    removed = []
    for record in root.findall(".//{*}record"):
        header = record.find("{*}header")
        raw = record.find("{*}metadata/{*}arXivRaw")
        if header.get("status") == "deleted":
            removed.append(header.findtext("{*}identifier").split(":")[-1] + "v1")
            continue
        if raw is None:
            raise SourceError("OAI record missing metadata")

        def field(name, element=raw):
            return " ".join(element.findtext("{*}" + name, "").split())

        key = field("id") + "v1"
        if not IDENTIFIER.fullmatch(key):
            continue
        if re.search(
            r"\b(withdrawn by|has been withdrawn|withdraw this|paper is withdrawn)\b",
            field("comments") + " " + field("abstract"),
            re.IGNORECASE,
        ):
            removed.append(key)
            continue
        versions = raw.findall("{*}version")
        if len(versions) != 1 or versions[0].get("version") != "v1":
            continue
        # Administrative edits also change the OAI stamp. Never revive old records.
        submitted = parsedate_to_datetime(versions[0].findtext("{*}date")).date()
        if submitted < since - timedelta(days=14):
            continue
        stamp = header.findtext("{*}datestamp")
        if date.fromisoformat(stamp) < since:
            continue
        if field("title") and field("abstract"):
            records.append(
                (
                    key,
                    field("title"),
                    field("authors"),
                    field("abstract"),
                    field("categories"),
                    stamp,
                )
            )
    token = root.findtext(".//{*}resumptionToken", "").strip()
    return records, removed, token, response_day


class Arxiv:
    def __init__(self, http: httpx.AsyncClient, interval=3.1):
        self.http = http
        self.interval = interval
        self.lock = asyncio.Lock()
        self.next_request = 0.0

    async def fetch(self, url, limit, params=None):
        async with self.lock:
            await asyncio.sleep(max(0, self.next_request - time.monotonic()))
            self.next_request = time.monotonic() + self.interval
            async with self.http.stream(
                "GET",
                url,
                params=params,
                follow_redirects=False,
                headers={"User-Agent": "Paperzilla-Lite/0.1 (personal research)"},
            ) as resp:
                if resp.status_code in (429, 503):
                    retry = resp.headers.get("retry-after", "")
                    self.next_request = time.monotonic() + (
                        min(3600, int(retry)) if retry.isdecimal() else 60
                    )
                resp.raise_for_status()
                result = bytearray()
                async for part in resp.aiter_bytes():
                    if len(result) + len(part) > limit:
                        raise SourceError("arXiv response exceeded size limit")
                    result.extend(part)
                return bytes(result)

    async def article(self, identifier, kind):
        if not IDENTIFIER.fullmatch(identifier) or kind not in ("html", "pdf"):
            raise ValueError("Expected a versioned arXiv identifier")
        return await self.fetch(
            f"https://arxiv.org/{kind}/{identifier}", (24 if kind == "pdf" else 10) * 1024 * 1024
        )

    async def collect(self, subject, since):
        params = {
            "verb": "ListRecords",
            "metadataPrefix": "arXivRaw",
            "set": SUBJECTS[subject],
            "from": since.isoformat(),
        }
        records, removed = [], []
        stamp = None
        for _ in range(60):
            data = await self.fetch(ENDPOINT, 32 * 1024 * 1024, params)
            items, deleted, token, page_date = parse_page(data, since)
            stamp = stamp or page_date
            records.extend(items)
            removed.extend(deleted)
            if not token:
                return records, removed, stamp
            params = {"verb": "ListRecords", "resumptionToken": token}
        raise SourceError("Collection exceeded pagination limit")
