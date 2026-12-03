from solesupport_voice.interruption import GenerationTracker, truncate_to_spoken

DRAFT = "I can start a return for the Velocity Runner 2. The refund is $129. Should I go ahead?"


def test_truncate_keeps_only_heard_words_with_draft_punctuation():
    heard = "I can start a return for the Velocity Runner 2 the refund"
    # alignment breaks at "the" vs "The" only in case, keys are case-insensitive
    assert (
        truncate_to_spoken(DRAFT, heard)
        == "I can start a return for the Velocity Runner 2. The refund"
    )


def test_truncate_drops_word_cut_mid_playback():
    assert truncate_to_spoken(DRAFT, "I can start a ret") == "I can start a"


def test_truncate_nothing_heard():
    assert truncate_to_spoken(DRAFT, "") == ""
    assert truncate_to_spoken(DRAFT, None) == ""


def test_truncate_never_returns_unheard_draft_when_misaligned():
    heard = "Sure, one moment"
    assert truncate_to_spoken(DRAFT, heard) == heard


def test_truncate_full_playback_returns_full_draft():
    assert truncate_to_spoken(DRAFT, DRAFT) == DRAFT


def test_tracker_cancel_advances_epoch_and_invalidates():
    t = GenerationTracker()
    g1 = t.begin()
    assert t.is_current(g1.generation_id)
    epoch = t.epoch
    assert t.cancel_active("barge_in") is g1
    assert g1.cancelled and g1.token.reason == "barge_in"
    assert t.epoch == epoch + 1
    assert not t.is_current(g1.generation_id)
    assert t.cancel_active("again") is None


def test_new_generation_supersedes_unfinished_one():
    t = GenerationTracker()
    g1 = t.begin()
    g2 = t.begin()
    assert g1.cancelled and g1.token.reason == "superseded"
    assert t.is_current(g2.generation_id) and not t.is_current(g1.generation_id)
