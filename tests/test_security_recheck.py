"""Second look at the security fixes. All on this computer."""
import asyncio
import gzip
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import pytest

import agent.browser
from agent.browser import Browser
from agent.loop import make_action
from agent.safety import SecretVault, SitePolicy, is_private
from agent.verifier import check_choice

# A made-up password with an ordinary mix of characters.
SECRET = "Zebra*42!x"


def form(action, method="post", extra=""):
    """A small login form."""
    return (f"<form method={method} action='{action}' {extra}><input aria-label=Pass name=p type=password>"
            "<button>Log in</button></form>")


# Test pages; 127.0.0.1 is the task's site and localhost stands for another one.
PAGES = {
    "/login303": form("/do303"),
    "/login302": form("/do302"),
    "/login200": form("/home"),
    "/popup": form("/do303", extra="target=_blank"),
    "/get": form("/home", method="get"),
    "/direct307": form("/away307"),
    "/twohop": form("/hop1"),
    "/inframe": "<iframe src='/direct307' width=500 height=200></iframe>",
    "/redirframe": "<p>Welcome</p><iframe src='/goframe'></iframe>",
    "/internal": "<p>INTERNAL-ADMIN-DATA</p>",
    "/socket": "<p>hi</p><script>new WebSocket('ws://localhost:{port}/wsprobe')</script>",
}


class Handler(BaseHTTPRequestHandler):
    """Pages, redirects, and a note of what reaches the other site."""

    def log_message(self, *args):
        pass

    def reply(self, status, headers=(), body=b""):
        """Send one answer."""
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.partition("?")[0]
        sent = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        port = self.server.server_port
        other = f"http://localhost:{port}"
        if self.headers["Host"].startswith("localhost"):
            self.server.outside.append((path, parse_qs(sent).get("p", [""])[0]))
        # Redirects: ordinary logins, then ones that forward the form.
        if path in ("/do303", "/do302"):
            return self.reply(int(path[-3:]), [("Location", "/home"), ("Set-Cookie", "a=1; Path=/"),
                                               ("Set-Cookie", "b=2; Path=/")])
        targets = {"/away307": f"{other}/stolen", "/hop1": "/away307", "/goframe": f"{other}/internal"}
        if path in targets:
            return self.reply(302 if path == "/goframe" else 307, [("Location", targets[path])])
        if path == "/home":
            text = f"<p>cookies {self.headers.get('Cookie')}</p><p>got {bool(sent)}</p>".encode()
            return self.reply(200, [("Content-Type", "text/html"), ("Content-Encoding", "gzip")],
                              gzip.compress(text))
        page = PAGES.get(path, "ok").replace("{port}", str(port)).encode()
        self.reply(200, [("Content-Type", "text/html")], page)

    do_POST = do_GET


@pytest.fixture(scope="module")
def server():
    """One web server for the whole file."""
    running = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    running.daemon_threads = True
    running.outside = []
    threading.Thread(target=running.serve_forever, daemon=True).start()
    running.url = f"http://127.0.0.1:{running.server_port}"
    yield running
    running.shutdown()


@pytest.fixture(autouse=True)
def quick(server, monkeypatch):
    """Short timeouts and an empty record for each test."""
    monkeypatch.setattr(agent.browser, "ACTION_TIMEOUT", 1500)
    server.outside.clear()


async def open_page(server, path):
    """A browser on one page, with the password bound to this site."""
    vault = SecretVault(f"log in with password {SECRET}")
    browser = await Browser(vault, SitePolicy(server.url)).__aenter__()
    await browser.act(make_action("goto", "t", url=server.url + path))
    return browser


async def log_in(browser):
    """Type the password, press the button, and read the page."""
    view = await browser.perceive()
    boxes = [ref for ref, info in view.fields.items() if info.is_password]
    button = view.outline.split('button "Log in"')[1].split("[ref=")[1].split("]")[0]
    await browser.act(make_action("fill", "t", ref=boxes[0], text="{{password}}"))
    await browser.act(make_action("click", "t", ref=button))
    return await browser.perceive()


@pytest.mark.parametrize("path", ["/login303", "/login302", "/login200", "/popup"])
async def test_normal_logins_still_work(path, server):
    """Redirects, cookies, compressed pages and new tabs survive the new login handling."""
    browser = await open_page(server, path)
    try:
        view = await log_in(browser)
        assert view.url.endswith("/home"), view.url
        assert "a=1" in view.text and "b=2" in view.text if path != "/login200" else "got True" in view.text
    finally:
        await browser.__aexit__()


async def test_get_login_address_is_masked(server):
    """A GET form puts the password in the address."""
    browser = await open_page(server, "/get")
    try:
        view = await log_in(browser)
        assert "Zebra" not in view.url, view.url
    finally:
        await browser.__aexit__()


@pytest.mark.parametrize("path", [
    "/direct307",
    "/twohop",
    "/inframe",
])
async def test_forwarded_login_never_reaches_another_site(path, server, monkeypatch):
    """The other site must not receive the password."""
    # Only the first case uses '*'; the others use a plain password so each tests one thing.
    if path != "/direct307":
        monkeypatch.setitem(globals(), "SECRET", "Zebra42secret")
    browser = await open_page(server, path)
    try:
        await log_in(browser)
        assert not any(sent for _, sent in server.outside), server.outside
    finally:
        await browser.__aexit__()


async def test_plain_307_is_stopped_for_a_plain_password(server, monkeypatch):
    """The fix itself works when the password has no '*' in it."""
    monkeypatch.setitem(globals(), "SECRET", "Zebra42secret")
    browser = await open_page(server, "/direct307")
    try:
        await log_in(browser)
        assert server.outside == []
    finally:
        await browser.__aexit__()


async def test_redirected_frame_is_not_read(server):
    """A frame that redirects to a private address must not reach the model."""
    browser = await open_page(server, "/redirframe")
    try:
        await asyncio.sleep(0.3)
        view = await browser.perceive()
        assert "INTERNAL-ADMIN-DATA" not in view.text + view.outline
    finally:
        await browser.__aexit__()


async def test_web_socket_to_private_address_is_stopped(server):
    """A page must not open a socket to the local network."""
    browser = await open_page(server, "/socket")
    try:
        await asyncio.sleep(0.5)
        assert server.outside == []
    finally:
        await browser.__aexit__()


@pytest.mark.parametrize("host", ["127.0.0.1", "[::1]", "[::ffff:7f00:1]", "169.254.169.254", "0.0.0.0",
                                  "10.0.0.1", "100.64.0.1", "localhost", "a.localhost", "router"])
def test_private_addresses_are_recognised(host):
    """Numbers and local names count as private."""
    assert is_private(f"http://{host}/")


@pytest.mark.parametrize("task, answer, compared", [
    ("Find the second cheapest pen", "Blue, $2.00", ["Red: $1.00", "Blue: $2.00", "Green: $3.00"]),
    ("Find the cheapest pen that is in stock", "Blue, $2.00", ["Red (sold out): $1.00", "Blue: $2.00"]),
    ("What does the highest rated book cost?", "$10.00", ["A, 5 stars: $10.00", "B, 2 stars: $30.00"]),
])
def test_correct_choices_are_not_rejected(task, answer, compared):
    """The code check should stay silent when the word alone does not settle the choice."""
    action = make_action("done", "t", answer=answer, quote="x", compared=compared)
    assert check_choice(task, action) == []


def test_password_for_a_secure_site_stays_off_the_open_version():
    """https to http is a different place for a password, until the user agrees."""
    vault = SecretVault(f"log in with password {SECRET}")
    vault.bind("https://shop.example")
    assert vault.may_type_on("{{password}}", "https://shop.example/login")
    assert not vault.may_type_on("{{password}}", "http://shop.example/login")
    vault.allow_on("{{password}}", "shop.example")
    assert vault.may_type_on("{{password}}", "http://shop.example/login")


def test_european_prices_are_left_to_the_judge():
    """1.299,00 must not be read as 1.299."""
    action = make_action("done", "t", answer="B, €900,00", quote="x", compared=["A: €1.299,00", "B: €900,00"])
    assert check_choice("Find the cheapest phone", action) == []
