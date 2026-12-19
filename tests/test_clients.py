"""Exercise the actual SDK transports and persisted state across processes."""

import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from paperzilla_lite.clients import metadata, parse_metadata

SOURCE = str(Path(__file__).resolve().parents[1] / "src")


async def test_stdio_uses_http_store_without_harvesting(store, profile, paper):
    cfg = store.cfg
    spec = StdioServerParameters(
        command=sys.executable,
        args=["-m", "paperzilla_lite.cli", "stdio"],
        env={
            "PYTHONPATH": SOURCE,
            "PUBLIC_URL": cfg.origin,
            "WORK_DIR": str(cfg.work),
            "DATA_DIR": str(cfg.data),
            "LLM_BASE_URL": cfg.base_url,
            "LLM_MODEL": cfg.model,
        },
    )
    async with stdio_client(spec) as (r, w), ClientSession(r, w) as session:
        await session.initialize()
        first = await session.call_tool("set_profile", {"profile": profile.model_dump()})
        assert first.structuredContent["run"]["status"] == "preparing"
        assert store.profile() == profile
        response = await session.call_tool("read_paper", {"id": paper})
        assert response.structuredContent["format"] == "abstract"
        assert store.get("due") == 0


@pytest.mark.parametrize(
    "url",
    [
        "http://example.test/agent",
        "https://127.0.0.1/agent",
        "https://[::1]/mcp",
        "https://internal:8787/private",
    ],
)
async def test_client_metadata_public_https_only(url):
    with pytest.raises(ValueError):
        await metadata(url)


def test_select_public_pkce_when_client_prefers_other_supported_method():
    client_id = "https://agent.example/id.json"
    document = {
        "client_id": client_id,
        "client_name": "Agent",
        "token_endpoint_auth_method": "private_key_jwt",
        "token_endpoint_auth_methods_supported": ["none", "private_key_jwt"],
        "grant_types": ["authorization_code", "refresh_token", "other"],
        "redirect_uris": ["https://agent.example/return"],
    }
    assert parse_metadata(client_id, document).token_endpoint_auth_method == "none"
    document["token_endpoint_auth_methods_supported"] = ["private_key_jwt"]
    with pytest.raises(ValueError):
        parse_metadata(client_id, document)
    with pytest.raises(ValueError):
        parse_metadata("https://different.example/client", document)
