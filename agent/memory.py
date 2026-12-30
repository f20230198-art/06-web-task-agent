"""What the agent remembers: key lines from earlier pages, and which buttons it already pressed."""
from __future__ import annotations

import re

from agent.models import PageView

# Size limits, so that remembering stays cheap.
MAX_PAGES = 4
MAX_PAGE_FACTS = 1200
MAX_FACTS = 3000

# Buttons that can be pressed again without doing anything twice.
HARMLESS = re.compile(
    r"\b(search|find|filter|sort|next|previous|prev|page|log ?in|sign ?in|log ?out|show|view|see|open|close|menu|more|"
    r"accept|reject|decline|allow|dismiss|ok|got it|no thanks|continue|back|home|checkout|cart|start|load|refresh|"
    r"play|pause|expand|details|remove|cancel|edit|cookies?|only necessary)\b", re.IGNORECASE)
# Links and buttons that clearly do something, whatever other words they hold.
ACTING = re.compile(r"\b(add|buy|order|book now|pay|purchase|submit|send|place|reserve|donate)\b", re.IGNORECASE)
# The user asked for more than one.
WANTS_SEVERAL = re.compile(
    r"\b(two|three|four|five|six|twice|times|pair|both|each|every|all|quantity|\d+ (?:of|x|copies|pieces|units))\b",
    re.IGNORECASE)


def does_something(label: str) -> bool:
    """Could pressing this twice do a thing twice, such as adding or ordering?"""
    if ACTING.search(label):
        return True
    # An unknown button counts, because shops use many words. An unknown link does not.
    return label.startswith("button") and bool(re.search(r'"[^"]*[^\W\d_]', label)) and not HARMLESS.search(label)


def key_lines(text: str) -> str:
    """The lines with a number in them, each with the short line before it, which is often its name."""
    kept: list[str] = []
    before = ""
    for line in (line.strip() for line in text.splitlines()):
        if re.search(r"\d", line):
            if before and before not in kept[-2:] and len(before) <= 120:
                kept.append(before)
            kept.append(line[:200])
        before = line or before  # skip empty lines
    return "\n".join(kept)[:MAX_PAGE_FACTS]


class Memory:
    """Everything remembered during one task. All text in it is already masked."""

    def __init__(self, task: str) -> None:
        """Start empty."""
        self.wants_several = bool(WANTS_SEVERAL.search(task))
        self.pages: dict[str, str] = {}     # address -> key lines
        self.receipts: list[tuple[str, str]] = []  # (button, text shown right after pressing it)
        self._reached: dict[str, str] = {}  # address -> the button that led there
        self._pressed: dict[tuple[str, str], int] = {}  # (button, item) -> how often it was pressed
        self._reopened: list[str] = []
        self._warned: set[str] = set()

    def saw(self, view: PageView) -> None:
        """Keep the key lines of a page. The newest page comes last."""
        lines = key_lines(view.text)
        if lines:
            self.pages.pop(view.url, None)
            self.pages[view.url] = lines

    def facts(self, view: PageView) -> str:
        """Key lines from the last few other pages, for the planner."""
        others = [(url, lines) for url, lines in self.pages.items() if url != view.url and lines not in view.text]
        parts = [f"{url}\n{lines}" for url, lines in others[-MAX_PAGES:]]
        # What a button led to matters most, so it comes first and in full.
        parts += [f"Shown right after {label}:\n{text[:400]}" for label, text in self.receipts[-2:] if text != view.text]
        return "\n\n".join(reversed(parts))[:MAX_FACTS]

    def repeat_warning(self, action: str, label: str, item: str | None, url: str | None) -> str | None:
        """Say so if this step would do something a second time."""
        if self.wants_several:
            return None
        # Opening an address that a button led to sends the same request again.
        if action == "goto" and url and (button := self._reached.get(url.rstrip("/"))):
            return f"opening {url} again may repeat {button}"
        # Pressing the same button for the same item. Without a clear item there is no warning.
        if action in ("click", "press") and item and self._pressed.get((label, item)):
            return f"you already pressed {label} for this item"
        return None

    def first_warning(self, warning: str) -> bool:
        """True the first time a warning is given."""
        new = warning not in self._warned
        self._warned.add(warning)
        return new

    def did(self, action: str, label: str, item: str | None, before: PageView, after: PageView) -> None:
        """Note a step that changed the page."""
        address = after.url.rstrip("/")
        if action == "goto" and address in self._reached:
            self._reopened.append(f"the address reached by {self._reached[address]} was opened again")
        # Login forms are left out: a second try after a mistake is normal.
        logging_in = any(field.is_password for field in before.fields.values())
        if action not in ("click", "press") or logging_in or not does_something(label):
            return
        self.receipts.append((label, after.text))
        moved = address != before.url.rstrip("/")
        if moved:
            self._reached[address] = label
        # On the same page a second press is often a corrected form, so only a real move counts.
        if item and moved:
            self._pressed[(label, item)] = self._pressed.get((label, item), 0) + 1

    def repeats(self) -> list[str]:
        """What happened more than once, for the judge."""
        pressed = [f"{label} was pressed {count} times for: {item}"
                   for (label, item), count in self._pressed.items() if count > 1]
        return pressed + self._reopened
