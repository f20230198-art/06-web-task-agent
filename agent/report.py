"""Writes one folder per run: screenshots, steps.json and a readable report.md, all masked."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from agent.models import Result, Step
from agent.safety import SecretVault


class RunReport:
    """The written record of one task run."""
    def __init__(self, runs_dir: Path, task: str, vault: SecretVault) -> None:
        """Make a new folder for this run."""
        self.vault = vault
        self.task = vault.mask(task)
        self.steps: list[dict] = []
        # Only letters, digits and dashes, so the name is safe on Windows.
        slug = re.sub(r"[^a-z0-9]+", "-", self.task.lower()).strip("-")[:40].strip("-") or "task"
        name = f"{time.strftime('%Y%m%d-%H%M%S')}-{slug}"
        self.path = Path(runs_dir) / name
        # Add a number if the folder name is already taken.
        number = 1
        while True:
            try:
                self.path.mkdir(parents=True)
                break
            except FileExistsError:  # another run took this name, perhaps just now
                number += 1
                self.path = Path(runs_dir) / f"{name}-{number}"

    def _masked(self, value):
        """Mask every string inside a value made of dicts and lists."""
        if isinstance(value, str):
            return self.vault.mask(value)
        if isinstance(value, dict):
            return {key: self._masked(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self._masked(item) for item in value]
        return value

    def add_step(self, step: Step, png: bytes | None = None) -> None:
        """Save the screenshot and remember the step."""
        if png:
            step.screenshot = f"step-{step.number:02d}.png"
            (self.path / step.screenshot).write_bytes(png)
        self.steps.append(self._masked(step.model_dump(mode="json")))

    def finish(self, result: Result) -> Path:
        """Write steps.json and report.md. Returns the path of report.md."""
        result_data = self._masked(result.model_dump(mode="json"))
        result_data["report_dir"] = self.path.name  # no personal folder names in a shared report
        data = {"task": self.task, "result": result_data, "steps": self.steps}
        (self.path / "steps.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
        report = self.path / "report.md"
        report.write_text(self._markdown(result_data), encoding="utf-8")
        return report

    def _markdown(self, result: dict) -> str:
        """Build the text of report.md: the result first, then the steps."""
        # The heading and the answer.
        lines = [f"# Result: {result['outcome']}", "", _plain(result["summary"]), ""]
        if result["answer"]:
            lines.append(f"- **Answer:** {_plain(result['answer'])}")
        if result["evidence"]:
            lines.append(f"- **Evidence:** {_plain(result['evidence'])}")
        # Numbers about the run, then the start of the table.
        lines += [
            f"- **Steps:** {result['steps']}",
            f"- **Time:** {result['seconds']:.1f} s",
            f"- **Cost:** ${result['cost_usd']:.4f}",
            f"- **Model:** {_plain(result['model']) or '-'}",
            "", "## Task", "", _plain(self.task), "", "## Steps", "",
            "| # | Action | Details | Why | Worked | Page changed | Note | Screenshot |",
            "|---|---|---|---|---|---|---|---|",
        ]
        # One table row for each step.
        for step in self.steps:
            action = step["action"]
            details = " ".join(action[key] for key in ("ref", "text", "url", "question", "answer")
                               if action[key])
            picture = f"[view]({step['screenshot']})" if step["screenshot"] else ""
            cells = [
                str(step["number"]), action["action"], _plain(details), _plain(action["reason"]),
                "yes" if step["ok"] else "no", "yes" if step["changed"] else "no",
                _plain(step["note"]), picture,
            ]
            lines.append("| " + " | ".join(cells) + " |")
        return "\n".join(lines) + "\n"


def _plain(text: str) -> str:
    """One line of text that cannot break the table or add links or HTML."""
    text = " ".join(str(text).split())
    return re.sub(r"([\\`|\[\]<>*])", r"\\\1", text)
