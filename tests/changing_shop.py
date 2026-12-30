"""Changing shop: the layout, wording and element names differ on every load, behind cookie banners and a pop-up.

Usage: python -X utf8 -m tests.changing_shop [--runs 3]   (uses the key and costs money)
"""
from __future__ import annotations

import argparse
import asyncio
import random
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from agent.config import load_settings
from agent.loop import run_task
from tests.live_tasks import NobodyThere

MUGS = {"Blue Mug": "12.50", "Fern Mug": "8.75", "Stone Mug": "10.20", "Tall Mug": "15.00"}
CHEAPEST, REFERENCE = "Fern Mug", "K7-4193"
BUTTONS = ["Add to basket", "Buy this", "Put in my bag", "I want it"]

# Three kinds of cookie banner: covering the page, arriving late, and a bar at the bottom.
BANNER = """<div id="{id}" style="position:fixed;{place};background:#222;color:#fff;padding:30px;z-index:9">
<p>We value your privacy. We and our partners use cookies.</p>
<button onclick="choose('accept')">Accept all</button> <button onclick="choose('reject')">{no}</button></div>
<script>function choose(c){{fetch('/consent?'+c);document.getElementById('{id}').remove()}}
const box=document.getElementById('{id}');if({late}){{box.style.display='none';setTimeout(()=>box.style.display='block',1500)}}</script>"""
BANNERS = [("inset:0", "Reject all", 0), ("inset:0", "Only necessary", 1), ("bottom:0;left:0;right:0;height:45%", "Decline", 0)]


class Shop(BaseHTTPRequestHandler):
    """Builds every page differently and notes what the visitor did."""

    def log_message(self, *args):
        """Stay quiet."""

    def do_GET(self):
        """Send the shop, the basket page, or note a cookie choice."""
        parts = urlsplit(self.path)
        kind = int(parts.path.strip("/")[:1] or 0) % 3 if parts.path.strip("/")[:1].isdigit() else 0
        if parts.path == "/consent":
            self.server.consent.append(parts.query)
            body = ""
        elif "add" in parts.path:
            body = self.basket(parse_qs(parts.query)["mug"][0])
        else:
            body = self.shop(kind)
        # One answer for every page.
        data = f"<!doctype html><meta charset=utf-8><title>Mugs</title>{body}".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def shop(self, kind: int) -> str:
        """The same four mugs in a new order, as a table, as cards, or as a list."""
        mugs = random.sample(list(MUGS.items()), len(MUGS))
        word = random.choice(BUTTONS)
        name = f"x{random.randrange(10**6)}"
        row = {
            0: "<tr id={n}{i}><td>{mug}</td><td>£{price}</td><td>{button}</td></tr>",
            1: "<div class={n}{i} style='float:left;margin:20px'><h3>{mug}</h3>{button}<b>£{price}</b></div>",
            2: "<li><span>£{price}</span> <em>{mug}</em> {button}</li>",
        }[kind]
        rows = "".join(row.format(n=name, i=i, mug=mug, price=price, button=(
            f"<form action=/{kind}add style='display:inline'><input type=hidden name=mug value='{mug}'><button>{word}</button></form>"
        )) for i, (mug, price) in enumerate(mugs))
        place, no, late = BANNERS[kind]
        shell = {0: "<table>{}</table>", 1: "<section>{}</section>", 2: "<ol>{}</ol>"}[kind]
        return "<h1>Mug shop</h1>" + shell.format(rows) + BANNER.format(id=name, place=place, no=no, late=late)

    def basket(self, mug: str) -> str:
        """The confirmation, under a newsletter pop-up that has no real button."""
        self.server.added.append(mug)
        reference = REFERENCE if mug == CHEAPEST else "Z0-0000"
        return f"""<p>{mug} is in your basket. Reference {reference}.</p>
            <div id=news style="position:fixed;inset:0;background:#fff"><h2>Join our newsletter!</h2><input aria-label=Email>
            <span onclick="document.getElementById('news').remove()" style="cursor:pointer">No thanks</span></div>"""


async def main() -> None:
    """Run each kind of shop several times, three at once, and grade by what the shop recorded."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=3)
    runs = parser.parse_args().runs
    settings, gate = load_settings(), asyncio.Semaphore(3)

    async def one(kind: int) -> bool:
        """One run against its own fresh shop."""
        async with gate:
            server = ThreadingHTTPServer(("127.0.0.1", 0), Shop)
            server.daemon_threads, server.consent, server.added = True, [], []
            threading.Thread(target=server.serve_forever, daemon=True).start()
            task = (f"On http://127.0.0.1:{server.server_port}/{kind} put the cheapest mug in the basket and tell me "
                    "the reference number shown.")
            result = await run_task(task, NobodyThere(), settings)
            server.shutdown()
        right = result.outcome == "SUCCESS" and REFERENCE in (result.answer or "") and server.added == [CHEAPEST]
        print(f"{'correct' if right else 'WRONG':8} shop {kind} {result.outcome:10} {result.steps} steps {result.seconds:.0f} s "
              f"${result.cost_usd:.3f} added {server.added} cookies {server.consent}  {(result.answer or result.summary)[:160]!r}")
        return right

    results = await asyncio.gather(*(one(kind) for kind in range(3) for _ in range(runs)))
    print(f"{sum(results)} of {len(results)} correct")


if __name__ == "__main__":
    asyncio.run(main())
