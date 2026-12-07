#!/usr/bin/env bash
#
# 2026 OS Lab 4 Grader — osfs filesystem operations
# Topics: create, write, unlink, and mkdir.
# DON'T MODIFY THIS FILE.
#
# From the osfs project directory:
#   ./grade.sh                      Run all steps.
#   ./grade.sh -v                   Run all steps and show individual check results.
#   ./grade.sh 3-1 --verbose        Run one step and show individual check results.
#   ./grade.sh 1-1 2-2              Run selected steps.
#   ./grade.sh --check-config       Check settings and grader checksum without sudo.
#
# Equivalent Makefile commands (make grade calls this script):
#   make grade                      Run all steps.
#   make grade VERBOSE=1            Run all steps with individual check results.
#   make grade STEP=3-1 VERBOSE=1   Run one step with individual check results.
#   make grade STEP="1-1 2-2"       Run selected steps.
#   make grade STEP=--check-config  Check settings and checksum without sudo.
#   make grade STEP=--help          Show the same help as ./grade.sh --help.
#
# Grading builds with the kernel's Kbuild and the provided Kbuild file.
# Other project Makefile targets are for manual use.

set -Eeuo pipefail

cd -P -- "$(dirname -- "$0")"

# 1. Define the filesystem settings and track resources for cleanup.
block_size=4096
inode_count=20
block_count=20
max_name=255
mounts=()
loaded=0
green='' orange='' cyan='' reset=''
if [[ -t 1 && ${TERM:-dumb} != dumb && -z ${NO_COLOR:-} ]]; then
    green=$'\033[92m' orange=$'\033[38;5;208m' cyan=$'\033[96m' reset=$'\033[0m'
fi

build_heading() {
    SECONDS=0
    printf '  %sOS LAB 4 / osfs%s\n\n' "$cyan" "$reset"
    printf '  %s01  BUILD TIMELINE%s\n' "$cyan" "$reset"
}

timeline() {
    local label=$1 color=$2
    shift 2
    printf '  │ +%02d:%02d  %s%-7s%s %s\n' \
        "$(( SECONDS / 60 ))" "$(( SECONDS % 60 ))" "$color" "$label" "$reset" "$*"
}

stage_error() {
    timeline 'ERROR' "$orange" "$@" >&2
}

fail() {
    stage_error "$@"
    exit 2
}

checksum_fail() {
    timeline 'FAIL' "$orange" "Checksum — $*" >&2
    exit 2
}

check_grader_checksum() {
    CHECKSUM=$(cat -- grade.sh tests/checks.py | sha256sum | cut -c1-12) ||
        checksum_fail 'Could not calculate the grader checksum.'
    # shellcheck disable=SC2016
    EXPECTED=$(sed -n 's/^Grader checksum: `\([0-9a-f]\{12\}\)`[[:space:]]*$/\1/p' README.md) ||
        checksum_fail 'Could not read the official grader checksum from README.md.'
    [[ "$EXPECTED" =~ ^[0-9a-f]{12}$ ]] ||
        checksum_fail 'README.md must contain exactly one official grader checksum.'
    [[ "$CHECKSUM" == "$EXPECTED" ]] ||
        checksum_fail "Expected $EXPECTED, found $CHECKSUM. Restore grade.sh and tests/checks.py."
    [[ "${1:-}" == quiet ]] || timeline 'PASS' "$green" "Checksum $CHECKSUM matches README.md"
}

# 2. Validate the source configuration before changing any grading files.
check_config() {
    local header=include/osfs.h
    local line name value text
    local failed=0 in_comment=0
    local define='^[[:blank:]]*#[[:blank:]]*define[[:blank:]]+([[:alnum:]_]+)[[:blank:]]+(.*)$'
    local -A expected=(
        [OSFS_MAGIC]=0x051AB520
        [OSFS_BLOCK_SIZE]="${block_size}U"
        [OSFS_SECTORS_PER_BLOCK]='(OSFS_BLOCK_SIZE >> 9)'
        [INODE_COUNT]="$inode_count"
        [DATA_BLOCK_COUNT]="$block_count"
        [MAX_FILENAME_LEN]="$max_name"
        [ROOT_INODE]=1
    )
    local -A found=()

    [[ -r "$header" ]] || fail "Cannot read $header."
    while IFS= read -r line || [[ -n "$line" ]]; do
        # Remove comments, keeping any tokens after a closing block comment.
        text=
        while [[ -n "$line" ]]; do
            if (( in_comment )); then
                [[ "$line" == *'*/'* ]] || break
                line=${line#*\*/}
                in_comment=0
            elif [[ "$line" == *'/*'* ]]; then
                # The prefix before /* can still contain a line comment.
                value=${line%%/\**}
                if [[ "$value" == *'//'* ]]; then
                    text+=${value%%//*}
                    break
                fi
                text+="$value "
                line=${line#*/\*}
                in_comment=1
            else
                text+=${line%%//*}
                break
            fi
        done
        [[ "$text" =~ $define ]] || continue
        name=${BASH_REMATCH[1]}
        [[ -v "expected[$name]" ]] || continue
        if [[ -v "found[$name]" ]]; then
            stage_error "$name is defined more than once in $header."
            failed=1
        fi
        found[$name]=${BASH_REMATCH[2]}
    done < "$header"

    for name in "${!expected[@]}"; do
        value=${found[$name]:-<missing>}
        if [[ "${value//[[:space:]]/}" != "${expected[$name]//[[:space:]]/}" ]]; then
            stage_error "$name expected ${expected[$name]}, found $value. Restore the original grading settings."
            failed=1
        fi
    done
    (( failed == 0 )) || return 2
    timeline 'PASS' "$green" 'Fixed grading configuration verified'
}

# 3. Prepare a clean build and grading directory after ruling out live mounts.
prepare_output() {
    local targets encoded target
    targets=$(findmnt --raw --noheadings --output TARGET) ||
        fail "Cannot check existing mounts. build/ and .grade/ were not removed."
    while IFS= read -r encoded; do
        # Decode findmnt's hex escapes so paths with spaces compare correctly.
        printf -v target '%b' "$encoded"
        case "$target" in
            "$PWD/build"|"$PWD/build/"*|"$PWD/.grade"|"$PWD/.grade/"*)
                fail "Mounted filesystem at $target. Unmount it before clearing grading output."
                ;;
        esac
    done <<< "$targets"
    # Older grader versions may have created .grade as root.
    if [[ -d .grade && ! -L .grade && ! -w .grade ]]; then
        sudo -- rm -rf --one-file-system -- .grade || fail "Could not remove old .grade/."
    fi
    rm -rf -- build .grade || fail "Could not remove old build/ and .grade/."
    mkdir -- .grade || fail "Could not create .grade/."
}

build_module() {
    local kernel kdir started=$SECONDS
    kernel=$(uname -r)
    kdir="/lib/modules/$kernel/build"
    [[ -f "$kdir/Makefile" ]] || fail "Kernel headers for $kernel are missing at $kdir."

    timeline 'RUN' "$cyan" "Compiling for Linux $kernel"
    if ! make -C "$kdir" M="$PWD" MO="$PWD/build" modules >.grade/build.log 2>&1; then
        cat .grade/build.log >&2
        fail "Build failed for $kernel. See .grade/build.log."
    fi
    [[ -f build/osfs.ko ]] || fail "Build for $kernel did not produce build/osfs.ko."
    timeline 'PASS' "$green" "Built build/osfs.ko ($(( SECONDS - started ))s, log: .grade/build.log)"
}

# 4. Remove only the mounts and module created by this run on every exit.
cleanup() {
    local status=$?
    local i
    trap - EXIT
    for ((i = ${#mounts[@]} - 1; i >= 0; i--)); do
        if ! sudo -- umount -- "${mounts[i]}"; then
            stage_error "Could not unmount ${mounts[i]}."
            status=2
        fi
    done
    if (( loaded )) && ! sudo -- rmmod osfs; then
        stage_error 'Could not unload osfs.'
        status=2
    fi
    exit "$status"
}

main() {
    local selection step mount_dir arg
    local -a selected=() unavailable=()

    [[ "$(uname -s)" == Linux ]] || fail 'The grader must run on Linux with kernel module support.'
    command -v gcc >/dev/null || fail 'gcc not found (sudo apt install build-essential).'
    command -v python3 >/dev/null || fail 'python3 not found (sudo apt install python3; Python 3.10+ required, standard library only).'

    for arg in "$@"; do
        case "$arg" in
            -h|--help)
                check_grader_checksum quiet
                python3 -B tests/checks.py --help
                cat <<'USAGE'

Equivalent commands (make grade calls ./grade.sh):
  ./grade.sh                         make grade
  ./grade.sh -v                      make grade VERBOSE=1
  ./grade.sh 3-1 --verbose            make grade STEP=3-1 VERBOSE=1
  ./grade.sh 1-1 2-2                  make grade STEP="1-1 2-2"
  ./grade.sh --check-config           make grade STEP=--check-config
  ./grade.sh --help                   make grade STEP=--help
USAGE
                return ;;
        esac
    done
    case "${1:-}" in
        --check-config)
            (( $# == 1 )) || fail 'Use --check-config on its own.'
            build_heading
            check_grader_checksum
            check_config
            return ;;
    esac
    build_heading
    check_grader_checksum
    selection=$(python3 -B tests/checks.py --list-steps "$@") || return 2
    mapfile -t selected <<< "$selection"
    check_config || exit 2
    (( EUID != 0 )) || fail "Run ./grade.sh as your regular user."
    [[ -f Kbuild ]] || fail "The provided Kbuild file is missing."

    # Lock this directory across the rebuild and cleanup.
    exec 9<.
    flock -n 9 || fail "Another grading run is using this directory."
    [[ ! -e /sys/module/osfs ]] || fail "osfs is already loaded. Unmount and unload it before grading."
    prepare_output
    build_module

    trap cleanup EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    sudo -- insmod "$PWD/build/osfs.ko" || fail "Could not load build/osfs.ko."
    loaded=1
    timeline 'PASS' "$green" 'Loaded osfs.ko'

    # Prepare a fresh mount for each selected step before starting the checks.
    for step in "${selected[@]}"; do
        mount_dir="$PWD/.grade/mnt-$step"
        if mkdir -- "$mount_dir" && sudo -- mount -t osfs none "$mount_dir"; then
            mounts+=("$mount_dir")
        else
            unavailable+=(--mount-failed "$step")
        fi
    done
    if (( ${#mounts[@]} == ${#selected[@]} )); then
        timeline 'PASS' "$green" "Prepared ${#mounts[@]}/${#selected[@]} isolated osfs mounts"
    else
        stage_error "Prepared ${#mounts[@]}/${#selected[@]} isolated osfs mounts"
    fi

    # The osfs roots are owned by root, so the tests need write access via sudo.
    sudo -- env GRADER_EXPECTED_CHECKSUM="$EXPECTED" NO_COLOR="${NO_COLOR:-}" \
        python3 -u -B tests/checks.py --mount-dir "$PWD/.grade" --grader-checksum "$CHECKSUM" \
        --config "$block_size" "$inode_count" "$block_count" "$max_name" \
        "${unavailable[@]}" "$@"
}

main "$@"
