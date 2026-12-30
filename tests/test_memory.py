"""Remembering earlier pages, and not doing the same thing twice. Local pages and a fake model."""
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

import agent.browser
from agent.config import Settings
from agent.loop import run_task
from agent.memory import Memory, does_something, key_lines
from agent.models import Outcome
from tests.test_loop import FakeModel, FakeUser, log_of, step


class Shop(BaseHTTPRequestHandler):
    """Two mugs with the same button. Opening the add address adds again, as on many real sites."""

    def log_message(self, *args):
        """Stay quiet."""

    def do_GET(self):
        """The list of mugs, or the page after adding one."""
        parts = urlsplit(self.path)
        if parts.path == "/add":
            mug = parse_qs(parts.query)["mug"][0]
            self.server.added.append(mug)
            body = f"<p>{mug} is in your basket. Reference K7-4193.</p><a href='/'>Shop</a>"
        else:
            body = "".join(f"<div><h3>{mug} Mug</h3><p>£{price}</p><form action=/add><input type=hidden name=mug value={mug}>"
                           "<button>I want it</button></form></div>" for mug, price in (("Fern", "8.75"), ("Blue", "12.50")))
        page = f"<!doctype html><meta charset=utf-8><title>Mugs</title>{body}".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)


@pytest.fixture
def shop():
    """A fresh shop for one test."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), Shop)
    server.daemon_threads, server.added = True, []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.url = f"http://127.0.0.1:{server.server_port}"
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def settings(tmp_path, monkeypatch):
    """Short timeouts, and reports in a temporary folder."""
    monkeypatch.setattr(agent.browser, "ACTION_TIMEOUT", 1500)
    return Settings(runs_dir=tmp_path, max_steps=9, max_seconds=60)


def shopper(url, *script):
    """A fake model. A number in the script means: press the button of that mug in the list."""
    def press(number):
        async def pick():
            page = model.sent[-1].rpartition("CURRENT PAGE:")[2]
            return "click", re.findall(r'button "I want it"[^\n]*?\[ref=(\w+)\]', page)[number], {}
        return pick

    model = FakeModel(url, *(press(one) if isinstance(one, int) else one for one in script))
    return model


HOME = step("click", ("link", "Shop"))
DONE = step("done", answer="Reference K7-4193", quote="is in your basket. Reference K7-4193.")


async def test_same_item_is_not_added_twice(shop, settings):
    """First a warning to the model, then a question, and nothing is added without a yes."""
    user = FakeUser("Decline")
    result = await run_task(f"On {shop.url} add the fern mug", user, settings, shopper(shop.url, 0, HOME, 0, 0, DONE))
    assert shop.added == ["Fern"]
    assert "already pressed" in log_of(result)[3]["note"] and len(user.asked) == 1
    assert "second time" in user.asked[0][0]


async def test_address_that_adds_is_not_reopened(shop, settings):
    """Opening the page after an add would add again. Its text can be quoted instead."""
    again = step("goto", url=f"{shop.url}/add?mug=Fern")
    result = await run_task(f"On {shop.url} add the fern mug", FakeUser(), settings, shopper(shop.url, 0, HOME, again, DONE))
    assert shop.added == ["Fern"] and "may repeat" in log_of(result)[3]["note"]
    assert result.outcome is Outcome.SUCCESS  # proved by the page shown right after the add


@pytest.mark.parametrize("task, script, added", [
    ("add the fern mug and the blue mug", (0, HOME, 1, DONE), ["Fern", "Blue"]),
    ("add two fern mugs", (0, HOME, 0, DONE), ["Fern", "Fern"]),
])
async def test_wanted_adds_are_not_questioned(shop, settings, task, script, added):
    """Different items, or more than one of the same, need no question."""
    user = FakeUser()
    await run_task(f"On {shop.url} {task}", user, settings, shopper(shop.url, *script))
    assert shop.added == added and user.asked == []


async def test_judge_is_told_about_a_repeat(shop, settings):
    """If the user allows a repeat, the judge still hears of it."""
    model = shopper(shop.url, 0, HOME, 0, 0, DONE)
    await run_task(f"On {shop.url} add the fern mug", FakeUser("Approve"), settings, model)
    assert shop.added == ["Fern", "Fern"]
    assert "was pressed 2 times" in model.sent[-1]


async def test_planner_sees_the_pages_it_left(shop, settings):
    """Names and prices from the list are still there after leaving it."""
    model = shopper(shop.url, 0, DONE)
    await run_task(f"On {shop.url} add the fern mug", FakeUser(), settings, model)
    plan = next(sent for sent in model.sent if "EARLIER PAGES" in sent)
    earlier = plan.partition("EARLIER PAGES")[2].partition("CURRENT PAGE:")[0]
    assert all(word in earlier for word in ("Fern Mug", "£8.75", "Blue Mug", "£12.50"))


@pytest.mark.parametrize("label, acts", [
    ('button "Add to cart"', True), ('button "I want it"', True), ('link "Buy now"', True), ('button "Submit order"', True),
    ('button "Search"', False), ('button "Next"', False), ('button "Log in"', False), ('button "Reject all"', False),
    ('link "Travel"', False), ('button "+"', False), ("", False),
])
def test_which_buttons_count(label, acts):
    """Searching and moving around may be repeated freely."""
    assert does_something(label) is acts


def test_key_lines_keep_names_with_their_numbers():
    """A price is useless without the name above it."""
    assert key_lines("Shop\n\nFern Mug\n\n£8.75\nIn stock\nabout us") == "Fern Mug\n£8.75"


def test_memory_stays_small():
    """Long pages must not make every later call dear."""
    from agent.memory import MAX_FACTS
    from agent.models import PageView
    memory = Memory("t")
    for number in range(20):
        memory.saw(PageView(url=f"https://a.example/{number}", title="", outline="", text=f"item {number} costs 5\n" * 900))
    assert len(memory.facts(PageView(url="https://a.example/x", title="", outline="", text=""))) <= MAX_FACTS
