# DESIGN

How the parts fit together. `PLAN.md` says what and when; this file fixes the interfaces.

`browser.py` never calls a model. `loop.py` never calls Playwright. They exchange only the types in `agent/models.py`.

## browser.py, safety.py, report.py (agent A)

```python
# safety.py: no Playwright, no model
class SecretVault:
    def __init__(self, task: str = "") -> None          # finds passwords in the task
    def add_user_text(self, text: str, is_password: bool = False) -> None  # replies too
    def mask(self, text: str) -> str                    # real value -> {{password}}, {{password2}}...
    def resolve(self, text: str) -> str                 # {{password}} -> real value, only just before typing
    def user_supplied(self, value: str) -> bool         # did this value come from the user?
    def bind(self, url: str) -> None                    # passwords without a site now belong to this one
    def may_type_on(self, text: str, url: str) -> bool  # do the passwords in text belong to this site?
    def allow_on(self, text: str, host: str) -> None    # the user agreed to one more site
    def contains_secret(self, text: str) -> bool
    def long_secrets(self) -> list[str]                 # to hide in screenshots

def passwords_in_reply(question: str, reply: str) -> list[str]
def is_private(url: str) -> bool                        # this computer or the local network

class SitePolicy:
    def __init__(self, start_url: str) -> None
    def allows(self, url: str) -> bool
    def approve(self, url_or_host: str) -> None

def normalise_url(url: str) -> str                      # raises ValueError unless http(s) with a host
def check_action(action, view, vault, policy) -> str | None   # None = allowed, else plain reason

# browser.py: context manager, always closes
class Browser:
    def __init__(self, vault, policy, headless=True, *, compact_outline=False,
                 block_media=False, cdp_url="") -> None
    async def __aenter__(self) / __aexit__(...)
    async def perceive(self) -> PageView                # settles, at most 2 s; masked
    async def act(self, action: Action, accept_dialog: bool = False) -> ActResult   # never raises for page problems
    async def item_around(self, ref: str) -> str | None # what a button belongs to, such as one product
    async def screenshot(self) -> bytes                 # PNG, password boxes hidden

# memory.py: pure notes, no browser and no model
class Memory:
    def __init__(self, task: str) -> None
    def saw(self, view: PageView) -> None               # keeps the key lines of a page
    def facts(self, view: PageView) -> str              # key lines of other pages, for the planner
    def repeat_warning(self, action, label, item, url) -> str | None
    def did(self, action, label, item, before, after) -> None
    def repeats(self) -> list[str]                      # done more than once, for the judge

# report.py
class RunReport:
    def __init__(self, runs_dir: Path, task: str, vault) -> None   # makes runs/<time>-<slug>/
    path: Path
    def add_step(self, step: Step, png: bytes | None = None) -> None   # saves the picture, sets step.screenshot
    def finish(self, result: Result) -> Path            # steps.json and report.md, all masked
```

Rules:
- `act` handles click, fill, select, press, scroll, wait, goto, back. Others belong to the loop.
- `check_action` is pure: unknown refs, missing fields, bad addresses, off-site `goto`, login-form values the user did not supply.
- Main-page and new-tab navigations to a site not allowed are stopped by `context.route` and reported in `ActResult.blocked_site`. The address is checked again after each action, because a redirect may skip the route. Images, scripts and frames from other sites load normally.
- `SitePolicy`: same host, or a subdomain of the start host, ignoring `www.`. `evil-saucedemo.com` and `saucedemo.com.evil.com` are not allowed.
- Browser questions such as `confirm()` are dismissed unless `accept_dialog=True`. The message goes in `ActResult.dialog`.
- Snapshots always use `mode="ai"`, only inside `perceive`. IDs match `(f\d+)?e\d+`.

- `press` accepts only named keys such as Enter and Tab, so letters cannot be typed around the login rule.
- `{{password}}` may only be typed into a login or password form.
- Each password is bound to a site. Another site gets `ActResult.password_site`, and the loop asks the user before `allow_on`.
- A login box in a frame of a site not allowed is refused.
- A request carrying a password: a navigation (frames too) to a site not allowed is stopped, and every 307 or 308 hop is checked, at most 5.
- A password given for an `https` address is not typed on `http` without the user's approval.
- WebSockets into the private network are closed, and frames redirected there are removed.
- Requests to private network addresses are aborted unless the policy allows that host.

## llm.py, prompts.py, verifier.py (agent B)

```python
# llm.py
class LLMError(Exception)           # message safe to show, never contains the key
class BudgetExceeded(LLMError)
class LLM:
    def __init__(self, settings: Settings, client=None) -> None    # client injectable for tests
    cost_usd: float
    calls: int
    escalated: bool
    def model_for(self, reply_type) -> str      # judge model for Verdict, fallback once escalated
    def escalate(self) -> None                  # does nothing without a fallback model
    async def ask(self, messages: list[dict], reply_type: type[T]) -> T   # strict JSON schema, validated, retried twice

# prompts.py: returns OpenAI-style message lists; no site names, no expected answers
def finish_line_messages(task: str) -> list[dict]
def plan_messages(task, finish: FinishLine, steps: list[Step], view: PageView, notes: list[str], png: bytes | None = None, actions_per_call: int = 1) -> list[dict]
def judge_messages(task, finish, action: Action, steps, view, visited_text, facts="") -> list[dict]

# verifier.py
def check_evidence(action: Action, view: PageView, visited_text: list[str]) -> list[str]   # problems; empty = passes
def check_choice(task: str, action: Action) -> list[str]     # recompute cheapest, latest and so on
def choice_facts(task: str, action: Action, visited_text) -> str   # for the judge
# check_choice stays out when the task adds a condition ("second", "in stock", "under", a rating)
async def judge(llm, task, finish, action, steps, view, visited_text, facts="") -> Verdict
```

Rules:
- Page text sits between clear untrusted-data markers that page text cannot forge.
- The judge treats the answer as a claim to test and never sees `Action.reason`. It sees the text of the pages visited, so it can check choices such as "cheapest".
- Evidence uses `PageView.text`, never the outline, and ignores spacing.
- Prompt inputs are already masked. The model writes `{{password}}` literally.

## loop.py, cli.py

`async def run_task(task: str, channel: UserChannel, settings: Settings, llm=None) -> Result`

The loop owns limits, repeat detection, questions to the user, and the final result.

- The planner replies with a `Plan` of 1 to 10 `Action`s. After a fill, the loop may also run more fills and one ordinary click. It drops the rest after a failed step, a new address or a changed label.
- The fallback model takes over after 2 useless steps, a rejected `done`, or before `ask_user` or `blocked`.
- One approval covers one action. Delete-type buttons always need one.
- A question from the model shows the site it was asked on.
- Both prompts say a reported failure is not `done`.

## config.py

`PROFILE` (`balanced`, `economy`, `quality`) sets several values at once. All three set `JUDGE_MODEL` to `google/gemini-4-hydrogen`. A single setting in `.env` wins. `LLM_BASE_URL` and `BROWSER_CDP_URL` must be encrypted unless on this computer.

## bot.py

Implements `UserChannel`. When `ask` gets `options`, they appear as buttons; otherwise the user types a reply.
