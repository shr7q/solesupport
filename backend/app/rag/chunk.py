"""Section-aware chunking.

Each `##`/`###` section becomes one chunk with its heading path, unless it exceeds the target
size, in which case it is split on paragraph boundaries with a small overlap. Short sections are
kept intact (no padding or merging), because policy clauses are short and self-contained.
Token counts are estimated as ceil(chars / 4); the corpus is small enough that exact tokenizer
counts would not change any chunk boundary in practice.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from app.rag.documents import PolicyDocument

CHUNKER_VERSION = "section-v1"
MAX_TOKENS = 550
OVERLAP_TOKENS = 60


def estimate_tokens(text: str) -> int:
    return max(1, math.ceil(len(text) / 4))


def slugify(heading: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", heading.lower()).strip("-")
    return s or "section"


@dataclass(frozen=True)
class Chunk:
    id: str  # {doc}@{version}#{anchor}-{index}: stable across re-ingestion of the same version
    evidence_id: str  # {doc}#{anchor} (or {doc}#{anchor}-{n} for later split parts)
    document_id: str
    version: str
    title: str
    section_path: tuple[str, ...]
    anchor: str
    index: int
    content: str
    token_estimate: int

    @property
    def search_text(self) -> str:
        return f"{self.title}\n{' > '.join(self.section_path)}\n{self.content}"


def _sections(body: str) -> list[tuple[list[str], str]]:
    """Split a Markdown body into (heading path, text) pairs."""
    path: list[str] = []
    out: list[tuple[list[str], list[str]]] = []
    current: list[str] = []
    current_path: list[str] = []

    def flush() -> None:
        text = "\n".join(current).strip()
        if text:
            out.append((list(current_path), text))

    for line in body.splitlines():
        m = re.match(r"^(#{1,3})\s+(.*)$", line)
        if m:
            flush()
            current = []
            level = len(m.group(1))
            path = path[: level - 1] + [m.group(2).strip()]
            current_path = path
            continue
        current.append(line)
    flush()
    return [(p, t) for p, t in out]


def _split_long(text: str) -> list[str]:
    if estimate_tokens(text) <= MAX_TOKENS:
        return [text]
    paras = [p for p in re.split(r"\n\s*\n|\n(?=[-*|] )", text) if p.strip()]
    # Paragraphs bigger than one chunk (minus room for overlap) are split on word boundaries.
    limit_chars = (MAX_TOKENS - OVERLAP_TOKENS) * 4
    pieces: list[str] = []
    for p in paras:
        while len(p) > limit_chars:
            cut = p.rfind(" ", 0, limit_chars)
            cut = cut if cut > 0 else limit_chars
            pieces.append(p[:cut].strip())
            p = p[cut:].strip()
        if p:
            pieces.append(p)

    parts: list[str] = []
    buf: list[str] = []
    for p in pieces:
        if buf and estimate_tokens("\n\n".join([*buf, p])) > MAX_TOKENS:
            parts.append("\n\n".join(buf))
            buf = [_tail(parts[-1], OVERLAP_TOKENS * 4)]
        buf.append(p)
    if buf:
        parts.append("\n\n".join(buf))
    return parts


def _tail(text: str, max_chars: int) -> str:
    """Last ~max_chars of text, starting at a word boundary (the overlap carried forward)."""
    if len(text) <= max_chars:
        return text
    start = text.find(" ", len(text) - max_chars)
    return text[start + 1 :] if start >= 0 else text[-max_chars:]


def chunk_document(doc: PolicyDocument) -> list[Chunk]:
    meta = doc.meta
    chunks: list[Chunk] = []
    used: dict[str, int] = {}
    for path, text in _sections(doc.body):
        # The H1 title is the document name; sections are identified by the deeper headings.
        section_path = tuple(path[1:]) if len(path) > 1 else ("Overview",)
        anchor = slugify(section_path[-1])
        if anchor in used:  # duplicate heading names inside one document
            used[anchor] += 1
            anchor = f"{anchor}-{used[anchor]}"
        else:
            used[anchor] = 1
        for i, part in enumerate(_split_long(text)):
            chunks.append(
                Chunk(
                    id=f"{meta.id}@{meta.version}#{anchor}-{i}",
                    evidence_id=f"{meta.id}#{anchor}" + (f"-{i + 1}" if i else ""),
                    document_id=meta.id,
                    version=meta.version,
                    title=meta.title,
                    section_path=section_path,
                    anchor=anchor,
                    index=i,
                    content=part,
                    token_estimate=estimate_tokens(part),
                )
            )
    return chunks
