"""The competitions the index walk found."""

from collections.abc import Sequence

from autobet.matching import IndexedTournament
from autobet.storage.table import Table

_SAVE = """
    INSERT INTO tournaments (id, sport_id, upcoming) VALUES ($1, $2, $3)
    ON CONFLICT (id) DO UPDATE SET sport_id = EXCLUDED.sport_id,
                                   upcoming = EXCLUDED.upcoming,
                                   indexed_at = now()
"""
_DELETE = "DELETE FROM tournaments WHERE id = ANY($1::text[])"
_DELETE_ALL = "DELETE FROM tournaments"
_UPCOMING = """
    SELECT t.id, count(e.id) FILTER (WHERE e.starts_at > now()) AS upcoming
    FROM tournaments t
    LEFT JOIN events e ON e.tournament_id = t.id
    GROUP BY t.id
"""
_SPORT_IDS = """
    SELECT DISTINCT t.sport_id
    FROM tournaments t
    JOIN events e ON e.tournament_id = t.id
    WHERE e.sport = $1 AND t.sport_id <> ''
"""


class Tournaments(Table):
    """The indexed tournaments."""

    async def save(self, walked: Sequence[IndexedTournament]) -> None:
        """Save tournaments, replacing any with the same id."""
        await self._db.executemany(
            _SAVE, [(one.id, one.sport_id, one.upcoming) for one in walked]
        )

    async def delete(self, tournament_ids: Sequence[str]) -> None:
        """Delete these tournaments and their events."""
        await self._db.execute(_DELETE, list(tournament_ids))

    async def delete_all(self) -> None:
        """Delete every tournament and event."""
        await self._db.execute(_DELETE_ALL)

    async def upcoming(self) -> dict[str, int]:
        """How many not-yet-started fixtures each tournament has."""
        return {row["id"]: row["upcoming"] for row in await self._db.fetch(_UPCOMING)}

    async def sport_ids(self, sport: str) -> list[str]:
        """The feed's sport ids under which this sport's fixtures were found."""
        return [row["sport_id"] for row in await self._db.fetch(_SPORT_IDS, sport)]
