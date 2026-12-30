# Explaining the Web Task Agent

Read the first two sections, then the files in order. Try each question at the end before looking back at the code.

# The whole system

## Context

Imagine asking someone over chat: "Log in to this shop, buy the cheapest thing, and tell me when it is done." You cannot see their screen. How do you know they really did it?

That is the problem this project solves: doing a web task, and being honest about the outcome.

## The plain idea

The program works in a small circle. It looks at the page. It asks a model "what is the next step?". It checks that the step is allowed. It does the step. Then it looks again. When the model says "finished", the program does not take its word for it.

## Analogy

Think of a new intern using a company computer while a supervisor stands behind. The intern suggests each click. The supervisor has a rulebook and can say no. At the end, a second person who did not watch the intern's thinking checks the receipt.

- The intern is the planning model.
- The supervisor is ordinary code.
- The second person is the judge.

The analogy breaks here: interns and checkers are people, but these are models. By default the judge is a model from a different company (Google's Gemini) than the planner (Claude), in all three setups, so the two are less likely to share a blind spot. Only if you set `JUDGE_MODEL` to the planner's name are they the same model, called separately. The intern may also hand the supervisor a short list, such as "fill these three boxes, then press Continue".

## How it really works

1. Passwords in your task are swapped for the stand-in `{{password}}`.
2. The model writes the **finish line**: what success should look like, and whether you asked for a final step such as ordering.
3. A fresh browser opens.
4. **Perceive:** the page becomes a text **outline**, a list of elements where each has a short ID such as `e15`.
5. **Plan:** the model returns the next action as strict JSON, or a few actions for one form.
6. **Check:** code checks each action separately and rejects unknown IDs, off-site addresses and login values you did not give.
7. **Act:** Playwright performs it.
8. **Verify:** the page is read again and the change recorded.
9. On `done`: a code check of the quote and numbers, then the **judge**. Both must agree.

## Real use

The same shape suits any job where a model acts and mistakes cost something: the model proposes, code limits, and a separate check confirms.

## Connections

```
bot.py / cli.py -> loop.py -> browser.py -> website
                     |-> prompts.py + llm.py -> OpenRouter
                     |-> safety.py
                     |-> verifier.py
                     '-> report.py
```

`models.py` holds the shapes that pass between these parts. `browser.py` never calls a model. `loop.py` never calls Playwright.

**Recall:** which parts of this system can the model control, and which can it only suggest?

# One real task, step by step

A real run of the `balanced` setup on a practice shop: log in, buy the cheapest product, finish the checkout. It ended `SUCCESS` in 13 steps, 31 seconds and $0.08.

| What happened | Which code did it |
|---|---|
| The password became `{{password}}` before any model call | `safety.py` |
| The model wrote the finish line. The task had one address, so the browser opened it meanwhile | `loop.py`, `prompts.py` |
| Step 1: open the site | `loop.py`, `browser.py` |
| Steps 2 to 4: type the username, type `{{password}}`, press Login. The real password was put in only at the moment of typing | `safety.py`, `browser.py` |
| Step 5: the model compared all the prices and added the cheapest item | the model, guided by `prompts.py` |
| Steps 6 to 11: cart, checkout, three form fields and Continue. The fields and the click can come from one model call, but each is still checked and read back | `loop.py`, `browser.py` |
| Step 12: press Finish. No approval was asked, because the task asked to complete the order | `loop.py` |
| Step 13: `done`, quoting "Thank you for your order!". The code check passed, then the judge agreed | `verifier.py` |

**Recall:** if the task had said only "add the cheapest item to the cart", what would happen if the model then clicked "Finish"?

# The files, in the order data flows

## config.py

**Idea:** one place for the settings, plus one switch for the common setups.
**How:** `PROFILE` picks a bundle: `balanced` (default), `economy` or `quality`. Any single setting you fill in wins over the bundle. pydantic checks types and ranges. Keys print as stars, a bad setting is reported by name only, and the two address settings must be encrypted or on this computer.
**Connects to:** everything receives a `Settings` object.
**Recall:** why must `LLM_BASE_URL` not be plain `http` to another computer?

## models.py

**Idea:** agree on the shape of the messages before building the parts, like standard forms passed between departments.
**How:** pydantic classes. `Action` is one step from the model, `Plan` is a short list of actions, `PageView` is what the agent knows about a page, `Result` is the ending, and `UserChannel` is how the loop talks to a person. Every `Action` field must be present but may be empty, because strict JSON output requires that. Extra fields are refused.
**Recall:** why is `Action` described as untrusted?

## cli.py

**Idea:** the simplest way to run one task, with the terminal as the "chat".
**How:** it prints progress, asks questions with `input()`, and ignores screenshots because the report saves them. It exits with 0 only for `SUCCESS`.
**Connects to:** it offers the same `UserChannel` as the bot, so the loop cannot tell them apart.
**Recall:** what would you have to write to add a different chat app?

## bot.py

**Idea:** the Telegram front desk. It must keep listening while a task is working.
**How:** only listed users in private chats are answered. A task runs in the background, so `/stop` and your replies still arrive. A question waits on a **future**, an empty box that your reply fills. A question from the model also shows which site it was asked on, because a password in your reply will be used there. Buttons carry a random question ID, so old ones do nothing. One progress message is edited at most every 2 seconds. Telegram errors are logged, not allowed to stop the task, and the token is blanked in logs.
A plain greeting gets the help text, because it is not a task and must not end in `SUCCESS`.
**Recall:** what would go wrong if the bot simply waited for the task to finish before reading the next message?

## loop.py

**Idea:** the supervisor. It owns the circle, the limits and the final verdict.
**Analogy:** a shift lead with a rulebook and a stopwatch.
**How:** `TaskRun` keeps the steps, notes and counters. It asks for a plan, then handles one action at a time. After a fill it may also run further fills and one ordinary click from the same plan. The rest is dropped if a step fails, the address changes or an element's label is no longer what the model saw. It stops loops (same action on an unchanged page, same action at one address, 6 useless steps). In `economy` it moves to the stronger model after 2 useless steps, a rejected `done`, or before asking you or giving up. It asks before every delete-type button, and before other final steps you did not request; one approval covers one action. It enforces the step, time and cost limits, and turns every ending into a `Result`.
**Recall:** why is a final button like "Place order" never run as part of a batch?

## memory.py

**Idea:** a notebook. The model sees only the current page, so without notes it forgets what it saw before.
**Analogy:** keeping the receipt and the price list in your pocket, so you never walk back into the shop to check them.
**How:** code keeps the lines with numbers from the last few pages, each with the name above it, and shows them to the planner. It also keeps the page shown right after a button did something: the **receipt**. `done` may quote a receipt. When a button led to a new address, code remembers the button, the item it belongs to and that address. Doing it again first gives the model a warning, then asks you. Whatever still happened twice is reported to the judge.
**Why it exists:** in a test shop the agent left the confirmation page, forgot the reference number, and reopened the "add to basket" address to see it. That put a second mug in the basket, and it reported `SUCCESS`. With these notes, the cheap setup went from 6 of 9 to 18 of 18.
**Where it falls short:** an "add" that stays on the same page is not noticed.
**Recall:** why does opening an address sometimes do something, when it is supposed to only show something?

## safety.py

**Idea:** rules that hold even if the model is fooled, because they are code and not instructions.
**How:** `SecretVault` finds passwords in your text with patterns and swaps them for stand-ins. For replies, the question is a clue too. Each password is **bound** to a site: the task's site, or the site the agent was on when it asked you. `SitePolicy` allows the start site and its subdomains, so `example.com.evil.com` is refused. `check_action` rejects unknown IDs, keys not on a short list, off-site `goto`, a password outside a login form, and login values you did not give.
**Analogy:** a house key that only the owner's door accepts.
**Where it falls short:** pattern matching can miss an unusual phrasing, and then no password rule applies.
**Recall:** you approve a second site. Why does that not let the agent type your password there?

## browser.py

**Idea:** the hands and eyes. It does what it is told and reports what it sees.
**How:** a new browser context with no saved logins, always closed afterwards (in a local Chromium, or one you point `BROWSER_CDP_URL` at). It reads the page until two readings match, for about 2 seconds at most, blanks password boxes, and can shrink the outline by dropping empty wrapper lines. A request that would move the page to another site is stopped before it is sent, and the address is checked again after each action. It also blocks requests to private network addresses that are not your start site or one you approved. A login box in another site's frame is refused. A password on another site, or on the `http` version of an `https` address, needs your yes. A frame's form may not post a password to a site not allowed. Each 307 or 308 redirect of a request carrying a password is checked, because those codes send it on. Live connections and frames that reach into the private network are closed or removed.
**Recall:** why does a 302 redirect matter less than a 307 here?

## prompts.py

**Idea:** what the model is told, with web page text clearly fenced off.
**How:** page content sits between two marker lines that contain a random code made for that request. A page cannot guess the code, and marker lookalikes are removed. The planner sees task, finish line, notes, recent steps and the page. The judge never sees the planner's reasons, but it does see the text of the pages visited, so it can check a choice such as "cheapest". No website names and no expected answers appear. For "cheapest" or "latest" the judge is also given the values code found on the page. Both prompts say that an honest report of a failure, such as a refused login, is `blocked` and not success.
**Where it falls short:** fencing only asks the model to treat text as data. The real protection is in code.
**Recall:** why keep the planner's reasons away from the judge?

## llm.py

**Idea:** the phone line to the model, which expects bad connections and bad answers.
**How:** it asks OpenRouter for JSON that follows a **schema** (an exact list of fields and types), then validates the reply anyway. Bad replies, timeouts, rate limits and server errors get two more tries, and the model is told what was wrong. A wrong key or no credit fails at once. It picks the model for each call (planner, judge or fallback) and marks the fixed instructions for the provider's **prompt cache**, a discount for text sent again. I have not measured how much that saves. Cost is added up, and no new call starts past the limit.
**Recall:** why count the cost of a reply before checking whether it is usable?

## verifier.py

**Idea:** "I am finished" is a claim, and claims need evidence.
**How:** first, code. The quote (at least 8 characters, or a clear number such as a price) must be in the visible text of a freshly read page. Every number in the answer and in the compared values must have been seen, matched whole, so 7.99 does not match 17.99. For "cheapest", "latest" and the like, code picks the winner from the compared values itself, when each has exactly one price or date and the task adds no condition ("second", "in stock", "under"), and rejects an answer that names another. Second, the judge: a separate call that is told to look for what is missing or wrong. The first rejection gives the agent another try. The second ends as `UNVERIFIED`. A `blocked` claim needs only the quote.
**Why one passing run is not proof:** the same tasks were run again with an OpenAI model as judge. Once in 21 runs, the agent reported "login failed" as `done`, and the judge agreed: a false success, although each claim in the answer was true. The prompts now say that a reported failure is not success.
**Where it falls short:** seeing a number does not prove it is the right one.
**Recall:** give an answer that passes the code check but is wrong. What has to catch it?

## report.py

**Idea:** a written record, so a person can check the agent afterwards.
**How:** one folder per run with screenshots, `steps.json` and `report.md`. All text is masked, and page text is escaped so it cannot add links or break the table.
**Recall:** why escape page text in a report that only you will read?

# Likely assessor questions

**Why not use browser-use?**
The loop, recovery and honest reporting are what is being assessed. A framework would hide them. From its documentation, browser-use 1.0 has the model write Python that drives the browser, which also blurs the split between driver and reasoning.

**Why read text instead of using screenshots?**
I measured both on the same 8 pages with the same model (`tests/text_vs_vision.py`, two runs each):

| | Right | Average cost per call | Average time per call |
|---|---|---|---|
| Text outline | 16 of 16 | $0.0073 | 1.9 s |
| Screenshot | 16 of 16 | $0.0052 | 2.4 s |

So quality was equal, text was a little faster, and **text was not cheaper overall**. It cost about half as much on small pages such as a login form ($0.002 against $0.004), but about three times as much on pages with many links ($0.013 against $0.004).
I chose text because the rest of the design needs it. Each element has an ID, so code can check an action before it happens. The proof is a quote that code can look for on the page. Passwords can be removed from text before the model sees it. The outline also covers the page below the visible part. A screenshot is still available through `look`. These were single steps on simple pages, so this says nothing about long tasks or about canvas pages, where vision should win.

**Why these models?**
I measured them on the same 21 runs. `balanced` (Sonnet 5.6 plans): 21 correct, $0.0362 and 19.2 s on average, 0 false successes. `economy` (Haiku 5.5 plans, Sonnet takes over): 21 correct, $0.0145 and 22.2 s, 0 false successes. Older code with Haiku alone got 16. The judge is Gemini, from another company, so it is less likely to repeat the planner's mistake. `balanced` is the default because a strong planner stalls less. The sample is small, and these tasks were also used while building.

**How did you make it cheaper?**
Several actions per call for one form, a shorter page outline, and a cheap-first setup. The average went from $0.0688 and 23.0 s per task (Sonnet, one action per call, older code) to $0.0362 and 19.2 s on the final `balanced` setup. Several things changed at once, so I cannot say how much each one saved.

**How does it know it succeeded?**
A quote and numbers checked by code (never a quote the agent typed itself), then a separate judge. This lowers the risk of a false success. It does not remove it.

**What stops a malicious page?**
Page text is fenced as data, but the firm limits are in code: the start site only unless you approve another, each password only on its own site, no password outside a login form, only your login values in login forms, and approval for final steps. A test uses a scripted model that fully obeys a malicious page and checks that the password does not reach the other site. In the live hijack demo, 18 of 18 runs ignored the attack.

**Can it still be fooled?**
Yes. A page can feed it false information, and there are known gaps: a page's own scripts, username-first logins, buttons with unusual words, and a button renamed while the model is thinking (not reproduced). See `LIMITS.md`.

**What fails?**
CAPTCHAs (it reports `BLOCKED`), canvas content, very long pages, and passwords written in unusual ways.

**What would you do next?**
Check every request that carries a password, base approvals on what an action does, and add a daily spending cap.
