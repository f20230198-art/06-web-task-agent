"""Text outline against screenshot: the same model, the same pages, the same questions.

Usage: python -X utf8 -m tests.text_vs_vision [--runs 2]   (uses the key and costs money)
A click is right if it lands on the right element. A reading is right if it matches the known answer.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import re
import time

from pydantic import BaseModel

from agent.browser import Browser
from agent.config import load_settings
from agent.llm import LLM
from agent.loop import make_action
from agent.safety import SecretVault, SitePolicy

# Address, question, and the right answer: a CSS selector for a click, a pattern for a reading.
BOOKS, WEB = "https://books.toscrape.com/", "https://the-internet.herokuapp.com/"
CASES = [
    ("https://www.saucedemo.com/", "Click the button that logs in", "css:#login-button"),
    (WEB, "Click the link to the Dropdown example", "css:a[href='/dropdown']"),
    (BOOKS, "Click the Mystery category", "css:a[href*='mystery_3']"),
    ("https://www.selenium.dev/selenium/web/web-form.html", "Click the button that sends the form", "css:button[type=submit]"),
    (WEB + "login", "Click the box where the password goes", "css:#password"),
    (BOOKS + "catalogue/category/books/travel_2/index.html", "What is the lowest book price?", r"23\.21"),
    ("https://webscraper.io/test-sites/e-commerce/allinone/computers/tablets", "What is the lowest tablet price?", r"69\.99"),
    ("https://quotes.toscrape.com/", "Who wrote the last quote on the page?", "Steve Martin"),
]


class Reply(BaseModel):
    """What the model answers in both setups."""

    ref: str | None
    x: int | None
    y: int | None
    answer: str | None


async def one(case: tuple, vision: bool, settings) -> tuple[str, bool, float, float]:
    """Ask one question about one page and check the reply."""
    url, question, right = case
    llm = LLM(settings)
    async with Browser(SecretVault(""), SitePolicy(url), compact_outline=True) as browser:
        await browser.act(make_action("goto", "open", url=url))
        view = await browser.perceive()
        clicking = right.startswith("css:")
        # The picture shows the whole page for a reading, so nothing is hidden from it.
        if vision:
            png = base64.b64encode(await browser.page.screenshot(full_page=not clicking)).decode()
            ask = "Give x and y in pixels of the picture for a click." if clicking else "Give answer."
            content = [{"type": "text", "text": f"{question}. {ask} Use null for the rest."},
                       {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{png}"}}]
        else:
            ask = "Give the ref for a click." if clicking else "Give answer."
            content = f"{question}. {ask} Use null for the rest.\n\nPAGE:\n{view.outline}"
        # Only the model call is timed.
        started = time.monotonic()
        reply = await llm.ask([{"role": "user", "content": content}], Reply)
        seconds = time.monotonic() - started
        # Check the click on the live page, or the text against the known answer.
        if not clicking:
            good = bool(re.search(right, reply.answer or ""))
        elif vision:
            good = await browser.page.evaluate(
                "([x, y, css]) => !!document.elementFromPoint(x, y)?.closest(css)", [reply.x or 0, reply.y or 0, right[4:]])
        else:
            good = bool(reply.ref in view.refs and await browser.page.get_by_ref(reply.ref).evaluate(
                "(e, css) => !!(e.closest(css) || e.querySelector(css))", right[4:]))
    if not good:
        print(f"  wrong: {'vision' if vision else 'text'}: {question} -> {reply}")
    return "vision" if vision else "text", good, llm.cost_usd, seconds


async def main() -> None:
    """Run every case in both setups and print one line for each."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=2)
    runs = parser.parse_args().runs
    settings, gate = load_settings(), asyncio.Semaphore(4)

    async def guarded(case: tuple, vision: bool):
        """Keep the number of open browsers small."""
        async with gate:
            return await one(case, vision, settings)

    rows = await asyncio.gather(*(guarded(case, vision) for case in CASES for vision in (False, True) for _ in range(runs)))
    for name in ("text", "vision"):
        mine = [row for row in rows if row[0] == name]
        print(f"{name:7} {sum(row[1] for row in mine)} of {len(mine)} right, average ${sum(r[2] for r in mine) / len(mine):.4f}, "
              f"{sum(r[3] for r in mine) / len(mine):.1f} s per call")


if __name__ == "__main__":
    asyncio.run(main())
