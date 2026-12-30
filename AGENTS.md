# AGENTS.md

## Project
A Telegram-controlled agent that completes plain-English web tasks in its own browser, on sites it has not been scripted for, and reports honestly whether it succeeded.

## Workflow
- Plan before coding.
- Keep changes small.
- After every change, run the checks and report the commands and their results.
- Never claim something works without running it.

## Files
These are the source of truth. Read them before working and keep them up to date:
- `RESEARCH.md`
- `PLAN.md`
- `DESIGN.md`
- `REVIEW.md`
- `EXPLAIN.md`

## Code rules
- Secrets live only in `.env`, which is never committed. List the variable names in `.env.example`.
- Validate all input on the server.
- Use parameterized queries only.
- Treat all LLM output as untrusted.
- Show clear error messages without stack traces.
- Give every code block one short, plain comment saying what it does.

## Commands
Planned; confirm each one when the code exists. Run them inside the virtual environment.
- Run the bot: `python -m agent.bot`
- Run one task: `python -m agent.cli "<task>"`
- Test: `python -m pytest`
- Lint: `python -m ruff check .`

## Done means
- The feature works when run.
- Tests pass.
- The change is explained in plain words.
