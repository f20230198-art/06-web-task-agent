"""The whole loop with a real browser, local pages, and a scripted fake model."""
import asyncio
import json
import re
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import agent.browser
from agent.config import Settings
from agent.llm import LLMError
from agent.loop import make_action, run_task
from agent.models import Action, FinishLine, Outcome, Plan, Verdict

PAGES = Path(__file__).parent / "pages"


class QuietHandler(SimpleHTTPRequestHandler):
    """Serves the test pages without printing each request."""

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def site():
    """Run a small local web server for the test pages."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=str(PAGES)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture
def settings(tmp_path, monkeypatch):
    """Short timeouts, and reports in a temporary folder."""
    monkeypatch.setattr(agent.browser, "ACTION_TIMEOUT", 1500)
    return Settings(runs_dir=tmp_path, max_steps=15, max_seconds=60)


class FakeModel:
    """Plays a fixed list of actions. An element is named as ("button", "Buy")."""

    def __init__(self, url, *script, achieved=True, final=True):
        self.url, self.script = url, list(script)
        self.achieved, self.final = achieved, final
        self.cost_usd = 0.0
        self.escalated = False
        self.sent = []
        self.judged = 0

    async def ask(self, messages, reply_type):
        """Answer as the finish-line writer, the judge or the planner."""
        prompt = messages[-1]["content"]
        prompt = prompt if isinstance(prompt, str) else prompt[0]["text"]
        self.sent.append(prompt)
        if reply_type is FinishLine:
            return FinishLine(success_looks_like="it worked", start_url=self.url, final_step_requested=self.final)
        if reply_type is Verdict:
            self.judged += 1
            return Verdict(reason="judge says so", achieved=self.achieved)
        # The last scripted action repeats for ever, which is how a stuck model behaves.
        step = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(step, Exception):
            raise step
        if callable(step):
            step = await step()
        # A list is a plan with several actions.
        steps = step if isinstance(step, list) else [step]
        return Plan(actions=[self.build(one, prompt) for one in steps])

    def escalate(self):
        """Count requests for a stronger model."""
        self.escalations = getattr(self, "escalations", 0) + 1
        self.escalated = True

    def build(self, step, prompt):
        """Turn one scripted step into an action, finding its element in the prompt."""
        name, target, fields = step
        if isinstance(target, tuple):
            role, label = target
            page = prompt[prompt.rindex("CURRENT PAGE:"):]
            found = re.search(rf'{role} "{label}"[^\n]*?\[ref=(\w+)\]', page) if label else re.search(
                rf"{role}[^\n]*?\[ref=(\w+)\]", page)
            assert found, f"{target} not in {page}"
            target = found[1]
        return make_action(name, f"doing {name}", ref=target, **fields)


def step(name, target=None, **fields):
    return name, target, fields


class FakeUser:
    """Records what the agent says and gives prepared replies."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.asked, self.said, self.pictures = [], [], 0

    async def progress(self, text):
        self.said.append(text)

    async def screenshot(self, png, caption):
        self.pictures += 1

    async def ask(self, question, options=None):
        self.asked.append((question, options))
        return self.replies.pop(0) if self.replies else None


def log_of(result):
    """The saved step log."""
    return json.loads((Path(result.report_dir) / "steps.json").read_text(encoding="utf-8"))["steps"]


async def test_form_task_succeeds_with_report_and_pictures(site, settings):
    url = f"{site}/steps.html"
    model = FakeModel(url, step("fill", ("textbox", "Name"), text="Asha"), step("click", ("button", "Next")),
                      step("select", ("combobox", "Colour"), text="Blue"), step("click", ("button", "Finish")),
                      step("done", answer="Saved for Asha", quote="Saved Asha, Blue"))
    user = FakeUser()
    result = await run_task(f"Fill the form at {url} with Asha and Blue and finish", user, settings, model)
    assert result.outcome is Outcome.SUCCESS, result
    assert (Path(result.report_dir) / "report.md").exists()
    assert user.pictures >= 4 and not user.asked


async def test_waits_for_slow_content(site, settings):
    url = f"{site}/delayed.html"
    model = FakeModel(url, step("click", ("button", "Start")), step("wait"),
                      step("done", answer="Hello World!", quote="Hello World!"))
    result = await run_task(f"Start the load at {url} and return the text", FakeUser(), settings, model)
    assert result.outcome is Outcome.SUCCESS, result


async def test_covered_button_reports_why_and_recovers(site, settings):
    url = f"{site}/popup.html"
    model = FakeModel(url, step("click", ("button", "Buy")), step("click", ("paragraph", None)),
                      step("done", answer="x", quote="nothing like this"))
    result = await run_task(f"Buy at {url}", FakeUser(), settings, model)
    assert "covers it" in log_of(result)[1]["note"]


async def test_false_done_is_never_success(site, settings):
    url = f"{site}/dead.html"
    model = FakeModel(url, step("done", answer="Ordered", quote="Thank you for your order"))
    result = await run_task(f"Order at {url}", FakeUser(), settings, model)
    assert result.outcome is Outcome.UNVERIFIED
    assert model.judged == 0  # the code check already caught it


async def test_judge_can_overrule_a_real_quote(site, settings):
    url = f"{site}/captcha.html"
    model = FakeModel(url, step("done", answer="Finished", quote="Please complete the CAPTCHA"), achieved=False)
    result = await run_task(f"Get past {url}", FakeUser(), settings, model)
    assert result.outcome is Outcome.UNVERIFIED and model.judged == 2


async def test_captcha_ends_as_blocked_after_asking(site, settings):
    url = f"{site}/captcha.html"
    model = FakeModel(url, step("blocked", quote="Please complete the CAPTCHA", question="Someone must solve it."))
    user = FakeUser("no")
    result = await run_task(f"Read {url}", user, settings, model)
    assert result.outcome is Outcome.BLOCKED and "CAPTCHA" in result.evidence
    assert len(user.asked) == 1


async def test_locked_account_does_not_try_another_username(site, settings):
    url = f"{site}/login.html"
    model = FakeModel(url, step("fill", ("textbox", "Username"), text="locked_user"),
                      step("fill", ("textbox", "Password"), text="{{password}}"),
                      step("click", ("button", "Login")),
                      step("fill", ("textbox", "Username"), text="standard_user"),
                      step("blocked", quote="this user has been locked out", question="Another account?"))
    result = await run_task(f"Log in at {url} as locked_user / My$ecret9", FakeUser(), settings, model)
    assert result.outcome is Outcome.BLOCKED
    assert "refused" in log_of(result)[4]["note"]
    # The real password is in no prompt and no report file.
    assert not any("My$ecret9" in prompt for prompt in model.sent)
    for file in Path(result.report_dir).glob("*.*"):
        assert b"My$ecret9" not in file.read_bytes()


async def test_dead_button_is_refused_and_then_gives_up(site, settings):
    url = f"{site}/dead.html"
    model = FakeModel(url, step("click", ("button", "Nothing")))
    result = await run_task(f"Press the button at {url}", FakeUser(), settings, model)
    assert result.outcome is Outcome.FAILED and "ideas" in result.summary
    assert "already tried" in log_of(result)[3]["note"]


async def test_password_in_a_reply_is_hidden(site, settings):
    url = f"{site}/login.html"
    model = FakeModel(url, step("ask_user", question="What is the password?"),
                      step("fill", ("textbox", "Password"), text="{{password}}"),
                      step("blocked", quote="Accepted usernames", question="Stop here"))
    result = await run_task(f"Log in at {url}", FakeUser("Hunter2secret", "no"), settings, model)
    assert log_of(result)[2]["ok"]
    assert not any("Hunter2secret" in prompt for prompt in model.sent)


async def test_other_site_needs_approval(site, settings):
    other = site.replace("127.0.0.1", "localhost") + "/captcha.html"
    script = [step("goto", url=other), step("done", answer="Seen", quote="Please complete the CAPTCHA")]
    task = f"Start at {site}/dead.html"
    user = FakeUser("Decline")
    refused = await run_task(task, user, settings, FakeModel(f"{site}/dead.html", *script))
    assert refused.outcome is Outcome.UNVERIFIED and user.asked[0][1] == ["Approve", "Decline"]
    allowed = await run_task(task, FakeUser("Approve"), settings, FakeModel(f"{site}/dead.html", *script))
    assert allowed.outcome is Outcome.SUCCESS


@pytest.mark.parametrize(("reply", "text"), [("Approve", "Ordered"), ("Decline", "Order")])
async def test_popup_question_follows_the_user(site, settings, reply, text):
    url = f"{site}/confirm.html"
    model = FakeModel(url, step("click", ("button", "Order")), step("done", answer=text, quote=f"Order {text}" if text == "Ordered" else "not there"), final=False)
    result = await run_task(f"Look at {url}", FakeUser(reply), settings, model)
    assert (result.outcome is Outcome.SUCCESS) is (reply == "Approve"), result


async def test_final_step_needs_approval_when_not_asked_for(site, settings):
    url = f"{site}/steps.html"
    model = FakeModel(url, step("click", ("button", "Next")), step("click", ("button", "Finish")),
                      step("blocked", quote="Colour Red Blue", question="Stop"), final=False)
    user = FakeUser("Decline")
    result = await run_task(f"Look at {url}", user, settings, model)
    assert "Finish" in user.asked[0][0] and "did not allow" in log_of(result)[2]["note"]


async def test_invented_address_is_not_used(site, settings):
    user = FakeUser()
    result = await run_task("Buy a pen", user, settings, FakeModel("https://made-up.example", step("wait")))
    assert result.outcome is Outcome.BLOCKED and "website" in user.asked[0][0]


async def test_step_limit(site, settings):
    settings.max_steps = 3
    url = f"{site}/dead.html"
    result = await run_task(f"Go {url}", FakeUser(), settings, FakeModel(url, step("scroll", text="down")))
    assert result.outcome is Outcome.FAILED and "steps" in result.summary


async def test_time_limit_cuts_off_a_slow_model(site, settings):
    settings.max_seconds = 5 if settings.max_seconds else 0

    async def slow():
        await asyncio.sleep(60)

    url = f"{site}/dead.html"
    started = time.monotonic()
    result = await run_task(f"Go {url}", FakeUser(), settings, FakeModel(url, slow))
    assert result.outcome is Outcome.FAILED and "time" in result.summary
    assert time.monotonic() - started < 15


async def test_model_error_is_a_plain_failure(site, settings):
    url = f"{site}/dead.html"
    result = await run_task(f"Go {url}", FakeUser(), settings, FakeModel(url, LLMError("no credit")))
    assert result.outcome is Outcome.FAILED and "no credit" in result.summary


async def test_chat_errors_do_not_stop_the_task(site, settings):
    class BrokenChat:
        """Every chat call fails."""

        async def progress(self, text):
            raise ConnectionError

        screenshot = ask = progress

    url = f"{site}/captcha.html"
    model = FakeModel(url, step("done", answer="Seen", quote="Please complete the CAPTCHA"))
    result = await run_task(f"Read {url}", BrokenChat(), settings, model)
    assert result.outcome is Outcome.SUCCESS


async def test_stop_closes_the_browser_and_saves_a_report(site, settings, monkeypatch):
    closed = []
    original = agent.browser.Browser.__aexit__

    async def watch(self, *exc_info):
        await original(self, *exc_info)
        closed.append(True)

    monkeypatch.setattr(agent.browser.Browser, "__aexit__", watch)
    waiting = asyncio.Event()

    async def hang():
        waiting.set()
        await asyncio.sleep(60)

    url = f"{site}/dead.html"
    running = asyncio.create_task(run_task(f"Go {url}", FakeUser(), settings, FakeModel(url, hang)))
    await asyncio.wait_for(waiting.wait(), 20)
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    assert closed and list(settings.runs_dir.glob("*/report.md"))


def test_every_action_field_is_filled_by_make_action():
    assert set(make_action("wait", "x").model_dump()) == set(Action.model_fields)


async def test_judge_does_not_see_earlier_rejected_claims(site, settings):
    """A first "done" with a poor quote must not count against a good second one."""
    url = f"{site}/captcha.html"
    model = FakeModel(url, step("done", answer="Seen", quote="Check"),
                      step("done", answer="Seen", quote="Please complete the CAPTCHA"))
    result = await run_task(f"Read {url}", FakeUser(), settings, model)
    assert result.outcome is Outcome.SUCCESS
    assert "not accepted" in model.sent[2] and "not accepted" not in model.sent[3]


async def test_judge_sees_the_pages_visited(site, settings):
    """The judge needs earlier pages to check choices made along the way."""
    url = f"{site}/steps.html"
    model = FakeModel(url, step("fill", ("textbox", "Name"), text="Asha"), step("click", ("button", "Next")),
                      step("done", answer="Colours seen", quote="Colour Red Blue"))
    await run_task(f"Look at {url} for Asha", FakeUser(), settings, model)
    visited = model.sent[-1].split("TEXT OF PAGES VISITED")[1].split("FINAL PAGE")[0]
    assert "Name" in visited and "Colour" in visited
