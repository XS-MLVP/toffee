"""Non-overlapping transitions use KMP failure links (leftmost non-overlap)."""
from random import Random

import pytest

from toffee import Bin, CoverGroupDef, CoverPointDef


def _counts(seq, values, overlap=True, at_least=1):
    group = CoverGroupDef("g", (CoverPointDef("v", {
        "t": Bin.transition(*values, overlap=overlap, at_least=at_least),
    }),)).instantiate("i")
    for value in seq:
        group.sample({"v": value}, details=False)
    point = group.report()["points"][0]
    return point["counts"]["t"], point["coverage"], group.point_coverage("v")


def _reference_hits(seq, values, overlap):
    span = len(values) - 1
    hits = 0
    if overlap:
        for index in range(span, len(seq)):
            if tuple(seq[index - span:index + 1]) == values:
                hits += 1
    else:
        index = span
        while index < len(seq):
            if tuple(seq[index - span:index + 1]) == values:
                hits += 1
                index += span + 1
            else:
                index += 1
    return hits


def test_partial_match_failing_on_repeated_first_value_restarts():
    # 1, 2, 1 fails on the third sample; the second 1 starts a new sequence.
    assert _counts([1, 2, 1, 2, 3], (1, 2, 3), overlap=False)[:2] == (1, 100.0)


def test_completion_is_not_reused_as_a_new_start():
    assert _counts([1, 1, 1], (1, 1), overlap=False)[:2] == (1, 100.0)


@pytest.mark.parametrize("values,seq", [
    ((1, 2, 1, 2, 3), [1, 2, 1, 2, 1, 2, 3]),
    ((1, 1, 2), [1, 1, 1, 2]),
    ((0, 0, 1), [0, 0, 0, 1]),
    ((1, 1), [1, 1, 1]),
    ((1, 2, 1, 2, 3), [1, 2, 1, 2, 3]),
    ((1, 2, 3), [1, 2, 1, 2, 3]),
    ((1, 2), [9, 2]),
])
def test_kmp_border_cases(values, seq):
    expected = _reference_hits(seq, values, overlap=False)
    assert _counts(seq, values, overlap=False)[:2] == (
        expected, 100.0 if expected else 0.0)


def test_completed_sample_cannot_start_the_next_match():
    # 1, 2, 1 completes at the third sample; that sample is dropped instead of
    # seeding 1, 2, 1 again, so the trailing 2, 1 cannot complete twice.
    assert _counts([1, 2, 1, 2, 1], (1, 2, 1), overlap=False)[0] == 1


def test_transitions_match_greedy_reference():
    random = Random(11)
    for _ in range(300):
        values = tuple(random.randrange(0, 4) for _ in range(random.randrange(2, 5)))
        overlap = bool(random.randrange(0, 2))
        at_least = random.choice([1, 1, 2])
        seq = [random.randrange(0, 4) for _ in range(random.randrange(0, 12))]
        count, coverage, point_coverage = _counts(seq, values, overlap, at_least)
        expected = _reference_hits(seq, values, overlap)
        assert count == expected, (values, overlap, seq)
        expected_coverage = 100.0 if expected >= at_least else 0.0
        assert coverage == expected_coverage
        assert point_coverage == expected_coverage
