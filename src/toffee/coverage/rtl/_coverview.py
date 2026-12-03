"""Package one Verilator DAT for the standalone Coverview HTML viewer."""
from __future__ import annotations

from base64 import b64encode
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from html import escape
from io import BytesIO, TextIOWrapper
import json
from pathlib import Path, PurePosixPath
from posixpath import normpath
import re
from typing import Any
from urllib.parse import quote
from zipfile import ZIP_DEFLATED, ZipFile

from ._verilator import _DAT_KINDS, _SOURCE_LINE_KINDS, _line_spans, point_counts, point_fields, point_type


_SOURCE_HEADER = '### FILE: '
_EMPTY_DATA = '<script>let originalFiles = {};</script>'
_VENDOR = Path(__file__).resolve().parents[2] / '_vendor' / 'coverview'
_UPSTREAM = 'e02e77f9d8db5b69df3b02c9e154217bb03ff339'

SourceMaps = Sequence[tuple[PurePosixPath, Path]]


@dataclass(frozen=True)
class CoverviewReport:
    archive: bytes
    source_files: int
    missing_sources: tuple[str, ...]
    unlocated_points: int
    first_miss: str | None


def viewer_template(*, back_href: str = '../index.html') -> str:
    template = (_VENDOR / 'index.html').read_text(encoding='utf-8')
    license_text = escape((_VENDOR / 'LICENSE').read_text(encoding='utf-8'))
    notices = escape((_VENDOR / 'THIRD-PARTY-NOTICES.txt').read_text(encoding='utf-8'))
    footer = (
        '<aside aria-label="About this report" style="margin:1rem;font:14px/1.5 system-ui,sans-serif">'
        f'<a href="{escape(back_href, quote=True)}">← Back to Toffee RTL coverage</a><p>'
        f'<a href="https://github.com/antmicro/coverview/tree/{_UPSTREAM}">Coverview by Antmicro</a> '
        '(Apache-2.0). Toffee modified this HTML to embed this run’s data and add this notice.</p>'
        '<details><summary>Coverview license and third-party notices</summary>'
        f'<pre style="white-space:pre-wrap">{license_text}\n{notices}</pre></details></aside>'
    )
    return template.replace('</body>', footer + '\n</body>')


def render_report(template: str, report: CoverviewReport) -> str:
    data = b64encode(report.archive).decode('ascii')
    return template.replace(_EMPTY_DATA,
                            f'<script>let originalFiles = {{}}; let embeddedZipArchive = "{data}";</script>')


def source_directories(root: str | Path | None, maps: Sequence[tuple[str, str | Path]]) -> tuple[
    Path | None, list[tuple[PurePosixPath, Path]]
]:
    def directory(path: str | Path) -> Path:
        resolved = Path(path).resolve()
        if not resolved.is_dir():
            raise ValueError(f'Coverview source directory does not exist: {path}')
        return resolved

    prefixes = {}
    for prefix, path in maps:
        original = PurePosixPath(prefix)
        if not original.is_absolute() or '..' in original.parts or original in prefixes:
            raise ValueError(f'Coverview source map needs a unique, absolute source prefix: {prefix!r}')
        prefixes[original] = directory(path)
    return (directory(root) if root is not None else None,
            sorted(prefixes.items(), key=lambda pair: len(pair[0].parts), reverse=True))


def _resolve_source(name: str, root: Path | None, maps: SourceMaps) -> tuple[str, Path | None]:
    recorded = PurePosixPath(name)
    relative = None
    for prefix, directory in maps:
        if recorded.is_relative_to(prefix):
            root, relative = directory, recorded.relative_to(prefix)
            break
    fallback = normpath(name).lstrip('/')
    # Keep relative parents from being reinterpreted by Coverview's path normalizer.
    fallback = '/'.join('%2E%2E' if part == '..' else part for part in fallback.split('/'))
    if root is None:
        return fallback, None
    candidate = root / (relative if relative is not None else recorded)
    try:
        resolved = candidate.resolve()
    except (OSError, RuntimeError):
        return fallback, None
    if not resolved.is_relative_to(root):
        return fallback, None
    return resolved.relative_to(root).as_posix(), resolved


def _source_text(path: Path | None, last_line: int, site: Path) -> str | None:
    if path is None:
        return None
    if path.is_relative_to(site):
        raise ValueError(f'Coverview source must be outside the generated site directory: {path}')
    try:
        if not path.is_file():
            return None
        text = path.read_text(encoding='utf-8')
    except (OSError, UnicodeError):
        return None
    # An outdated/short source file would hide coverage rows. The upstream
    # sources.txt reader also treats the delimiter anywhere as a file boundary.
    if _SOURCE_HEADER in text or text.count('\n') + int(bool(text and not text.endswith('\n'))) < last_line:
        return None
    return text


def from_dat(path: Path, *, name: str, root: Path | None, maps: SourceMaps, site: Path) -> CoverviewReport | None:
    lines: dict[str, dict[int, int]] = defaultdict(dict)
    points: dict[str, dict[str, list[tuple[int, str, int]]]] = defaultdict(lambda: defaultdict(list))
    last_lines: dict[str, int] = defaultdict(int)
    unlocated = 0
    for key, hits in point_counts(path).items():
        fields = point_fields(key)
        kind = point_type(fields)
        if kind not in _DAT_KINDS:
            continue
        filename = fields.get(b'f', b'').decode('utf-8', errors='replace')
        line = int(fields.get(b'l') or 0)
        if not filename or line <= 0:
            unlocated += 1
            continue
        if kind in _SOURCE_LINE_KINDS:
            for start, end in _line_spans(fields):
                for number in range(start, end + 1):
                    lines[filename][number] = max(lines[filename].get(number, 0), hits)
                last_lines[filename] = max(last_lines[filename], end)
        if kind != 'line':
            label = fields.get(b'o') or kind.encode('ascii')
            if hierarchy := fields.get(b'h'):
                label += b' (' + hierarchy + b')'
            # Coverview's BRDA reader splits on commas with no escaping syntax.
            clean = re.sub(r'[\x00-\x1f\x7f]', ' ', label.decode('utf-8', errors='replace')).replace(',', '，')
            points[kind][filename].append((line, clean, hits))
            last_lines[filename] = max(last_lines[filename], line)
    if not last_lines:
        return None
    return _bundle(name, 'Verilator', lines, points, last_lines, unlocated, root=root, maps=maps, site=site)


def from_lcov(files: Mapping[str, Mapping[str, Any]], *, name: str, root: Path | None,
              maps: SourceMaps, site: Path) -> CoverviewReport | None:
    # An ordinary tracefile may contain BRDA records with mixed meanings.
    # Only its DA records have the source-line semantics used by this viewer.
    lines = {filename: record['lines'] for filename, record in files.items() if record['lines']}
    if not lines:
        return None
    last_lines = {filename: max(counts) for filename, counts in lines.items()}
    return _bundle(name, 'LCOV', lines, {}, last_lines, 0, root=root, maps=maps, site=site)


def _bundle(name: str, dataset: str, lines: dict[str, dict[int, int]],
            points: dict[str, dict[str, list[tuple[int, str, int]]]], last_lines: dict[str, int],
            unlocated: int, *, root: Path | None, maps: SourceMaps, site: Path) -> CoverviewReport:
    names = {}
    files = {}
    used = set()
    for filename in sorted(last_lines):
        display, location = _resolve_source(filename, root, maps)
        display = re.sub(r'[\x00-\x1f\x7f]', '_', display).strip().replace(_SOURCE_HEADER, 'FILE_')
        if display in ('', '.'):
            display = 'source'
        unique, number = display, 1
        while unique in used:
            number += 1
            unique = f'{number}/{display}'
        used.add(unique)
        names[filename], files[filename] = unique, location

    archive = BytesIO()
    missing = []
    first_miss = None
    first_source_miss = None
    with ZipFile(archive, 'w', ZIP_DEFLATED) as bundle:
        with TextIOWrapper(bundle.open('sources.txt', 'w'), encoding='utf-8', newline='\n') as sources:
            # A nonempty source manifest lets Coverview show coverage rows even
            # for files whose source text was not available for this export.
            sources.write('Source files available for this report:\n')
            for filename, display in names.items():
                text = _source_text(files[filename], last_lines[filename], site)
                if text is None:
                    missing.append(display)
                else:
                    sources.write(f'{_SOURCE_HEADER}{display}\n{text}')
                    if not text.endswith('\n'):
                        sources.write('\n')
                miss = min((n for n, hits in lines.get(filename, {}).items() if hits == 0), default=None)
                if miss is not None:
                    href = f'#/{quote(display, safe="")}?L={miss}'
                    first_miss = first_miss or href
                    if text is not None:
                        first_source_miss = first_source_miss or href

        datasets = {}
        for kind in _DAT_KINDS:
            records = lines if kind == 'line' else points.get(kind)
            if not records:
                continue
            info_filename = f'{kind}.info'
            datasets[kind] = [info_filename]
            with TextIOWrapper(bundle.open(info_filename, 'w'), encoding='utf-8', newline='\n') as info:
                info.write(f'TN:{dataset}\n')
                for filename in sorted(records):
                    info.write(f'SF:{names[filename]}\n')
                    if kind == 'line':
                        for number, hits in sorted(lines[filename].items()):
                            info.write(f'DA:{number},{hits}\n')
                    else:
                        # Each raw point gets a distinct key, even when labels
                        # on the same line repeat or describe different instances.
                        for index, (number, label, hits) in enumerate(points[kind][filename]):
                            info.write(f'BRDA:{number},{index},{label},{hits}\n')
                    info.write('end_of_record\n')
        bundle.writestr('config.json', json.dumps({'title': name, 'datasets': {dataset: datasets}}))
    return CoverviewReport(archive.getvalue(), len(names), tuple(missing), unlocated, first_source_miss or first_miss)
