"""Each bookmaker's settings, stored as JSON."""

import json

from asyncpg import Record

from autobet.books import TIPPMIXPRO, Tippmixpro
from autobet.models import JsonValue
from autobet.storage.table import Table

_GET = "SELECT config, enabled FROM bookmakers WHERE slug = $1"
_ENABLE = "UPDATE bookmakers SET enabled = $2 WHERE slug = $1"
_SAVE = "UPDATE bookmakers SET config = $2::jsonb WHERE slug = $1"


def _known(row: Record) -> dict[str, JsonValue]:
    """The stored settings the model knows about."""
    config: dict[str, JsonValue] = json.loads(row["config"])

    return {key: config[key] for key in Tippmixpro.model_fields if key in config}


class Bookmakers(Table):
    """Bookmaker settings, checked by the bookmaker's own model."""

    async def stored(self, slug: str = TIPPMIXPRO) -> dict[str, JsonValue]:
        """Only the settings that were set."""
        return _known(await self._get(slug))

    async def config(self, slug: str = TIPPMIXPRO) -> Tippmixpro:
        """The bookmaker's settings. Fails if it is not enabled."""
        row = await self._get(slug)

        if not row["enabled"]:
            raise ValueError(
                f"{slug} is not configured: fill it in with `python -m autobet book "
                f"<key> <value>`, then `python -m autobet book --enable`"
            )

        return Tippmixpro.model_validate(_known(row))

    async def enable(self, *, enabled: bool, slug: str = TIPPMIXPRO) -> None:
        """Enable or disable the bookmaker."""
        await self._db.execute(_ENABLE, slug, enabled)

    async def enabled(self, slug: str = TIPPMIXPRO) -> bool:
        """Whether the bookmaker is enabled."""
        return bool((await self._get(slug))["enabled"])

    async def save(self, key: str, value: JsonValue, slug: str = TIPPMIXPRO) -> None:
        """Check and save one setting."""
        config = Tippmixpro.model_validate(await self.stored(slug) | {key: value})
        await self._db.execute(_SAVE, slug, json.dumps(config.model_dump(mode="json")))

    async def _get(self, slug: str) -> Record:
        """The bookmaker's row. Fails if there is none."""
        row = await self._db.fetchrow(_GET, slug)

        if row is None:
            raise ValueError(f"no bookmaker row for {slug}")

        return row
