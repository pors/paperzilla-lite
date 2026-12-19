"""Regression tests for local candidate ordering, provider compatibility and evidence."""

import json
from dataclasses import replace

import httpx
import pytest

from paperzilla_lite import embeddings, evidence, jobs, retrieval
from paperzilla_lite.arxiv import Arxiv
from paperzilla_lite.matching import probe, screen
from paperzilla_lite.store import Store


async def test_failure_does_not_send_all_candidates(store, profile, monkeypatch):
    store.save(profile)
    insert(store, 50)

    def broken(*args):
        raise RuntimeError("model not installed")

    def no_requests(req):
        raise AssertionError("should not reach provider")

    monkeypatch.setattr(embeddings, "similarities", broken)
    assert await run(store, no_requests) == "embedding_error"
    assert store.listing(DAY)["screened"] == 0


DAY = "2026-12-19"


def insert(store, n=1):
    with store.db(True) as db:
        db.executemany(
            "INSERT INTO papers VALUES(?,?,?,?,?,?,?,0)",
            [
                (
                    f"2612.{i:05d}v1",
                    "Graph research" if i < n else "Quantized KV Cache",
                    "Example",
                    "A controlled study across six models.",
                    "cs.AI",
                    DAY,
                    DAY,
                )
                for i in range(1, n + 1)
            ],
        )


def reply(q, tier="direct", quote=""):
    data = json.loads(json.loads(q.content)["messages"][1]["content"])
    result = [
        dict(
            id=r["id"],
            tier=tier,
            interest="Model evidence",
            reason="Check the named models",
            quote=quote,
        )
        for r in data["records"]
    ]
    return httpx.Response(
        200,
        json={
            "usage": {
                "prompt_tokens": 88,
                "completion_tokens": 12,
                "completion_tokens_details": {"reasoning_tokens": 2},
            },
            "choices": [{"message": {"content": json.dumps(result)}}],
        },
    )


async def run(store, handler):
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        return await screen(store, Arxiv(http, 0), http, store.profile(), {DAY}, DAY)


def test_rrf_windows_ties_and_bm25():
    fused = retrieval.fuse({"c": 0.5, "b": 0.5, "a": 0.8, "d": 0.1}, {"b": 4, "c": 1}, 2)
    assert fused["b"] == (2, 1, 1 / 62 + 1 / 61)
    assert fused["a"] == (1, None, 1 / 61)
    assert fused["c"] == (3, 2, 1 / 62)
    assert fused["d"] == (4, None, 0)
    docs = {1: "KV-cache quantized", 2: "cache KV", 3: "quantization", 4: "xQuantization"}
    scores = retrieval.bm25(docs, ["KV cache", "quantiz*"])
    assert set(scores) == {1, 3} and scores[1] > scores[3]


async def test_shortlist_keyword_rescue_budget_and_restart(store, profile, monkeypatch):
    profile = profile.model_copy(update={"keywords": ["quantiz*"]})
    store.save(profile)
    insert(store, 55)
    seen = []

    def mock_rank(store, rows, interests):
        return {r["id"]: -i for i, r in enumerate(rows)}

    monkeypatch.setattr(embeddings, "similarities", mock_rank)

    def handler(req):
        assert req.url.host == "provider.test"
        records = json.loads(json.loads(req.content)["messages"][1]["content"])["records"]
        seen.extend(r["id"] for r in records)
        return reply(req)

    tiny = Store(replace(store.cfg, daily_limit=1))
    assert await run(tiny, handler) == "daily_input_limit"
    assert not seen

    def forbidden(*args):
        raise AssertionError("Recomputed unchanged plan")

    monkeypatch.setattr(embeddings, "similarities", forbidden)
    assert not await run(store, handler)
    assert len(set(seen)) == len(seen) == 41
    assert "2612.00055v1" in seen[:2]
    data = store.listing(DAY, "all")
    assert data["screened"] == data["shortlisted"] == 41 and data["filtered"] == 14
    assert data["ranked"] == data["total"] == 55
    store.put(run={"status": "ready"})
    assert store.listing(DAY)["status"] == "ready"
    assert not await run(Store(store.cfg), handler)
    assert len(seen) == 41
    with store.db() as db:
        assert tuple(
            db.execute("SELECT COUNT(*),SUM(reasoning_tokens) FROM model_usage").fetchone()
        ) == (6, 12)


async def test_vectors_survive_new_profile_and_late_record(store, profile, monkeypatch):
    import numpy as np

    seen = []

    class E:
        def encode(self, texts):
            seen.extend(t for t in texts if "\n" in t)
            return [np.eye(1, 384, dtype="<f4") for t in texts]

    monkeypatch.setattr(embeddings, "encoder", E)
    store.save(profile)
    insert(store, 2)
    assert not await run(store, reply)
    store.save(profile.model_copy(update=dict(keywords=["cache"])))
    assert not await run(store, reply)
    with store.db(True) as db:
        db.execute(
            "INSERT INTO papers VALUES ('2612.00099v1','Late','A','Evaluation','cs.AI',?,?,0)",
            (DAY, DAY),
        )
    assert not await run(store, reply)
    assert len(seen) == 3
    assert store.listing(DAY)["total"] == 3
    store.prune("2026-12-20")
    with store.db() as db:
        for name in ("decisions", "vectors", "rankings", "checks", "model_usage"):
            assert db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] == 0


@pytest.mark.parametrize(
    "initial,valid", [("uncertain", True), ("irrelevant", True), ("uncertain", False)]
)
async def test_ambiguous_evidence_or_conflicting_top_hit(store, profile, initial, valid):
    store.save(profile.model_copy(update={"keywords": ["KV cache"]}))
    insert(store)
    requests = []
    evidence_text = "We evaluated 2-bit keys on six models."

    def handler(req):
        requests.append(req.url.path)
        if req.method == "GET":
            assert "authorization" not in req.headers
            return httpx.Response(
                200,
                text=f'<article><section id="test"><h2>Results</h2><p>{evidence_text}</p><script>leak</script></section></article>',
            )
        data = json.loads(json.loads(req.content)["messages"][1]["content"])
        if "passages" in data:
            assert data["passages"] == [dict(section="Results", body=evidence_text)]
            return reply(req, quote=evidence_text if valid else "This was invented by an LLM")
        return reply(req, initial)

    assert not await run(store, handler)
    assert not await run(store, handler)
    assert requests == ["/v1/chat/completions", "/html/2612.00001v1", "/v1/chat/completions"]
    result = store.listing(DAY)
    assert result["count"] == int(valid) and result["uncertain"] == int(not valid)
    assert result["full_text_checked"] == 1
    if valid:
        info = result["papers"][0]["full_text"]
        assert info["source"].endswith("#test") and info["evidence"] == evidence_text
        assert evidence_text in result["papers"][0]["reason"]
        assert "Check the named models" not in result["papers"][0]["reason"]
    else:
        issue = store.listing(DAY, "all")["papers"][0]
        assert issue["tier"] == "uncertain" and "did not resolve" in issue["reason"]


async def test_automatic_pdf_fallback_only_for_ambiguous_paper(store, profile, monkeypatch):
    store.save(profile)
    insert(store)
    calls = []
    excerpt = "The experiment includes three public models."

    async def converted(delay):
        if delay == 0:
            return
        assert delay == 3
        job = jobs.lookup(store, "2612.00001v1")
        assert job["status"] == "queued"
        jobs.finish(store, job["job"], markdown="## Evaluation\n" + excerpt)

    monkeypatch.setattr(evidence.asyncio, "sleep", converted)

    def handler(req):
        calls.append(req.method)
        if req.method == "GET":
            return httpx.Response(404)
        return reply(req, "uncertain") if len(calls) == 1 else reply(req, quote=excerpt)

    assert not await run(store, handler)
    result = store.listing(DAY)
    assert result["papers"][0]["full_text"]["status"] == "markdown"
    assert result["papers"][0]["full_text"]["source"].endswith("/pdf/2612.00001v1")


async def test_temporary_html_error_cached_abstract_and_budget(store, profile):
    store.save(profile)
    insert(store)
    calls = []

    def handler(req):
        if req.method == "GET":
            return (
                httpx.Response(503)
                if len(calls) == 1
                else httpx.Response(200, text="<article><p>We used six models.</p></article>")
            )
        calls.append(req)
        return reply(req, "uncertain")

    assert await run(store, handler) == "article_retry"
    assert not jobs.lookup(store, "2612.00001v1")
    calls.append(None)
    tiny = Store(replace(store.cfg, daily_limit=1))
    assert await run(tiny, handler) == "daily_input_limit"
    assert len(calls) == 2
    assert not await run(store, handler)
    assert len(calls) == 3
    assert store.listing(DAY)["uncertain"] == 1


@pytest.mark.parametrize(
    "base",
    [
        "https://api.openai.com/v1",
        "https://api.anthropic.com/v1",
        "https://generativelanguage.googleapis.com/v1beta/openai",
        "https://openrouter.ai/api/v1",
    ],
)
async def test_chat_provider_only(store, base):
    def handler(req):
        assert str(req.url) == base + "/chat/completions"
        assert req.headers["authorization"] == "Bearer only-in-tests"
        assert ("max_tokens" in json.loads(req.content)) == ("anthropic" in base)
        return reply(req)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        await probe(http, replace(store.cfg, base_url=base))
