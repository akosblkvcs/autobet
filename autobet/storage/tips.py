"""The bet a message suggests, shared by every user."""

from asyncpg import Record

from autobet.models import IncomingMessage, Tip
from autobet.storage.table import Table

_SAVE = """
    INSERT INTO tips (message_id, combined_odds)
    VALUES ((SELECT id FROM messages WHERE external_id = $1), $2)
    ON CONFLICT (message_id) DO UPDATE SET combined_odds = EXCLUDED.combined_odds
    RETURNING id
"""
_RECENT = """
    SELECT t.id AS tip_id, m.external_id, c.title AS channel, m.sent_at,
           m.received_at, m.text, m.media_path
    FROM tips t
    JOIN messages m ON m.id = t.message_id
    JOIN channels c ON c.id = m.channel_id
    WHERE EXISTS (
        SELECT 1 FROM bets b
        WHERE b.tip_id = t.id AND ($2::bigint IS NULL OR b.user_id = $2)
    )
    ORDER BY m.received_at DESC, t.id DESC
    LIMIT $1 OFFSET $3
"""


def _to_message(row: Record) -> IncomingMessage:
    """A row as an IncomingMessage."""
    return IncomingMessage(
        external_id=row["external_id"],
        channel=row["channel"],
        sent_at=row["sent_at"],
        received_at=row["received_at"],
        text=row["text"],
        media_path=row["media_path"],
    )


class Tips(Table):
    """Tips, one per message."""

    async def save(self, tip: Tip) -> int:
        """Save a tip, replacing the old one, and return its id."""
        tip_id: int = await self._db.fetchval(_SAVE, tip.message.external_id, tip.odds)

        return tip_id

    async def recent(
        self, limit: int, user_id: int | None, offset: int
    ) -> list[tuple[int, IncomingMessage]]:
        """Latest tips that have bets, newest first. Only one user's, if given."""
        rows = await self._db.fetch(_RECENT, limit, user_id, offset)

        return [(row["tip_id"], _to_message(row)) for row in rows]
