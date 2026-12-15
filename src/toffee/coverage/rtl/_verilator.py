"""Read Verilator DAT records for offline reports and native aggregation."""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterator
from pathlib import Path
import re
from typing import Any

from ._model import dataset, metric


DAT_RECORD = re.compile(rb"C '(.*)' ([0-9]+)\n?\Z")
_DAT_KINDS = {"line": "block", "branch": "branch", "expr": "expression",
              "toggle": "toggle", "fsm_state": "fsm_state", "fsm_arc": "fsm_transition"}
# Verilator records executable code spans on both control-flow and block points.
_SOURCE_LINE_KINDS = {"line", "branch"}


def point_counts(path: Path) -> dict[bytes, int]:
    counts = {}
    with path.open("rb") as stream:
        if stream.readline().rstrip(b"\r\n") != b"# SystemC::Coverage-3":
            raise ValueError(f"invalid native coverage header: {path}")
        for line in stream:
            line = line.rstrip(b"\r\n")
            if not line or line.startswith(b"#"):
                continue
            match = DAT_RECORD.fullmatch(line)
            if match is None or int(match[2]) > 2**63 - 1:
                raise ValueError(f"invalid native coverage record: {path}")
            if match[1] in counts:
                raise ValueError(f"duplicate native coverage points: {path}")
            counts[match[1]] = int(match[2])
    return counts


def point_fields(key: bytes) -> dict[bytes, bytes]:
    return dict(part.split(b"\x02", 1) for part in key.split(b"\x01") if b"\x02" in part)


def point_type(fields: dict[bytes, bytes]) -> str:
    raw = fields.get(b"t") or fields.get(b"page", b"").split(b"/", 1)[0].removeprefix(b"v_")
    return raw.decode("ascii", errors="replace")


def _line_spans(fields: dict[bytes, bytes]) -> Iterator[tuple[int, int]]:
    anchor = int(fields[b"l"])
    if anchor <= 0:
        raise ValueError("invalid Verilator source line")
    yield anchor, anchor
    for span in fields.get(b"S", b"").split(b","):
        if not span:
            continue
        match = re.fullmatch(rb"([0-9]+)(?:-([0-9]+))?", span)
        if match is None:
            raise ValueError(f"invalid Verilator line span: {span!r}")
        start, end = int(match[1]), int(match[2] or match[1])
        if not 0 < start <= end:
            raise ValueError(f"invalid Verilator line span: {span!r}")
        yield start, end


def _count_lines(events: Counter[int]) -> int:
    """Length of the union of inclusive spans, without expanding line ranges."""
    count = active = previous = 0
    for line, change in sorted(events.items()):
        if active:
            count += line - previous
        active += change
        previous = line
    return count


def from_verilator_dat(path: str | Path, *, name: str) -> dict[str, Any]:
    """Count raw point types and project executable code spans onto source lines."""
    totals: Counter[str] = Counter()
    hits: Counter[str] = Counter()
    native: dict[str, list[int]] = {}
    lines: dict[bytes, Counter[int]] = defaultdict(Counter)
    hit_lines: dict[bytes, Counter[int]] = defaultdict(Counter)
    unmapped = False
    for key, count in point_counts(Path(path)).items():
        fields = point_fields(key)
        # --report summary tallies the explicit type, not the page prefix
        # or the number of lines in S. Older DATs have no type at all.
        label = (fields.get(b't') or b'point').decode('utf-8', errors='replace')
        row = native.setdefault(label, [0, 0])
        row[0] += count > 0
        row[1] += 1
        raw_type = point_type(fields)
        kind = _DAT_KINDS.get(raw_type)
        if kind is None:
            continue
        hit = count > 0
        totals[kind] += 1
        hits[kind] += hit
        if raw_type in _SOURCE_LINE_KINDS:
            if not fields.get(b"f") or int(fields.get(b"l") or 0) <= 0:
                unmapped = True
                continue
            for start, end in _line_spans(fields):
                lines[fields[b"f"]][start] += 1
                lines[fields[b"f"]][end + 1] -= 1
                if hit:
                    hit_lines[fields[b"f"]][start] += 1
                    hit_lines[fields[b"f"]][end + 1] -= 1
    metrics = {kind: metric(hits[kind], total, "verilator.dat: point counter > 0")
               for kind, total in totals.items()}
    if lines and not unmapped:
        metrics["line"] = metric(sum(map(_count_lines, hit_lines.values())), sum(map(_count_lines, lines.values())),
                                 "verilator.dat: distinct source lines from line and branch spans; any hit")
    result = dataset(name, "verilator", "verilator-dat",
                     "All points in the supplied DAT, including any recorded FSM reset transitions", metrics)
    result['native_summary'] = {label: {'covered': hit, 'total': total}
                                for label, (hit, total) in sorted(native.items())}
    return result
