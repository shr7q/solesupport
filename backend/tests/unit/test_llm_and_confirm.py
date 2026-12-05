import pytest

from app.agent.confirm import classify_reply
from app.llm.anthropic_model import to_anthropic_messages, to_anthropic_tools
from app.llm.circuit_breaker import CircuitBreaker
from app.llm.client import LLMClient
from app.llm.openai_model import to_openai_messages, to_openai_tools
from app.llm.scripted import ScriptedChatModel, reply
from app.llm.types import ChatMessage, LLMError, LLMUnavailableError, ToolCall, ToolResult, ToolSpec


async def no_sleep(_):
    return None


def client(primary, fallback=None, **kw):
    return LLMClient(primary, fallback, sleep=no_sleep, **kw)


MSGS = [ChatMessage("user", "hi")]


async def test_retries_transient_error_then_succeeds():
    p = ScriptedChatModel([LLMError("timeout", "t"), reply("hello")], provider="anthropic")
    events = []

    async def obs(kind, payload):
        events.append((kind, payload))

    r = await client(p).complete(system="s", messages=MSGS, tools=[], observer=obs)
    assert r.text == "hello" and r.provider == "anthropic"
    assert [a["outcome"] for a in r.attempts] == ["error", "ok"]
    assert events[0][0] == "retry.scheduled" and events[0][1]["reason"] == "timeout"


async def test_rate_limit_exhausts_retries_then_falls_back():
    p = ScriptedChatModel([LLMError("rate_limit", "r")] * 2, provider="anthropic")
    f = ScriptedChatModel([reply("from fallback")], provider="openai")
    events = []

    async def obs(kind, payload):
        events.append(kind)

    r = await client(p, f).complete(system="s", messages=MSGS, tools=[], observer=obs)
    assert r.provider == "openai" and r.text == "from fallback"
    assert [a["provider"] for a in r.attempts] == ["anthropic", "anthropic", "openai"]
    assert events == ["retry.scheduled", "fallback"]


@pytest.mark.parametrize("kind", ["auth", "bad_request", "refusal"])
async def test_non_retryable_errors_go_straight_to_fallback(kind):
    p = ScriptedChatModel([LLMError(kind, "x")], provider="anthropic")
    f = ScriptedChatModel([reply("ok")], provider="openai")
    r = await client(p, f).complete(system="s", messages=MSGS, tools=[])
    assert len(p.requests) == 1 and r.provider == "openai"


async def test_all_providers_failing_raises_with_attempts():
    p = ScriptedChatModel([LLMError("server", "x")] * 2, provider="anthropic")
    f = ScriptedChatModel([LLMError("timeout", "x")] * 2, provider="openai")
    with pytest.raises(LLMUnavailableError) as ei:
        await client(p, f).complete(system="s", messages=MSGS, tools=[])
    assert len(ei.value.attempts) == 4


async def test_circuit_breaker_skips_primary_until_cooldown():
    p = ScriptedChatModel(
        [LLMError("server", "x")] * 2 + [reply("primary back")], provider="anthropic"
    )
    f = ScriptedChatModel([reply("f1"), reply("f2")], provider="openai")
    c = client(p, f, max_attempts=1, breaker_threshold=2, breaker_cooldown_s=60)
    assert (await c.complete(system="s", messages=MSGS, tools=[])).provider == "openai"
    assert (await c.complete(system="s", messages=MSGS, tools=[])).provider == "openai"
    assert c.breaker("anthropic:scripted").state == "open"
    # third call: primary not even attempted
    f.steps.append(reply("f3"))
    r = await c.complete(system="s", messages=MSGS, tools=[])
    assert r.attempts[0]["outcome"] == "skipped" and len(p.requests) == 2


def test_breaker_half_open_trial():
    now = [0.0]
    b = CircuitBreaker(threshold=1, cooldown_s=10, clock=lambda: now[0])
    b.record_failure()
    assert b.state == "open" and not b.allow()
    now[0] = 11
    assert b.state == "half_open" and b.allow() and not b.allow()  # one trial only
    b.record_failure()
    assert b.state == "open"
    now[0] = 22
    assert b.allow()
    b.record_success()
    assert b.state == "closed" and b.allow()


async def test_verifier_uses_fast_model():
    main = ScriptedChatModel([], provider="anthropic", model="big")
    fast = ScriptedChatModel([reply("{}")], provider="anthropic", model="small")
    r = await client(main, primary_fast=fast).complete(
        system="s", messages=MSGS, tools=[], purpose="verifier"
    )
    assert r.model == "small" and not main.requests


def test_unconfigured_client():
    assert not LLMClient(None, None).configured


# --- adapters -------------------------------------------------------------------------------

TOOL = ToolSpec(
    "t", "d", {"type": "object", "properties": {}, "required": [], "additionalProperties": False}
)
CONVO = [
    ChatMessage("user", "hi"),
    ChatMessage("assistant", "checking", [ToolCall("c1", "t", {"a": 1})]),
    ChatMessage(
        "user", tool_results=[ToolResult("c1", '{"ok":true}'), ToolResult("c2", "x", True)]
    ),
    ChatMessage("assistant", "done"),
]


def test_anthropic_conversion():
    out = to_anthropic_messages(CONVO)
    assert out[1]["content"][1] == {"type": "tool_use", "id": "c1", "name": "t", "input": {"a": 1}}
    results = out[2]["content"]
    assert results[0]["type"] == "tool_result" and results[0]["tool_use_id"] == "c1"
    assert results[1]["is_error"] is True
    assert to_anthropic_tools([TOOL])[0]["strict"] is True
    raw = [{"type": "thinking", "thinking": "", "signature": "sig"}, {"type": "text", "text": "x"}]
    replayed = to_anthropic_messages(
        [ChatMessage("assistant", "x", provider_raw={"anthropic": raw})]
    )
    assert replayed[0]["content"] is raw  # thinking blocks passed back unchanged


def test_openai_conversion():
    out = to_openai_messages("sys", CONVO)
    assert out[0] == {"role": "system", "content": "sys"}
    assert out[2]["tool_calls"][0]["function"] == {"name": "t", "arguments": '{"a": 1}'}
    assert [m["role"] for m in out[3:5]] == ["tool", "tool"]
    assert to_openai_tools([TOOL])[0]["function"]["strict"] is True


# --- confirmation classifier ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("yes", "confirm"),
        ("Yes please!", "confirm"),
        ("ok go ahead", "confirm"),
        ("Confirm.", "confirm"),
        ("yep, start the return", "confirm"),
        ("no", "decline"),
        ("cancel it", "decline"),
        ("never mind", "decline"),
        ("Actually no, I'll keep them.", "decline"),  # real-run finding
        ("oh, no thanks", "decline"),
        ("I changed my mind", "decline"),
        ("actually yes", "other"),
        ("I'll keep them? what about an exchange", "other"),
        ("yes but exchange it for an 11 instead", "other"),
        ("yes?", "other"),
        ("I don't want a refund anymore", "other"),
        ("yes, actually wait", "other"),
        ("what is the return window", "other"),
        ("", "other"),
        ("yes " + "really " * 12, "other"),
    ],
)
def test_classify_reply(text, expected):
    assert classify_reply(text) == expected


# --- prompt caching and cache-aware pricing -----------------------------------------------


def test_anthropic_params_cache_fixed_prefix_and_conversation():
    from app.llm.anthropic_model import AnthropicChatModel
    from app.llm.types import SYSTEM_CACHE_BOUNDARY, ChatMessage, ToolSpec

    m = AnthropicChatModel("test-key", "claude-opus-5-5", timeout_s=5)
    tool = ToolSpec(
        "t",
        "d",
        {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    )
    system = "FIXED RULES" + SYSTEM_CACHE_BOUNDARY + "Today: 2026-12-02"
    p = m._params(system, [ChatMessage(role="user", text="hi")], [tool])
    assert p["system"] == [
        {"type": "text", "text": "FIXED RULES", "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": "Today: 2026-12-02"},
    ]
    assert p["cache_control"] == {"type": "ephemeral"}  # automatic breakpoint for the tool loop
    # A verifier-style call (no tools) keeps only the fixed-prefix breakpoint.
    p = m._params("JUDGE RULES", [ChatMessage(role="user", text="x")], [])
    assert "cache_control" not in p
    assert p["system"] == [
        {"type": "text", "text": "JUDGE RULES", "cache_control": {"type": "ephemeral"}}
    ]


def test_system_prompt_keeps_session_details_after_cache_boundary():
    from app.llm.openai_model import to_openai_messages
    from app.llm.types import SYSTEM_CACHE_BOUNDARY, split_system

    system = "RULES" + SYSTEM_CACHE_BOUNDARY + "Today: x"
    assert split_system(system) == ("RULES", "Today: x")
    assert to_openai_messages(system, [])[0]["content"] == "RULES\nToday: x"


def test_cost_includes_cache_reads_and_writes():
    from app.telemetry.pricing import load_prices

    prices = load_prices()
    # Opus 5.5: 1,000 uncached in, 200 out, 10,000 cache reads, 2,000 cache writes.
    expected = (1000 * 4 + 200 * 20 + 10000 * 0.20 + 2000 * 5.00) / 1e6
    assert prices.cost_usd("claude-opus-5-5", 1000, 200, 10000, 2000) == pytest.approx(expected)
    assert prices.cost_usd("claude-opus-5-5", 1000, 200) == pytest.approx((4000 + 4000) / 1e6)


def test_cached_tokens_without_a_cache_price_make_cost_unknown(tmp_path):
    from app.telemetry.pricing import load_prices

    f = tmp_path / "p.yaml"
    f.write_text(
        "pricing_version: x\ncurrency: USD\nmodels:\n  m: {input_per_mtok: 1, output_per_mtok: 1}\n"
    )
    prices = load_prices(f)
    assert prices.cost_usd("m", 10, 10) is not None
    assert prices.cost_usd("m", 10, 10, cache_read_tokens=5) is None


async def test_same_provider_backup_model_is_tried_when_primary_breaker_is_open():
    p = ScriptedChatModel([LLMError("server", "x")] * 2, provider="anthropic", model="big")
    f = ScriptedChatModel([reply("a"), reply("b")], provider="anthropic", model="small")
    c = client(p, f, max_attempts=1, breaker_threshold=1, breaker_cooldown_s=60)
    assert (await c.complete(system="s", messages=MSGS, tools=[])).text == "a"
    assert c.breaker("anthropic:big").state == "open"
    r = await c.complete(system="s", messages=MSGS, tools=[])
    assert r.text == "b" and r.attempts[0]["outcome"] == "skipped"


def test_tool_schemas_avoid_constructs_strict_mode_rejects():
    """Found on the first real Claude call: strict tools reject integer minimum/maximum and an
    `enum` next to a type list (use anyOf). Scripted tests never send schemas to the API."""
    from app.agent.tools import TOOL_SPECS

    def walk(node, path):
        if isinstance(node, dict):
            assert not (
                {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"} & set(node)
            ), path
            if "enum" in node:
                assert isinstance(node.get("type"), str), f"{path}: enum needs a single type"
            for k, v in node.items():
                walk(v, f"{path}.{k}")
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{path}[{i}]")

    for t in TOOL_SPECS:
        assert t.input_schema["additionalProperties"] is False
        assert set(t.input_schema["required"]) == set(t.input_schema["properties"])
        walk(t.input_schema, t.name)


def test_sliding_window_limiter():
    from app.core.limits import SlidingWindowLimiter

    now = [0.0]
    lim = SlidingWindowLimiter(2, 60, clock=lambda: now[0])
    assert lim.hit("a") is None and lim.hit("a") is None
    assert lim.hit("a") == pytest.approx(60)
    assert lim.hit("b") is None  # keys are independent
    now[0] = 30
    assert lim.hit("a") == pytest.approx(30)
    now[0] = 60.1
    assert lim.hit("a") is None  # oldest hit expired
    assert SlidingWindowLimiter(0, 60).hit("x") is None  # 0 disables


def test_prompts_and_tools_never_contain_real_demo_ids():
    """Real-run finding (Opus): an unverified customer was told "for example SS-10482", a real
    customer's order number copied from a tool description. Examples must not be real ids."""
    import json as _json
    import re as _re

    from app.agent.prompts import BASE, VOICE
    from app.agent.tools import TOOL_SPECS
    from app.config import get_settings
    from app.seed.fixtures import load_fixture_file

    fx = load_fixture_file(get_settings().seed_path)
    real = {o.order_number for c in fx.customers for o in c.orders} | {
        i.id for c in fx.customers for o in c.orders for i in o.items
    }
    text = BASE + VOICE + _json.dumps([(t.description, t.input_schema) for t in TOOL_SPECS])
    found = set(_re.findall(r"SS-\d{5}|ITM-\d{3}", text)) & real
    assert not found, found


async def test_simulated_primary_outage_uses_real_fallback_path_without_tripping_breaker():
    """Demo failure injection: the primary is never contacted, the backup answers, and the
    shared breaker stays closed so other visitors keep the primary model."""
    p = ScriptedChatModel([reply("primary")], provider="anthropic")
    f = ScriptedChatModel([reply("from backup")], provider="anthropic")
    c = client(p, f, breaker_threshold=1)
    events = []

    async def obs(kind, payload):
        events.append((kind, payload.get("reason")))

    r = await c.complete(
        system="s", messages=MSGS, tools=[], observer=obs, simulate_primary_failure=True
    )
    assert r.text == "from backup" and p.requests == []
    assert [(a["outcome"], a["error"]) for a in r.attempts] == [
        ("error", "simulated_outage"),
        ("error", "simulated_outage"),
        ("ok", None),
    ]
    assert events == [("retry.scheduled", "simulated_outage"), ("fallback", "simulated_outage")]
    assert c.breaker("anthropic:scripted").state == "closed"
    assert (await c.complete(system="s", messages=MSGS, tools=[])).text == "primary"
