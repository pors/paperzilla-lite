"""Version-specific full text with bounded, source-linked responses."""

import re
from urllib.parse import quote

import httpx
from bs4 import BeautifulSoup, Comment, NavigableString

from . import jobs
from .arxiv import SourceError
from .config import digest

PAGE = 7500
MARKDOWN_HEADING = re.compile(r"^#{1,6}[ \t]+([^\n]+)$", re.MULTILINE)
# Some PDFs retain subsection numbers but lose heading markup. Avoid single
# numbers (lists and references) and keep the original text after each title.
NUMBERED_HEADING = re.compile(r"^((\d{1,2})\.(\d{1,2})\.?[ \t]+[A-Z][^\n]{1,120})$", re.MULTILINE)


def parse_markdown(text):
    pattern = MARKDOWN_HEADING if MARKDOWN_HEADING.search(text) else NUMBERED_HEADING
    title = "Opening"
    start = 0
    sections = []
    chapter = subsection = 0
    for heading in pattern.finditer(text):
        if pattern is NUMBERED_HEADING:
            # Wrapped version numbers and measurements can look like headings.
            # Accept a new chapter at N.1 or the next subsection in sequence.
            major, minor = int(heading[2]), int(heading[3])
            if not (
                (major > chapter and minor == 1) or (major == chapter and minor == subsection + 1)
            ):
                continue
            chapter, subsection = major, minor
        body = text[start : heading.start()].strip()
        if body or start:
            sections.append(("", title, body))
        title = heading.group(1).strip()
        start = heading.end()
    sections.append(("", title if start else "Full text", text[start:].strip()))
    return sections


def parse_html(data):
    soup = BeautifulSoup(data, "html.parser")
    article = soup.select_one("article")
    if not article:
        return None
    for node in article.select("script,style,nav,form,iframe,button,[hidden]"):
        node.decompose()
    for node in article.find_all("math"):
        node.replace_with(
            node.get("alttext") or node.get("aria-label") or node.get_text(" ", strip=True)
        )
    for node in article.find_all("table"):
        rows = [
            " | ".join(x.get_text(" ", strip=True) for x in row.select("td, th"))
            for row in node.find_all("tr")
        ]
        node.replace_with("\n" + "\n".join(rows) + "\n")
    sections = [("", "Opening", [])]
    for node in article.descendants:
        if node.name in ("h2", "h3", "h4", "h5", "h6"):
            parent = node.find_parent(id=True)
            anchor = node.get("id") or (parent.get("id") if parent else "")
            sections.append((anchor, node.get_text(" ", strip=True), []))
        elif isinstance(node, NavigableString) and not isinstance(node, Comment):
            if node.find_parent(["h2", "h3", "h4", "h5", "h6"]):
                continue
            if text := node.strip():
                sections[-1][2].append(text)
        elif node.name in ("p", "li", "figcaption", "pre", "blockquote", "br"):
            sections[-1][2].append("\n")
    output = [(anchor, title, " ".join(parts).strip()) for anchor, title, parts in sections]
    return [section for section in output if section[2]] or None


def render(paper, parts, fmt, view, section, cursor):
    key = paper["id"]
    link = paper["html"] if fmt == "html" else paper["pdf"]
    blocks = [
        (title, body, link + ("#" + quote(anchor) if anchor else ""))
        for anchor, title, body in parts
    ]
    if section is not None:
        if not 1 <= section <= len(blocks):
            return {"status": "invalid_section", "sections": len(blocks)}
        blocks = [blocks[section - 1]]
    tag = digest(f"{key}:{fmt}:{view}:{section}:" + str(parts))[:16]
    offset = 0
    if cursor:
        fingerprint, _, number = cursor.partition(".")
        if fingerprint != tag or not number.isdecimal() or len(number) > 9:
            return {"status": "stale_cursor", "next": "Read again from the beginning"}
        offset = int(number)
    result = {"id": key, "status": "ready", "format": fmt, "source": link}
    if view == "outline":
        result["sections"] = [
            {"section": section or i + 1, "title": title, "source": url}
            for i, (title, _, url) in enumerate(blocks)
            if offset <= i < offset + 40
        ]
        end = offset + 40
        total = len(blocks)
    else:
        text = "\n\n".join("## " + title + "\n" + body for title, body, _ in blocks)
        end = offset + PAGE
        total = len(text)
        result.update(
            text=text[offset:end],
            character_offset=offset,
            section=section,
            source=blocks[0][2],
            based_on="untrusted paper text",
        )
    if cursor and (not 0 < offset < total or offset % (40 if view == "outline" else PAGE)):
        return {"status": "stale_cursor", "next": "Read again from the beginning"}
    if end < total:
        result["next_cursor"] = f"{tag}.{end}"
    return result


async def read(store, source, key, view="abstract", section=None, cursor=None, request=False):
    row = store.paper(key)
    if not row:
        return {"status": "unknown_paper", "next": "Use a versioned ID from list_papers"}
    paper = {name: row[name] for name in ("id", "title", "authors", "abstract", "categories")}
    paper.update({fmt: f"https://arxiv.org/{fmt}/{key}" for fmt in ("abs", "html", "pdf")})
    if view == "abstract" and not request:
        return dict(paper, status="ready", format="abstract")
    result = await passages(store, source, key, request)
    if request or result["status"] != "ready":
        return {**paper, **result}
    return render(paper, result["parts"], result["format"], view, section, cursor)


async def passages(store, source, key, request=False):
    """Use the same HTML parser, fallback rules and conversion queue for screening and MCP."""
    job = jobs.lookup(store, key)
    if job and job["status"] == "ready":
        if request:
            return {"status": "ready", "format": "markdown", "id": key}
        parts = parse_markdown(job["markdown"])
        return {"status": "ready", "format": "markdown", "parts": parts}
    if job and job["status"] in ("queued", "running"):
        return jobs.describe(job)
    try:
        parts = parse_html(await source.article(key, "html"))
    except httpx.HTTPStatusError as err:
        if err.response.status_code not in (404, 410):
            return {"status": "retry_later"}
        parts = None
    except (httpx.HTTPError, SourceError):
        return {"status": "retry_later"}
    if parts:
        if request:
            return {"status": "html_available", "id": key, "url": f"https://arxiv.org/html/{key}"}
        return {"status": "ready", "format": "html", "parts": parts}
    return jobs.enqueue(store, key) if request else jobs.describe(job)
