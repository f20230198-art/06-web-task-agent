"""One test for each problem found in REVIEW.md, so none of them can come back."""
import pytest

import agent.browser
from agent.config import Settings
from agent.loop import run_task
from agent.models import Outcome
from agent.safety import SecretVault, passwords_in_reply
from tests.test_loop import FakeModel, FakeUser, log_of, site, step  # noqa: F401

END = step("blocked", quote="Coupon password", question="Stop here")


@pytest.fixture
def settings(tmp_path, monkeypatch):
    """Short timeouts, and reports in a temporary folder."""
    monkeypatch.setattr(agent.browser, "ACTION_TIMEOUT", 1500)
    return Settings(runs_dir=tmp_path, max_steps=10, max_seconds=60)


@pytest.mark.parametrize(("question", "reply", "expected"), [
    ("What is the passcode?", "Zebra42secret", ["Zebra42secret"]),
    ("What is the password?", "use Zebra42secret please", ["Zebra42secret"]),
    ("Another account?", "tom Zebra42secret", ["Zebra42secret"]),
    ("What is the password?", "tom secret", ["secret"]),
    ("Should I reset the password?", "yes", []),
    ("Which account number?", "12345678", []),
    ("Which colour?", "blue42", []),
])
def test_passwords_in_replies_are_found(question, reply, expected):
    assert passwords_in_reply(question, reply) == expected


def test_short_secret_reply_does_not_mangle_other_words():
    vault = SecretVault("log in as standard_user")
    vault.add_user_text("user", is_password=True)
    assert vault.mask("standard_user") == "standard_user"


async def run(site, settings, user, *script, final=False, page="approvals.html", task="Look at"):  # noqa: F811
    url = f"{site}/{page}"
    model = FakeModel(url, *script, final=final)
    return await run_task(f"{task} {url}", user, settings, model), model


async def test_reply_password_never_reaches_the_model(site, settings):  # noqa: F811
    script = [step("blocked", quote="Coupon password", question="Another account?"), END]
    _, model = await run(site, settings, FakeUser("tom Zebra42secret", "no"), *script)
    assert len(model.sent) == 3 and not any("Zebra42secret" in prompt for prompt in model.sent)


async def test_enter_key_needs_approval_too(site, settings):  # noqa: F811
    user = FakeUser("Decline", "no")
    script = [step("click", ("button", "Next")), step("press", ("button", "Finish"), text="Enter"),
              step("blocked", quote="Colour Red Blue", question="Stop")]
    result, _ = await run(site, settings, user, *script, page="steps.html")
    assert "Finish" in user.asked[0][0] and "did not allow" in log_of(result)[2]["note"]


async def test_agent_cannot_write_its_own_proof(site, settings):  # noqa: F811
    words = "Order 98765 confirmed, total $42.99"
    script = [step("fill", ("textbox", "Note"), text=words), step("done", answer=words, quote=words)]
    result, model = await run(site, settings, FakeUser(), *script)
    assert result.outcome is Outcome.UNVERIFIED and model.judged == 0


async def test_each_final_step_is_approved_separately(site, settings):  # noqa: F811
    user = FakeUser("Approve", "Decline", "Decline", "no")
    script = [step("click", ("button", "Submit feedback")), step("click", ("button", "Delete account")),
              step("click", ("button", "Place order")), END]
    # The password box makes "Submit" count as a login button, so only the other two are asked about.
    result, _ = await run(site, settings, user, *script)
    questions = " ".join(question for question, _ in user.asked)
    assert "Delete account" in questions and "Place order" in questions
    assert "deleted" not in str(log_of(result)[3]["note"])


async def test_unrelated_popup_question_is_not_accepted(site, settings):  # noqa: F811
    user = FakeUser("Decline")
    script = [step("click", ("button", "Continue")), step("done", answer="Kept", quote="Card was kept")]
    result, _ = await run(site, settings, user, *script, final=True, task="Order from")
    assert "saved card" in user.asked[0][0] and result.outcome is Outcome.SUCCESS


async def test_three_different_questions_are_allowed(site, settings):  # noqa: F811
    user = FakeUser("a", "b", "c", "no")
    script = [step("ask_user", question=f"Question {n}") for n in range(3)]
    await run(site, settings, user, *script, END)
    assert [question.split("\n")[0] for question, _ in user.asked[:3]] == ["Question 0", "Question 1", "Question 2"]
