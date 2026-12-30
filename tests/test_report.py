import json

from agent.models import Action, Outcome, Result, Step
from agent.report import RunReport
from agent.safety import SecretVault

# A task with a password and characters that could break a report.
TASK = 'Log in as tom with password secret_sauce: find "A|B" <now> ' + "x" * 100


def test_report_is_masked_and_readable(tmp_path):
    """The report hides the password and stays readable."""
    # Write a report with one step.
    vault = SecretVault(TASK)
    report = RunReport(tmp_path, TASK, vault)
    action = Action(reason="type secret_sauce | now", action="fill", ref="e2", text="secret_sauce",
                    url=None, question=None, answer=None, quote=None, compared=["secret_sauce"])
    step = Step(number=1, action=action, ok=True, changed=False, note="line one\n[x](http://evil)")
    report.add_step(step, b"\x89PNG fake")
    path = report.finish(Result(outcome=Outcome.SUCCESS, summary="Used secret_sauce", answer="secret_sauce",
                                steps=1))

    # Check the files, the masking and the table.
    assert path == report.path / "report.md" and step.screenshot == "step-01.png"
    assert (report.path / "step-01.png").read_bytes() == b"\x89PNG fake"
    text = path.read_text(encoding="utf-8")
    data = json.loads((report.path / "steps.json").read_text(encoding="utf-8"))
    assert "secret_sauce" not in text + json.dumps(data) + report.path.name
    assert text.startswith("# Result: SUCCESS")
    assert text.index("Answer") < text.index("## Steps")
    assert "[view](step-01.png)" in text and r"\[x\](http://evil)" in text
    row = next(line for line in text.splitlines() if line.startswith("| 1 |"))
    assert row.replace("\\|", "").count("|") == 9  # page text did not add columns
    assert data["result"]["outcome"] == "SUCCESS" and data["steps"][0]["screenshot"] == "step-01.png"


def test_folder_names_are_safe_and_unique(tmp_path):
    """Odd task text still gives a usable, new folder."""
    task = 'CON: <a href="x">?*|\\/ .'
    first = RunReport(tmp_path, task, SecretVault())
    second = RunReport(tmp_path, task, SecretVault())
    empty = RunReport(tmp_path, "???", SecretVault())
    assert first.path != second.path
    assert empty.path.name.endswith("-task")
    assert not set('<>:"/\\|?* ') & set(first.path.name)
