"""Bot tests with fake Telegram objects and a fake run_task. No network."""
import asyncio
import logging
import sys
from types import SimpleNamespace

import pytest
from telegram.error import BadRequest, NetworkError, RetryAfter

from agent import bot as bot_module
from agent.bot import AgentBot, SafeFormatter, TelegramChannel, build_application, format_result
from agent.config import ConfigError, Settings
from agent.models import Outcome, Result

# Made-up user IDs, token and result.
ME, STRANGER = 1, 2
TOKEN = "123456:TEST-TOKEN"
DONE = Result(outcome=Outcome.SUCCESS, summary="All good.", answer="42", evidence="Thank you", steps=3)


class FakeBot:
    """Records what would be sent; set `error` to make every call fail."""

    def __init__(self, error=None):
        """Start with nothing recorded."""
        self.calls, self.error = [], error

    async def _call(self, name, **details):
        """Record one call, then fail or return a message ID."""
        self.calls.append((name, details))
        if self.error:
            raise self.error
        return SimpleNamespace(message_id=len(self.calls))

    # The Telegram calls the bot uses, all recorded.
    async def send_message(self, **details):
        return await self._call("send", **details)

    async def edit_message_text(self, **details):
        return await self._call("edit", **details)

    async def send_photo(self, **details):
        return await self._call("photo", **details)

    async def edit_message_reply_markup(self, **details):
        return await self._call("markup", **details)

    # All message texts, in order.
    def texts(self):
        return [d["text"] for name, d in self.calls if name in ("send", "edit")]


class FakeMessage:
    """An incoming message that remembers replies and deletion."""

    def __init__(self, text):
        self.text, self.replies, self.deleted = text, [], False

    # Record a reply or a deletion.
    async def reply_text(self, text, **_):
        self.replies.append(text)

    async def delete(self):
        self.deleted = True


def update(text="hi", user=ME, chat_type="private", data=None):
    """A fake update: a message, or a button press when data is given."""
    answers = []

    async def answer(text=None):
        """Remember what the button press was told."""
        answers.append(text)

    return SimpleNamespace(
        effective_user=SimpleNamespace(id=user),
        effective_chat=SimpleNamespace(id=user, type=chat_type),
        message=None if data is not None else FakeMessage(text),
        callback_query=None if data is None else SimpleNamespace(data=data, answer=answer),
        answers=answers,
    )


def settings(**values):
    """Test settings with one allowed user."""
    base = {"telegram_bot_token": TOKEN, "telegram_allowed_user_ids": {ME}}
    return Settings(**{**base, **values})


def make_bot(fake=None, **values):
    """A bot with a fake connection and short pauses."""
    agent = AgentBot(settings(**values))
    agent.interval = 0.01
    return agent, SimpleNamespace(bot=fake or FakeBot())


async def until(check):
    """Wait for something to become true."""
    async with asyncio.timeout(2):
        while not check():
            await asyncio.sleep(0.005)


@pytest.fixture
def fake_task(monkeypatch):
    """Replace run_task with a given coroutine function."""
    def install(function):
        """Swap in the given function."""
        monkeypatch.setattr(bot_module, "run_task", function)
    return install


def buttons(fake):
    """The callback data of the buttons on the last question."""
    markup = [d["reply_markup"] for _, d in fake.calls if d.get("reply_markup")][-1]
    return [b.callback_data for b in markup.inline_keyboard[0]]


@pytest.mark.parametrize("who", [{"user": STRANGER}, {"chat_type": "group"}])
async def test_strangers_get_nothing(who, fake_task):
    """Other users and group chats are ignored completely."""
    fake_task(lambda *a: pytest.fail("must not run"))
    agent, context = make_bot()
    for handler in (agent.on_message, agent.on_help, agent.on_stop):
        incoming = update(**who)
        await handler(incoming, context)
        assert incoming.message.replies == []
    press = update(data="x:0", **who)
    await agent.on_button(press, context)
    assert press.answers == [] and agent.task is None and context.bot.calls == []


async def test_help():
    """The help text shows an example and /stop."""
    agent, context = make_bot()
    incoming = update("/start")
    await agent.on_help(incoming, context)
    assert "/stop" in incoming.message.replies[0] and "Example" in incoming.message.replies[0]


async def test_task_runs_busy_message_and_result(fake_task):
    """A second task is refused, and the result is sent."""
    gate = asyncio.Event()

    async def run_task(task, channel, cfg):
        """A stand-in for the real agent loop."""
        await channel.progress("Working")
        await gate.wait()
        return DONE

    fake_task(run_task)
    agent, context = make_bot()
    await agent.on_message(update("do it"), context)
    second = update("another")
    await agent.on_message(second, context)
    assert "/stop" in second.message.replies[0]
    gate.set()
    await agent.task
    final = context.bot.texts()[-1]
    assert final.startswith("SUCCESS") and "42" in final and "Steps: 3" in final
    assert context.bot.calls[-1][1]["link_preview_options"].is_disabled


@pytest.mark.parametrize("press", [True, False])
async def test_question_answered_by_button_or_text(press, fake_task):
    """Both a button and typing answer a question."""
    replies = []

    async def run_task(task, channel, cfg):
        """A stand-in for the real agent loop."""
        replies.append(await channel.ask("Go ahead?", ["Approve", "Decline"]))
        return DONE

    fake_task(run_task)
    agent, context = make_bot()
    await agent.on_message(update("do it"), context)
    await until(lambda: context.bot.calls)
    if press:
        await agent.on_button(update(data=buttons(context.bot)[1]), context)
    else:
        await agent.on_message(update("something else"), context)
    await agent.task
    assert replies == ["Decline" if press else "something else"]
    assert any(name == "markup" for name, _ in context.bot.calls)


async def test_old_button_does_nothing(fake_task):
    """An old question's button only says it has expired."""
    replies = []

    async def run_task(task, channel, cfg):
        """A stand-in for the real agent loop."""
        replies.append(await channel.ask("First?", ["Yes"]))
        replies.append(await channel.ask("Second?", ["Yes"]))
        return DONE

    fake_task(run_task)
    agent, context = make_bot()
    await agent.on_message(update("do it"), context)
    await until(lambda: context.bot.calls)
    old = buttons(context.bot)[0]
    await agent.on_button(update(data=old), context)
    await until(lambda: agent.channel.question == "Second?")
    late = update(data=old)
    await agent.on_button(late, context)
    assert late.answers == ["That question has expired."] and replies == ["Yes"]
    await agent.cancel_task()
    idle = update(data=old)
    await agent.on_button(idle, context)
    assert idle.answers == ["That question has expired."]


@pytest.mark.parametrize("asking", [False, True])
async def test_stop(asking, fake_task):
    """/stop cancels the task and waits for cleanup."""
    cleaned = []

    async def run_task(task, channel, cfg):
        """A stand-in for the real agent loop."""
        try:
            if asking:
                await channel.ask("Well?")
            await asyncio.sleep(30)
        finally:
            await asyncio.sleep(0.02)  # stands for closing the browser
            cleaned.append(True)

    fake_task(run_task)
    agent, context = make_bot()
    await agent.on_message(update("do it"), context)
    await asyncio.sleep(0.02)
    stop = update("/stop")
    await agent.on_stop(stop, context)
    assert cleaned == [True] and agent.task.cancelled()
    assert stop.message.replies == ["Stopped. The browser is closed."]
    again = update("/stop")
    await agent.on_stop(again, context)
    assert again.message.replies == ["Nothing is running."]


async def test_shutdown_cancels(fake_task):
    """Closing the bot ends the task too."""
    async def run_task(task, channel, cfg):
        """A stand-in for the real agent loop."""
        await asyncio.sleep(30)

    fake_task(run_task)
    agent, context = make_bot()
    await agent.on_message(update("do it"), context)
    await agent.shut_down(None)
    assert agent.task.done()


async def test_password_reply_is_deleted(fake_task):
    """A typed password is removed from the chat."""
    async def run_task(task, channel, cfg):
        """A stand-in for the real agent loop."""
        await channel.ask("What is the Password?")
        return DONE

    fake_task(run_task)
    agent, context = make_bot()
    await agent.on_message(update("do it"), context)
    await until(lambda: context.bot.calls)
    reply = update("hunter2")
    await agent.on_message(reply, context)
    await agent.task
    assert reply.message.deleted


async def test_unexpected_error_is_a_plain_sentence(fake_task):
    """A crash shows no details or token."""
    async def run_task(task, channel, cfg):
        """A stand-in for the real agent loop."""
        raise ValueError(f"boom {TOKEN}")

    fake_task(run_task)
    agent, context = make_bot()
    await agent.on_message(update("do it"), context)
    await agent.task
    assert context.bot.texts() == ["The task failed unexpectedly (ValueError)."]


@pytest.mark.parametrize("error", [NetworkError("down"), RetryAfter(0), BadRequest("chat not found")])
async def test_telegram_errors_do_not_stop_a_task(error, fake_task):
    """The task still finishes when Telegram fails."""
    finished = []

    async def run_task(task, channel, cfg):
        """A stand-in for the real agent loop."""
        await channel.progress("one")
        await channel.screenshot(b"png", "shot")
        finished.append(await channel.ask("Hello?"))
        return DONE

    fake_task(run_task)
    agent, context = make_bot(FakeBot(error))
    await agent.on_message(update("do it"), context)
    await asyncio.wait_for(agent.task, 2)
    assert finished == [None]


async def test_ask_times_out():
    """No reply in time gives None and removes the buttons."""
    fake = FakeBot()
    channel = TelegramChannel(fake, ME, ask_timeout=0.02)
    assert await channel.ask("?", ["a"]) is None
    assert channel.question is None and fake.calls[-1][0] == "markup"
    assert not channel.answer("late")


async def test_progress_is_throttled_and_ends_on_newest():
    """Quick updates are merged and unchanged text is skipped."""
    fake = FakeBot()
    channel = TelegramChannel(fake, ME, 1, interval=0.05)
    started = asyncio.get_running_loop().time()
    await channel.progress("one")
    await asyncio.sleep(0.01)
    for text in ("two", "three", "four"):
        await channel.progress(text)
    await channel.flush()
    assert fake.texts() == ["one", "four"]
    assert [name for name, _ in fake.calls] == ["send", "edit"]
    assert asyncio.get_running_loop().time() - started >= 0.04
    await channel.progress("four")
    await channel.flush()
    assert len(fake.calls) == 2


async def test_length_limits_and_empty_picture():
    """Long texts are cut and empty pictures skipped."""
    fake = FakeBot()
    channel = TelegramChannel(fake, ME, 1)
    await channel.screenshot(b"", "nothing")
    await channel.screenshot(b"png", "c" * 2000)
    await channel.send("t" * 9000)
    assert [name for name, _ in fake.calls] == ["photo", "send"]
    assert len(fake.calls[0][1]["caption"]) == 1024 and len(fake.calls[1][1]["text"]) == 4096
    long = DONE.model_copy(update={"summary": "s" * 9000, "answer": "a" * 9000, "evidence": "e" * 9000})
    assert len(format_result(long)) <= 4096 and "Cost:" in format_result(long)


@pytest.mark.parametrize("bad", [{"telegram_bot_token": ""}, {"telegram_allowed_user_ids": set()}])
def test_empty_config_is_refused(bad, monkeypatch, capsys):
    """The bot will not start without a token and user list."""
    with pytest.raises(ConfigError):
        build_application(settings(**bad))
    monkeypatch.setattr(bot_module, "load_settings", lambda: settings(**bad))
    monkeypatch.setattr(bot_module, "setup_logging", lambda token: None)
    assert bot_module.main() == 1
    assert "is empty" in capsys.readouterr().out


def test_application_ignores_edited_messages():
    """Only new messages reach the handlers."""
    application = build_application(settings())
    handlers = application.handlers[0]
    assert len(handlers) == 4
    message = {"message_id": 1, "date": 0, "chat": {"id": 1, "type": "private"}, "text": "hi"}
    new = bot_module.Update.de_json({"update_id": 1, "message": message}, None)
    edited = bot_module.Update.de_json({"update_id": 2, "edited_message": {**message, "edit_date": 1}}, None)
    assert handlers[2].check_update(new)
    assert not handlers[2].check_update(edited)


def test_log_lines_hide_token_and_traceback():
    """Logs never show the token or a stack trace."""
    try:
        raise ValueError(TOKEN)
    except ValueError:
        record = logging.LogRecord("x", logging.ERROR, "f", 1, f"url /bot{TOKEN}/", None, sys.exc_info())
    text = SafeFormatter(TOKEN).format(record)
    assert TOKEN not in text and "Traceback" not in text and "(ValueError)" in text


async def test_rate_limit_does_not_lose_a_question():
    """Telegram says slow down once; the question must still arrive and be answered."""
    fake = FakeBot(error=RetryAfter(0))
    channel = TelegramChannel(fake, 5, ask_timeout=5)
    asking = asyncio.create_task(channel.ask("Allow it?", ["Approve", "Decline"]))
    while not fake.calls:
        await asyncio.sleep(0)
    fake.error = None
    while len(fake.calls) < 2:
        await asyncio.sleep(0)
    assert channel.answer("Approve")
    assert await asking == "Approve"
