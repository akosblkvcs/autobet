"""Command line entrypoints."""

# pyright: reportUnknownArgumentType=false, reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false, reportGeneralTypeIssues=false

import argparse
import asyncio
from collections.abc import Callable, Coroutine
from getpass import getpass

import structlog

from autobet import markets
from autobet.app import run_service
from autobet.books import TIPPMIXPRO, Tippmixpro
from autobet.config import Settings, load_settings
from autobet.connection import connected
from autobet.index import Index
from autobet.logs import configure_logging
from autobet.models import JsonValue, User
from autobet.policy import SECRETS
from autobet.storage import Store
from autobet.storage.config import MODELS
from autobet.telegram import SessionError, build_client, connect_authorized

log = structlog.get_logger(__name__)


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level argument parser."""
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("run")
    sub.add_parser("login")
    sub.add_parser("chats")
    sub.add_parser("migrate")
    sub.add_parser("markets")
    sub.add_parser("index")

    config = sub.add_parser("config")
    config.add_argument("key", nargs="?")
    config.add_argument("value", nargs="?")
    config.add_argument("--reveal", action="store_true")

    book = sub.add_parser("book")
    book.add_argument("key", nargs="?")
    book.add_argument("value", nargs="?")
    arming = book.add_mutually_exclusive_group()
    arming.add_argument("--enable", action="store_true")
    arming.add_argument("--disable", action="store_true")

    user = sub.add_parser("user")
    user.add_argument("whom", nargs="?")
    user.add_argument("key", nargs="?")
    user.add_argument("value", nargs="?")

    account = sub.add_parser("account")
    account.add_argument("action", nargs="?", choices=("add", "forget"))
    account.add_argument("whom", nargs="?")

    channel = sub.add_parser("channel")
    channel.add_argument("action", nargs="?", choices=("enable", "disable"))
    channel.add_argument("chat_id", nargs="?", type=int)

    return parser


async def cmd_login(settings: Settings) -> None:
    """Interactively authenticate and write the reusable session file."""
    store = await Store.connect(settings.database_url, settings.encryption_key)
    client = build_client(settings, await store.config.integrations())

    await store.close()
    await client.start()

    print(f"Session written to {settings.telegram_session}")

    await client.disconnect()


async def cmd_chats(settings: Settings) -> None:
    """List every chat the session can see, with their ids and names."""
    store = await Store.connect(settings.database_url, settings.encryption_key)
    client = build_client(settings, await store.config.integrations())

    await store.close()
    await connect_authorized(client)

    async for dialog in client.iter_dialogs():
        print(f"{dialog.id:>16}  {dialog.name}")

    await client.disconnect()


async def cmd_migrate(settings: Settings) -> None:
    """Apply pending migrations; `run` does this on startup too."""
    store = await Store.connect(settings.database_url, settings.encryption_key)

    await store.close()


async def cmd_config(
    settings: Settings, key: str | None, value: str | None, *, reveal: bool
) -> None:
    """Show the stored configuration, or set one value."""
    store = await Store.connect(settings.database_url, settings.encryption_key)

    if key is not None and value is not None:
        await store.config.save(key, value)

    stored = await store.config.stored()

    for model in MODELS:
        held = model.model_validate(
            {name: stored[name] for name in model.model_fields if name in stored}
        )

        for name, field in model.model_fields.items():
            source = "stored" if name in stored else "default"
            shown = str(getattr(held, name))

            if name in SECRETS and not reveal:
                shown = "configured" if shown else "not configured"

            print(f"{name:<22} {shown:<16} {source:<8} {field.description}")

    await store.close()


async def cmd_book(
    settings: Settings, key: str | None, value: str | None, *, enable: bool, disable: bool
) -> None:
    """Show the book's endpoints, set one, or let the book be used."""
    store = await Store.connect(settings.database_url, settings.encryption_key)

    if key is not None and value is not None:
        await store.bookmakers.save(key, value)

    if enable or disable:
        await store.bookmakers.enable(enabled=enable)

    stored = await store.bookmakers.stored()

    for name, field in Tippmixpro.model_fields.items():
        source = "stored" if name in stored else "default"
        shown = str(stored.get(name, ""))
        print(f"{name:<10} {shown:<44} {source:<8} {field.description}")

    print(f"enabled    {await store.bookmakers.enabled()}")

    await store.close()


async def _person(store: Store, whom: str) -> User | None:
    """The user a command names, by id or by address, or None with the reason."""
    if whom.isdigit():
        found = await store.users.get(int(whom))

        if found is None:
            print(f"no user {whom}")

        return found

    people = await store.users.matching(whom)

    if not people:
        print(f"nobody signs in as {whom}")
    elif len(people) > 1:
        ids = ", ".join(str(one.id) for one in people)
        print(f"{len(people)} people sign in as {whom}; name one by id: {ids}")

    return people[0] if len(people) == 1 else None


async def cmd_account(settings: Settings, action: str | None, whom: str | None) -> None:
    """List the accounts tips are staked through, or add and remove one."""
    if not settings.encryption_key:
        print("ENCRYPTION_KEY is not set: `openssl rand -hex 32` makes one")

        return

    store = await Store.connect(settings.database_url, settings.encryption_key)

    if action is not None and whom is not None:
        user = await _person(store, whom)

        if user is None:
            await store.close()

            return

        if action == "add":
            await store.accounts.save(
                user.id,
                TIPPMIXPRO,
                await asyncio.to_thread(input, "username: "),
                await asyncio.to_thread(getpass, "password: "),
            )
        else:
            await store.accounts.delete(user.id, TIPPMIXPRO)

    accounts = await store.accounts.all(TIPPMIXPRO)

    if not accounts:
        print("no accounts; add one with `account add <email>`")

    for account in accounts:
        owner = await store.users.get(account.user_id)
        print(f"{account.user_id:>4}  {(owner.display if owner else '?'):<28} {account.username}")

    await store.close()


async def cmd_user(
    settings: Settings, whom: str | None, key: str | None, value: str | None
) -> None:
    """Show what each person stakes and on what terms, or change one of them."""
    store = await Store.connect(settings.database_url, settings.encryption_key)

    if whom is not None and key is not None and value is not None:
        user = await _person(store, whom)

        if user is None:
            await store.close()

            return

        await store.user_settings.save(user.id, key, _own(value))

    policy = await store.config.policy()
    people = await store.users.all()

    if not people:
        print("nobody has signed in yet")

    for person in people:
        held = await store.user_settings.get(person.user.id)
        own = held.overrides
        terms = held.over(policy)
        drop = _shown(terms.max_odds_drop_percent, own="max_odds_drop_percent" in own)
        rise = _shown(terms.max_odds_rise_percent, own="max_odds_rise_percent" in own)
        print(
            f"{person.user.id:>4}  {person.user.display:<28} "
            f"{'paused' if terms.paused else 'active':<7} "
            f"stake {_shown(terms.stake, own='stake' in own):<9} "
            f"drop {drop:<8} rise {rise}"
        )

    if people:
        print("* follows the service; `user <whom> <key> default` gives it back")

    await store.close()


def _own(raw: str) -> JsonValue:
    """What was typed, with `default` meaning "follow the service"."""
    return None if raw in ("default", "service") else raw


def _shown(value: object, *, own: bool) -> str:
    """One of somebody's terms, starred when it is the service's rather than theirs."""
    return f"{value}" if own else f"{value}*"


async def cmd_channel(settings: Settings, action: str | None, chat_id: int | None) -> None:
    """List the watched chats, or enable and disable one."""
    store = await Store.connect(settings.database_url, settings.encryption_key)

    if action is not None and chat_id is not None:
        if action == "enable":
            await store.channels.watch(chat_id)
        else:
            await store.channels.unwatch(chat_id)

    channels = await store.channels.all()

    if not channels:
        print("no channels; add one with `channel enable <chat_id>`")

    for watched_id, title, enabled in channels:
        print(f"{watched_id:>16}  {'on ' if enabled else 'off'}  {title}")

    await store.close()


async def cmd_index(settings: Settings) -> None:
    """Walk the bookmaker's board and store the event index."""
    store = await Store.connect(settings.database_url, settings.encryption_key)

    print(f"{await Index(store).rebuild()} events indexed")

    await store.close()


async def cmd_markets(settings: Settings) -> None:
    """Harvest the bookmaker's bet types so the parser can name them."""
    store = await Store.connect(settings.database_url, settings.encryption_key)
    events = await store.events.all()
    before = markets.load(settings.market_families)

    async with connected(await store.bookmakers.config()) as connection:
        harvested = await markets.harvest(connection, events)

    vocabulary = markets.merge(before, harvested)

    markets.save(vocabulary, settings.market_families)

    added = sum(len(set(names) - set(before.get(sport, ()))) for sport, names in vocabulary.items())

    print(
        f"{sum(len(names) for names in vocabulary.values())} bet types "
        f"across {len(vocabulary)} sports, {added} new -> {settings.market_families}"
    )

    await store.close()


def _commands(
    settings: Settings, args: argparse.Namespace
) -> dict[str, Callable[[], Coroutine[object, object, None]]]:
    """Every command as a thunk, so dispatch is a lookup and not a ladder."""
    return {
        "run": lambda: run_service(settings),
        "login": lambda: cmd_login(settings),
        "chats": lambda: cmd_chats(settings),
        "migrate": lambda: cmd_migrate(settings),
        "markets": lambda: cmd_markets(settings),
        "index": lambda: cmd_index(settings),
        "config": lambda: cmd_config(settings, args.key, args.value, reveal=args.reveal),
        "book": lambda: cmd_book(
            settings, args.key, args.value, enable=args.enable, disable=args.disable
        ),
        "user": lambda: cmd_user(settings, args.whom, args.key, args.value),
        "account": lambda: cmd_account(settings, args.action, args.whom),
        "channel": lambda: cmd_channel(settings, args.action, args.chat_id),
    }


def main(argv: list[str] | None = None) -> int:
    """Parse arguments and dispatch to the selected command."""
    args = build_parser().parse_args(argv)
    settings = load_settings()
    configure_logging(settings.log_level, json_output=settings.environment == "production")

    try:
        asyncio.run(_commands(settings, args)[args.command]())
    except SessionError as error:
        log.exception(
            "session_unusable",
            reason=str(error),
            session=str(settings.telegram_session),
            fix=error.fix,
        )

        return 1

    return 0
