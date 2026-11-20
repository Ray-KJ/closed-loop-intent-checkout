# Design walkthrough

A walkthrough of the blocked-purchase screen by one team member, in place of the PRD's
usability test, for which no participants were available. It looks for design problems on the
screen where a shopper has to see why a purchase was stopped. It does **not** show whether real
shoppers catch mismatches: the person walking through built the system and knew where to look.

## Method

A cognitive walkthrough: go through each screen as a first-time shopper and ask, at each
step, whether they would know what to do, notice the right information, understand it, and
see that their action worked. Findings are rated *minor* (slows the shopper down), *moderate*
(likely confusion they recover from) or *serious* (they could approve a wrong item or miss why
it was blocked).

**Task:** understand a blocked purchase in autonomous mode, starting from the Authorizations list.
The request was one of the [agent runs](../agent/README.md): "navy cotton joggers, size M, under
$48, relaxed fit", where the agent picked the trap and the check failed it on cotton.

## Findings

| # | Where | Finding | Severity |
|---|---|---|---|
| 1 | Review section | The result is marked **"Does not match"** at the top of the review and on the cotton row, in words as well as red, and the row shows the listing's own text ("stretch polyester twill") without a click | works well |
| 2 | Review section | It is clear nothing was bought: the section is headed "Before money moves", a note says the cart cannot be approved or purchased, and **Run agent again** and **Revoke authorization** offer the next step | works well |
| 3 | Requirement rows | Developer terms are shown to the shopper: the evidence source "from detail_desc" (the database field), "LLM judge", the model name, internal ids such as `var_demo_0525500003_M` and `sel_03`, and "s1"/"s2" for requirements | minor |
| 4 | Requirement rows | The failed row is fifth of eight, after four passes; failures are not moved to the top. The plain-language explanation sits at the bottom of the page | minor |
| 5 | Top of page | A green "Approved" badge, which refers to the signed authorization, is on the same page as a blocked purchase. The walker found it clear from its place next to "Run agent again", but a first-time shopper may pause on it | minor |
| 6 | Authorizations list | The request shows as approved and watching for a price drop; the list does not say that an attempt was just blocked. The walker could still pick it out | minor |

**Summary.** Nothing serious was found. The failed requirement is labelled in words, the
evidence quote makes the problem plain, and the page says that no money moved. The problems are
wording and order: developer terms on a shopper's screen, and the failure and its explanation
placed below several passes. A shopper would very likely see why this purchase was blocked.

The review also has a **Summary** tab beside **Every requirement**, the two views the PRD meant
to compare. A walkthrough cannot say which works better.

**Scope.** The confirm-mode review, where a shopper approves a cart with a "Cannot tell"
requirement, uses the same requirement rows and evidence but was not walked through. Its wording
for "Cannot tell" and its approval step are not covered here.
