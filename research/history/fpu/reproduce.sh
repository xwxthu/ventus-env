#!/usr/bin/env bash
# Collect matched controls and FPU regressions. Arguments are independent build directories.
set -euo pipefail
if [[ $# -lt 5 || $# -gt 7 ]]; then
    echo "usage: $0 NEW_RUN_DIR PREFIX CORE_R4_BUILD H01_BUILD H01_R4_BUILD [gvm-no-cache|gvm] [SEED]" >&2
    exit 2
fi
out=$(realpath -m "$1")
prefix=$(realpath "$2")
r4=$(realpath "$3")
h01=$(realpath "$4")
h01r4=$(realpath "$5")
mode=${6:-gvm-no-cache}
seed=${7:-10086}
case "$mode" in
    gvm-no-cache) rtl="rtl-no-cache"; abi=nocache ;;
    gvm) rtl=rtl; abi=withcache ;;
    *) echo "invalid GVM backend" >&2; exit 2 ;;
esac
mkdir "$out"
finish_report() {
    local result=$?
    printf "%s\n" "$result" > "$out/exit-code"
    date -Is > "$out/finished"
}
trap finish_report EXIT
cd "$(dirname "$0")"
lib="libVentusGVM-$abi.so"
date -Is > "$out/started"
printf '%q ' bash "$PWD/reproduce.sh" "$out" "$prefix" "$r4" "$h01" "$h01r4" "$mode" "$seed" > "$out/command"
printf '\n' >> "$out/command"
sha256sum -- *.py *.cc *.S *.sh ../H01.patch > "$out/source.sha256"
python3 -m unittest -v > "$out/tests.log" 2>&1
for variant in "$r4" "$h01" "$h01r4"; do
    [[ $(cat "$variant/exit-code") == 0 && -f "$variant/overlay/lib/$lib" ]]
    (cd "$variant"; sha256sum -c libraries.sha256) >> "$out/build-check.log"
done
python3 -B ablate.py "$h01r4" "$out/mask-only-build" "$prefix" "$abi"
run_case() {
    name=$1
    backend=$2
    shift 2
    python3 run.py --out "$out/$name" --prefix "$prefix" --seed "$seed" --backend "$backend" "$@" \
        > "$out/$name.log" 2>&1
}
declare -a workers=()
run_case spike spike & workers+=("$!")
run_case rtl "$rtl" & workers+=("$!")
run_case clean "$mode" & workers+=("$!")
run_case clean-r4 "$mode" --overlay "$r4/overlay" --comparator fixed & workers+=("$!")
run_case h01 "$mode" --overlay "$h01/overlay" --expect regressed & workers+=("$!")
run_case h01-r4 "$mode" --overlay "$h01r4/overlay" --expect regressed --comparator fixed & workers+=("$!")
run_case mask-only "$mode" --overlay "$out/mask-only-build/overlay" --expect regressed --comparator mask-only & workers+=("$!")
failed=0
for p in "${workers[@]}"; do
    wait "$p" || failed=1
done
if [[ "$failed" -ne 0 ]]; then
    echo "Unexpected simulator or probe outcome; inspect $out/*.log" >&2
    exit 1
fi
python3 compare.py --legacy "$out/h01" --fixed "$out/h01-r4" --clean "$out/clean" \
    --clean-fixed "$out/clean-r4" --rtl "$out/rtl" --spike "$out/spike" --ablated "$out/mask-only" > "$out/comparison.json"
cat "$out/comparison.json"

# Keep this probe separate from the terminating 13. Bound inactivity in simulator time,
# and keep a distinct wall-clock guard for broken infrastructure.
mkdir "$out/direct"
workers=()
args=(--case direct33 --watchdog 50000 --trace-end 10000 --timeout 120)
run_case direct/clean-r4 "$mode" --overlay "$r4/overlay" --comparator fixed "${args[@]}" & workers+=("$!")
run_case direct/h01 "$mode" --overlay "$h01/overlay" --expect stalled "${args[@]}" & workers+=("$!")
run_case direct/h01-r4 "$mode" --overlay "$h01r4/overlay" --expect stalled --comparator fixed "${args[@]}" & workers+=("$!")
for p in "${workers[@]}"; do
    wait "$p" || failed=1
done
if [[ "$failed" -ne 0 ]]; then
    echo "Unexpected direct probe outcome. Inspect $out/direct/*.log" >&2
    exit 1
fi
python3 direct.py "$out/direct" > "$out/direct/comparison.json"
cat "$out/direct/comparison.json"

# Sensitivity check. Use the same kernel and no wave dump at two additional PMU thresholds.
for interval in 5000 100000; do
    mkdir "$out/pmu-$interval"
    args=(--case direct33 --watchdog "$interval" --timeout 120 --comparator fixed)
    if run_case "pmu-$interval/clean-r4" "$mode" --overlay "$r4/overlay" "${args[@]}"; then
        echo 0 > "$out/pmu-$interval/clean-r4.exit"
    else
        rc=$?
        echo "$rc" > "$out/pmu-$interval/clean-r4.exit"
        # A short interval can cut off a clean cached kernel after endprg.
        # Preserve its failing report. Require positive evidence for this separate outcome.
        [[ "$mode" == gvm && "$interval" == 5000 && "$rc" == 1 ]] || exit "$rc"
        python3 watchdog.py --classify "$out/pmu-$interval/clean-r4" > "$out/pmu-$interval/post-endprg.json"
        echo "Clean cached control stopped after endprg. See pmu-$interval/post-endprg.json."
    fi
    run_case "pmu-$interval/h01-r4" "$mode" --overlay "$h01r4/overlay" --expect stalled "${args[@]}"
done
