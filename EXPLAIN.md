# Explaining the Web Task Agent

Read the first two sections, then the files in order. Try each question at the end before looking back at the code.

# The whole system

## Context

Imagine asking someone over chat: "Log in to this shop, buy the cheapest thing, and tell me when it is done." You cannot see their screen. How do you know they really did it?

That is the problem this project solves: doing a web task, and being honest about the outcome.

## The plain idea

The program works in a small circle. It looks at the page. It asks a model "what is the one next step?". It checks that the step is allowed. It does the step. Then it looks again. When the model says "finished", the program does not take its word for it.

## Analogy

Think of a new intern using a company computer while a supervisor stands behind. The intern suggests each click. The supervisor has a rulebook and can say no. At the end, a second person who did not watch the intern's thinking checks the receipt.

- The intern is the planning model.
- The supervisor is ordinary code.
- The second person is the judge.

The analogy breaks in one place: the intern and the judge here are the same model, called separately.

## How it really works

1. Passwords in your task are swapped for the stand-in `{{password}}`.
2. The model writes the **finish line**: what success should look like, and whether you asked for a final step such as ordering.
3. A fresh browser opens.
4. **Perceive:** the page becomes a text **outline**, a list of elements where each has a short ID such as `e15`.
5. **Plan:** the model returns one action as strict JSON.
6. **Check:** code rejects unknown IDs, off-site addresses and login values you did not give.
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

A real run with Sonnet 5.6 on a practice shop: log in, buy the cheapest product, finish the checkout. It ended `SUCCESS` in 13 steps, about 36 seconds and $0.12.

| What happened | Which code did it |
|---|---|
| The password became `{{password}}` before any model call | `safety.py` |
| The model wrote the finish line; code checked the address really appears in the task | `loop.py`, `prompts.py` |
| Step 1: open the site | `loop.py`, `browser.py` |
| Steps 2 to 4: type the username, type `{{password}}`, press Login. The real password was put in only at the moment of typing | `safety.py`, `browser.py` |
| Step 5: the model compared all the prices and added the cheapest item | the model, guided by `prompts.py` |
| Steps 6 to 11: cart, checkout, three form fields. Each box was read back after typing | `browser.py` |
| Step 12: press Finish. No approval was asked, because the task asked to complete the order | `loop.py` |
| Step 13: `done`, quoting "Thank you for your order!". The code check passed, then the judge agreed | `verifier.py` |

**Recall:** if the task had said only "add the cheapest item to the cart", what would happen if the model then clicked "Finish"?

# The files, in the order data flows

## config.py

**Idea:** one place for the settings, so limits and keys are not scattered around.
**How:** it reads `.env`, then checks the types and ranges with pydantic. Keys are stored as "secret strings" that print as stars. A bad setting is reported by name, never by value.
**Connects to:** everything receives a `Settings` object.
**Recall:** why report only the name of a wrong setting?

## models.py

**Idea:** agree on the shape of the messages before building the parts, like standard forms passed between departments.
**How:** pydantic classes. `Action` is one step from the model, `PageView` is what the agent knows about a page, `Result` is the ending, and `UserChannel` is how the loop talks to a person. Every `Action` field must be present but may be empty, because strict JSON output requires that. Extra fields are refused.
**Recall:** why is `Action` described as untrusted?

## cli.py

**Idea:** the simplest way to run one task, with the terminal as the "chat".
**How:** it prints progress, asks questions with `input()`, and ignores screenshots because the report saves them. It exits with 0 only for `SUCCESS`.
**Connects to:** it offers the same `UserChannel` as the bot, so the loop cannot tell them apart.
**Recall:** what would you have to write to add a different chat app?

## bot.py

**Idea:** the Telegram front desk. It must keep listening while a task is working.
**How:** only listed users in private chats are answered. A task runs in the background, so `/stop` and your replies still arrive. A question waits on a **future**, an empty box that your reply fills. Buttons carry a random question ID, so old ones do nothing. One progress message is edited at most every 2 seconds. Telegram errors are logged, not allowed to stop the task, and the token is blanked in logs.
**Recall:** what would go wrong if the bot simply waited for the task to finish before reading the next message?

## loop.py

**Idea:** the supervisor. It owns the circle, the limits and the final verdict.
**How:** `TaskRun` keeps the steps, notes and counters. Each turn it builds a prompt, gets one `Action`, and either handles it (`done`, `blocked`, `ask_user`, `look`) or checks it and sends it to the browser. It stops loops three ways: the same action on an unchanged page (refused after 2), the same action at one address (after 6), and 6 useless steps in a row. It also limits steps, time and cost. It asks before a final step you did not request (click, Enter or Space on words such as "order" or "delete"), and it refuses a `done` quote that the agent typed itself. Every ending, including a crash, becomes a `Result`.
**Recall:** why exclude the time spent waiting for the user from the time limit?

## safety.py

**Idea:** rules that hold even if the model is fooled, because they are code and not instructions.
**How:** `SecretVault` finds passwords in your text with patterns, and swaps them for stand-ins. For your replies, the question is used as a clue too. `SitePolicy` allows the start site and its subdomains, so `example.com.evil.com` is refused. `check_action` rejects unknown IDs, keys that are not on a short list, off-site `goto`, a password outside a login form, and login values you did not give.
**Where it falls short:** pattern matching can miss an unusual phrasing.
**Recall:** why may `press` not accept a single letter?

## browser.py

**Idea:** the hands and eyes. It does what it is told and reports what it sees.
**How:** a new Chromium with no saved logins, always closed afterwards. It reads the page until two readings match, for about 2 seconds at most. It blanks password boxes before the outline leaves. A request that would move the page to another site is stopped before it is sent; because redirects can slip past that, the address is checked again after each action. Pop-up questions are cancelled unless accepting was allowed. Errors become short sentences.
**Recall:** why must the page not be re-read between planning a step and doing it?

## prompts.py

**Idea:** what the model is told, with web page text clearly fenced off.
**How:** page content sits between two marker lines that contain a random code made for that request. A page cannot guess the code, and marker lookalikes are removed. The planner sees task, finish line, notes, recent steps and the page. The judge never sees the planner's reasons, but it does see the text of the pages visited, so it can check a choice such as "cheapest". No website names and no expected answers appear.
**Where it falls short:** fencing only asks the model to treat text as data. The real protection is in code.
**Recall:** why keep the planner's reasons away from the judge?

## llm.py

**Idea:** the phone line to the model, which expects bad connections and bad answers.
**How:** it asks OpenRouter for JSON that follows a **schema** (an exact list of fields and types), then validates the reply anyway. Bad replies, timeouts, rate limits and server errors get two more tries, and the model is told what was wrong. A wrong key or no credit fails at once. Cost is added up, and no new call starts past the limit.
**Recall:** why count the cost of a reply before checking whether it is usable?

## verifier.py

**Idea:** "I am finished" is a claim, and claims need evidence.
**How:** first, code. The quote (at least 8 characters, or a clear number such as a price) must be in the visible text of a freshly read page. Every number in the answer and in the compared values must have been seen, matched whole, so 7.99 does not match 17.99. Second, the judge: a separate call that is told to look for what is missing or wrong. The first rejection gives the agent another try. The second ends as `UNVERIFIED`. A `blocked` claim needs only the quote.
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
The outline is cheaper, and it gives each element an ID, so the model does not have to guess pixel positions. A screenshot is available through `look`. I did not run my own text-against-vision comparison; the choice rests on published work (see `RESEARCH.md`).

**Why Sonnet?**
I measured it. On 21 runs of the final code, Sonnet 5.6 got all correct for $1.45 in total. Haiku 5.5 got 16 correct for $0.07. Both had no false successes. Sonnet costs much more but stalled less. The sample is small.

**How does it know it succeeded?**
A quote and numbers checked by code (never a quote the agent typed itself), then a separate judge. This lowers the risk of a false success. It does not remove it.

**What stops a malicious page?**
Page text is fenced as data, but the firm limits are in code: the start site only unless you approve another, no password outside a login form, only your login values in login forms, and approval for final steps you did not ask for. A test uses a scripted model that fully obeys a malicious page and checks that the password does not reach the other site.

**Can it still be fooled?**
Yes. A page can feed it false information, and there are known gaps: frames, 307 and 308 redirects, username-first logins, and final steps behind unusual or unlabelled buttons. See `LIMITS.md`.

**What fails?**
CAPTCHAs (it reports `BLOCKED`), canvas content, very long pages, and passwords written in unusual ways. The smaller model also asked for help when it could have worked something out.

**What would you do next?**
Stop login data leaving through any route, base approvals on what an action does, and use a judge from a different model family.
