"""System prompts live in prompts/*.md, not in the code."""

from pathlib import Path

import pytest

from app.ai.prompts import chat_system_prompt, check_prompts
from app.core import prompts as loader
from app.core.security import Actor, Role

BACKEND = Path(__file__).resolve().parents[1]


def test_every_prompt_file_describes_itself():
    files = sorted((BACKEND / "prompts").glob("*.md"))
    assert len(files) >= 10
    for f in files:
        if f.stem == "README":
            continue
        head = f.read_text(encoding="utf-8").lstrip()
        assert head.startswith("<!--") and "Purpose:" in head.split("-->")[0], f.name
        assert f.stem in (BACKEND / "prompts" / "README.md").read_text(), f"{f.name} missing from prompts/README.md"
    check_prompts()


def test_prompts_render_per_role():
    admin = chat_system_prompt(Actor("admin", Role.ADMIN))
    teacher = chat_system_prompt(Actor("T001", Role.TEACHER))
    for text in (admin, teacher):
        assert "{{" not in text and "<!--" not in text and "Purpose:" not in text
        assert "Golden rules" in text and "below 75%" in text
        assert "exactly ONE missing thing per message" in text
        assert "Scope: this platform only" in text and "Platform overview" in text
    assert "send_custom_parent_email" in admin and "Writing a custom email" in admin
    assert "## Fees and payments" in admin and "## Fees and payments" not in teacher
    assert "send_custom_parent_email" not in teacher and "cannot send other kinds of emails" in teacher


def test_loader_checks_placeholders_and_rereads_edits(tmp_path, monkeypatch):
    monkeypatch.setattr(loader, "PROMPTS_DIR", tmp_path)
    f = tmp_path / "demo.md"
    f.write_text("<!--\nPurpose: test\n-->\nHello {{name}}, today is {{ day }}.", encoding="utf-8")
    assert loader.load_prompt("demo", name="Asha", day="Monday") == "Hello Asha, today is Monday."
    with pytest.raises(loader.PromptError, match="needs values for: day"):
        loader.load_prompt("demo", name="Asha")
    with pytest.raises(loader.PromptError, match="no placeholder for: extra"):
        loader.load_prompt("demo", name="Asha", day="Monday", extra=1)
    with pytest.raises(loader.PromptError, match="not found"):
        loader.load_prompt("missing")
    import os
    f.write_text("Hi {{name}}.", encoding="utf-8")
    os.utime(f, (f.stat().st_atime, f.stat().st_mtime + 5))  # edited later
    assert loader.load_prompt("demo", name="Asha") == "Hi Asha."


def test_prompt_text_is_not_in_the_code():
    """Sentences that now live in prompts/ must not also be hard-coded in Python."""
    moved = ["Golden rules", "tool limit reached", "Never confirm on the user's behalf",
             "Only send messages a person has approved", "Nothing has changed yet",
             "does not change anything by itself", "Writing a custom email",
             "not a general-purpose assistant", "I'm designed specifically to assist"]
    for path in [*(BACKEND / "app").rglob("*.py"), *(BACKEND / "email_mcp").rglob("*.py")]:
        text = path.read_text(encoding="utf-8")
        for phrase in moved:
            assert phrase not in text, f"{path.relative_to(BACKEND)} still contains prompt text: {phrase!r}"
