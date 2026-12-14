#!/usr/bin/env bash
# Preserve an initial profile and separately test forced inlining of all
# per-event entry points. The input traces and CPU stay fixed. Only compare
# checker times within the same binary, not across builds.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
programs=$(realpath "${1:?usage: profile-variants.sh /archive/programs /new/directory cpu [--verify]}")
out=$(realpath -m "${2:?missing output}")
cpu=${3:?missing CPU}
if [[ "${4:-}" == --verify ]]; then
    test "$(<"$out/exit-code")" = 0
    (cd "$out" && sha256sum --quiet --check source.sha256)
    for version in inline original; do
        python3 -B "$out/$version/src/profile_fragments.py" "$programs" "$out/$version/profile" --verify
    done
    cmp "$out/inline/profile/equivalence.csv" "$out/original/profile/equivalence.csv"
    exit
fi
mkdir "$out"
exec > "$out/run.log" 2>&1
trap 'rc=$?; echo "$rc" > "$out/exit-code"; date -Is > "$out/finished"' EXIT
set -x
cd "$out"
date -Is > started
for version in inline original; do
    mkdir -p "$version/src"
    cp "$here"/{profile_fragments.py,profile-fragments.cc,fragments.hpp,audit.py,monitor.py,tiles.py,experiment.py,oracle.py} "$version/src/"
    if [[ $version == inline ]]; then
        sed -i 's/^    void offer(Event e)/    __attribute__((always_inline)) void offer(Event e)/' \
            "$version/src"/{fragments.hpp,profile-fragments.cc}
        for file in fragments.hpp profile-fragments.cc; do
            grep -q 'always_inline.*void offer' "$version/src/$file"
            diff -u "$here/$file" "$version/src/$file" > "$version/$file.diff" || test "$?" -eq 1
        done
    fi
    sha256sum "$version"/src/* >> source.sha256
    python3 -B "$version/src/profile_fragments.py" "$programs" "$version/profile" --cpu "$cpu"
    objdump -dC "$version/profile/bench" > "$version/bench.dump"
done
cmp inline/profile/equivalence.csv original/profile/equivalence.csv
