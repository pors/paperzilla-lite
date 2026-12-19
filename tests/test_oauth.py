import base64
import hashlib
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from argon2 import PasswordHasher
from bs4 import BeautifulSoup
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.auth import InvalidRedirectUriError
from pydantic import AnyUrl

from paperzilla_lite import clients
from paperzilla_lite.server import create_app
from paperzilla_lite.store import Store

PASS = "unit test password"
CALLBACK = "http://127.0.0.1:39101/callback"
VERIFIER = "abcde" * 12


def connect(store):
    app = create_app(store, background=False)
    return app, httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=store.cfg.origin)


@pytest.fixture
async def web(store):
    store.put(password=PasswordHasher(time_cost=1, memory_cost=8192).hash(PASS))
    app, client = connect(store)
    async with client:
        client.test_app = app
        yield client


async def register(web):
    r = await web.post(
        "/register",
        json=dict(
            client_name="Test <script>",
            redirect_uris=[CALLBACK],
            token_endpoint_auth_method="none",
            grant_types=["authorization_code", "refresh_token"],
        ),
    )
    assert r.status_code == 201, r.text
    return r.json()["client_id"]


async def ticket(web, client_id, **extra):
    query = dict(
        client_id=client_id,
        redirect_uri=CALLBACK,
        response_type="code",
        state="testing",
        code_challenge_method="S256",
        resource="https://lite.example/mcp",
        code_challenge=base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest())
        .decode()
        .rstrip("="),
    )
    query.update(extra)
    response = await web.get("/authorize", params=query)
    assert response.status_code == 302, response.text
    result = await web.get(response.headers["location"])
    assert result.status_code == 200, result.text
    assert result.headers["referrer-policy"] == "same-origin"
    soup = BeautifulSoup(result.text, "html.parser")
    assert not soup.find("script")
    return {i["name"]: i["value"] for i in soup.select("input[type=hidden]")}


async def decide(web, values, **extra):
    data = dict(values, password=PASS, choice="allow", scope=["papers:read", "markdown:request"])
    data.update(extra)
    return await web.post("/consent", data=data, headers={"Origin": "https://lite.example"})


async def approve(web, client=None, **extra):
    client = client or await register(web)
    vals = await ticket(web, client)
    answer = await decide(web, vals, **extra)
    assert answer.status_code == 303, answer.text
    location = answer.headers["location"]
    assert location.startswith(CALLBACK + "?")
    payload = parse_qs(urlsplit(location).query)
    assert payload["state"] == ["testing"]
    return dict(
        client_id=client,
        code=payload["code"][0],
        code_verifier=VERIFIER,
        redirect_uri=CALLBACK,
        grant_type="authorization_code",
    )


async def test_auth_required_and_discovery(web):
    challenge = await web.post("/mcp")
    assert challenge.status_code == 401
    assert "resource_metadata" in challenge.headers["www-authenticate"]
    assert (await web.get("/.well-known/oauth-protected-resource/mcp")).json()[
        "resource"
    ] == "https://lite.example/mcp"
    meta = (await web.get("/.well-known/oauth-authorization-server")).json()
    assert meta["client_id_metadata_document_supported"]
    assert meta["code_challenge_methods_supported"] == ["S256"]
    assert (await web.post("/mcp", headers={"origin": "https://evil.test"})).status_code == 403


async def test_deny_password_and_csrf(web):
    client = await register(web)
    vals = await ticket(web, client)
    for origin in ("null", "https://other.example"):
        response = await web.post("/consent", data=vals, headers={"Origin": origin})
        assert response.status_code == 403
    assert (await decide(web, vals, csrf="other")).status_code == 403
    failed = await decide(web, vals, password="wrong")
    assert failed.headers["referrer-policy"] == "same-origin"
    assert "Incorrect" in failed.text and "location" not in failed.headers
    retry = BeautifulSoup(failed.text, "html.parser")
    assert {node["value"] for node in retry.select("[name=scope][checked]")} == {
        "papers:read",
        "markdown:request",
    }
    vals = await ticket(web, client)
    denied = await decide(web, vals, choice="deny")
    assert denied.headers["referrer-policy"] == "no-referrer"
    assert "access_denied" in denied.headers["location"]
    assert (await web.get("/consent", params={"ticket": vals["ticket"]})).status_code == 400


async def test_public_pkce_only(web):
    r = await web.post(
        "/register",
        json={"redirect_uris": ["http://evil.example/cb"], "token_endpoint_auth_method": "none"},
    )
    assert r.status_code == 400
    data = await approve(web)
    assert (
        await web.post("/token", data=dict(data, resource="https://other.example"))
    ).status_code == 400
    assert (await web.post("/token", data=dict(data, code_verifier="z" * 60))).status_code == 400
    assert (await web.post("/token", data=data)).status_code == 200


async def test_complete_reader_journey(web, store, profile):
    from test_monitor import NOW, TODAY, classify, item, page
    from test_reader import HTML

    from paperzilla_lite.arxiv import Arxiv
    from paperzilla_lite.worker import refresh

    def upstream(req):
        if req.url.host == "oaipmh.arxiv.org":
            return page(item(1) + item(2, "Leaderboard") + item(3))
        if req.url.host == "arxiv.org":
            assert req.url.path.startswith("/html/")
            return (
                httpx.Response(200, text=HTML) if "00001" in req.url.path else httpx.Response(404)
            )
        return classify(req)

    data = await approve(web, scope=["papers:read", "profile:write", "markdown:request"])
    token = (await web.post("/token", data=data)).json()["access_token"]
    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
        # A new service instance must recognize the existing grant and picked papers.
        app = create_app(Store(store.cfg), background=False, http=client)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), headers={"Authorization": "Bearer " + token}
            ) as api,
            streamable_http_client(store.cfg.origin + "/mcp", http_client=api) as (r, w, _),
            ClientSession(r, w) as session,
        ):
            await session.initialize()

            async def tool(name, **args):
                result = await session.call_tool(name, args)
                assert not result.isError, result
                return result.structuredContent

            prompts = {p.name for p in (await session.list_prompts()).prompts}
            assert prompts == {"setup_paperzilla_lite", "morning_brief"}
            for name in prompts:
                prompt = await session.get_prompt(name)
                assert prompt.messages[0].role == "user"
                assert prompt.messages[0].content.text
            assert (await tool("get_profile"))["status"] == "setup_required"
            bad = profile.model_dump()
            bad.update(subjects=["Machine Learning"], timezone="No/Such", morning="35:00")
            failure = await tool("set_profile", profile=bad)
            assert failure["status"] == "invalid_profile"
            fields = {e["field"]: e["message"] for e in failure["corrections"]}
            assert set(fields) == {"subjects", "timezone", "morning"}
            assert "cs.LG" in fields["subjects"] and "stat.ML" in fields["subjects"]
            assert not store.profile()
            invalid = await tool("list_papers", date="yesterday")
            assert invalid["status"] == "invalid_date" and "YYYY-MM-DD" in invalid["next"]
            natural = profile.model_dump()
            natural.update(
                subjects=["Software Engineering", "cs.ai"], timezone="Athens", morning="8 am"
            )
            saved = await tool("set_profile", profile=natural)
            assert saved["run"]["status"] == "preparing"
            assert saved["profile"] == profile.model_dump()
            await refresh(store, Arxiv(client, 0), client, NOW)
            listing = await tool("list_papers", date=TODAY)
            assert listing["count"] == 2 and listing["total"] == 3
            assert listing["preview_source_day"] == "2026-12-17"
            first, second = listing["papers"]
            evidence = await tool("read_paper", id=first["id"], view="full", section=1)
            assert "three maintainers" in evidence["text"]
            queued = await tool("request_markdown", id=second["id"])
            assert queued["status"] == "queued"
            assert (await tool("read_paper", id=second["id"], view="full"))["status"] == "queued"


async def test_rotated_refresh_cannot_be_replayed(web):
    data = await approve(web)
    tokens = (await web.post("/token", data=data)).json()
    args = dict(
        client_id=data["client_id"],
        grant_type="refresh_token",
        refresh_token=tokens["refresh_token"],
    )
    rotated = (await web.post("/token", data=args)).json()
    assert rotated["refresh_token"] != tokens["refresh_token"]
    assert (await web.post("/token", data=args)).status_code == 400
    assert (
        await web.post("/token", data=dict(args, refresh_token=rotated["refresh_token"]))
    ).status_code == 400
    assert (await web.post("/token", data=data)).status_code == 400


async def test_read_only_mcp_and_refresh_after_restart(web, store, profile):
    data = await approve(web)
    tokens = (await web.post("/token", data=data)).json()
    web.headers["Authorization"] = "Bearer " + tokens["access_token"]
    async with (
        web.test_app.router.lifespan_context(web.test_app),
        streamable_http_client("https://lite.example/mcp", http_client=web) as (r, w, _),
        ClientSession(r, w) as session,
    ):
        await session.initialize()
        assert {t.name for t in (await session.list_tools()).tools} == {
            "get_profile",
            "set_profile",
            "list_papers",
            "read_paper",
            "request_markdown",
        }
        result = await session.call_tool("get_profile", {})
        assert result.structuredContent, result
        assert result.structuredContent["status"] == "setup_required"
        assert (await session.call_tool("set_profile", {"profile": profile.model_dump()})).isError
        assert not store.profile()
    with store.db(True) as db:
        assert all(
            tokens["access_token"] not in str(tuple(row))
            for row in db.execute("SELECT * FROM credentials")
        )
        db.execute("UPDATE credentials SET expires=0 WHERE kind='access'")
    app, fresh = connect(Store(store.cfg))
    async with app.router.lifespan_context(app), fresh:
        headers = {"Authorization": "Bearer " + tokens["access_token"]}
        assert (await fresh.post("/mcp", headers=headers)).status_code == 401
        renew = dict(
            client_id=data["client_id"],
            grant_type="refresh_token",
            refresh_token=tokens["refresh_token"],
        )
        result = await fresh.post("/token", data=renew)
        assert result.status_code == 200, result.text
        new = result.json()
        assert new["refresh_token"] != tokens["refresh_token"]
        assert (
            await fresh.post(
                "/revoke", data={"client_id": data["client_id"], "token": new["refresh_token"]}
            )
        ).status_code == 200
        assert (
            await fresh.post("/mcp", headers={"Authorization": "Bearer " + new["access_token"]})
        ).status_code == 401
        assert (await fresh.post("/token", data=renew)).status_code == 400


async def test_cimd_client(web, monkeypatch):
    from mcp.shared.auth import OAuthClientInformationFull

    async def lookup(url):
        return OAuthClientInformationFull(
            client_id=url,
            client_name="CIMD client",
            redirect_uris=[CALLBACK],
            scope=" ".join(clients.ALLOWED),
            token_endpoint_auth_method="none",
        )

    monkeypatch.setattr(clients, "metadata", lookup)
    data = await approve(web, "https://client.test/metadata.json")
    assert (await web.post("/token", data=data)).status_code == 200


async def test_native_client_uses_an_ephemeral_port(web, monkeypatch):
    async def lookup(url):
        return clients.parse_metadata(
            url, dict(client_id=url, redirect_uris=["http://127.0.0.1/callback"])
        )

    monkeypatch.setattr(clients, "metadata", lookup)
    client = "https://client.test/native.json"
    data = await approve(web, client)
    other = dict(data, redirect_uri=CALLBACK.replace("39101", "39102"))
    assert (await web.post("/token", data=other)).status_code == 400
    assert (await web.post("/token", data=data)).status_code == 200
    # A cached registration must also work on the next launch.
    await ticket(web, client, redirect_uri=other["redirect_uri"])


@pytest.mark.parametrize(
    ("registered", "requested"),
    [
        ("http://127.0.0.1/callback", "http://localhost:39101/callback"),
        ("http://127.0.0.1/callback", "http://user@127.0.0.1:39101/callback"),
        ("http://127.0.0.1/callback", "http://127.0.0.1:39101/other"),
        ("http://127.0.0.1/callback", CALLBACK + "?more=1"),
        ("http://127.0.0.1/callback", CALLBACK + "#fragment"),
        ("http://127.0.0.1:39102/callback", CALLBACK),
        ("https://client.test/callback", "https://client.test:39101/callback"),
    ],
)
def test_native_callback_only_allows_the_loopback_port_to_vary(registered, requested):
    url = "https://client.test/native.json"
    client = clients.parse_metadata(url, dict(client_id=url, redirect_uris=[registered]))
    with pytest.raises(InvalidRedirectUriError):
        client.validate_redirect_uri(AnyUrl(requested))
