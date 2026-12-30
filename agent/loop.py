"""The main loop: read the page, choose a step, check it, do it, see what changed.

No Playwright here. The browser is only used through agent/browser.py.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import Counter
from urllib.parse import urlsplit

from agent.browser import OUTLINE_LINE, REF, Browser
from agent.config import Settings
from agent.llm import LLM, LLMError
from agent.memory import Memory, does_something
from agent.models import Action, ActResult, FinishLine, Outcome, PageView, Plan, Result, Step, UserChannel
from agent.prompts import finish_line_messages, plan_messages
from agent.report import RunReport
from agent.safety import (
    SecretVault,
    SitePolicy,
    check_action,
    find_passwords,
    normalise_url,
    passwords_in_reply,
)
from agent.verifier import check_choice, check_evidence, choice_facts, judge

log = logging.getLogger(__name__)

MAX_TASK = 4000  # characters, about one full Telegram message

# How often something may be repeated before the loop steps in.
MAX_SAME_ON_PAGE = 2      # same action while the page has not changed
MAX_SAME_AT_ADDRESS = 6   # same action at one address, for pages that change by themselves
MAX_STUCK = 6             # steps in a row that achieved nothing
ESCALATE_AFTER = 2        # useless steps before a stronger model takes over
MAX_BLOCKED_ASKS = 3      # times the agent may ask for help after being blocked

APPROVE, DECLINE = "Approve", "Decline"

# Button names that usually place an order or send something for good.
FINAL_WORDS = re.compile(
    r"\b((?:place|complete|confirm|submit) (?:the |my |your )?(?:order|purchase|payment|booking)|order now|buy now|"
    r"pay|purchase|finish|submit|send|confirm|book now|reserve|subscribe|transfer|donate)\b|\"order\"",
    re.IGNORECASE,
)
# Button names that destroy something, which a task to order or send does not cover.
DESTRUCTIVE = re.compile(r"\b(delete|deactivate|unsubscribe|close (?:my |your |the )?account)\b", re.IGNORECASE)
# Replies that mean "I cannot help".
YES_WORDS = re.compile(r"\s*(yes|yeah|yep|y|ok|okay|sure|approve|go ahead|please do)[\s.!]*", re.IGNORECASE)
QUOTED = re.compile(r"[\"\u201c]([^\"\u201c\u201d\n]{1,100})[\"\u201d]")
NO_WORDS = re.compile(r"\s*(no|nope|stop|cancel|decline|i can'?t|cannot|don'?t have.*)\b[\s.!]*", re.IGNORECASE)


class Stop(Exception):
    """Ends the task with a final result."""

    def __init__(self, outcome: Outcome, summary: str, action: Action | None = None) -> None:
        super().__init__(summary)
        self.outcome = outcome
        self.summary = summary
        self.action = action


async def run_task(task: str, channel: UserChannel, settings: Settings, llm=None) -> Result:
    """Do one task from start to finish and always return an honest result."""
    return await TaskRun(task, channel, settings, llm).run()


def make_action(name: str, reason: str, **fields) -> Action:
    """Build an action in code, leaving unused fields empty."""
    empty = dict.fromkeys(("ref", "text", "url", "question", "answer", "quote", "compared"))
    return Action(action=name, reason=reason, **{**empty, **fields})


def label_of(view: PageView, ref: str | None) -> str:
    """Turn an element ID into words, such as: button "Login"."""
    if not ref:
        return ""
    for line in view.outline.splitlines():
        # Only the real ID counts, not one that the page wrote inside a name.
        match = OUTLINE_LINE.match(line)
        found = match and REF.search(match["attrs"])
        if found and found[1] == ref:
            return (line[: match.start("attrs")] + line[match.end("attrs") :]).strip(" -:'")[:120]
    return ""


def content_of(view: PageView) -> tuple[str, str, str]:
    """What the page shows, ignoring which element has the cursor."""
    return view.url, view.outline.replace(" [active]", ""), view.text


class TaskRun:
    """Everything the loop remembers during one task."""

    def __init__(self, task: str, channel: UserChannel, settings: Settings, llm=None) -> None:
        self.channel = channel
        self.settings = settings
        self.llm = llm
        # The model only ever sees the masked task.
        self.vault = SecretVault(task)
        self.task = self.vault.mask(task)
        self.memory = Memory(self.task)
        self.report = RunReport(settings.runs_dir, task, self.vault)
        self.browser: Browser | None = None
        self.policy: SitePolicy | None = None
        self.finish: FinishLine | None = None
        self.start_url = ""
        self.address = ""  # the page the agent is on
        self.finishing: asyncio.Task | None = None
        # What has happened so far.
        self.steps: list[Step] = []
        self.notes: list[str] = []
        self.seen_text: list[str] = []
        self.declined_sites: set[str] = set()
        self.own_words: list[str] = []
        # Counters that stop the agent going round in circles.
        self.same_on_page: Counter = Counter()
        self.same_at_address: Counter = Counter()
        self.stuck = 0
        self.rejected_done = 0
        self.rejected_blocked = 0
        self.blocked_asks = 0
        # The clock leaves out time spent waiting for the user.
        self.started = time.monotonic()
        self.waited = 0.0

    # --- running the whole task ---

    async def run(self) -> Result:
        """Run the task and turn every possible ending into a result."""
        try:
            stop = await self._run_until_stop()
        except LLMError as error:
            stop = Stop(Outcome.FAILED, f"{error}.")
        except asyncio.CancelledError:
            # The user pressed stop: save the report, then let the cancel continue.
            self._save(Stop(Outcome.FAILED, "Stopped by the user."))
            raise
        except Exception as error:
            # Unexpected bug: show a plain sentence, never a stack trace.
            log.debug("task failed", exc_info=True)
            stop = Stop(Outcome.FAILED, f"Something unexpected went wrong ({type(error).__name__}).")
        return self._save(stop)

    async def _run_until_stop(self) -> Stop:
        """Prepare, open the browser, and take steps until something ends the task."""
        try:
            await self._prepare()
            async with Browser(
                self.vault, self.policy, self.settings.headless, compact_outline=self.settings.compact_outline,
                block_media=self.settings.block_media, cdp_url=self.settings.browser_cdp_url,
            ) as self.browser:
                try:
                    await self._open_site()
                    self.finish = self.finish or await self.finishing
                    await self._take_steps()
                except (Stop, LLMError):
                    # Send one last picture before the browser closes.
                    await self._show(await self.browser.screenshot(), "Final page")
                    raise
        except Stop as stop:
            return stop
        finally:
            if self.finishing:
                self.finishing.cancel()  # does nothing if it has already ended
        raise AssertionError("the step loop only ends with Stop")

    def _save(self, stop: Stop) -> Result:
        """Build the result and write the report."""
        claim = stop.action
        result = Result(
            outcome=stop.outcome,
            summary=self.vault.mask(stop.summary),
            answer=self.vault.mask(claim.answer) if claim and claim.answer else None,
            evidence=self.vault.mask(claim.quote) if claim and claim.quote else None,
            steps=len(self.steps),
            seconds=round(self._elapsed(), 1),
            cost_usd=self.llm.cost_usd if self.llm else 0.0,
            model=self._models_used(),
            report_dir=str(self.report.path),
        )
        self.report.finish(result)
        return result

    def _models_used(self) -> str:
        """Name the models, so a report shows who planned and who judged."""
        names = [self.settings.model]
        if getattr(self.llm, "escalated", False):
            names.append(f"{self.settings.fallback_model} (took over)")
        if self.settings.judge_model and self.settings.judge_model != self.settings.model:
            names.append(f"{self.settings.judge_model} (judge)")
        return ", ".join(names)

    # --- limits ---

    def _elapsed(self) -> float:
        """Seconds of work so far, without time spent waiting for the user."""
        return time.monotonic() - self.started - self.waited

    async def _in_time(self, work):
        """Wait for the model or the browser, but never past the time limit."""
        left = self.settings.max_seconds - self._elapsed()
        try:
            async with asyncio.timeout(max(left, 0)):
                return await work
        except TimeoutError:
            raise self._out_of_time() from None

    def _out_of_time(self) -> Stop:
        """The result used when time is up."""
        return Stop(Outcome.FAILED, f"Ran out of time ({self.settings.max_seconds} seconds).")

    def _check_limits(self) -> None:
        """End the task when it has used its time or steps, or is getting nowhere."""
        if self._elapsed() >= self.settings.max_seconds:
            raise self._out_of_time()
        if len(self.steps) >= self.settings.max_steps:
            raise Stop(Outcome.FAILED, f"Ran out of steps ({self.settings.max_steps}).")
        if self.stuck >= MAX_STUCK:
            raise Stop(Outcome.FAILED, f"Ran out of ideas: the last {self.stuck} steps achieved nothing.")

    # --- talking to the user ---

    async def _tell(self, text: str) -> None:
        """Send progress. A chat problem must never stop the task."""
        try:
            await self.channel.progress(self.vault.mask(text))
        except Exception:  # noqa: BLE001
            log.warning("could not send progress")

    async def _show(self, png: bytes, caption: str) -> None:
        """Send a screenshot. A chat problem must never stop the task."""
        if not png:
            return
        try:
            await self.channel.screenshot(png, self.vault.mask(caption))
        except Exception:  # noqa: BLE001
            log.warning("could not send a screenshot")

    async def _ask(self, question: str, options: list[str] | None = None) -> str | None:
        """Ask the user, with a screenshot, and do not count the waiting time."""
        if self.browser:
            await self._show(await self.browser.screenshot(), "The page I am asking about")
        asked_at = time.monotonic()
        try:
            reply = await self.channel.ask(self.vault.mask(question), options)
        except Exception:  # noqa: BLE001
            log.warning("could not ask the user")
            reply = None
        finally:
            # Also when the user stops the task instead of answering.
            self.waited += time.monotonic() - asked_at
        return reply.strip() if reply and reply.strip() else None

    async def _approve(self, question: str) -> bool:
        """Ask a yes or no question with buttons. No answer means no."""
        reply = await self._ask(question, [APPROVE, DECLINE])
        return reply is not None and reply.casefold() in (APPROVE.casefold(), "yes", "y", "ok")

    def _remember_reply(self, question: str, reply: str) -> None:
        """Store a reply, hide any password in it, and pass the rest to the model."""
        hidden = passwords_in_reply(question, reply)
        self.vault.add_user_text(reply)
        for password in hidden:
            self.vault.add_user_text(password, is_password=True)
        # A plain "yes" agrees to the values quoted in the question, such as: retry with "tomsmith"?
        if YES_WORDS.fullmatch(reply):
            passwords = find_passwords(question)
            for value in QUOTED.findall(question):
                self.vault.add_user_text(value, is_password=value in passwords)
        # A password in a reply is meant for the site the agent was on when it asked.
        self.vault.bind(self.address if self.policy.allows(self.address) else self.start_url)
        # The question itself stays in the step log, because it may repeat page text.
        self.notes.append(f"The user replied to your question: {self.vault.mask(reply)}")

    async def _approve_site(self, url_or_host: str) -> bool:
        """Ask once before visiting a site outside the task."""
        host = urlsplit(url_or_host).hostname or url_or_host
        if host in self.declined_sites:
            return False
        question = (f"The next step leads to another site: {host}. Allow it? "
                    "I will ask again before using a password there.")
        if await self._approve(question):
            self.policy.approve(url_or_host)
            return True
        self.declined_sites.add(host)
        return False

    # --- getting ready ---

    async def _prepare(self) -> None:
        """Check the task, connect the model, write the finish line, and settle on the website."""
        if not self.task.strip():
            raise Stop(Outcome.FAILED, "The task is empty. Tell me what to do and on which website.")
        if len(self.task) > MAX_TASK:
            raise Stop(Outcome.FAILED, f"The task is too long. Please keep it under {MAX_TASK} characters.")
        self.llm = self.llm or LLM(self.settings)
        await self._tell("Reading the task")
        self.finishing = asyncio.create_task(
            self._in_time(self.llm.ask(finish_line_messages(self.task), FinishLine)))
        # One clear address in the task: open it now, while the model is still writing the finish line.
        addresses = set(re.findall(r"https?://[^\s,;'\"<>()]+", self.task))
        if len(addresses) == 1:
            self.start_url = self._url_from_task(addresses.pop().rstrip(".?!:")) or ""
        if not self.start_url:
            self.finish = await self.finishing
            self.start_url = self._url_from_task(self.finish.start_url) or await self._ask_for_url()
        self.policy = SitePolicy(self.start_url)

    def _url_from_task(self, url: str | None) -> str | None:
        """Accept the model's address only if the task really mentions that site."""
        try:
            clean = normalise_url(url or "")
        except ValueError:
            return None
        host = urlsplit(clean).hostname.removeprefix("www.")
        return clean if re.search(rf"(?<![\w-]){re.escape(host)}(?![\w-])", self.task.casefold()) else None

    async def _ask_for_url(self) -> str:
        """Ask which website to use, twice at most."""
        for _ in range(2):
            reply = await self._ask("Which website should I use? Please send its full address.")
            if reply is None:
                break
            try:
                return normalise_url(reply)
            except ValueError:
                continue
        raise Stop(Outcome.BLOCKED, "I need a website address to start.")

    async def _open_site(self) -> None:
        """Open the start page, with one retry."""
        action = make_action("goto", "Open the website", url=self.start_url)
        for _ in range(2):
            await self._tell(f"Opening {self.start_url}")
            result = await self.browser.act(action)
            # The site may send us to another address, which needs approval.
            if result.blocked_site and await self._approve_site(result.blocked_site):
                result = await self.browser.act(action)
            view = await self._look_at_page()
            await self._record(action, result.ok, result.ok, result.message, view)
            if result.ok:
                return
        raise Stop(Outcome.FAILED, f"The website could not be opened: {result.message}")

    # --- the loop itself ---

    async def _look_at_page(self) -> PageView:
        """Read the page and remember its text as possible evidence."""
        view = await self._in_time(self.browser.perceive())
        self.address = view.url
        if view.text and view.text not in self.seen_text:
            self.seen_text.append(view.text)
        self.memory.saw(view)
        return view

    async def _take_steps(self) -> None:
        """Perceive, plan, check, act and verify until the task ends."""
        view = await self._look_at_page()
        png: bytes | None = None
        queue: list[tuple[Action, str]] = []
        while True:
            self._check_limits()
            # A struggling cheap model hands over to the fallback model, if there is one.
            if self.stuck >= ESCALATE_AFTER or self.rejected_done:
                self.llm.escalate()
            # Plan: the model picks the next action, or a few for the same form.
            if not queue:
                messages = plan_messages(self.task, self.finish, self.steps, view, self.notes, png,
                                         self.settings.actions_per_call, self.memory.facts(view))
                plan = await self._in_time(self.llm.ask(messages, Plan))
                queue = self._usable_together(plan.actions, view)
                png = None
            action, label = queue.pop(0)
            # A planned action is dropped if its element is no longer what the model saw.
            if label_of(view, action.ref) != label:
                queue.clear()
                continue
            # Before the user is interrupted, a stronger model gets to look, if there is one.
            if action.action in ("ask_user", "blocked") and self._hand_over():
                queue.clear()
                continue
            address = view.url
            await self._tell(f"Step {len(self.steps) + 1}: {action.reason}")
            # Some actions are handled here, and the rest go to the browser.
            if action.action == "done":
                view = await self._handle_done(action)
            elif action.action == "blocked":
                view = await self._handle_blocked(action)
            elif action.action == "ask_user":
                await self._handle_question(action, view)
            elif action.action == "look":
                png = await self._handle_look(action, view)
            else:
                view = await self._handle_browser_action(action, view)
            # Anything unexpected means the rest of the plan is out of date.
            if not self.steps[-1].ok or view.url != address:
                queue.clear()

    def _hand_over(self) -> bool:
        """Switch to the fallback model once. False if there is none or it is already in use."""
        if not self.settings.fallback_model or self.llm.escalated:
            return False
        self.llm.escalate()
        return self.llm.escalated

    def _usable_together(self, actions: list[Action], view: PageView) -> list[tuple[Action, str]]:
        """Keep the first action, plus the fills and one ordinary click that may follow a fill."""
        kept: list[tuple[Action, str]] = []
        for action in actions[: self.settings.actions_per_call]:
            label = label_of(view, action.ref)
            filling = action.action in ("fill", "select")
            # A final button is planned separately, after the model has seen what was typed.
            safe_click = action.action == "click" and not (FINAL_WORDS.search(label) or DESTRUCTIVE.search(label))
            if kept and not filling and not safe_click:
                break
            kept.append((action, label))
            if not filling:
                break
        return kept

    async def _record(self, action: Action, ok: bool, changed: bool, note: str, view: PageView,
                      seconds: float = 0.0) -> None:
        """Save one step, with a picture if the page changed."""
        step = Step(number=len(self.steps) + 1, action=action, ok=ok, changed=changed,
                    note=self.vault.mask(note), url=view.url, seconds=round(seconds, 1))
        png = b""
        if changed or action.action in ("done", "blocked"):
            png = await self.browser.screenshot()
        self.steps.append(step)
        self.report.add_step(step, png)
        if changed:
            await self._show(png, f"Step {step.number}: {action.reason}")

    async def _refuse(self, action: Action, why: str, view: PageView) -> None:
        """Record an action that code did not allow, so the model can choose another."""
        self.stuck += 1
        await self._record(action, False, False, f"refused: {why}", view)

    def _repeated(self, action: Action, view: PageView) -> str | None:
        """Count this action and say so if it keeps being repeated."""
        what = (action.action, label_of(view, action.ref) or action.ref, action.text, action.url, action.question)
        page = re.sub(r"\d", "", "".join(content_of(view)))
        self.same_on_page[(what, page)] += 1
        self.same_at_address[(what, view.url)] += 1
        if self.same_on_page[(what, page)] > MAX_SAME_ON_PAGE:
            return "you already tried this and the page did not change; try something else"
        if self.same_at_address[(what, view.url)] > MAX_SAME_AT_ADDRESS:
            return "you have done this many times here; try something else"
        return None

    async def _handle_browser_action(self, action: Action, view: PageView) -> PageView:
        """Check one browser action, do it, and record what changed."""
        # Another site needs the user's approval before anything else.
        if action.action == "goto":
            try:
                action = action.model_copy(update={"url": normalise_url(action.url or "")})
            except ValueError:
                pass  # check_action explains what is wrong
            else:
                if not self.policy.allows(action.url):
                    await self._approve_site(action.url)

        # Code has the last word on what is allowed.
        why_not = check_action(action, view, self.vault, self.policy) or self._repeated(action, view)
        if why_not:
            await self._refuse(action, why_not, view)
            return view
        label = label_of(view, action.ref)
        item = await self.browser.item_around(action.ref) if action.ref and does_something(label) else None
        # Doing the same thing twice: first a warning to the model, then a question to the user.
        warning = self.memory.repeat_warning(action.action, label, item, action.url)
        if warning and self.memory.first_warning(warning):
            await self._refuse(action, f"{warning}. What it showed is under EARLIER PAGES, and you may quote it", view)
            return view
        if warning and not await self._approve(f"This may do something a second time: {warning}. Go ahead?"):
            await self._refuse(action, "the user did not allow doing this twice", view)
            return view
        approved = False
        if self._needs_approval(action, label, view):
            step = f"{action.action} {action.text or ''} {label}".replace("  ", " ").strip()
            if not await self._approve(f"The next step is: {step}. This may be final. Go ahead?"):
                await self._refuse(action, "the user did not allow this final step", view)
                return view
            approved = True  # for this one action only

        # Act, then read the page again to see what changed.
        started = time.monotonic()
        waited_before = self.waited
        result = await self._in_time(self.browser.act(action))
        result = await self._handle_dialog(action, label, result, approved)
        # A password is only used on another site if the user agrees to exactly that.
        if result.password_site and await self._approve(
                f"Your password was given for a different address. Type it on {result.password_site}?"):
            self.vault.allow_on(action.text or "", result.password_site.split()[0])
            result = await self._in_time(self.browser.act(action))
        note = await self._describe(label, result)
        new_view = await self._look_at_page()
        changed = content_of(new_view) != content_of(view)
        # Going back to a page it already left is a sign that a cheap model has lost track.
        if action.action in ("goto", "back") and any(step.url == new_view.url for step in self.steps):
            self.llm.escalate()
        if result.ok and changed:
            self.memory.did(action.action, label, item, view, new_view)
        seconds = time.monotonic() - started - (self.waited - waited_before)

        # Typed values do not show in the page text. The user's own values may serve as evidence,
        # but the agent must not write its own proof.
        if result.value_now:
            supplied = action.action != "fill" or self.vault.user_supplied(action.text or "")
            (self.seen_text if supplied else self.own_words).append(result.value_now)
        useful = result.ok and (changed or action.action in ("fill", "scroll"))
        self.stuck = 0 if useful else self.stuck + 1
        await self._record(action, result.ok, changed, note, new_view, seconds)
        return new_view

    def _needs_approval(self, action: Action, label: str, view: PageView) -> bool:
        """Is this a final step, such as "Place order", that the task did not ask for?"""
        pressing = action.action == "press" and action.text in ("Enter", "Space")
        if action.action != "click" and not pressing:
            return False
        # Deleting always needs approval, whatever the task says.
        if DESTRUCTIVE.search(label):
            return True
        if self.finish.final_step_requested:
            return False
        # A login form's own "Submit" button is not a final step.
        on_login_page = any(field.is_password for field in view.fields.values())
        if on_login_page and re.search(r"\bsubmit\b", label, re.IGNORECASE):
            return False
        if FINAL_WORDS.search(label):
            return True
        # Enter in a box can press the form's button, so look for a final button on the page.
        buttons = [line for line in view.outline.splitlines() if line.lstrip().startswith("- button")]
        return pressing and not on_login_page and any(FINAL_WORDS.search(line) for line in buttons)

    async def _handle_dialog(self, action: Action, label: str, result: ActResult,
                             approved: bool) -> ActResult:
        """The browser cancels pop-up questions. Repeat with "OK" only if that is allowed."""
        if not result.dialog or "?" not in result.dialog:
            return result
        # The task itself may already allow it, such as "Place order?" when it asks to order.
        # The pop-up's own words must be about that step, so an unrelated question is still asked.
        final_step = FINAL_WORDS.search(result.dialog) and not DESTRUCTIVE.search(result.dialog)
        allowed = final_step and (self.finish.final_step_requested or approved)
        if allowed or await self._approve(f'After {label or action.action}, the page asks: "{result.dialog}" Accept it?'):
            return await self.browser.act(action, accept_dialog=True)
        return result

    async def _describe(self, label: str, result: ActResult) -> str:
        """Write the step's note: which element, what went wrong, and any pop-up message."""
        parts = [label] if label else []
        if result.message:
            parts.append(result.message)
        if result.value_now is not None:
            parts.append(f'it now contains "{result.value_now}"')
        if result.dialog:
            parts.append(f'pop-up message: "{result.dialog}"')
        if result.blocked_site:
            allowed = await self._approve_site(result.blocked_site)
            parts.append("the user allowed that site, so try again" if allowed else "the user did not allow it")
        return "; ".join(parts)

    async def _handle_look(self, action: Action, view: PageView) -> bytes | None:
        """Take a screenshot for the model's next decision."""
        why_not = self._repeated(action, view)
        if why_not:
            await self._refuse(action, why_not, view)
            return None
        png = await self.browser.screenshot()
        await self._record(action, bool(png), False, "" if png else "no screenshot could be taken", view)
        return png or None

    async def _handle_question(self, action: Action, view: PageView) -> None:
        """Pass the model's question to the user and note the reply."""
        why_not = check_action(action, view, self.vault, self.policy) or self._repeated(action, view)
        if why_not:
            await self._refuse(action, why_not, view)
            return
        # Say which site is asking, because a password in the reply will be used there.
        host = urlsplit(self.address).hostname
        reply = await self._ask(f"{action.question}\n\n(Asked on: {host})" if host else action.question)
        if reply is not None:
            self._remember_reply(action.question, reply)
        note = f'the user replied: "{reply}"' if reply else "no reply"
        await self._record(action, reply is not None, False, note, view)
        if reply is None:
            raise Stop(Outcome.BLOCKED, f"I needed an answer and got no reply: {action.question}")
        self.stuck = 0

    # --- deciding the result ---

    async def _handle_done(self, action: Action) -> PageView:
        """Accept "done" only if the code check and the judge both agree."""
        view = await self._look_at_page()
        why_not = check_action(action, view, self.vault, self.policy)
        problems = [why_not] if why_not else [
            *check_evidence(action, view, self.seen_text, [text for _, text in self.memory.receipts]),
            *check_choice(self.task, action)]
        # A quote the agent typed itself proves nothing.
        quote = " ".join((action.quote or "").split()).casefold()
        if quote and any(quote in " ".join(words.split()).casefold() for words in self.own_words):
            problems.append("The quote is something you typed yourself, not proof from the site.")
        # The judge is only asked once the cheap code check has passed.
        if not problems:
            verdict = await self._in_time(
                judge(self.llm, self.task, self.finish, action, self.steps, view, self.seen_text,
                      choice_facts(self.task, action, self.seen_text), self.memory.repeats()))
            if verdict.achieved:
                await self._record(action, True, False, "accepted by the code check and the judge", view)
                raise Stop(Outcome.SUCCESS, "Done, and both checks agree.", action)
            problems = [f"the judge disagreed: {verdict.reason}"]
        # The first disagreement gets another try, and the second ends the task.
        self.rejected_done += 1
        await self._record(action, False, False, "not accepted: " + " ".join(problems), view)
        if self.rejected_done >= 2:
            raise Stop(Outcome.UNVERIFIED, "I think this is finished, but the checks do not agree: "
                       + " ".join(problems), action)
        self.notes.append('Your "done" was not accepted. The last step in the log says why. Fix that first.')
        return view

    async def _handle_blocked(self, action: Action) -> PageView:
        """Check the proof of a block, then ask the user for help."""
        view = await self._look_at_page()
        problems = check_evidence(action, view, self.seen_text)
        # Without proof the agent must look again once. A CAPTCHA picture may have no text to quote.
        if problems and self.rejected_blocked == 0:
            self.rejected_blocked += 1
            await self._record(action, False, False, "not accepted: " + " ".join(problems), view)
            return view
        await self._record(action, True, False, "blocked", view)
        needed = action.question or action.reason
        summary = f"I cannot continue. {needed}"
        if problems:
            summary += " (I could not quote text from the page that proves this.)"
            action = action.model_copy(update={"quote": None})
        # Ask for help, unless the user has already been asked enough.
        self.blocked_asks += 1
        if self.blocked_asks > MAX_BLOCKED_ASKS:
            raise Stop(Outcome.BLOCKED, summary, action)
        proof = f'The page says: "{action.quote}"\n' if action.quote else ""
        reply = await self._ask(f'I am blocked. {proof}{needed}\nReply with what I need, or "no" to end the task.')
        if reply is None or NO_WORDS.fullmatch(reply):
            raise Stop(Outcome.BLOCKED, summary, action)
        self._remember_reply(needed, reply)
        self.stuck = 0
        return view
