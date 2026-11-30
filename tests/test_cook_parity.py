"""Every `cook …` command the skill documents exists in the cook CLI.

The skills hand all deterministic work to cook. When a document names a
command the CLI lacks, the agent finds out mid-run. It then runs a packaged
script directly instead. make-zh, make-full-srt and dub scan-reference were
each named in a skill, and each was missing. This test reads the documents
the way an agent does and checks each command against the installed cook
CLI.

Run: pip install video-cook pytest && python -m pytest tests -q
"""
import importlib
import re
from pathlib import Path

import pytest

DOCS = sorted((Path(__file__).resolve().parent.parent / "skills").rglob("*.md"))
INLINE = re.compile(r"`cook ([^`]+)`")
FENCED = re.compile(r"^\s*cook\s+([^\n]+)$")
WORD = re.compile(r"[a-z][a-z0-9-]*")


def cli_commands() -> set[str]:
    """Command paths the installed cook exposes: `name` and `group name`."""
    try:
        cook = importlib.import_module("cook")
    except ImportError:
        pytest.skip("video-cook is not installed in this environment")
    parser = cook.build_parser()

    def choices(p):
        for action in p._actions:
            if isinstance(getattr(action, "choices", None), dict):
                return action.choices
        return {}

    top = choices(parser)
    paths = {name for name in top if not name.startswith("-")}
    for group in ("dub",):
        if group in top:
            paths.update(f"{group} {name}" for name in choices(top[group]) if not name.startswith("-"))
    return paths


def command_path(span: str) -> list[str]:
    """Leading lowercase words of a `cook …` span, up to the first argument."""
    path = []
    for tok in span.split():
        if tok == "|" or tok.startswith(("<", "[", "--")) or not WORD.fullmatch(tok.rstrip("\\")):
            break
        path.append(tok)
    return path


def documented_commands() -> dict[str, set[str]]:
    """{command path: {documents naming it}} over inline spans and fenced blocks."""
    found: dict[str, set[str]] = {}
    for doc in DOCS:
        in_fence = False
        for line in doc.read_text(encoding="utf-8").splitlines():
            if line.lstrip().startswith("```"):
                in_fence = not in_fence
                continue
            spans = INLINE.findall(line)
            if in_fence:
                spans += FENCED.findall(line)
            for span in spans:
                p = " ".join(command_path(span))
                if p:
                    found.setdefault(p, set()).add(doc.name)
    return found


def test_documents_were_found():
    assert DOCS, "no skill documents under skills/"


def test_every_documented_command_exists():
    missing = {p: docs for p, docs in documented_commands().items() if p not in cli_commands()}
    assert not missing, "cook commands the skill names that the installed CLI lacks: " + "; ".join(
        f"`cook {p}` ({', '.join(sorted(docs))})" for p, docs in sorted(missing.items()))
