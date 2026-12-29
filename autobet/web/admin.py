"""Admin pages: activity, users, channels, books and settings."""

import secrets
from collections.abc import Awaitable, Callable
from typing import Annotated, Literal

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, ValidationError

from autobet.books import Tippmixpro
from autobet.models import JsonValue, SignedIn
from autobet.policy import SECRETS
from autobet.web.context import Context, admin_only, bets_page, templates

Field = Annotated[str, Form()]
Number = Annotated[int, Form()]
Switch = Annotated[bool, Form()]
Result = Annotated[Literal["won", "lost", "void"], Form()]
PageNumber = Annotated[int, Form(ge=1)]
Page = Annotated[int, Query(ge=1)]

type Tab = Callable[[Request, Context, SignedIn], Awaitable[Response]]


def _back(tab: str) -> RedirectResponse:
    """Redirect to a tab. 303, so a reload doesn't repeat the POST."""
    return RedirectResponse(f"/admin/{tab}", status_code=303)


def _reason(refused: ValueError) -> str:
    """The message to show for a refused value."""
    if isinstance(refused, ValidationError):
        return refused.errors()[0]["msg"]

    return str(refused)


async def _show(request: Request, context: Context, tab: Tab) -> Response:
    """Show a tab to an admin. Anyone else gets what admin_only returns."""
    guarded = await admin_only(request, context)

    if isinstance(guarded, Response):
        return guarded

    return await tab(request, context, guarded)


async def _actor(request: Request, context: Context, csrf: str) -> SignedIn | Response:
    """The admin posting this form, or the response to return instead."""
    guarded = await admin_only(request, context)

    if isinstance(guarded, Response):
        return guarded

    if not secrets.compare_digest(guarded.csrf, csrf):
        return Response("stale form", status_code=403)

    return guarded


def _fields(held: BaseModel) -> list[dict[str, JsonValue]]:
    """One form row per field of the model. A secret's value is never shown."""
    rows: list[dict[str, JsonValue]] = []

    for name, field in type(held).model_fields.items():
        value = getattr(held, name)
        rows.append(
            {
                "name": name,
                "value": "" if name in SECRETS else str(value),
                "secret": name in SECRETS,
                "set": bool(value),
                "switch": isinstance(value, bool),
                "description": field.description or "",
            }
        )

    return rows


def _render(
    request: Request, name: str, session: SignedIn, error: str, **values: object
) -> Response:
    """Render a tab. With an error, the status is 400."""
    return templates.TemplateResponse(
        request,
        name,
        {**values, "error": error, "session": session},
        status_code=400 if error else 200,
    )


async def _settings(
    request: Request, context: Context, session: SignedIn, error: str = ""
) -> Response:
    """The settings tab: the limits and the keys."""
    config = context.store.config

    return _render(
        request,
        "admin_settings.html",
        session,
        error,
        limits=_fields(await config.policy()),
        keys=_fields(await config.integrations()),
    )


async def _books(
    request: Request, context: Context, session: SignedIn, error: str = ""
) -> Response:
    """The books tab: the bookmaker's settings, and whether it is enabled."""
    bookmakers = context.store.bookmakers

    return _render(
        request,
        "admin_book.html",
        session,
        error,
        book=_fields(Tippmixpro.model_validate(await bookmakers.stored())),
        book_enabled=await bookmakers.enabled(),
    )


async def _users(
    request: Request, context: Context, session: SignedIn, error: str = ""
) -> Response:
    """The users tab."""
    people = await context.store.users.all()

    return _render(request, "admin_users.html", session, error, people=people)


async def _channels(
    request: Request, context: Context, session: SignedIn, error: str = ""
) -> Response:
    """The channels tab."""
    channels = await context.store.channels.all()

    return _render(request, "admin_channels.html", session, error, channels=channels)


def _activity_routes(api: APIRouter, context: Context) -> None:
    """The activity tab: every user's tips, and settling or deleting one."""
    store = context.store

    @api.get("/activity", response_class=HTMLResponse)
    async def activity_tab(request: Request, page: Page = 1) -> Response:
        guarded = await admin_only(request, context)

        if isinstance(guarded, Response):
            return guarded

        return templates.TemplateResponse(
            request,
            "all_bets.html",
            {**await bets_page(store, page), "settling": True, "session": guarded},
        )

    @api.post("/settle")
    async def settle(
        request: Request, csrf: Field, tip_id: Number, result: Result, page: PageNumber
    ) -> Response:
        who = await _actor(request, context, csrf)

        if isinstance(who, Response):
            return who

        await store.bets.settle(tip_id, result)

        return RedirectResponse(f"/admin/activity?page={page}#tip-{tip_id}", status_code=303)

    @api.post("/delete")
    async def delete(request: Request, csrf: Field, tip_id: Number, page: PageNumber) -> Response:
        who = await _actor(request, context, csrf)

        if isinstance(who, Response):
            return who

        await store.messages.delete_refused(tip_id)

        return RedirectResponse(f"/admin/activity?page={page}", status_code=303)


def _settings_routes(api: APIRouter, context: Context) -> None:
    """The settings tab: the app's own configuration."""
    store = context.store

    @api.get("/settings", response_class=HTMLResponse)
    async def settings_tab(request: Request) -> Response:
        return await _show(request, context, _settings)

    @api.post("/setting")
    async def save_setting(
        request: Request, csrf: Field, key: Field, value: Field = ""
    ) -> Response:
        who = await _actor(request, context, csrf)

        if isinstance(who, Response):
            return who

        # Blank means unchanged: a secret's field is always empty on the page.
        if not value:
            return _back("settings")

        try:
            await store.config.save(key, value, who.user.id)
        except ValueError as refused:
            return await _settings(request, context, who, _reason(refused))

        return _back("settings")


def _books_routes(api: APIRouter, context: Context) -> None:
    """The books tab: each bookmaker's configuration, and switching it on."""
    store = context.store

    @api.get("/books", response_class=HTMLResponse)
    async def books_tab(request: Request) -> Response:
        return await _show(request, context, _books)

    @api.post("/books")
    async def save_book(request: Request, csrf: Field, key: Field, value: Field = "") -> Response:
        who = await _actor(request, context, csrf)

        if isinstance(who, Response):
            return who

        try:
            await store.bookmakers.save(key, value)
        except ValueError as refused:
            return await _books(request, context, who, _reason(refused))

        return _back("books")

    @api.post("/books/enable")
    async def enable_book(request: Request, csrf: Field) -> Response:
        who = await _actor(request, context, csrf)

        if isinstance(who, Response):
            return who

        await store.bookmakers.enable(enabled=True)

        return _back("books")


def _users_routes(api: APIRouter, context: Context) -> None:
    """The users tab: everyone who signed in, and disabling one."""
    store = context.store

    @api.get("/users", response_class=HTMLResponse)
    async def users_tab(request: Request) -> Response:
        return await _show(request, context, _users)

    @api.post("/user")
    async def set_user(request: Request, csrf: Field, user_id: Number, active: Switch) -> Response:
        who = await _actor(request, context, csrf)

        if isinstance(who, Response):
            return who

        if user_id == who.user.id:
            return await _users(request, context, who, "disabling yourself would lock you out")

        await store.set_user_status(user_id, active=active)

        return _back("users")


def _channels_routes(api: APIRouter, context: Context) -> None:
    """The channels tab: the Telegram chats tips are read from."""
    store = context.store

    @api.get("/channels", response_class=HTMLResponse)
    async def channels_tab(request: Request) -> Response:
        return await _show(request, context, _channels)

    @api.post("/channel")
    async def set_channel(
        request: Request, csrf: Field, chat_id: Number, enabled: Switch
    ) -> Response:
        who = await _actor(request, context, csrf)

        if isinstance(who, Response):
            return who

        if enabled:
            await store.channels.watch(chat_id)
        else:
            await store.channels.unwatch(chat_id)

        return _back("channels")


def router(context: Context) -> APIRouter:
    """The /admin routes."""
    api = APIRouter(prefix="/admin")

    @api.get("")
    async def index(request: Request) -> Response:
        guarded = await admin_only(request, context)

        return guarded if isinstance(guarded, Response) else _back("activity")

    _activity_routes(api, context)
    _settings_routes(api, context)
    _books_routes(api, context)
    _users_routes(api, context)
    _channels_routes(api, context)

    return api
