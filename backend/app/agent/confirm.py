"""Deterministic, conservative classification of a reply to a pending quote.

Only a short, unambiguous yes confirms; anything containing a negation, a question or a change
of mind does not. The model is never asked to decide whether the customer confirmed.
"""

from __future__ import annotations

import re
from typing import Literal

Reply = Literal["confirm", "decline", "other"]

_AFFIRM = re.compile(
    r"^(yes|yeah|yep|yup|sure|ok|okay|confirm(ed)?|please do|go ahead|do it|correct|"
    r"that'?s right|sounds good|start (the|my) return|yes please)\b"
)
_DECLINE = re.compile(r"^(no|nope|nah|cancel|don'?t|do not|never ?mind|stop|forget it)\b")
# Declining is low-risk (the quote is only withdrawn and can be re-quoted), so a few clear
# change-of-mind phrasings also decline. Confirming stays strict.
_FILLER = re.compile(r"^(actually|oh|um+|hmm+|well|sorry|ok|okay)[, ]+")
_KEEP = re.compile(
    r"\b(i'?ll keep (them|it|the shoes)|keep (them|it) after all|changed my mind|"
    r"don'?t want to return|do not want to return|no longer want to return)\b"
)
_BLOCKERS = re.compile(
    r"\b(no|not|don'?t|cancel|wait|instead|but|actually|exchange|change|different|other|"
    r"another|stop|hold on)\b|\?"
)


def classify_reply(text: str) -> Reply:
    t = re.sub(r"\s+", " ", text.strip().lower())
    t = re.sub(r"[.!]+$", "", t)
    if not t:
        return "other"
    lead = _FILLER.sub("", t)
    if (_DECLINE.match(lead) and len(t.split()) <= 8) or (
        _KEEP.search(t) and len(t.split()) <= 12 and "?" not in t
    ):
        return "decline"
    if _AFFIRM.match(t) and len(t.split()) <= 10 and not _BLOCKERS.search(t):
        return "confirm"
    return "other"
