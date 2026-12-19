"""Owner-only sign-in and explicit permissions, with no external assets."""

import asyncio
import html
import secrets
import time
from collections import deque
from importlib.resources import files
from string import Template

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from starlette.responses import HTMLResponse, PlainTextResponse, RedirectResponse

from .clients import SCOPES

PAGE = Template(files("paperzilla_lite").joinpath("consent.html").read_text())
HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}


def consent_handler(provider):
    attempts = deque()
    gate = asyncio.Lock()

    async def consent(request):
        error = ""
        if request.method == "POST":
            if request.headers.get("origin") != provider.origin:
                return PlainTextResponse("Invalid origin", 403)
            raw = await request.form()
            ticket = str(raw.get("ticket", ""))
            csrf = str(raw.get("csrf", ""))
            if (
                not csrf
                or not csrf.isascii()
                or not secrets.compare_digest(csrf, request.cookies.get("lite_csrf", ""))
            ):
                return PlainTextResponse("Reopen the authorization request.", 403)
        else:
            ticket = request.query_params.get("ticket", "")
        info = provider.lookup(ticket, "consent")
        if not info:
            return PlainTextResponse("Request expired. Reconnect from your agent.", 400)
        if request.method == "POST":
            allow = raw.get("choice") == "allow"
            if allow:
                async with gate:
                    now = time.monotonic()
                    while attempts and attempts[0] < now - 60:
                        attempts.popleft()
                    if len(attempts) >= 5:
                        return PlainTextResponse("Wait a minute and try again.", 429)
                    attempts.append(now)
                    try:
                        await asyncio.to_thread(
                            PasswordHasher().verify,
                            provider.store.get("password"),
                            str(raw.get("password", ""))[:513],
                        )
                    except VerificationError:
                        error = '<p role="alert">Incorrect owner password.</p>'
            if not error:
                scopes = raw.getlist("scope")
                if allow and ("papers:read" not in scopes or "papers:read" not in info["scopes"]):
                    error = '<p role="alert">Reading papers is required to connect.</p>'
                else:
                    url = provider.decide(ticket, allow, scopes)
                    if not url:
                        return PlainTextResponse("Request expired.", 400)
                    reply = RedirectResponse(url, 303, headers=HEADERS)
                    reply.delete_cookie("lite_csrf", path="/consent")
                    return reply
        csrf = secrets.token_urlsafe(32)
        selected = raw.getlist("scope") if request.method == "POST" else info["scopes"]
        permissions = ""
        for scope, label in SCOPES.items():
            if scope not in info["scopes"]:
                continue
            attrs = " checked" if scope in selected else ""
            if scope == "papers:read":
                attrs += " required"
                label += " (required)"
            permissions += (
                f'<label><input type="checkbox" name="scope" value="{scope}"{attrs}>{label}</label>'
            )
        result = HTMLResponse(
            PAGE.substitute(
                name=html.escape(info["name"]),
                callback=html.escape(info["redirect_uri"]),
                csrf=csrf,
                ticket=html.escape(ticket),
                permissions=permissions,
                error=error,
            ),
            # With no-referrer, browsers submit Origin: null on the form POST.
            # Keep no-referrer on the redirect to the agent's callback.
            headers={**HEADERS, "Referrer-Policy": "same-origin"},
        )
        result.set_cookie(
            "lite_csrf",
            csrf,
            httponly=True,
            secure=provider.origin.startswith("https:"),
            samesite="strict",
            path="/consent",
            max_age=600,
        )
        return result

    return consent
