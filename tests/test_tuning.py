"""Tests for the settings and speedups: profiles, several actions per call, small outlines, model roles."""
import json
import socket

import pytest
from playwright.async_api import async_playwright

import agent.browser
from agent.browser import Browser, compact
from agent.config import HAIKU, JUDGE, SONNET, ConfigError, Settings, load_settings
from agent.llm import LLM
from agent.loop import run_task
from agent.models import Outcome, Plan, Verdict
from agent.safety import SecretVault, SitePolicy
from tests.test_loop import FakeModel, FakeUser, log_of, site, step  # noqa: F401


@pytest.fixture
def settings(tmp_path, monkeypatch):
    """Short timeouts, and reports in a temporary folder."""
    monkeypatch.setattr(agent.browser, "ACTION_TIMEOUT", 1500)
    return Settings(runs_dir=tmp_path, max_steps=12, max_seconds=60)


def load(tmp_path, monkeypatch, text):
    """Load settings from a made-up .env, ignoring the real one."""
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    file = tmp_path / "test.env"
    file.write_text(text, encoding="utf-8")
    values = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    return load_settings(file)


def test_one_word_changes_the_whole_setup(tmp_path, monkeypatch):
    """PROFILE sets several things at once."""
    assert load(tmp_path, monkeypatch, "").model == SONNET
    economy = load(tmp_path, monkeypatch, "PROFILE=economy")
    assert (economy.model, economy.judge_model, economy.fallback_model) == (HAIKU, JUDGE, SONNET)
    assert load(tmp_path, monkeypatch, "PROFILE=quality").actions_per_call == 1


def test_single_setting_beats_the_profile(tmp_path, monkeypatch):
    """One line in .env overrides one part of a profile."""
    chosen = load(tmp_path, monkeypatch, "PROFILE=economy\nMODEL=other/model")
    assert chosen.model == "other/model" and chosen.judge_model == JUDGE


@pytest.mark.parametrize("line", [
    "PROFILE=turbo", "MAX_STEPS=many", "MAX_STEPS=0", "MAX_COST_USD=-1", "TELEGRAM_ALLOWED_USER_IDS=me",
    "LLM_BASE_URL=http://example.com/v1", "LLM_BASE_URL=nonsense", "REASONING_EFFORT=huge",
])
def test_bad_settings_are_named(tmp_path, monkeypatch, line):
    """A wrong setting stops the program and is named, without showing its value."""
    with pytest.raises(ConfigError, match=line.split("=")[0]):
        load(tmp_path, monkeypatch, line)


def test_each_role_uses_its_model():
    """The judge has its own model, and the planner changes model only after escalating."""
    llm = LLM(Settings(openrouter_api_key="k", model="cheap", judge_model="judge", fallback_model="strong"))
    assert (llm.model_for(Plan), llm.model_for(Verdict)) == ("cheap", "judge")
    llm.escalate()
    assert (llm.model_for(Plan), llm.model_for(Verdict)) == ("strong", "judge")


def test_only_the_fixed_rules_are_cached():
    """The random page marker must not be part of the cached text."""
    llm = LLM(Settings(openrouter_api_key="k"))
    messages = [{"role": "system", "content": "rules\n\nmarker abc"}, {"role": "user", "content": "page"}]
    fixed, changing = llm._cached(messages)[0]["content"]
    assert fixed["text"] == "rules" and "cache_control" in fixed
    assert changing == {"type": "text", "text": "marker abc"}
    assert messages[0]["content"] == "rules\n\nmarker abc"


def test_compact_outline_keeps_everything_useful():
    """Named, clickable and text parts stay; empty wrappers and addresses go."""
    parts = [
        "- generic [ref=e1]:", "  - list [ref=e2]:", '    - link "Books" [ref=e3] [cursor=pointer]:',
        "      - /url: books.html", "  - paragraph [ref=e4] [cursor=pointer]: Close", "  - generic [ref=e5]: Total $5",
        "  - generic [ref=e6] [cursor=pointer]:", '  - img "Logo" [ref=e7]', "  - img [ref=e8]",
        '  - textbox "Name" [ref=e9]: Asha',
    ]
    assert compact("\n".join(parts)).split("\n") == [
        '  - link "Books" [ref=e3]:', " - paragraph [ref=e4]: Close", " - generic [ref=e5]: Total $5",
        " - generic [ref=e6]:", ' - img "Logo" [ref=e7]', ' - textbox "Name" [ref=e9]: Asha',
    ]


async def test_a_form_is_filled_in_one_call(site, settings):  # noqa: F811
    """Two actions from one reply are two steps, each checked and recorded."""
    url = f"{site}/steps.html"
    model = FakeModel(url, [step("fill", ("textbox", "Name"), text="Asha"), step("click", ("button", "Next"))],
                      step("select", ("combobox", "Colour"), text="Blue"), step("click", ("button", "Finish")),
                      step("done", answer="Saved", quote="Saved Asha, Blue"))
    result = await run_task(f"Fill {url} with Asha and Blue", FakeUser(), settings, model)
    assert result.outcome is Outcome.SUCCESS and result.steps == 6
    assert len(model.sent) == 6  # finish line, four plans, judge


async def test_final_button_is_never_pressed_in_the_same_reply(site, settings):  # noqa: F811
    """The model must see what was typed before it presses a final button."""
    url = f"{site}/steps.html"
    model = FakeModel(url, step("click", ("button", "Next")),
                      [step("select", ("combobox", "Colour"), text="Blue"), step("click", ("button", "Finish"))],
                      step("done", answer="Chosen", quote="Colour Red Blue"))
    result = await run_task(f"Choose Blue at {url}", FakeUser(), settings, model)
    assert [s["action"]["action"] for s in log_of(result)] == ["goto", "click", "select", "done"]


async def test_rest_of_the_plan_is_dropped_after_a_refusal(site, settings):  # noqa: F811
    """A refused username must stop the login click that was planned with it."""
    url = f"{site}/login.html"
    model = FakeModel(url, [step("fill", ("textbox", "Username"), text="standard_user"),
                            step("click", ("button", "Login"))],
                      step("blocked", quote="Accepted usernames", question="Stop"))
    result = await run_task(f"Log in at {url}", FakeUser("no"), settings, model)
    assert [s["action"]["action"] for s in log_of(result)] == ["goto", "fill", "blocked"]


async def test_struggling_model_asks_for_the_stronger_one(site, settings):  # noqa: F811
    """Useless steps make the loop escalate."""
    url = f"{site}/dead.html"
    model = FakeModel(url, step("click", ("button", "Nothing")))
    await run_task(f"Press at {url}", FakeUser(), settings, model)
    assert model.escalations > 0


@pytest.mark.parametrize(("task", "word"), [("", "empty"), ("   \n", "empty"), ("x" * 5000, "too long")])
async def test_empty_and_very_long_tasks_are_refused(settings, task, word):
    """No model call and no browser for a task that cannot be right."""
    model = FakeModel("https://example.com", step("wait"))
    result = await run_task(task, FakeUser(), settings, model)
    assert result.outcome is Outcome.FAILED and word in result.summary and model.sent == []


async def test_running_browser_can_be_used_instead(site, tmp_path):  # noqa: F811
    """BROWSER_CDP_URL uses another browser, and closing the task leaves that browser running."""
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    async with async_playwright() as playwright:
        other = await playwright.chromium.launch(args=[f"--remote-debugging-port={port}"])
        async with Browser(SecretVault(), SitePolicy(site), cdp_url=f"http://127.0.0.1:{port}") as browser:
            await browser.page.goto(f"{site}/dead.html")
            assert "Nothing" in (await browser.perceive()).outline
        assert other.is_connected()
        await other.close()


async def test_pictures_can_be_blocked(site):  # noqa: F811
    """BLOCK_MEDIA stops pictures from loading, and leaves the page itself alone."""
    for blocked in (True, False):
        failed = []
        async with Browser(SecretVault(), SitePolicy(site), block_media=blocked) as browser:
            browser.page.on("requestfailed", lambda request, failed=failed: failed.append(request.failure))
            await browser.page.goto(f"{site}/dead.html")
            await browser.page.evaluate("document.body.append(Object.assign(new Image(), {src: '/x.png'}))")
            await browser.page.wait_for_timeout(300)
        assert bool(failed) is blocked, json.dumps(failed)


async def test_stronger_model_looks_before_the_user_is_asked(site, settings):  # noqa: F811
    """With a fallback model, the first question is planned again instead of being sent."""
    settings.fallback_model = "strong"
    url = f"{site}/captcha.html"
    model = FakeModel(url, step("ask_user", question="Can you help?"),
                      step("done", answer="Seen", quote="Please complete the CAPTCHA"))
    user = FakeUser()
    result = await run_task(f"Read {url}", user, settings, model)
    assert result.outcome is Outcome.SUCCESS and not user.asked and "took over" in result.model
