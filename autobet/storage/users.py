"""Who may sign in, and with what role."""

from asyncpg import Record

from autobet.models import Person, Role, User
from autobet.storage.table import Table

DEVELOPMENT_SUBJECT = "autobet:development-admin"
_DEVELOPMENT_NAME = "Admin"
_DEVELOPMENT_EMAIL = "admin@example.com"

_SIGNED_IN = """
    INSERT INTO users (subject, email, name, role, last_login_at)
    VALUES ($1, $2, $3, $4, now())
    ON CONFLICT (subject) DO UPDATE SET email = EXCLUDED.email,
                                        name = EXCLUDED.name,
                                        role = EXCLUDED.role,
                                        last_login_at = now()
    WHERE users.status = 'active'
    RETURNING id, subject, email, name, role
"""
_DEVELOPMENT_ADMIN = """
    INSERT INTO users (subject, email, name, role, last_login_at)
    VALUES ($1, $2, $3, 'admin', now())
    ON CONFLICT (subject) DO UPDATE SET email = EXCLUDED.email,
                                        name = EXCLUDED.name,
                                        role = 'admin',
                                        status = 'active',
                                        last_login_at = now()
    RETURNING id, subject, email, name, role
"""
_ALL = """
    SELECT id, subject, email, name, role, status, last_login_at
    FROM users
    ORDER BY created_at DESC
"""
_GET = "SELECT id, subject, email, name, role FROM users WHERE id = $1"
_MATCHING = """
    SELECT id, subject, email, name, role FROM users WHERE email = $1 ORDER BY id
"""
_SET_STATUS = "UPDATE users SET status = $2 WHERE id = $1"


def to_user(row: Record) -> User:
    """A row as a User."""
    return User(
        id=row["id"],
        subject=row["subject"] or "",
        email=row["email"] or "",
        role=Role(row["role"]),
        name=row["name"],
    )


class Users(Table):
    """Users who signed in, and their roles."""

    async def signed_in(
        self, subject: str, email: str, name: str, admin: bool
    ) -> User | None:
        """The user signing in, created if new. None if disabled."""
        role = Role.ADMIN if admin else Role.USER
        row = await self._db.fetchrow(_SIGNED_IN, subject, email, name, role)

        return None if row is None else to_user(row)

    async def development_admin(self) -> User:
        """The admin used for signing in during development, created if missing."""
        row = await self._db.fetchrow(
            _DEVELOPMENT_ADMIN,
            DEVELOPMENT_SUBJECT,
            _DEVELOPMENT_EMAIL,
            _DEVELOPMENT_NAME,
        )
        assert row is not None

        return to_user(row)

    async def all(self) -> list[Person]:
        """All users, newest first."""
        return [
            Person(
                user=to_user(row),
                status=row["status"],
                last_login_at=row["last_login_at"],
            )
            for row in await self._db.fetch(_ALL)
        ]

    async def get(self, user_id: int) -> User | None:
        """A user by id, or None."""
        row = await self._db.fetchrow(_GET, user_id)

        return None if row is None else to_user(row)

    async def matching(self, email: str) -> list[User]:
        """The users with this email."""
        return [to_user(row) for row in await self._db.fetch(_MATCHING, email)]

    async def set_status(self, user_id: int, active: bool) -> None:
        """Enable or disable a user."""
        await self._db.execute(_SET_STATUS, user_id, "active" if active else "disabled")
