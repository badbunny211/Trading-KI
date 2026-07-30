"""Chat-Log loader — surfaces past conversations to future sessions.

The log lives in ``chat_log/`` at the repo root and consists of Markdown
files named ``YYYY-MM-DD-<slug>.md``. This module reads them (newest first)
and exposes a small ``ChatContext`` object.

The current version does not feed the LLM directly — it simply makes the
files discoverable so a new Claude session can read them via the normal
file tools. Later, when we add an LLM-scout loop, this is where the
retrieval + summarisation will hook in.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable


@dataclass
class ChatEntry:
    path: Path
    date: str        # YYYY-MM-DD from filename
    slug: str        # remainder after the date
    title: str       # first "# ..." line, or the slug if missing

    def read_text(self) -> str:
        return self.path.read_text(encoding="utf-8")


@dataclass
class ChatContext:
    root: Path
    entries: list[ChatEntry] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.entries)

    def latest(self, n: int = 5) -> list[ChatEntry]:
        return self.entries[:n]

    def find(self, keyword: str) -> list[ChatEntry]:
        needle = keyword.lower()
        return [e for e in self.entries if needle in e.title.lower() or needle in e.slug.lower()]


def load(root: Path | str) -> ChatContext:
    """Load every ``chat_log/*.md`` under ``root`` (newest first).

    Missing directory returns an empty context — never raises. Files that
    do not match the ``YYYY-MM-DD-…`` prefix are ignored on purpose so
    ``README.md`` and other prose files stay out of the timeline.
    """
    root = Path(root)
    chat_dir = root / "chat_log"
    entries: list[ChatEntry] = []
    if not chat_dir.is_dir():
        return ChatContext(root=root, entries=entries)

    for path in sorted(chat_dir.glob("*.md"), reverse=True):
        stem = path.stem
        if len(stem) < 11 or stem[4] != "-" or stem[7] != "-" or stem[10] != "-":
            continue
        date = stem[:10]
        slug = stem[11:]
        title = _first_heading(path) or slug.replace("-", " ").title()
        entries.append(ChatEntry(path=path, date=date, slug=slug, title=title))
    return ChatContext(root=root, entries=entries)


def _first_heading(path: Path) -> str:
    try:
        with path.open("r", encoding="utf-8") as f:
            for line in f:
                stripped = line.strip()
                if stripped.startswith("# "):
                    return stripped[2:].strip()
    except OSError:
        pass
    return ""


def format_summary(ctx: ChatContext, limit: int = 5) -> str:
    """Short human-readable summary of the last N entries."""
    if ctx.count == 0:
        return "chat_log/ empty — no prior sessions to load"
    lines = [f"{ctx.count} chat entr{'y' if ctx.count == 1 else 'ies'} in {ctx.root / 'chat_log'}:"]
    for entry in ctx.latest(limit):
        lines.append(f"  · {entry.date} — {entry.title}")
    return "\n".join(lines)


def all_paths(ctx: ChatContext) -> Iterable[Path]:
    return (e.path for e in ctx.entries)
