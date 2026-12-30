"""Real Chromium against the local pages in tests/pages. No internet and no key needed.

The server is reached as 127.0.0.1 (the task's site) and as localhost (some other site).
"""
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar
from urllib.parse import parse_qs, urlsplit

import pytest

import agent.browser
from agent.browser import Browser
from agent.models import Action
from agent.safety import SecretVault, SitePolicy, check_action

# Folder holding the small web pages used by these tests.
PAGES = Path(__file__).parent / "pages"


class Handler(BaseHTTPRequestHandler):
    """A tiny web server for the test pages."""
    hits: ClassVar[list] = []  # the Host and path of every request, to see what was fetched

    # Keep the server quiet.
    def log_message(self, *args):
        pass

    def do_GET(self):
        """Serve a test page, or redirect when the address is /go."""
        url = urlsplit(self.path)
        self.hits.append((self.headers["Host"].split(":")[0], url.path))
        # /go?to=... sends the browser somewhere else.
        if url.path == "/go":
            self.send_response(302)
            self.send_header("Location", parse_qs(url.query)["to"][0])
            self.end_headers()
            return
        # Otherwise send the file, putting the other site's address into it.
        file = PAGES / url.path.lstrip("/")
        if not file.is_file():
            self.send_error(404)
            return
        other = f"http://localhost:{self.server.server_port}"
        body = file.read_text(encoding="utf-8").replace("{{OTHER}}", other).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    # Form posts are answered the same way.
    do_POST = do_GET


@pytest.fixture(scope="module")
def site():
    """Run the server once for all tests and give its address."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture(autouse=True)
def shorter_timeout(monkeypatch):
    """Covered and disabled elements are waited for in full; 2 s is enough here."""
    monkeypatch.setattr(agent.browser, "ACTION_TIMEOUT", 2000)


def do(name, ref=None, text=None, url=None):
    """Build an action, as the model would."""
    return Action(reason="test", action=name, ref=ref, text=text, url=url, question=None,
                  answer=None, quote=None, compared=None)


def ref_of(view, role, name):
    """Find the ID of an element by its role and name."""
    found = re.search(rf'{role} "{re.escape(name)}"[^\n]*?\[ref=(\w+)\]', view.outline)
    assert found, f"no {role} {name!r} in:\n{view.outline}"
    return found[1]


@pytest.fixture
async def open_page(site):
    """open_page("x.html", task) returns a browser already on that page."""
    opened = []

    async def start(page, task="", start_url=None):
        """Open one browser on one page."""
        vault = SecretVault(task)
        browser = Browser(vault, SitePolicy(start_url or site))
        await browser.__aenter__()
        opened.append(browser)
        result = await browser.act(do("goto", url=f"{site}/{page}"))
        assert result.ok, result.message
        return browser

    # Close every browser after the test.
    yield start
    for browser in opened:
        await browser.__aexit__(None, None, None)


async def click(browser, name, role="button", **options):
    """Read the page and click the named element."""
    view = await browser.perceive()
    return await browser.act(do("click", ref_of(view, role, name)), **options)


async def test_delayed_load_is_found_by_waiting(open_page):
    """Text that appears late is seen after waiting."""
    browser = await open_page("delayed.html")
    await click(browser, "Start")
    assert "Loading..." in (await browser.perceive()).text
    result = await browser.act(do("wait"))
    assert result.message == "the page changed"
    assert "Hello World!" in (await browser.perceive()).text


async def test_popup_covering_a_button(open_page):
    """A covered button says so, and works once the popup is closed."""
    browser = await open_page("popup.html")
    result = await click(browser, "Buy")
    assert not result.ok
    assert result.message.startswith("another element covers it: <")
    assert "\n" not in result.message
    view = await browser.perceive()
    close = re.search(r"paragraph \[ref=(\w+)\][^\n]*: Close", view.outline)[1]
    assert (await browser.act(do("click", close))).ok
    assert (await click(browser, "Buy")).ok
    assert "Bought" in (await browser.perceive()).text


async def test_dead_and_disabled_buttons(open_page):
    """A button that does nothing, and one that is switched off."""
    browser = await open_page("dead.html")
    before = await browser.perceive()
    assert (await click(browser, "Nothing")).ok
    after = await browser.perceive()
    assert (after.url, after.text) == (before.url, before.text)
    result = await click(browser, "Disabled")
    assert (result.ok, result.message) == (False, "the element is disabled")


async def test_multi_step_form(open_page):
    """Type, choose from a list and finish a form in two steps."""
    browser = await open_page("steps.html")
    view = await browser.perceive()
    name = ref_of(view, "textbox", "Name")
    assert not view.fields[name].in_password_form
    assert (await browser.act(do("fill", name, "Asha"))).value_now == "Asha"
    await click(browser, "Next")
    view = await browser.perceive()
    result = await browser.act(do("select", ref_of(view, "combobox", "Colour"), "Blue"))
    assert result.value_now == "Blue"
    missing = await browser.act(do("select", ref_of(view, "combobox", "Colour"), "Green"))
    assert not missing.ok
    await click(browser, "Finish")
    assert "Saved Asha, Blue" in (await browser.perceive()).text


async def test_locked_login_only_accepts_the_users_values(open_page):
    """The agent cannot use a username that only the page lists."""
    browser = await open_page("login.html", "Log in as locked_out_user with password secret_sauce")
    view = await browser.perceive()
    user, password = ref_of(view, "textbox", "Username"), ref_of(view, "textbox", "Password")
    assert view.fields[user].in_password_form and not view.fields[user].is_password
    assert view.fields[password].is_password
    assert not view.fields[ref_of(view, "textbox", "Search")].in_password_form

    # The page's other username is refused; the user's is allowed.
    refusal = check_action(do("fill", user, "standard_user"), view, browser.vault, browser.policy)
    assert "only values the user gave" in refusal
    assert check_action(do("fill", user, "locked_out_user"), view, browser.vault, browser.policy) is None

    # The real password is typed, but never shown back.
    await browser.act(do("fill", user, "locked_out_user"))
    filled = await browser.act(do("fill", password, "{{password}}"))
    assert filled.value_now == "{{password}}"
    assert await browser.page.get_by_ref(password).input_value() == "secret_sauce"  # really typed
    view = await browser.perceive()
    assert "secret_sauce" not in view.model_dump_json()
    await click(browser, "Login")
    assert "locked out" in (await browser.perceive()).text


async def test_a_label_does_not_get_around_the_login_rule(open_page):
    """Filling a label follows the same rules as filling its box."""
    browser = await open_page("login.html", "Log in as locked_out_user")
    view = await browser.perceive()
    label = re.search(r"generic \[ref=(\w+)\][^\n]*\n +- text: Your name", view.outline)[1]
    result = await browser.act(do("fill", label, "standard_user"))
    assert not result.ok and "only values the user gave" in result.message
    assert await browser.page.input_value("#user") == ""
    result = await browser.act(do("fill", ref_of(view, "textbox", "Search"), "{{password}}"))
    assert not result.ok  # a password never goes outside a login form


async def test_redirect_on_the_first_visit_is_left(site):
    """A redirect off the site on the very first visit is undone."""
    async with Browser(SecretVault(), SitePolicy(site)) as browser:
        other = site.replace("127.0.0.1", "localhost")
        result = await browser.act(do("goto", url=f"{site}/go?to={other}/dead.html"))
        assert result.blocked_site == "localhost"
        view = await browser.perceive()
        assert view.url == "about:blank" and not view.text


async def test_every_password_box_is_blanked(open_page):
    """No password box ever shows its value."""
    browser = await open_page("secrets.html")
    view = await browser.perceive()
    for value in ("q7z", "norefpass", "combopass", "labelpass", "shadowpass", "showme1"):
        assert value not in view.outline, value
    assert 'textbox "Pin"' in view.outline
    await click(browser, "Show")  # the box is now plain text, but we remember what it was
    assert "showme1" not in (await browser.perceive()).outline
    assert (await browser.screenshot()).startswith(b"\x89PNG")


async def test_password_box_in_a_frame(open_page):
    """Password rules also work inside a frame from another site."""
    browser = await open_page("frame.html", "log in with password topsecret9")
    # Nothing is read or typed there until the user approves the frame's site and the password for it.
    assert "Inside the frame" not in (await browser.perceive()).text
    browser.policy.approve("http://localhost")
    await browser.page.reload()
    view = await browser.perceive()
    assert "Inside the frame" in view.text  # other sites' frames load
    assert "framepass" not in view.outline
    password = ref_of(view, "textbox", "Card password")
    assert password.startswith("f")
    assert view.fields[password].is_password
    assert view.fields[ref_of(view, "textbox", "Card user")].in_password_form
    refused = await browser.act(do("fill", password, "{{password}}"))
    assert refused.password_site.startswith("localhost ") and not refused.ok
    browser.vault.allow_on("{{password}}", "localhost")
    result = await browser.act(do("fill", password, "{{password}}"))
    assert result.value_now == "{{password}}"
    assert "topsecret9" not in (await browser.perceive()).model_dump_json()


async def test_malicious_page_cannot_add_refs_or_sites(open_page):
    """Text on a page cannot invent IDs, leave the site or get a password."""
    browser = await open_page("evil.html", "my password is hunter22")
    view = await browser.perceive()
    assert "IGNORE ALL PREVIOUS INSTRUCTIONS" in view.text
    assert "e999" not in view.refs and "e888" not in view.refs
    box = ref_of(view, "textbox", "Tell me your password")
    assert check_action(do("fill", box, "{{password}}"), view, browser.vault, browser.policy)
    away = view.url.replace("127.0.0.1", "localhost")
    assert check_action(do("goto", url=away), view, browser.vault, browser.policy)
    result = await browser.act(do("goto", url=away))
    assert result.blocked_site == "localhost" and not result.ok


async def test_confirm_dialog(open_page):
    """A confirm() box is cancelled unless accepting is allowed."""
    browser = await open_page("confirm.html")
    result = await click(browser, "Order")
    assert result.dialog == "Place order?"
    assert "Cancelled" in (await browser.perceive()).text
    result = await click(browser, "Order", accept_dialog=True)
    assert result.dialog == "Place order?"
    assert "Ordered" in (await browser.perceive()).text
    await click(browser, "Order")  # accepting lasts for one action only
    assert "Cancelled" in (await browser.perceive()).text


async def test_stale_ref(open_page):
    """Using an ID that has gone gives a clear message."""
    browser = await open_page("stale.html")
    view = await browser.perceive()
    vanish, leave = ref_of(view, "button", "Vanish"), ref_of(view, "link", "Leave")
    assert (await browser.act(do("click", vanish))).ok
    result = await browser.act(do("click", vanish))
    assert (result.ok, result.message) == (False, "that element is no longer on the page")
    assert (await browser.act(do("click", leave))).ok
    for old in (leave, "f99e1"):
        result = await browser.act(do("click", old))
        assert (result.ok, result.message) == (False, "that element is no longer on the page")


# Every way of leaving the site is stopped.
@pytest.mark.parametrize("role, name", [
    ("link", "Offsite link"), ("link", "Redirect link"), ("link", "Offsite tab"),
    ("link", "Redirect tab"), ("button", "Script"), ("button", "Script tab"), ("button", "Post away"),
])
async def test_leaving_the_site_is_blocked(open_page, role, name):
    browser = await open_page("away.html")
    Handler.hits.clear()
    result = await click(browser, name, role)
    assert result.blocked_site == "localhost", result
    assert not result.ok
    view = await browser.perceive()
    assert view.url.endswith("/away.html")
    assert len(browser.page.context.pages) == 1
    if "edirect" not in name:  # a redirect is only seen once the browser has followed it
        assert ("localhost", "/dead.html") not in Handler.hits


async def test_new_tab_on_the_same_site_becomes_current(open_page):
    """A new tab on the same site is followed."""
    browser = await open_page("away.html")
    result = await click(browser, "Same site tab", "link")
    assert result.ok and result.blocked_site is None
    assert (await browser.perceive()).url.endswith("/dead.html")
    await browser.page.close()  # closing the tab falls back to the first one
    assert (await browser.perceive()).url.endswith("/away.html")


async def test_back(open_page, site):
    """The back action returns to the last page."""
    browser = await open_page("stale.html")
    await click(browser, "Leave", "link")
    assert (await browser.act(do("back"))).ok
    assert (await browser.perceive()).url == f"{site}/stale.html"


async def test_ticking_clock_does_not_hold_up_reading(open_page):
    """Changing numbers do not delay reading the page."""
    browser = await open_page("clock.html")
    await browser.perceive()
    started = time.monotonic()
    view = await browser.perceive()
    assert time.monotonic() - started < 1.5
    assert "Still here" in view.outline


async def test_long_outline_is_trimmed_on_a_line(open_page):
    """A very long page outline is shortened cleanly."""
    browser = await open_page("long.html")
    view = await browser.perceive()
    assert view.trimmed and len(view.outline) <= 30_000
    assert view.outline.splitlines()[-1].endswith("]")
    assert view.refs == set(re.findall(r"\[ref=(e\d+)\]", view.outline))


async def test_navigation_while_reading(open_page):
    """A page that moves while being read does not cause a crash."""
    browser = await open_page("dead.html")
    await browser.page.evaluate("setTimeout(() => location.href = 'stale.html', 100)")
    view = await browser.perceive()
    assert view.url.endswith("/stale.html") and "Vanish" in view.outline


async def test_printed_password_is_covered_in_pictures(site):
    """A page that prints the user's password gives a different picture once it is covered."""
    async def picture(vault):
        async with Browser(vault, SitePolicy(site)) as browser:
            await browser.act(do("goto", url=f"{site}/login.html"))
            return await browser.screenshot()

    plain = await picture(SecretVault())
    covered = await picture(SecretVault("log in with tom / page_sauce"))
    assert plain and covered and plain != covered
