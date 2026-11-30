-- Additive receipts; existing authorizations and account balances are preserved.
BEGIN;
CREATE TABLE IF NOT EXISTS merchant_release_requests (
    merchant_account integer NOT NULL,
    request_id uuid NOT NULL,
    release_id uuid NOT NULL,
    amount numeric(8,2) NOT NULL CHECK (amount > 0),
    reason text NOT NULL CHECK (reason IN ('failed','unanswered','zero_charge','operator_reconciled')),
    outcome text NOT NULL CHECK (outcome IN ('voided','expired')),
    created_at timestamp NOT NULL DEFAULT NOW(),
    PRIMARY KEY (merchant_account, request_id),
    UNIQUE (merchant_account, release_id),
    CHECK (request_id <> release_id),
    FOREIGN KEY (merchant_account, request_id) REFERENCES merchant_authorization_requests(merchant_account, request_id)
);
CREATE TABLE IF NOT EXISTS merchant_hold_recovery_events (
    authorization_id integer PRIMARY KEY REFERENCES authorizations(id),
    outcome text NOT NULL CHECK (outcome IN ('voided','expired')),
    amount numeric(8,2) NOT NULL CHECK (amount > 0),
    source text NOT NULL CHECK (source IN ('merchant_release','expiry')),
    created_at timestamp NOT NULL DEFAULT NOW()
);
COMMIT;
