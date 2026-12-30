"""Types shared by every part of the agent. No browser or model calls here."""
from __future__ import annotations

from enum import StrEnum
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

# Every step the agent is able to take.
ActionName = Literal[
    "click", "fill", "select", "press", "scroll", "wait",
    "goto", "back", "look", "ask_user", "done", "blocked",
]


class Action(BaseModel):
    """One step chosen by the model. Untrusted until safety.check_action accepts it.

    Every field is required but may be null, because strict JSON output needs that.
    """

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(description="One short sentence: why this step.")
    action: ActionName
    ref: str | None = Field(description="Element ID from the page outline, for click, fill, select; optional for press.")
    text: str | None = Field(description="fill: text to type. select: option label. press: key name. scroll: 'up' or 'down'.")
    url: str | None = Field(description="goto: full http(s) address.")
    question: str | None = Field(description="ask_user: the question. blocked: what is needed to continue.")
    answer: str | None = Field(description="done: the final answer for the user.")
    quote: str | None = Field(description="done or blocked: exact text visible on the current page that proves it.")
    compared: list[str] | None = Field(description="done: every value compared to reach the answer, such as all prices.")


class Plan(BaseModel):
    """The model's reply: usually one action, or a few that fill in the same form."""

    model_config = ConfigDict(extra="forbid")

    actions: list[Action] = Field(min_length=1, max_length=10)


class FinishLine(BaseModel):
    """Written by the model before it acts."""

    model_config = ConfigDict(extra="forbid")

    success_looks_like: str
    start_url: str | None = Field(description="Address given in the task, or null if there is none.")
    final_step_requested: bool = Field(description="True only if the task clearly asks to submit, order or send.")


class Verdict(BaseModel):
    """The judge's reply."""

    model_config = ConfigDict(extra="forbid")

    reason: str
    achieved: bool


class FieldInfo(BaseModel):
    """Facts about one text box, read from the page by code."""

    is_password: bool = False
    in_password_form: bool = False


class PageView(BaseModel):
    """What the agent knows about the page. Secrets are already masked in every field."""

    url: str
    title: str
    outline: str
    text: str
    refs: set[str] = Field(default_factory=set)
    fields: dict[str, FieldInfo] = Field(default_factory=dict)
    trimmed: bool = False


class ActResult(BaseModel):
    """What happened when the browser performed an action. Text is already masked."""

    ok: bool
    message: str = ""
    value_now: str | None = None
    dialog: str | None = None
    blocked_site: str | None = None
    password_site: str | None = None


class Step(BaseModel):
    """One line of the step log: what was done and whether it worked."""

    number: int
    action: Action
    ok: bool
    changed: bool
    note: str = ""
    url: str = ""
    screenshot: str | None = None
    seconds: float = 0.0


class Outcome(StrEnum):
    """The four honest ways a task can end."""

    SUCCESS = "SUCCESS"
    BLOCKED = "BLOCKED"
    FAILED = "FAILED"
    UNVERIFIED = "UNVERIFIED"


class Result(BaseModel):
    """The final result sent to the user and saved in the report."""

    outcome: Outcome
    summary: str
    answer: str | None = None
    evidence: str | None = None
    steps: int = 0
    seconds: float = 0.0
    cost_usd: float = 0.0
    model: str = ""
    report_dir: str | None = None


class UserChannel(Protocol):
    """How the loop talks to a person. Telegram and the command line both implement it."""

    async def progress(self, text: str) -> None:
        """Show what the agent is doing now."""
        ...

    async def screenshot(self, png: bytes, caption: str) -> None:
        """Send one picture of the page."""
        ...

    async def ask(self, question: str, options: list[str] | None = None) -> str | None:
        """Return the reply, or None if nobody answered in time."""
        ...
