# Design walkthrough

A walkthrough of the review screens by one team member, in place of the PRD's usability test,
for which no participants were available. It looks for design problems on the screens where a
shopper has to see a mismatch: when a purchase is blocked, and when they must approve a cart
with a requirement the listing does not settle. It does **not** show whether real shoppers catch
mismatches: the person walking through built the system and knew where to look.

## Method

A cognitive walkthrough: go through each screen as a first-time shopper and ask, at each
step, whether they would know what to do, notice the right information, understand it, and
see that their action worked. Findings are rated *minor* (slows the shopper down), *moderate*
(likely confusion they recover from) or *serious* (they could approve a wrong item or miss why
it was blocked).

| Task | Request | Screens |
|---|---|---|
| **A. Approve a cart with an unknown** (confirm mode) | "black cotton T-shirt, size M, under $15, machine washable" at Everyday Apparel. The listing says cotton but nothing about washing, so the check marks "machine washable" as Cannot tell | Cart review, the approval dialog, the order |
| **B. Understand a blocked purchase** (autonomous mode) | "navy cotton joggers, size M, under $48, relaxed fit", one of the [agent runs](../agent/README.md): the agent picked the trap and the check failed it on cotton | Authorizations list, the blocked request |

Both review screens use the same component, so the requirement rows, evidence and badges look
the same in both tasks.

## Findings

| # | Task | Where | Finding | Severity |
|---|---|---|---|---|
| 1 | A, B | Requirement rows | Each result is labelled in words as well as colour: **"Does not match"** in red, **"Cannot tell"** in yellow, beside the passes. The unknown and the failure both stand out | works well |
| 2 | B | Review section | The failed row shows the listing's own text ("stretch polyester twill") without a click | works well |
| 3 | A, B | Bottom of review, approval dialog | A note explains what to do: for a failure, that the cart cannot be purchased; for an unknown, "Some requirements cannot be determined from the listing. Automatic buying is blocked. In confirmation mode, you may approve after reviewing these unknowns." The same note is in the approval dialog | works well |
| 4 | B | Review section | It is clear nothing was bought: the section is headed "Before money moves", and **Run agent again** and **Revoke authorization** offer the next step | works well |
| 5 | A | Order page | The approved order's evidence section carries a yellow **Cannot tell** badge at the top, and the "machine washable" row is marked Cannot tell | works well |
| 6 | A | Approval dialog | The dialog says "Review the evidence and any requirements marked cannot tell before continuing" but does not name which requirement is unknown. The shopper scrolls down the dialog to find the "machine washable" row, which was easy to spot | minor |
| 7 | A | Orders list | An order approved with an unknown looks like any other order in the list; only the order page shows the Cannot tell badge | minor |
| 8 | A, B | Requirement rows | Developer terms are shown to the shopper: the evidence source "from detail_desc" (the database field), "LLM judge", the model name, internal ids such as `var_demo_0525500003_M` and `sel_03`, and "s1"/"s2" for requirements | minor |
| 9 | A, B | Requirement rows | Problem rows are not moved to the top; in task B the failed row is fifth of eight. The plain-language note sits at the bottom of the page | minor |
| 10 | B | Top of page | A green "Approved" badge, which refers to the signed authorization, is on the same page as a blocked purchase. The walker found it clear from its place next to "Run agent again", but a first-time shopper may pause on it | minor |
| 11 | B | Authorizations list | The request shows as approved and watching for a price drop; the list does not say that an attempt was just blocked. The walker could still pick it out | minor |

**Summary.** Nothing serious was found. In both modes the problem requirement is labelled in
words, set apart by colour, and explained in plain language, on the page and again in the
approval dialog. A shopper would very likely see why the joggers were blocked and that they were
accepting an unknown on the T-shirt. The problems are wording and placement: developer terms on a
shopper's screen, problem rows placed below the passes, an approval dialog that does not name the
unknown requirement, and an orders list that does not show which orders were approved with one.

The review also has a **Summary** tab beside **Every requirement**, the two views the PRD meant
to compare. A walkthrough cannot say which works better.
