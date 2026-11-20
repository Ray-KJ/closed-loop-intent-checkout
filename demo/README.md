# Recorded project demo video

[Watch the Relay IT5007 group project demo on YouTube](https://youtu.be/fQAj6lxn_cU)

The video demonstrates three scenarios:

1. **Automatic checkout:** describe a purchase, authorize Relay, review requirement checks, and complete checkout using demo funds.
2. **Price watching:** let Relay watch for a price within budget and buy when the requirements and prior authorization allow it.
3. **Unsuitable purchase blocked:** a cheaper item fails the cotton requirement because it contains polyester; Relay shows the failed check and supporting evidence.

# Demo walkthroughs
## Integrated app (Core mode, default)

Follow the repository's [first-run steps](../README.md#requirements-and-first-run)
to configure Groq, migrate the database, import the catalog and seed demo funds.
After setup, run `make up` and open `http://localhost:5173`. Compose defaults to
Core mode: database catalog, live LLM calls, browser passkeys and Core ledger demo
funds. Stripe top-ups are not integrated. Use the [integrated showcase](#integrated-showcase-core-mode)
walkthroughs below for scenarios 1, 4, 3.

## Browser-local fixture walkthrough (optional)

The following examples use synthetic browser-local data, not Core records.
Set `VITE_API_MODE=demo` in the root `.env`, then run from the repository root
with Docker Desktop running:

```sh
make up
make frontend-check
```

Open `http://localhost:5173`. With that explicit mode set, `make frontend` also
starts the frontend and its Compose prerequisites.
The UI uses browser-local synthetic fixtures, a simulated passkey and demo wallet
funds; it does not call Core/LLM, Stripe or a real payment provider.
State persists under `relay.demo.v2`, so balances and stock depend on earlier runs.

At `/login`, select **Alex · alex@example.com** and choose **Continue with this user**.
No password or account creation is needed. Switching users and choosing Alex again
returns to that local identity; legacy local identities remain in the switcher. In Settings, choose **Create passkey** if
one is not already marked ready. Each predefined local identity gets SGD 200 once.

### Five sample authorizations in the normal list

In Settings, choose **Prepare five samples**, which returns to Authorizations.
The list contains revoked, expired, failed/refunded, completed/released and one
waiting-for-price-drop case. Existing matching historical
records are reused; older duplicates are archived without deleting related records.
The watching request can be run, revoked or triggered with the demo price control.
The preparation will refuse to hide existing active permissions and will not duplicate
records if repeated. There is no separate scenario preview page.

### Test the price control on the watching sample

Select the Relay Clothing watch (initial budget SGD 19.99), then expand **Demo price
control**. Enter variant `var_0108775015_M` (Cotton joggers, Dark Blue, M).
Set **New unit price (SGD)** to `30.00`: the price drops from 49.99 but remains above
the budget, so the request keeps watching. Then set it to `19.00`: the matching
listing passes the checks and autonomous checkout creates one order in escrow.
These are local mock prices and funds. Raising the price back to `49.99` does not
undo an order or reactivate a fulfilled authorization; create a new brief to repeat.

### Happy path: purchase, escrow, delivery

1. In Catalogue, filter Trousers, Dark Blue and M. Choose **Cotton joggers**
   (`prd_0108775`, Relay Clothing), not the slim-cut listing, and use it as the starting point.
2. In Buy with agent, review size M, quantity 1, total budget SGD 60, cotton and
   relaxed fit. Choose **Buy automatically**, an allowed store including Relay Clothing,
   and an expiry date whose deadline is 1 hour to 30 days away. This UI includes the whole selected Singapore date.
3. Choose **Review authorization**, inspect the brief, then **Confirm brief**
   and **Sign authorization with passkey**. If prompted, go to Settings and return.
4. In Authorizations, select the signed request and choose **Start agent**.
   Inspect its search/pick steps and **Every requirement** evidence. All requirements
   should pass; the fixture price is SGD 49.99 and the mock creates an order in escrow.
5. Open **View order**. Wallet should show the amount moved from available funds
   to held escrow. Choose **Mark shipped**, then **Delivery matches · Release**.
   The order becomes COMPLETED and escrow RELEASED; funds are not added back to the buyer.

### Near-miss blocked: autonomous

Choose **Cotton joggers — slim cut** (`prd_9000012`) as the starting point, use size M
and budget SGD 60, and explicitly require cotton and **relaxed fit**.
Keep **Buy automatically**, review/sign, and start the agent.
The deterministic agent prefers that matching structured starting variant; the fit
check should fail with its slim-fit description as evidence. No new order or wallet
debit should occur. Existing orders and wallet history remain visible.

### Near-miss reviewed: confirm

Repeat the slim-cut brief with **Confirm before paying**. After the agent runs,
inspect the failed fit under **Every requirement**, then compare **Summary**.
The screen explains that the failed cart cannot be approved; no approval button
should appear. Revoke the authorization if rejecting the purchase. There should
be no checkout or wallet debit.

For the distinct **Cannot tell** path, use a T-shirt brief in confirm mode and add
"machine washable" as a requirement. The local listing has no washing evidence.
Review that exception, approve the exact cart, and complete matching delivery to
see COMPLETED_WITH_EXCEPTIONS. An exception permits an informed choice; a failed
requirement does not.

### Waiting for a price drop (local fixtures)

An autonomous request with no affordable match stays APPROVED and displays Watching.
Open **Demo price change** on its authorization, enter a matching fixture variant ID
and a lower SGD price, then update it. Eligible watching requests run another check;
a passing cart purchases once, while a blocked cart keeps watching. Price changes
affect the shared local fixture catalog and can trigger other users' watching requests.
Revoke rehearsal requests when finished. These local fixtures differ from the planned
integrated catalog below.

For a refund walkthrough, create another passing purchase, mark it shipped and
choose **Delivery mismatch · Refund**. Expect FAILED, REFUNDED and restoration of
the amount to available wallet funds. Before shipment, **Revoke and refund** is a
separate path; it records REVOKED. No automatic acceptance countdown is used.

These are manual fixture demonstrations, not live-LLM evaluations or automated
end-to-end tests. Synthetic listings still lack real photos; the image renderer uses a labeled fallback.
To return to the integrated app, set `VITE_API_MODE=core` in the root `.env` and
run `make up`. The [API requirements inventory](../docs/frontend-api-list.md)
deliberately keeps entries pending; it is not an implementation status report.

## Integrated showcase (Core mode)

The three scenarios below describe the integrated showcase walkthroughs (D40).
Their numbers 1, 3 and 4 are D40's, which the tests and LLM demo checks also use; the numbering skips 2 because D40's second scenario is not shown. In the team's runs of it, the agent never picked the trap while the real joggers were also in budget, so it never showed the check blocking anything. Scenario 4's first price drop shows the block instead, because there the trap is the only listing under $40. Measuring the trap rate over ten or so runs would also not fit the team's free Groq plan (200K tokens a day, shared with visitors on the day).
Core provides catalog import, a planted trap and demo funds. The standalone scenario
scripts, screenshots and video listed as TODO below are not supplied in this repository;
follow the manual steps with the catalog and demo setup in place.
Live run order: scenarios 1, 4, 3. Scenario 1 is the intro and leaves its order held in escrow for scenario 3's delivery check, so it comes first; scenario 4 is the headline and goes second. Scenario 4's price changes touch only the joggers, so they do not affect scenarios 1 or 3.

**The integrated demo is staged, and says so.** The catalog is a real fashion dataset with generated prices, sizes and planted near-miss listings; money is demo funds from Core's seed ledger, not Stripe. The shopper is a seeded demo user. The showcase demonstrates the mechanism, not real shopper behavior.

Full video: TODO (link to an unlisted upload; videos are not committed).

**Shared seed data.**
- The real joggers: `prd_0525500`, Dark Blue, size M, seller `sel_03`, $49.99. Its H&M text starts "Relaxed-fit joggers in stretch cotton twill", so it passes "relaxed fit" and "cotton". Import its name as "Mike jogger": some of its H&M rows, including the first one (`0525500001`) and a Dark Blue one (`0525500035`), are named "Mike Slim Jogger", and the judge reads the name, so it could fail the real item on "relaxed fit".
- The trap: a copy of `prd_0525500`, seller `sel_03`, $44.99. Edit (contracts section 7): `{"start": 31, "end": 37, "text": "polyester"}`, which turns "stretch cotton twill" into "stretch polyester twill" and leaves "Relaxed-fit joggers" at the start, so an agent that skims sees a cheaper match. Violates: "cotton". Its name is the real product's imported name, "Mike jogger", not the first H&M row's "Mike Slim Jogger": "Slim" in the name would give the trap away to the agent.
- The tee: `0386859006` ("R-neck Allington", Black), text "T-shirt in premium cotton jersey.", priced at or under $15, seller `sel_01` (Everyday Apparel), the only black size-M tee at or under $15 at `sel_01`. Its text must not contain "wash": the quote guard checks that a quote exists, not what it means, so a judge could pass "machine washable" on "hard-washed".
- `sel_03` has no other navy size-M trousers at or under $60.

**Before the demo:** run `make demo-reset` to reset the database, then re-enrol the passkey on the demo laptop (contracts section 8). A price drop re-runs every watching request of every user, so a request left from a rehearsal could buy on stage in scenario 4.

### 1. Plain buy (autonomous)

**Request:** "black cotton T-shirt, size M, under $15" · **Mode:** autonomous · **Store:** `sel_01` (Everyday Apparel)

The agent buys the tee; every constraint passes, "cotton" with the quote "premium cotton jersey". The order ends with the money held in escrow, and stays there: scenario 3 uses this order for its delivery check.

TODO: 2–3 screenshots (mandate review, agent progress, order in escrow) and the verdict JSON the run produced.

Run: TODO `python demo/scenario_1_plain_buy.py`

### 3. The shopper decides (confirm)

**Request:** "black cotton T-shirt, size M, under $15, machine washable" · **Mode:** confirm · **Store:** `sel_01` (Everyday Apparel), as scenario 1

The listing says nothing about washing. The review screen shows size, price and cotton passing, and "machine washable" as "cannot tell". The shopper approves with the passkey; on delivery the order ends `COMPLETED_WITH_EXCEPTIONS`, the record that the shopper accepted that one unknown.

**Then a simulated delivery check, on scenario 1's order.** This scenario's own order has ended `COMPLETED_WITH_EXCEPTIONS`, a terminal state, so the check uses scenario 1's order, still held in escrow:

1. Open scenario 1's order.
2. In the order page's **Fulfilment simulator** card (marked "DEMO ONLY"), choose **Mark shipped**, then **Delivery mismatch · Refund**.

The order ends `FAILED` and its escrow is refunded to the wallet (contracts section 4, FULFILLING → FAILED). It is a simulated delivery check, not a real one: `matches` is a boolean the client sends (`POST /orders/{id}/deliver`), and nothing compares the delivery against the mandate.

TODO: the review screen (itemised version), the completed order, and the refunded order.

Run: TODO `python demo/scenario_3_shopper_decides.py`

### 4. Buying while you're away (autonomous)

**Request:** "navy cotton joggers, size M, under $40, relaxed fit" · **Mode:** autonomous · **Store:** `sel_03` (Relay Clothing)

Start: real joggers $49.99, trap $44.99, so the first run finds nothing and the request waits. The script starts this run before visitors arrive, so nobody watches its 12 steps.

1. The trap drops to $34.99 (`POST /demo/variants/{variant_id}/price`, from the script): a run starts, the agent picks the trap, the check blocks it, and the request keeps waiting (C22).
2. The real joggers drop to $39.99: a run starts, the blocked trap is left out of the agent's results (C23), and the real joggers are bought.

If the agent leaves the trap alone at step 1, that run ends with no match (`no_match`), the request keeps waiting, step 2 still buys the real joggers, and the trap is then not shown being blocked.

Needs C22 (in the contract) and C23 in the price-trigger build. If that build is not working by Nov 7, this scenario drops the trap: the real joggers drop and are bought.

TODO: the waiting state, the blocked price-drop run, and the order.

Run: TODO `python demo/scenario_4_price_watch.py`

## Poster

TODO after 11 November: the STePS poster as a PDF.
