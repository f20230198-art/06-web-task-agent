"""The agent's hands: one private browser that it can read, act in and photograph.

No model is called here. Everything that leaves this file has passwords masked.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Self
from urllib.parse import urljoin, urlsplit

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright

from agent.models import Action, ActResult, FieldInfo, PageView
from agent.safety import PLACEHOLDER, SecretVault, SitePolicy, is_private

# Time limits and size limits used by the browser.
ACTION_TIMEOUT = 5000  # milliseconds
LOAD_TIMEOUT = 15000
MAX_FORWARDS = 5  # how often a login form may be sent on to a new address
SETTLE_SECONDS = 2.0
WAIT_SECONDS = 15.0
OUTLINE_LIMIT = 30_000
BROWSER_ERRORS = (PlaywrightError, TimeoutError)

# Password boxes, including ones a "show password" button has turned into text (we mark those).
PASSWORD_CSS = 'input[type=password], input[autocomplete$="-password"], [data-agent-password]'
BOX_ROLES = {"textbox", "searchbox", "combobox", "spinbutton"}

# Patterns that split an outline line into indent, quote, role, "name" and [ref=...].
OUTLINE_LINE = re.compile(
    r"""^(?P<indent> *)- (?P<quote>'?)(?P<role>[a-z]+)(?: "(?:[^"\\]|\\.)*"| /(?:\\.|[^/\\])*/)?"""
    r"""(?P<attrs>(?: \[[^\]]*\])*)"""
)
REF = re.compile(r"\[ref=((?:f\d+)?e\d+)\]")

# Remember password boxes and return their values.
PASSWORD_VALUES_JS = """boxes => boxes.map(box => {
    box.setAttribute('data-agent-password', '');
    return box.value || '';
})"""

# Is this a password box, and is it in a form with one? Boxes outside any <form> count as one group.
BOX_FACTS_JS = """element => {
    // Typing into a label goes to its box, so judge that box.
    const box = element.matches('input, textarea, select') ? element
        : element.closest('label')?.control || element;
    const isPassword = box.type === 'password' || box.hasAttribute('data-agent-password')
        || /-password$/.test(box.getAttribute('autocomplete') || '');
    const all = box.getRootNode().querySelectorAll('input[type=password], [data-agent-password]');
    return {is_password: isPassword,
            in_password_form: [...all].some(other => other.form === box.form)};
}"""

# The text a person can see, including inside open shadow roots.
VISIBLE_TEXT_JS = """() => {
    const parts = document.body ? [document.body.innerText] : [];
    const walk = root => {
        for (const element of root.querySelectorAll('*')) {
            if (!element.shadowRoot) continue;
            for (const child of element.shadowRoot.children)
                if (child.checkVisibility() && child.innerText) parts.push(child.innerText);
            walk(element.shadowRoot);
        }
    };
    walk(document);
    return parts.join('\\n');
}"""


def _refs_and_boxes(outline: str) -> tuple[set[str], set[str]]:
    """All element IDs in the outline, and the ones that belong to text boxes."""
    # Go through the outline line by line and collect the element IDs.
    refs, boxes = set(), set()
    for line in outline.splitlines():
        match = OUTLINE_LINE.match(line)
        found = match and REF.search(match["attrs"])
        if found:
            refs.add(found[1])
            if match["role"] in BOX_ROLES:
                boxes.add(found[1])
    return refs, boxes


def _blank_passwords(outline: str, facts: dict[str, FieldInfo], values: set[str]) -> str:
    """Remove what is typed in password boxes. A box we cannot check is treated as one."""
    # Rebuild the outline, leaving out anything typed in a password box.
    lines: list[str] = []
    skip_deeper_than: int | None = None
    for line in outline.splitlines():
        indent = len(line) - len(line.lstrip(" "))
        if skip_deeper_than is not None and indent > skip_deeper_than:
            continue
        skip_deeper_than = None
        # For a text box, check whether its value must be removed.
        match = OUTLINE_LINE.match(line)
        if match and match["role"] in BOX_ROLES:
            ref = REF.search(match["attrs"])
            if not ref or ref[1] not in facts or facts[ref[1]].is_password:
                lines.append(line[: match.end()] + match["quote"])  # keep the label, drop the value
                skip_deeper_than = indent  # and any child lines, which can hold it too
                continue
        # A password can also turn up as another element's name, through labels.
        for value in values:
            line = line.replace(f'"{json.dumps(value)[1:-1]}"', '"(hidden)"')
            if line.endswith(f": {value}"):
                line = line.removesuffix(value) + "(hidden)"
        lines.append(line)
    return "\n".join(lines)


# Parts of the outline that hold other parts but say nothing themselves.
WRAPPERS = {"generic", "list", "listitem", "rowgroup", "row", "paragraph", "img", "group", "separator"}


def compact(outline: str) -> str:
    """Drop outline lines that tell the model nothing, so each call is cheaper."""
    lines = []
    for line in outline.splitlines():
        bare = line.strip()
        if bare.startswith("- /url:"):
            continue  # links are followed by ID, not by address
        match = OUTLINE_LINE.match(line)
        # An unnamed wrapper is dropped unless it can be clicked or holds text of its own.
        if match and match["role"] in WRAPPERS and "cursor=pointer" not in match["attrs"]:
            named = '"' in line[: match.start("attrs")]
            if not named and line[match.end("attrs") :].strip(" :'") == "":
                continue
        indent = len(line) - len(line.lstrip(" "))
        lines.append(" " * (indent // 2) + bare.replace(" [cursor=pointer]", ""))
    return "\n".join(lines)


def _explain(error: Exception) -> str:
    """Turn a Playwright error into one short sentence without a stack trace."""
    text = str(error)
    # A popup or banner is in the way: say which element it is.
    covering = re.search(r"- (<.*?) intercepts pointer events", text)
    if covering:
        return f"another element covers it: {covering[1][:150]}"
    # Known error messages and the plain wording for each.
    reasons = {
        "element is not enabled": "the element is disabled",
        "element is not visible": "the element is not visible",
        "element is not editable": "the element cannot be edited",
        "did not find some options": "there is no option with that label",
        "not a <select>": "this is not a drop-down list; click it instead",
        "is not an <input>": "text cannot be typed into this element",
        "ERR_NAME_NOT_RESOLVED": "there is no website at this address; check the spelling",
        "ERR_INTERNET_DISCONNECTED": "this computer is not online",
        "ERR_CONNECTION_REFUSED": "the website refused the connection",
        "ERR_CERT": "the website's security certificate is not valid",
        "TIMED_OUT": "the website did not answer in time",
        "Timeout": "the action timed out",
    }
    for sign, reason in reasons.items():
        if sign in text:
            return reason
    # Anything else: keep only the first line of the error.
    first_line = text.strip().split("\n")[0]
    return re.sub(r"^\w+\.\w+: ", "", first_line)[:200] or "the browser could not do that"


# The words around a button, such as the product's name and price. Null if other buttons there read the same,
# because then it is not clear which item this one is for. The order of the words is ignored.
ITEM_JS = """button => {
    const own = button.innerText.trim(), same = 'button, a, [role=button], input[type=submit]';
    for (let box = button.parentElement; box && box !== document.body; box = box.parentElement) {
        const twins = [...box.querySelectorAll(same)].filter(other => other.innerText.trim() === own);
        if (twins.length > 1) return null;
        const words = box.innerText.replace(own, ' ').split(/\\s+/).filter(Boolean);
        if (words.length) return words.sort().join(' ').slice(0, 200);
    }
    return null;
}"""


class Browser:
    """A fresh browser for one task. Use with "async with" so it is always closed."""

    def __init__(self, vault: SecretVault, policy: SitePolicy, headless: bool = True, *,
                 compact_outline: bool = False, block_media: bool = False, cdp_url: str = "") -> None:
        """Store the safety objects; the browser itself starts later."""
        self.vault = vault
        self.policy = policy
        self.headless = headless
        vault.bind(policy.start_url)  # passwords in the task are meant for the task's site
        self.compact_outline = compact_outline
        self.block_media = block_media
        self.cdp_url = cdp_url
        self.page = None
        # Things that are filled in while the browser runs.
        self._playwright = self._browser = self._context = None
        self._known_pages: set = set()
        self._loading: set = set()  # main page navigations still in progress
        self._blocked: str | None = None
        self._dialog: str | None = None
        self._password_site: str | None = None  # where a password was about to go without permission
        self._accept_dialog = False
        self._last_seen: tuple[str, str] | None = None  # address and text at the last reading

    async def __aenter__(self) -> Self:
        """Start Chromium and attach the guards to it."""
        try:
            # Launch a fresh browser with no saved logins.
            self._playwright = await async_playwright().start()
            chromium = self._playwright.chromium
            # Either start a browser here, or use one that is already running somewhere else.
            if self.cdp_url:
                self._browser = await chromium.connect_over_cdp(self.cdp_url)
            else:
                self._browser = await chromium.launch(headless=self.headless)
            self._context = await self._browser.new_context(
                viewport={"width": 1280, "height": 800}, accept_downloads=False, service_workers="block"
            )
            # Watch every request, loading page and popup question.
            self._context.set_default_timeout(ACTION_TIMEOUT)
            await self._context.route("**/*", self._route)
            await self._context.route_web_socket(self._private_socket, lambda socket: socket.close())
            self._context.on("request", self._on_request)
            self._context.on("requestfinished", self._loading.discard)
            self._context.on("requestfailed", self._loading.discard)
            self._context.on("dialog", self._on_dialog)
            self.page = await self._context.new_page()
            self._known_pages = {self.page}
        except BaseException:
            await self.__aexit__(None, None, None)
            raise
        return self

    async def __aexit__(self, *exc_info) -> None:
        """Close the browser, even if the task failed."""
        # The task's own tabs and cookies go first, because a remote browser keeps running.
        for close in (self._context and self._context.close, self._browser and self._browser.close,
                      self._playwright and self._playwright.stop):
            if close:
                try:
                    await close()
                except PlaywrightError:
                    pass

    # --- guarding which sites are visited ---

    @staticmethod
    def _is_page_navigation(request) -> bool:
        """Is this a whole page (or new tab) moving, not a frame, picture or script?"""
        if not request.is_navigation_request():
            return False
        try:
            return request.frame.parent_frame is None
        except PlaywrightError:  # a new tab's first request has no frame yet
            return True

    def _readable(self, url: str) -> bool:
        """May the agent look at a page with this address?"""
        return url.startswith(("about:", "chrome-error:")) or self.policy.allows(url)

    def _note_blocked(self, url: str) -> None:
        """Remember which site was refused, to report it after the action."""
        self._blocked = urlsplit(url).hostname or url.split(":")[0]

    async def _route(self, route) -> None:
        """Stop a page request before it leaves, if it goes to another site."""
        request = route.request
        try:
            if self._is_page_navigation(request) and not self.policy.allows(request.url):
                self._note_blocked(request.url)
                await route.abort("aborted")  # "aborted" leaves the current page in place
            elif request.url.startswith("http") and is_private(request.url) and not self.policy.allows(request.url):
                await route.abort()  # a page must not use the agent to look inside the local network
            elif self.vault.contains_secret(request.post_data or ""):
                # A form inside a frame must not carry a password to another site either.
                if request.is_navigation_request() and not self.policy.allows(request.url):
                    self._note_blocked(request.url)
                    await route.abort("aborted")
                else:
                    await self._send_login(route)
            elif self.block_media and request.resource_type in ("image", "media", "font"):
                await route.abort()
            else:
                await route.continue_()
        except PlaywrightError:
            # The site did not answer, or the page closed while the request was waiting.
            try:
                await route.abort()
            except PlaywrightError:
                pass

    async def _send_login(self, route) -> None:
        """Send a form with a password, and stop if the answer forwards it to another site."""
        url = route.request.url
        response = await route.fetch(max_redirects=0, timeout=LOAD_TIMEOUT)
        # 307 and 308 say "send the same form, password included, to this new address". Check each one.
        for _ in range(MAX_FORWARDS):
            if response.status not in (307, 308):
                break
            url = urljoin(url, response.headers.get("location", ""))
            if not self.policy.allows(url):
                self._note_blocked(url)
                await route.abort("aborted")
                return
            response = await route.fetch(url=url, max_redirects=0, timeout=LOAD_TIMEOUT)
        else:
            await route.abort()  # it never stopped forwarding
            return
        # After forwarding, a relative next address must be read from the last page, not the first.
        if url != route.request.url and response.headers.get("location"):
            target = urljoin(url, response.headers["location"])
            await route.fulfill(response=response, headers={**response.headers, "location": target})
        else:
            await route.fulfill(response=response)

    def _private_socket(self, url: str) -> bool:
        """Is this a live connection (WebSocket) into the local network that the task did not name?"""
        address = re.sub(r"^ws", "http", url)
        return is_private(address) and not self.policy.allows(address)

    def _private_frames(self) -> list:
        """Frames that ended up showing something from the local network."""
        return [frame for frame in self.page.frames[1:] if frame.url.startswith("http")
                and is_private(frame.url) and not self.policy.allows(frame.url)]

    def _on_request(self, request) -> None:
        """Keep track of pages that are still loading."""
        if self._is_page_navigation(request):
            self._loading.add(request)
            # Redirects do not pass through _route, so note off-site ones here.
            if request.redirected_from and not self.policy.allows(request.url):
                self._note_blocked(request.url)

    async def _on_dialog(self, dialog) -> None:
        """Answer a confirm() or alert() box: cancel unless accepting was allowed."""
        self._dialog = dialog.message
        try:
            await (dialog.accept() if self._accept_dialog else dialog.dismiss())
        except PlaywrightError:
            pass

    async def _tidy(self) -> None:
        """Deal with new tabs, and leave any page on a site that is not allowed."""
        # New tabs: switch to allowed ones and close the others.
        for page in self._context.pages:
            if page in self._known_pages:
                continue
            self._known_pages.add(page)
            try:
                await page.wait_for_url(lambda url: url != "about:blank", timeout=3000,
                                        wait_until="domcontentloaded")
            except PlaywrightError:
                pass
            if self.policy.allows(page.url):
                self.page = page
            else:
                if not self._readable(page.url):
                    self._note_blocked(page.url)
                await page.close()
        # If our tab was closed, move to another one.
        if self.page.is_closed():
            open_pages = self._context.pages
            self.page = open_pages[-1] if open_pages else await self._context.new_page()
            self._known_pages.add(self.page)
        # If we ended up on another site, go back or blank the page.
        if not self._readable(self.page.url):  # an off-site redirect got through
            self._note_blocked(self.page.url)
            try:
                await self.page.go_back(wait_until="domcontentloaded")
            except PlaywrightError:
                pass
            if not self._readable(self.page.url):
                await self.page.goto("about:blank")
        # A frame can be redirected into the local network, which _route does not see. Remove it.
        for frame in self._private_frames():
            await (await frame.frame_element()).evaluate("frame => frame.remove()")

    # --- reading the page ---

    async def _visible_text(self) -> str:
        """The text a person can see, from the page and its frames."""
        parts = []
        for frame in self.page.frames:
            main = frame == self.page.main_frame
            try:
                if not main and not await (await frame.frame_element()).is_visible():
                    continue
                parts.append(await asyncio.wait_for(frame.evaluate(VISIBLE_TEXT_JS), 3))
            except BROWSER_ERRORS:
                if main:
                    raise
        return "\n".join(part for part in parts if part)

    async def _read(self) -> tuple[str, str, str, str]:
        """One raw reading: address, title, outline, visible text. Nothing here is masked yet."""
        await self._tidy()
        # Take all four readings of the page.
        url = self.page.url
        outline = await self.page.aria_snapshot(mode="ai", timeout=ACTION_TIMEOUT)
        text = await self._visible_text()
        title = await asyncio.wait_for(self.page.title(), 3)
        if self.page.url != url:
            raise PlaywrightError("the page moved while it was being read")
        if self._private_frames():
            raise PlaywrightError("a frame from the local network appeared while reading")
        return url, title, outline, text

    async def perceive(self) -> PageView:
        """Read the page once two readings in a row match, or after 2 seconds."""
        started = time.monotonic()
        previous = None
        # Keep reading until the page stops changing.
        while True:
            try:
                reading = await self._read()
            except BROWSER_ERRORS:
                reading = None  # usually a navigation in the middle of the read
            waited = time.monotonic() - started
            # Stop when two readings match or time is up.
            if reading:
                same = re.sub(r"\d", "", "\0".join(reading))  # so a ticking clock can settle
                if same == previous or waited >= SETTLE_SECONDS:
                    break
                previous = same
            elif waited >= SETTLE_SECONDS + 3:
                url = self.page.url if self._readable(self.page.url) else ""
                return PageView(url=self.vault.mask(url), title="", text="",
                                outline="(the page could not be read; wait and try again)")
            await asyncio.sleep(0.25)
        return await self._build_view(*reading)

    async def _password_values(self) -> set[str]:
        """What is typed in every password box, so it can be hidden."""
        values: set[str] = set()
        for frame in self.page.frames:
            try:
                values.update(await frame.locator(PASSWORD_CSS).evaluate_all(PASSWORD_VALUES_JS))
            except PlaywrightError:
                pass  # boxes we cannot check are blanked anyway
        values.discard("")
        return values

    async def _box_facts(self, ref: str) -> FieldInfo:
        """Ask the page whether a box is a password box or part of a login form."""
        try:
            facts = await self.page.get_by_ref(ref).evaluate(BOX_FACTS_JS, timeout=1000)
            return FieldInfo(**facts)
        except BROWSER_ERRORS:  # cannot tell, so take the careful answer
            return FieldInfo(is_password=True, in_password_form=True)

    async def _build_view(self, url: str, title: str, outline: str, text: str) -> PageView:
        """Hide passwords and cut a very long outline."""
        # Remember this reading, then check every text box on the page.
        self._last_seen = (url, text)
        values = await self._password_values()
        _, boxes = _refs_and_boxes(outline)
        boxes = sorted(boxes)
        facts = dict(zip(boxes, await asyncio.gather(*map(self._box_facts, boxes)), strict=True))
        # Hide passwords, then shorten at a line break if too long.
        outline = self.vault.mask(_blank_passwords(outline, facts, values))
        if self.compact_outline:
            outline = compact(outline)
        trimmed = len(outline) > OUTLINE_LIMIT
        if trimmed:
            outline = outline[: max(outline.rfind("\n", 0, OUTLINE_LIMIT + 1), 0)]
        # Pack it up, listing only the IDs that survived the shortening.
        refs, _ = _refs_and_boxes(outline)
        return PageView(
            url=self.vault.mask(url), title=self.vault.mask(title), outline=outline,
            text=self.vault.mask(text), refs=refs, trimmed=trimmed,
            fields={ref: info for ref, info in facts.items() if ref in refs},
        )

    async def screenshot(self) -> bytes:
        """A PNG of the visible page with password boxes covered. Empty if it cannot be taken."""
        try:
            await self._tidy()  # never photograph a site that is not allowed
            covered = [frame.locator(PASSWORD_CSS) for frame in self.page.frames]
            # Some pages print the password as plain text, so cover that too.
            covered += [frame.get_by_text(secret) for frame in self.page.frames
                        for secret in self.vault.long_secrets()]
            return await self.page.screenshot(type="png", mask=covered, timeout=10000)
        except BROWSER_ERRORS:
            return b""

    async def item_around(self, ref: str) -> str | None:
        """What a button belongs to, such as one product in a list. None if that is not clear."""
        try:
            item = await self.page.get_by_ref(ref).evaluate(ITEM_JS, timeout=1000)
        except BROWSER_ERRORS:
            return None
        return self.vault.mask(item) if item else None

    # --- acting ---

    async def act(self, action: Action, accept_dialog: bool = False) -> ActResult:
        """Do one action. Page problems come back as a message, not an exception."""
        # Do the action, turning page errors into a message.
        self._dialog = self._password_site = None
        self._accept_dialog = accept_dialog
        value_now = None
        try:
            ok, message, value_now = await self._perform(action)
        except BROWSER_ERRORS as error:
            ok, message = False, _explain(error)
        try:
            # Let the page react before reporting.
            # Typing rarely starts a navigation, so it needs a shorter pause than a click.
            await self._after_action(0.05 if action.action == "fill" else 0.3)
        except BROWSER_ERRORS:
            pass  # perceive will look again
        finally:
            self._accept_dialog = False
        # Report a refused site, and hide passwords in the reply.
        blocked, self._blocked = self._blocked, None
        if blocked:
            ok, message = False, f"blocked: this step leads to {blocked}, which is not an allowed site"
        return ActResult(
            ok=ok, message=self.vault.mask(message), value_now=value_now, blocked_site=blocked,
            password_site=self._password_site,
            dialog=None if self._dialog is None else self.vault.mask(self._dialog),
        )

    async def _after_action(self, pause: float) -> None:
        """Give a navigation or new tab a moment to happen, then check where we are."""
        started = time.monotonic()
        await asyncio.sleep(pause)
        while self._loading and time.monotonic() - started < ACTION_TIMEOUT / 1000:
            await asyncio.sleep(0.1)
        self._loading.clear()
        await self._tidy()
        await self.page.wait_for_load_state("domcontentloaded", timeout=ACTION_TIMEOUT)

    async def _perform(self, action: Action) -> tuple[bool, str, str | None]:
        """Carry out the action. Gives back (worked, message, value read from the box)."""
        name, text = action.action, action.text or ""
        # Actions on the page as a whole.
        if name == "goto":
            if not self.policy.allows(action.url or ""):
                self._note_blocked(action.url or "")
                return False, "", None
            await self.page.goto(action.url, wait_until="domcontentloaded", timeout=LOAD_TIMEOUT)
            return True, "", None
        if name == "back":
            before = self.page.url
            response = await self.page.go_back(wait_until="domcontentloaded", timeout=LOAD_TIMEOUT)
            if response is None and self.page.url == before:
                return False, "there is no page to go back to", None
            return True, "", None
        if name == "scroll":
            await self.page.mouse.move(640, 400)
            await self.page.mouse.wheel(0, -600 if text == "up" else 600)
            return True, "", None
        if name == "wait":
            return True, await self._wait_for_change(), None
        if name == "press" and not action.ref:
            await self.page.keyboard.press(text)
            return True, "", None
        if name not in ("click", "fill", "select", "press"):
            return False, f"the browser does not handle {name}", None

        # Actions on one element: first make sure it still exists.
        element = self.page.get_by_ref(action.ref or "")
        try:
            found = await element.count()
        except PlaywrightError:  # the ID points into a frame that no longer exists
            found = 0
        if not found:
            return False, "that element is no longer on the page", None
        # Then click, press, choose from a list, or type.
        if name == "click":
            await element.click()
        elif name == "press":
            await element.press(text)
        elif name == "select":
            await element.select_option(label=text)
            chosen = await element.evaluate("box => box.selectedOptions[0]?.label ?? ''")
            return True, "", self.vault.mask(chosen)
        else:
            return await self._fill(element, text)
        return True, "", None

    async def _fill(self, element, text: str) -> tuple[bool, str, str | None]:
        """Type into a box (putting the real password in now) and read it back, masked."""
        facts = await element.evaluate(BOX_FACTS_JS)
        # check_action has ruled already; this catches a box it could not see, such as behind a label.
        if facts["is_password"] or facts["in_password_form"]:
            if not self.vault.user_supplied(text):
                return False, "only values the user gave may be typed into a login or password form", None
            # The box may sit in a frame that belongs to another site.
            owner = await self._owner_url(element)
            if not self.policy.allows(owner):
                self._note_blocked(owner)
                return False, "", None
            if not self.vault.may_type_on(text, owner):
                parts = urlsplit(owner)
                insecure = " (not a secure https address)" if parts.scheme != "https" else ""
                self._password_site = f"{parts.hostname}{insecure}"
                return False, f"this password was not given for {self._password_site}", None
        elif PLACEHOLDER.search(text):
            return False, "a password may only be typed into a login or password form", None
        # Type the value.
        await element.fill(self.vault.resolve(text))
        # Read back what the box now holds.
        try:
            try:
                typed = await element.input_value(timeout=1000)
            except PlaywrightError:  # an editable area rather than an input
                typed = await element.inner_text(timeout=1000)
        except PlaywrightError:
            return True, "", None  # the box went away as soon as it was filled
        # Never send a password back.
        if facts["is_password"] and typed and not self.vault.is_secret(typed):
            return True, "", "(hidden)"
        return True, "", self.vault.mask(typed)

    async def _owner_url(self, element) -> str:
        """The address of the page or frame that a box really belongs to."""
        handle = await element.element_handle(timeout=ACTION_TIMEOUT)
        frame = await handle.owner_frame()
        # Frames without an address of their own belong to the page around them.
        while frame and frame.parent_frame and frame.url.startswith("about:"):
            frame = frame.parent_frame
        return frame.url if frame else ""

    async def _wait_for_change(self) -> str:
        """Watch the page until its address or visible text differs from the last reading."""
        before = self._last_seen
        started = time.monotonic()
        while time.monotonic() - started < WAIT_SECONDS:
            try:
                now = (self.page.url, await self._visible_text())
            except BROWSER_ERRORS:
                return "the page changed"
            before = before or now
            if now != before:
                return "the page changed"
            await asyncio.sleep(0.5)
        return f"nothing changed in {WAIT_SECONDS:.0f} seconds"
