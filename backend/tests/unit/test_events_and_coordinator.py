import asyncio

from app.core.events import EventSequencer
from app.core.turn_coordinator import STUB_REPLY, CancellationToken, run_turn


def test_sequencer_is_monotonic_and_envelope_complete():
    seq = EventSequencer("s1")
    a = seq.make("voice.state", {"state": "listening"})
    b = seq.make("transcript.partial", {"text": "hi"}, generation_id="g1")
    assert (a.seq, b.seq) == (1, 2)
    data = b.model_dump(mode="json")
    assert set(data) >= {"type", "session_id", "turn_id", "generation_id", "seq", "timestamp"}
    assert data["timestamp"].endswith("Z") or data["timestamp"].endswith("+00:00")


async def test_stub_turn_streams_multiple_sentences():
    chunks = [c async for c in run_turn("s", "hi", modality="voice", chunk_delay_s=0)]
    assert len(chunks) > 10
    assert "".join(chunks).strip() == STUB_REPLY
    assert STUB_REPLY.count(".") >= 4


async def test_stub_turn_stops_on_cancel():
    token = CancellationToken()
    out: list[str] = []
    async for c in run_turn("s", "hi", modality="voice", cancel=token, chunk_delay_s=0):
        out.append(c)
        if len(out) == 3:
            token.cancel("barge_in")
    assert len(out) == 3
    assert token.reason == "barge_in"
    await asyncio.sleep(0)
