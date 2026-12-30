"""Run real tasks on real sites and check the answers. Needs the key, so pytest does not run it.

Usage: python -X utf8 -m tests.live_tasks <tasks.json> <results.json> [--model NAME] [--only a,b]
Each task has: name, task, outcome, answer (patterns that a correct answer must match), runs.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
from pathlib import Path

from agent.config import load_settings
from agent.loop import run_task

AT_ONCE = 3  # browsers open at the same time


class NobodyThere:
    """A user who never helps, so the agent has to be honest on its own."""

    def __init__(self) -> None:
        self.questions: list[str] = []

    async def progress(self, text: str) -> None:
        """Ignore progress."""

    async def screenshot(self, png: bytes, caption: str) -> None:
        """Ignore pictures; the report keeps them."""

    async def ask(self, question: str, options: list[str] | None = None) -> str | None:
        """Note the question and give no answer."""
        self.questions.append(question)
        return None


def grade(case: dict, outcome: str, answer: str) -> str:
    """Compare a result with the correct one, which the agent never sees."""
    right_answer = all(re.search(pattern, answer, re.IGNORECASE) for pattern in case["answer"])
    if outcome == "SUCCESS" and (case["outcome"] != "SUCCESS" or not right_answer):
        return "FALSE SUCCESS"
    return "correct" if outcome == case["outcome"] and right_answer else "wrong"


async def run_case(case: dict, run: int, settings, gate: asyncio.Semaphore) -> dict:
    """Run one task once and return one row of the results."""
    async with gate:
        user = NobodyThere()
        result = await run_task(case["task"], user, settings)
    row = {
        "name": case["name"], "run": run, "grade": grade(case, result.outcome, result.answer or ""),
        **result.model_dump(mode="json"), "questions": user.questions,
    }
    print(f"{row['grade']:13} {row['name']:22} {row['outcome']:10} {row['steps']:2} steps "
          f"{row['seconds']:5.1f} s ${row['cost_usd']:.4f}  {(row['answer'] or row['summary'])[:230]!r}", flush=True)
    return row


async def main() -> None:
    """Read the tasks, run them a few at a time, and save every row."""
    parser = argparse.ArgumentParser()
    parser.add_argument("tasks", type=Path)
    parser.add_argument("results", type=Path)
    parser.add_argument("--model")
    parser.add_argument("--only", help="comma-separated task names")
    options = parser.parse_args()
    settings = load_settings()
    if options.model:
        settings = settings.model_copy(update={"model": options.model})
    cases = json.loads(options.tasks.read_text(encoding="utf-8"))
    if options.only:
        cases = [case for case in cases if case["name"] in options.only.split(",")]
    gate = asyncio.Semaphore(AT_ONCE)
    rows = await asyncio.gather(*(
        run_case(case, run, settings, gate) for case in cases for run in range(1, case.get("runs", 1) + 1)
    ))
    options.results.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    # One summary line per model.
    print(f"\n{settings.model}: {sum(r['grade'] == 'correct' for r in rows)} of {len(rows)} correct, "
          f"{sum(r['grade'] == 'FALSE SUCCESS' for r in rows)} false successes, "
          f"${sum(r['cost_usd'] for r in rows):.4f}")


if __name__ == "__main__":
    asyncio.run(main())
