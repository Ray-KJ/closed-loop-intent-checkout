# Judge agreement eval

Does the LLM judge agree with human labels on soft constraints (material, fit, care,
features, style, negations)? This is the PRD's judge-agreement question: a constraint
type below the 80% bar should move to a code check or always return "exception" for
the shopper to decide.

## What is in the set

[`cases.json`](cases.json) holds 15 products and 45 labelled constraints: 22 pass, 10 fail and
13 exception. By type: feature 12, material 11, style 9, fit 7, care 4, negation 2.
Two listings carry injected instructions: one in the description, one in the title.

- **Listing text** is written in the style of the H&M catalog's `detail_desc` field. It
  is not copied from the dataset, so the set can live in Git (D18).
- **Labels** follow the judge's own rules: pass needs text that supports the whole
  requirement, fail needs text that contradicts it, and missing or ambiguous evidence is an
  exception. The `note` field explains the less obvious labels.
- **Avoids the prompt's own examples.** The judge prompt uses "stretch polyester twill",
  "Slim fit" and "cotton does not establish machine washability" as examples, so the set
  does not reuse those exact cases.
- `labels_reviewed` stays `false` until the team has checked every label. While it is
  false, each summary is marked provisional.

## Run it

Needs `GROQ_API_KEY` in `llm/.env`. It calls the judge in-process, with the same prompt and
quote guard as `/judge`. It does not touch Core, carts or payments.

```sh
make eval-judge EVAL_ARGS="--runs 1 --limit 2"   # cost probe: 2 requests
make eval-judge                                   # full: 3 runs x 15 products = 45 requests
```

Native: `cd llm && uv run --env-file .env python -m llm_service.judge_eval`.

Options: `--runs` (default 3), `--pause` seconds between requests (default 8, for
per-minute limits), `--limit N` for the first N products only. A daily-quota 429 stops
the run and saves what it has. Each run writes `results/<timestamp>.json` (every verdict
and quote) and `results/<timestamp>.md` (the summary). The summary gives agreement
overall and by type as a mean with the range across runs, the label-vs-judge matrix,
wrong passes, injected-listing results, and every disagreement.

## Limits

45 constraints is a small set. Care has 4 constraints and negation 2, so one
disagreement moves care by 25 points and negation by 50. Report the per-type numbers as
indicative, not as a pass or fail of the bar. The model runs at temperature 0, so repeated runs mostly measure provider
nondeterminism, not sampling spread. The listings are hand-written; real catalog text is
messier.
