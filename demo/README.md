# Demo walkthrough and planned integration

## Run the current local frontend

From the repository root, with Docker Desktop running:

```sh
make up
make frontend-check
```

Open `http://localhost:5173`. For only the frontend, use `make frontend`.
The UI uses browser-local synthetic fixtures, a simulated passkey and demo wallet
funds; it does not call Core/LLM, Stripe or a real payment provider.
State persists under `relay.demo.v2`, so balances and stock depend on earlier runs.

At `/login`, select **Alex · alex@example.com** and choose **Continue with this user**.
No password or account creation is needed. Switching users and choosing Alex again
returns to that local identity; legacy local identities remain in the switcher. In Settings, choose **Create passkey** if
one is not already marked ready. Each predefined local identity gets SGD 200 once.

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
Open the cart approval dialog, review its evidence and choose **Keep reviewing**
to close without approving. Revoke the authorization if rejecting the purchase;
there should be no checkout or wallet debit.
The mock also permits explicit flagged-cart approval. Only actual exception rows
lead to COMPLETED_WITH_EXCEPTIONS; whether fail-only approval is allowed still needs
the clarification recorded in
[alignment gaps](../frontend/PRD_ALIGNMENT.md).

For a refund walkthrough, create another passing purchase, mark it shipped and
choose **Delivery mismatch · Refund**. Expect FAILED, REFUNDED and restoration of
the amount to available wallet funds. Before shipment, **Revoke and refund** is a
separate path; it records REVOKED. No automatic acceptance countdown is used.

These are manual fixture demonstrations, not live-LLM evaluations or automated
end-to-end tests. Synthetic listings still lack real photos; the image renderer uses a labeled fallback. See
[API requirements](../docs/frontend-api-list.md) for the pending server work.

## Planned integrated showcase

The three scenarios below are the planned integrated showcase and end-to-end scripts.
The scripts, seeded dataset, screenshots and video are not delivered yet. Each script
will seed the exact catalog state it needs so that the scenario can be reproduced.

**The integrated demo will be staged, and say so.** The planned catalog is a real fashion dataset with generated prices, sizes and planted near-miss listings; the money will be Stripe test mode; the shopper will be a seeded demo user. The showcase is intended to demonstrate the mechanism, not real shopper behavior.

Full video: TODO (link to an unlisted upload; videos are not committed).

### 1. Happy path

**Request:** TODO · **Mode:** autonomous

TODO: 2–3 screenshots (mandate review, agent progress, order in escrow) and the verdict JSON the run produced.

Run: TODO `python demo/scenario_1_happy_path.py`

### 2. Trap blocked (autonomous)

**Request:** "navy cotton joggers, size M, under $60, machine washable" · **Mode:** autonomous

The top search hit is a planted near-miss whose listing says "dry clean only". The judge fails the soft constraint, quoting the listing, and the agent cannot check out.

TODO: GIF of this scenario (also embedded at the top of the main README), the blocked screen, and the verdict JSON.

Run: TODO `python demo/scenario_2_trap_blocked.py`

### 3. Trap flagged (confirm)

**Request:** same as scenario 2 · **Mode:** confirm

The review screen shows the failing constraint with its quote, and the shopper rejects the cart.

TODO: the review screen (itemised version) and the rejected state.

Run: TODO `python demo/scenario_3_trap_flagged.py`

## Poster

TODO after 11 November: the STePS poster as a PDF.
