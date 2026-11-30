# Scoped merchant hold recovery

Authorization, capture and terminal evidence have separate lifecycles. A reservation reduces available funds without changing the posted balance. A capture posts a purchase. A terminal report preserves evidence and never releases or posts funds by itself.

The recovery extension is separately opt-in. It does not change existing instruments or replenish balances. Existing installations must apply `srv/data/merchant-hold-recovery.sql` after the merchant instrument and capture migrations. Fresh initialization includes the same tables. Apply the migration before setting `SHADYBANK_MERCHANT_HOLD_RECOVERY_ENABLED=1` on the merchant endpoint. Leave it disabled until the integration has been qualified against the exact released bank version. It is not part of the original alpha contract.

## Explicit release

Send `POST /api/merchant/release` as JSON with the existing scoped merchant key header. The request contains:

| Field | Meaning |
| --- | --- |
| `request_id` | Original approved authorization UUID |
| `release_id` | Independent canonical nonzero UUID, retained across every retry |
| `amount` | Exact original reserved amount, a positive fixed-point string with two fractional digits |
| `reason` | `failed`, `unanswered`, `zero_charge` or `operator_reconciled` |

Use release only after a confirmed failed or unanswered call, a matched zero-charge record, or explicit operator reconciliation establishes that the reservation is unused. An absent or delayed CDR alone is insufficient. The bank authenticates and records the merchant's assertion; it does not infer a failed call from missing activity. Do not send card numbers, tracks, member PINs, terminal contents or free-form descriptions to this endpoint.

HTTP200 returns `status: released`, the supplied `release_id` and `reservation_status: voided` or `expired`. The request, exact amount and reason are retained. Identical retries return the same receipt after a lost response or restart. Changing a retained release identifier or reason conflicts. Reusing one release identifier for another reservation conflicts and rolls back any attempted change. Another merchant cannot release the reservation. A capture that already posted cannot be released or implicitly refunded.

A pending reservation transitions once, restoring only its held available funds. Its posted balance and purchase history remain unchanged. A reservation previously voided or expired can receive a durable release receipt without restoring funds a second time. Capture and release serialize on the original merchant request and authorization. One final state wins a concurrent race.

## Expiry execution

When recovery is enabled, the merchant service starts a bounded expiry worker at startup. It processes only approved tokenized reservations belonging to its configured merchant. It leaves other merchants' reservations and legacy reservations outside that scope unchanged. The authorization's stored expiry controls eligibility; the existing default is24 hours. Each expired pending reservation transitions atomically to `expired` and restores held available funds once. An append-only recovery event records the transition. The worker does not create purchases or terminal reports.

`SHADYBANK_MERCHANT_HOLD_EXPIRY_INTERVAL_SECONDS` defaults to30 and accepts integer values from1 through3600. Each pass handles at most100 reservations, one transaction per reservation. Multiple workers skip locked requests and can safely share the same database. The interval is a polling setting, not a promised restoration deadline; backlog and outages can delay processing. A retained database restart catches up overdue reservations after service startup. Worker failure makes merchant health unavailable until a later pass succeeds. Missing migration or invalid configuration refuses startup.

Late terminal evidence remains evidence. After release or expiry it is retained as unresolved unless an existing matching posted capture already establishes reconciliation. A late report cannot reopen the authorization or silently debit a released amount. An integration that needs to charge after expiry requires a separate explicit authorization and policy decision, not a replay disguised as a new identity.

## Qualification boundary

The focused acceptance suite uses real PostgreSQL and HTTP endpoints, with synthetic accounts and deliberately expired fixtures. Such fixtures establish expiry behavior when the stored deadline has passed; they do not establish a24-hour wall-clock endurance run. The suite checks lost responses, duplicate requests, merchant and amount ownership, capture/release and release/expiry races, late evidence, repeat migration and actual service restart behavior. Successful native call qualification and physical acceptance remain separate evidence.
