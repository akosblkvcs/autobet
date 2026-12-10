"""Browser sign-ins, stored by token hash."""

import hashlib
import secrets
from datetime import timedelta

from autobet.models import SignedIn, User, utcnow
from autobet.storage.table import Table
from autobet.storage.users import to_user

SESSION_DAYS = 30

_OPEN = """
    INSERT INTO sessions (token_hash, user_id, csrf, expires_at)
    VALUES ($1, $2, $3, $4)
"""
_GET = """
    SELECT u.id, u.subject, u.email, u.name, u.role, s.csrf
    FROM sessions s
    JOIN users u ON u.id = s.user_id
    WHERE s.token_hash = $1
      AND s.revoked_at IS NULL
      AND s.expires_at > now()
      AND u.status = 'active'
"""
_REVOKE = """
    UPDATE sessions SET revoked_at = now()
    WHERE user_id = $1 AND revoked_at IS NULL
"""


def _hashed(token: str) -> str:
    """Store only the hash, so a leaked table gives away no logins."""
    return hashlib.sha256(token.encode()).hexdigest()


class Sessions(Table):
    """Browser sessions of signed-in users."""

    async def open(self, user: User) -> str:
        """Start a session and return the cookie value."""
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        expires_at = utcnow() + timedelta(days=SESSION_DAYS)

        await self._db.execute(_OPEN, _hashed(token), user.id, csrf, expires_at)

        return token

    async def get(self, token: str) -> SignedIn | None:
        """The user of this cookie, or None if it is unknown or expired."""
        row = await self._db.fetchrow(_GET, _hashed(token))

        return None if row is None else SignedIn(to_user(row), row["csrf"])

    async def revoke(self, user_id: int) -> None:
        """End all of a user's sessions."""
        await self._db.execute(_REVOKE, user_id)
