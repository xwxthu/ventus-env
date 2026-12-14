#!/bin/bash
# Rebuild an isolated intervention using the checker and reference headers
# from the experiment. The caller supplies an absolute, nonexistent output.
set -eo pipefail
cd "$(dirname "$0")/../.."
export VENTUS_INSTALL_PREFIX="$PWD/install"
source ./env.sh
revision=${1:?r9, r10, regs, lsu, r11, or r12}
export MODES=${2:?withcache or nocache}
export TARGETS=${3:?rtl or gvm}
out=${4:?absolute output path}
[[ "$out" == /* && ! -e "$out" ]] || exit 2
case "$MODES:$TARGETS" in withcache:gvm|withcache:rtl|nocache:gvm|nocache:rtl) ;; *) exit 2;; esac
export GPGPU_REV=65b876e32dc7267c37a4e325203390ea76fcc37d SPIKE_REV=d264ace
patches=()
case "$revision" in
  r9) ;;
  r10) patches+=("$PWD/research/scripts/loads/endprg.patch") ;;
  regs|lsu)
    if [[ "$revision" == regs ]]; then term='vectorReg.pending || scalarReg.pending'; else term='!io.fence_end'; fi
    patch=$(mktemp)
    trap 'rm -f -- "$patch"' EXIT
    sed "s/vectorReg.pending || scalarReg.pending || !io.fence_end/$term/g" research/scripts/loads/endprg.patch > "$patch"
    grep -F "val endPending = endprg && ($term)" "$patch"
    patches+=("$patch")
    ;;
  r11|r12)
    export GPGPU_REV=0490a8e03d9546f9990d0580a72cff2555220b55
    patches+=("$PWD/research/lifetime/srad/$revision.patch")
    ;;
  *) exit 2 ;;
esac
bash research/scripts/variant.sh "$out" "${patches[@]}"
(cd "$out" && test "$(cat exit-code)" = 0 && sha256sum -c libraries.sha256)
