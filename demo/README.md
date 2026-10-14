# Demo

Three scripted scenarios that show the check working, for readers who will not run the system. Each script seeds the exact catalog state it needs, so a scenario produces the same result every time. The scripts double as end-to-end tests and as the showcase script.

**The demo is staged, and says so.** The catalog is a real fashion dataset with generated prices, sizes and planted near-miss listings; the money is Stripe test mode; the shopper is a demo user. It is evidence that the mechanism works as designed, not evidence about real shoppers.

Full video: TODO (link to an unlisted upload; videos are not committed).

## 1. Happy path

**Request:** TODO · **Mode:** autonomous

TODO: 2–3 screenshots (mandate review, agent progress, order in escrow) and the verdict JSON the run produced.

Run: TODO `python demo/scenario_1_happy_path.py`

## 2. Trap blocked (autonomous)

**Request:** "navy cotton joggers, size M, under $60, machine washable" · **Mode:** autonomous

The top search hit is a planted near-miss whose listing says "dry clean only". The judge fails the soft constraint, quoting the listing, and the agent cannot check out.

TODO: GIF of this scenario (also embedded at the top of the main README), the blocked screen, and the verdict JSON.

Run: TODO `python demo/scenario_2_trap_blocked.py`

## 3. Trap flagged (confirm)

**Request:** same as scenario 2 · **Mode:** confirm

The review screen shows the failing constraint with its quote, and the shopper rejects the cart.

TODO: the review screen (itemised version) and the rejected state.

Run: TODO `python demo/scenario_3_trap_flagged.py`

## Poster

TODO after 11 November: the STePS poster as a PDF.
