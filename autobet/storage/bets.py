"""Each user's bet on a tip, and the dashboard's counts."""

from collections.abc import Sequence
from datetime import datetime
from typing import TypedDict

from asyncpg import Record

from autobet.models import (
    BetLeg,
    BetResult,
    BetState,
    LegOffer,
    Refusal,
    RefusalCode,
    Verdict,
    display,
)
from autobet.storage.table import Table

_SAVE = """
    INSERT INTO bets (
        tip_id, user_id, state, refusal_code, refusal_detail, error,
        stake, odds, reference, placed_at, settlement
    )
    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
    ON CONFLICT (tip_id, user_id) DO UPDATE SET
        state = EXCLUDED.state,
        refusal_code = EXCLUDED.refusal_code,
        refusal_detail = EXCLUDED.refusal_detail,
        error = EXCLUDED.error,
        stake = EXCLUDED.stake,
        odds = EXCLUDED.odds,
        reference = EXCLUDED.reference,
        placed_at = EXCLUDED.placed_at,
        settlement = EXCLUDED.settlement
"""
_OF_TIPS = """
    SELECT b.tip_id, b.state, b.refusal_code, b.refusal_detail, b.error, b.stake,
           b.settlement, b.reference,
           coalesce(u.name, '') AS name, coalesce(u.email, '') AS email,
           coalesce(u.subject, '') AS subject
    FROM bets b
    LEFT JOIN users u ON u.id = b.user_id
    WHERE b.tip_id = ANY($1::bigint[])
      AND ($2::bigint IS NULL OR b.user_id = $2)
    ORDER BY b.tip_id, b.id
"""
_STANDING = """
    SELECT s.starts_at, s.event_name, l.market, l.selection, s.odds, b.state,
           b.settlement
    FROM bets b
    JOIN tip_legs l ON l.tip_id = b.tip_id
    JOIN selections s ON s.tip_leg_id = l.id
    WHERE b.user_id = $1
      AND b.state IN ('placed', 'paper')
      AND s.starts_at >= $2
    ORDER BY s.starts_at, l.position
"""
_HOLDING = """
    SELECT DISTINCT ON (b.user_id) b.user_id, b.state, c.title
    FROM bets b
    JOIN tip_legs l ON l.tip_id = b.tip_id
    JOIN selections s ON s.tip_leg_id = l.id
    JOIN tips t ON t.id = b.tip_id
    JOIN messages m ON m.id = t.message_id
    JOIN channels c ON c.id = m.channel_id
    WHERE b.user_id IS NOT NULL
      AND b.state IN ('placed', 'paper', 'error')
      AND (s.event_id, s.market_id) IN (
          SELECT * FROM unnest($1::text[], $2::text[])
      )
    ORDER BY b.user_id, b.id
"""
_SETTLE = """
    UPDATE bets SET settlement = $2, settled_at = now()
    WHERE tip_id = $1 AND state = 'placed'
"""
_TOTALS = """
    SELECT count(*)                                  AS tips,
           count(*) FILTER (WHERE state = 'placed')  AS placed,
           count(*) FILTER (WHERE state = 'paper')   AS paper,
           count(*) FILTER (WHERE state = 'refused') AS refused,
           count(*) FILTER (WHERE state = 'error')   AS failed,
           count(*) FILTER (WHERE state = 'placed' AND settlement = 'won')  AS won,
           count(*) FILTER (WHERE state = 'placed' AND settlement = 'lost') AS lost,
           count(*) FILTER (WHERE state = 'placed' AND settlement = 'void') AS void
    FROM bets
    WHERE user_id = $1
"""
_LATENCY = """
    WITH samples AS (
        SELECT s.stage, (EXTRACT(EPOCH FROM s.gap) * 1000)::bigint AS ms
        FROM bets b
        JOIN tips t ON t.id = b.tip_id
        JOIN messages m ON m.id = t.message_id
        CROSS JOIN LATERAL (VALUES
            ('transport', m.received_at - m.sent_at),
            ('to bet', b.placed_at - m.received_at),
            ('total', b.placed_at - m.sent_at)
        ) AS s (stage, gap)
    ),
    stages (stage, sort) AS (VALUES ('transport', 1), ('to bet', 2), ('total', 3))
    SELECT g.stage,
           count(s.ms)                                         AS samples,
           percentile_disc(0.50) WITHIN GROUP (ORDER BY s.ms)  AS p50,
           percentile_disc(0.90) WITHIN GROUP (ORDER BY s.ms)  AS p90,
           percentile_disc(0.95) WITHIN GROUP (ORDER BY s.ms)  AS p95,
           percentile_disc(0.99) WITHIN GROUP (ORDER BY s.ms)  AS p99,
           round(avg(s.ms))::bigint                            AS mean,
           max(s.ms)                                           AS slowest
    FROM stages g
    LEFT JOIN samples s ON s.stage = g.stage
    GROUP BY g.stage, g.sort
    ORDER BY g.sort
"""


class Latency(TypedDict):
    """One row of the latency table, in milliseconds. None before any bet."""

    stage: str
    samples: int
    p50: int | None
    p90: int | None
    p95: int | None
    p99: int | None
    mean: int | None
    slowest: int | None


def _to_latency(row: Record) -> Latency:
    """A row as a Latency."""
    return Latency(
        stage=row["stage"],
        samples=row["samples"],
        p50=row["p50"],
        p90=row["p90"],
        p95=row["p95"],
        p99=row["p99"],
        mean=row["mean"],
        slowest=row["slowest"],
    )


def _to_verdict(row: Record) -> Verdict:
    """A bet row as a Verdict."""
    return Verdict(
        who=display(row["name"], row["email"], row["subject"]),
        refusal=(
            None
            if row["refusal_code"] is None
            else Refusal(RefusalCode(row["refusal_code"]), row["refusal_detail"])
        ),
        error=row["error"],
        reference=row["reference"],
        state=BetState(row["state"]),
        stake=row["stake"],
        settlement=row["settlement"],
    )


def _to_bet_leg(row: Record) -> BetLeg:
    """A row as a BetLeg."""
    return BetLeg(
        starts_at=row["starts_at"],
        event=row["event_name"],
        market=row["market"],
        selection=row["selection"],
        odds=None if row["odds"] is None else float(row["odds"]),
        state=BetState(row["state"]),
        settlement=row["settlement"],
    )


class Bets(Table):
    """One bet per user per tip: what was staked, or why not."""

    async def save(self, tip_id: int, result: BetResult) -> None:
        """Save a user's bet, replacing the old one."""
        refusal = result.refusal

        await self._db.execute(
            _SAVE,
            tip_id,
            result.user_id,
            result.state,
            None if refusal is None else refusal.code,
            None if refusal is None else refusal.detail,
            result.error,
            result.stake,
            result.odds,
            result.reference,
            result.placed_at,
            "pending" if result.state is BetState.PLACED else None,
        )

    async def of_tips(
        self, tip_ids: Sequence[int], user_id: int | None
    ) -> dict[int, list[Verdict]]:
        """The bets on these tips, by tip. Only one user's, if given."""
        verdicts: dict[int, list[Verdict]] = {}

        for row in await self._db.fetch(_OF_TIPS, list(tip_ids), user_id):
            verdicts.setdefault(row["tip_id"], []).append(_to_verdict(row))

        return verdicts

    async def standing(self, user_id: int, since: datetime) -> list[BetLeg]:
        """The legs of a user's placed and paper bets, soonest first."""
        return [
            _to_bet_leg(row) for row in await self._db.fetch(_STANDING, user_id, since)
        ]

    async def holding(self, offers: Sequence[LegOffer]) -> dict[int, str]:
        """Users who already bet on any of these markets, and from which channel."""
        rows = await self._db.fetch(
            _HOLDING,
            [offer.event_id for offer in offers],
            [offer.market_id for offer in offers],
        )

        return {row["user_id"]: f"{row['state']} from {row['title']}" for row in rows}

    async def settle(self, tip_id: int, result: str) -> None:
        """Mark every placed bet on a tip as won, lost or void."""
        await self._db.execute(_SETTLE, tip_id, result)

    async def totals(self, user_id: int) -> dict[str, int]:
        """A user's bets, counted by outcome."""
        row = await self._db.fetchrow(_TOTALS, user_id)
        assert row is not None

        return dict(row)

    async def latency(self) -> list[Latency]:
        """Milliseconds per pipeline stage, over all bets."""
        return [_to_latency(row) for row in await self._db.fetch(_LATENCY)]
