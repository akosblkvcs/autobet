"""Sign-in routes: out to the provider at /auth/login, back at /auth/callback."""

import secrets

import structlog
from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response

from autobet.web.auth import Flow, SignInError, keep_session, load_flow, save_flow
from autobet.web.context import Context, templates

log = structlog.get_logger(__name__)


def _answered(request: Request, code: str, state: str) -> Flow:
    """The sign-in this answer belongs to, refused unless it matches."""
    flow = load_flow(request)

    if not code or not secrets.compare_digest(state, flow.state):
        raise SignInError("the answer did not match the sign-in")

    return flow


def router(context: Context) -> APIRouter:
    """The /auth routes."""
    api = APIRouter(prefix="/auth")

    @api.get("/login")
    async def login(request: Request) -> Response:
        """Redirect to the provider's login page."""
        flow = Flow.new()

        try:
            url = await context.provider.authorize_url(flow)
        except SignInError as error:
            log.exception("sign_in_unavailable", detail=str(error))

            return templates.TemplateResponse(
                request, "signin_failed.html", {"reason": str(error)}, status_code=503
            )

        response = RedirectResponse(url, status_code=303)
        save_flow(response, flow, context.settings)

        return response

    @api.get("/callback")
    async def callback(request: Request, code: str = "", state: str = "") -> Response:
        """Check the provider's answer, then start a session."""
        try:
            flow = _answered(request, code, state)
            profile = await context.provider.identify(code, flow)
        except SignInError as error:
            log.warning("sign_in_failed", detail=str(error))

            return templates.TemplateResponse(
                request, "signin_failed.html", {"reason": str(error)}, status_code=403
            )

        admin = profile.email in context.settings.admin_emails
        user = await context.store.users.signed_in(
            profile.sub, profile.email, profile.name, admin=admin
        )

        # A disabled user gets no row back.
        if user is None:
            log.warning("sign_in_refused", subject=profile.sub)

            return templates.TemplateResponse(
                request,
                "denied.html",
                {"reason": "this account is disabled here"},
                status_code=403,
            )

        token = await context.store.sessions.open(user)

        log.info("signed_in", user=user.email, role=user.role)

        response = RedirectResponse("/", status_code=303)
        keep_session(response, token, context.settings)

        return response

    return api
