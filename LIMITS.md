# Limits

## Where it has been reliable

Real runs on 30 Dec 2026 on the final code, graded by code against known answers. This is a small sample: apart from the first two tasks, which ran three times, each task ran once per model. These are not success rates.

| | Sonnet 5.6 | Haiku 5.5 |
|---|---|---|
| Target and similar tasks (15 runs) | 15 correct | 10 correct |
| Other sites (6 runs) | 6 correct | 6 correct |
| False successes | 0 | 0 |
| Average cost per task | $0.069 | $0.003 |
| Average time per task | 23 s | 23 s |

- These tasks were also used to find and fix problems, so the "other sites" are no longer unseen. On its very first try at them, before the last fixes, Sonnet also got 6 of 6.
- In an earlier full pass, Sonnet got 20 of 21. The miss was a right answer marked `UNVERIFIED`, because an advert had run words together on the page. That is fixed.
- Haiku failed the purchase three times, each time asking for a last name instead of splitting "Test User". It also ended `UNVERIFIED` on two tasks where it had the right information.
- Haiku sometimes thinks the password was typed as the literal text `{{password}}`, which is wrong. The real password is typed.

It works best on ordinary pages with labelled buttons, links, forms and tables.

## Where it is not reliable

**Judging success**
- The code check shows that the quote and the numbers were seen, not that they are the right ones. A number seen on any visited page counts, and so does a value of yours that was typed into a box. Words without digits in the answer are not checked.
- The judge is the same model as the planner and can be wrong in the same way.

**Pages**
- No CAPTCHA solving.
- Content drawn on a canvas and unlabelled icons may have no usable ID. A screenshot can show them to the model, but it can only click elements that have an ID.
- The page outline is cut at 30,000 characters and visible text in the prompt at 15,000. Elements past the cut cannot be used, and scrolling does not help.
- No file uploads or downloads. Tested only in Chromium, on one Windows laptop.

**Passwords**
- A password written in an unusual way is not recognised, so it reaches the model and the logs. In a reply, the code also uses the question as a clue (password, account, login and so on); a password given to a differently worded question can slip through.
- A recognised password shorter than 6 characters is hidden where you wrote it, but not if a page prints it elsewhere.
- A password in the task message stays in the Telegram chat history (and in shell history for the command line).

**Safety gaps**
- On a login page that asks for the username first, with no password box, the "only your login details" rule does not apply to the username box.
- A login form that redirects with status 307 or 308 to another site would forward the form data. The agent notices and leaves the page, but the data has already gone.
- The site rule covers whole pages and tabs. It does not cover frames, or requests made by a page's own scripts.
- Once you approve another site, your login details could be typed there.
- Approval of final steps rests on word lists. It covers clicks, and Enter or Space, on things named like "Place order", "Submit" or "Delete". An unusual or unlabelled button passes. If your task asks for a final step, other final-looking buttons are not asked about either (delete-type ones still are, unless your task uses that word). An approved button name is not asked about again in the same task.
- Clicks are not otherwise restricted. Within the allowed site, a misled model can click anything.

**Running it**
- One task at a time, on one computer that must stay on and awake.
- In the command line, a question has no time limit, and Ctrl+C there may not take effect until you press Enter.
- Page text is sent to the model provider through OpenRouter. Screenshots go to your Telegram chat and are saved unencrypted in `runs/`.

## What to harden next, most important first

1. Block login data from leaving: check the target of every form and every redirect before the request is sent, including frames, and keep each password tied to the site it was given for.
2. Ask for approval based on what an action does (any form submission, including Enter), not on button words.
3. Tie evidence to the right place: require each value to come from a named page and element, and recompute "cheapest" or "latest" in code.
4. Use a judge from a different model family.
5. Ask for passwords separately instead of spotting them in free text.
6. Read long pages in parts instead of cutting them.
7. Run every task several times on more unseen sites, so there are real success rates.
