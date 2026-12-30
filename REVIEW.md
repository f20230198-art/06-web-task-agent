# REVIEW

**Status on 30 Dec, 10:50:** findings 1 to 10 and 12 are fixed, and 1 to 10 have tests (`tests/test_review_fixes.py`, and `tests/test_bot.py` for 9). For 13, the user's replies now appear in the step log the judge sees. 11 is listed in `LIMITS.md`. The table below describes the code before the fixes.

Later real runs found two more problems, also fixed: the judge could not see the pages visited, so it rejected correct purchases; and an earlier rejected "done" in the log counted against a correct one.

Reviewed 30 Dec, about 10:35: `loop.py`, `bot.py`, `llm.py`, `prompts.py`, `verifier.py`, `cli.py`, `config.py`, `tests/live_tasks.py`.

"Reproduced" means a small script with the real loop, a real browser, local pages and a scripted fake model. The fake judge always agrees, so a `SUCCESS` below shows that the **code** let it through; a real judge might still object. No real model or Telegram calls were made. Line numbers are as read at review time.

## Findings, most serious first

| # | Severity | Where | Failing case | Reproduced | Suggested fix |
|---|---|---|---|---|---|
| 1 | High (secrets) | `loop.py:227-236` | A password in a reply reaches the model unmasked. (a) Question "What is the passcode?", reply `Zebra42secret`. (b) Question "What is the password?", reply `use Zebra42secret please` (3 words). (c) After a lockout, question "Another account?", reply `tom Zebra42secret`. All three appear in the next prompts. The "blocked" question invites exactly (c). `bot.py:263` also only deletes the message if the question says "password". | Yes, all three (prompts; the report stayed clean because the reply is not saved there) | Treat a reply as possibly secret when the question mentions password, passcode, PIN, account, login or credentials, or when the current page has a password box. Then mask every word in it that looks like a password (digit, symbol or inner capital), whatever the reply length. Use the same test in the bot before deleting the message. |
| 2 | High (final step) | `loop.py:402` | Only `click` asks for approval. The task did not ask to submit; the model does `press` `Enter` on the "Finish" button. The form is submitted with no question. | Yes | Apply the check to `press` with `Enter` or `Space` too. With no `ref`, ask if the page has a button with a final word, or require a `ref` for Enter. |
| 3 | High (false success) | `verifier.py:60`, `loop.py:393-394` | The agent can write its own proof. It types `Order 98765 confirmed, total $42.99` into a "Note" box, then says `done` with that text as both quote and answer. The box value passes as the quote, and `value_now` makes the numbers count as "seen". The page says nothing was ordered. Result: `SUCCESS`. | Yes (code check passed; only the judge stands in the way) | Do not count a value the agent typed as evidence, unless it also came from the task or a reply (`vault.user_supplied`). Allow the box-value quote only for such values. |
| 4 | High (final step) | `loop.py:380, 401` | One approval covers the whole task. The user approves "Submit feedback"; the agent then clicks "Delete account" with no question. | Yes | Drop `final_step_approved` as a pass for later clicks. Approve one click (and its own pop-up) at a time. |
| 5 | Medium (secrets code, mine) | `safety.py:167-169` | A short secret from a reply mangles everything. After `add_user_text("user", is_password=True)`, `mask()` turns `standard_user` into `standard_{{password}}` and `/users` into `/{{password}}s`. The loop can do this itself: question "Which password account?", reply `admin user`. A secret such as `e1` would also damage element IDs. | Yes (the `mask` call) | In the `_user_texts` pass, skip a message that is itself a secret, or replace it only as a whole word and only if the message is longer than the secret. |
| 6 | Medium (page authority) | `loop.py:65-72` | Page text can steal a button's name. An element named `x [ref=e3]` placed before "Place order" (which is `e3`) makes `label_of` return `group "x": hi`. No final word, so no approval question; the button is clicked. The same label is shown in approval questions and used to count repeats. The page must guess the ID, which is easy because IDs run in order. | Yes | Match the ID only in the attribute part of a line. `browser.py`'s `OUTLINE_LINE` already does this; or have `PageView` carry a `ref -> label` map. |
| 7 | Medium (final step) | `loop.py:405-406` | Any password box on the page switches approval off. A checkout page with an "Optional account password" box: "Place order" is clicked without asking. | Yes | Skip approval only for buttons that are clearly login or sign-up ("Log in", "Sign in", "Submit" on a page with no order words), or ask anyway when the label says order, pay, buy, purchase or delete. |
| 8 | Medium (final step) | `loop.py:413-415` | When the task asks for a final step, any pop-up after such a button is accepted. Task asks to order; "Place order" opens "Delete your saved card too?"; it is accepted silently. | Yes | Auto-accept only if the pop-up text itself has an order or submit word and no delete word. Otherwise ask. |
| 9 | Medium (lost question) | `bot.py:185-191` | A Telegram rate limit on a question is not retried. `ask` returns `None` at once, so the loop reads it as "no reply": the step is declined or the task ends `BLOCKED`, and the user never saw the question. This is likely, because `_ask` sends a photo just before. PLAN section 4 says a rate limit never stops the task. | Yes (fake bot raising `RetryAfter`: `None` after 1 call) | Send the question through `self.send(..., reply_markup=markup)`, which already waits and retries. |
| 10 | Low | `loop.py:348, 351` | `ask_user` repeats ignore the question text. On an unchanged page, a third different question ("first name?", "last name?", then "postcode?") is refused as "you already tried this". | No (read from the code) | Add `action.question` to `what`. |
| 11 | Low | `cli.py:27` | `input()` in a thread has no time limit. Ctrl+C at a question may hang until Enter is pressed, because `asyncio.run` waits for the thread. | No | Note it in `LIMITS.md`; the CLI is a developer tool. |
| 12 | Low | `loop.py:236`, `prompts.py` notes | The model's question, which page text can influence, is put in `NOTES FOR THIS TASK` outside the untrusted-data markers. | No | Wrap notes in the markers, or keep only the user's reply outside them. |
| 13 | Low | `prompts.py` `judge_messages` | The judge never sees the user's replies or approvals. A task finished using a value from a reply may be judged unproven. This errs on the safe side. | No | Pass the notes (user replies) to the judge. |

## Checked and found sound

- A `done` with a quote that is not on the page never reaches the judge; two rejections end as `UNVERIFIED` (existing tests).
- The judge never receives `Action.reason`.
- The task is masked before the first model call, and the report and final result are masked.
- Page text in prompts sits between markers with a random code, and imitations are removed.
- The step, time and cost limits fire: time cuts off a slow model call, cost is checked before every try, and failed replies are counted. Recorded runs show non-zero costs.
- The browser is closed by `async with` on success, errors and `/stop`.
- The task runs in the background, old buttons are rejected, only listed users in private chats are accepted, and edited messages are ignored.
- Bot logs hide the token and tracebacks; model errors replace the key with `***`.
- The start address is used only if its host appears in the task.

## Not checked

- Real model behaviour, including whether a real judge catches findings 2, 3, 4, 6, 7 and 8.
- Real Telegram behaviour (network errors, photo limits, `/stop` while a slow browser closes).
- `browser.py`, `safety.py` and `report.py` beyond what the loop touches (written by this reviewer, so not an independent check).
- The existing test suite was not rerun for this review.
