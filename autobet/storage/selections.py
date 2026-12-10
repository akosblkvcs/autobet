"""What each tip leg matched at the bookmaker."""

from autobet.models import LegOffer, LegResolution
from autobet.storage.table import Table

_SAVE = """
    INSERT INTO selections (
        tip_leg_id, status, event_id, event_name, market_id, outcome_id,
        betting_type_id, offer_id, odds, starts_at
    )
    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
    ON CONFLICT (tip_leg_id) DO UPDATE SET
        status = EXCLUDED.status,
        event_id = EXCLUDED.event_id, event_name = EXCLUDED.event_name,
        market_id = EXCLUDED.market_id, outcome_id = EXCLUDED.outcome_id,
        betting_type_id = EXCLUDED.betting_type_id, offer_id = EXCLUDED.offer_id,
        odds = EXCLUDED.odds, starts_at = EXCLUDED.starts_at, resolved_at = now()
"""
_DELETE = "DELETE FROM selections WHERE tip_leg_id = $1"


def _offer_values(offer: LegOffer | None) -> tuple[object, ...]:
    """The offer's columns. All None when there is no offer."""
    if offer is None:
        return (None,) * 8

    return (
        offer.event_id,
        offer.event_name,
        offer.market_id,
        offer.outcome_id,
        offer.betting_type_id,
        offer.offer_id,
        offer.odds,
        offer.starts_at,
    )


class Selections(Table):
    """What each leg matched, shared by every user."""

    async def save(self, tip_leg_id: int, resolution: LegResolution) -> None:
        """Save what a leg matched, replacing the old answer."""
        await self._db.execute(
            _SAVE, tip_leg_id, resolution.status, *_offer_values(resolution.offer)
        )

    async def delete(self, tip_leg_id: int) -> None:
        """Delete what a leg matched."""
        await self._db.execute(_DELETE, tip_leg_id)
