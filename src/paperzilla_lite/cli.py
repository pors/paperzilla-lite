"""Local administration. No secrets in command arguments."""

import argparse
import asyncio
import getpass
import json
import os
import time
from urllib.parse import urlsplit

import httpx
import uvicorn
from argon2 import PasswordHasher

from .config import Settings
from .feeds import manage_feed
from .matching import ModelError, probe
from .store import Store


async def check(settings):
    async with httpx.AsyncClient(trust_env=False) as http:
        await probe(http, settings)


def discovery_ready(client, base, expected, delay):
    """Wait for the intended MCP resource, including during certificate issuance."""
    for _ in range(25):
        try:
            response = client.get(base + "/.well-known/oauth-protected-resource/mcp")
            if response.is_success:
                data = response.json()
                if isinstance(data, dict) and data.get("resource") == expected:
                    return True
        except (httpx.HTTPError, ValueError):
            pass
        time.sleep(delay)
    return False


def connect(cfg, port, verify_https=False, host_port=None):
    origin = urlsplit(cfg.origin)
    endpoint = cfg.origin + "/mcp"
    with httpx.Client(trust_env=False, timeout=2, headers={"Host": origin.netloc}) as client:
        if not discovery_ready(client, f"http://127.0.0.1:{port}", endpoint, 0.5):
            raise SystemExit("Lite is still starting. Check docker compose logs --tail 30 lite.")
        if verify_https and origin.scheme == "https":
            print(f"Checking {cfg.origin} while HTTPS starts...", flush=True)
            if not discovery_ready(client, cfg.origin, endpoint, 1.5):
                raise SystemExit(
                    "Lite is running locally. Could not verify HTTPS from the server.\n"
                    "Check DNS, ports 80 and 443 and your proxy. See docs/server.md.\n"
                    "Leave the containers running and retry with ./setup --connect."
                )
    print("\nPaperzilla Lite is running. Connect your agent with OAuth.\n")
    if origin.scheme == "http":
        local = origin.port or 80
        remote = host_port or port
        print("If your agent is on another computer, open a terminal there.")
        print("Replace user@host with your SSH destination. Leave this command running.")
        print(
            f"  ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:{local}:127.0.0.1:{remote} user@host\n"
        )
    print("In your agent, add an MCP server named paperzilla-lite.")
    print("Choose Streamable HTTP and OAuth. Paste this URL into the agent.")
    print(f"  {endpoint}\n")
    print("Sign in with your Lite owner password in the browser and choose Connect agent.\n")
    print("Open a new chat. No plugin or skill is required.")
    print("  Use the paperzilla-lite MCP server to set up my interests and show my first brief.")
    if origin.scheme == "http":
        print("\nAlternative for private servers with trusted SSH and Docker access")
        print("  ./connect-agent --ssh user@host")
        print("Run this on the agent computer to print settings for full Lite access.")


def new_password():
    print("Create a password for signing in to Lite. Save it in your password manager.")
    while True:
        password = getpass.getpass("Owner password (14–512 characters, hidden): ")
        if not 14 <= len(password) <= 512:
            print("Choose a password with 14 to 512 characters.")
        elif password != getpass.getpass("Type it again: "):
            print("Those passwords differ. Try again.")
        else:
            return PasswordHasher().hash(password)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(prog="paperzilla-lite")
    sub = parser.add_subparsers(dest="command", required=True)
    setup = sub.add_parser("setup", help="Verify the model and set the first owner password")
    setup.add_argument("--reset-password", action="store_true", help="Revoke clients and feeds")
    connection = sub.add_parser("connect", help="Check Lite and show connection steps")
    connection.add_argument("--port", type=int, default=8765, help="Local service port")
    connection.add_argument("--host-port", type=int, help="Published port on the Docker host")
    connection.add_argument("--verify-https", action="store_true", help="Also test public HTTPS")
    sub.add_parser("stdio", help="Trusted local client with owner permissions")
    sub.add_parser("connections", help="List approved clients")
    sub.add_parser("feed", help="Manage private Atom and RSS links").add_argument(
        "action",
        choices=["create", "rotate", "disable"],
        help="Create both links once, replace both links, or stop all feed access",
    )
    sub.add_parser("revoke", help="Disconnect a client").add_argument("grant_id")
    serve = sub.add_parser("serve")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", default=8765, type=int)
    args = parser.parse_args()
    try:
        cfg = Settings.load()
    except (ValueError, KeyError) as err:
        parser.error(f"Check configuration: {err}")
    if args.command == "connect":
        return connect(cfg, args.port, args.verify_https, args.host_port)
    store = Store(cfg)
    if args.command == "setup":
        if cfg.base_url == "https://api.openai.com/v1" and not cfg.key:
            parser.error("Set LLM_API_KEY in .env to use OpenAI, then run ./setup again.")
        if cfg.model == "replace-with-your-model":
            parser.error("Set LLM_MODEL in .env to a model available on your account.")
        print("Checking the model with one short example. Your provider may charge for it.")
        try:
            asyncio.run(check(cfg))
        except ModelError as err:
            parser.error(str(err))
        print("Model connected.")
        if store.get("password"):
            if not args.reset_password:
                print("Keeping the current password and connections.")
                return
            if input("Reset password and revoke all clients and feeds? [y/N] ").lower() != "y":
                return
        hashed = new_password()
        with store.db(True) as db:
            db.execute("DELETE FROM credentials")
            db.execute("DELETE FROM grants")
            db.execute("DELETE FROM settings WHERE key='feed'")
            db.execute(
                "INSERT OR REPLACE INTO settings VALUES ('password',?)", (json.dumps(hashed),)
            )
        print("Owner password saved.")
    elif args.command == "feed":
        print(manage_feed(store, args.action))
    elif args.command == "connections":
        with store.db() as db:
            for row in db.execute("SELECT id,name,client,created FROM grants ORDER BY created"):
                print(json.dumps(dict(row)))
    elif args.command == "revoke":
        with store.db(True) as db:
            if not db.execute("DELETE FROM grants WHERE id=?", (args.grant_id,)).rowcount:
                parser.error("No such grant")
    elif args.command == "serve":
        from .server import create_app

        uvicorn.run(
            create_app(store), host=args.host, port=args.port, access_log=False, proxy_headers=False
        )
    elif args.command == "stdio":
        from .server import stdio

        asyncio.run(stdio(store))


if __name__ == "__main__":
    main()
