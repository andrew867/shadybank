# ShadyBank v0.1.0-alpha.1 release specification and test plan

The proposed first ShadyBank alpha freezes the bank-side, closed-loop account and merchant contract independently of CoinLine. CoinLine may continue changing to integrate the frozen contract. No claim of physical card or open payment-network qualification is made.

## Acceptance requirements

| ID | Release gate | Test/evidence |
| --- | --- | --- |
| SB-01 | Python 3.12 supported runtime, compatible dependencies, real API/frontend/merchant startup | `pip check`, full suite, independent fresh Compose smoke |
| SB-02 | Explicit new zero-balance virtual account and existing-account TOTP enrollment, actual portal login with grouped digits, invalid-code denial and no repeated accepted OTP | Real PostgreSQL and Redis HTTP portal test using the same administrator provisioning path; enrollment refuses overwrite |
| SB-03 | Browser session rotation, CSRF one-use handling, authenticated account view, API restart retains valid sessions and OTP replay state, logout revokes token and expired access returns 401 | HTTP and Chromium test, restart of the actual API with the original PostgreSQL/Redis state, exact observable account page and login redirect |
| SB-04 | Member PIN service remains scoped and independent of portal/merchant authentication | Existing member tests, real PostgreSQL concurrency and actual ADSI client contract |
| SB-05 | Merchant authorization reserves without posting. Capture and report are separately opt-in and idempotent; no duplicate payment under retry | Existing real PostgreSQL merchant tests and native browser portal showing one posted synthetic receipt and correct reduced balance |
| SB-06 | Additive product metadata migration preserves old identifiers and opaque mappings and rejects unsupported product values | Real PostgreSQL migration replay test; no automatic classification of legacy data |
| SB-07 | Operator quickstart, release scope and card/terminal compatibility requirements documented; no live credentials or external calls in CI | Documentation review; explicit unqualified physical and optional service gates |
| SB-08 | Explicit isolated Demo can seed an empty database, repeat without changing the ledger, and recover the declared login without resetting account/card/funding records | Real PostgreSQL/Redis portal tests, replayed rotation IDs, old login/session denial, new login, protected receipt and independent Demo Compose smoke |

## Test environment

CI provides independent PostgreSQL and Redis services. Set `SHADYBANK_TEST_DSN` and `SHADYBANK_TEST_REDIS_URL` to disposable endpoints to repeat the suite. `SHADYBANK_TEST_BROWSER=1` enables Chromium, with its browser dependency installed; `SHADYBANK_TEST_SCREENSHOT` optionally names an output PNG after successful login. The screenshot contains only the fictional account's balance and transaction display. Do not capture or persist the enrollment URI, authenticator code or session cookie. Tests create their own disposable schema and never modify a shared deployment.

The Chromium workflow posts a synthetic 2.50 purchase from a 20.00 balance through the scoped merchant contract, repeats the capture and report, confirms exactly one posted transaction and a 17.50 balance, then signs in through the actual web portal, displays the account/posted transaction and logs out. This is bank-side HTTP/browser evidence, not a native phone CDR or physical card test.

## Freeze decision

Publish only after SB-01 through SB-08 pass on the same candidate. Use a versioned source prerelease, preserve API and migration contracts and accept integration bug fixes through focused PRs. Standalone redistribution remains blocked by the absence of a declared upstream license; the release does not grant new rights. Do not add new application families or unverified physical encoding as part of the bank contract freeze. The independent remaining gates are documented in [card products](card-products.md): authorized physical reference instruments, encoder/readback and multiple reader checks, selected MT22/MT134 recognition, actual phone authorization, charged CDR and bank capture/reconciliation. External SAML and NFC workflows are also outside this alpha's tested scope.
