"""Settings an admin can change without a deploy."""

import json

from pydantic import BaseModel

from autobet.models import JsonValue
from autobet.policy import Integrations, Policy
from autobet.storage.table import Table

MODELS: tuple[type[BaseModel], ...] = (Policy, Integrations)

_ALL = "SELECT key, value FROM config ORDER BY key"
_SAVE = """
    INSERT INTO config (key, value, updated_by) VALUES ($1, $2::jsonb, $3)
    ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value,
                                    updated_at = now(),
                                    updated_by = EXCLUDED.updated_by
"""


def _owner(key: str) -> type[BaseModel]:
    """The model a key belongs to."""
    for model in MODELS:
        if key in model.model_fields:
            return model

    raise ValueError(f"unknown setting: {key}")


class Config(Table):
    """Service settings. Defaults live in code, so an empty table works."""

    async def stored(self) -> dict[str, JsonValue]:
        """Only the settings that were set."""
        known = {name for model in MODELS for name in model.model_fields}

        return {
            row["key"]: json.loads(row["value"])
            for row in await self._db.fetch(_ALL)
            if row["key"] in known
        }

    async def policy(self) -> Policy:
        """The betting limits: stored values over the defaults."""
        return Policy.model_validate(await self._for(Policy))

    async def integrations(self) -> Integrations:
        """The Telegram and Claude keys, read once at startup."""
        return Integrations.model_validate(await self._for(Integrations))

    async def save(self, key: str, value: JsonValue, actor_id: int | None = None) -> None:
        """Check and save one setting."""
        model = _owner(key)
        current = model.model_validate(await self._for(model)).model_dump(mode="json")
        validated = model.model_validate(current | {key: value})
        stored = json.dumps(validated.model_dump(mode="json")[key])

        await self._db.execute(_SAVE, key, stored, actor_id)

    async def _for(self, model: type[BaseModel]) -> dict[str, JsonValue]:
        """The stored settings of one model."""
        stored = await self.stored()

        return {key: stored[key] for key in model.model_fields if key in stored}
