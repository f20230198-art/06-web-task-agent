# RESEARCH: Web Task Agent (Challenge 6)

Researched 30 Dec 2026. Labels used below:
- **[tested]**: I ran it on this laptop today.
- **[source n]**: from a page I opened, listed in the sources table.
- **[estimate]** or **[unverified]**: not proven yet.

## 1. The task

Build an agent that takes a plain-English web task from Telegram, launches its own browser on the laptop, works out the steps on pages it has never seen, and sends screenshots back to the chat. It must check that it really succeeded, recover from popups and failed clicks, and stop and ask when it is truly blocked.

### A complete answer must deliver

| Item | Detail |
|---|---|
| Running agent | Started from the README, controlled from Telegram |
| Own browser | Launched for each task and closed afterwards |
| General loop | Perceive, plan, act, verify, with no steps written for a specific site |
| Recovery | Popups, cookie banners, clicks that do nothing, slow content |
| Stop and ask | Missing login, locked account, CAPTCHA |
| Run reports | Screenshots and trace for every target task, including the blocked one |
| Limits note | Where it is reliable, where it is not, what to harden next |
| Model choice | Vision or text, justified on cost, speed and quality |
| Clean split | Browser driver separate from the reasoning |
| Submission | One zip by 5:00 PM: code, README, `.env.example`, no keys, and a PPT of at most 10 slides |

The held-out site is the real test. Steps hardcoded for the listed sites will not pass.

### Questions for the assessors

1. Will the held-out task run on my laptop through my Telegram bot, or on your machine from the README?
2. Will you give the login details for the held-out task in the message, or should the agent ask for them?
3. Is there a spending limit or rate limit on the OpenRouter key?
4. Should the agent ask before a final step such as "Place order", or go ahead because these are sandboxes?
5. The brief lists "log in and pull a record, such as the latest invoice" and "multi-step form", but `target-sites.md` has no exact task for either. May I choose public demo sites for them?

Defaults if nobody answers: my laptop; accept details in the task and ask if they are missing; cap spend per task; go ahead only when the task clearly asks for that final step; choose my own demo sites.

## 2. Mode: one exact plan

The task is specific, so this is one plan, not three ideas.

## 3. The plan

**Write a small agent loop in Python. Playwright is the hands, a model on OpenRouter is the brain, and plain code decides whether "done" is believable.**

```
Telegram bot  ->  Agent loop  ->  Browser driver  ->  Website
(task, asks)      (brain)         (Playwright)
                     |
                     +-> Verifier (code checks, then a separate judge)
                     +-> Run report (screenshots, steps, result)
```

### How one step works

1. **Perceive.** Wait for the page to settle, then take Playwright's accessibility snapshot: a text outline of the page where each element has a short ID such as `e15`. Add a screenshot only when the text is not enough.
2. **Plan.** The model gets the goal, recent steps and the snapshot. It returns one action in a fixed JSON format.
3. **Act.** Code checks the action is allowed and the ID exists, then Playwright performs it.
4. **Verify the step.** Compare the page before and after. If nothing changed, tell the model so and have it try something else.
5. **Repeat** until the agent says done, blocked or needs input, or hits the step, time or cost limit.

Allowed actions: `click`, `fill`, `select`, `press`, `scroll`, `wait`, `goto`, `back`, `look` (request a screenshot), `ask_user`, `done`, `blocked`.

### How it knows it succeeded

This is where to spend the extra effort.

1. **Set the finish line first.** Before acting, the model writes what success looks like, for example "an order confirmation is visible".
2. **Demand evidence.** To say `done`, the agent must quote text from the page. Code takes a fresh snapshot and checks the quote is really there.
3. **Ask a separate judge.** A second model call sees the goal, the action log and the final page, plus the answer as a claim to test, but not the agent's reasoning.
4. **Report one of four results:** `SUCCESS`, `BLOCKED`, `FAILED` or `UNVERIFIED`. If the checks disagree, it is never reported as success.

A quote proves the text is on the page, not that the task is right. For "cheapest item", the agent must also record the prices it compared, so the judge can check the choice.

### Why this fits

- **IDs from the page outline beat pixel coordinates.** A 2026 study found that how the agent names its target mattered more than what it sees [source 1]. An earlier paper also named this matching step as the major challenge [source 2].
- **Update, 30 Dec:** my own small test found text and screenshots equally accurate, with text cheaper only on small pages. See "Why read text" in `EXPLAIN.md`.
- **Text first keeps it cheap.** The SauceDemo product page is about 5,600 characters as a snapshot **[tested]**. In the 2026 study, sending a screenshot and tree at every step cost 143k input tokens for one task [source 1].
- **The page outline also completed more tasks.** Across 827 matched comparisons with three small models, the full outline finished 90.9% of tasks and screenshots 62.8% [source 20]. This is a new study by one author, and I found no sign of peer review.
- **Text plus occasional vision has worked.** The authors of one production agent reported about 85% on the WebGames benchmark this way [source 3].
- **A model judging alone is not enough.** In a 2026 study, no judge setup scored above 0.65 AUROC on one benchmark (0.5 is a coin toss), and judges were swayed by confident closing language [source 4]. Those were not browser tasks, but the lesson fits.
- **Checking only the final answer hides failures.** On 100 live-web tasks, it overstated success by 18 to 33 percentage points [source 21]. So the step log and page evidence are checked too.
- **"Blocked" is not "failed".** A strong recent verifier separates failures the agent could control from those it could not [source 5].

### What I tested today

| Test | Result |
|---|---|
| Playwright on this laptop | Works, version 1.62.0, browser already installed |
| Full SauceDemo purchase using only snapshot IDs | Reached "Thank you for your order!" in 1.7 seconds. A throwaway script chose the steps, so this proves the driver, **not** the agent |
| Cheapest item | $7.99, Sauce Labs Onesie |
| Locked account | The error appears clearly in the snapshot |
| `/dynamic_loading/2` | Shows "Loading..." right after the click and "Hello World!" when checked 7 seconds later |
| Popup on `/entry_ad` | Visible in the snapshot, but "Close" is a paragraph, not a button |

Two findings that change the design:

1. **A snapshot taken straight after a click can show the old page.** In 2 of 6 runs the address had changed but the snapshot still showed the previous form. The agent must wait for the page to settle, or it will act on stale information.
2. **Passwords appear in the snapshot.** After typing the password on SauceDemo, the given password was readable in the page text. Without masking, it would go to the model again and into the logs.

### Libraries

| Need | Choice | Why |
|---|---|---|
| Browser | Playwright for Python | Already works here; click checks and snapshots built in |
| Telegram | `python-telegram-bot` | Async and well used. Long polling means no public server |
| Model calls | `openai` package pointed at OpenRouter | Already installed; one key for every model |
| Action format | `pydantic` | Rejects badly formed model output |
| Tests, lint | `pytest`, `ruff` | Simple and standard |

No database, no web server, no agent framework.

**Upgrade Playwright first.** This laptop has 1.62.0. Version 1.64 added `page.get_by_ref("e2")`, the documented way to act on a snapshot ID [source 14]; the latest release is 1.66.1. My test used the older `aria-ref=` locator, which works but is internal. After upgrading, pin the version and repeat the purchase test, because `get_by_ref` is **[unverified]** here.

### Model choice

Prices per million tokens, from OpenRouter's live list today [source 12]. All four accept images, tool calls and structured output. Very long prompts cost more on some models, which is another reason to trim pages.

| Model | Input | Output | Role |
|---|---|---|---|
| `anthropic/claude-sonnet-5.6` | $2.00 | $10.00 | Starting choice for planning |
| `google/gemini-3.8-flash` | $0.825 | $4.125 | Middle option |
| `anthropic/claude-haiku-5.5` | $0.10 | $0.50 | Cheap option |
| `openai/gpt-6-luna` | $0.10 | $0.50 | Cheap option; also a judge from a different company |

A 15-step task at about 4,000 input and 300 output tokens per step would cost roughly $0.17 on Sonnet and under $0.01 on Haiku **[estimate]**.

I have not run any of these models on the tasks yet **[unverified]**. Start with Sonnet, then run the same tasks on Haiku and keep whichever the results support. Haiku is the cheap model to try first: in one study's sandbox, it followed hidden page instructions in 0 of 30 runs with the full outline, against 6 of 30 for GPT-6 Luna [source 20]. That is a small test, not proof of safety. That table also answers the "justify your model choice" question.

### What makes it stand out

1. **Honest results backed by evidence.** Most demos trust the agent's own "done". This one has to prove it.
2. **Security, your specialism.** Web pages can contain text that tries to hijack the agent (prompt injection), and Anthropic says no browser agent is immune [source 6]. The page outline has its own weakness: it can include instructions a person cannot see, and small models followed them in 30 of 90 test runs [source 20]. Put limits in code, not only in the prompt:
   - Stay on the task's website unless the user approves another one. Chrome uses a similar idea [source 7].
   - The model sees `{{password}}`, and code types the real value.
   - Mask secrets in snapshots, logs and reports.
   - Only listed Telegram users can give it tasks.
   - Show one demo where a page tells the agent to do something else and it does not obey.
3. **A small score table.** Several runs per task, showing success rate, steps, time, cost and false successes.

### Difficulty and risks

Difficulty: **medium**. The loop is small; reliability takes the time.

| Risk | What to do |
|---|---|
| Works on known sites, fails on the held-out one | Never put site names in prompts or code. Practise on several unseen sites, because agents are sensitive to how the same feature is built [source 22] |
| Acts on an old page | Wait until two snapshots in a row match, with a time limit |
| Loops forever | Limit steps, time and cost; detect repeated actions |
| Claims false success | Quote check plus separate judge |
| Page outline misses something (canvas, unlabelled icons) | Fall back to a screenshot; list it as a limit |
| Large pages: Automation Exercise was about 40,000 characters **[tested]** | Trim the snapshot and tell the model it was trimmed |
| Saved traces may contain passwords | Use a sanitised JSON step log as the trace. Do not ship raw Playwright traces without checking them |
| Target site or OpenRouter is down | Retry, then report it honestly. Keep recorded runs for the demo |
| Key leaks | Key only in `.env`. Leave `brief.docx` out of the zip because it contains the key |

### Schedule

See the build order in `PLAN.md`.

Practice sites that loaded today **[tested]**: [Practice Test Automation](https://practicetestautomation.com/practice-test-login/), [Books to Scrape](https://books.toscrape.com/), [Quotes to Scrape login](https://quotes.toscrape.com/login), [DemoQA form](https://demoqa.com/automation-practice-form), [Automation Exercise](https://automationexercise.com/), [Entry Ad popup](https://the-internet.herokuapp.com/entry_ad).

## 4. Closest existing projects

Stars and last push from the GitHub API on 30 Dec 2026.

| Project | Stars | Last push | Licence | Use it? |
|---|---|---|---|---|
| [browser-use](https://github.com/browser-use/browser-use) | 124,668 | 28 Dec 2026 | MIT | No. In version 1.0 the model writes Python that drives the browser, which blurs the driver/reasoning split the brief wants and hides the loop being assessed |
| [Playwright MCP](https://github.com/microsoft/playwright-mcp) | 41,655 | 28 Dec 2026 | Apache-2.0 | Borrow the idea: page outline instead of pixels |
| [agent-browser](https://github.com/vercel-labs/agent-browser) | 57,059 | 29 Dec 2026 | Apache-2.0 | Borrow the idea: read, act on an ID, read again |
| [Page Agent](https://github.com/alibaba/page-agent) | 29,833 | 28 Dec 2026 | MIT | No. Runs inside a web page; the brief names it as the thing to differ from |
| [Stagehand](https://github.com/browserbase/stagehand) | 26,445 | 24 Dec 2026 | MIT | Closest alternative: it has a Python SDK that can run a local browser. Not used, because it would hide the act and recover steps being assessed. Borrow the idea of keeping credentials away from the model |
| [Skyvern](https://github.com/Skyvern-AI/skyvern) | 23,789 | 30 Dec 2026 | AGPL-3.0 | No. A full platform, and a stricter licence |
| [Fara](https://github.com/microsoft/fara) | 6,266 | 22 Sep 2026 | MIT | No. Works from screenshots and coordinates, and needs its own model |

## 5. Recommendation

**Build the small custom loop: Python, Playwright snapshots, one OpenRouter model, Telegram, and a strict verifier.**

Using browser-use would be quicker to start, but the brief says it is testing the loop, recovery and honest reporting. Those are the parts to write and be able to explain. Playwright handles the rest.

In one sentence for the assessors: *"The model suggests each step, but code controls what it may do and checks the evidence before it can say it succeeded."*

## 6. Sources

| # | Name | Link | What it gives us |
|---|---|---|---|
| 1 | What the Agent May Say Beats What the Agent Sees (NeurIPS 2026, affinity-event poster) | https://neurips.cc/virtual/2026/158008 | Use element IDs, not coordinates; cost of sending everything. Abstract read, not the full paper |
| 2 | SeeAct (2024) | https://arxiv.org/abs/2401.01614 | Matching a plan to the right element is the hard part |
| 3 | Building Browser Agents (2025) | https://arxiv.org/abs/2511.19477 | Snapshots plus selective vision; safety limits in code |
| 4 | From Confident Closing to Silent Failure (2026) | https://arxiv.org/abs/2606.09863 | Why not to trust "done" or a judge alone |
| 5 | The Art of Building Verifiers for Computer Use Agents (2026) | https://arxiv.org/abs/2604.06240 | How to design the verifier |
| 6 | Anthropic: prompt injection defenses | https://www.anthropic.com/research/prompt-injection-defenses | No browser agent is immune |
| 7 | Google: Chrome agent security | https://blog.google/security/architecting-security-for-agentic/ | Limit which sites the agent can touch; separate checker |
| 8 | Read More, Think More (2026) | https://arxiv.org/abs/2604.01535 | Counterpoint: stronger models can do better with full HTML |
| 9 | Emergence WebVoyager (2026) | https://arxiv.org/abs/2603.29020 | Operator measured at 68.6%, not the 87% reported: publish honest numbers |
| 10 | ReAct (2022) | https://arxiv.org/abs/2210.03629 | The basic think-then-act loop |
| 11 | BrowseSafe (2025) | https://arxiv.org/abs/2511.20597 | Realistic page attacks; layered defence |
| 12 | OpenRouter model list | https://openrouter.ai/api/v1/models | Live prices and features |
| 13 | OpenRouter structured outputs | https://openrouter.ai/docs/guides/features/structured-outputs | Fixed JSON format for actions. Support varies by provider, so validate the output anyway |
| 14 | Playwright `aria_snapshot` | https://playwright.dev/python/docs/api/class-page | The page outline with element IDs |
| 15 | Playwright actionability | https://playwright.dev/python/docs/actionability | Checks done before a click |
| 16 | Playwright dialogs | https://playwright.dev/python/docs/dialogs | Browser alerts are dismissed automatically |
| 17 | Telegram Bot API | https://core.telegram.org/bots/api | Long polling, photos, buttons |
| 18 | python-telegram-bot | https://github.com/python-telegram-bot/python-telegram-bot | Telegram library, LGPL-3 |
| 19 | Hacker News: Browser Use launch | https://news.ycombinator.com/item?id=43173378 | Commenters report text-only page reading works on most pages. Opinion, not proof |
| 20 | What Should a Web Agent See (7 Dec 2026) | https://github.com/tbrunoh/tree-or-screenshot | Outline vs screenshot results; hidden-instruction tests per model. README read |
| 21 | WebRelay (Dec 2026) | https://arxiv.org/abs/2612.02298 | Why to check the process, not only the answer |
| 22 | Same Website, Different Implementations (Dec 2026) | https://arxiv.org/abs/2612.43324 | Test on varied sites; stopping correctly also varies |

For the papers I read the abstracts, not the full text. I did not open any posts on X.
