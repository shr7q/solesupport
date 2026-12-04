"""Policy documents: template rendering from canonical rules, frontmatter parsing and validation.

Templates live in data/policy_templates/*.md and use `{{ tier.field|filter }}` placeholders that
resolve against data/policy_rules.yaml, so every number in the knowledge base comes from the same
config the business rules execute. Rendered files go to data/knowledge_base/<category>/<ID>.md.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.services.policy_config import PolicyRules, Tier

GENERATED_NOTE = "<!-- Generated from data/policy_templates by `python -m app.rag.policies`. -->"
_PLACEHOLDER = re.compile(r"\{\{\s*([a-z_.]+)\s*(?:\|\s*([a-z]+)\s*)?\}\}")
_FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n(.*)\Z", re.S)
_COMMENT = re.compile(r"<!--.*?-->", re.S)

Category = Literal[
    "returns", "refunds", "shipping", "membership", "exchanges", "warranty", "products", "support",
]  # fmt: skip


class PolicyDocumentError(ValueError):
    pass


class PolicyDocMeta(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[A-Z]{3}-\d{3}$")
    title: str = Field(min_length=3)
    category: Category
    audience: Literal["public", "verified_member"]
    allowed_tiers: tuple[Tier, ...] = Field(min_length=1)
    version: str = Field(min_length=1)
    effective_from: date
    effective_to: date | None = None

    @field_validator("allowed_tiers")
    @classmethod
    def _unique(cls, v: tuple[Tier, ...]) -> tuple[Tier, ...]:
        if len(set(v)) != len(v):
            raise ValueError("duplicate tiers")
        return v


class PolicyDocument(BaseModel):
    model_config = ConfigDict(frozen=True)

    meta: PolicyDocMeta
    body: str  # Markdown body without frontmatter or HTML comments
    path: str  # repo-relative
    checksum: str  # sha256 of the full rendered file


def _fmt_money(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def _resolve(expr: str, flt: str | None, rules: PolicyRules) -> str:
    head, _, rest = expr.partition(".")
    if head in {t.value for t in Tier}:
        value = getattr(rules.tier(head), rest)
    elif head == "store_timezone":
        value = rules.store_timezone
    elif head == "policy_version":
        value = rules.policy_version
    else:
        raise PolicyDocumentError(f"unknown placeholder {expr!r}")
    if flt is None:
        return str(value)
    if flt == "money":
        return _fmt_money(int(value))
    if flt == "range":
        lo, hi = value
        return f"{lo}–{hi}"
    if flt == "yesno":
        return "Yes" if value else "No"
    raise PolicyDocumentError(f"unknown filter {flt!r}")


def render_template(text: str, rules: PolicyRules) -> str:
    """Fill placeholders and stamp version/effective date from the canonical rules."""
    m = _FRONTMATTER.match(text)
    if not m:
        raise PolicyDocumentError("template is missing YAML frontmatter")
    front = yaml.safe_load(m.group(1)) or {}
    if "version" in front or "effective_from" in front:
        raise PolicyDocumentError("templates must not set version/effective_from")
    front["version"] = rules.policy_version
    front["effective_from"] = rules.effective_from.isoformat()
    try:
        body = _PLACEHOLDER.sub(lambda mm: _resolve(mm.group(1), mm.group(2), rules), m.group(2))
    except AttributeError as exc:
        raise PolicyDocumentError(f"unknown rule field: {exc}") from exc
    if "{{" in body or "}}" in body:
        raise PolicyDocumentError("unresolved placeholder")
    head = yaml.safe_dump(front, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{head}\n---\n{GENERATED_NOTE}\n{body.rstrip()}\n"


def render_corpus(template_dir: Path, rules: PolicyRules) -> dict[str, str]:
    """Return {relative output path: rendered text} for every template."""
    out: dict[str, str] = {}
    for tpl in sorted(template_dir.glob("*.md")):
        rendered = render_template(tpl.read_text(encoding="utf-8"), rules)
        doc = parse_document(rendered, path=tpl.name)
        out[f"{doc.meta.category}/{doc.meta.id}.md"] = rendered
    return out


def parse_document(text: str, *, path: str) -> PolicyDocument:
    m = _FRONTMATTER.match(text)
    if not m:
        raise PolicyDocumentError(f"{path}: missing YAML frontmatter")
    try:
        raw = yaml.safe_load(m.group(1))
        meta = PolicyDocMeta.model_validate(raw)
    except (yaml.YAMLError, ValidationError) as exc:
        raise PolicyDocumentError(f"{path}: invalid frontmatter: {exc}") from exc
    if meta.effective_to is not None and meta.effective_to <= meta.effective_from:
        raise PolicyDocumentError(f"{path}: effective_to must be after effective_from")
    body = _COMMENT.sub("", m.group(2)).strip()
    if not re.search(r"^## \S", body, re.M):
        raise PolicyDocumentError(f"{path}: document has no sections")
    if meta.audience == "verified_member" and len(meta.allowed_tiers) == len(Tier):
        raise PolicyDocumentError(f"{path}: member-only document must restrict tiers")
    checksum = hashlib.sha256(text.encode()).hexdigest()
    return PolicyDocument(meta=meta, body=body, path=path, checksum=checksum)


def load_corpus(
    kb_dir: Path, rules: PolicyRules, repo_root: Path | None = None
) -> list[PolicyDocument]:
    """Load and validate every document; reject duplicates and config mismatches."""
    docs: list[PolicyDocument] = []
    seen: dict[str, str] = {}
    for f in sorted(kb_dir.rglob("*.md")):
        rel = str(f.relative_to(repo_root)) if repo_root else str(f)
        doc = parse_document(f.read_text(encoding="utf-8"), path=rel)
        if f.stem != doc.meta.id:
            raise PolicyDocumentError(f"{rel}: file name does not match id {doc.meta.id}")
        if f.parent.name != doc.meta.category:
            raise PolicyDocumentError(f"{rel}: folder does not match category")
        if doc.meta.id in seen:
            raise PolicyDocumentError(f"duplicate document id {doc.meta.id}: {seen[doc.meta.id]}")
        if doc.meta.version != rules.policy_version:
            raise PolicyDocumentError(
                f"{rel}: version {doc.meta.version} != policy_rules {rules.policy_version}"
            )
        seen[doc.meta.id] = rel
        docs.append(doc)
    if not docs:
        raise PolicyDocumentError(f"no policy documents found in {kb_dir}")
    return docs
