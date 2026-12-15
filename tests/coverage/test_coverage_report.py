from __future__ import annotations

import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

import pytest

from toffee import (
    Bin,
    CoverageDatabase,
    CoverGroupDef,
    CoverPointDef,
    CrossDef,
    CoverageMergeError,
    IllegalBinError,
    generate_unified_coverage_report,
    generate_unified_coverage_site,
    parse_lcov,
)
from toffee.coverage_report import main, render_unified_coverage_html
from toffee.coverage._report_navigation import PAGE_SIZE


@pytest.mark.parametrize("text,message", [
    ("SF:/rtl/test.sv\nDA:1\n", "malformed LCOV DA"),
    ("TN:no sources\n", "no source records"),
])
def test_invalid_lcov_reports_errors(tmp_path, text, message):
    path = tmp_path / "invalid.info"
    path.write_text(text)
    with pytest.raises(ValueError, match=message):
        parse_lcov(path)


def test_lcov_handles_empty_and_disjoint_uncovered_ranges(tmp_path):
    path = tmp_path / "ranges.info"
    path.write_text("SF:/rtl/covered.sv\nDA:1,1\nend_of_record\n"
                    "SF:/rtl/gaps.sv\nDA:1,0\nDA:3,0\nDA:4,0\nDA:6,0\nend_of_record\n")
    report = parse_lcov(path)
    assert report["files"][0]["uncovered_lines"] == []
    assert report["files"][1]["uncovered_lines"] == ["1", "3-4", "6"]


@pytest.mark.parametrize("argument", ["missing-equals", "=path", "name="])
def test_report_cli_rejects_malformed_line_input(argument, capsys):
    with pytest.raises(SystemExit) as caught:
        main(["--line-coverage", argument, "--output", "unused.html"])
    assert caught.value.code == 2 and "NAME=PATH" in capsys.readouterr().err


def test_report_cli_requires_output(capsys):
    with pytest.raises(SystemExit) as caught:
        main([])
    assert caught.value.code == 2 and "--output or --site" in capsys.readouterr().err


def test_native_links_are_available_without_summary_inputs(tmp_path):
    html, site = tmp_path / "report.html", tmp_path / "report"
    assert main(["--output", str(html), "--site", str(site),
                 "--native-report", "vcs=../urg/dashboard.html",
                 "--native-report", "uvs=../uvcov/dashboard.html",
                 "--native-viewer", "uvs=/task/demo/cmd/api/xpra/sessions/session/view?a=1&b=2",
                 "--native-viewer", "vcs=https://viewer.example/verdi"]) == 0
    for page, prefix in ((html, ""), (site / "line" / "index.html", "../")):
        content = page.read_text()
        assert f'href="{prefix}../urg/dashboard.html"' in content and "Open URG report" in content
        assert f'href="{prefix}../uvcov/dashboard.html"' in content and "Open uvcov report" in content
        assert "Open UVD in browser" in content and "Open Verdi in browser" in content
        assert 'href="/task/demo/cmd/api/xpra/sessions/session/view?' in content
        assert "a=1&amp;b=2" in content and 'rel="noopener noreferrer"' in content
        assert "may use a different coverage scope" in content
    assert 'href="line/index.html">Browse RTL coverage' in (site / "index.html").read_text()
    assert "Open URG report" not in (site / "index.html").read_text()


@pytest.mark.parametrize("value", ["vcs=javascript:alert(1)", "uvs=//viewer.example",
                                    "uvs=https://user:password@viewer.example", "uvs=/\\example", "other=a.html"])
def test_native_links_reject_unsafe_or_unknown_options(tmp_path, capsys, value):
    html = tmp_path / "report.html"
    with pytest.raises(SystemExit) as caught:
        main(["--output", str(html), "--native-viewer", value])
    assert caught.value.code == 2 and "native coverage" in capsys.readouterr().err
    assert not html.exists()


def test_report_overview_and_bin_gaps_distinguish_exclusions_and_illegal_hits(tmp_path):
    definition = CoverGroupDef("fetch", (CoverPointDef("kind", {
        "hit": Bin.values(1), "partial": Bin.values(2, at_least=2),
        "ignored": Bin.ignore(Bin.values(3)), "suppressed": Bin.values(3),
        "forbidden": Bin.illegal(Bin.values(4)),
    }),))
    group = definition.instantiate("ifu0")
    group.sample({"kind": 1})
    group.sample({"kind": 2})
    with pytest.raises(IllegalBinError):
        group.sample({"kind": 4})
    functional = CoverageDatabase([group]).write_json(tmp_path / "functional.json")
    output = tmp_path / "report.html"
    generate_unified_coverage_report(functional_paths=[functional], output=output)
    overview = output.read_text()
    assert "0 / 1 groups accepted" in overview and "1 bin below threshold" in overview
    assert "<p>1 illegal hit</p>" in overview
    assert 'href="#group-0"' in overview and "Search covergroups" in overview
    site = tmp_path / "report"
    generate_unified_coverage_site(functional_paths=[functional], output_dir=site)
    point_page, = site.glob("functional/groups/*/points/*.html")
    point = point_page.read_text()
    assert "Search bins" in point and "Required hits" in point
    assert re.findall(r'data-status="(?:illegal|partial)"[^>]*><th scope="row"><code>(.*?)</code>', point) == ["forbidden", "partial"]
    assert '<td>illegal</td><td>1</td><td>—</td><td class="bad">illegal hit</td>' in point
    assert "suppressed" in point and "excluded" in point
    group_page, = site.glob("functional/groups/*/index.html")
    assert "Illegal hits</td>" in group_page.read_text()


def test_large_site_tables_keep_only_one_page_of_rows_in_markup(tmp_path):
    size = PAGE_SIZE + 3
    busy = CoverGroupDef("busy", tuple(
        CoverPointDef(f"point {index:03}",
                      {f'bin {j:03}</script>': Bin.values(j) for j in range(size)} if index == 0 else
                      {"only": Bin.values(0)})
        for index in range(size)
    )).instantiate("busy")
    simple = CoverGroupDef("simple", (CoverPointDef("point", {"only": Bin.values(0)}),))
    groups = [busy, *(simple.instantiate(f"dut {i:03}") for i in range(size - 1))]
    functional = CoverageDatabase(groups).write_json(tmp_path / "functional.json")
    site = tmp_path / "site"
    generate_unified_coverage_site(functional_paths=[functional], output_dir=site)
    directory = site / "functional/index.html"
    group_page, = site.glob("functional/groups/busy-*/index.html")
    point_page, = site.glob("functional/groups/busy-*/points/point-000-*.html")
    for path in (directory, group_page, point_page):
        html = path.read_text()
        assert html.count("<tr data-filter-row") == PAGE_SIZE
        tail = re.search(r'<script type="application/json" data-filter-tail>(.*?)</script>', html)[1]
        assert len(json.loads(tail)) == 3
    assert "bin 052</script>" in json.loads(tail)[-1][1]
    assert "bin 052&lt;/script&gt;" in json.loads(tail)[-1][2]


def test_cli_does_not_replace_its_template(tmp_path, capsys):
    template = tmp_path / "template.html"
    template.write_text("@@TITLE@@")
    with pytest.raises(SystemExit) as caught:
        main(["--template", str(template), "--output", str(template)])
    assert caught.value.code == 2 and "cannot replace an input" in capsys.readouterr().err
    assert template.read_text() == "@@TITLE@@"


def test_renderer_does_not_replace_template_through_a_hard_link(tmp_path):
    template = tmp_path / "template.html"
    template.write_text("@@TITLE@@")
    output = tmp_path / "output.html"
    output.hardlink_to(template)
    with pytest.raises(ValueError, match="cannot replace the HTML template"):
        render_unified_coverage_html({}, output, template=template)
    assert template.read_text() == "@@TITLE@@"


def test_cli_generates_both_outputs_and_protects_unowned_directory(tmp_path):
    group = CoverGroupDef("cli", (CoverPointDef("a", {"zero": Bin.values(0)}),)).instantiate("dut")
    group.sample({"a": 0})
    functional = CoverageDatabase([group]).write_json(tmp_path / "functional.json")
    line = tmp_path / "line.info"
    source = tmp_path / "test.sv"
    source.write_text("module test; endmodule\n")
    line.write_text(f"SF:{source}\nDA:1,1\nend_of_record\n")
    html, site = tmp_path / "coverage.html", tmp_path / "site"
    assert main(["--functional", str(functional), "--line-coverage", f"rtl={line}",
                 "--output", str(html), "--site", str(site)]) == 0
    assert html.is_file() and (site / "index.html").is_file()
    (site / "stale.html").write_text("stale output")
    generate_unified_coverage_site(functional_paths=[functional], output_dir=site)
    assert not (site / "stale.html").exists()
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    kept = foreign / "keep.txt"
    kept.write_text("user data")
    with pytest.raises(FileExistsError, match="non-Toffee directory"):
        generate_unified_coverage_site(functional_paths=[functional], output_dir=foreign)
    assert kept.read_text() == "user data"


def test_site_lcov_summary_only_without_detail_page(tmp_path):
    line = tmp_path / "line.info"
    line.write_text("SF:/rtl/test.sv\nLF:2\nLH:1\nend_of_record\n")
    site = tmp_path / "site"
    generate_unified_coverage_site(line_coverage=[("rtl", line)], output_dir=site)
    page, = (site / "line").glob("*/index.html")
    assert "No per-line records" in page.read_text()
    assert "50.00%" in page.read_text()
    assert not (page.parent / "source.html").exists()


def test_module_entry_point_generates_report(tmp_path, monkeypatch):
    import runpy
    import sys

    group = CoverGroupDef("module", (CoverPointDef("a", {"zero": Bin.values(0)}),)).instantiate("dut")
    functional = CoverageDatabase([group]).write_json(tmp_path / "functional.json")
    output = tmp_path / "coverage.html"
    monkeypatch.setattr(sys, "argv", ["toffee.coverage_report", "--functional", str(functional), "--output", str(output)])
    with pytest.warns(RuntimeWarning, match="found in sys.modules"), pytest.raises(SystemExit) as caught:
        runpy.run_module("toffee.coverage_report", run_name="__main__")
    assert caught.value.code == 0 and output.is_file()


def test_site_shows_acceptance_exclusions_cross_kinds_and_evidence(tmp_path):
    group = CoverGroupDef("report", (
        CoverPointDef("a", {"zero": Bin.values(0), "one": Bin.values(1),
                             "ignored": Bin.ignore(Bin.values(1))}),
        CoverPointDef("b", {"zero": Bin.values(0), "one": Bin.values(1)}),
    ), (CrossDef("ab", ("a", "b"), illegal=(("zero", "one"),)),)).instantiate(
        "dut", run_id="run-a", run_metadata={"test": "case<script>", "seed": 17},
        illegal_policy="record",
    )
    group.sample({"a": 0, "b": 0}, metadata={"tick": 2})
    group.sample({"a": 0, "b": 1}, metadata={"tick": 4})
    assert group.coverage == 100 and not group.covered
    path = CoverageDatabase([group]).write_json(tmp_path / "functional.json")
    generate_unified_coverage_site(functional_paths=[path], output_dir=tmp_path / "site")
    root, = (tmp_path / "site/functional/groups").glob("*")
    assert "Coverage acceptance: not accepted" in (root / "index.html").read_text()
    point_pages = [path.read_text() for path in (root / "points").glob("*.html")]
    assert any("excluded" in page for page in point_pages)
    assert any("case&lt;script&gt;" in page and "Run evidence" in page for page in point_pages)
    cross, = (root / "crosses").glob("*.html")
    document = cross.read_text()
    assert "illegal" in document and "[&quot;zero&quot;, &quot;one&quot;]" in document
    assert 'href="../../../../cases/0.html"' in document
    assert 'case&lt;script&gt;' in document and 'UNKNOWN' in document
    case_page = (tmp_path / 'site/cases/0.html').read_text()
    assert 'Seed 17' in case_page and 'case<script>' not in case_page
    assert f'/crosses/{cross.name}' in case_page
    assert 'Outcomes unavailable' in (tmp_path / 'site/index.html').read_text()
    with pytest.raises(CoverageMergeError, match="duplicate|overlapping"):
        generate_unified_coverage_report(functional_paths=[path, path], output=tmp_path / "bad.html")


class CoverageReportTests(unittest.TestCase):
    def test_lcov_deduplicates_records_and_reports_uncovered_ranges(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "code.info"
            path.write_text(
                "SF:/rtl/a.sv\nDA:10,2\nDA:11,0\nDA:12,0\nend_of_record\n"
                "SF:/rtl/a.sv\nDA:10,3\nDA:13,1\nend_of_record\n"
                "SF:/rtl/b.sv\nLF:4\nLH:3\nend_of_record\n",
                encoding="utf-8",
            )
            report = parse_lcov(path, name="sim")
        self.assertEqual(report["lines_found"], 8)
        self.assertEqual(report["lines_hit"], 5)
        self.assertEqual(report["files"][0]["uncovered_lines"], ["11-12"])

    def test_generates_self_contained_combined_html_and_escapes_payload(self) -> None:
        definition = CoverGroupDef(
            "fetch<script>",
            (CoverPointDef("kind", {"ok": Bin.values("ok")}),),
            description="Validate <fetch> behavior.",
        )
        group = definition.instantiate("ifu0")
        group.sample({"kind": "ok"}, details=False)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            functional = CoverageDatabase([group]).write_json(root / "functional.json")
            lcov = root / "line.info"
            lcov.write_text(
                "TN:test\nSF:/rtl/top.sv\nDA:1,1\nDA:2,0\nend_of_record\n",
                encoding="utf-8",
            )
            output = generate_unified_coverage_report(
                functional_paths=[functional],
                line_coverage=[("Verilator", lcov)],
                output=root / "coverage.html",
                title="DUT <coverage>",
            )
            document = output.read_text(encoding="utf-8")
        self.assertIn("DUT &lt;coverage&gt;", document)
        self.assertIn('\"format\":\"xreactor-unified-coverage\"', document)
        self.assertIn('\"name\":\"Verilator\"', document)
        self.assertNotIn("fetch<script>", document)
        self.assertNotIn("Validate <fetch> behavior.", document)
        self.assertNotIn("@@REPORT_JSON@@", document)

    def test_generates_functional_directory_and_group_pages(self) -> None:
        definition = CoverGroupDef(
            "fetch",
            (
                CoverPointDef(
                    "kind",
                    {"ok": Bin.values("ok"), "err": Bin.values("err")},
                    description="Classifies the fetch result.",
                ),
            ),
            description="Covers end-to-end fetch behavior.",
        )
        group = definition.instantiate("core0.ifu")
        group.sample({"kind": "ok"}, details=False)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            functional = CoverageDatabase([group]).write_json(root / "functional.json")
            site = root / "site"
            index = generate_unified_coverage_site(
                functional_paths=[functional],
                output_dir=site,
                title="DUT coverage",
            )
            group_pages = list((site / "functional" / "groups").glob("*/index.html"))
            group_document = group_pages[0].read_text(encoding="utf-8")
            point_pages = list((site / "functional" / "groups").glob("*/points/*.html"))
            point_document = point_pages[0].read_text(encoding="utf-8")
            # Regeneration is permitted only because the site carries its marker.
            generate_unified_coverage_site(
                functional_paths=[functional], output_dir=site, title="DUT coverage"
            )
            self.assertTrue(index.is_file())
            self.assertTrue((site / "functional" / "index.html").is_file())
            self.assertTrue((site / "line" / "index.html").is_file())
        self.assertEqual(len(group_pages), 1)
        self.assertEqual(len(point_pages), 1)
        self.assertIn("points/", group_document)
        self.assertIn("Covers end-to-end fetch behavior.", group_document)
        self.assertIn("Classifies the fetch result.", group_document)
        self.assertIn("Classifies the fetch result.", point_document)
        self.assertIn("below threshold", point_document)
        self.assertIn("Matcher / definition", point_document)



def test_cli_merges_partial_case_coverage_into_html_and_site(tmp_path):
    definition = CoverGroupDef("responses", (CoverPointDef(
        "kind", {name: Bin.values(name) for name in ("first", "shared", "last")},
    ),))
    paths = []
    for index, observed in enumerate((("first", "shared"), ("shared", "last"))):
        group = definition.instantiate("dut.responses")
        for kind in observed:
            group.sample({"kind": kind})
        assert group.coverage == pytest.approx(200 / 3)
        paths.append(CoverageDatabase([group]).write_json(tmp_path / f"case-{index}.json"))
    single, site = tmp_path / "coverage.html", tmp_path / "site"
    assert main([
        "--functional", str(paths[0]), "--functional", str(paths[1]),
        "--output", str(single), "--site", str(site),
    ]) == 0
    document = single.read_text()
    payload = re.search(r'<script id="coverage-data" type="application/json">(.*?)</script>', document, re.S)
    model = json.loads(payload.group(1))
    assert model["functional"]["coverage"] == 100
    group, = model["functional"]["groups"]
    assert group["points"][0]["counts"] == {"first": 1, "shared": 2, "last": 1}
    assert (site / "functional" / "index.html").is_file()
    overview = (site / "index.html").read_text()
    assert "100.00%" in overview
    assert "Functional-point completion" not in document
    assert "Functional-point completion" not in overview
    assert "features/index.html" not in overview
    assert not (site / "features").exists()


def test_anonymous_coverage_does_not_invent_test_verdicts_or_links(tmp_path):
    group = CoverGroupDef('bus', (CoverPointDef('op', {'read': Bin.values(0)}),)).instantiate('dut')
    group.sample({'op': 0})
    source = CoverageDatabase([group]).write_json(tmp_path / 'functional.json')
    doc = generate_unified_coverage_report(functional_paths=[source], output=tmp_path / 'coverage.html').read_text()
    assert 'No test cases identified' in doc and '1 / 1 goals met' in doc
    assert 'href="#case-0"' not in doc and '1 / 1 passed' not in doc


@pytest.mark.parametrize("layout", ["single", "site"])
def test_report_requires_coverage_input(tmp_path, layout):
    with pytest.raises(ValueError, match="at least one functional or line-coverage input"):
        if layout == "single":
            generate_unified_coverage_report(output=tmp_path / "coverage.html")
        else:
            generate_unified_coverage_site(output_dir=tmp_path / "site")


@pytest.mark.asyncio
@pytest.mark.parametrize("diagnostics", ["off", "summary"])
async def test_pattern_diagnostics_are_optional_in_reports(tmp_path, diagnostics):
    from types import SimpleNamespace
    from toffee import ClockCycles, Execution, MemoryBackend, RisingEdge
    clock = object()
    backend = MemoryBackend(clock)
    value = SimpleNamespace(value=1, width=8)
    group = CoverGroupDef("progress", (CoverPointDef("value", {
        "path": Bin.transition(1, 2),
    }),)).instantiate("dut").bind(trigger=RisingEdge(clock), fields={"value": value},
                                 diagnostics=diagnostics)
    try:
        async with Execution(backend, coverage=[group]):
            await ClockCycles(clock, 1)
        artifact = CoverageDatabase([group]).write_json(tmp_path / "coverage.json")
        generate_unified_coverage_site(functional_paths=[artifact], output_dir=tmp_path / "site")
        pages = list((tmp_path / "site/functional/groups").glob("*/index.html"))
        html = pages[0].read_text()
        assert ("Pattern diagnostics (optional)" in html) == (diagnostics == "summary")
        if diagnostics == "summary":
            assert "Unfinished At Close" in html and "value.path" in html
        single = generate_unified_coverage_report(functional_paths=[artifact], output=tmp_path / "report.html")
        payload = re.search(r'<script id="coverage-data" type="application/json">(.*?)</script>', single.read_text(), re.S)
        saved = json.loads(payload.group(1))["functional"]["groups"][0]
        assert saved["diagnostics"] == group.report()["diagnostics"]
        assert saved["coverage"] == 0
    finally:
        backend.close()


@pytest.mark.parametrize("layout", ["single", "nested"])
def test_lcov_site_resolves_sources_and_links_back(tmp_path, layout):
    sources = [tmp_path / "counter.sv"]
    if layout == "nested":
        sources.append(tmp_path / "child" / "other.sv")
    trace = tmp_path / "line.info"
    records = []
    for source in sources:
        source.parent.mkdir(exist_ok=True)
        source.write_text("module counter;\nendmodule\n")
        records.append(f"SF:{source}\nDA:1,1\nDA:2,0\nLF:2\nLH:1\nend_of_record\n")
    trace.write_text("".join(records))
    site = tmp_path / "report"
    index = generate_unified_coverage_site(line_coverage=[("RTL", trace)], output_dir=site,
                                           coverview_source_root=tmp_path)
    page, = (site / "line").glob("*/source.html")
    assert index.is_file()
    assert f"{len(sources)} of {len(sources)} files with source text" in (page.parent / "index.html").read_text()
    assert "Back to Toffee RTL coverage" in page.read_text()
