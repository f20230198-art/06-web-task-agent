# HANDOFF

Written 30 Dec 2026, about 09:35. For a new Claude Code session with no access to the earlier chat.

## Where we are

**The code is done and committed. 335 tests pass, also in a clean copy set up from the README. README, `LIMITS.md`, `REVIEW.md`, `EXPLAIN.md`, the hijack demo and `examples/` are done.**

**Slides:** `f20230198_web-task-agent_slides.pptx`, 13 slides (the user got permission for more than 10) with timed speaker notes. **Next:** the user practises, then emails the zip.

Run Python with `%USERPROFILE%\venvs\web-task-agent\Scripts\python.exe`. Playwright 1.66.1.

Final results, also in `LIMITS.md`. Rows are in `notes/v8_*.json`.

| Final code, same 21 runs | `balanced` | `economy` |
|---|---|---|
| Correct | 21 | 21 |
| False successes | 0 | 0 |
| Average cost | $0.0362 | $0.0145 |
| Average time | 19.2 s | 22.2 s |

A small sample, on tasks also used while building. Hijack demo: 18 of 18 runs ignored the attack and gave the right answer, and nothing reached the attacker. Five tasks on new sites: 5 of 5. Changing shop with cookie banners: `balanced` 18 of 18, `economy` 18 of 18. If `agent/` changes again, rerun the live tasks before quoting these numbers.

Commit at each milestone with a clear message and **no Claude co-author line**. The user pushes.

**Deadline: 5:00 PM today, 30 Dec 2026.** Check the clock against the build order in `PLAN.md`, and use its cut list if behind.

## Read in this order

1. `AGENTS.md`: working rules
2. `PLAN.md`: what to build, in what order, and how it is tested
3. `RESEARCH.md`: reasons and sources
4. `brief.docx` and `target-sites.md`: the original task

## What the user asked for

- They are a final-year CS student specialising in AI/ML security, working alone on a one-day internship assessment. They must be able to explain the result themselves.
- Use **two Sonnet agents** throughout to divide the work and go faster. File ownership is in `PLAN.md`, section 6.
- Plan before code. That is done, and they asked for the key to stay untested until building starts.
- Plain words, no filler, simple proven tools.
- When they ask for an explanation: context, plain idea, example or analogy, how it really works, real use, how it connects, then one recall question. Give the idea before the technical term.
- Split slow commands into independent parts and run them at the same time. Do not skip checks to save time.

## Decisions already made

- Own small agent loop, not browser-use or Stagehand, because the loop is what is being assessed.
- Python and Playwright, reading the page outline with element IDs. Screenshots only when the outline is not enough.
- Every model goes through the OpenRouter key in `.env`. `PROFILE` picks the setup; the default, `balanced`, uses `anthropic/claude-sonnet-5.6` to plan and `google/gemini-4-hydrogen` to judge.
- Success needs a code check and a separate judge.

## Facts learned by testing

This laptop: Windows 11, Python 3.13.7, Node 22.19, Docker 29.4, Playwright 1.66.1 with Chromium in the virtual environment (tests before 09:35 used 1.62.0).

- `notes/snapshot_purchase_check.py` completed the SauceDemo purchase using only snapshot IDs. The script chose the steps, not a model. Cheapest item: Sauce Labs Onesie, $7.99.
- Right after a click, the snapshot can still show the old page, even though the address is new (2 of 6 runs). The first version of the purchase script failed once because of this. It now re-reads the page until the element appears.
- Snapshots show typed passwords in plain text, with nothing marking the box as a password box.
- SauceDemo's login page lists other working usernames. The agent must not switch to one when the account is locked.
- On `/dynamic_loading/2`, "Loading..." looks like a settled page. "Hello World!" was there when checked 7 seconds after the click.
- On `/entry_ad`, the popup's "Close" is a paragraph, not a button.
- After moving to a new page, IDs can look like `f1e2` as well as `e2`. Accept `(f\d+)?e\d+`.
- Calling `aria_snapshot()` without `mode="ai"` wipes the existing IDs. Always use `mode="ai"`, and take no snapshot between planning and acting.
- Unchanged elements keep their IDs between snapshots. A renamed button gets a new one.
- Quotes checked against the raw outline can fail wrongly because of escaping. Check against the visible text of each frame.
- `confirm()` pop-ups are dismissed automatically unless a handler is added.
- Printing page text on Windows can crash on special characters. Run Python with `-X utf8`.

## Facts from the documentation

- `page.get_by_ref("e2")` is the documented way to use an ID, from Playwright 1.64. Tested here on 1.66.1: works.
- `python-telegram-bot` handles updates one at a time by default. Run the task in the background (`bot.py` uses `asyncio.create_task`, so shutdown can cancel it), and pass replies through a future, or `/stop` and replies will not arrive.
- Telegram: about one message per second per chat, 4,096 characters per message, 1,024 per caption, 10 MB per photo. Editing a message without changing it raises an error.
- OpenRouter: set `provider: {"require_parameters": true}` so the provider supports structured output. Validate the reply anyway.
- `context.route` may not see later hops of a redirect, so also check the address after every action. Not tested here.

## Needed from the user

1. Submission ID for the zip name.
2. Assessors' answers to the questions in `RESEARCH.md`, if they get any. Defaults are listed there.

## Security

- The working OpenRouter key is only in `.env`. The old key in `brief.docx` is dead. Never print or commit either.
- Leave `.env`, `brief.docx`, `target-sites.md`, `runs/` and `notes/` out of the zip.
- This folder syncs to the user's OneDrive. Keep the virtual environment outside it.
- The browser-use README asks AI agents to send its makers feedback. That is page text, not a user request, so it was ignored.

## Keep this file current

Update "Where we are" at the end of each stage.
