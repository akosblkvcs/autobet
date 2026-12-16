ALTER TABLE bookmaker_accounts RENAME TO accounts;
ALTER TABLE settings RENAME TO config;

ALTER TABLE bets DROP CONSTRAINT IF EXISTS bets_tip_id_user_id_key;
DROP INDEX IF EXISTS bets_unowned_tip_idx;
ALTER TABLE bets ADD CONSTRAINT bets_tip_id_user_id_key
    UNIQUE NULLS NOT DISTINCT (tip_id, user_id);

-- The widest numeric there is: a product of leg prices has no useful upper bound.
ALTER TABLE bets ALTER COLUMN odds TYPE numeric(1000, 3);
-- A zero price counts as a missing one: ln(0) is an error.
UPDATE bets b SET odds = (
    SELECT CASE WHEN count(*) = count(bl.price) THEN round(exp(sum(ln(bl.price))), 3) END
    FROM (SELECT bet_id, nullif(odds, 0) AS price FROM bet_legs) bl
    WHERE bl.bet_id = b.id
);
DROP TABLE bet_legs;

ALTER TABLE tips DROP COLUMN model, DROP COLUMN vision_ms, DROP COLUMN raw;
ALTER TABLE bets DROP COLUMN returned;
ALTER TABLE accounts DROP COLUMN status;

ALTER TABLE bets
    ADD COLUMN error text,
    ALTER COLUMN refusal_detail DROP NOT NULL,
    ALTER COLUMN refusal_detail DROP DEFAULT,
    ALTER COLUMN reference DROP NOT NULL,
    ALTER COLUMN reference DROP DEFAULT;
UPDATE bets SET error = refusal_detail, refusal_detail = NULL
WHERE state = 'error' AND refusal_code IS NULL;
UPDATE bets SET refusal_detail = NULLIF(refusal_detail, ''), reference = NULLIF(reference, '');
