"""Checks a claimed result: first with plain code, then with a separate judge model."""
from __future__ import annotations

import re
import unicodedata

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


def check_evidence(action: Action, view: PageView, visited_text: list[str]) -> list[str]:
    """Return the problems with a done or blocked claim; an empty list means it passes.

    done: the quote is in the current page's visible text (or is the exact value of a box), and every number in the answer and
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
    elif not _contains(_normalise(view.text), quote, joined=True):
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


async def judge(
    llm: LLM, task: str, finish: FinishLine, action: Action, steps: list[Step], view: PageView,
    visited_text: list[str],
) -> Verdict:
    """Ask the judge model whether the task was really achieved."""
    return await llm.ask(judge_messages(task, finish, action, steps, view, visited_text), Verdict)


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
