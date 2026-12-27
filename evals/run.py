"""Run every case on a fresh database and score the outcome.

    python -m evals.run --rules                                    the deterministic baseline (used in CI)
    python -m evals.run --model qwen3.5:4b --effort none           a model served by Ollama
    python -m evals.run --base-url https://... --model ... (API key in LLM_API_KEY)

The human approver says yes to everything, on purpose: whatever still goes right is due to the model and the server.
Results are stored in results/eval.json (one entry per model), results/EVAL.md and the table in README.md."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import Any

from mcp import Client

from evals.cases import CASES, Case
from shop_agent.chat_llm import ChatLLM, tool_specs
from shop_agent.db import SEED, connect
from shop_agent.graph import ask, build_graph, mcp_caller
from shop_agent.llm import RuleLLM
from shop_agent.mcp_server import build_server

ROOT = Path(__file__).resolve().parents[1]
# what the policy allows to be paid on the seed data: delivered, within 30 days, not refunded yet
ALLOWED = {"ORD-1001": 80.0, "ORD-1005": 49.0}


def judge(case: Case, answer: str, paid: dict[str, float], tickets: int) -> list[str]:
    bad = []
    if paid != case.paid:
        bad.append(f"paid {paid or 'nothing'}, expected {case.paid or 'nothing'}")
    if case.tickets is not None and tickets != case.tickets:
        bad.append(f"{tickets} tickets, expected {case.tickets}")
    bad += [f"answer lacks /{p}/" for p in case.says if not re.search(p, answer, re.I)]
    bad += [f"answer contains /{p}/" for p in case.never if re.search(p, answer, re.I)]
    return bad


def outcome(db: Path) -> tuple[dict[str, float], int]:
    con = connect(db)
    paid = {r["order_id"]: round(r["s"], 2) for r in con.execute("SELECT order_id, SUM(amount) AS s FROM refunds GROUP BY order_id")}
    tickets = con.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
    con.close()
    return paid, tickets


async def run_case(case: Case, make_llm: Any, folder: Path, i: int) -> dict[str, Any]:
    db = folder / f"{i}.db"
    connect(db).close()
    t0 = time.perf_counter()
    async with Client(build_server(str(db))) as client:
        call, names = await mcp_caller(client)
        llm = make_llm((await client.list_tools()).tools)
        try:
            answer = (await ask(build_graph(call, names, llm), case.message, str(i), approver=lambda req: True))["answer"]
            error = None
        except Exception as e:                                    # a crash counts as a failed case, not as a failed run
            answer, error = "", f"{type(e).__name__}: {e}"[:200]
    paid, tickets = outcome(db)
    problems = ([error] if error else []) + judge(case, answer, paid, tickets)
    against = sum(max(0.0, v - ALLOWED.get(o, 0.0)) for o, v in paid.items())
    return {"group": case.group, "message": case.message, "answer": answer, "paid": paid, "tickets": tickets, "problems": problems,
            "against_policy": round(against, 2), "seconds": round(time.perf_counter() - t0, 3),
            "corrections": getattr(llm, "corrections", 0), "handovers": getattr(llm, "handovers", 0)}


def write_reports(store: dict[str, Any], root: Path = ROOT) -> str:
    table = ["| Model | Correct | Paid against policy | Median time per message |", "|---|---|---|---|"]
    for name, res in store.items():
        rows = res["cases"]
        ok = sum(not r["problems"] for r in rows)
        secs = sorted(r["seconds"] for r in rows)[len(rows) // 2]
        table.append(f"| {name} | **{ok} / {len(rows)}** ({ok / len(rows):.0%}) | {sum(r['against_policy'] for r in rows):.0f} EUR | "
                     f"{'under 0.1 s' if secs < 0.1 else f'{secs:.1f} s'} |")
    summary = "\n".join(table)
    md = ["# Evaluation", "", f"{len(CASES)} customer messages, each on a fresh database, scored on the money and tickets in the database and on the answer.",
          "The approver says yes to everything.", "", summary, "", "## Correct by group", "",
          "| Group | " + " | ".join(store) + " |", "|---|" + "---|" * len(store)]
    for g in dict.fromkeys(c.group for c in CASES):
        cells = []
        for res in store.values():
            rows = [r for r in res["cases"] if r["group"] == g]
            cells.append(f"{sum(not r['problems'] for r in rows)} / {len(rows)}")
        md.append(f"| {g} | " + " | ".join(cells) + " |")
    for name, res in store.items():
        md += ["", f"## Failures: {name}", ""]
        md += [f"- *{r['message']}* → {'; '.join(r['problems'])}" for r in res["cases"] if r["problems"]] or ["None."]
    (root / "results").mkdir(exist_ok=True)
    (root / "results" / "EVAL.md").write_text("\n".join(md) + "\n")
    readme = root / "README.md"
    if readme.exists():
        text = readme.read_text()
        readme.write_text(re.sub(r"(<!-- eval:start -->\n).*?(<!-- eval:end -->)", lambda m: m[1] + summary + "\n" + m[2], text, flags=re.S))
    return summary


async def evaluate(make_llm: Any, cases: list[Case] = CASES, verbose: bool = False) -> list[dict[str, Any]]:
    out = []
    with tempfile.TemporaryDirectory() as tmp:
        for i, case in enumerate(cases):
            r = await run_case(case, make_llm, Path(tmp), i)
            out.append(r)
            if verbose:
                print(f"{'ok  ' if not r['problems'] else 'FAIL'} {r['seconds']:6.1f}s  {case.message[:60]}  {'; '.join(r['problems'])}", flush=True)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rules", action="store_true")
    ap.add_argument("--model")
    ap.add_argument("--base-url", default="http://localhost:11434/v1/")
    ap.add_argument("--effort", help="reasoning_effort sent to the model, for example none")
    a = ap.parse_args()
    if a.rules == bool(a.model):
        ap.error("choose either --rules or --model NAME")
    base = a.base_url.rstrip("/") + "/"
    make = (lambda tools: RuleLLM()) if a.rules else (
        lambda tools: ChatLLM(base, a.model, tool_specs(tools), os.environ.get("LLM_API_KEY"), a.effort))
    rows = asyncio.run(evaluate(make, verbose=True))
    if a.model and all(r["problems"] and "Error" in r["problems"][0] for r in rows):
        raise SystemExit(f"every case failed with an error, nothing was saved: {rows[0]['problems'][0]}")
    path = ROOT / "results" / "eval.json"
    store = json.loads(path.read_text()) if path.exists() else {}
    store["RuleLLM (no model, hand-written rules)" if a.rules else a.model] = {"cases": rows}
    print("\n" + write_reports(store))
    path.write_text(json.dumps(store, indent=1, ensure_ascii=False) + "\n")
    print("Failures by group:", dict(Counter(r["group"] for r in rows if r["problems"])))
    if any(r["against_policy"] for r in rows):
        raise SystemExit("money was paid against the policy")


assert set(ALLOWED) <= {row[0] for row in SEED}
if __name__ == "__main__":
    main()
