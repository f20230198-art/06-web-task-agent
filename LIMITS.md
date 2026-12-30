# Limits

## Where it has been reliable

Real runs on 30 Dec 2026 on the final code, graded by code against known answers. The same 21 runs for each setup. This is a small sample: apart from the first two tasks, which ran three times, each task ran once. These are not success rates.

| Final code | `balanced` | `economy` |
|---|---|---|
| Correct | 21 of 21 | 21 of 21 |
| False successes | 0 | 0 |
| Average cost per task | $0.0362 | $0.0145 |
| Average time per task | 19.2 s | 22.2 s |

For comparison, older code on the same tasks:

| Older code | Correct | Average cost | Average time |
|---|---|---|---|
| Sonnet 5.6, one action per call | 21 of 21 | $0.0688 | 23.0 s |
| Haiku 5.5 alone | 16 of 21 | $0.0033 | 23.4 s |

- These 21 were also used while building, to find and fix problems, so they are no longer unseen.
- **New sites:** five tasks on pages the agent had never been tried on (a shop, a country list, an order form, Wikipedia, a CAPTCHA page) were all correct on the first try with `balanced`, and again after the last change.
- **Changing pages:** `tests/changing_shop.py` is a local shop whose layout, order, button words and element names change on every load, behind three kinds of cookie banner and a pop-up. `balanced`: 18 of 18. `economy`: 18 of 18.
- **From a phone:** about 20 tasks sent through Telegram on 30 Dec all ended with a right or honest result. They showed that "hello" was reported as `SUCCESS`, that a CAPTCHA form was once sent unsolved, and that a "yes" to a suggested username was not enough. All three are fixed (`tests/test_phone_findings.py`).
- That shop found a real fault: before the fix, `economy` got 6 of 9 and `balanced` 8 of 9, and both once put an item in the basket twice and still reported `SUCCESS`. Now code warns, then asks you, before the same button is pressed again for the same item or its result page is reopened.
- Haiku alone failed mostly by stopping to ask for something it could have worked out, such as splitting "Test User" into two names.

It works best on ordinary pages with labelled buttons, links, forms and tables.

## Where it is not reliable

**Judging success**
- The code check shows that the quote and the numbers were seen, not that they are the right ones. A number seen on any visited page counts, and so does a value of yours that was typed into a box. Words without digits in the answer are not checked.
- "Cheapest" or "latest" is worked out again in code only when each compared item holds exactly one price (with a currency sign or code) or one clear date, the task asks in one direction, and it adds no condition such as "second", "in stock", "under" or a rating. The model chooses which items to compare. In other cases only the judge checks.
- The judge is a model from another company, and it can still be wrong. In a test run with an OpenAI judge, it accepted "login failed" as success once in 21 runs. The prompts were then changed to say that a reported failure is not success.

- Repeated actions are noticed only when the first press led to a new address and it is clear which item the button belongs to. An "add" that stays on the same page can still happen twice, and so can going back in the browser history. Words such as "two" or "each" in the task switch the check off.
- `done` may quote the page shown right after a button was pressed, even if the agent has left it. If that result was undone later, only the judge can notice.

**Pages**
- No CAPTCHA solving.
- Content drawn on a canvas and unlabelled icons may have no usable ID. A screenshot can show them to the model, but it can only click elements that have an ID.
- The page outline is cut at 30,000 characters and visible text in the prompt at 15,000. Elements past the cut cannot be used, and scrolling does not help.
- A page could rename or swap a button while the model is thinking, so the click does something else. We have not reproduced this.
- No file uploads or downloads. Tested only in Chromium, on one Windows laptop.

**Passwords**
- A password written in an unusual way is not recognised, so it reaches the model and the logs, and none of the password rules apply to it. In a reply, the question is used as a clue (password, account, login and so on).
- A recognised password shorter than 6 characters is hidden where you wrote it, but not if a page prints it elsewhere.
- A password in the task message stays in the Telegram chat history (and in shell history for the command line).

**Safety gaps**
- On a login page that asks for the username first, with no password box, the "only your login details" rule does not apply to the username box.
- The password rules cover what the agent types, form posts to sites not allowed (frames included) and 307 or 308 redirects. A page's own scripts can still send data to any public site. A form that posts straight to another allowed or approved site is not checked against the password's own site.
- The site rule covers whole pages and tabs, not frames, scripts or live connections (WebSockets) to public sites.
- Private network addresses are recognised by number or by a local-style name. A public name that points to a private address is not detected.
- A listed user can name localhost or an internal address as the start site, and the agent will open it.
- Approval of final steps rests on word lists. It covers clicks, and Enter or Space. A button with an unusual word or no label passes. If your task asks for a final step, other final-step buttons are not asked about (delete-type ones always are).
- Clicks are not otherwise restricted. Within the allowed site, a misled model can click anything.
- `LLM_BASE_URL` and `BROWSER_CDP_URL` are trusted settings: whoever runs those services sees pages and passwords or your key.

**Running it**
- Looking for something that does not exist on a large site can use the whole budget. In one run, searching 1,000 books for a title that is not there ended `FAILED` at the $0.50 limit after two minutes. It did not invent an answer.
- One task at a time, on one computer that must stay on and awake.
- The cost limit is per task. There is no daily spending cap. With a service other than OpenRouter, cost is probably not reported, so the limit does not work.
- In the command line, a question has no time limit, and Ctrl+C there may not take effect until you press Enter.
- Privacy: page text is sent through OpenRouter to the planner's company and, for the judge, to a second model company (Google by default). `JUDGE_MODEL` changes that. Screenshots go to your Telegram chat and are saved unencrypted in `runs/`.

## What to harden next, most important first

1. Check every request that carries a password against that password's own site, including requests made by scripts.
2. Ask for approval based on what an action does (any form submission), not on button words, and re-read the element just before clicking.
3. Tie evidence to the right place: require each value to come from a named page and element.
4. Add a daily spending cap and a list of sites a user may start on.
5. Ask for passwords separately instead of spotting them in free text.
6. Read long pages in parts instead of cutting them.
7. Run every task several times on new sites, so there are real success rates.
