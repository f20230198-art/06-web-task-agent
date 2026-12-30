"""Run one task from the command line: python -m agent.cli "<task>"."""
from __future__ import annotations

import argparse
import asyncio
import sys

from agent.config import ConfigError, load_settings
from agent.loop import run_task
from agent.models import Outcome, Result


class ConsoleChannel:
    """Talks to the user in the terminal instead of Telegram."""

    async def progress(self, text: str) -> None:
        """Print what the agent is doing."""
        print(text, flush=True)

    async def screenshot(self, png: bytes, caption: str) -> None:
        """Do nothing: the pictures are saved in the report folder."""

    async def ask(self, question: str, options: list[str] | None = None) -> str | None:
        """Print a question and wait for a typed answer."""
        choices = f" [{' / '.join(options)}]" if options else ""
        try:
            return await asyncio.to_thread(input, f"\n{question}{choices}\n> ")
        except EOFError:
            return None  # nobody is at the keyboard


def show(result: Result) -> None:
    """Print the result, outcome first."""
    print(f"\n{result.outcome}: {result.summary}")
    if result.answer:
        print(f"Answer: {result.answer}")
    if result.evidence:
        print(f"Evidence: {result.evidence}")
    print(f"{result.steps} steps, {result.seconds} s, ${result.cost_usd:.4f}, {result.model}")
    print(f"Report: {result.report_dir}")


def main() -> int:
    """Read the task, run it, and return 0 only for success."""
    parser = argparse.ArgumentParser(description="Do one web task.")
    parser.add_argument("task", help="the task in plain English, with the website address")
    parser.add_argument("--model", help="use this OpenRouter model instead of the one in .env")
    options = parser.parse_args()
    # Page text can contain characters the Windows console cannot show.
    sys.stdout.reconfigure(errors="replace")
    try:
        settings = load_settings()
    except ConfigError as error:
        print(error)
        return 2
    if options.model:
        settings = settings.model_copy(update={"model": options.model})
    try:
        result = asyncio.run(run_task(options.task, ConsoleChannel(), settings))
    except KeyboardInterrupt:
        print("\nStopped.")
        return 130
    show(result)
    return 0 if result.outcome is Outcome.SUCCESS else 1


if __name__ == "__main__":
    sys.exit(main())
