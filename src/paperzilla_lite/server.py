"""Authenticated Streamable HTTP and trusted local stdio."""

import asyncio
import time
from collections import deque
from contextlib import asynccontextmanager
from urllib.parse import parse_qs, urlsplit

import httpx
from mcp.server.auth.routes import build_metadata
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Route

from . import tools, worker
from .arxiv import Arxiv
from .auth import OAuth
from .clients import ALLOWED, SCOPES
from .consent import consent_handler
from .feeds import feed_handler


class Guard:
    """Constrain public registration and avoid ambiguous OAuth parameters."""

    def __init__(self, app, origin):
        self.app, self.origin = app, origin
        self.posts = deque()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        req = Request(scope, receive)
        path = scope["path"]
        if req.headers.get("host") != urlsplit(self.origin).netloc:
            return await PlainTextResponse("Unexpected host", 400)(scope, receive, send)
        if path == "/mcp" and req.headers.get("origin", self.origin) != self.origin:
            return await PlainTextResponse("Unexpected origin", 403)(scope, receive, send)
        if path in ("/register", "/authorize") and scope["method"] != "OPTIONS":
            now = time.monotonic()
            while self.posts and self.posts[0] < now - 60:
                self.posts.popleft()
            if len(self.posts) >= 40:
                return await PlainTextResponse("Too many requests", 429)(scope, receive, send)
            self.posts.append(now)
        if path in ("/token", "/authorize", "/register", "/consent", "/revoke"):
            body = bytearray()
            async for chunk in req.stream():
                body.extend(chunk)
                if len(body) > 32768:
                    return await PlainTextResponse("Request too large", 413)(scope, receive, send)

            async def replay():
                return {"type": "http.request", "body": bytes(body), "more_body": False}

            if path != "/register" and scope["method"] != "OPTIONS":
                if (
                    body
                    and req.headers.get("content-type", "").split(";")[0]
                    != "application/x-www-form-urlencoded"
                ):
                    return await PlainTextResponse("Expected form data", 400)(scope, receive, send)
                fields = parse_qs(
                    (body or scope["query_string"]).decode(errors="replace"), keep_blank_values=True
                )
                # The SDK's revocation schema requires this field even for public clients.
                if path == "/revoke" and "client_secret" not in fields:
                    body.extend(b"&client_secret=")
                bad = any(
                    len(v) > 1 and (k != "scope" or path != "/consent") for k, v in fields.items()
                )
                if bad or ("resource" in fields and fields["resource"] != [self.origin + "/mcp"]):
                    return await JSONResponse({"error": "invalid_request"}, 400)(
                        scope, receive, send
                    )
            return await self.app(scope, replay, send)
        return await self.app(scope, receive, send)


def create_app(store, *, background=True, http=None):
    if not store.get("password"):
        raise RuntimeError("Run paperzilla-lite setup before starting HTTP")
    provider = OAuth(store)
    auth = AuthSettings(
        issuer_url=provider.origin,
        resource_server_url=provider.resource,
        validate_token_resource=True,
        required_scopes=[],
        client_registration_options=ClientRegistrationOptions(
            enabled=True, valid_scopes=ALLOWED, default_scopes=list(SCOPES)
        ),
        revocation_options=RevocationOptions(enabled=True),
    )
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[urlsplit(provider.origin).netloc],
        allowed_origins=[provider.origin],
    )
    server = FastMCP(
        "Paperzilla Lite",
        instructions=tools.INSTRUCTIONS,
        stateless_http=True,
        json_response=True,
        auth_server_provider=provider,
        auth=auth,
        transport_security=security,
        log_level="WARNING",
    )
    client = http or httpx.AsyncClient(timeout=30, trust_env=False)
    source = Arxiv(client)
    tools.install(server, store, source)
    app = server.streamable_http_app()

    async def discovery(request):
        doc = build_metadata(
            auth.issuer_url, None, auth.client_registration_options, auth.revocation_options
        )
        obj = doc.model_dump(mode="json", exclude_none=True)
        obj.update(
            client_id_metadata_document_supported=True,
            token_endpoint_auth_methods_supported=["none"],
            revocation_endpoint_auth_methods_supported=["none"],
        )
        return JSONResponse(obj, headers={"Access-Control-Allow-Origin": "*"})

    async def protected(request):
        return JSONResponse(
            {
                "resource": provider.resource,
                "authorization_servers": [str(auth.issuer_url)],
                "scopes_supported": list(SCOPES),
                "bearer_methods_supported": ["header"],
            },
            headers={"Access-Control-Allow-Origin": "*"},
        )

    app.routes.insert(0, Route("/.well-known/oauth-authorization-server", discovery))
    for suffix in ("", "/mcp"):
        app.routes.insert(0, Route("/.well-known/oauth-protected-resource" + suffix, protected))
    app.routes.append(Route("/consent", consent_handler(provider), methods=["GET", "POST"]))
    for kind in ("atom", "rss"):
        app.routes.append(Route(f"/feed.{kind}", feed_handler(store, kind), methods=["GET"]))
    app.add_middleware(Guard, origin=provider.origin)
    original = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app):
        async with original(app):
            tasks = []
            if background:
                tasks = [
                    asyncio.create_task(worker.monitor(store, source, client)),
                    asyncio.create_task(worker.conversions(store, source)),
                ]
            try:
                yield
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                if http is None:
                    await client.aclose()

    app.router.lifespan_context = lifespan
    return app


async def stdio(store):
    async with httpx.AsyncClient(timeout=30, trust_env=False) as http:
        server = FastMCP("Paperzilla Lite", instructions=tools.INSTRUCTIONS, log_level="WARNING")
        tools.install(server, store, Arxiv(http), local=True)
        await server.run_stdio_async()
