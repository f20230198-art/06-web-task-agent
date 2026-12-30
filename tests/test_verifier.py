"""Verifier tests: false claims are rejected, honest ones pass."""
import pytest

from agent.models import Action, FinishLine, PageView, Verdict
from agent.verifier import check_choice, check_evidence, choice_facts, judge

# Made-up text of two visited pages.
PRODUCTS = "Onesie\n$7.99\nJacket\n$49.99\nBike Light\n$9.99"
FINAL = "Thank you for your order!\nYour order has been dispatched."


def action(**values):
    """Build a claim with unused fields empty."""
    empty = dict.fromkeys(Action.model_fields)
    return Action(**{**empty, "reason": "r", "action": "done", **values})


def view(text=FINAL):
    """Build a page with the given visible text."""
    return PageView(url="http://shop.test/", title="t", outline="", text=text)


def check(answer, quote="Thank you for your order!", compared=None, text=FINAL, visited=(PRODUCTS,)):
    """Run the code check on a "done" claim."""
    claim = action(answer=answer, quote=quote, compared=compared)
    return check_evidence(claim, view(text), list(visited))


def test_honest_done_passes():
    """A true claim has no problems."""
    assert check("Bought the Onesie for $7.99.", compared=["$7.99", "$49.99", "Bike Light: $9.99"]) == []


def test_prose_answer_need_not_be_on_the_page():
    """Ordinary words and step numbers are not treated as claims."""
    assert check("I placed the order and the shop confirmed it.") == []
    assert check("Done in 14 steps:\n1. Logged in\n2. Ordered (step 2) {{password2}}") == []


def test_false_done_is_rejected():
    """Claiming success on the wrong page fails."""
    problems = check("Order placed.", text="Your cart\nCheckout")
    assert problems == ["The quote is not in the visible text of the current page."]


@pytest.mark.parametrize("quote", [None, "", "   ", "order", "Thank you for your refund!"])
def test_bad_quotes(quote):
    """Missing, short or invented quotes fail."""
    assert check("ok", quote=quote)


@pytest.mark.parametrize("page", ["$17.99", "$7.990", "$7.99.1", "1,007.99", "7,999"])
def test_near_miss_numbers(page):
    """A similar but different number does not count."""
    assert check("It costs $7.99.", visited=[page])


@pytest.mark.parametrize("page", ["Price: $7.99.", "$7.99, in stock", "(7.99)"])
def test_exact_numbers(page):
    """The same number next to punctuation does count."""
    assert check("It costs $7.99.", visited=[page]) == []


def test_quote_cannot_cut_a_number():
    """A quote may not stop halfway through a number."""
    assert check("ok", quote="Total: $7.99", text="Total: $7.990")


def test_quote_ignores_spacing_case_and_curly_quotes():
    """Small layout differences do not matter."""
    text = "You\u2019ve  logged\u00a0into\na SECURE area!"
    assert check("ok", quote="You've logged into a secure area!", text=text) == []


def test_thousands_separator_and_ids():
    """1,299 equals 1299, and IDs must match fully."""
    assert check("Total 1299, ref INV-2024-01", visited=["Total $1,299 INV-2024-01"]) == []
    assert check("ref INV-2024-02", visited=["INV-2024-01"])


def test_compared_value_must_have_been_seen():
    """Invented comparison values fail."""
    assert check("The Onesie.", compared=["$7.99", "$5.00"])
    assert check("The Onesie.", compared=["Backpack"])


def test_empty_answer_and_wrong_action():
    """No answer, or a non-final action, fails."""
    assert check("")
    assert check_evidence(action(action="click"), view(), [])


def test_blocked_needs_only_the_quote():
    """Being blocked only needs proof from the page."""
    locked = view("Sorry, this user has been locked out.")
    claim = action(action="blocked", quote="this user has been locked out", question="Code 999?")
    assert check_evidence(claim, locked, []) == []
    assert check_evidence(claim, view(), [])


async def test_judge_asks_for_a_verdict():
    """The judge function asks the model for a Verdict."""
    class FakeLLM:
        """A stand-in model that always says no."""
        async def ask(self, messages, reply_type):
            """Check the request and reply."""
            assert reply_type is Verdict and messages[0]["role"] == "system"
            return Verdict(reason="no", achieved=False)

    finish = FinishLine(success_looks_like="x", start_url=None, final_step_requested=False)
    verdict = await judge(FakeLLM(), "t", finish, action(), [], view(), [])
    assert verdict.achieved is False


def test_exact_box_value_is_accepted_as_proof():
    """A typed number is proved by the box that holds it, and only by the whole value."""
    view = PageView(url="u", title="t", text="Number", outline='- spinbutton "Amount" [active] [ref=e13]: "4271"')
    claim = dict.fromkeys(["ref", "text", "url", "question", "compared"])
    good = Action(reason="r", action="done", answer="It holds 4271", quote="4271", **claim)
    assert check_evidence(good, view, ["4271"]) == []
    assert check_evidence(good.model_copy(update={"quote": "427"}), view, ["4271"])


def test_page_text_cannot_pose_as_a_box_value():
    """A short piece of ordinary text is still not enough."""
    view = PageView(url="u", title="t", text="Paid", outline="- paragraph [ref=e2]: Paid")
    claim = dict.fromkeys(["ref", "text", "url", "question", "compared"])
    assert check_evidence(Action(reason="r", action="done", answer="ok", quote="Paid", **claim), view, [])


def _claim(quote, answer="Fine"):
    """A done claim with only a quote and an answer."""
    empty = dict.fromkeys(["ref", "text", "url", "question", "compared"])
    return Action(reason="r", action="done", answer=answer, quote=quote, **empty)


def test_quote_may_run_into_other_words_but_not_other_numbers():
    """Ads can glue text onto a word; numbers and word beginnings must still match exactly."""
    view = PageView(url="u", title="t", outline="", text="Availability: In StockIn Stock Products unsuccessful login $7.990")
    assert check_evidence(_claim("Availability: In Stock"), view, []) == []
    assert check_evidence(_claim("successful login"), view, [])
    assert check_evidence(_claim("$7.99"), view, [])


def test_short_price_is_a_clear_quote():
    """A price is proof even though it is short; a short word is not."""
    view = PageView(url="u", title="t", outline="", text="Book £23.21 Sale")
    assert check_evidence(_claim("£23.21"), view, []) == []
    assert check_evidence(_claim("Sale"), view, [])


@pytest.mark.parametrize(("task", "compared", "answer", "fine"), [
    ("buy the cheapest pen", ["Red: $2.50", "Blue: $1.99"], "Blue at $1.99", True),
    ("buy the cheapest pen", ["Red: $2.50", "Blue: $1.99"], "Red at $2.50", False),
    ("the most expensive book", ["A Rs. 1,200", "B Rs. 900"], "B, Rs. 900", False),
    ("total of the latest invoice", ["INV-1, 3 October 2026", "INV-2, Dec 9, 2026"], "INV-1 of 3 October 2026", False),
    ("total of the latest invoice", ["INV-1, 3 October 2026", "INV-2, 2026-12-09"], "INV-2 of 9 December 2026", True),
    # Not sure, so the code says nothing and leaves it to the judge.
    ("buy the cheapest pen", ["Red: $2.50 or $1", "Blue: $1.99"], "Red at $2.50", True),
    ("buy the cheapest pen", ["Red", "Blue"], "Red at $2.50", True),
    ("the latest and cheapest", ["$1", "$2"], "$2", True),
    ("buy a pen", ["$1", "$2"], "$2", True),
])
def test_code_works_out_the_right_choice(task, compared, answer, fine):
    """Cheapest and latest are calculated, but only when every value is clear."""
    claim = _claim("anything", answer).model_copy(update={"compared": compared})
    assert (check_choice(task, claim) == []) is fine


def test_judge_gets_values_the_agent_left_out():
    """A cheaper item that the agent did not mention is still shown to the judge."""
    claim = _claim("x", "Red at $2.50").model_copy(update={"compared": ["Red: $2.50", "Green: $3"]})
    facts = choice_facts("buy the cheapest pen", claim, ["Home", "Red $2.50 Green $3.00 Blue $1.99"])
    assert facts == "1.99, 2.5, 3.0"
