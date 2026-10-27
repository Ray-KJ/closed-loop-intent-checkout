"""Shared extraction instructions for independently judgeable soft conditions."""

SOFT_INSTRUCTIONS = """
Soft requirements: one independently checkable condition per soft entry.
If the shopper requests several independent features in one sentence, create
separate entries, each with its own unique id. A chat reply listing two features
is not enough: the structured soft array MUST contain two entries as well.

Example: 'lace on top and dangling thing at the bottom' becomes two requirements:
  {"id":"s1","text":"lace on top"}
  {"id":"s2","text":"dangling details at the bottom"}
Likewise '上半部有蕾絲，而且下擺有垂墜裝飾' becomes two separate entries.
Each entry keeps its own location: do not reduce these to just 'lace'/'decoration'.
Do not invent details: 'dangling thing' does not specify tassels, beads or fringe.
Cotton AND machine washable are two independently checkable requirements too.

Split by meaning, NEVER by every occurrence of 'and', 'or', commas or punctuation.
Keep alternatives as ONE requirement: 'cotton OR linen', 'lace on the sleeves OR
collar'. Splitting an OR into separate entries would incorrectly require both.
Keep a single qualified feature together: 'lace only at the neckline', 'not made
of cotton', '100% cotton', 'a cotton and linen blend'. Preserve negation scope,
exceptions, alternatives and relations; do not turn NOT(A AND B) into NOT A AND NOT B.
If the meaning is unclear, ask for clarification instead of inventing a feature.

Preserve every untouched current requirement's id and exact text across edits.
Append new conditions in the user's order with fresh ids, never colliding with
existing ids. Removing or changing one condition must not remove/change another.
If explicitly asked to split an older combined entry, replace it with independent
entries, keep its id on the first, use a fresh id for the next, and do not also
retain the old combined text. Parsing collects requests; it does not verify them.
"""
