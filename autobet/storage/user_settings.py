"""Each user's own limits. Null means use the default."""

from collections.abc import Sequence

from asyncpg import Record

from autobet.models import JsonValue
from autobet.policy import UserPolicy
from autobet.storage.table import Table

_ALL = """
    SELECT user_id, paused, stake, max_odds_drop_percent, max_odds_rise_percent
    FROM user_settings
    WHERE user_id = ANY($1::bigint[])
"""
_SAVE = """
    INSERT INTO user_settings (user_id, {key}) VALUES ($1, $2)
    ON CONFLICT (user_id) DO UPDATE SET {key} = EXCLUDED.{key}, updated_at = now()
"""


def _to_policy(row: Record) -> UserPolicy:
    """A row as a UserPolicy."""
    return UserPolicy(
        paused=row["paused"],
        stake=row["stake"],
        max_odds_drop_percent=row["max_odds_drop_percent"],
        max_odds_rise_percent=row["max_odds_rise_percent"],
    )


class UserSettings(Table):
    """Each user's own limits, over the service defaults."""

    async def all(self, user_ids: Sequence[int]) -> dict[int, UserPolicy]:
        """These users' limits. Users without a row get the defaults."""
        rows = await self._db.fetch(_ALL, list(user_ids))
        stored = {row["user_id"]: _to_policy(row) for row in rows}

        return {user_id: stored.get(user_id, UserPolicy()) for user_id in user_ids}

    async def get(self, user_id: int) -> UserPolicy:
        """One user's limits."""
        return (await self.all([user_id]))[user_id]

    async def save(self, user_id: int, key: str, value: JsonValue) -> None:
        """Check and save one limit."""
        current = (await self.get(user_id)).model_dump(mode="json")
        terms = UserPolicy.model_validate(current | {key: value})

        await self._db.execute(_SAVE.format(key=key), user_id, getattr(terms, key))
