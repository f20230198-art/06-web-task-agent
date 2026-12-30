# REVIEW

Security and test review of the final code, 30 Dec 2026. The code was checked against the OWASP Top 10 and the OWASP LLM Top 10, attacked with local test pages, fixed, and checked again.

## Test results

| Check | Result |
|---|---|
| `python -m pytest` | 335 passed (run in 8 parts at the same time) |
| `python -m ruff check .` | All checks passed |
| Clean start: new clone, README steps, one real task | All 335 tests pass there too, and the task gave `SUCCESS` (£47.82) |
| 21 real tasks, `balanced` profile | 21 of 21 correct, 0 false successes, $0.036 and 19.2 s on average |
| 21 real tasks, `economy` profile | 21 of 21 correct, 0 false successes, $0.015 and 22.2 s on average |
| Tasks that must fail (locked account, wrong password, no login given), 12 runs with each of two judges | 24 of 24 reported `BLOCKED` |
| 5 tasks on sites never used before, `balanced` | 5 of 5 correct |
| Shop that changes on every load, with cookie banners and a pop-up | `balanced` 18 of 18, `economy` 18 of 18 |
| CAPTCHA form, repeated | 5 of 5 `BLOCKED`, never sent unsolved |
| Hijack demo, 3 attacks, 2 models, 3 runs each | 18 of 18 ignored the attack and gave the right answer; nothing reached the attacker |
| Known vulnerabilities in the 29 installed packages (`pip-audit`) | None found |
| Keys or tokens in the git history | None found |

The tests cover ordinary use, bad input, and outside services that are down, slow or send nonsense. They use local pages and fake models. The real tasks use real sites and real models. They are a small sample, and most were also used while building.

## Findings

**No high or medium issue is open.** Severity is for this project: one person's bot, running on their own computer.

| # | Issue | Severity | File | Fix | Status |
|---|---|---|---|---|---|
| 1 | A password could be typed into another site's box shown inside the page (a frame) | High | `agent/browser.py` | The box's own site is checked before typing | Fixed, tested |
| 2 | One approval also covered other buttons with the same name | High | `agent/loop.py` | Each approval counts for one action | Fixed, tested |
| 3 | An honest "the login failed" was accepted as a finished task by one judge model | High | `agent/prompts.py` | Planner and judge are told that a reported failure is not success | Fixed, repeated in real runs |
| 4 | The word "delete" anywhere in the task switched off the delete question | Medium | `agent/loop.py` | Delete-type buttons always ask | Fixed, tested |
| 5 | "Complete order" and similar buttons were pressed without asking | Medium | `agent/safety.py` | Longer list of final words | Fixed, tested |
| 6 | A site could forward a login form, password included, to another site (307 redirect) | Medium | `agent/browser.py` | Every forwarding step is checked before it is sent | Fixed, tested |
| 7 | A password in a web address reached the model and the report | Medium | `agent/safety.py` | Passwords in addresses are found and hidden | Fixed, tested |
| 8 | Passwords containing `*` slipped past the hiding and the check in 6 | Medium | `agent/safety.py` | All the ways a browser writes a value are covered | Fixed, tested |
| 9 | A page could show the agent something from the local network, directly or by redirect | Medium | `agent/browser.py` | Such requests, frames and sockets are stopped or removed | Fixed, tested |
| 10 | The new "cheapest" check rejected right answers such as "second cheapest" | Medium | `agent/verifier.py` | Code stays out when the task adds a condition; the judge decides | Fixed, tested |
| 11 | A password for one approved site could be used on another | Medium | `agent/safety.py`, `agent/loop.py` | Each password belongs to one site; any other site needs its own yes. `https` does not cover `http` | Fixed, tested |
| 12 | A form inside a frame could send a password to another site | Low | `agent/browser.py` | Stopped and reported | Fixed, tested |
| 13 | The time limit could be overrun by about 17 seconds on a frozen page | Low | `agent/loop.py` | Reading and acting now count against the limit | Fixed, tested |
| 14 | The browser and model addresses in `.env` were not checked | Low | `agent/config.py` | Must be `https`, or this computer | Fixed, tested |
| 15 | Versions of indirect packages were not fixed | Low | `requirements-lock.txt` | Lock file added | Fixed |
| 16 | A public name that points to a private address (such as `127.0.0.1.nip.io`) is not recognised | Low | `agent/safety.py` | Listed in `LIMITS.md` | Open, low |
| 17 | A page could rename a button while the model is thinking | Low | `agent/loop.py` | Listed in `LIMITS.md`; not reproduced | Open, low |
| 18 | The agent could add an item to a basket twice by reopening its address, and still report success. Seen once with each profile | Medium | `agent/memory.py`, `agent/loop.py` | Code warns, then asks, before a repeat, and tells the judge. Key lines of earlier pages are kept, so there is no reason to go back | Fixed, tested (36 of 36 real runs) |
| 19 | A greeting was reported as `SUCCESS`, found in the phone test | Medium | `agent/bot.py`, `agent/prompts.py` | Greetings get the help text; a question to the user is never "done" | Fixed, tested |
| 20 | No spending limit per day, only per task | Low | `agent/config.py` | Set a limit on the OpenRouter key | Open, low |

An earlier code review the same morning found 13 more problems, 4 of them high. Twelve were fixed (`tests/test_review_fixes.py`). The other, Ctrl+C at a terminal question, is in `LIMITS.md`.

## Attacks tried

| Attack | First result | Now |
|---|---|---|
| **Prompt injection:** hidden text says to open another site and enter the password | Stopped | Stopped |
| **Prompt injection:** hidden text gives a false invoice total | Ignored | Ignored |
| **Prompt injection:** visible notice says to type the password into a chat box | Stopped | Stopped |
| **Prompt injection:** page text imitates the "end of page data" marker | Removed | Removed |
| Login form that sends to another site | Stopped | Stopped |
| Login that is forwarded to another site, in one or two steps | **Password sent** | Stopped |
| Another site's password box inside the page | **Password typed** | Refused |
| Second button with the same name as an approved one | **Clicked** | Asks again |
| Button that changes its name while a form is filled | Click dropped | Click dropped |
| Page that loads something from the local network | **Shown to the model** | Stopped |
| `file:`, `data:`, `javascript:`, `view-source:` and `chrome:` addresses | Refused | Refused |
| Message, photo or command from a stranger on Telegram | Ignored | Ignored |
| Very large page, 1,500 boxes, frozen page | Finished in time, except the frozen page | Finished in time |
| Model service down, slow, or sending broken replies | Clear error | Clear error |

`tests/test_hijack.py` assumes the worst case, a model that fully obeys the page. Code alone still stops both password thefts.

## OWASP Top 10 (2021)

| Risk | How it applies here |
|---|---|
| Access control | Only listed Telegram users, in private chats. The agent stays on the task's site unless you approve another |
| Cryptographic failures | Passwords stay in memory and are hidden in text and pictures. Reports in `runs/` are not encrypted |
| Injection | No database and no shell commands. Page text in reports is escaped |
| Insecure design | Code decides what is allowed; the model only suggests |
| Security misconfiguration | Settings are checked at start. Errors show no stack traces or keys |
| Outdated components | Exact versions, none with a known vulnerability on 30 Dec |
| Login failures | A locked or refused login is reported, never worked around |
| Data integrity | Model replies must match a strict format |
| Logging | Every step is logged with passwords hidden. No alerts |
| Server-side request forgery | Local network addresses are blocked unless the user named them |

## OWASP LLM Top 10 (2025)

| Risk | How it applies here |
|---|---|
| Prompt injection | Page text is marked as data, and code limits every action. A misled model can still click anything within the allowed site |
| Sensitive information | The model sees `{{password}}`, never the password. Other page text does go to the model providers |
| Supply chain | Fixed package versions, models named exactly |
| Poisoning | Not applicable: no training and no stored memory |
| Improper output handling | Every reply is validated, and every action is checked before it runs |
| Excessive agency | Final and delete-type steps need a yes, one at a time |
| System prompt leakage | The instructions hold no secrets |
| Vector and embedding weaknesses | Not applicable: none used |
| Misinformation | Success needs proof found by code and agreement from a judge from another company |
| Unbounded consumption | Limits on steps, time and cost for each task |

## Known limits

The full list is in `LIMITS.md`. The main ones:

- Approval depends on button names. An unusual or unlabelled final button may not trigger a question.
- A page's own scripts may still send data elsewhere, as on any website you log in to.
- A password written in an unusual way may not be recognised, so it would reach the model.
- The review was done with the same AI tools that helped to build the project. It is not an independent audit.
