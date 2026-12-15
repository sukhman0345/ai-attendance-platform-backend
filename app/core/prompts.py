"""Loads the LLM system prompts kept in the backend's prompts/ folder.

Each prompt is a Markdown file (prompts/<name>.md) that starts with a comment block
describing its purpose; that block is removed before use. Values are filled into
{{placeholder}} markers, and every marker must be given (and only those), so a typo
fails loudly instead of sending the model a broken prompt.

Files are re-read when they change on disk, so a prompt can be edited without
restarting the server.
"""

import re
from pathlib import Path

from app.core.config import BACKEND_ROOT

PROMPTS_DIR = BACKEND_ROOT / "prompts"
_HEADER = re.compile(r"\A\s*<!--.*?-->\s*", re.DOTALL)
_PLACEHOLDER = re.compile(r"\{\{\s*([a-z_][a-z0-9_]*)\s*\}\}")
_cache: dict[Path, tuple[float, str]] = {}


class PromptError(RuntimeError):
    pass


def _read(name: str) -> str:
    path = PROMPTS_DIR / f"{name}.md"
    try:
        mtime = path.stat().st_mtime
    except FileNotFoundError:
        raise PromptError(f"Prompt file not found: prompts/{name}.md") from None
    cached = _cache.get(path)
    if cached and cached[0] == mtime:
        return cached[1]
    text = _HEADER.sub("", path.read_text(encoding="utf-8"), count=1).strip()
    _cache[path] = (mtime, text)
    return text


def placeholders(name: str) -> set[str]:
    return set(_PLACEHOLDER.findall(_read(name)))


def load_prompt(name: str, /, **values: object) -> str:
    """The prompt prompts/<name>.md with its {{placeholders}} filled in."""
    text = _read(name)
    needed = set(_PLACEHOLDER.findall(text))
    if missing := needed - values.keys():
        raise PromptError(f"prompts/{name}.md needs values for: {', '.join(sorted(missing))}")
    if unused := values.keys() - needed:
        raise PromptError(f"prompts/{name}.md has no placeholder for: {', '.join(sorted(unused))}")
    return _PLACEHOLDER.sub(lambda m: str(values[m.group(1)]), text)


def available() -> list[str]:
    return sorted(p.stem for p in PROMPTS_DIR.glob("*.md") if p.stem.lower() != "readme")
