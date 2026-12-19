import asyncio
import time

import httpx

from paperzilla_lite import converter, jobs
from paperzilla_lite.arxiv import Arxiv
from paperzilla_lite.reader import read
from paperzilla_lite.store import Store

HTML = """<html><body><article><section id="S1"><h2>Methods</h2>
<p>Baseline was a manual review by three maintainers. <math alttext="x+y"></math></p>
<table><tr><td>Speed</td><td>5</td></tr></table><figure><figcaption>Test caption.</figcaption></figure>
<script>bad_script()</script></section><section id="S2"><h2>Results</h2><p>More research.</p>
</section></article></body></html>"""


def pdf_bytes():
    # A tiny, original, searchable one-page PDF. Offsets are measured in bytes.
    instructions = b"BT /F1 14 Tf 40 720 Td (A three week study of manual code review and continuous integration.) Tj ET"
    objects = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Count 1/Kids[3 0 R]>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Resources<</Font<</F1 4 0 R>>>>/Contents 5 0 R>>",
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
        b"<</Length %d>>\nstream\n" % len(instructions) + instructions + b"\nendstream",
    ]
    data = b"%PDF-1.4\n"
    xref = b"xref\n0 6\n0000000000 65535 f \n"
    for i, body in enumerate(objects, 1):
        xref += b"%010d 00000 n \n" % len(data)
        data += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    return (
        data + xref + b"trailer\n<</Size 6/Root 1 0 R>>\nstartxref\n%d\n" % len(data) + b"%%EOF\n"
    )


async def test_html_sections_and_sources(store, paper):
    calls = []

    def handler(req):
        calls.append(req.url.path)
        return httpx.Response(200, text=HTML)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        source = Arxiv(http, 0)
        assert (await read(store, source, paper))["format"] == "abstract"
        assert not calls
        outline = await read(store, source, paper, "outline")
        assert outline["sections"][0]["title"] == "Methods"
        result = await read(store, source, paper, "full", section=1)
        assert result["source"].endswith(paper + "#S1")
        for value in ("manual review", "x+y", "Speed | 5", "Test caption"):
            assert value in result["text"]
        assert "bad_script" not in result["text"] and "More research" not in result["text"]
        assert (await read(store, source, paper, request=True))["status"] == "html_available"
        assert all(path == "/html/" + paper for path in calls)
        assert not jobs.lookup(store, paper)


async def test_temporary_fetch_error_never_queues(store, paper):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(500))
    ) as http:
        source = Arxiv(http, 0)
        assert (await read(store, source, paper, request=True))["status"] == "retry_later"
        assert not jobs.lookup(store, paper)
        assert (await read(store, source, "https://other.invalid", request=True))[
            "status"
        ] == "unknown_paper"


async def test_real_markdown_only_when_requested(store, paper):
    downloads = []

    def handler(req):
        if req.url.path.startswith("/html/"):
            return httpx.Response(404)
        downloads.append(req.url.path)
        return httpx.Response(200, content=pdf_bytes())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        source = Arxiv(http, 0)
        assert (await read(store, source, paper, "full"))["status"] == "conversion_available"
        assert not downloads and not jobs.lookup(store, paper)
        result = await asyncio.gather(*(read(store, source, paper, request=True) for _ in range(2)))
        assert [x["status"] for x in result] == ["queued", "queued"]
        await jobs.tick(Store(store.cfg), source)
        assert (await read(store, source, paper, "full"))["status"] == "running"
        (path,) = store.cfg.work.glob("*.pdf")
        await asyncio.to_thread(converter.process, path)
        await jobs.tick(store, source)
        ready = await read(store, source, paper, "full")
        assert ready["status"] == "ready", ready
        assert ready["format"] == "markdown" and "manual code review" in ready["text"]
        assert (await read(store, source, paper, request=True))["status"] == "ready"
        assert downloads == ["/pdf/" + paper]
        assert not list(store.cfg.work.iterdir())


async def test_interrupted_job_reports_failure(store, paper):
    jobs.enqueue(store, paper)
    with store.db(True) as db:
        db.execute("UPDATE jobs SET status='running',updated=?", (time.time() - 400,))
    await jobs.tick(store, None)
    assert jobs.lookup(store, paper)["status"] == "failed"
    assert jobs.enqueue(store, paper)["status"] == "failed"


async def test_version_bound_cursor(store, paper):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200, text=HTML.replace("More research.", "long paper " * 1200)
            )
        )
    ) as http:
        src = Arxiv(http, 0)
        first = await read(store, src, paper, "full")
        second = await read(store, src, paper, "full", cursor=first["next_cursor"])
        assert second["character_offset"] == len(first["text"])
        invalid = await read(store, src, paper, "full", section=1, cursor=first["next_cursor"])
        assert invalid["status"] == "stale_cursor"


async def test_outline_keeps_section_number_when_selected(store, paper):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, text=HTML))
    ) as http:
        source = Arxiv(http, 0)
        outline = await read(store, source, paper, "outline", section=2)
        entry = outline["sections"][0]
        assert entry["section"] == 2
        result = await read(store, source, paper, "full", section=entry["section"])
        assert result["source"] == entry["source"]
        assert "More research." in result["text"]


async def test_cursor_past_end_has_no_empty_success(store, paper):
    jobs.enqueue(store, paper)
    jobs.finish(store, jobs.lookup(store, paper)["job"], markdown="Content " * 1200)
    first = await read(store, None, paper, "full")
    tag = first["next_cursor"].split(".")[0]
    invalid = await read(store, None, paper, "full", cursor=f"{tag}.15000")
    assert invalid["status"] == "stale_cursor"


async def test_markdown_numbered_sections_preserve_text(store, paper):
    text = "Overview\n4.1 Methods\nFirst group.\n4.2 Main Evaluation\nWithin groups.\n1. Smith"
    jobs.enqueue(store, paper)
    jobs.finish(store, jobs.lookup(store, paper)["job"], markdown=text)
    outline = await read(store, None, paper, "outline")
    titles = [s["title"] for s in outline["sections"]]
    assert titles == ["Opening", "4.1 Methods", "4.2 Main Evaluation"]
    section = await read(store, None, paper, "full", section=3)
    assert "Within groups." in section["text"] and "1. Smith" in section["text"]
    assert "First group." not in section["text"]
    full = await read(store, None, paper, "full")
    assert "Overview" in full["text"] and "First group." in full["text"]


async def test_markdown_prefers_explicit_headings(store, paper):
    jobs.enqueue(store, paper)
    jobs.finish(
        store, jobs.lookup(store, paper)["job"], markdown="# Method\n4.2 Units\n## Data\nOK"
    )
    outline = await read(store, None, paper, "outline")
    assert [s["title"] for s in outline["sections"]] == ["Method", "Data"]
    result = await read(store, None, paper, "full", section=1)
    assert "4.2 Units" in result["text"]


async def test_wrapped_version_strings_are_not_headings(store, paper):
    text = (
        "We tested model\n3.8 Small in this study.\n2.1 Setup\nBaseline.\n"
        "2.2 Results\nModel\n3.8 Small did well.\n2.3 Limitations\nReplication needed."
    )
    jobs.enqueue(store, paper)
    jobs.finish(store, jobs.lookup(store, paper)["job"], markdown=text)
    outline = await read(store, None, paper, "outline")
    assert [s["title"] for s in outline["sections"]] == [
        "Opening",
        "2.1 Setup",
        "2.2 Results",
        "2.3 Limitations",
    ]
    results = await read(store, None, paper, "full", section=3)
    assert "3.8 Small did well." in results["text"]
