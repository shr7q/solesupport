"""Render the policy knowledge base from templates + canonical rules.

uv run python -m app.rag.policies render   # write data/knowledge_base/**
uv run python -m app.rag.policies check    # fail if the committed corpus is stale
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.config import REPO_ROOT, get_settings
from app.rag.documents import render_corpus
from app.services.policy_config import load_policy_rules

TEMPLATE_DIR = REPO_ROOT / "data" / "policy_templates"


def stale_files(kb_dir: Path, rendered: dict[str, str]) -> list[str]:
    problems = []
    for rel, text in rendered.items():
        f = kb_dir / rel
        if not f.exists() or f.read_text(encoding="utf-8") != text:
            problems.append(rel)
    expected = set(rendered)
    for f in kb_dir.rglob("*.md"):
        rel = str(f.relative_to(kb_dir))
        if rel not in expected:
            problems.append(f"{rel} (no template)")
    return sorted(problems)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.rag.policies")
    parser.add_argument("command", choices=["render", "check"])
    args = parser.parse_args()
    settings = get_settings()
    rules = load_policy_rules(settings.policy_rules_path)
    rendered = render_corpus(TEMPLATE_DIR, rules)
    kb = settings.knowledge_base_dir
    if args.command == "check":
        stale = stale_files(kb, rendered)
        if stale:
            sys.exit(
                "knowledge base is stale, run `python -m app.rag.policies render`: "
                + ", ".join(stale)
            )
        print(f"ok: {len(rendered)} documents match policy_rules {rules.policy_version}")
        return
    for f in kb.rglob("*.md"):
        f.unlink()
    for rel, text in rendered.items():
        out = kb / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
    print(f"rendered {len(rendered)} documents to {kb}")


if __name__ == "__main__":
    main()
