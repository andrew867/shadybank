# ShadyBank / ShadyBucks

ShadyBank is a self-hosted, closed-loop calling-card account and transaction platform. It maintains private account balances, member authentication and merchant reservations, captures and reconciliation. It does not connect to an open payment network or claim to be a certified payment processor.

## Alpha scope

- Browser portal with authenticator-app TOTP login, account balance, pending and posted transactions, and logout.
- Scoped member PIN API for approved service integrations, including balances, history and atomic transfers.
- Independent opt-in merchant API using bank-issued opaque instruments, separate reservation, capture and terminal-report evidence, and idempotent retries.
- Explicit administrator-console provisioning and a disposable virtual-account ledger catalogue.

The [alpha specification and acceptance plan](docs/alpha-release.md) defines the freeze. Physical card encoding, reader/terminal interoperability, additional stored-value or contact applications, external SAML and NFC are not established by the bank-only alpha tests. See [card architecture](docs/card-products.md).

## Quick start

Install Docker with Compose. Copy `.env.example` to `.env`, set a strong independent `SHADYBANK_DB_PASSWORD`, then start a new local instance:

```sh
docker compose up -d --build
```

| Service | Default local address |
| --- | --- |
| Browser portal | `http://127.0.0.1:8020/app/login` |
| API | `http://127.0.0.1:8021` |
| Optional merchant API | `http://127.0.0.1:8022` with the `merchant` profile |
| PostgreSQL and Redis | Internal Compose network |

Keep this alpha bound to a controlled local network. When serving over HTTPS, configure the trusted reverse proxy and set `SHADYBANK_SECURE_COOKIES=1`. The member and merchant service keys must be distinct and stored privately. Capture and terminal-report processing are separately disabled unless explicitly enabled and qualified.

A fresh database intentionally starts without operator or member credentials. From the authorized bank console, create a zero-balance virtual portal account and its TOTP enrollment together:

```sh
docker compose exec api-endpoint python src/provision_totp.py --new-virtual-account "Demo Caller"
```

For a previously provisioned account, enroll a TOTP credential:

```sh
docker compose exec api-endpoint python src/provision_totp.py --account-id <existing-account-id>
```

Import the one-time private enrollment URI into an authenticator app. Open the portal and enter the account's card identifier plus the current authenticator code; grouped digits are accepted. Successful login shows the account and balance page. Use the logout button to revoke the session. Do not copy the enrollment URI or private identifier into tickets, screenshots or source files. An already enrolled account is not overwritten by this command.

For the independent virtual lab account catalogue and scoped merchant setup, see [merchant instruments](docs/merchant-instruments.md). Member API contracts and PIN provisioning are in [member services](docs/member-services.md).

## Optional isolated Demo

Use the explicit [Demo profile](docs/demo.md) to start a fresh bank with a funded fictional virtual account, protected interactive login receipt and sanitized seed report. Restarting the same Demo preserves identifiers, balances and transaction history. Credential recovery is a separate explicit operation; a clean baseline uses a new Compose project, never an implicit volume reset.

## Existing installations

Do not point a new PostgreSQL major-version container at an incompatible existing data volume. Back up the database and pairing configuration, confirm its current major version and rehearse a restore/upgrade on a separate project first. Fresh Compose initialization includes the complete schema. Existing installations require the reviewed migrations in `srv/data/`, including `member-services.sql`, `merchant-instruments.sql`, `merchant-capture.sql`, `merchant-terminal-reports.sql`, `lab-issuer-ledger.sql`, `card-products.sql` and `demo-seed.sql`, applied in that order where missing. The Demo migration adds metadata only; it does not create or modify accounts. Keep the current database role credentials coordinated with its `.env`. Never reset a populated volume to apply a migration.

## Development and tests

Use Python 3.12 and the pinned direct dependencies in `requirements.txt`.

```sh
python -m venv .venv
python -m pip install -r requirements.txt
python -m pip check
python -m unittest discover -s tests -v
```

The CI workflow adds disposable PostgreSQL and Redis services, runs the actual HTTP and Chromium portal flows, and checks a separate fresh Compose installation. The browser screenshot uses a fictional account and contains no login credentials. Physical-device acceptance remains a separate test.

The portal bundles the original [Shadytel header artwork](https://shady.tel/images/shadytel_logo.svg) and local brand fonts, so the standard login and account pages do not require any external asset requests.

## Distribution

The upstream repository does not currently declare a software license. This source development snapshot does not establish a new license or grant third-party redistribution rights. Confirm licensing with the rights holders before distributing standalone packages or images.
