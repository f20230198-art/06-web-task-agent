"""Problems found while testing the bot from a phone."""
import asyncio

import pytest

import agent.browser
from agent.bot import GREETING, HELP
from agent.browser import _explain
from agent.config import Settings
from agent.loop import TaskRun, run_task
from tests.test_bot import make_bot, update
from tests.test_loop import FakeModel, FakeUser, log_of, site, step  # noqa: F401


@pytest.fixture
def settings(tmp_path, monkeypatch):
    """Short timeouts, and reports in a temporary folder."""
    monkeypatch.setattr(agent.browser, "ACTION_TIMEOUT", 1500)
    return Settings(runs_dir=tmp_path, max_steps=6, max_seconds=60)


@pytest.mark.parametrize("text", ["hello", "Hi!", "Hey there", "test", "Thanks 🙂", "OK."])
async def test_greeting_gets_the_help_text_and_no_task(text):
    """A greeting is not a task, so it must not end in SUCCESS or cost anything."""
    agent, context = make_bot()
    incoming = update(text)
    await agent.on_message(incoming, context)
    assert incoming.message.replies == [HELP] and agent.task is None


@pytest.mark.parametrize("text", ["Hello, on https://a.example find the price", "Test the login at https://a.example", "Find hello"])
def test_real_tasks_are_not_taken_for_greetings(text):
    """A task may start with a friendly word."""
    assert not GREETING.fullmatch(text)


@pytest.mark.parametrize("reply, typed", [("Yes", True), ("no idea", False)])
async def test_yes_agrees_to_the_value_in_the_question(site, settings, reply, typed):  # noqa: F811
    """After "Yes", the quoted username may be typed. Without it, it may not."""
    model = FakeModel(f"{site}/login.html", step("ask_user", question='"Asha" was refused. Retry with "asha"?'),
                      step("fill", ("textbox", "Username"), text="asha"), step("blocked", quote="Accepted usernames"))
    result = await run_task(f"Log in at {site}/login.html", FakeUser(reply), settings, model)
    assert log_of(result)[2]["ok"] is typed


async def test_time_waiting_does_not_count_when_the_user_stops(tmp_path):
    """Stopping a task during a question still leaves the waiting time out."""
    user = FakeUser()

    async def never(question, options=None):
        """Wait for a reply that never comes."""
        await asyncio.sleep(60)

    user.ask = never
    run = TaskRun("a task", user, Settings(runs_dir=tmp_path))
    waiting = asyncio.create_task(run._ask("Which one?"))
    await asyncio.sleep(0.5)
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    assert run.waited >= 0.4


def test_unknown_address_is_explained_in_plain_words():
    """No browser error codes in the chat."""
    message = _explain(Exception("Page.goto: net::ERR_NAME_NOT_RESOLVED at https://nope.example/"))
    assert message == "there is no website at this address; check the spelling"
