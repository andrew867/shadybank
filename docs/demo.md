# Isolated ShadyBank Demo

The optional Demo profile seeds a fresh dedicated database with an ordinary virtual calling-card account, a merchant account and synthetic opening funds. The caller receives 20.00 units through a recorded opening credit. No magnetic stripe, physical smart-card credential, service key or merchant token is generated. Nothing is seeded into the standard bank by default.

Use a separately named Compose project, not an existing bank deployment:

```sh
docker compose -p shadybank-demo -f docker-compose.yml -f docker-compose.demo.yml --profile demo up -d --build
docker compose -p shadybank-demo -f docker-compose.yml -f docker-compose.demo.yml --profile demo wait demo-seed
```

Set the database password in the private environment as described in the README. The normal loopback ports apply; stop any conflicting lab project without deleting its volumes or choose distinct ports first.

The seeder writes two files in the Demo's private receipt volume:

- `private-login.json`: the virtual portal identifier and TOTP enrollment URI. POSIX mode 0600 in a 0700 directory. Read only from a trusted local console, never copy into shared logs or issue comments.
- `seed-report.json`: non-secret profile version, account and merchant IDs, opening credit transaction ID, current balances and whether the seed created new records.

To read the private receipt interactively from the owned Demo console:

```sh
docker compose -p shadybank-demo -f docker-compose.yml -f docker-compose.demo.yml --profile demo run --rm --entrypoint cat demo-seed /app/demo-receipts/private-login.json
```

Import the private enrollment URI into an authenticator and sign in at `http://127.0.0.1:8020/app/login`. Never pipe the private receipt into a shared log. Repeating the seed returns the same account and current ledger state; it does not replenish spending, replace an existing login or touch unrelated accounts. Initial seeding refuses a nonempty account database without its own seed marker.

## Recover the declared Demo login

Only when credential recovery is intended, choose a new stable nonzero request UUID and run:

```sh
docker compose -p shadybank-demo -f docker-compose.yml -f docker-compose.demo.yml --profile demo run --rm demo-seed python src/demo_seed.py --receipt-dir /app/demo-receipts --rotate-login <request-uuid>
```

This rotates TOTP for the declared Demo account and invalidates its older portal sessions. Repeating the same request UUID preserves the newly issued credential; superseded rotation IDs are rejected. Account, card and merchant identities, balances, authorization history and transactions are not rewritten. The receipt is replaced privately. For a fresh data baseline, choose a new isolated project and preserve the previous volumes. No command automatically erases a bank database.

Legacy reader input is disabled by default. The Demo may explicitly enable the existing compatibility adapter with `SHADYBANK_DEMO_ALLOW_LEGACY_TRACKS=1` for independent approved lab tests. This does not establish physical terminal or card compatibility. The scoped merchant contract is independent; use its existing explicit operator provisioner for merchant instruments.
