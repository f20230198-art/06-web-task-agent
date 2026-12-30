import pytest

from agent.models import Action, FieldInfo, PageView
from agent.safety import SecretVault, SitePolicy, check_action, find_passwords, normalise_url


# Ways of writing a password in a task, and ordinary sentences.
@pytest.mark.parametrize("task, expected", [
    ("Log in with username tom and password: Secret1!", ["Secret1!"]),
    ("the password is secret_sauce.", ["secret_sauce"]),
    ("password secret_sauce, then buy something", ["secret_sauce"]),
    ("Password = 'two words'", ["two words"]),
    ("password is `a.b;c`.", ["a.b;c"]),
    ('use password "SuperSecretPassword!"', ["SuperSecretPassword!"]),
    ("user / pass: tom / Secret1!", ["Secret1!"]),
    ("username/password: tom/Secret1!", ["Secret1!"]),
    ("Sign in using `tom` / `Secret1!`.", ["Secret1!"]),
    ("Credentials to use are tom / Secret1!", ["Secret1!"]),
    ("login with tom and Secret1!", ["Secret1!"]),
    ("Log in as locked_out_user and secret_sauce", ["secret_sauce"]),
    ("pass: hunter2", ["hunter2"]),
    ("The password for tom is hunter2", ["hunter2"]),
    ("Log in as tom, use Secret1! as the password", ["Secret1!"]),
    ("password: abc123 and new password: xyz789", ["abc123", "xyz789"]),
    ("Click the password field and tell me its label", []),
    ("Test the password reset page", []),
    ("Find the password policy. Is the password protected?", []),
    ("I forgot my password, what now?", []),
    ("Enter the username and password to log in and check the cart", []),
    ("login with tom and check the orders", []),
    ("Pass the test on https://example.com/a1 / b2", []),
])
def test_finding_passwords_in_a_task(task, expected):
    """The right words are picked out as passwords."""
    assert find_passwords(task) == expected


def test_vault_masks_and_resolves():
    """A short password is hidden in the task and put back for typing."""
    vault = SecretVault('log in with password: p@ss "word1')
    assert vault.mask("typed p@ss here") == "typed p@ss here"  # 4 characters: too short to mask everywhere
    assert vault.mask("log in with password: p@ss \"word1") == 'log in with password: {{password}} "word1'
    assert vault.mask("p@ss") == "{{password}}"
    assert vault.mask("https://a.test/?pw=p%40ss&x=1") == "https://a.test/?pw={{password}}&x=1"
    assert vault.resolve("{{password}}") == "p@ss"
    assert vault.resolve("{{password9}}") == "{{password9}}"


def test_long_passwords_are_masked_everywhere():
    """A long password is hidden however it is written."""
    vault = SecretVault("password: Se cret")
    vault.add_user_text('long "one" & more', is_password=True)
    for text in ('saw long "one" & more.', r'{"a": "long \"one\" & more"}',
                 "?q=long%20%22one%22%20%26%20more", "?q=long+%22one%22+%26+more"):
        assert "one" not in vault.mask(text), text
    assert vault.mask(vault.mask('long "one" & more')) == "{{password2}}"


def test_a_password_cannot_mangle_placeholders():
    """Hiding a password does not damage the placeholders."""
    vault = SecretVault()
    vault.add_user_text("password", is_password=True)
    assert vault.mask("{{password}} or password") == "{{password}} or {{password}}"


def test_replies_count_as_user_values():
    """Only whole words the user wrote count as theirs."""
    vault = SecretVault("log in as locked_out_user, email me at a@b.com. Name is tom.")
    assert vault.user_supplied("locked_out_user")
    assert vault.user_supplied("a@b.com") and vault.user_supplied("tom")
    for other in ("standard_user", "locked", "b.com", "Tom", "{{password}}"):
        assert not vault.user_supplied(other), other
    vault.add_user_text("Secret1!", is_password=True)
    vault.add_user_text("try visual_user")
    assert vault.user_supplied("{{password}}") and vault.user_supplied("visual_user")


# Look-alike addresses must not be allowed.
@pytest.mark.parametrize("url, allowed", [
    ("https://saucedemo.com/a", True),
    ("http://www.saucedemo.com", True),
    ("https://SHOP.saucedemo.com:8443/x", True),
    ("https://saucedemo.com./", True),
    ("https://evil-saucedemo.com", False),
    ("https://saucedemo.com.evil.com", False),
    ("https://evil.com/?u=saucedemo.com", False),
    ("https://saucedemo.com@evil.com", False),
    ("https://evil.com\\@saucedemo.com", False),
    ("https://saucedemo.co", False),
    ("https://s\u0430ucedemo.com", False),  # a Cyrillic "a"
    ("ftp://saucedemo.com", False),
    ("javascript:alert(1)", False),
    ("saucedemo.com", False),
])
def test_similar_host_names(url, allowed):
    """Only the real site and its subdomains pass."""
    assert SitePolicy("https://www.saucedemo.com").allows(url) is allowed


def test_approving_a_site():
    """A site becomes allowed once the user approves it."""
    policy = SitePolicy("127.0.0.1:8000")
    assert not policy.allows("http://localhost:8000")
    policy.approve("localhost")
    assert policy.allows("http://localhost:9999/x")


def test_normalise_url():
    """Addresses are tidied, and unsafe ones refused."""
    assert normalise_url("  example.com/a?b=1 ") == "https://example.com/a?b=1"
    assert normalise_url("localhost:8000/x") == "https://localhost:8000/x"
    for bad in ("", "hello", "two words.com", "file:///etc/passwd", "javascript:alert(1)", "http://",
                "mailto:a@b.com", "http://a.com:999999"):
        with pytest.raises(ValueError):
            normalise_url(bad)


def check(name, ref=None, text=None, url=None, question=None, answer=None, task="log in as tom"):
    """Run check_action on a made-up page with a login box (e1) and a password box (e2)."""
    view = PageView(
        url="https://site.test", title="", outline="", text="", refs={"e1", "e2", "e3"},
        fields={"e1": FieldInfo(in_password_form=True), "e2": FieldInfo(is_password=True)},
    )
    action = Action(reason="", action=name, ref=ref, text=text, url=url, question=question,
                    answer=answer, quote=None, compared=None)
    return check_action(action, view, SecretVault(task), SitePolicy("https://site.test"))


def test_check_action():
    """Which actions are allowed and which are refused."""
    assert check("click", "e3") is None
    assert check("click", "e9") == "there is no element e9 on this page"
    assert check("click")
    # Typing rules.
    assert check("fill", "e3")
    assert check("fill", "e3", "anything") is None
    assert check("fill", "e1", "tom") is None
    assert check("fill", "e1", "admin")
    assert check("fill", "e1", "")  is None
    assert check("fill", "e2", "{{password}}", task="password: abc123") is None
    assert check("fill", "e2", "{{password2}}", task="password: abc123")
    assert check("fill", "e3", "{{password}}", task="password: abc123")  # not a login box
    # Keys, scrolling and addresses.
    assert check("press", text="Enter") is None
    assert check("press", "e1", "a")  # a letter would type around the fill rule
    assert check("scroll", text="down") is None and check("scroll")
    assert check("goto", url="https://site.test/x") is None
    assert check("goto", url="https://other.test")
    assert check("goto", url="nonsense")
    # Questions, finishing and the simple actions.
    assert check("ask_user") and check("done")
    assert check("ask_user", question="Which?") is None and check("done", answer="7") is None
    assert check("wait") is None and check("back") is None and check("blocked") is None


@pytest.mark.parametrize(("task", "expected"), [
    ("Log in at https://example.com/login.html", []),
    ("Log in at https://example.com/account/signin with tom / Secret42", ["Secret42"]),
    ("Sign in on http://127.0.0.1:8000/login-page, username tom, password Secret42", ["Secret42"]),
    ("Reset my password https://example.com/reset", []),
])
def test_part_of_an_address_is_not_a_password(task, expected):
    """The end of a web address must never be masked as if it were a password."""
    assert find_passwords(task) == expected
