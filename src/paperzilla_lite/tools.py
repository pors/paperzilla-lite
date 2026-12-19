"""One tool surface shared by both transports."""

from datetime import date as CalendarDate
from typing import Any, Literal

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.types import ToolAnnotations
from pydantic import SkipValidation, ValidationError

from . import reader
from .config import Profile
from .guidance import BRIEF_GUIDE, SETUP_GUIDE
from .guidance import INSTRUCTIONS as INSTRUCTIONS


def install(server, store, source, *, local=False):
    @server.prompt(title="Set up Paperzilla Lite")
    def setup_paperzilla_lite() -> str:
        """Choose interests, preview real papers or adjust the saved profile."""
        return SETUP_GUIDE + "\n\nWhen showing the preview, use these instructions.\n" + BRIEF_GUIDE

    @server.prompt(title="My morning brief")
    def morning_brief() -> str:
        """Read today's picks in your preferred format and discuss the evidence."""
        return BRIEF_GUIDE

    def require(scope):
        if not local:
            token = get_access_token()
            if token is None or scope not in token.scopes:
                action = {
                    "profile:write": "change your reading preferences",
                    "markdown:request": "convert a PDF to Markdown",
                    "papers:read": "read your profile and papers",
                }[scope]
                raise PermissionError(f"Reconnect Paperzilla Lite and allow the agent to {action}.")

    read_only = ToolAnnotations(readOnlyHint=True)
    update = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True)

    @server.tool(annotations=read_only)
    async def get_profile() -> dict[str, Any]:
        """Start here. Ask the returned question only for setup_required. Reuse an existing profile."""
        require("papers:read")
        return store.describe()

    @server.tool(annotations=update)
    async def set_profile(profile: SkipValidation[Profile]) -> dict[str, Any]:
        """Save the confirmed profile. Include distinctive keywords, phrases and acronyms
        for BM25 alongside natural-language interests. Preserve unchanged fields.
        Then call list_papers()."""
        require("papers:read")
        require("profile:write")
        # Keep the typed MCP schema and validate here so callers get actionable
        # corrections instead of a framework exception echoing the whole profile.
        try:
            if isinstance(profile, dict) and "keywords" not in profile:
                previous = store.profile()
                if previous and profile.get("interests") == previous.interests:
                    profile = {**profile, "keywords": previous.keywords}
            checked = Profile.model_validate(profile)
        except ValidationError as exc:
            return {
                "status": "invalid_profile",
                "corrections": [
                    {
                        "field": ".".join(map(str, error["loc"])) or "profile",
                        "message": error["msg"].removeprefix("Value error, "),
                    }
                    for error in exc.errors(include_input=False, include_url=False)
                ],
                "next": "Nothing was saved. Correct these fields and retry the complete profile.",
            }
        return store.save(checked)

    @server.tool(annotations=read_only)
    async def list_papers(
        date: str | None = None,
        scope: Literal["matches", "all"] = "matches",
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """List a local brief date (YYYY-MM-DD). Omit date for today's brief or initial preview.
        Ranked counts all local candidates. Screened counts classified abstracts from
        the shortlist. Filtered candidates were skipped locally. Uncertain matches lack
        sufficient evidence. Use scope=all to inspect them. While preparing, results may be partial."""
        require("papers:read")
        try:
            day = CalendarDate.fromisoformat(date).isoformat() if date else None
        except ValueError:
            return {"status": "invalid_date", "next": "Use YYYY-MM-DD or omit date for today."}
        return store.listing(day, scope, cursor)

    @server.tool(annotations=read_only)
    async def read_paper(
        id: str,
        view: Literal["abstract", "outline", "full"] = "abstract",
        section: int | None = None,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """Read a versioned paper or check conversion with view=full. Sections start at 1.
        Keep the same view, id and section to continue. This never starts conversion."""
        require("papers:read")
        result = await reader.read(store, source, id, view, section, cursor)
        hint = {
            "conversion_available": "No HTML found. Use request_markdown for this paper if full text matters.",
            "retry_later": "arXiv did not respond normally. Try again later or use the abstract.",
            "failed": "Use the abstract and link to the original PDF.",
            "queued": "Conversion queued. Check with view=full after the suggested delay.",
            "running": "Conversion started. Check with view=full after the suggested delay.",
        }.get(result["status"])
        if hint:
            result["next"] = hint
        return result

    @server.tool(annotations=update)
    async def request_markdown(id: str) -> dict[str, Any]:
        """Request conversion of one selected version without HTML. Repeated calls share work."""
        require("papers:read")
        require("markdown:request")
        result = await reader.read(store, source, id, view="full", request=True)
        return {
            k: v
            for k, v in result.items()
            if k in ("status", "id", "reason", "url", "retry_after_seconds")
        }
