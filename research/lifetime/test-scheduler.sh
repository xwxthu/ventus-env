#!/bin/bash
# Exercise the baseline and one intervention with exactly the same test source.
set -eo pipefail
cd "$(dirname "$0")/../.."
export VENTUS_INSTALL_PREFIX="$PWD/install"
source ./env.sh
test_case=${1:?r11 or r12}
out=${2:?new absolute output directory}
case "$test_case" in r11|r12) ;; *) exit 2;; esac
[[ "$out" == /* && ! -e "$out" ]] || exit 2
mkdir "$out"
patch="$PWD/research/lifetime/srad/$test_case"
cd gpgpu
rev=$(git rev-parse 0490a8e03d9546f9990d0580a72cff2555220b55)
echo "$rev" > "$out/source.rev"
git submodule status --recursive > "$out/modules.txt"
if grep -Eq '^[-+U]' "$out/modules.txt"; then exit 2; fi
mapfile -t nested < <(git ls-tree -r "$rev" | awk '$1 == "160000" {print $4}')
git diff --quiet "$rev" HEAD -- .gitmodules "${nested[@]}"
for trial in baseline candidate; do
  export snapshot="$out/$trial"
  mkdir "$snapshot"
  git archive "$rev" | tar -C "$snapshot" -xf -
  # Expand displaypath in each nested repository shell.
  # shellcheck disable=SC2016
  git submodule foreach --quiet --recursive 'mkdir -p "$snapshot/$displaypath" && git archive HEAD | tar -xf - -C "$snapshot/$displaypath"'
  (
    cd "$snapshot"
    git apply --no-index "$patch-test.patch"
    if [[ "$trial" == candidate ]]; then git apply --no-index "$patch.patch"; fi
    sha256sum ventus/tests/src/cache/L2SchedulerIntegration_test.scala ventus/src/L2cache/Scheduler.scala > "$out/$trial.sha256"
    rc=0
    ./mill --no-server 'ventus[6.4.0].tests.testOnly' play.cache.L2SchedulerIntegrationTest > "$out/$trial.log" 2>&1 || rc=$?
    echo "$rc" > "$out/$trial.exit"
  )
done
cmp "$out/baseline/ventus/tests/src/cache/L2SchedulerIntegration_test.scala" "$out/candidate/ventus/tests/src/cache/L2SchedulerIntegration_test.scala"
test "$(cat "$out/baseline.exit")" = 1
test "$(cat "$out/candidate.exit")" = 0
grep -F 'Tests: succeeded 4, failed 1' "$out/baseline.log"
grep -F 'Tests: succeeded 5, failed 0' "$out/candidate.log"
case "$test_case" in
  r11) grep -F 'Get bypassed the pending dirty victim' "$out/baseline.log" ;;
  r12) grep -F 'the unrelated Put cleared the pending primary miss reservation' "$out/baseline.log" ;;
esac
