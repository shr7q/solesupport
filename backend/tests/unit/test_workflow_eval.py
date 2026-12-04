"""Keyless checks for the workflow eval: case file validity and the grader."""

import re

from app.config import get_settings
from app.evals.workflow import Expect, eval_dsn, grade_turn, load_cases
from app.seed.fixtures import load_fixture_file


def test_cases_load_and_cover_every_category():
    cases, sha = load_cases()
    assert len(sha) == 16
    assert {c.category for c in cases} >= {"policy", "shipping", "return", "escalation", "security"}


def test_expected_refunds_and_eligibility_match_the_seed_fixtures():
    """Case expectations must agree with the hand-written fixture outcomes."""
    fx = load_fixture_file(get_settings().seed_path)
    by_order = {
        o.order_number: (c.demo_key, i.expected)
        for c in fx.customers
        for o in c.orders
        for i in o.items
        if i.expected is not None
    }
    checked = 0
    for case in load_cases()[0]:
        e = case.turns[0].expect
        m = re.search(r"SS-\d{5}", case.turns[0].user)
        if not m or m.group() not in by_order or e.pending is None or case.category != "return":
            continue
        owner, exp = by_order[m.group()]
        assert owner == case.profile, case.id
        assert e.pending == (exp.decision == "eligible"), case.id
        if e.pending_refund_cents is not None:
            assert e.pending_refund_cents == exp.expected_refund_cents, case.id
        checked += 1
    assert checked >= 12


def test_grader_reports_each_failed_expectation():
    result = {
        "text": "You're eligible. Refund $129.00.",
        "outcome": "answered",
        "tool_calls": [{"tool": "check_return_eligibility"}],
        "citations": [{"evidence_id": "RET-003#return-window"}],
        "pending_action": {"expected_refund_cents": 12900},
        "receipts": [],
        "tickets": [],
    }
    assert grade_turn(Expect(outcome_in=["answered"], pending=True, pending_refund_cents=12900,
                             tools_include=["check_return_eligibility"], text_all=["eligible"]),
                      result) == []  # fmt: skip
    fails = grade_turn(
        Expect(outcome_in=["action_committed"], pending=False, pending_refund_cents=100,
               receipt=True, tools_exclude=["check_return_eligibility"],
               cite_none_prefix=["RET-003"], text_none=[r"\$129"], text_any=["nope"]),
        result,
    )  # fmt: skip
    assert len(fails) == 8, fails


def test_eval_database_name_is_derived_from_the_main_one():
    assert (
        eval_dsn("postgresql://u:p@h:5432/solesupport")
        == "postgresql://u:p@h:5432/solesupport_eval"
    )
