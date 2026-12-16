"""OIDC sign-in through the identity provider, and the session cookie.

1. /auth/login: Flow.new() makes state, nonce and a PKCE verifier. save_flow()
   stores them in a cookie, and the browser goes to authorize_url().
2. The user signs in at the provider, which redirects back to /auth/callback
   with a code and the state.
3. /auth/callback: load_flow() reads the cookie, and the state must match it.
4. identify() exchanges the code and the verifier for tokens, checks the ID
   token in _claims(), and reads the user's profile from userinfo.
5. The user is saved, a session is opened, and keep_session() sets its cookie.
6. On every later request, signed_in() finds the session by that cookie.
"""

import base64
import hashlib
import secrets
import time
import unicodedata
from http import HTTPStatus

import httpx2
import structlog
from fastapi import Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ValidationError, field_validator

from autobet.config import Settings
from autobet.models import SignedIn
from autobet.storage import Store
from autobet.storage.sessions import SESSION_DAYS

log = structlog.get_logger(__name__)

SESSION_COOKIE = "autobet_session"
_FLOW_COOKIE = "autobet_flow"
_FLOW_MAX_AGE = 600
_TIMEOUT = 15.0


class SignInError(RuntimeError):
    """Sign-in failed error."""


class Endpoints(BaseModel):
    """The endpoints used from the provider."""

    authorization_endpoint: str
    token_endpoint: str
    userinfo_endpoint: str


class Tokens(BaseModel):
    """The token endpoint's response."""

    access_token: str
    id_token: str


class Claims(BaseModel):
    """The ID token claims we check."""

    iss: str
    sub: str
    aud: str | list[str]
    exp: int
    nonce: str = ""


class Profile(BaseModel):
    """The userinfo endpoint's response."""

    sub: str
    email: str = ""
    name: str = ""

    @field_validator("email", "name")
    @classmethod
    def _printable(cls, value: str) -> str:
        """Remove control and invisible characters; the CLI prints these."""
        return "".join(
            one for one in value if unicodedata.category(one) not in ("Cc", "Cf")
        ).strip()


class Flow(BaseModel):
    """One sign-in's random values, kept in a cookie until the callback."""

    state: str
    nonce: str
    verifier: str

    @classmethod
    def new(cls) -> Flow:
        """Random values for a new sign-in."""
        return cls(
            state=secrets.token_urlsafe(16),
            nonce=secrets.token_urlsafe(16),
            verifier=secrets.token_urlsafe(48),
        )

    @property
    def challenge(self) -> str:
        """The PKCE challenge: base64url(sha256(verifier)), without padding."""
        digest = hashlib.sha256(self.verifier.encode()).digest()

        return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def _claims(id_token: str, settings: Settings, nonce: str) -> Claims:
    """Decode the ID token and check its claims."""
    payload = id_token.split(".")[1]
    padded = payload + "=" * (-len(payload) % 4)

    try:
        claims = Claims.model_validate_json(base64.urlsafe_b64decode(padded))
    except ValueError as error:
        raise SignInError("the provider sent a token we cannot read") from error

    audience = claims.aud if isinstance(claims.aud, list) else [claims.aud]

    if claims.iss != settings.oidc_issuer:
        raise SignInError("the token came from another issuer")

    if settings.oidc_client_id not in audience:
        raise SignInError("the token was issued to another client")

    if claims.exp <= int(time.time()):
        raise SignInError("the token had already expired")

    if claims.nonce != nonce:
        raise SignInError("the token answers a different sign-in")

    return claims


class Provider:
    """Client for the identity provider."""

    def __init__(self, settings: Settings) -> None:
        """Endpoints are fetched on first use."""
        self._settings = settings
        self._found: Endpoints | None = None

    async def _discovered(self, client: httpx2.AsyncClient) -> Endpoints:
        """Fetch the endpoints once, and refuse any outside the issuer."""
        if self._found is not None:
            return self._found

        issuer = self._settings.oidc_issuer
        answer = await client.get(f"{issuer}/.well-known/openid-configuration")
        found = Endpoints.model_validate_json(answer.content)

        for endpoint in (found.token_endpoint, found.userinfo_endpoint):
            if not endpoint.startswith(f"{issuer}/"):
                raise SignInError(f"the provider points {endpoint} off its own host")

        self._found = found

        return found

    async def authorize_url(self, flow: Flow) -> str:
        """The provider's login page URL for this sign-in."""
        if not self._settings.oidc_issuer:
            raise SignInError("no identity provider is configured")

        async with httpx2.AsyncClient(timeout=_TIMEOUT) as client:
            found = await self._discovered(client)

        query = httpx2.QueryParams(
            client_id=self._settings.oidc_client_id,
            redirect_uri=self._settings.oidc_redirect_url,
            response_type="code",
            scope="openid profile email",
            state=flow.state,
            nonce=flow.nonce,
            code_challenge=flow.challenge,
            code_challenge_method="S256",
        )

        return f"{found.authorization_endpoint}?{query}"

    async def identify(self, code: str, flow: Flow) -> Profile:
        """Exchange the code for tokens, check them, and return the profile."""
        settings = self._settings

        async with httpx2.AsyncClient(timeout=_TIMEOUT) as client:
            found = await self._discovered(client)
            answer = await client.post(
                found.token_endpoint,
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": settings.oidc_redirect_url,
                    "code_verifier": flow.verifier,
                },
                auth=(
                    settings.oidc_client_id,
                    settings.oidc_client_secret.get_secret_value(),
                ),
            )

            if answer.status_code != HTTPStatus.OK:
                raise SignInError(f"the provider refused the code: {answer.text[:120]}")

            tokens = Tokens.model_validate_json(answer.content)
            claims = _claims(tokens.id_token, settings, flow.nonce)
            who = await client.get(
                found.userinfo_endpoint,
                headers={"Authorization": f"Bearer {tokens.access_token}"},
            )
            profile = Profile.model_validate_json(who.content)

        if profile.sub != claims.sub:
            raise SignInError("the profile and the token name different people")

        return profile


async def signed_in(request: Request, store: Store) -> SignedIn | None:
    """The session of this request, or None."""
    token = request.cookies.get(SESSION_COOKIE)

    return None if not token else await store.sessions.get(token)


def save_flow(response: RedirectResponse, flow: Flow, settings: Settings) -> None:
    """Store the flow in a cookie for the callback."""
    response.set_cookie(
        _FLOW_COOKIE,
        flow.model_dump_json(),
        max_age=_FLOW_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=settings.environment == "production",
    )


def load_flow(request: Request) -> Flow:
    """Read the flow that save_flow stored."""
    saved = request.cookies.get(_FLOW_COOKIE)

    if not saved:
        raise SignInError("the sign-in took too long, or cookies are blocked")

    try:
        return Flow.model_validate_json(saved)
    except ValidationError as error:
        raise SignInError("the sign-in cookie is not one of ours") from error


def keep_session(response: RedirectResponse, token: str, settings: Settings) -> None:
    """Set the session cookie, and delete the flow cookie."""
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=SESSION_DAYS * 24 * 60 * 60,
        httponly=True,
        samesite="lax",
        secure=settings.environment == "production",
    )
    response.delete_cookie(_FLOW_COOKIE)
