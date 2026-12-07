"""The Telegram chats tips come from."""

from autobet.storage.table import Table

_ENABLED_CHATS = "SELECT chat_id FROM channels WHERE enabled ORDER BY chat_id"
_IS_WATCHED = "SELECT enabled FROM channels WHERE chat_id = $1"
_ALL = "SELECT chat_id, title, enabled FROM channels ORDER BY chat_id"
_WATCH = """
    INSERT INTO channels (chat_id, title) VALUES ($1, $2)
    ON CONFLICT (chat_id) DO UPDATE SET enabled = true
"""
_UNWATCH = "UPDATE channels SET enabled = false WHERE chat_id = $1"
_SAVE = """
    INSERT INTO channels (chat_id, title) VALUES ($1, $2)
    ON CONFLICT (chat_id) DO UPDATE SET title = EXCLUDED.title
"""
# The update changes nothing. It makes RETURNING give the id of an existing chat too.
_ADD = """
    INSERT INTO channels (chat_id, title) VALUES ($1, $2)
    ON CONFLICT (chat_id) DO UPDATE SET chat_id = EXCLUDED.chat_id
    RETURNING id
"""


class Channels(Table):
    """Telegram chats, watched or not."""

    async def enabled_chats(self) -> list[int]:
        """The ids of the watched chats."""
        return [row["chat_id"] for row in await self._db.fetch(_ENABLED_CHATS)]

    async def is_watched(self, chat_id: int) -> bool:
        """Whether a chat is watched."""
        return bool(await self._db.fetchval(_IS_WATCHED, chat_id))

    async def all(self) -> list[tuple[int, str, bool]]:
        """Every chat: its id, its title and whether it is watched."""
        rows = await self._db.fetch(_ALL)

        return [(row["chat_id"], row["title"], row["enabled"]) for row in rows]

    async def watch(self, chat_id: int) -> None:
        """Watch a chat, adding it if it is new."""
        await self._db.execute(_WATCH, chat_id, str(chat_id))

    async def unwatch(self, chat_id: int) -> None:
        """Stop watching a chat."""
        await self._db.execute(_UNWATCH, chat_id)

    async def save(self, chat_id: int, title: str) -> None:
        """Save a chat's title."""
        await self._db.execute(_SAVE, chat_id, title)

    async def add(self, chat_id: int, title: str) -> int:
        """Add a chat if it is new, and return its id. Keeps an existing title."""
        channel_id: int = await self._db.fetchval(_ADD, chat_id, title)

        return channel_id
