"""Safety rules in plain code: hide passwords, stay on the task's site, check every action.

No browser and no model here.
"""
from __future__ import annotations

import ipaddress
import json
import re
from urllib.parse import quote, quote_plus, unquote_plus, urlsplit

from agent.models import Action, PageView

# Shorter passwords are not masked across pages: replacing "abc" everywhere would mangle them.
MIN_GLOBAL_MASK = 6

# Matches {{password}}, {{password2}} and so on.
PLACEHOLDER = re.compile(r"\{\{password(\d*)\}\}")

# A value in the task: inside quotes or backticks, or a run of characters without spaces.
QUOTED = r'"([^"\n]+)"|\'([^\'\n]+)\'|`([^`\n]+)`|“([^”\n]+)”|‘([^’\n]+)’'
VALUE = rf"(?:{QUOTED}|(\S+))"
FIRST = rf"(?:{QUOTED}|([^\s/,]+))"  # the first half of a "user / password" pair

# The word "password" and what may sit between it and the value.
WORD = r"(?:password|passwd|passcode|pwd)"
SEPARATOR = r"(?::|=|\bis\b\s*:?|\bof\b|-(?=\s))"

# "password: X", "pass = X", "password is X", "password for tom is X"
EXPLICIT = [
    re.compile(rf"\b(?:{WORD}|pass(?=\s*[:=]))\b\s*{SEPARATOR}\s*{VALUE}", re.IGNORECASE),
    re.compile(rf"\b{WORD}\s+(?:for|to)\s+(?:[^\s:=]+\s+){{1,3}}?(?:is\b|:|=)\s*:?\s*{VALUE}", re.IGNORECASE),
]
BARE = re.compile(rf"\b{WORD}\s+{VALUE}", re.IGNORECASE)  # "password X"
# "X as the password"
AS_PASSWORD = re.compile(rf"{VALUE}\s+as\s+(?:the\s+|my\s+|your\s+)?password\b", re.IGNORECASE)

# "username / password: tom / X"
HEADER_PAIR = re.compile(
    rf"\b(?:user(?:[ _-]?name)?|e-?mail|login|id)\s*(?:/|&|\band\b)\s*pass(?:word)?\b"
    rf"(?P<sep>\s*(?::|=|\bis\b|\bare\b))?\s*{FIRST}\s*(?:/|,|\band\b)\s*{VALUE}",
    re.IGNORECASE,
)
# "log in with tom and X", "sign in as tom / X", "credentials: tom/X"
LOGIN_PAIR = re.compile(
    rf"\b(?:log ?-?in|sign ?-?in|credentials)\b(?:\s+(?:to|into|on|at)\s+\S+)?"
    rf"\s*(?:with\b|as\b|using\b|are\b|:|=)?\s*{FIRST}(?P<sep>\s*/\s*|\s+and\s+){VALUE}",
    re.IGNORECASE,
)
# "`tom` / `X`" or "tom / X" anywhere in a task that talks about logging in
SLASH_PAIR = re.compile(rf"(?<!\S){FIRST}\s+/\s+{VALUE}")
LOGIN_WORDS = re.compile(r"\b(?:log ?-?in|sign ?-?in|credentials|password|account|user)", re.IGNORECASE)

# Words that follow "password" in ordinary sentences and are not passwords.
NOT_PASSWORDS = frozenset(
    """a again also an and are as at authentication based be been below box boxes but button by can change
    changes combination confirmation correct could current dialog do does email empty error expired expiry
    field fields first for form from given had has have he her here hint his i if in incorrect input invalid
    is it its last length link log login manager may message might mismatch must my new next no not of old
    on one only or our page please policy prompt protected provided recovery required requirement
    requirements reset resets rules same screen section security she should sign so strength text that the
    their then there these they this those to two user username valid value was we when will with without
    would wrong you your""".split()  # noqa: SIM905
)


def _value(groups: tuple[str | None, ...]) -> tuple[str, bool]:
    """Pick the matched value out of the six VALUE groups. Returns (value, was_quoted)."""
    for found in groups[:5]:
        if found:
            return found, True
    return (groups[5] or "").lstrip("(").rstrip(".,;:?)]}\"'"), False


def _looks_like_password(value: str) -> bool:
    """Has a digit, a symbol or a capital in the middle, and is not an address."""
    if len(value) < 4 or "://" in value or re.fullmatch(r"[^@\s]+@[^@\s]+\.\w+", value):
        return False
    return bool(re.search(r"[\d!@#$%^&*_]|[a-z][A-Z]", value))


ADDRESS_PASSWORD = re.compile(r"[?&](?:password|passwd|passcode|pwd|pass)=([^&#\s]+)", re.IGNORECASE)


def find_passwords(text: str) -> list[str]:
    """Passwords written in a task or reply, in the order they appear."""
    # A password inside a web address, such as ?user=tom&password=X.
    in_address = [(m.start(), unquote_plus(m[1])) for m in ADDRESS_PASSWORD.finditer(text)]
    # Web addresses are blanked next: in "log in at site.com/login" the last part is no password.
    text = re.sub(r"https?://\S+", lambda match: "\0" * len(match[0]), text)
    found: list[tuple[int, str]] = in_address
    headers: list[range] = []

    # Save a match unless it is just an ordinary word or symbol.
    def keep(position: int, value: str, quoted: bool) -> None:
        if not value or "\0" in value or PLACEHOLDER.fullmatch(value):
            return
        ordinary = value.lower() in NOT_PASSWORDS or not any(c.isalnum() for c in value)  # "=", "-"
        if ordinary and not quoted:
            return
        found.append((position, value))

    # Try each way of writing a password, one pattern after another.
    for match in HEADER_PAIR.finditer(text):
        groups = match.groups()[1:]
        value, quoted = _value(groups[6:])
        if match["sep"] or quoted or _looks_like_password(value):
            headers.append(range(match.start(), match.end()))
            keep(match.start(), value, quoted)

    for match in LOGIN_PAIR.finditer(text):
        groups = match.groups()
        value, quoted = _value(groups[7:])
        if quoted or _looks_like_password(value) or ("/" in match["sep"] and len(value) >= 3):
            keep(match.start(), value, quoted)

    if LOGIN_WORDS.search(text):
        for match in SLASH_PAIR.finditer(text):
            value, quoted = _value(match.groups()[6:])
            if (quoted and match[0][0] in "\"'`“‘") or _looks_like_password(value):
                keep(match.start(), value, quoted)

    for pattern in [*EXPLICIT, BARE]:
        for match in pattern.finditer(text):
            if not any(match.start() in span for span in headers):
                keep(match.start(), *_value(match.groups()))

    for match in AS_PASSWORD.finditer(text):
        value, quoted = _value(match.groups())
        if quoted or _looks_like_password(value):
            keep(match.start(), value, quoted)

    # Return them in order of appearance, without repeats.
    return list(dict.fromkeys(value for _, value in sorted(found, key=lambda item: item[0])))


# Questions whose reply is a password, and questions whose reply may include one.
ASKS_PASSWORD = re.compile(r"\b(?:pass ?words?|pass ?codes?|passphrase|pin)\b", re.IGNORECASE)
ASKS_LOGIN = re.compile(r"\b(?:credentials?|accounts?|log ?-?in|sign ?-?in|user ?names?)\b", re.IGNORECASE)
# Short replies that are answers, not passwords.
PLAIN_REPLIES = {"yes", "y", "ok", "okay", "sure", "no", "n", "nope", "stop", "cancel"}


def passwords_in_reply(question: str, reply: str) -> list[str]:
    """Passwords in a reply, using the question as a clue: "tom Zebra42" does not say which is which."""
    found = find_passwords(reply)
    asks_password = ASKS_PASSWORD.search(question) is not None
    if found or not (asks_password or ASKS_LOGIN.search(question)):
        return found
    words = [word.strip("\"'`,.;:()") for word in reply.split()]
    likely = [word for word in words if _looks_like_password(word) and re.search(r"[A-Za-z]", word)]
    if likely or not asks_password:
        return likely
    # A bare "secret" or "tom secret" after a password question.
    last = reply.split()[-1] if reply.split() else ""
    return [last] if len(words) <= 2 and words[-1].casefold().strip("!") not in PLAIN_REPLIES else []


def _variants(secret: str) -> set[str]:
    """The ways one value can be written in JSON, in an address, or in a form sent by a browser."""
    return {secret, json.dumps(secret)[1:-1], quote(secret, safe=""), quote_plus(secret),
            quote(secret, safe="!*'()"), quote_plus(secret, safe="*").replace("~", "%7E")}


def _replace(text: str, replacements: dict[str, str]) -> str:
    """Replace all keys at once, longest first, never touching an existing placeholder."""
    names = "|".join(re.escape(key) for key in sorted(replacements, key=len, reverse=True))
    return re.sub(rf"{PLACEHOLDER.pattern}|{names}", lambda m: replacements.get(m[0], m[0]), text)


class SecretVault:
    """Keeps the real passwords. Everyone else sees {{password}}, {{password2}} and so on."""

    def __init__(self, task: str = "") -> None:
        """Start with no passwords, then read the task."""
        self._secrets: dict[str, str] = {}  # real value -> placeholder
        self._sites: dict[str, SitePolicy] = {}  # placeholder -> where it may be typed
        self._user_texts: list[str] = []
        if task:
            self.add_user_text(task)

    def add_user_text(self, text: str, is_password: bool = False) -> None:
        """Remember something the user wrote. With is_password the whole text is a secret."""
        self._user_texts.append(text)
        # Give every new password its own placeholder.
        for value in [text.strip()] if is_password else find_passwords(text):
            if value and value not in self._secrets:
                number = len(self._secrets) + 1
                self._secrets[value] = "{{password}}" if number == 1 else f"{{{{password{number}}}}}"

    def mask(self, text: str) -> str:
        """Replace real passwords with their placeholders."""
        # Nothing to hide, or the whole text is one password.
        if not self._secrets or not text:
            return text
        if text in self._secrets:
            return self._secrets[text]
        # The user's own messages are masked even when the password is too short for the rule below.
        for message in self._user_texts:
            # A reply that is only a password is handled below; here it would mangle other words.
            if message and message.strip() not in self._secrets and message in text:
                text = _replace(text, {message: self._mask_message(message)})
        # Long passwords: hide them wherever they appear, however written.
        long_ones = {
            variant: placeholder
            for secret, placeholder in self._secrets.items()
            if len(secret) >= MIN_GLOBAL_MASK
            for variant in _variants(secret)
        }
        if long_ones:
            text = _replace(text, long_ones)
        for secret, placeholder in self._secrets.items():
            if len(secret) < MIN_GLOBAL_MASK:  # short ones: only as a whole value in an address
                for variant in _variants(secret):  # placeholders have no "\", so sub() takes them as is
                    text = re.sub(rf"(?<==){re.escape(variant)}(?=&|#|$)", placeholder, text)
        return text

    def _mask_message(self, message: str) -> str:
        """Mask every password, of any length, where it stands as a word in a user's message."""
        if message.strip() in self._secrets:
            return self._secrets[message.strip()]
        names = "|".join(re.escape(s) for s in sorted(self._secrets, key=len, reverse=True))
        pattern = rf"{PLACEHOLDER.pattern}|(?<!\w)(?:{names})(?!\w)"
        return re.sub(pattern, lambda m: self._secrets.get(m[0], m[0]), message)

    def resolve(self, text: str) -> str:
        """Put real passwords back. Call only just before typing."""
        values = {placeholder: secret for secret, placeholder in self._secrets.items()}
        return PLACEHOLDER.sub(lambda m: values.get(m[0], m[0]), text)

    def long_secrets(self) -> list[str]:
        """Passwords long enough to look for in a page, for hiding them in pictures."""
        return [secret for secret in self._secrets if len(secret) >= MIN_GLOBAL_MASK]

    def contains_secret(self, text: str) -> bool:
        """Is one of the real passwords in this text, in any of its written forms?"""
        return any(variant in text for secret in self._secrets for variant in _variants(secret))

    def bind(self, url: str) -> None:
        """Passwords that have no site yet belong to this one."""
        for placeholder in self._secrets.values():
            if placeholder not in self._sites:
                self._sites[placeholder] = SitePolicy(url)

    def may_type_on(self, text: str, url: str) -> bool:
        """Does every password in this text belong to the site it is about to be typed on?"""
        for match in PLACEHOLDER.finditer(text):
            site = self._sites.get(match[0])
            if site is None or not site.allows(url):
                return False
            # A password given for a secure address must not go to the open http version.
            if site.start_url.startswith("https:") and not url.startswith("https:"):
                return False
        return True

    def allow_on(self, text: str, host: str) -> None:
        """The user agreed that the passwords in this text may be used on one more site."""
        for match in PLACEHOLDER.finditer(text):
            if match[0] in self._sites:
                self._sites[match[0]].approve(host)
                self._sites[match[0]].start_url = ""  # the user saw the address and agreed to it

    def is_secret(self, value: str) -> bool:
        """Is this exact value one of the passwords?"""
        return value in self._secrets

    def user_supplied(self, value: str) -> bool:
        """Did the user write this value, as a whole word, in the task or a reply?"""
        # Look for the value as a whole word in what the user wrote.
        value = self.resolve(value)
        if not value or value in self._secrets:
            return True
        pattern = rf"(?<![\w@-])(?<!\w\.){re.escape(value)}(?![\w@-]|\.\w)"
        return any(re.search(pattern, message) for message in self._user_texts)


def normalise_url(url: str) -> str:
    """Return a clean http(s) address, adding https:// if no scheme was given."""
    # Reject empty text, then add https:// if it is missing.
    url = (url or "").strip()
    if not url or re.search(r"[\s\\]", url):  # browsers read "\" as "/", so refuse it
        raise ValueError("not a web address")
    has_scheme = re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:(?!\d)", url)
    if not has_scheme:
        url = "https://" + url
    # Split the address and refuse anything that is not plain web.
    parts = urlsplit(url)
    _ = parts.port  # reading it raises ValueError for a bad port
    host = parts.hostname
    if parts.scheme not in ("http", "https") or not host or parts.username is not None:
        raise ValueError("only http and https addresses with a host are allowed")
    if not has_scheme and "." not in host and host != "localhost":
        raise ValueError("not a web address")
    return parts.geturl()


def _host(url: str) -> str:
    """The host of an address in one standard spelling, without "www."."""
    host = urlsplit(normalise_url(url)).hostname.rstrip(".")
    try:
        host = host.encode("idna").decode()
    except UnicodeError:
        raise ValueError("bad host name") from None
    return host.removeprefix("www.")


def is_private(url: str) -> bool:
    """Does this address belong to this computer or the local network, such as a router page?"""
    host = (urlsplit(url).hostname or "").rstrip(".").lower()
    try:
        return not ipaddress.ip_address(host).is_global
    except ValueError:  # a name, not a number
        return "." not in host or host.endswith((".localhost", ".local", ".internal", ".lan"))


class SitePolicy:
    """Which sites the agent may visit: the start site, its subdomains, and approved ones."""

    def __init__(self, start_url: str) -> None:
        """The start site is the first allowed site."""
        self.start_url = start_url
        self._hosts = {_host(start_url)}

    def allows(self, url: str) -> bool:
        """Is this address on an allowed site or one of its subdomains?"""
        if not url.lower().startswith(("http://", "https://")):
            return False
        try:
            host = _host(url)
        except ValueError:
            return False
        return any(host == allowed or host.endswith("." + allowed) for allowed in self._hosts)

    def approve(self, url_or_host: str) -> None:
        """Add a site the user has agreed to."""
        self._hosts.add(_host(url_or_host))


# Single keys only. A letter as a "key" would let text be typed around the fill rules.
KEYS = frozenset(
    "Enter Tab Escape Space Backspace Delete ArrowUp ArrowDown ArrowLeft ArrowRight "  # noqa: SIM905
    "PageUp PageDown Home End Shift+Tab".split()
)


def check_action(action: Action, view: PageView, vault: SecretVault, policy: SitePolicy) -> str | None:
    """Return None if the action is allowed, otherwise a short reason for the model."""
    # Is something missing, or does the ID not exist on the page?
    name = action.action
    if name in ("click", "fill", "select") and not action.ref:
        return f"{name} needs a ref from the page outline"
    if action.ref and name in ("click", "fill", "select", "press") and action.ref not in view.refs:
        return f"there is no element {action.ref} on this page"
    if name in ("fill", "select") and action.text is None:
        return f"{name} needs text"
    if name == "press" and action.text not in KEYS:
        return "press needs one of these keys: " + ", ".join(sorted(KEYS))
    if name == "scroll" and action.text not in ("up", "down"):
        return "scroll needs text 'up' or 'down'"
    if name == "ask_user" and not action.question:
        return "ask_user needs a question"
    if name == "done" and not action.answer:
        return "done needs an answer"
    # Going to an address: it must be on an allowed site.
    if name == "goto":
        try:
            url = normalise_url(action.url or "")
        except ValueError:
            return "goto needs a full http or https address"
        if not policy.allows(url):
            return "that address is on another site, which needs the user's approval"
    # Typing: in login forms, only what the user gave.
    if name == "fill":
        field = view.fields.get(action.ref)
        login_box = field is not None and (field.is_password or field.in_password_form)
        if PLACEHOLDER.search(action.text) and not login_box:
            return "a password may only be typed into a login or password form"
        if login_box and not vault.user_supplied(action.text):
            return (
                "this is a login or password form: only values the user gave may be typed here. "
                "Ask the user if you need another value"
            )
    return None
