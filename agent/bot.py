"""The Telegram bot: send it a task, watch it work, answer its questions, or /stop it."""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import re
import secrets
import sys

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions, Update
from telegram.error import BadRequest, RetryAfter, TelegramError
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, MessageHandler, filters

from agent.config import ConfigError, Settings, load_settings
from agent.loop import run_task
from agent.models import Result
from agent.safety import passwords_in_reply

log = logging.getLogger(__name__)

# Telegram size limits and link setting.
MAX_TEXT = 4096      # Telegram's limit for a message
MAX_CAPTION = 1024   # Telegram's limit for a photo caption
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)  # page text may contain links

# The reply to /start and /help.
HELP = (
    "I do web tasks in my own browser and tell you honestly whether they worked.\n"
    "Example: On https://books.toscrape.com find the price of the book 'Sharp Objects'.\n"
    "Send /stop to end a running task."
)


# Messages that are not a task. They get the help text, which costs nothing.
GREETING = re.compile(
    r"\W*(hi|hello|hey|hii+|yo|test|testing|thanks|thank you|ok|okay|yes|no|help|start|good (morning|afternoon|evening))"
    r"( (there|bot))?\W*", re.IGNORECASE)


def cut(text: str, limit: int = MAX_TEXT) -> str:
    """Shorten text to fit Telegram's limits."""
    return text if len(text) <= limit else text[: limit - 3] + "..."


def format_result(result: Result) -> str:
    """The final message: outcome first, then the details and the cost."""
    lines = [str(result.outcome), "", cut(result.summary, 1500)]
    if result.answer:
        lines.append(f"Answer: {cut(result.answer, 1500)}")
    if result.evidence:
        lines.append(f'Evidence: "{cut(result.evidence, 600)}"')
    lines.append(f"Steps: {result.steps} | Time: {result.seconds:.0f} s | Cost: ${result.cost_usd:.4f}")
    return cut("\n".join(lines))


def _wait_seconds(error: RetryAfter) -> float:
    """How long Telegram asked us to wait (a number or a timedelta, by library version)."""
    wait = error.retry_after
    return wait.total_seconds() if isinstance(wait, dt.timedelta) else float(wait)


class TelegramChannel:
    """One chat during one task. This is the UserChannel that the loop talks to."""

    def __init__(self, bot, chat_id: int, ask_timeout: float, interval: float = 2.0) -> None:
        """Remember the chat and start with no progress or question."""
        self.bot = bot
        self.chat_id = chat_id
        self.ask_timeout = ask_timeout
        self.interval = interval  # least seconds between progress updates
        self.stopped = False
        # The progress message: what it should say, what it says now, and who is updating it.
        self._wanted = ""
        self._shown = ""
        self._progress_id: int | None = None
        self._next_edit = 0.0
        self._updater: asyncio.Task | None = None
        # The waiting question as (id, question, options, future), or None.
        self._pending: tuple[str, str, list[str], asyncio.Future] | None = None

    # --- progress and pictures ---

    async def send(self, text: str, **extra):
        """Send plain text. If Telegram says to slow down, wait and try again."""
        for attempt in range(3):
            try:
                return await self.bot.send_message(
                    chat_id=self.chat_id, text=cut(text), link_preview_options=NO_PREVIEW, **extra
                )
            except RetryAfter as error:
                if attempt < 2:
                    await asyncio.sleep(_wait_seconds(error))
            except TelegramError as error:
                log.warning("could not send a message (%s)", type(error).__name__)
                return None
        return None

    async def progress(self, text: str) -> None:
        """Note the newest text and return at once; a background task shows it."""
        if self.stopped:
            return
        self._wanted = cut(text)
        if self._updater is None or self._updater.done():
            self._updater = asyncio.create_task(self._update_progress())

    async def _update_progress(self) -> None:
        """Keep one message up to date, without editing it too often."""
        loop = asyncio.get_running_loop()
        failures = 0
        while self._wanted != self._shown and failures < 3:
            # Wait for the next allowed time, then take whatever is newest by then.
            await asyncio.sleep(max(0.0, self._next_edit - loop.time()))
            text = self._wanted
            if text == self._shown:
                break
            pause = self.interval
            try:
                # The first update sends a message, and later ones edit it.
                if self._progress_id is None:
                    message = await self.bot.send_message(
                        chat_id=self.chat_id, text=text, link_preview_options=NO_PREVIEW
                    )
                    self._progress_id = message.message_id
                else:
                    await self.bot.edit_message_text(
                        text=text, chat_id=self.chat_id, message_id=self._progress_id,
                        link_preview_options=NO_PREVIEW,
                    )
                self._shown = text
                failures = 0
            except RetryAfter as error:
                failures += 1
                pause = max(pause, _wait_seconds(error))
            except BadRequest as error:
                # "Not modified" is harmless; otherwise the message may be gone, so send a new one.
                failures += 1
                if "not modified" in str(error).lower():
                    self._shown = text
                else:
                    self._progress_id = None
            except TelegramError:
                failures += 1
            self._next_edit = loop.time() + pause

    async def flush(self) -> None:
        """Give the last progress text a chance to appear before the result."""
        if self._updater:
            await asyncio.wait([self._updater], timeout=10)

    def close(self) -> None:
        """Stop updating the progress message."""
        if self._updater:
            self._updater.cancel()

    async def screenshot(self, png: bytes, caption: str) -> None:
        """Send a picture of the page; a failure is only logged."""
        if not png or self.stopped:
            return
        try:
            await self.bot.send_photo(chat_id=self.chat_id, photo=png, caption=cut(caption, MAX_CAPTION))
        except TelegramError as error:
            log.warning("could not send a screenshot (%s)", type(error).__name__)

    # --- questions ---

    @property
    def question(self) -> str | None:
        """The question waiting for a reply, if any."""
        if self._pending and not self._pending[3].done():
            return self._pending[1]
        return None

    async def ask(self, question: str, options: list[str] | None = None) -> str | None:
        """Ask the user and wait. None means no reply, or the question could not be sent."""
        if self.stopped:
            return None
        # A fresh ID per question, so that buttons from older questions do not count.
        question_id = secrets.token_hex(4)
        options = list(options or [])
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending = (question_id, question, options, future)
        markup = None
        if options:
            markup = InlineKeyboardMarkup([[
                InlineKeyboardButton(label, callback_data=f"{question_id}:{number}")
                for number, label in enumerate(options)
            ]])
        message = None
        try:
            # send() waits out rate limits; if it still fails there is nothing to wait for.
            message = await self.send(question, reply_markup=markup)
            if message is None:
                return None
            try:
                async with asyncio.timeout(self.ask_timeout):
                    return await future
            except TimeoutError:
                return None
        finally:
            # However it ended, forget the question and remove its buttons.
            self._pending = None
            if markup and message:
                try:
                    await self.bot.edit_message_reply_markup(
                        chat_id=self.chat_id, message_id=message.message_id, reply_markup=None
                    )
                except TelegramError:
                    pass

    def answer(self, text: str) -> bool:
        """Give a typed reply to the waiting question; False if none is waiting."""
        if self.question is None:
            return False
        self._pending[3].set_result(text)
        return True

    def press(self, data: str) -> bool:
        """Handle a button press; False if it belongs to an old question."""
        if self.question is None:
            return False
        question_id, _, options, future = self._pending
        pressed_id, _, number = data.partition(":")
        if pressed_id != question_id or not number.isdigit() or int(number) >= len(options):
            return False
        future.set_result(options[int(number)])
        return True


class AgentBot:
    """The Telegram handlers, and the one task that may be running."""

    def __init__(self, settings: Settings) -> None:
        """Start with no task running."""
        self.settings = settings
        self.task: asyncio.Task | None = None
        self.channel: TelegramChannel | None = None
        self.interval = 2.0

    def allowed(self, update) -> bool:
        """Only listed users, and only in a private chat."""
        user, chat = update.effective_user, update.effective_chat
        return bool(
            user and chat and chat.type == "private" and user.id in self.settings.telegram_allowed_user_ids
        )

    @property
    def running(self) -> bool:
        """Is a task in progress?"""
        return self.task is not None and not self.task.done()

    async def on_help(self, update, context) -> None:
        """Answer /start and /help."""
        if self.allowed(update) and update.message:
            await update.message.reply_text(HELP, link_preview_options=NO_PREVIEW)

    async def on_message(self, update, context) -> None:
        """A normal message is a reply to a question, or else a new task."""
        message = update.message
        if not self.allowed(update) or not message or not message.text:
            return
        if self.running:
            question = self.channel.question or ""
            if not self.channel.answer(message.text):
                await message.reply_text("I am busy with a task. Send /stop to end it.")
            elif passwords_in_reply(question, message.text):
                # Do not leave a password lying in the chat history.
                try:
                    await message.delete()
                except TelegramError:
                    pass
            return
        # A greeting is not a task.
        if GREETING.fullmatch(message.text):
            await message.reply_text(HELP, link_preview_options=NO_PREVIEW)
            return
        # Run the task in the background, so /stop and replies can still arrive.
        self.channel = TelegramChannel(
            context.bot, update.effective_chat.id, self.settings.ask_timeout_seconds, self.interval
        )
        self.task = asyncio.create_task(self._run(message.text, self.channel))

    async def _run(self, text: str, channel: TelegramChannel) -> None:
        """Do one task and report how it ended."""
        try:
            try:
                result = await run_task(text, channel, self.settings)
                reply = format_result(result)
                await channel.flush()
            except Exception as error:  # noqa: BLE001
                # A plain sentence for the user, never a stack trace.
                log.warning("task failed (%s)", type(error).__name__)
                reply = f"The task failed unexpectedly ({type(error).__name__})."
            if not channel.stopped:
                await channel.send(reply)
        finally:
            channel.close()

    async def cancel_task(self) -> bool:
        """Cancel the running task and wait while it closes its browser."""
        if not self.running:
            return False
        self.channel.stopped = True
        self.channel.close()
        self.task.cancel()
        # wait() does not raise, and gives up if the cleanup hangs.
        await asyncio.wait([self.task], timeout=30)
        return True

    async def on_stop(self, update, context) -> None:
        """Answer /stop."""
        if not self.allowed(update) or not update.message:
            return
        if not await self.cancel_task():
            text = "Nothing is running."
        elif self.task.done():
            text = "Stopped. The browser is closed."
        else:
            text = "Stopping. The browser is taking a while to close."
        await update.message.reply_text(text)

    async def on_button(self, update, context) -> None:
        """Pass a button press on to the waiting question."""
        query = update.callback_query
        if not query or not self.allowed(update):
            return
        if self.running and self.channel.press(query.data or ""):
            await query.answer()
        else:
            await query.answer("That question has expired.")

    async def shut_down(self, application) -> None:
        """Runs when the bot stops, so no browser is left open."""
        await self.cancel_task()


async def on_error(update, context) -> None:
    """Log a handler error as one line."""
    log.warning("Telegram problem (%s)", type(context.error).__name__)


def build_application(settings: Settings) -> Application:
    """Check the settings and connect the handlers. Nothing is sent yet."""
    token = settings.telegram_bot_token.get_secret_value()
    if not token:
        raise ConfigError("TELEGRAM_BOT_TOKEN is empty. Add it to .env.")
    if not settings.telegram_allowed_user_ids:
        raise ConfigError("TELEGRAM_ALLOWED_USER_IDS is empty. Add your Telegram user ID to .env.")
    bot = AgentBot(settings)
    application = Application.builder().token(token).post_stop(bot.shut_down).build()
    # Edited messages are ignored: only brand new messages count.
    new = filters.UpdateType.MESSAGE
    application.add_handler(CommandHandler(["start", "help"], bot.on_help, filters=new))
    application.add_handler(CommandHandler("stop", bot.on_stop, filters=new))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & new, bot.on_message))
    application.add_handler(CallbackQueryHandler(bot.on_button))
    application.add_error_handler(on_error)
    return application


class SafeFormatter(logging.Formatter):
    """Log lines without the token and without stack traces."""

    def __init__(self, token: str) -> None:
        """Remember the token so it can be hidden."""
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")
        self.token = token

    def formatException(self, exc_info) -> str:
        """Show only the error type instead of the traceback."""
        return f"({exc_info[0].__name__})"

    def format(self, record: logging.LogRecord) -> str:
        """Build the log line and blank out the token."""
        record.exc_text = None  # another handler may have stored a full traceback here
        text = super().format(record)
        return text.replace(self.token, "***") if self.token else text


def setup_logging(token: str) -> None:
    """Show our own messages, and keep request addresses (which contain the token) out."""
    handler = logging.StreamHandler()
    handler.setFormatter(SafeFormatter(token))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    logging.getLogger("httpx").setLevel(logging.WARNING)


def main() -> int:
    """Start the bot and keep asking Telegram for new messages until Ctrl+C."""
    try:
        settings = load_settings()
        setup_logging(settings.telegram_bot_token.get_secret_value())
        application = build_application(settings)
        log.info("Bot started. Press Ctrl+C to stop.")
        # Messages sent while the bot was off are dropped, so old tasks do not start by surprise.
        application.run_polling(
            allowed_updates=[Update.MESSAGE, Update.CALLBACK_QUERY], drop_pending_updates=True
        )
    except ConfigError as error:
        print(error)
        return 1
    except TelegramError as error:
        # The error's own text can contain the token, so only its type is shown.
        print(f"Telegram refused to start the bot ({type(error).__name__}). Check the token and network.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
