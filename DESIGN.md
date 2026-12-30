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

class SitePolicy:
    def __init__(self, start_url: str) -> None
    def allows(self, url: str) -> bool
    def approve(self, url_or_host: str) -> None

def normalise_url(url: str) -> str                      # raises ValueError unless http(s) with a host
def check_action(action, view, vault, policy) -> str | None   # None = allowed, else plain reason

# browser.py: context manager, always closes
class Browser:
    def __init__(self, vault, policy, headless=True) -> None
    async def __aenter__(self) / __aexit__(...)
    async def perceive(self) -> PageView                # settles, at most 2 s; masked
    async def act(self, action: Action, accept_dialog: bool = False) -> ActResult   # never raises for page problems
    async def screenshot(self) -> bytes                 # PNG, password boxes hidden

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

## llm.py, prompts.py, verifier.py (agent B)

```python
# llm.py
class LLMError(Exception)           # message safe to show, never contains the key
class BudgetExceeded(LLMError)
class LLM:
    def __init__(self, settings: Settings, client=None) -> None    # client injectable for tests
    cost_usd: float
    async def ask(self, messages: list[dict], reply_type: type[T]) -> T   # strict JSON schema, validated, retried twice

# prompts.py: returns OpenAI-style message lists; no site names, no expected answers
def finish_line_messages(task: str) -> list[dict]
def plan_messages(task, finish: FinishLine, steps: list[Step], view: PageView, notes: list[str], png: bytes | None = None) -> list[dict]
def judge_messages(task, finish, action: Action, steps, view, visited_text) -> list[dict]

# verifier.py
def check_evidence(action: Action, view: PageView, visited_text: list[str]) -> list[str]   # problems; empty = passes
async def judge(llm, task, finish, action, steps, view, visited_text) -> Verdict
```

Rules:
- Page text sits between clear untrusted-data markers that page text cannot forge.
- The judge treats the answer as a claim to test and never sees `Action.reason`. It sees the text of the pages visited, so it can check choices such as "cheapest".
- Evidence uses `PageView.text`, never the outline, and ignores spacing.
- Prompt inputs are already masked. The model writes `{{password}}` literally.

## loop.py, cli.py

`async def run_task(task: str, channel: UserChannel, settings: Settings, llm=None) -> Result`

The loop owns limits, repeat detection, questions to the user, and the final result.

## bot.py

Implements `UserChannel`. When `ask` gets `options`, they appear as buttons; otherwise the user types a reply.
