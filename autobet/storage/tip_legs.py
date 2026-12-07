"""Each leg of a tip, in the tipster's own words."""

from collections.abc import Sequence

from asyncpg import Record

from autobet.models import LegOffer, LegResolution, SelectionStatus, TipLeg
from autobet.storage.table import Table

_SAVE = """
    INSERT INTO tip_legs (tip_id, position, sport, event, market, selection, odds)
    VALUES ($1, $2, $3, $4, $5, $6, $7)
    ON CONFLICT (tip_id, position) DO UPDATE SET
        sport = EXCLUDED.sport, event = EXCLUDED.event,
        market = EXCLUDED.market, selection = EXCLUDED.selection,
        odds = EXCLUDED.odds
    RETURNING id
"""
_OF_TIPS = """
    SELECT l.*, s.status, s.event_id, s.event_name, s.market_id, s.outcome_id,
           s.betting_type_id, s.offer_id, s.odds AS live_odds, s.starts_at
    FROM tip_legs l
    LEFT JOIN selections s ON s.tip_leg_id = l.id
    WHERE l.tip_id = ANY($1::bigint[])
    ORDER BY l.tip_id, l.position
"""


def _to_leg(row: Record) -> TipLeg:
    """A row as a TipLeg."""
    return TipLeg(
        event=row["event"],
        market=row["market"],
        selection=row["selection"],
        odds=None if row["odds"] is None else float(row["odds"]),
        sport=row["sport"],
    )


def _to_resolution(row: Record, leg: TipLeg) -> LegResolution | None:
    """What the leg matched, or None if it was never looked up."""
    if not row["status"]:
        return None

    status = SelectionStatus(row["status"])

    if not row["offer_id"]:
        return LegResolution(status)

    return LegResolution(
        status,
        LegOffer(
            leg=leg,
            event_id=row["event_id"],
            event_name=row["event_name"],
            market_id=row["market_id"],
            outcome_id=row["outcome_id"],
            betting_type_id=row["betting_type_id"],
            offer_id=row["offer_id"],
            odds=float(row["live_odds"]),
            starts_at=row["starts_at"],
        ),
    )


class TipLegs(Table):
    """The legs of each tip."""

    async def save(self, tip_id: int, position: int, leg: TipLeg) -> int:
        """Save a leg, replacing the old one, and return its id."""
        leg_id: int = await self._db.fetchval(
            _SAVE,
            tip_id,
            position,
            leg.sport,
            leg.event,
            leg.market,
            leg.selection,
            leg.odds,
        )

        return leg_id

    async def of_tips(
        self, tip_ids: Sequence[int]
    ) -> dict[int, list[tuple[TipLeg, LegResolution | None]]]:
        """The legs of these tips and what each matched, by tip."""
        legs: dict[int, list[tuple[TipLeg, LegResolution | None]]] = {}

        for row in await self._db.fetch(_OF_TIPS, list(tip_ids)):
            leg = _to_leg(row)
            legs.setdefault(row["tip_id"], []).append((leg, _to_resolution(row, leg)))

        return legs
