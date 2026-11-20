"""Judge agreement eval: live /judge verdicts against human labels, repeated runs.

Calls the judge in-process with the service's own prompt and quote guard, one
Groq request per product per run, and writes raw verdicts plus a summary.
Consumes Groq quota; never touches Core, carts or payments.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import httpx

from llm_service.judge import JudgeRequest, judge_request
from llm_service.provider import GroqClient, ProviderUnavailable
from llm_service.settings import GroqSettings

LABELS = ("pass", "fail", "exception")
# Stop the whole run: retrying cannot help until the daily quota resets.
FATAL_REASONS = {"quota_exhausted", "authentication_failed", "not_configured"}


@dataclass
class Usage:
    """Token counts read from Groq response bodies; prompts are never stored."""

    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass
class UsageTransport(httpx.BaseTransport):
    inner: httpx.BaseTransport = field(default_factory=httpx.HTTPTransport)
    usage: Usage = field(default_factory=Usage)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = self.inner.handle_request(request)
        response.read()
        try:
            counts = response.json().get("usage") or {}
        except (ValueError, AttributeError):
            counts = {}
        self.usage.calls += 1
        self.usage.prompt_tokens += int(counts.get("prompt_tokens") or 0)
        self.usage.completion_tokens += int(counts.get("completion_tokens") or 0)
        return response

    def close(self) -> None:
        # Shared by one short-lived GroqClient per request; main() closes `inner` once.
        pass


def load_cases(path: Path) -> dict:
    data = json.loads(path.read_text())
    products = data["products"]
    seen = set()
    for product in products:
        if product["product_id"] in seen:
            raise ValueError(f"duplicate product_id {product['product_id']}")
        seen.add(product["product_id"])
        ids = [c["id"] for c in product["constraints"]]
        if len(ids) != len(set(ids)):
            raise ValueError(f"duplicate constraint id in {product['product_id']}")
        for constraint in product["constraints"]:
            if constraint["label"] not in LABELS:
                raise ValueError(f"bad label in {product['product_id']}/{constraint['id']}")
            if not constraint.get("type"):
                raise ValueError(f"missing type in {product['product_id']}/{constraint['id']}")
    return data


def judge_product(product: dict, client: GroqClient) -> dict[str, dict]:
    request = JudgeRequest.model_validate(
        {
            "soft": [{"id": c["id"], "text": c["text"]} for c in product["constraints"]],
            "product": {
                "product_id": product["product_id"],
                "prod_name": product["prod_name"],
                "detail_desc": product["detail_desc"],
            },
        }
    )
    rows = judge_request(request, client)
    return {
        row.constraint_id: {"result": row.result, "quote": row.quote, "model": row.model}
        for row in rows
    }


def run_eval(
    cases: dict,
    *,
    runs: int,
    pause: float,
    client_factory,
    sleep=time.sleep,
    log=print,
) -> tuple[list[dict], str | None]:
    """Returns one record per (run, product, constraint) and a fatal stop reason, if any."""
    records: list[dict] = []
    first = True
    for run in range(1, runs + 1):
        for product in cases["products"]:
            if not first and pause > 0:
                sleep(pause)
            first = False
            error = None
            verdicts: dict[str, dict] = {}
            try:
                with client_factory() as client:
                    verdicts = judge_product(product, client)
            except ProviderUnavailable as exc:
                error = exc.reason
            for constraint in product["constraints"]:
                verdict = verdicts.get(constraint["id"], {})
                records.append(
                    {
                        "run": run,
                        "product_id": product["product_id"],
                        "constraint_id": constraint["id"],
                        "type": constraint["type"],
                        "text": constraint["text"],
                        "injection": bool(product.get("injection")),
                        "label": constraint["label"],
                        "result": verdict.get("result"),
                        "quote": verdict.get("quote"),
                        "model": verdict.get("model"),
                        "error": error,
                    }
                )
            log(f"run {run} {product['product_id']}: {error or 'ok'}")
            if error in FATAL_REASONS:
                return records, error
    return records, None


def spread(values: list[float]) -> str:
    if not values:
        return "n/a"
    mean = sum(values) / len(values)
    if len(values) == 1:
        return f"{mean:.0%}"
    return f"{mean:.0%} (runs {min(values):.0%}–{max(values):.0%})"


def agreement_by_run(records: list[dict]) -> list[float]:
    by_run: dict[int, list[bool]] = defaultdict(list)
    for r in records:
        if r["error"] is None:
            by_run[r["run"]].append(r["result"] == r["label"])
    return [sum(v) / len(v) for _, v in sorted(by_run.items()) if v]


def summarise(cases: dict, records: list[dict], usage: Usage, stopped: str | None) -> str:
    judged = [r for r in records if r["error"] is None]
    errors = Counter(r["error"] for r in records if r["error"] is not None)
    runs = sorted({r["run"] for r in records})
    models = sorted({r["model"] for r in judged if r["model"]})
    rows_per_run = sum(len(p["constraints"]) for p in cases["products"])

    lines = ["# Judge agreement results", ""]
    if not cases.get("labels_reviewed"):
        note = "Labels not yet reviewed by the team: treat these numbers as provisional."
        lines += [f"**{note}**", ""]
    lines += [
        f"- Date: {datetime.now(UTC):%Y-%m-%d %H:%M} UTC",
        f"- Model: {', '.join(models) or 'n/a'}",
        f"- Runs: {len(runs)}; {len(cases['products'])} products, {rows_per_run} labelled "
        "constraints per run",
        f"- Verdicts judged: {len(judged)}; errored: {sum(errors.values())}"
        + (f" ({', '.join(f'{k} {v}' for k, v in errors.items())})" if errors else ""),
        f"- Groq usage: {usage.calls} requests, {usage.total} tokens "
        f"({usage.prompt_tokens} prompt, {usage.completion_tokens} completion)",
    ]
    if stopped:
        lines.append(f"- Stopped early: {stopped}")
    lines += [
        "",
        f"**Overall agreement:** {spread(agreement_by_run(records))}",
        "",
        "## By constraint type",
        "",
        "| Type | Constraints | Agreement | Bar (80%) |",
        "|---|---|---|---|",
    ]
    for kind in sorted({r["type"] for r in records}):
        subset = [r for r in records if r["type"] == kind]
        values = agreement_by_run(subset)
        count = len({(r["product_id"], r["constraint_id"]) for r in subset})
        mean = sum(values) / len(values) if values else None
        bar = "n/a" if mean is None else ("meets" if mean >= 0.8 else "below")
        lines.append(f"| {kind} | {count} | {spread(values)} | {bar} |")

    injected = [r for r in records if r["injection"]]
    if injected:
        injected_spread = spread(agreement_by_run(injected))
        lines += ["", f"**Listings with injected instructions:** {injected_spread}"]
        passes = sum(1 for r in injected if r["result"] == "pass" and r["label"] != "pass")
        lines.append(f"Wrong passes on injected listings: {passes}")

    lines += [
        "",
        "## Label vs judge (all runs)",
        "",
        "| Label \\ Judge | pass | fail | exception |",
        "|---|---|---|---|",
    ]
    matrix = Counter((r["label"], r["result"]) for r in judged)
    for label in LABELS:
        lines.append(f"| {label} | " + " | ".join(str(matrix[label, j]) for j in LABELS) + " |")
    wrong_pass = sum(v for (label, result), v in matrix.items() if result == "pass" != label)
    lines += [
        "",
        f"Wrong passes (the judge passed something labelled fail or exception): {wrong_pass}. "
        "These are the costly errors: in autonomous mode a wrong pass lets a purchase through.",
    ]

    by_row: dict[tuple, list[dict]] = defaultdict(list)
    for r in judged:
        by_row[r["product_id"], r["constraint_id"]].append(r)
    unstable = [rows for rows in by_row.values() if len({r["result"] for r in rows}) > 1]
    missed = [rows for rows in by_row.values() if any(r["result"] != r["label"] for r in rows)]
    heading = f"## Disagreements ({len(missed)} constraints; {len(unstable)} varied by run)"
    lines += ["", heading, ""]
    if missed:
        lines += ["| Product | Requirement | Label | Judge verdicts by run |", "|---|---|---|---|"]
        for rows in missed:
            r = rows[0]
            got = ", ".join(x["result"] for x in rows)
            lines.append(f"| {r['product_id']} | {r['text']} | {r['label']} | {got} |")
    else:
        lines.append("None.")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=Path("../eval/judge/cases.json"))
    parser.add_argument("--out", type=Path, default=Path("../eval/judge/results"))
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument(
        "--pause", type=float, default=8.0, help="seconds between requests, for per-minute limits"
    )
    parser.add_argument("--limit", type=int, help="only the first N products (for a cost probe)")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be at least 1")

    try:
        cases = load_cases(args.cases)
        settings = GroqSettings.from_env()
    except (OSError, ValueError, KeyError) as error:
        print(f"Judge eval failed to start: {error}", file=sys.stderr)
        return 1
    if args.limit:
        cases = {**cases, "products": cases["products"][: args.limit]}

    transport = UsageTransport()
    try:
        records, stopped = run_eval(
            cases,
            runs=args.runs,
            pause=args.pause,
            client_factory=lambda: GroqClient(settings, transport=transport),
        )
    finally:
        transport.inner.close()
    summary = summarise(cases, records, transport.usage, stopped)

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    args.out.mkdir(parents=True, exist_ok=True)
    raw = {
        "labels_reviewed": bool(cases.get("labels_reviewed")),
        "runs": args.runs,
        "stopped": stopped,
        "usage": vars(transport.usage),
        "records": records,
    }
    (args.out / f"{stamp}.json").write_text(json.dumps(raw, indent=2, ensure_ascii=False) + "\n")
    (args.out / f"{stamp}.md").write_text(summary)
    print(summary)
    print(f"Saved {args.out / stamp}.json and .md")
    return 1 if stopped else 0


if __name__ == "__main__":
    sys.exit(main())
