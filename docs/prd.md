# Closed-Loop Intent Checkout — scope + PRD

Status: v2, agreed direction (2026-09-16), updated 2026-10-04 with the payment, catalog and milestone decisions, 2026-10-12 with multi-item carts (C7, D25), and 2026-10-30 with the product framing (the Auto Buy contrast, what it is worth, production, ads, why a wallet). Still open: the decision thresholds in the experiments table. Where this file and [`decisions.md`](decisions.md) or [`contracts.md`](contracts.md) differ, those two win: this file says what and why, they say how.

---

## Scope paragraph

We build a closed-loop marketplace with its own in-app wallet, where a shopper can hand a purchase to an AI agent. The shopper describes what they want ("navy cotton joggers, size M, under $60, relaxed fit"). The system turns it into a structured mandate, and the shopper signs it with a passkey on their device. The agent then shops our catalog, built on a public product dataset. Before checkout, an intent service checks the cart against every constraint in the mandate: code handles the hard limits, and an LLM judges the soft ones, quoting the catalog text. Payment goes into platform escrow, and only the cart that passed the check can be paid for. The seller gets paid only when delivery matches the mandate, and any mismatch opens a dispute settled from the intent record. Two questions sit at the center: whether an intent check cuts wrong purchases, and whether the review screen lets shoppers catch the mismatches the check flags. We answer them with an offline eval and a small usability test, and each result is tied to a design decision set in advance. Out of scope: real money, cross-platform agents, and any neutral multi-party intent network.

---

## PRD

**Problem.** On Amazon today, a shopper who wants "a relaxed-fit cotton shirt in M, under $40, from any of three stores" can hand off the timing but not the choice. Auto Buy orders when the price drops to a target, but the target is set on one product page, and Amazon orders one unit of that listing with the default payment method and address, with no confirmation before the order [7]. The shopper still has to find the listing first. Handing over the choice as well is where the wrong-product risk comes in: an agent that meets four of five constraints still buys the wrong product. One benchmark reports 29% wrong-product purchases without intent enforcement (100 intents, two agents, the vendor's own figure) [2]. In a closed loop, the platform eats the return and loses the shopper's willingness to delegate.

**What it is worth.** Auto Buy for a description instead of a listing: the shopper names what they want and what they will pay, and the agent buys any matching product from any allowed seller when the price is right. The intent check is what makes that safe to hand over: a cart that misses the request is stopped or flagged before any money moves.

**Product thesis.** When an agent shops, value goes to whoever owns the closed loop: the consumer, the merchants, and control over when the seller is paid. Delegation breaks the link between what the consumer asked for and what gets bought. Outside a walled garden, the payments industry is building shared infrastructure to close that gap [1][3][4], but a payment network sees only the merchant and the amount: it can check *where* and *how much* before payment, and a wrong product surfaces only later, as a dispute [3]. Inside a garden, the owner holds the catalog, so it can check *what* is bought before money moves, and hold the money in escrow until delivery matches. The same closed loop is also what can make a stablecoin wallet usable at a consumer checkout, because escrow rebuilds the refund ability a final on-chain payment lacks; we test this only if the stablecoin rail is built (stretch). **Falsified if:** the intent check does not meaningfully cut wrong purchases without blocking too many right ones. **Not tested here:** whether people will delegate real spending on a platform guarantee; that needs real transactions and scale.

**In production.** The platform carries the cost of a wrong purchase, so it would offer autonomous mode only for requests whose every constraint is a kind the check has proven reliable on (the experiments below set which kinds); other requests run confirm-before-pay.

**Ads.** Advertising sells attention. When an independent agent shops for the shopper, the visit leaves the platform, and the ad slots on it go too. Here the platform runs the agent, so attention shrinks but stays on the platform: the shopper writes the request in the app, reviews the cart there in confirm mode, and could get a reminder before an autonomous order. Most ad revenue stays in place if autonomous buying is kept to buys that ads do not drive (routine, clear-intent or price-triggered), and only the platform can enforce that. Sponsored placement works as it does today, on the agent's search results instead of the shopper's: a seller can pay to rank higher, but no one can pay to pass the check. Whether rank sways an agent's pick as much as a shopper's is not tested here.

**Why a wallet.** It lets the platform decide disputes under its own rules, with the signed mandate as the shopper's authorization, and its escrow controls when the seller is paid: a delivery that does not match refunds the shopper's balance at once. The wallet is also what the stablecoin stretch builds on. For this build, it also keeps the demo independent of Stripe test mode.

**User.** A consumer on the marketplace delegating a purchase of up to three items from one seller. Secondary: the platform's dispute desk.

**Core flow.**
1. Intent capture: natural language becomes a structured mandate, which the user reviews.
2. Consent: the user signs the mandate with a passkey (WebAuthn).
3. Agent shopping: the agent searches the catalog and proposes a cart.
4. Intent check: pass, fail, or exception, reported per constraint. In autonomous mode the agent cannot check out on a fail. In confirm-before-pay mode the verdicts are shown on the review screen and the user approves the cart with the passkey.
5. Checkout into escrow from the in-app wallet. Payment goes through only if the cart matches the one that was checked (checkout hash).
6. Fulfilment: release the funds, or open a dispute with the intent record attached.

**Key specs.**

| Component | Spec |
|---|---|
| Mandate | `intent_id`, `user_id`, `raw_request`, 1 to 3 item slots, each with hard constraints (`max_price` per unit, `category`, `size`, `color`, `qty`) and soft constraints (free-text attributes), `max_total` for the whole cart, `seller_allowlist`, `expires_at`, `mode` (confirm-before-pay / autonomous), `signature` (passkey), `checkout_hash`, `status` |
| Intent lifecycle | DRAFT → REGISTERED → APPROVED (signed) → FULFILLING → COMPLETED / COMPLETED_WITH_EXCEPTIONS / FAILED / REVOKED / EXPIRED. Every transition is logged; the record can't be changed after signing (tamper-evident). **Terminal states** (COMPLETED, COMPLETED_WITH_EXCEPTIONS, FAILED, REVOKED, EXPIRED) never transition again, and no payment is accepted under a terminal mandate. |
| Intent check | Hard constraints are checked in code. Soft constraints go to an LLM judge that must quote catalog text. Output is a per-constraint verdict plus the evidence. The judge is checked against human labels. **Role by mode:** a gate in autonomous mode; a reviewing aid in confirm-before-pay mode, where the human approves. |
| Checkout binding | When a cart passes the check (autonomous) or the user approves it (confirm-before-pay), the hash of that cart (items, seller, amount) is written to `checkout_hash`. Payment is rejected if the cart being paid for hashes differently. |
| Revocation | Before payment: the mandate moves to REVOKED and no payment is accepted. In escrow, before the seller ships: the order is cancelled and escrow is refunded. After shipment: revoking stops nothing further; the order goes through the delivery check or a dispute. |
| Intent service API | Its own service boundary (register / get / transition / check), even though only our platform calls it. A mock outside reader can be added later without a rewrite. |
| Escrow | Funds held at checkout. Released when delivery is confirmed with no mismatch, or when the dispute window closes. A mismatch triggers a dispute or refund decided against the mandate. |
| Payment | Stripe test mode for wallet top-up only (the frontend has the form; Core has no top-up route yet, so demo funds come from the ledger's `seed` account); escrow, release and refund are entries in our own double-entry ledger (D11, D12). The stablecoin rail stays a stretch goal. No mainnet, no real funds. |
| Catalog | H&M Personalized Fashion Recommendations (Kaggle), 300–1,000 products in 2–3 apparel categories, plus a generated layer for price, sizes, stock, sellers and planted near-miss traps (D18). |

**Closest comparable: Ant International's Agentic Mobile Protocol (AMP).** AMP is an open-sourced protocol for agent payments across the Alipay+ wallet network, which connects partner wallets (e.g. Alipay, GCash, KakaoPay) to merchants those wallets do not own [3][5]. It is the most recent, most concrete public design for the same problem, and it shares this project's two modes. The comparison below is against the repository's code and docs at the pinned commit, except the agent-identity row, which comes from Ant International's announcement [6]:

| Area | AMP [3] | This project |
|---|---|---|
| Position | Payment network between wallets and merchants it does not own | Marketplace that owns catalog, checkout, wallet and escrow |
| Modes | `IMMEDIATE` (human present) / `AUTONOMOUS` (human not present) | Confirm-before-pay / autonomous |
| Mandate limits | Budget (total, used, remaining), expiry, merchant name list, merchant category code (MCC) list | Price, category, size, colour, quantity, free-text attributes, seller allowlist, expiry |
| Checked before payment | Immediate: cart hash and exact amount match the approved checkout. Autonomous: merchant on the allowlist, amount within remaining budget | All hard constraints in code, soft constraints by LLM judge, plus cart hash |
| Product attributes checked | No: a network sees merchant and amount, not the goods | Yes: the catalog is ours |
| Signing | Three-layer signature chain: Alipay+, then wallet provider, then the agent's own key (autonomous only) | User's device passkey on the mandate and on cart approval; the platform runs the agent, so no agent key |
| Lifecycle scope | Ends at payment (active, closed, revoked, expired) | Runs through fulfilment and delivery |
| Revocation | Stops future payments; does not reverse completed ones | Refunds from escrow until the seller ships |
| Wrong purchase | Found after payment; Alipay+ traces the signature chain to assign responsibility | Blocked before payment (autonomous) or flagged on the review screen (confirm) |
| Refunds and disputes | Left to each merchant's, acquirer's and Alipay+'s own rules; no escrow | Escrow held until delivery matches; disputes decided against the mandate |
| Agent identity | Know-Your-Agent (KYA) framework, announced with Visa and Mastercard [6] | Not needed inside one platform; out of scope |

**What the comparison shows.** An open network can verify *who* the agent is, *where* it pays and *how much*, and settle a wrong purchase afterwards by assigning blame. A closed loop can verify *what* is bought before money moves and hold the money until delivery confirms it. The two designs agree on structure (two modes, a signed mandate, a pre-payment check, a record for disputes), which suggests this project's spec follows the direction the industry is taking; the difference is the layer the check can reach.

**Metrics and experiments.** Each experiment is tied to a design decision, with the rule written before the data comes in. Thresholds are proposals for the team to confirm.

| Experiment | What | Measure | Decision it drives |
|---|---|---|---|
| Offline eval | Wrong-product rate with vs without the intent check, on a graded intent set (easy → multi-constraint), reported separately for each mode | Wrong-product %, false-block % | Keep the check as the autonomous-mode gate only if it cuts wrong purchases without false blocks above an agreed ceiling (proposal: 10%). |
| Judge agreement | LLM judge verdicts vs human labels, per soft-constraint type | Agreement % by type | Constraint types below the bar (proposal: 80%) move to a code check or always return "exception" for the user to decide. |
| Usability test | 5–8 participants, each sees both review screens (itemised constraints vs one-line summary), order alternated; carts include a seeded mismatch (e.g. wrong size) | Seeded mismatches caught, time to approve, stated reasons for trusting the purchase | If 3 or more participants approve the seeded mismatch on the summary screen, ship the itemised screen. |

Note: the usability test is small by design. It informs design decisions and supports no claims about users in general, and it will be reported that way.

**Non-goals.** A neutral or multi-party intent network · agent registry (KYA) · real money or mainnet · agents from outside platforms · wallet acceptance at outside merchants (API boundary only) · real seller onboarding · measuring willingness to delegate real spending.

**Risks.**
- The payment rail eats the schedule, especially a testnet stablecoin. Mitigation: rail behind an interface; the stablecoin rail is a stretch, not a dependency.
- The LLM judge is unreliable on soft constraints. Mitigation: the judge-agreement experiment decides which constraints it is allowed to judge.
- The usability test is too small to generalise. Mitigation: decision rules written in advance; findings reported as design input only.
- The frameworks we borrow concepts from are early drafts or vendor protocols, not settled standards [1][3][4]. We claim no compliance with any of them.
- The mandate shows the shopper's maximum price to the same platform that ranks the sellers, so the platform could favour offers priced just under the cap, sponsored ones included. Mitigation: none in this build.

**Milestones** (course dates fixed; the plan between them is a proposal).

| By | Milestone |
|---|---|
| Oct 10 | Contracts frozen, dataset imported, service skeletons running |
| Oct 24 | **Course milestone: React frontend.** Mandate capture + signing, catalog search, agent loop, rules + judge; frontend on the real API for the core flow |
| Oct 28 | **STePS registration** |
| Nov 7 | Checkout transaction, ledger + escrow, Stripe top-up (frontend only; no Core route yet), fulfilment simulator, both review screens; the four demo scenarios scripted (D40); poster done |
| Nov 11 | **STePS demo** (D19) |
| Nov 22 | **Final.** Offline eval, judge agreement and usability test run; results in `eval/` and the README |

**References.**
1. EMVCo, card-based agentic payments: https://www.emvco.com/knowledge-hub/how-emvco-is-working-to-enable-secure-interoperable-and-scalable-card-based-agentic-payments/
2. https://blog.delta.network/
3. Ant International, Agentic Mobile Protocol (AMP), Apache 2.0, commit `522da3920e050ceb35051a12c8acc4254f623dc8`: https://github.com/ant-intl/AMP
4. Google, Agent Payments Protocol (AP2): https://cloud.google.com/blog/products/ai-machine-learning/announcing-agents-to-payments-ap2-protocol
5. FinTech Global, on AMP's global rollout, 2026-09-11: https://fintech.global/2026/09/11/ant-international-scales-amp-as-agentic-payments-go-global/
6. TechNode Global, on the KYA framework with Mastercard and Visa, 2026-09-10: https://technode.global/2026/09/10/ant-international-mastercard-visa-develop-kya-framework/
7. Amazon Customer Service, About Auto Buy, read 2026-10-30: https://www.amazon.com/gp/help/customer/display.html?nodeId=TsaUdPSIWqy1tZhF09
