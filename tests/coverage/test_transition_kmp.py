"""Direct KMP tests for non-overlapping TransitionMatcher instances."""
import pytest

from toffee.coverage import TransitionMatcher
from toffee.ir import _SequenceState


def _diagnostics():
    return {"started": 0, "completed": 0, "failed": 0, "peak_active": 0}


def _run(matcher, seq, diagnostics=None):
    states, hits = (), []
    for value in seq:
        hit, states = matcher.advance(states, value, diagnostics)
        hits.append(hit)
        assert len(states) <= 1
        assert all(state.index > 0 for state in states)
    return hits, states


@pytest.mark.parametrize("values,expected", [
    ((1, 2, 1, 2, 3), (0, 0, 0, 1, 2)),
    ((1, 1, 2), (0, 0, 1)),
    ((0, 0, 1), (0, 0, 1)),
    ((1, 1), (0, 0)),
    ((1, 1, 1), (0, 0, 1)),
    ((1, 2, 3), (0, 0, 0)),
])
def test_failure_table_is_the_shifted_prefix_function(values, expected):
    matcher = TransitionMatcher(values, overlap=False)
    assert matcher.failure_table() == expected
    assert matcher.failure_table() is matcher.failure_table()


@pytest.mark.parametrize("values,seq,expected", [
    ((1, 2, 1, 2, 3), [1, 2, 1, 2, 1, 2, 3], 1),
    ((1, 1, 2), [1, 1, 1, 2], 1),
    ((0, 0, 1), [0, 0, 0, 1], 1),
    ((1, 1), [1, 1, 1], 1),
    ((1, 2, 1, 2, 3), [1, 2, 1, 2, 3], 1),
    ((1, 2, 3), [1, 2, 1, 2, 3], 1),
    ((1, 2), [9, 2], 0),
])
def test_advance_counts_leftmost_non_overlapping_matches(values, seq, expected):
    hits, _ = _run(TransitionMatcher(values, overlap=False), seq)
    assert sum(hits) == expected


def test_pending_state_is_returned_index_only():
    matcher = TransitionMatcher((1, 2, 3), overlap=False)
    _, states = matcher.advance((), 1)
    assert states == (_SequenceState(index=1),)
    _, states = matcher.advance(states, 2)
    assert states == (_SequenceState(index=2),)


def test_nonzero_border_fallback_reuses_sample_without_failure():
    # 1,1,1: the third sample falls back to border state 1 and matches the
    # second value again; the attempt survives as one active state.
    matcher = TransitionMatcher((1, 1, 2), overlap=False)
    diagnostics = _diagnostics()
    hits, states = _run(matcher, [1, 1, 1, 2], diagnostics)
    assert hits == [False, False, False, True]
    assert states == ()
    assert diagnostics == {"started": 1, "completed": 1, "failed": 0, "peak_active": 1}


def test_fallback_to_zero_then_first_value_keeps_the_same_attempt():
    # The third sample fails state 2, falls back to state 0 and matches the
    # first value. Native keeps the same active attempt, so only the initial
    # idle start is counted.
    matcher = TransitionMatcher((1, 2, 3), overlap=False)
    diagnostics = _diagnostics()
    hits, states = _run(matcher, [1, 2, 1, 2, 3], diagnostics)
    assert hits == [False, False, False, False, True]
    assert states == ()
    assert diagnostics == {"started": 1, "completed": 1, "failed": 0, "peak_active": 1}


def test_idle_samples_never_start_or_fail_an_attempt():
    matcher = TransitionMatcher((1, 2), overlap=False)
    diagnostics = _diagnostics()
    hits, states = _run(matcher, [9, 8], diagnostics)
    assert hits == [False, False]
    assert states == ()
    assert diagnostics == {"started": 0, "completed": 0, "failed": 0, "peak_active": 0}


def test_discarded_active_attempt_counts_failed():
    matcher = TransitionMatcher((1, 2, 3), overlap=False)
    diagnostics = _diagnostics()
    hits, states = _run(matcher, [1, 2, 9], diagnostics)
    assert hits == [False, False, False]
    assert states == ()
    assert diagnostics == {"started": 1, "completed": 0, "failed": 1, "peak_active": 1}


def test_completion_resets_without_reusing_the_completed_sample():
    matcher = TransitionMatcher((1, 1), overlap=False)
    diagnostics = _diagnostics()
    hits, states = _run(matcher, [1, 1, 1], diagnostics)
    assert hits == [False, True, False]
    # The third sample is a new attempt; the completed second sample did not
    # seed it.
    assert states == (_SequenceState(index=1),)
    assert diagnostics == {"started": 2, "completed": 1, "failed": 0, "peak_active": 1}


def test_only_the_first_previous_state_is_consumed():
    matcher = TransitionMatcher((1, 2, 3), overlap=False)
    diagnostics = _diagnostics()
    hit, states = matcher.advance(
        (_SequenceState(index=2), _SequenceState(index=1)), 3, diagnostics)
    assert hit is True
    assert states == ()
    assert diagnostics == {"started": 0, "completed": 1, "failed": 0, "peak_active": 0}


def test_overlap_true_keeps_counting_every_window():
    matcher = TransitionMatcher((1, 2), overlap=True)
    diagnostics = _diagnostics()
    hits, _ = _run(matcher, [1, 2, 1, 2], diagnostics)
    assert hits == [False, True, False, True]
    assert diagnostics["completed"] == 2
