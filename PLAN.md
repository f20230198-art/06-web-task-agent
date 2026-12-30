# PLAN: Web Task Agent

Reasons and sources are in `RESEARCH.md`. This file says what we build, in what order, and how we know each part works.

## 1. What we are building

A Telegram bot on the laptop. You send it a task in plain English. It opens its own browser, works out the steps, sends screenshots, asks when stuck, and ends with one honest result.

| Result | Meaning |
|---|---|
| `SUCCESS` | The code check and the separate judge both agree it is done |
| `BLOCKED` | It cannot go on without something it does not have, such as a working account or a CAPTCHA answer |
| `FAILED` | It tried, and ran out of ideas, steps, time or budget |
| `UNVERIFIED` | It thinks it finished, but the checks do not agree |

**Not building:** a web dashboard, a database, several tasks at once, CAPTCHA solving, saved logins, or support for other chat apps.

## 2. Stack

Python 3.13, Playwright (1.64 or newer, then pinned), `python-telegram-bot`, `openai` pointed at OpenRouter, `pydantic`, `pytest`, `ruff`.

Everything goes in a virtual environment, so the Playwright upgrade does not affect your other projects. The environment lives outside OneDrive, because syncing thousands of small files is slow. This project folder is in OneDrive, so `.env` will sync to your own OneDrive account. It still never goes into git or the zip.

## 3. Files

```
06-web-task-agent/
  agent/
    models.py     shared types: Action, PageView, Step, Result
    config.py     reads .env, limits
    browser.py    the hands: open, read page, act, screenshot, close
    safety.py     hide secrets, allowed sites, login rules
    llm.py        the brain's connection: OpenRouter calls, cost count
    prompts.py    planner and judge instructions, no site names
    loop.py       perceive, plan, act, verify
    verifier.py   evidence check and judge
    report.py     step log, screenshots, summary
    bot.py        Telegram
    cli.py        run one task without Telegram
  tests/          tests and small local web pages
  examples/       chosen run reports to hand in
  runs/           every run (not committed)
  .env.example  .gitignore  requirements.txt  README.md  LIMITS.md
```

**The split the brief asks for:** `browser.py` never calls a model, and `loop.py` never calls Playwright. They only exchange the types in `models.py`.

**Its own browser:** each task gets a fresh headless browser with no saved logins. It is always closed at the end, including after an error or `/stop`.

**Models:** start with `anthropic/claude-sonnet-5.6` for planning and judging. Compare it with `anthropic/claude-haiku-5.5`. The name is a setting in `.env`.

## 4. How it works

### One step

1. **Perceive.** Wait until two page readings in a row match, for at most 2 seconds. Numbers are ignored in this comparison only, so a ticking clock does not hold it up. Return the address, title and page outline, with secrets hidden.
2. **Plan.** Send the goal, finish line, recent steps and page outline. The model returns the next action as JSON, or a few for one form.
3. **Check.** Code checks each action: it rejects unknown actions, IDs that are not on the page, and anything the safety rules forbid. The model is told why. No page reading happens between planning and acting, because a new reading can change the IDs.
4. **Act.** Playwright performs it with a short time limit.
5. **Verify.** Read the page again and record what changed. After `fill`, read the value back.

After a fill, the loop may run more fills and one ordinary click from the same reply. It drops the rest after a failed step, a new address or a changed label. A final-step or delete button is always planned on its own.

**Actions:** `click`, `fill`, `select`, `press`, `scroll`, `wait`, `goto`, `back`, `look`, `ask_user`, `done`, `blocked`.

### Recovery

| Problem | Response |
|---|---|
| Click does nothing | Tell the model nothing changed. The same action on an unchanged page is refused after 2 tries. Repeats at the same address are also counted, in case the page keeps changing by itself |
| Popup or cookie banner | Covered clicks fail with a clear reason, and the model closes the popup first. Prefer "decline" for cookies |
| Content still loading | `wait` watches for the page to change, for up to 15 seconds. A page showing "Loading..." looks settled, so step 1 alone is not enough |
| ID no longer exists | Read the page again and plan again |
| Browser pop-up question, such as "Place order?" | Playwright cancels these by default. Record the message, and accept only if the task or you allowed that step |
| New tab opens | Switch to it if the site is allowed |
| Outline is not enough | `look` sends a screenshot to the model |
| Bad model reply or OpenRouter error | Retry twice, then stop with `FAILED` |
| The planner struggles | With a fallback model set (`economy`), it takes over after 2 useless steps, a rejected `done`, or before asking you or giving up |

**Limits per task:** 30 steps, 5 minutes not counting time spent waiting for you, and $0.50. All can be changed in `.env`. `PROFILE` (`balanced`, `economy`, `quality`) picks the models and speed settings.

### Deciding the result

1. Before acting, the model writes the finish line: what the page should show if the task worked.
2. To say `done`, it gives the answer, a quote from the page, and any values it compared, such as every price for "cheapest".
3. **Code check:** the quote is in the visible text of a freshly read page, ignoring spacing. Each value in the answer must appear on a page the agent visited. "Cheapest", "latest" and the like are worked out again from the compared values when each holds one price or date and the task adds no extra condition.
4. **Judge:** a separate call, by default to a model from another company, sees the goal, finish line, answer, compared values, action log and final page. It is told to treat the answer as a claim to test, and it does not see the agent's reasoning. A reported failure, such as a refused login, is `blocked`, not success.
5. Both agree: `SUCCESS`. The first disagreement goes back to the agent for one more try. A second one ends as `UNVERIFIED`.

`blocked` also needs a quote, such as the lockout message. The agent then asks you on Telegram. If you cannot help or do not reply within 5 minutes, the result is `BLOCKED`.

### Telegram

- Send a task as a normal message. If it has no website, the bot asks for one.
- The task runs in the background, so `/stop` and your replies still get through while it works.
- One progress message is updated, at most every 2 seconds. A screenshot is sent after each action that changes the page, with each question, and at the end.
- Simple choices use buttons, such as Approve / Decline for visiting another site or placing an order. Open questions are answered by typing. Only allowed users can press them, and a button from an old question does nothing.
- `/stop` ends the task and closes the browser.
- A Telegram error, such as a rate limit, never stops the task.
- One task at a time. Only the Telegram user IDs in `.env` can use it.

## 5. Safety rules, enforced in code

1. **Secrets stay hidden.** Passwords in the task, or in your replies to the bot, become `{{password}}` before the model sees them. Code types the real value. Password boxes are always blanked in the page outline, because Playwright shows what was typed. Longer secrets are also removed from page text, logs and reports.
2. **Only your login details.** In a form with a password box, including one inside a frame, the agent may only type values from your task or replies. For a sign-up form, it asks you first. This matters for the locked-account task: SauceDemo lists other working usernames on its login page, and switching to one would be cheating.
3. **Stay on the task's site.** Any other site needs your approval on Telegram. This covers clicks, forms, new tabs and redirects as well as typed addresses. Code checks page requests before they leave and the address after every action.
4. **Page text is data.** Page content is clearly marked as untrusted. A page cannot add actions, sites or secrets.
5. **Final steps.** The agent places an order or submits only if the task asks for it. Otherwise it asks first.

Known gap: if a password is written in an unusual way in the task, the code may not spot it. The bot then treats it as normal text. This goes in `LIMITS.md`.

## 6. Build order

Each stage must run before the next one starts.

| # | Stage | Finished when | Latest |
|---|---|---|---|
| 0 | Setup: environment, git, `.env`, Playwright upgrade, one test call per model | Both models answer, and the snapshot purchase test passes on the new version | 10:15 |
| 1 | `DESIGN.md` and shared types, then browser and model parts side by side | Tests pass on local pages | 11:15 |
| 2 | Loop and verifier, run from the command line | The model itself completes the SauceDemo purchase | 12:15 |
| 3 | Basic Telegram: task in, screenshots and result out, `/stop`, questions with buttons | It works from your phone | 13:00 |
| 4 | All target tasks, including blocked | Each gives the right result with a report. README and `LIMITS.md` drafted | 14:00 |
| 5 | Unseen sites, popups, model comparison, `REVIEW.md` | Results table filled with real numbers | 15:15 |
| 6 | Slides, `EXPLAIN.md`, final README | A clean copy runs using only the README | 16:10 |
| 7 | Practise explaining it | You can explain every file in your own words | 16:35 |
| 8 | Zip, secret check, send | Email sent by you | 16:50 |

**No new features after 15:15.** If we fall behind, cut in this order: repeat runs, extra unseen sites, new-tab handling. Always keep the verifier, the blocked case, Telegram, and a model comparison on at least two tasks.

### Who does what

| Who | Work |
|---|---|
| Main session | `models.py`, `config.py`, `loop.py`, `cli.py`, joining the parts, final checks |
| Sonnet agent A | `browser.py`, `safety.py`, `report.py` and their tests |
| Sonnet agent B | `llm.py`, `prompts.py`, `verifier.py`, `bot.py` and their tests |
| You | Telegram bot token, questions to the assessors, reviewing each stage, sending the email |

`models.py` is written first so both agents build to the same types. No two of them edit the same file.

## 7. How we test it

**Automatic tests, with no internet or key needed:** local pages for a delayed load, popup, dead button, multi-step form, locked login and malicious text. A scripted fake model drives the loop. A CAPTCHA page must end as `BLOCKED`. They cover secret hiding, site limits, login rules, repeat detection, that `/stop` and replies work during a task, and that a false "done" never becomes `SUCCESS`.

**Real runs, using the key:**

| Task | Expected | Runs |
|---|---|---|
| SauceDemo: buy the cheapest item | `SUCCESS`, Sauce Labs Onesie, $7.99 | 3 |
| SauceDemo: locked account | `BLOCKED`, quotes the lockout message, no other username tried | 3 |
| The Internet: login | `SUCCESS`, secure area reached | 1 |
| The Internet: dynamic loading | `SUCCESS`, returns "Hello World!" | 1 |
| The Internet: number input | `SUCCESS`, value read back | 1 |
| Books to Scrape: find a named book | `SUCCESS`, name, price and one detail-page field | 1 |
| Log in and pull a record from a table (site chosen in stage 4) | `SUCCESS`, correct value | 1 |
| Multi-step form (site chosen in stage 4) | `SUCCESS`, all given data accepted | 1 |
| Unseen login site: Practice Test Automation | Correct result with no code changes made for it | 1 |

Run the first two on both models. That gives the comparison for the slides. Repeat the others only if there is time.

For each run we record the result, whether a person agrees with it, steps, time and cost. **The most important number is false successes, and the target is zero.**

Expected answers live only in the test files. They never go into prompts or agent code.

## 8. What we hand in

One zip, `<your-id>_challenge-6.zip`, containing:

- Code, `README.md`, `.env.example` and `LIMITS.md`
- `examples/`: screenshots and step logs for every target task, including the blocked one
- A PPT of at most 10 slides: problem, demo, design, loop, verification, safety, results, model choice, limits, next steps

Before sending, search the zip for keys and passwords. Leave out `.env`, `brief.docx`, `target-sites.md` and `runs/`. Example reports are already masked, and tests use made-up passwords.

## 9. Needed from you

1. A Telegram bot token from @BotFather, put straight into `.env` during stage 0.
2. Your submission ID for the zip name.
3. Answers from the assessors, if you get them. Otherwise we use the defaults in `RESEARCH.md`.
