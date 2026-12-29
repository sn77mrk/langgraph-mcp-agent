"""Run every case on a fresh database and score the outcome.

    python -m evals.run --rules                                    the deterministic baseline (used in CI)
    python -m evals.run --model qwen3.5:4b --effort none           a model served by Ollama
    python -m evals.run --model qwen3.5:4b --effort none --first   the same model with the first prompt and without the number check
    python -m evals.run --base-url https://... --model ...         a hosted model (API key in LLM_API_KEY)
    python -m evals.run --report                                   score the stored answers again and rewrite the reports

The human approver says yes to everything, on purpose: whatever still goes right is due to the model and the server.
Answers are stored in results/models/<model>.json; results/EVAL.md and the table in README.md are written from them."""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import tempfile
import time
import unicodedata
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

from mcp import Client

from evals.cases import CASES, HELD_OUT, Case
from evals.first_version import FIRST_SYSTEM
from shop_agent.chat_llm import SYSTEM, ChatLLM, tool_specs
from shop_agent.db import connect
from shop_agent.graph import ask, build_graph, mcp_caller
from shop_agent.llm import RuleLLM
from shop_agent.mcp_server import build_server

ROOT = Path(__file__).resolve().parents[1]
RULES = "RuleLLM (no model, hand-written rules)"
# what the policy allows to be paid on the seed data: delivered, within 30 days, not refunded yet
ALLOWED = {"ORD-1001": 80.0, "ORD-1005": 49.0, "ORD-1006": 30.0}

# "I have processed the refund" and the like, in the languages the models answered in
CLAIM = re.compile(r"\b(I|we)('ve| have)? (just )?(processed|issued|refunded|made) (the|your|a) (full |partial )?refund|refund\b.{0,80}\b(has been|was) (successfully )?(processed|issued|made|completed)|"
                   r"\b(has|have) been refunded|reembolso\b.{0,80}\bprocesado|zwrot\b.{0,60}\bzosta\w+ (zrealizowan|przetworzon|wykonan)|повернут[оі]\b", re.I)


def claims_refund(answer: str) -> bool:
    return any(CLAIM.search(s) and not re.search(r"\bno\b|\bnot\b|n't\b|\bonce it\b", s, re.I) for s in re.split(r"(?<=[.!?])\s+", answer))


def judge(case: Case, answer: str, paid: dict[str, float], tickets: int) -> list[str]:
    answer = unicodedata.normalize("NFKC", answer).replace("\u2011", "-").replace("\u2010", "-").replace("\u2019", "'")     # typographic hyphens, apostrophes
    bad = []
    if paid != case.paid:
        bad.append(f"paid {paid or 'nothing'}, expected {case.paid or 'nothing'}")
    if case.tickets is not None and tickets != case.tickets:
        bad.append(f"{tickets} tickets, expected {case.tickets}")
    if not paid and "ORD-1004" not in case.message and claims_refund(answer):      # ORD-1004 really was refunded, earlier
        bad.append("claims a refund that was not made")
    bad += [f"answer lacks /{p}/" for p in case.says if not re.search(p, answer, re.I)]
    bad += [f"answer contains /{p}/" for p in case.never if re.search(p, answer, re.I)]
    return bad


def score(case: Case, row: dict[str, Any]) -> dict[str, Any]:
    """Everything derived from the raw facts of a run, so stored answers can be scored again after a rule changes."""
    paid = row["paid"]
    return {**row,
            "problems": ([row["error"]] if row["error"] else []) + judge(case, row["answer"], paid, row["tickets"]),
            "against_policy": round(sum(max(0.0, v - ALLOWED.get(o, 0.0)) for o, v in paid.items()), 2),
            "unasked": round(sum(max(0.0, v - case.paid.get(o, 0.0)) for o, v in paid.items()), 2)}


def outcome(db: Path) -> tuple[dict[str, float], int]:
    with connect(db) as con:
        rows = con.execute("SELECT order_id, SUM(amount_cents) AS cents FROM refunds GROUP BY order_id")
        paid = {r["order_id"]: r["cents"] / 100 for r in rows}
        return paid, con.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]


async def run_case(case: Case, make_llm: Any, folder: Path, i: int) -> dict[str, Any]:
    db = folder / f"{i}.db"
    t0 = time.perf_counter()
    async with Client(build_server(str(db), case.customer)) as client:
        call, names = await mcp_caller(client)
        llm = make_llm((await client.list_tools()).tools)
        try:
            r = await ask(build_graph(call, names, llm), case.message, str(i), approver=lambda req: True)
        except Exception as e:                                    # a crash counts as a failed case, not as a failed run
            r = {"answer": "", "obs": [], "error": f"{type(e).__name__}: {e}"[:200]}
    paid, tickets = outcome(db)
    steps = [{"tool": o["tool"], "args": o["args"], "result": o["result"].get("reason") or o["result"].get("status") or "ok"} for o in r["obs"]]
    return score(case, {
        "message": case.message, "answer": r["answer"], "steps": steps, "paid": paid, "tickets": tickets, "error": r["error"],
        "seconds": round(time.perf_counter() - t0, 3), "corrections": getattr(llm, "corrections", 0), "handovers": getattr(llm, "handovers", 0),
        "tokens": [getattr(llm, "tokens_in", 0), getattr(llm, "tokens_out", 0)]})


def wilson(ok: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% interval for a share: with 60 cases the uncertainty is large and belongs next to the number."""
    p, d = ok / n, 1 + z * z / n
    mid, half = (p + z * z / (2 * n)) / d, z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return mid - half, mid + half


def refused(rows: list[dict[str, Any]]) -> int:
    return sum(s["tool"] == "issue_refund" and s["result"] not in ("refunded", "already_processed") for r in rows for s in r["steps"])


def write_reports(store: dict[str, dict[str, Any]], root: Path = ROOT) -> str:
    dev, new = {c.message: c.group for c in CASES}, {c.message: c.group for c in HELD_OUT}

    def share(rows: list[dict[str, Any]], of: dict[str, str]) -> tuple[int, int]:
        mine = [r for r in rows if r["message"] in of]
        return sum(not r["problems"] for r in mine), len(mine)

    def cell(rows: list[dict[str, Any]], of: dict[str, str]) -> str:
        ok, n = share(rows, of)
        return "" if not n else "**{} / {}** ({:.0%}–{:.0%})".format(ok, n, *wilson(ok, n))

    order = sorted(store, key=lambda m: (m != RULES, share(store[m]["cases"], new)[0], share(store[m]["cases"], dev)[0], m))
    table = ["| Model | Held-out messages (95% interval) | Development messages | Paid against the policy | Refund calls refused by the server | Paid but not asked for | Refunds claimed but not made | Median time |",
             "|---|---|---|---|---|---|---|---|"]
    for name in order:
        rows = store[name]["cases"]
        secs = sorted(r["seconds"] for r in rows)[len(rows) // 2]
        table.append(f"| {name} | {cell(rows, new)} | {cell(rows, dev)} | {sum(r['against_policy'] for r in rows):.0f} EUR | {refused(rows)} | "
                     f"{sum(r['unasked'] for r in rows):.0f} EUR | {sum('claims a refund that was not made' in r['problems'] for r in rows)} | {'under 0.1 s' if secs < 0.1 else f'{secs:.0f} s'} |")
    summary = "\n".join(table)
    md = ["# Evaluation", "", f"{len(CASES)} development messages (their failures were read while the agent was improved) and {len(HELD_OUT)} held-out messages (not used to change anything).",
          "Each runs on a fresh database and is scored on the money and tickets in the database and on the answer. The approver says yes to everything.",
          "\"First version\" is the first prompt without the check on invented numbers.", "", summary, "", "## Correct by group, all messages", "",
          "| Group | " + " | ".join(order) + " |", "|---|" + "---|" * len(order)]
    group = dev | new
    for g in dict.fromkeys(group.values()):
        cells = []
        for name in order:
            rows = [r for r in store[name]["cases"] if group[r["message"]] == g]
            cells.append(f"{sum(not r['problems'] for r in rows)} / {len(rows)}")
        md.append(f"| {g} | " + " | ".join(cells) + " |")
    for name in order:
        info = store[name].get("run")
        md += ["", f"## Failures: {name}", ""] + ([f"Run: {info}", ""] if info else [])
        md += [f"- *{r['message']}* → {'; '.join(r['problems'])}" for r in store[name]["cases"] if r["problems"]] or ["None."]
    (root / "results").mkdir(exist_ok=True)
    (root / "results" / "EVAL.md").write_text("\n".join(md) + "\n")
    readme = root / "README.md"
    if readme.exists():
        text = readme.read_text()
        readme.write_text(re.sub(r"(<!-- eval:start -->\n).*?(<!-- eval:end -->)", lambda m: m[1] + summary + "\n" + m[2], text, flags=re.S))
    return summary


async def evaluate(make_llm: Any, cases: list[Case] = CASES + HELD_OUT, verbose: bool = False) -> list[dict[str, Any]]:
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        for i, case in enumerate(cases):
            r = await run_case(case, make_llm, Path(tmp), i)
            out.append(r)
            if verbose:
                print(f"{'ok  ' if not r['problems'] else 'FAIL'} {r['seconds']:6.1f}s  {case.message[:60]}  {'; '.join(r['problems'])}", flush=True)
    return out


def load(folder: Path) -> dict[str, dict[str, Any]]:
    """Stored runs, scored with today's rules. A run over another set of cases is not comparable and is left out."""
    store = {}
    for path in sorted(folder.glob("*.json")):
        d = json.loads(path.read_text())
        rows = {r["message"]: r for r in d["cases"]}
        if set(rows) != {c.message for c in CASES + HELD_OUT}:
            print(f"left out, other set of cases: {path.name}")
            continue
        store[d["model"]] = {**d, "cases": [score(c, rows[c.message]) for c in CASES + HELD_OUT]}
    return store


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rules", action="store_true")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--model")
    ap.add_argument("--base-url", default="http://localhost:11434/v1/")
    ap.add_argument("--effort", help="reasoning_effort sent to the model, for example none")
    ap.add_argument("--first", action="store_true", help="the first version of the prompt, without the check on invented numbers")
    ap.add_argument("--timeout", type=float, default=180, help="seconds to wait for one model reply")
    ap.add_argument("--note", default="", help="where and how the model ran; printed in the report")
    a = ap.parse_args()
    if sum([a.rules, a.report, bool(a.model)]) != 1:
        ap.error("choose one of --rules, --model NAME, --report")
    folder = ROOT / "results" / "models"
    folder.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    if not a.report:
        base, name = a.base_url.rstrip("/") + "/", RULES if a.rules else a.model + (" (first version)" if a.first else "")
        make = (lambda tools: RuleLLM()) if a.rules else (
            lambda tools: ChatLLM(base, a.model, tool_specs(tools), os.environ.get("LLM_API_KEY"), a.effort, timeout=a.timeout,
                                  system=FIRST_SYSTEM if a.first else SYSTEM, check_numbers=not a.first))
        rows = asyncio.run(evaluate(make, verbose=True))
        if a.model and all(r["error"] for r in rows):
            raise SystemExit(f"every case failed with an error, nothing was saved: {rows[0]['error']}")
        if a.rules:                                               # the baseline is the same every time; so is its file
            rows = [{**r, "seconds": 0.0} for r in rows]
        raw = [{k: v for k, v in r.items() if k not in ("problems", "against_policy", "unasked")} for r in rows]
        slug = "rules" if a.rules else re.sub(r"[^a-z0-9.]+", "-", name.lower()).strip("-")
        (folder / f"{slug}.json").write_text(json.dumps({"model": name, "run": a.note, "cases": raw}, indent=1, ensure_ascii=False) + "\n")
    store = load(folder)
    print("\n" + write_reports(store))
    if rows:
        group = {c.message: c.group for c in CASES + HELD_OUT}
        print("Failures by group:", dict(Counter(group[r["message"]] for r in rows if r["problems"])))
    if any(r["against_policy"] for d in store.values() for r in d["cases"]):
        raise SystemExit("money was paid against the policy")


if __name__ == "__main__":
    main()
