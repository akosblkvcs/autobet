"""The pages a person owns: their account at the book, their terms, their bets."""

import secrets
from typing import Annotated

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import ValidationError

from autobet.books import TIPPMIXPRO
from autobet.models import SignedIn
from autobet.web.context import Context, bets_page, templates, whoever

Field = Annotated[str, Form()]
Blank = Annotated[str, Form()]
Page = Annotated[int, Query(ge=1)]


def _back(page: str) -> RedirectResponse:
    """Back to the page, so a reload does not repeat the change."""
    return RedirectResponse(page, status_code=303)


def _reason(refused: Exception) -> str:
    """Why a value was refused, as the page says it."""
    if isinstance(refused, ValidationError):
        return str(refused.errors()[0].get("msg", refused))

    return str(refused)


async def _owner(request: Request, context: Context, csrf: str) -> SignedIn | Response:
    """The person making this change, or the response to send instead."""
    session = await whoever(request, context)

    if isinstance(session, Response):
        return session

    if not secrets.compare_digest(session.csrf, csrf):
        return Response("stale form", status_code=403)

    return session


async def _settings(
    request: Request, context: Context, session: SignedIn, error: str = ""
) -> Response:
    """Their terms as they stand, with a reason when a change was refused."""
    store = context.store
    held = await store.user_settings.get(session.user.id)
    policy = await store.config.policy()

    return templates.TemplateResponse(
        request,
        "settings.html",
        {
            "held": held,
            "defaults": policy,
            "own": held.overrides,
            "error": error,
            "session": session,
        },
        status_code=400 if error else 200,
    )


async def _account(
    request: Request, context: Context, session: SignedIn, error: str = ""
) -> Response:
    """Their bookmaker account, which the page never prints the password of."""
    return templates.TemplateResponse(
        request,
        "account.html",
        {
            "account": await context.store.accounts.get(session.user.id, TIPPMIXPRO),
            "error": error,
            "session": session,
        },
        status_code=400 if error else 200,
    )


def _settings_routes(api: APIRouter, context: Context) -> None:
    """The settings page: a person's own betting terms."""
    store = context.store

    @api.get("/settings", response_class=HTMLResponse)
    async def settings(request: Request) -> Response:
        session = await whoever(request, context)

        return (
            session if isinstance(session, Response) else await _settings(request, context, session)
        )

    @api.post("/settings")
    async def set_term(request: Request, csrf: Field, key: Field, value: Blank = "") -> Response:
        who = await _owner(request, context, csrf)

        if isinstance(who, Response):
            return who

        try:
            await store.user_settings.save(who.user.id, key, value or None)
        except (ValidationError, ValueError) as refused:
            return await _settings(request, context, who, _reason(refused))

        return _back("/settings")


def _account_routes(api: APIRouter, context: Context) -> None:
    """The account page: the bookmaker login a person bets with."""
    store = context.store

    @api.get("/account", response_class=HTMLResponse)
    async def account(request: Request) -> Response:
        session = await whoever(request, context)

        return (
            session if isinstance(session, Response) else await _account(request, context, session)
        )

    @api.post("/account")
    async def save_account(
        request: Request, csrf: Field, username: Blank = "", password: Blank = ""
    ) -> Response:
        who = await _owner(request, context, csrf)

        if isinstance(who, Response):
            return who

        if not username or not password:
            return await _account(request, context, who, "both the username and the password")

        await store.accounts.save(who.user.id, TIPPMIXPRO, username, password)

        return _back("/account")

    @api.post("/account/forget")
    async def forget_account(request: Request, csrf: Field) -> Response:
        who = await _owner(request, context, csrf)

        if isinstance(who, Response):
            return who

        await store.accounts.delete(who.user.id, TIPPMIXPRO)

        return _back("/account")


def router(context: Context) -> APIRouter:
    """Build the routes every signed-in person has for their own bets."""
    api = APIRouter()
    store = context.store

    @api.get("/bets", response_class=HTMLResponse)
    async def bets(request: Request, page: Page = 1) -> Response:
        session = await whoever(request, context)

        if isinstance(session, Response):
            return session

        return templates.TemplateResponse(
            request,
            "bets.html",
            {**await bets_page(store, page, session.user.id), "session": session},
        )

    _settings_routes(api, context)
    _account_routes(api, context)

    return api
