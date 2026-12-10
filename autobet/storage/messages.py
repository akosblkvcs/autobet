"""Every message from a watched chat, tip or not."""

from autobet.models import IncomingMessage
from autobet.storage.table import Table

_ADD = """
    INSERT INTO messages (channel_id, external_id, sent_at, received_at, text, media_path)
    VALUES ($1, $2, $3, $4, $5, $6)
    ON CONFLICT DO NOTHING
    RETURNING id
"""
_DELETE_REFUSED = """
    DELETE FROM messages
    WHERE id = (SELECT message_id FROM tips WHERE id = $1)
      AND NOT EXISTS (SELECT 1 FROM bets WHERE tip_id = $1 AND state <> 'refused')
"""


class Messages(Table):
    """Received messages, each saved once."""

    async def add(self, channel_id: int, message: IncomingMessage) -> bool:
        """Save a message. False if it is already saved."""
        row = await self._db.fetchrow(
            _ADD,
            channel_id,
            message.external_id,
            message.sent_at,
            message.received_at,
            message.text,
            message.media_path,
        )

        return row is not None

    async def delete_refused(self, tip_id: int) -> None:
        """Delete a tip and its message, if all its bets were refused."""
        await self._db.execute(_DELETE_REFUSED, tip_id)
