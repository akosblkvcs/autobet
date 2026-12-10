"""Postgres storage: one class per table, plus writes that touch several tables."""

from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager

from asyncpg import Pool, create_pool

from autobet.matching import IndexedEvent, IndexedTournament
from autobet.models import IncomingMessage, MessageWithTip, Placement, Tip
from autobet.storage.accounts import Accounts
from autobet.storage.bets import Bets
from autobet.storage.bookmakers import Bookmakers
from autobet.storage.channels import Channels
from autobet.storage.config import Config
from autobet.storage.events import Events
from autobet.storage.messages import Messages
from autobet.storage.migrate import apply_migrations
from autobet.storage.selections import Selections
from autobet.storage.sessions import Sessions
from autobet.storage.table import Database
from autobet.storage.tip_legs import TipLegs
from autobet.storage.tips import Tips
from autobet.storage.tournaments import Tournaments
from autobet.storage.user_settings import UserSettings
from autobet.storage.users import Users


class Tables:
    """One object per table, all on the same database."""

    def __init__(self, db: Database, key: str) -> None:
        """Run every table on this pool or connection."""
        self.accounts = Accounts(db, key)
        self.bets = Bets(db)
        self.bookmakers = Bookmakers(db)
        self.channels = Channels(db)
        self.config = Config(db)
        self.events = Events(db)
        self.messages = Messages(db)
        self.selections = Selections(db)
        self.sessions = Sessions(db)
        self.tip_legs = TipLegs(db)
        self.tips = Tips(db)
        self.tournaments = Tournaments(db)
        self.user_settings = UserSettings(db)
        self.users = Users(db)


class Store(Tables):
    """The tables, plus writes that change several tables at once."""

    def __init__(self, pool: Pool, key: str) -> None:
        """Use connect() instead."""
        super().__init__(pool, key)
        self._pool = pool
        self._key = key

    @classmethod
    async def connect(cls, dsn: str, key: str) -> Store:
        """Connect, and apply any new migrations."""
        pool = await create_pool(dsn, min_size=1, max_size=5)
        await apply_migrations(pool)

        return cls(pool, key)

    async def close(self) -> None:
        """Close every database connection."""
        await self._pool.close()

    @asynccontextmanager
    async def transaction(self) -> AsyncGenerator[Tables]:
        """Writes made inside all happen, or none do."""
        async with self._pool.acquire() as conn, conn.transaction():
            yield Tables(conn, self._key)

    async def add_message(self, message: IncomingMessage) -> bool:
        """Save a message and its chat. False if the message is already saved."""
        async with self.transaction() as tx:
            channel_id = await tx.channels.add(message.chat_id, message.channel)

            return await tx.messages.add(channel_id, message)

    async def record(self, tip: Tip, placement: Placement) -> None:
        """Save a tip with its legs, selections and bets, all at once."""
        resolutions = placement.resolutions or (None,) * len(tip.legs)

        async with self.transaction() as tx:
            tip_id = await tx.tips.save(tip)

            for position, (leg, resolution) in enumerate(
                zip(tip.legs, resolutions, strict=True)
            ):
                leg_id = await tx.tip_legs.save(tip_id, position, leg)

                if resolution is None:
                    await tx.selections.delete(leg_id)
                else:
                    await tx.selections.save(leg_id, resolution)

            for result in placement.results:
                await tx.bets.save(tip_id, result)

    async def replace_index(
        self, events: Sequence[IndexedEvent], walked: Sequence[IndexedTournament]
    ) -> None:
        """Replace the whole index."""
        async with self.transaction() as tx:
            await tx.tournaments.delete_all()
            await tx.tournaments.save(walked)
            await tx.events.save(events)

    async def update_index(
        self, events: Sequence[IndexedEvent], walked: Sequence[IndexedTournament]
    ) -> None:
        """Replace only these tournaments and their events."""
        async with self.transaction() as tx:
            await tx.tournaments.delete([one.id for one in walked])
            await tx.tournaments.save(walked)
            await tx.events.save(events)

    async def set_user_status(self, user_id: int, active: bool) -> None:
        """Enable or disable a user. Disabling also ends their sessions."""
        async with self.transaction() as tx:
            await tx.users.set_status(user_id, active)

            if not active:
                await tx.sessions.revoke(user_id)

    async def recent_tips(
        self, limit: int, user_id: int | None, offset: int
    ) -> list[MessageWithTip]:
        """Latest tips that have bets, newest first. Only one user's, if given."""
        tips = await self.tips.recent(limit, user_id, offset)
        tip_ids = [tip_id for tip_id, _ in tips]
        legs_of = await self.tip_legs.of_tips(tip_ids)
        verdicts_of = await self.bets.of_tips(tip_ids, user_id)
        found: list[MessageWithTip] = []

        for tip_id, message in tips:
            legs = legs_of.get(tip_id, [])
            found.append(
                MessageWithTip(
                    tip_id=tip_id,
                    message=message,
                    legs=tuple(leg for leg, _ in legs),
                    resolutions=tuple(resolution for _, resolution in legs),
                    verdicts=tuple(verdicts_of.get(tip_id, [])),
                )
            )

        return found
