"""Checks a claimed result: first with plain code, then with a separate judge model."""
from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime

from agent.llm import LLM
from agent.models import Action, FinishLine, PageView, Step, Verdict
from agent.prompts import judge_messages

MIN_QUOTE = 8  # characters; shorter quotes match almost any page

# Curly quotes and long dashes become plain ones.
PLAIN_QUOTES = str.maketrans({
    "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-", "\u2212": "-",
})

# Digits, with letters and inner punctuation: 7.99, 12:30, INV-2024-01, 32gb.
TOKEN = re.compile(r"\w+(?:[.,:/\-]\w+)*")
# Parts of an answer that contain digits but are not claims about the page.
NOT_CLAIMS = [
    re.compile(r"(?m)^\s*\d+[.)]\s+"),           # list numbering
    re.compile(r"\b\d+[ -]steps?\b"),            # "in 5 steps"
    re.compile(r"\bsteps? \d+\b"),               # "step 2"
    re.compile(r"https?://\S+"),                 # addresses
    re.compile(r"\{\{\w+\}\}"),                  # {{password}}
    re.compile(r"\b\d+(?:st|nd|rd|th)\b"),       # "1st"
]


# A box in the page outline together with the value it holds now.
BOX_VALUE = re.compile(r"(?m)^ *- '?(?:textbox|searchbox|combobox|spinbutton)\b.*\[ref=\w+\][^:\n]*: (.+)$")


def _box_values(view: PageView) -> set[str]:
    """The values now held by the page's boxes, which its visible text leaves out."""
    return {_normalise(value.strip().strip('"')) for value in BOX_VALUE.findall(view.outline)}


def check_evidence(action: Action, view: PageView, visited_text: list[str],
                   receipts: list[str] | None = None) -> list[str]:
    """Return the problems with a done or blocked claim; an empty list means it passes.

    done: the quote is in the current page's visible text (or is the exact value of a box, or was shown
    right after the agent pressed a button: a receipt), and every number in the answer and
    in each compared value is in the text of some visited page, as a whole number.
    blocked: the quote only.

    Limits: this shows that values were seen, not that they are the right ones (the judge must
    decide that). A number that appears anywhere on any page passes. Words without digits are
    not checked in the answer. Case is ignored. Currency signs and minus signs are not
    compared. "8" and "8.00", or "32GB" and "32 GB", count as different, which fails safely.
    Typed values do not show in page text unless the caller adds them to visited_text.
    """
    # Only claims that end a task can be checked.
    if action.action not in ("done", "blocked"):
        return ["Only done or blocked can be checked."]
    problems = []

    # The quote must be long enough and really on the current page.
    quote = _normalise(action.quote or "")
    if quote and quote in _box_values(view):
        pass  # the exact value of a box counts as proof, however short
    elif len(quote) < MIN_QUOTE and sum(c.isdigit() for c in quote) < 3:  # "£23.21" is short but clear
        problems.append(f"The quote is missing or shorter than {MIN_QUOTE} characters.")
    elif not any(_contains(_normalise(text), quote, joined=True) for text in [
            view.text, *((receipts or []) if action.action == "done" else [])]):
        problems.append("The quote is not in the visible text of the current page.")
    if action.action == "blocked":
        return problems

    # Every page seen, including the current one.
    pages = [_normalise(text) for text in [*visited_text, view.text]]

    def seen(value: str) -> bool:
        """Was this value on any page we visited?"""
        return any(_contains(page, value) for page in pages)

    # Every number in the answer must have been seen.
    if not (action.answer or "").strip():
        problems.append("There is no answer.")
    for number in _numbers(action.answer or ""):
        if not seen(number):
            problems.append(f"'{number}' in the answer was not visible on any page visited. Leave it out or find it.")

    # So must every value the agent says it compared.
    for item in action.compared or []:
        value = _normalise(item)
        if not value or seen(value):
            continue
        # A label such as "Item: $5.00" may be split over lines, so accept it if its numbers were seen.
        numbers = _numbers(item)
        if not numbers or not all(seen(n) for n in numbers):
            problems.append(f"The compared value '{item}' was not on any page visited.")
    return problems


# Words that ask for the smallest or largest of something.
SMALLEST = re.compile(r"\b(cheapest|lowest|least expensive|smallest|earliest|oldest)\b", re.IGNORECASE)
LARGEST = re.compile(r"\b(most expensive|dearest|highest|largest|biggest|latest|newest|most recent)\b", re.IGNORECASE)
# With one of these words, the plain minimum or maximum may be the wrong choice, so code stays out of it.
EXTRA_CONDITION = re.compile(
    r"\b(second|third|fourth|fifth|\d+(st|nd|rd|th)|next|in stock|available|under|over|above|below|between|"
    r"less than|more than|at least|at most|except|excluding|without|not|rated|rating|ratings|stars?)\b", re.IGNORECASE)
ABOUT_TIME = re.compile(r"\b(earliest|oldest|latest|newest|most recent)\b", re.IGNORECASE)
# An amount with a currency, such as $7.99 or Rs. 500, and dates that can be read in only one way.
# "1.299,00" is left out, because it is written in the other order.
MONEY = re.compile(r"(?:[$€£₹¥]|\b(?:Rs\.?|USD|EUR|GBP|INR)) ?(\d[\d,]*(?:\.\d+)?)(?![\d.,]*\d)", re.IGNORECASE)
DATES = [
    (re.compile(r"\b\d{4}-\d{2}-\d{2}\b"), ["%Y-%m-%d"]),
    (re.compile(r"\b\d{1,2} [A-Z][a-z]{2,8},? \d{4}\b"), ["%d %B %Y", "%d %b %Y"]),
    (re.compile(r"\b[A-Z][a-z]{2,8} \d{1,2},? \d{4}\b"), ["%B %d %Y", "%b %d %Y"]),
]


def _amounts(text: str) -> list[float]:
    """Every amount of money in a text."""
    return [float(found.replace(",", "")) for found in MONEY.findall(text)]


def _dates(text: str) -> list[date]:
    """Every clear date in a text. 03/04/2026 is left out, because it can mean two days."""
    found = []
    for pattern, formats in DATES:
        for match in pattern.findall(text):
            for style in formats:
                try:
                    found.append(datetime.strptime(match.replace(",", ""), style).date())
                    break
                except ValueError:
                    continue
    return found


def _wanted(task: str) -> tuple | None:
    """What the task asks for, as (min or max, how to read a value), or None if that is not clear."""
    small, large = SMALLEST.search(task), LARGEST.search(task)
    if bool(small) == bool(large) or EXTRA_CONDITION.search(task):
        return None  # neither, both, or an extra condition: leave it to the judge
    return (min if small else max), (_dates if ABOUT_TIME.search(task) else _amounts)


def check_choice(task: str, action: Action) -> list[str]:
    """Work out the cheapest, latest and so on from the compared values, and test the answer.

    It only speaks up when it is sure: each compared item must hold exactly one amount or date.
    """
    wanted = _wanted(task)
    if wanted is None or action.action != "done":
        return []
    pick, read = wanted
    values = [read(item) for item in action.compared or []]
    if len(values) < 2 or any(len(value) != 1 for value in values):
        return []
    best = pick(value[0] for value in values)
    stated = read(f"{action.answer} {action.quote}")
    # With no amount or date in the answer there is nothing to compare, so the judge decides.
    if not stated or best in stated:
        return []
    return [f"By your own compared values the right choice is {best}, but your answer gives something else."]


def choice_facts(task: str, action: Action, visited_text: list[str]) -> str:
    """List, in order, the amounts or dates on the page the choice was made from. For the judge."""
    wanted = _wanted(task)
    if wanted is None or not visited_text:
        return ""
    pick, read = wanted
    chosen = set(read(" ".join([*(action.compared or []), action.answer or ""])))
    # The page that shows most of the values the agent compared; the first one if several do.
    page = max(visited_text, key=lambda text: len(chosen & set(read(text))))
    values = sorted(set(read(page)), reverse=pick is max)
    return ", ".join(str(value) for value in values[:40]) if len(values) > 1 else ""


async def judge(
    llm: LLM, task: str, finish: FinishLine, action: Action, steps: list[Step], view: PageView,
    visited_text: list[str], facts: str = "", repeats: list[str] | None = None,
) -> Verdict:
    """Ask the judge model whether the task was really achieved."""
    return await llm.ask(judge_messages(task, finish, action, steps, view, visited_text, facts, repeats), Verdict)


def _normalise(text: str) -> str:
    """Same spacing, quote marks, digit grouping and case on both sides of a comparison."""
    text = unicodedata.normalize("NFKC", text)  # also turns non-breaking spaces into spaces
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")  # invisible characters
    text = text.translate(PLAIN_QUOTES)
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)  # 1,299 -> 1299
    return " ".join(text.split()).casefold()


def _contains(haystack: str, needle: str, joined: bool = False) -> bool:
    """Substring match that will not cut a word or number: 7.99 is not in 17.99 or 7.990."""
    # Forbid a letter, digit or decimal point right next to the match.
    pattern = re.escape(needle)
    if re.match(r"\w", needle[0]):
        pattern = r"(?<!\w)(?<!\d[.,])" + pattern
    # Pages can run words together ("In StockSee more"), so a quote may end inside such a word.
    if re.match(r"\w", needle[-1]) and not (joined and needle[-1].isalpha()):
        pattern += r"(?!\w)(?![.,]\d)"
    return re.search(pattern, haystack) is not None


def _numbers(text: str) -> list[str]:
    """The tokens containing a digit, without list numbering and step counts."""
    # List numbering is line based, so remove these before _normalise joins the lines.
    for pattern in NOT_CLAIMS:
        text = pattern.sub(" ", text)
    return [t for t in TOKEN.findall(_normalise(text)) if any(c.isdigit() for c in t)]
