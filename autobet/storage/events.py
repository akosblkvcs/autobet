"""The fixtures the index walk found."""

from collections.abc import Sequence

from asyncpg import Record

from autobet.matching import IndexedEvent, fold
from autobet.storage.table import Table

_SAVE = """
    INSERT INTO events (
        id, tournament_id, name, sport, home_id, away_id, home, away, starts_at,
        markets
    )
    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
    ON CONFLICT (id) DO UPDATE SET
        tournament_id = EXCLUDED.tournament_id,
        name = EXCLUDED.name, sport = EXCLUDED.sport,
        home_id = EXCLUDED.home_id, away_id = EXCLUDED.away_id,
        home = EXCLUDED.home, away = EXCLUDED.away,
        starts_at = EXCLUDED.starts_at, markets = EXCLUDED.markets,
        indexed_at = now()
"""
_ALL = "SELECT * FROM events"
_SUMMARY = """
    SELECT count(*)                                  AS events,
           count(DISTINCT sport)                     AS sports,
           count(DISTINCT tournament_id)             AS tournaments,
           count(*) FILTER (WHERE starts_at > now()) AS upcoming,
           count(*) FILTER (WHERE markets > 0)       AS priced,
           (SELECT coalesce(sum(upcoming), 0)
              FROM tournaments)                     AS declared,
           coalesce(sum(markets), 0)                 AS markets,
           min(indexed_at)                           AS built
    FROM events
"""


def _to_event(row: Record) -> IndexedEvent:
    """A row as an IndexedEvent."""
    return IndexedEvent(
        id=row["id"],
        tournament_id=row["tournament_id"],
        name=row["name"],
        sport=row["sport"],
        home_id=row["home_id"],
        away_id=row["away_id"],
        home=tuple(row["home"]),
        away=tuple(row["away"]),
        starts_at=row["starts_at"],
        markets=row["markets"],
    )


def _values(event: IndexedEvent) -> tuple[object, ...]:
    """An IndexedEvent as the insert's parameters."""
    return (
        event.id,
        event.tournament_id,
        event.name,
        event.sport,
        event.home_id,
        event.away_id,
        list(event.home),
        list(event.away),
        event.starts_at,
        event.markets,
    )


class Events(Table):
    """The indexed fixtures."""

    async def save(self, events: Sequence[IndexedEvent]) -> None:
        """Save fixtures, replacing any with the same id."""
        await self._db.executemany(_SAVE, [_values(event) for event in events])

    async def all(self) -> list[IndexedEvent]:
        """Every fixture."""
        return [_to_event(row) for row in await self._db.fetch(_ALL)]

    async def search(self, query: str, limit: int = 60) -> list[IndexedEvent]:
        """Fixtures whose name contains every word, soonest first."""
        wanted = fold(query).split()
        found = [
            event
            for event in await self.all()
            if all(word in fold(event.name) for word in wanted)
        ]

        return sorted(found, key=lambda one: (one.starts_at is None, one.starts_at))[
            :limit
        ]

    async def summary(self) -> Record:
        """Counts about the index, for the dashboard."""
        row = await self._db.fetchrow(_SUMMARY)
        assert row is not None

        return row
