# Features

Everything the Web Task Agent does, in one place. Each row says what the feature does and which file holds it. Known gaps are in the last section and, in full, in `LIMITS.md`.

**In one sentence:** you send a web task in plain English, the agent does it in its own browser, and it reports `SUCCESS` only when code and a second model both accept the proof.

## 1. Giving it a task

| Feature | What it does | File |
|---|---|---|
| Telegram control | Send a task as a normal message. No special format | `agent/bot.py` |
| Command line | Run one task without Telegram: `python -m agent.cli "<task>"` | `agent/cli.py` |
| No setup per website | No steps are written for any site. The agent reads each page and works out the steps | `agent/loop.py`, `agent/prompts.py` |
| Asks for the website | If the task names no website, it asks for the address | `agent/loop.py` |
| Greetings are not tasks | "hello" or "thanks" gets the help text and costs nothing | `agent/bot.py` |
| Only listed users | It answers only the Telegram user IDs in `.env`, and only in private chats. Others get no reply | `agent/bot.py` |

## 2. While it works

| Feature | What it does | File |
|---|---|---|
| Live progress | One message shows the current step and is updated as it goes | `agent/bot.py` |
| Screenshots in the chat | Sends a picture after each step that changes the page, with each question, and at the end | `agent/loop.py`, `agent/bot.py` |
| `/stop` | Ends the task and closes the browser | `agent/bot.py` |
| `/help` | Shows what it does and an example | `agent/bot.py` |
| Approve and Decline buttons | Yes or no questions come with buttons. No answer within 5 minutes means no | `agent/bot.py`, `agent/loop.py` |
| Replies in words | It can ask for something it needs, such as a login. Waiting time does not count towards the time limit | `agent/loop.py` |

## 3. Using the website

| Feature | What it does | File |
|---|---|---|
| Its own browser | A fresh Chromium session for each task, with no saved logins, closed afterwards | `agent/browser.py` |
| Reads the page as text | Every button, link and box gets a short ID, so the model points at an exact item | `agent/browser.py` |
| Screenshot when needed | The model can ask to see a picture when the text is not enough | `agent/loop.py` |
| Actions | Click, fill, select, press a key, scroll, wait, open an address, go back | `agent/browser.py` |
| Whole forms at once | It can plan several boxes of one form in one model call. Each action is still checked | `agent/loop.py` |
| Memory | Keeps key lines from earlier pages, so it can compare them or quote a confirmation it has left | `agent/memory.py` |

## 4. Recovering from problems

| Problem | What it does | File |
|---|---|---|
| Pop-up or cookie banner | Sees it on the page and closes it before going on | `agent/prompts.py`, `agent/loop.py` |
| Slow page | Waits until the page settles, then reads it again | `agent/browser.py` |
| A click did nothing | Compares the page before and after, tells the model, and tries another way | `agent/loop.py` |
| Going in circles | Refuses a step that keeps being repeated. Stops after 6 steps in a row with no progress | `agent/loop.py` |
| Doing something twice | Warns the model, then asks you, before pressing the same button for the same item again | `agent/memory.py`, `agent/loop.py` |
| Cheap model struggles | In the `economy` setup, a stronger model takes over | `agent/loop.py`, `agent/llm.py` |
| Bad reply from the model | Checks every reply against a fixed format and tries up to two more times | `agent/llm.py` |

## 5. Knowing if it worked

Every task ends in one of four results:

| Result | Meaning |
|---|---|
| `SUCCESS` | The code check and the judge both agree |
| `BLOCKED` | It needs something from you, such as a CAPTCHA answer or a working account |
| `FAILED` | It ran out of steps, time or money, made no progress, or hit an error |
| `UNVERIFIED` | It thinks it finished, but the checks rejected the proof twice |

| Check | What it does | File |
|---|---|---|
| Finish line | Before acting, the model writes down what success should look like | `agent/loop.py` |
| Quote check | The proof must be text that is really on the page, or on the page shown right after a button was pressed | `agent/verifier.py` |
| Number check | Every number in the answer must have been seen on a page | `agent/verifier.py` |
| Cheapest or latest | Code works out the right choice again from the compared values, when each has one clear price or date | `agent/verifier.py` |
| No self-made proof | A quote does not count if the agent typed it itself | `agent/loop.py` |
| Separate judge | A model from another company checks the whole task. It does not see the first model's reasons | `agent/verifier.py`, `agent/prompts.py` |

## 6. Safety

These rules are in code, so a web page cannot talk the agent out of them.

| Feature | What it does | File |
|---|---|---|
| Hidden passwords | The model sees `{{password}}`. Code types the real one | `agent/safety.py` |
| One password, one site | Using it on another site needs your yes | `agent/safety.py`, `agent/browser.py` |
| Masked records | Recognised passwords are hidden in messages, reports and screenshots. A password you send as a reply is deleted from the chat | `agent/safety.py`, `agent/browser.py`, `agent/bot.py` |
| Stays on your site | Opening another site needs your yes | `agent/safety.py`, `agent/browser.py` |
| Asks before final steps | It asks before order, pay or send buttons, unless your task asked for a final step. Delete buttons always need a yes | `agent/loop.py` |
| No invented logins | In login forms it types only the details that you gave it | `agent/safety.py` |
| Hostile pages | Page text is marked as data, so the model is told not to follow orders in it. The rules above still hold if it does | `agent/prompts.py`, `agent/safety.py` |
| Private network blocked | Pages cannot send it to addresses on your own network, unless you named or approved that address | `agent/browser.py` |

## 7. Limits, cost and settings

| Feature | What it does | File |
|---|---|---|
| Limits for each task | 30 steps, 5 minutes and $0.50 by default. You can change them in `.env` | `agent/config.py` |
| Three setups | `PROFILE` in `.env`: `balanced` (default), `economy` (cheaper) or `quality` (one action at a time) | `agent/config.py` |
| Cost shown | Every result shows steps, time and cost | `agent/llm.py`, `agent/bot.py` |

## 8. Records and tests

| Feature | What it does | Where |
|---|---|---|
| Run reports | Each task gets a folder with a readable report, a step log and screenshots | `agent/report.py`, `runs/` |
| Example runs | 11 real runs, including a blocked one | `examples/` |
| Automated tests | 335 tests that need no key or Telegram | `tests/` |
| Live graded tasks | Runs real tasks on real sites and marks the answers | `tests/live_tasks.py` |
| Hijack demo | Pages that try to steal the password or give a false answer | `tests/hijack_demo.py` |
| Changing shop | A shop that looks different on every load | `tests/changing_shop.py` |
| Text or screenshot | Measures both ways of reading a page | `tests/text_vs_vision.py` |

## 9. What it does not do

- Solve CAPTCHAs.
- Upload or download files.
- Run more than one task at a time, or run while your computer is off.
- Read all of a very long page. The text is cut.
- Recognise every risky button. It goes by the button's name, so an unusual name can pass.
- Recognise a password written in an unusual way. Then the password rules do not apply to it.

The full list, with test results, is in `LIMITS.md`.
