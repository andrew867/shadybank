# Closed-loop calling-card product architecture

ShadyBank owns the internal account and instrument records for its own calling-card service. A numeric identifier, a reader-compatible encoding and a globally assigned issuer identifier are different concepts. An internal identifier is not permission to use someone else's payment network or a claim of global allocation.

## Identifier and product design

The existing bank virtual-card allocator produces 16-digit numeric identifiers with a check digit. Existing identifiers and merchant-instrument UUIDs are retained; an upgrade must never silently renumber a card. The new `cards.product_type` field distinguishes unclassified legacy records, virtual instruments, magnetic instruments, disposable/stored-value instruments and contact applications. It is descriptive metadata, not automatic authorization or proof of an applicable terminal application.

The selected ShadyBank private namespace uses the branded `6969` prefix and distinguishes product families within the six-digit selector width, rather than the seventh or eighth digit.

| Product | Inclusive six-digit selector range | Bank product type |
| --- | --- | --- |
| Magnetic calling card | `696900` to `696909` | `magnetic` |
| Disposable or stored-value application | `696910` to `696919` | `stored_value` |
| Contact application | `696920` to `696929` | `contact_application` |

These are the project's selected internal product namespaces, not verified registered IINs or a guarantee of worldwide non-overlap. Existing virtual identifiers and the distinct existing lab catalogues remain unchanged. No new physical credential allocation or automatic terminal acceptance table is implied by this record. Keep identifier allocation separate from product routing, enforce uniqueness in the bank, and use the exact merchant-account-scoped opaque token for each independently provisioned instrument.

The machine-readable bank classification catalogue is `src/card_product_namespaces.py`. Its versioned, non-secret interchange manifest is [card-product-namespaces.v1.json](card-product-namespaces.v1.json). The lookup accepts exactly six ASCII digits and has no authority to allocate, authorize or settle an instrument. The namespace regression checks the manifest against the catalogue, every selector and both outer boundaries, including rejection of malformed and longer input.

### Registration and terminal selector width

The [ISO/IEC 7812 registration authority](https://www.aba.com/about-us/our-story/issuer-identification-numbers) is the American Bankers Association, with CUSIP Global Services administering registration. [ANSI's registration guidance](https://www.ansi.org/about/roles/registration-program/iin) describes eight-digit international interchange IINs and nine-digit national closed-environment IINs. The [PCI SSC explanation](https://blog.pcisecuritystandards.org/8-digit-bins-and-pci-dss-what-you-need-to-know) concerns protection and handling of these identifiers, not allocation. The official assignment register is not an unrestricted public lookup. Obtain authoritative confirmation from the applicable sponsoring authority/registration service before claiming a globally exclusive allocation. An industry classification digit or a missing entry in an informal lookup is not such confirmation.

CoinLine's existing MT22 (earlier) and MT134 (later) card acceptance editors use inclusive six-digit prefix selectors. A distinction made only in the seventh or eighth digit cannot be relied on for those terminal-side selectors. If a registered allocation shares the same leading six digits across products, use a reviewed common terminal route with independent application/instrument validation, or choose a separately verified compatible allocation; do not broaden existing acceptance merely to make a card pass. This is a documented editor/wire constraint, not yet a physical recognition result. See the [CoinLine card parameters guide](https://github.com/andrew867/CoinLine/blob/main/docs/program/mt93-mt134-operator-guide.md).

## Reader and POS contract

| Product | Bank record | Interoperability gate |
| --- | --- | --- |
| Virtual | Existing internally issued identifier and opaque instrument token | Alpha bank account and scoped API tests |
| Magnetic | Project-owned instrument with independently reviewed reader input, bound to an opaque merchant token | Encoder/readback, both supported readers, matching earlier/later terminal policy and actual local authorization |
| Stored value | Independent application and value/account association, explicit device/ledger evidence | Supported reference application, actual device recognition and reconciliation without duplicate debit |
| Contact application | Explicit application identity and independently provisioned account/instrument binding | Supported application/reader and terminal evidence, not assumed from electrical contact compatibility |

The relevant physical magnetic recording standards are [ISO/IEC 7811-2](https://www.iso.org/standard/73638.html) and [ISO/IEC 7811-6](https://www.iso.org/standard/73639.html); [ISO/IEC 7813](https://www.iso.org/standard/43317.html) defines the data structure/content used by financial Track 1 and Track 2. At the logical level, Track 1 is alphanumeric and can include identifier, name, expiry, service attributes and discretionary fields; Track 2 is numeric and carries the identifier, expiry, service attributes and discretionary fields. An encoder's physical recording, a reader's decoded data and a bank authorization are separate qualifications.

ShadyBank's legacy adapter can consume one decoded legacy track input and validate it against an existing enrolled record. It discards the parsed track fields after validation. The new scoped POS integration does not transmit raw tracks to the merchant authorization endpoint: it presents a private, bank-issued, merchant-scoped instrument token, a fixed-point amount and a stable request ID. See [merchant instruments](merchant-instruments.md). No raw track string or card credential belongs in logs, screenshots, database transaction descriptions or public fixtures.

The alpha contract does not issue new payment-network-like encoded media or publish a physical encoder payload. Complete closed-loop physical qualification separately using approved reference instruments on the owned encoder, multiple readers and an isolated terminal. Prove the exact profile, permitted selector, approved local provider mapping, genuine authorization/decline and normal accounting; a readback alone is not settlement. Keep card family metadata, actual terminal routing and the bank's independent transaction reconciliation distinct.
