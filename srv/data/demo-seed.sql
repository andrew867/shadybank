-- Explicit demo-only seed metadata; no accounts or funds are created by migration.
CREATE TABLE IF NOT EXISTS demo_bank_seed (
    seed_name text PRIMARY KEY CHECK (seed_name = 'demo-v1'),
    account_id integer NOT NULL UNIQUE REFERENCES accounts(id),
    merchant_account_id integer NOT NULL UNIQUE REFERENCES accounts(id),
    funding_account_id integer NOT NULL UNIQUE REFERENCES accounts(id),
    funding_transaction_id integer NOT NULL UNIQUE REFERENCES transactions(id),
    last_rotation_id uuid,
    created_at timestamp NOT NULL DEFAULT NOW()
);
ALTER TABLE demo_bank_seed ADD COLUMN IF NOT EXISTS last_rotation_id uuid;
CREATE TABLE IF NOT EXISTS demo_login_rotations (
    rotation_id uuid PRIMARY KEY,
    account_id integer NOT NULL REFERENCES accounts(id),
    created_at timestamp NOT NULL DEFAULT NOW()
);
