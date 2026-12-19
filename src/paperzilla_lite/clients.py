"""Public PKCE clients registered dynamically or via HTTPS metadata."""

import asyncio
import ipaddress
import json
import socket
import time
from urllib.parse import urlsplit

import httpx
from mcp.server.auth.provider import RegistrationError
from mcp.shared.auth import OAuthClientInformationFull
from pydantic import AnyUrl

SCOPES = {
    "papers:read": "Read your profile and papers",
    "profile:write": "Set up and change your reading preferences",
    "markdown:request": "Convert a PDF when full text is missing",
}
ALLOWED = [*SCOPES, "offline_access"]


class PublicClient(OAuthClientInformationFull):
    def validate_redirect_uri(self, redirect_uri: AnyUrl | None) -> AnyUrl:
        # Native clients can bind a fresh loopback port per login (RFC 8252 §7.3).
        # Keep the actual URI so token exchange checks that very same port.
        if redirect_uri is not None and (self.client_id or "").startswith("https://"):
            raw = str(redirect_uri)
            url = urlsplit(raw)
            if (
                url.scheme == "http"
                and url.hostname in ("127.0.0.1", "::1")
                and url.username is None
                and url.port
                and not url.fragment
            ):
                host = url.netloc.rsplit(":", 1)[0]
                bare = "http://" + host + raw.removeprefix("http://" + url.netloc)
                if any(str(uri) == bare for uri in self.redirect_uris or []):
                    return redirect_uri
        return super().validate_redirect_uri(redirect_uri)


def check(client):
    if client.token_endpoint_auth_method != "none" or client.client_secret:
        raise RegistrationError("invalid_client_metadata", "Use a public client with S256 PKCE")
    if not client.redirect_uris or len(client.redirect_uris) > 20:
        raise RegistrationError("invalid_redirect_uri", "Supply callback URLs")
    for uri in client.redirect_uris:
        url = urlsplit(str(uri))
        local = url.hostname in ("localhost", "127.0.0.1", "::1")
        if (
            not url.hostname
            or url.username is not None
            or url.fragment
            or not (url.scheme == "https" or (url.scheme == "http" and local))
        ):
            raise RegistrationError("invalid_redirect_uri", "Use HTTPS or a loopback callback")


async def metadata(client_id):
    """Connect only to a validated public IP, keeping the hostname for TLS."""
    uri = httpx.URL(client_id)
    if (
        uri.scheme != "https"
        or uri.port not in (443, None)
        or not uri.host
        or uri.userinfo
        or uri.fragment
        or uri.path == "/"
    ):
        raise ValueError("Invalid metadata document URL")
    addresses = await asyncio.get_running_loop().getaddrinfo(uri.host, 443, type=socket.SOCK_STREAM)
    ips = [ipaddress.ip_address(a[4][0]) for a in addresses]
    if not ips or any(not ip.is_global or ip.is_multicast for ip in ips):
        raise ValueError("Client document must be publicly reachable")
    async with httpx.AsyncClient(timeout=5, trust_env=False, follow_redirects=False) as http:
        async with http.stream(
            "GET",
            uri.copy_with(host=str(ips[0])),
            headers={
                "Host": uri.raw_host.decode(),
                "Accept": "application/json",
                "Accept-Encoding": "identity",
            },
            extensions={"sni_hostname": uri.raw_host.decode()},
        ) as response:
            response.raise_for_status()
            buf = bytearray()
            async for data in response.aiter_raw():
                if len(buf) + len(data) > 32768:
                    raise ValueError("Metadata too large")
                buf.extend(data)
    return parse_metadata(client_id, json.loads(buf))


def parse_metadata(client_id, obj):
    if not isinstance(obj, dict) or obj.get("client_id") != client_id:
        raise ValueError("Invalid client identity")
    # A client may support multiple auth methods and prefer a different one.
    methods = obj.get(
        "token_endpoint_auth_methods_supported", [obj.get("token_endpoint_auth_method", "none")]
    )
    if not isinstance(methods, list) or "none" not in methods:
        raise ValueError("This client does not support public PKCE")
    for field, required in (("grant_types", "authorization_code"), ("response_types", "code")):
        values = obj.get(field, [required])
        if not isinstance(values, list) or required not in values:
            raise ValueError("Authorization code flow is required")
    return PublicClient(
        client_id=client_id,
        client_name=obj.get("client_name"),
        token_endpoint_auth_method="none",
        redirect_uris=obj.get("redirect_uris"),
        scope=" ".join(ALLOWED),
    )


class Clients:
    def __init__(self, store):
        self.store = store
        self.origin = store.cfg.origin
        self.resource = self.origin + "/mcp"

    def cache(self, client, lifetime):
        check(client)
        with self.store.db(True) as db:
            db.execute(
                "INSERT OR REPLACE INTO clients VALUES(?,?,?)",
                (client.client_id, client.model_dump_json(), int(time.time()) + lifetime),
            )

    async def register_client(self, client_info):
        self.cache(client_info, 365 * 86400)

    async def get_client(self, client_id):
        if not client_id or len(client_id) > 2048:
            return None
        with self.store.db() as db:
            row = db.execute(
                "SELECT metadata FROM clients WHERE id=? AND (expires>? OR "
                "(id NOT LIKE 'https:%' AND id IN (SELECT client FROM grants)))",
                (client_id, time.time()),
            ).fetchone()
        if row:
            return PublicClient.model_validate_json(row[0])
        if client_id.startswith("https://"):
            try:
                async with asyncio.timeout(8):
                    client = await metadata(client_id)
                self.cache(client, 3600)
                return client
            except (
                ValueError,
                TypeError,
                httpx.HTTPError,
                httpx.InvalidURL,
                OSError,
                RegistrationError,
            ):
                return None
        return None
