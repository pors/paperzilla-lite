import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import ValidationError

from paperzilla_lite.arxiv import Arxiv
from paperzilla_lite.matching import probe
from paperzilla_lite.store import Store
from paperzilla_lite.worker import refresh

NOW = datetime(2026, 12, 18, 4, 0, tzinfo=UTC)
TODAY = "2026-12-18"


def item(number, title="Maintaining repositories over a semester", extra="", stamp="2026-12-17"):
    return f"""<record><header><datestamp>{stamp}</datestamp></header>
    <metadata><arXivRaw xmlns="http://arxiv.org/OAI/arXivRaw/">
    <id>2612.{number:05d}</id><version version="v1"><date>Thu, 17 Dec 2026 10:00:00 GMT</date></version>
    <title>{title}</title><authors>A. Reader</authors><abstract>We compare methods using real project histories.</abstract>
    <categories>cs.SE cs.AI</categories>{extra}
    </arXivRaw></metadata></record>"""


def page(items="", token=""):
    return httpx.Response(
        200,
        text=f"""<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">
        <responseDate>2026-12-18T04:00:00Z</responseDate>
        <ListRecords>{items}<resumptionToken>{token}</resumptionToken></ListRecords></OAI-PMH>""",
    )


def classify(req, invalid=False):
    assert req.headers["authorization"] == "Bearer only-in-tests"
    assert req.url.path == "/v1/chat/completions"
    prompt = json.loads(req.content)
    inputs = json.loads(prompt["messages"][1]["content"])
    assert "brief" not in inputs["criteria"]
    result = []
    for paper in inputs["records"]:
        tier = {"Leaderboard": "irrelevant", "Code review": "adjacent"}.get(
            paper["title"], "direct"
        )
        result.append(
            dict(id=paper["id"], tier=tier, interest="Maintenance", reason="Study duration")
        )
    if invalid:
        result[-1]["id"] = "not-in-batch"
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(result)}}]})


async def test_realistic_preview_and_cache(store, profile):
    calls = []

    def handler(request):
        if request.method == "POST":
            calls.append(request)
            return classify(request)
        params = parse_qs(request.url.query.decode())
        assert request.url.host == "oaipmh.arxiv.org"
        assert "authorization" not in request.headers
        if "resumptionToken" in params:
            assert sorted(params) == ["resumptionToken", "verb"]
            return page(
                item(2, "Leaderboard")
                + item(3, "Code review")
                + item(4, extra='<version version="v2"/>')
            )
        return page(item(1) + item(7, stamp="2026-12-14"), "next")

    assert store.listing()["status"] == "setup_required"
    store.save(profile)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        source = Arxiv(http, 0)
        await refresh(store, source, http, NOW)
        listing = store.listing(TODAY)
        assert listing["total"] == listing["screened"] == 3
        assert [p["id"] for p in listing["papers"]] == ["2612.00001v1"]
        assert store.listing(TODAY, "all")["count"] == 3
        assert len(calls) == 1
        store.save(profile.model_copy(update={"brief": "All", "adjacent": True}))
        assert store.listing(TODAY)["count"] == 2
        await refresh(store, source, http, NOW)
        assert store.listing(TODAY)["count"] == 2
        assert len(calls) == 1
        store.save(profile.model_copy(update={"interests": ["Alternative"]}))
        await refresh(store, source, http, NOW)
        assert len(calls) == 2
        await probe(http, store.cfg)


async def test_failed_page_has_no_checkpoint(store, profile):
    def handler(r):
        if r.url.params.get("resumptionToken"):
            return httpx.Response(500)
        return page(item(1), "more")

    store.save(profile)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        await refresh(store, Arxiv(http, 0), http, NOW)
    assert store.listing(TODAY)["status"] == "incomplete"
    with store.db() as db:
        assert db.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0] == 0


async def test_quiet_day_and_late_paper(store, profile):
    store.save(profile)
    papers = []

    def handler(r):
        return page("".join(papers)) if r.method == "GET" else classify(r)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        source = Arxiv(http, 0)
        await refresh(store, source, http, NOW)
        assert store.listing(TODAY)["status"] == "no_publications"
        papers.append(item(20, stamp=TODAY))
        await refresh(store, source, http, NOW + timedelta(hours=6))
        assert store.listing(TODAY)["total"] == 0
        assert store.listing("2026-12-19")["count"] == 1


async def test_input_cap_and_bad_results_are_visible(store, profile):
    store = Store(replace(store.cfg, daily_limit=1))
    store.save(profile)
    count = 0

    def handler(r):
        nonlocal count
        if r.method == "GET":
            return page(item(5))
        count += 1
        return classify(r, invalid=True)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        source = Arxiv(http, 0)
        await refresh(store, source, http, NOW)
        assert count == 0
        assert store.get("run")["issues"] == ["daily_input_limit"]
        assert store.listing(TODAY)["preview_source_day"] == "2026-12-17"
        store = Store(replace(store.cfg, daily_limit=500000))
        await refresh(store, source, http, NOW)
        assert count == 2
        assert store.listing(TODAY)["preview_source_day"] == "2026-12-17"
        assert store.listing(TODAY)["status"] == "incomplete"
        assert store.listing(TODAY)["screened"] == 0


async def test_pagination(store, profile):
    def handler(r):
        return page("".join(item(i) for i in range(25))) if r.method == "GET" else classify(r)

    store.save(profile)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        await refresh(store, Arxiv(http, 0), http, NOW)
    page1 = store.listing(TODAY)
    page2 = store.listing(TODAY, cursor=page1["next_cursor"])
    assert len(page1["papers"]) == 20 and len(page2["papers"]) == 5
    assert len({p["id"] for p in page1["papers"] + page2["papers"]}) == 25
    assert (
        store.listing(TODAY, scope="all", cursor=page1["next_cursor"])["status"] == "list_changed"
    )


@pytest.mark.parametrize(
    "bad", [{"subjects": ["cs.NOPE"]}, {"timezone": "No/Such"}, {"morning": "30:45"}]
)
def test_reject_invalid_profile(profile, bad):
    with pytest.raises(ValidationError):
        profile.model_validate({**profile.model_dump(), **bad})


async def test_unmonitored_days_are_not_quiet_days(store, profile):
    def handler(req):
        return page(item(1)) if req.method == "GET" else classify(req)

    store.save(profile)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        await refresh(store, Arxiv(http, 0), http, NOW)
    source = store.listing("2026-12-17")
    assert source["status"] == "outside_coverage" and TODAY in source["next"]
    assert store.listing("2020-01-01")["status"] == "outside_coverage"
    assert store.listing("9999-12-31")["status"] == "not_yet_available"
    assert store.listing(TODAY)["status"] == "ready"


async def test_quiet_edition_survives_later_refresh(store, profile):
    store.save(profile)
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: page())) as http:
        source = Arxiv(http, 0)
        await refresh(store, source, http, NOW)
        await refresh(store, source, http, NOW + timedelta(days=1))
    assert store.listing(TODAY)["status"] == "no_publications"
    assert store.listing("2026-12-17")["status"] == "outside_coverage"


def test_preparing_advises_when_to_poll(store, profile):
    created = store.save(profile)
    assert created["run"]["retry_after_seconds"] > 0
    result = store.listing()
    assert result["status"] == "preparing" and result["retry_after_seconds"] > 0
