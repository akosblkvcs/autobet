"""Users' bookmaker logins, with the password encrypted."""

from autobet import crypto
from autobet.models import Account
from autobet.storage.table import Database, Table

_SAVE = """
    INSERT INTO accounts (user_id, bookmaker_id, username, secret)
    VALUES ($1, (SELECT id FROM bookmakers WHERE slug = $2), $3, $4)
    ON CONFLICT (user_id, bookmaker_id)
    DO UPDATE SET username = EXCLUDED.username, secret = EXCLUDED.secret
"""
_DELETE = """
    DELETE FROM accounts
    WHERE user_id = $1
      AND bookmaker_id = (SELECT id FROM bookmakers WHERE slug = $2)
"""
_ALL = """
    SELECT a.id, a.user_id, a.username
    FROM accounts a
    JOIN bookmakers b ON b.id = a.bookmaker_id
    JOIN users u ON u.id = a.user_id
    WHERE b.slug = $1 AND u.status = 'active'
    ORDER BY a.created_at
"""
_CREDENTIALS = "SELECT username, secret FROM accounts WHERE id = $1"


class Accounts(Table):
    """Bookmaker logins that bets are placed with."""

    def __init__(self, db: Database, key: str) -> None:
        """Also keep the key that encrypts passwords."""
        super().__init__(db)
        self._key = key

    async def save(self, user_id: int, slug: str, username: str, password: str) -> None:
        """Save a user's login, replacing the old one."""
        secret = crypto.seal(password, self._key)
        await self._db.execute(_SAVE, user_id, slug, username, secret)

    async def delete(self, user_id: int, slug: str) -> None:
        """Delete a user's login."""
        await self._db.execute(_DELETE, user_id, slug)

    async def get(self, user_id: int, slug: str) -> Account | None:
        """A user's account, or None."""
        return next((one for one in await self.all(slug) if one.user_id == user_id), None)

    async def all(self, slug: str) -> list[Account]:
        """Active users' accounts at a bookmaker, oldest first."""
        return [Account(**row) for row in await self._db.fetch(_ALL, slug)]

    async def credentials(self, account_id: int) -> tuple[str, str]:
        """The username and the decrypted password."""
        row = await self._db.fetchrow(_CREDENTIALS, account_id)

        if row is None:
            raise ValueError(f"no bookmaker account {account_id}")

        return row["username"], crypto.unseal(row["secret"], self._key)
