#!/usr/bin/env bash
# One full-Cache regression; keep the DUT build and pytest artifacts out of Git.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
cd "$root"
rtl="${PICKER_ROOT:?Set PICKER_ROOT to a built Picker checkout}/example/CacheSignalCFG"
out="${1:-output/cache-report}"
mkdir -p "$(dirname "$out")"
mkdir "$out"  # --basetemp must always point into a fresh directory.
out="$(cd "$out" && pwd)"
printf 'Report directory: %s\n' "$out"

if [[ -z "${CACHE_DUT_PARENT:-}" ]]; then
    CACHE_DUT_PARENT="$out/dut"
    "${PICKER_BIN:-$PICKER_ROOT/build/bin/picker}" export \
        --fs "$rtl/Cache.v" --lang python --sname Cache --tname CacheSignalCFG \
        --tdir "$CACHE_DUT_PARENT/CacheSignalCFG" --sdir "$PICKER_ROOT/template" \
        --autobuild true --cp_lib false --rw mem_direct --vpi --coverage \
        -V '--no-timing --assert' -j "${BUILD_THREADS:-8}" 2>&1 | tee "$out/build.log"
fi

export PYTHONPATH="$root/src:$CACHE_DUT_PARENT${PYTHONPATH:+:$PYTHONPATH}"
cache=examples/integration/cache
python3 -m toffee run "$cache/cache_report.py" \
    "$cache/test_cache_internal.py::test_cpu_request_overlaps_remaining_refill" \
    "$cache/test_cache_internal.py::test_probe_competes_with_cpu_and_sram" \
    "$cache/test_cache_internal.py::test_mmio_request_survives_downstream_backpressure" \
    "$cache/test_cache_internal.py::test_refill_finishes_while_cpu_response_is_stalled" \
    "$cache/test_cache_internal.py::test_reset_discards_inflight_cache_control" \
    --workers "${CACHE_WORKERS:-4}" --verification-plan "$cache/report_plan.json" \
    --export-coverage-json --output "$out/run" --basetemp="$out/cases" \
    --coverview-source-root "$rtl" --tb=short -v 2>&1 | tee "$out/run.log"
printf 'Open %s/run/coverage.html in a browser.\n' "$out"
