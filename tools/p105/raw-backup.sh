#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Whole-device read-only raw backup of a 16 GB P105 (both flash views) over the
# running RAM session's SSH.
#
#   P105_PASSWORD_FILE=FILE tools/p105/raw-backup.sh -d TARGET_DIR [-v "mlc slc"]
#       [-b BLOCKS_PER_CHUNK] [-r FIRST:COUNT] [-k KO]
#
# -d DIR    private target directory (required)
# -v VIEWS  views to read, any of mlc slc (default "mlc slc")
# -b N      blocks per chunk file (default 64)
# -r F:C    only blocks F .. F+C-1 (for a single timed trial chunk)
# -k KO     the running root has no p105_capture.ko in /lib/modules: copy the host
#           file KO to the device over ssh (no scp there), check its vermagic
#           release against `uname -r`, install it root-only and use insmod/rmmod
#           instead of modprobe.
# Environment: P105_PASSWORD_FILE (sudo password file, required; never printed),
# P105_HOST (default tablet@172.16.42.1), CHUNK_TIMEOUT (seconds, default 900),
# ORCHARD_MIN_FREE_GB (free space kept after each chunk, at least 10).
#
# Each chunk reloads the module (parameters are fixed at load), streams to
# NAME.ppns.partial, verifies with verify_raw.py, then renames and writes
# NAME.ppns.sha256 and NAME.json. A chunk is tried twice; if both tries fail the
# run stops (the controller may be wedged: cold reboot the device, then rerun) and
# the exit status is non-zero. Verified chunks are skipped on a
# rerun, but only if manifest.txt (vfl=1 hash, kernel release, device id, -b) still
# matches the device.
set -u -o pipefail
set -f
umask 077

here=$(cd "$(dirname "$0")" && pwd)
host=${P105_HOST:-tablet@172.16.42.1}
pwfile=${P105_PASSWORD_FILE:-}
target=""
views="mlc slc"
per=64
blocks=1064
range=""
ko=""
timeout_s=${CHUNK_TIMEOUT:-900}
min_free_gb=${ORCHARD_MIN_FREE_GB:-10}
(( min_free_gb < 10 )) && min_free_gb=10

die() { echo "$*" >&2; exit 2; }

while getopts d:v:b:k:r: opt; do
    case $opt in
        d) target=$OPTARG ;;
        v) views=$OPTARG ;;
        b) per=$OPTARG ;;
        k) ko=$OPTARG ;;
        r) range=$OPTARG ;;
        *) exit 2 ;;
    esac
done
[[ -n $target ]] || die "-d TARGET_DIR is required"
[[ -n $pwfile && -r $pwfile ]] || die "P105_PASSWORD_FILE must name a readable file"
[[ $per =~ ^[0-9]+$ && $per -ge 1 ]] || die "bad -b"
[[ $timeout_s =~ ^[0-9]+$ && $min_free_gb =~ ^[0-9]+$ ]] || die "bad CHUNK_TIMEOUT or ORCHARD_MIN_FREE_GB"
read -r -a view_list <<< "$views"
(( ${#view_list[@]} )) || die "bad -v"
for v in "${view_list[@]}"; do
    [[ $v == mlc || $v == slc ]] || die "bad -v: views are mlc and slc only"
done
range_first=0
range_count=$blocks
if [[ -n $range ]]; then
    [[ $range =~ ^([0-9]+):([0-9]+)$ ]] || die "bad -r: use FIRST:COUNT"
    range_first=$((10#${BASH_REMATCH[1]}))
    range_count=$((10#${BASH_REMATCH[2]}))
    (( range_count >= 1 && range_first + range_count <= blocks )) || die "bad -r: outside 0..$blocks"
fi
[[ -z $ko || -r $ko ]] || die "cannot read $ko"

ssh_opts=(-o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=10
          -o ServerAliveCountMax=3 -o StrictHostKeyChecking=accept-new)
rssh() { timeout -k 5 "$1" ssh "${ssh_opts[@]}" "$host" "$2"; }
rsudo() { # rsudo SECONDS SNIPPET (no single quotes): root on the device, password on stdin
    timeout -k 5 "$1" ssh "${ssh_opts[@]}" "$host" "sudo -S -p '' sh -c '$2'" < "$pwfile"
}

mkdir -p "$target" || exit 1

remote_ko=/run/p105raw/p105_capture.ko
if [[ -n $ko ]]; then
    unload_cmd='rmmod p105_capture 2>/dev/null'
else
    unload_cmd='modprobe -r p105_capture 2>/dev/null'
fi
# load_cmd PARAMS: root snippet that unloads, then loads with PARAMS
load_cmd() {
    if [[ -n $ko ]]; then
        echo "$unload_cmd; echo \"$ko_hash  $remote_ko\" | sha256sum -c --status || exit 96; insmod $remote_ko $1"
    else
        echo "$unload_cmd; modprobe --first-time p105_capture $1"
    fi
}
cleanup() {
    rsudo 30 "$unload_cmd; rm -rf /run/p105raw /tmp/p105_capture.ko; true" >/dev/null 2>&1
}
trap cleanup EXIT

# Preflight: the session, the kernel, and that the internal flash is read-only.
info=$(rssh 20 'uname -r; cat /proc/device-tree/serial-number 2>/dev/null | tr -d "\0"; echo; cat /sys/block/applesftl0/ro 2>/dev/null') \
    || { echo "ssh preflight failed" >&2; exit 1; }
release=$(sed -n 1p <<< "$info")
serial=$(sed -n 2p <<< "$info")
ro=$(sed -n 3p <<< "$info")
[[ -n $release ]] || { echo "no kernel release from the device" >&2; exit 1; }
[[ $ro == 1 ]] || { echo "/sys/block/applesftl0/ro is '$ro', not 1; refusing" >&2; exit 1; }
[[ -n $serial ]] || serial=none
echo "device: release=$release serial=$serial applesftl0 ro=1"
cleanup

ko_hash=""
if [[ -n $ko ]]; then
    magic=$(modinfo -F vermagic "$ko") || { echo "modinfo failed for $ko" >&2; exit 1; }
    if [[ ${magic%% *} != "$release" ]]; then
        echo "vermagic release '${magic%% *}' does not match the device's '$release'" >&2
        exit 1
    fi
    ko_hash=$(sha256sum "$ko" | cut -d' ' -f1)
    rssh 60 'cat > /tmp/p105_capture.ko' < "$ko" || { echo "copying $ko failed" >&2; exit 1; }
    rsudo 30 "install -d -m 0700 /run/p105raw && install -m 0400 /tmp/p105_capture.ko $remote_ko && rm -f /tmp/p105_capture.ko && echo \"$ko_hash  $remote_ko\" | sha256sum -c --status" \
        || { echo "installing the module on the device failed (hash mismatch?)" >&2; exit 1; }
fi

# Coherence: the VFL banks identify the medium state; resuming requires the same.
vfl_file=$target/vfl.ppns
if ! rsudo 120 "$(load_cmd vfl=1) || exit 97; cat /dev/p105-capture" > "$vfl_file.partial"; then
    rm -f "$vfl_file.partial"; echo "vfl=1 capture failed" >&2; exit 1
fi
mv -f "$vfl_file.partial" "$vfl_file" || exit 1
vfl_hash=$(sha256sum "$vfl_file" | cut -d' ' -f1) || exit 1
manifest_new="release=$release
serial=$serial
vfl_sha256=$vfl_hash
blocks_per_chunk=$per"
if [[ -f $target/manifest.txt ]]; then
    if [[ $(cat "$target/manifest.txt") != "$manifest_new" ]]; then
        echo "manifest.txt differs from this device/run (kernel, serial, VFL hash or -b):" >&2
        diff <(echo "$manifest_new") "$target/manifest.txt" >&2
        echo "Refusing to resume; use a new target directory." >&2
        exit 1
    fi
else
    echo "$manifest_new" > "$target/manifest.txt.partial" && mv "$target/manifest.txt.partial" "$target/manifest.txt" || exit 1
fi
echo "manifest ok (vfl sha256 ${vfl_hash:0:16}...)"

failed=()
for view in "${view_list[@]}"; do
    pages=256; [[ $view == slc ]] && pages=128
    end=$((range_first + range_count))
    for ((first = range_first; first < end; first += per)); do
        count=$(( end - first < per ? end - first : per ))
        name=$(printf '%s-%04d-%04d' "$view" "$first" "$count")
        final=$target/$name.ppns
        if [[ -f $final && -f $final.sha256 ]] \
            && (cd "$target" && sha256sum -c --status "$name.ppns.sha256"); then
            echo "skip  $name (verified)"
            continue
        fi
        rm -f "$final.partial" "$final" "$final.sha256" "$target/$name.json" "$final.bad"
        need=$(( count * 4 * pages * 16464 + min_free_gb * 1073741824 ))
        have=$(df -P -B1 "$target" | awk 'NR==2{print $4}')
        if (( have < need )); then
            echo "STOP  $name: ${have} bytes free, need ${need} (chunk + ${min_free_gb} GB)" >&2
            failed+=("$name(disk)")
            break 2
        fi
        params="all=1 view=$view first=$first count=$count"
        chunk_ok=0
        for try in 1 2; do
            echo "read  $name (try $try of 2)"
            rm -f "$final.partial" "$final.bad" "$target/$name.json.partial"
            if ! rsudo "$timeout_s" "$(load_cmd "$params") || exit 97; cat /dev/p105-capture" > "$final.partial"; then
                echo "FAIL  $name: capture failed or timed out (try $try)" >&2
                rm -f "$final.partial"
            elif ! python3 -I "$here/verify_raw.py" --view "$view" --first "$first" --count "$count" \
                    --summary-only "$final.partial" > "$target/$name.json.partial"; then
                echo "FAIL  $name: verification failed (try $try; kept as $name.ppns.bad)" >&2
                mv -f "$final.partial" "$final.bad"; rm -f "$target/$name.json.partial"
            else
                chunk_ok=1; break
            fi
            rssh 20 true || { echo "device unreachable; stopping" >&2; break; }
        done
        if (( ! chunk_ok )); then
            failed+=("$name")
            echo "STOP  $name failed both tries: the flash controller may be wedged." >&2
            echo "      Cold reboot the device, then rerun this command (verified chunks are skipped)." >&2
            break 2
        fi
        mv "$target/$name.json.partial" "$target/$name.json" \
            && mv "$final.partial" "$final" \
            && (cd "$target" && sha256sum "$name.ppns" > "$name.ppns.sha256") \
            || { echo "FAIL  $name: could not record the verified chunk" >&2; failed+=("$name"); continue; }
        echo "ok    $name $(du -h "$final" | cut -f1)"
    done
done
if (( ${#failed[@]} )); then
    echo "FAILED chunks: ${failed[*]}" >&2
    printf '%s\n' "${failed[@]}" > "$target/failed.txt"
    exit 1
fi
rm -f "$target/failed.txt"
exit 0
