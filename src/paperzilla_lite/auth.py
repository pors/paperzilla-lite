"""SQLite provider for the MCP SDK's OAuth endpoints and PKCE validation."""

import json
import re
import time

from authlib.common.security import generate_token
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizeError,
    RefreshToken,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthToken

from .clients import ALLOWED, SCOPES, Clients
from .config import digest


class OAuth(Clients):
    def issue(self, db, kind, client, payload, lifetime, grant=None):
        value = generate_token(48)
        db.execute(
            "INSERT INTO credentials VALUES(?,?,?,?,?,?)",
            (digest(value), kind, client, json.dumps(payload), int(time.time()) + lifetime, grant),
        )
        return value

    def lookup(self, value, kind, client=None):
        with self.store.db() as db:
            row = db.execute(
                "SELECT * FROM credentials WHERE hash=? AND kind=? AND expires>?",
                (digest(value), kind, time.time()),
            ).fetchone()
        if not row or (client and row["client"] != client.client_id):
            return None
        data = json.loads(row["payload"])
        if data.get("resource") != self.resource:
            return None
        return {"client_id": row["client"], "expires_at": row["expires"], **data}

    async def authorize(self, client, params):
        if params.resource and params.resource != self.resource:
            raise AuthorizeError("invalid_request", "This resource is not served here")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{43}", params.code_challenge):
            raise AuthorizeError("invalid_request", "Use S256 PKCE")
        scopes = params.scopes or (client.scope or " ".join(SCOPES)).split()
        if not set(scopes) <= set(ALLOWED):
            raise AuthorizeError("invalid_scope", "Unknown permissions")
        # Some clients ask only for a renewable session. The owner still selects
        # individual application permissions on the consent screen.
        if set(scopes) == {"offline_access"}:
            scopes = [*SCOPES, "offline_access"]
        data = params.model_dump(mode="json")
        data.update(
            resource=self.resource,
            scopes=scopes,
            name=(client.client_name or client.client_id)[:140],
        )
        with self.store.db(True) as db:
            ticket = self.issue(db, "consent", client.client_id, data, 600)
        return self.origin + "/consent?ticket=" + ticket

    def decide(self, ticket, consent, selected):
        with self.store.db(True) as db:
            row = db.execute(
                """DELETE FROM credentials WHERE hash=? AND kind='consent' AND expires>?
                            RETURNING client,payload""",
                (digest(ticket), time.time()),
            ).fetchone()
            if not row:
                return None
            data = json.loads(row["payload"])
            name = data.pop("name")
            state = data.pop("state")
            callback = data["redirect_uri"]
            if not consent:
                return construct_redirect_uri(callback, error="access_denied", state=state)
            data["scopes"] = [s for s in data["scopes"] if s in selected or s == "offline_access"]
            grant = generate_token(20)
            db.execute(
                "INSERT INTO grants VALUES(?,?,?,?)", (grant, row["client"], name, time.time())
            )
            code = self.issue(db, "code", row["client"], data, 90, grant)
        return construct_redirect_uri(callback, code=code, state=state)

    async def load_authorization_code(self, client, authorization_code):
        data = self.lookup(authorization_code, "code", client)
        return AuthorizationCode(code=authorization_code, **data) if data else None

    async def load_refresh_token(self, client, refresh_token):
        data = self.lookup(refresh_token, "refresh", client)
        if not data:
            # A spent refresh token must never create a second valid token family.
            with self.store.db(True) as db:
                db.execute(
                    "DELETE FROM grants WHERE id IN (SELECT grant_id FROM credentials "
                    "WHERE hash=? AND kind='spent' AND client=?)",
                    (digest(refresh_token), client.client_id),
                )
            return None
        return RefreshToken(token=refresh_token, **data)

    async def load_access_token(self, token):
        data = self.lookup(token, "access")
        return AccessToken(token=token, **data) if data else None

    def swap(self, client, kind, value, scopes):
        with self.store.db(True) as db:
            row = db.execute(
                """UPDATE credentials SET kind='spent'
                WHERE hash=? AND kind=? AND client=? AND expires>? RETURNING grant_id,payload""",
                (digest(value), kind, client.client_id, time.time()),
            ).fetchone()
            if not row:
                raise TokenError("invalid_grant", "Expired or consumed credential")
            old = json.loads(row["payload"])
            if not set(scopes) <= set(old["scopes"]) or old["resource"] != self.resource:
                raise TokenError("invalid_scope", "Invalid grant scope")
            grant = row["grant_id"]
            data = {"scopes": scopes, "resource": self.resource}
            access = self.issue(db, "access", client.client_id, data, 900, grant)
            refresh = self.issue(db, "refresh", client.client_id, data, 30 * 86400, grant)
        return OAuthToken(
            access_token=access, expires_in=900, refresh_token=refresh, scope=" ".join(scopes)
        )

    async def exchange_authorization_code(self, client, authorization_code):
        return self.swap(client, "code", authorization_code.code, authorization_code.scopes)

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        return self.swap(client, "refresh", refresh_token.token, scopes)

    async def revoke_token(self, token):
        with self.store.db(True) as db:
            db.execute(
                "DELETE FROM grants WHERE id IN (SELECT grant_id FROM credentials WHERE hash=? AND client=?)",
                (digest(token.token), token.client_id),
            )
