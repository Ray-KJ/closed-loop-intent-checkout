"""The READMEs name only make targets that exist, and give the demo steps in order.

Reads README.md, demo/README.md and the Makefile from the repository root (CORE_DIR's
parent; `make core-check` mounts them there read-only). No database.
"""

import re
import shlex

from core.settings import CORE_DIR

ROOT = CORE_DIR.parent
_TARGET = re.compile(r"^([a-z][a-z0-9-]*):(?!=)")
_CODE_SPAN = re.compile(r"`([^`]+)`")
_HEADING = re.compile(r"^#+ ")


def _targets() -> set[str]:
    lines = (ROOT / "Makefile").read_text().splitlines()
    return {m.group(1) for line in lines if (m := _TARGET.match(line))}


def _make_commands(text: str) -> list[str]:
    """Inline code spans starting `make ` (within one line), and fenced lines starting it."""
    commands, fenced = [], False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif fenced:
            if line.strip().startswith("make "):
                commands.append(line.strip())
        else:
            commands += [span for span in _CODE_SPAN.findall(line) if span.startswith("make ")]
    return commands


def _target_of(command: str) -> str:
    """The first word after `make` without `=`, split as the shell splits words."""
    return next(word for word in shlex.split(command)[1:] if "=" not in word)


def test_readme_make_commands_are_targets():
    commands = []
    for path in (ROOT / "README.md", ROOT / "demo" / "README.md"):
        commands += _make_commands(path.read_text())
    assert commands

    missing = sorted({_target_of(c) for c in commands} - _targets())

    assert not missing, f"README names make targets the Makefile lacks: {missing}"


def test_readme_names_demo_steps():
    text = (ROOT / "README.md").read_text()
    steps = ["make up", "make migrate", "make import-catalog", "make demo-trap", "make demo-funds"]
    positions = [text.find(step) for step in steps]
    assert -1 not in positions, dict(zip(steps, positions, strict=True))
    assert positions == sorted(positions), dict(zip(steps, positions, strict=True))
    assert "make db-password" in text

    lines = text.splitlines()
    start = next(
        i for i, line in enumerate(lines) if _HEADING.match(line) and "Before the demo" in line
    )
    end = next((i for i in range(start + 1, len(lines)) if _HEADING.match(lines[i])), len(lines))
    section = "\n".join(lines[start:end])
    for word in ("make demo-reset", "passkey", "watching"):
        assert word in section, f"Before the demo lacks {word!r}"
