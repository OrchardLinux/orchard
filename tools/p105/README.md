# Capturing P105 flash

The `p105_capture` module is part of the kernel
([OrchardLinux/linux](https://github.com/OrchardLinux/linux),
`drivers/mtd/devices/p105_capture.c`, `CONFIG_MTD_APPLE_H2FMI_P105_CAPTURE`).
The `apple-armv7` kernel builds it as a module, so a P105 build carries it in
`lib/modules/<release>/kernel/drivers/mtd/devices/`. It has no device alias and must be loaded
explicitly on a running matching kernel. It reads through the bound H2FMI
provider on the 16 GB and 64 GB P105 packages and rejects other geometries.
Each open of `/dev/p105-capture` starts a new scan.

## 64 GB erase-footprint capture

The module accepts the physical bus, CAU and block as read-only parameters
at load. It samples that block index across all 16 lanes and the adjacent
blocks on the selected lane, in both normal and SLC views.

Use the PR's `p105-read-only-measurement` artifact as the kernel directory for
the current [hardware-check RAM project](../../examples/hardware-check/).
Set `KERNEL_DIR` to the directory containing `zImage`, `dtbs/`, `lib/` and
`orchard.commit`. From the Orchard checkout, verify the files and the live
kernel before taking a baseline. `bin/orchard exec` uses the running session's
SSH transport. The kernel notes digest distinguishes builds with the same
`uname -r`.

```sh
(cd "$KERNEL_DIR" && shasum -a 256 -c SHA256SUMS) || exit 1
notes=$(bin/orchard exec -- timeout -k 5 10 sha256sum /sys/kernel/notes) || exit 1
test "${notes%% *}" = "$(cat "$KERNEL_DIR/kernel.notes.sha256")" || exit 1
bin/orchard exec -- timeout -k 5 10 cat /proc/self/mountinfo || exit 1
bin/orchard exec -- timeout -k 5 90 hardware-check storage || exit 1
```

Confirm that `/` is the RAM root. The storage check uses mountinfo device
numbers to reject a mounted internal disk or partition, including read-only
mounts through aliases. Record the check's 4 KiB read before the baseline as
part of the trial. Record the board, `orchard.commit`, target
coordinates and the issued operation. With the system quiescent, load the
module using the measured bus, CAU and block for this trial.

```sh
bin/orchard exec -- timeout -k 5 30 modprobe p105_capture bus="$BUS" cau="$CAU" block="$BLOCK"
```

Stream the flash data and out-of-band metadata directly into a private host
file. Use a fresh directory for each trial. A failed read leaves a partial file.

```sh
umask 077
bin/orchard exec -- timeout -k 5 600 cat /dev/p105-capture > before.ppns.partial &&
    mv before.ppns.partial before.ppns
```

Repeat the read into `after.ppns` after the independently recorded operation.
An interior target produces 3,456 PPNS records (56,899,584 bytes) per phase.
The driver supplies the exact managed status, four 4 KiB chunks and their
out-of-band bytes. An I/O error or a row without a data phase terminates the
stream. The comparator reports an inconclusive result for a refresh-status
row, a missing record or an already blank control.

Create the sibling `before.json` and `after.json` manifests using the fields
documented in [compare_erase.py](compare_erase.py), the actual target, the
view of the issued operation and the SHA-256 of each complete PPNS file.
Then run:

```sh
python3 tools/p105/compare_erase.py before.json after.json
```

The capture calls the provider's page reader and leaves SFTL ownership in
place. A scan spans many transactions. Other activity may change the medium
or its read counters during the scan.

## 16 GB VFL capture

Use the matching 16 GB-capable kernel and `p105_capture.ko` in an SSH-enabled
RAM session. Repeat the kernel identity and storage checks above against
that build. From the Orchard checkout, set `TRIAL` to a new private host
directory and run:

```sh
umask 077
mkdir "$TRIAL" || exit 1
bin/orchard exec -- timeout -k 5 30 modprobe p105_capture vfl=1 || exit 1
bin/orchard exec -- timeout -k 5 600 cat /dev/p105-capture > "$TRIAL/vfl.ppns.partial"
capture_rc=$?
bin/orchard exec -- timeout -k 5 15 modprobe -r p105_capture || exit 1
test "$capture_rc" -eq 0 || exit 1
python3 tools/p105/verify_vfl.py "$TRIAL/vfl.ppns.partial" > "$TRIAL/vfl-status.json.partial" &&
    mv "$TRIAL/vfl.ppns.partial" "$TRIAL/vfl.ppns" &&
    mv "$TRIAL/vfl-status.json.partial" "$TRIAL/vfl-status.json" &&
    (cd "$TRIAL" && sha256sum vfl.ppns > vfl.ppns.sha256)
```

`vfl=1` takes no coordinates. It reads 128 SLC pages on each of the four
lanes in block 1062, then the same in block 1063 (1,024 records total).
Within each block, lane order is `cau * 2 + bus`, and page order is ascending.
The verifier checks every coordinate, record length, and erased payload,
then writes per-block, per-lane status counts.

The 16 GB stream uses PPNS v2: the same 16-byte header as v1, with page
bits 0–7, block bits 8–18, CAU bits 19–22, and SLC selector bit 23. A
successful data phase (`40`, `42`, or `49`, hex) carries 16,448 interleaved
page and OOB bytes. A retired row (`45`) or SLC no-data response (`61`)
carries a zero-length payload. Other read errors terminate the stream.
Expect 16,859,136 bytes if every row has data, minus 16,448 bytes for each
header-only record.

The `bus=`, `cau=`, `block=` mode also works on 16 GB (2 buses, 2 CAUs
per bus, 1,064 blocks, 256 normal and 128 SLC pages per block). It captures
the requested block across all lanes, then its available neighboring blocks
on the selected lane. The 64 GB erase comparator accepts only PPNS v1.

VFL capture provides raw pages and read statuses, including both bootstrap
blocks. Decoded context records, block-role counts, and summary/footer sizes
come from the SFTL diagnostic kernel. `p105_map_audit` uses the 64 GB
snapshot and allocation layout.

## 16 GB whole-device raw backup

`p105_capture all=1 view=mlc|slc [first=N] [count=M]` streams PPNS v2 records
for every block, lane and page of one view: blocks ascending, then lane
(`cau * 2 + bus`), then page ascending. MLC has 256 pages per block, SLC 128.
In `all` mode a read that fails with -EIO and a status other than 0 or a data
status (`40`, `42`, `49`) becomes a header-only record carrying that status (as
do `45`, and in SLC `61`). The stream ends only on an -EIO with status 0 or a
data status, any other error, or a read that returns without a data status.
It is read-only like the other modes.
`all` cannot be combined with `vfl` or the `bus=`/`cau=`/`block=` probe.
The whole MLC view is 1,064 x 4 x 256 x 16,464 bytes (about 17.9 GB), the
SLC view about 9.0 GB.

`raw-backup.sh` drives it over the session's SSH in 64-block chunks and verifies
each with `verify_raw.py`. In `all` mode a failed read whose status is not 0 or a data status (an
uncorrectable page, or an MLC read of the SLC-programmed VFL blocks 1062/1063)
becomes a header-only record carrying that status; the verifier lists those per
block. The module refuses to load unless the SFTL child's parent is bound to the
`apple-h2fmi` driver, which supplies the provider's `read_page`.

```sh
P105_PASSWORD_FILE=/path/to/sudo-password tools/p105/raw-backup.sh \
    -d /path/to/private/raw-backup [-v "mlc slc"] [-b 64] [-r FIRST:COUNT] [-k KO]
```

- `-d` is required. `-r FIRST:COUNT` limits the blocks (one timed trial chunk).
- Preflight needs `/sys/block/applesftl0/ro` to be 1. Each run first captures
  `vfl=1` and records its SHA-256, the kernel release, the device serial
  (`/proc/device-tree/serial-number`, else `none`) and `-b` in `manifest.txt`.
  A rerun refuses to resume if any differs; use a new target directory.
- Each chunk gets two tries. If both fail the run stops, records the chunk in
  `failed.txt` and exits non-zero: the flash controller may be wedged. Cold
  reboot the device, then rerun; verified chunks are skipped. A failed verification keeps the data
  as `NAME.ppns.bad` (one per chunk). Each chunk needs its size plus 10 GB
  (`ORCHARD_MIN_FREE_GB`, at least 10) free, else the run stops.
- Without `-k` the module is loaded with `modprobe --first-time`. When the
  running root (for example the iPad's flash image) has no `p105_capture.ko`
  under `/lib/modules`, pass `-k PATH/p105_capture.ko`: the script copies it to
  the device over ssh, requires its vermagic release to equal `uname -r`,
  installs it root-only (0400, in `/run/p105raw`), re-checks its SHA-256 before
  every `insmod`, and unloads with `rmmod`.

Device result (iPad mini 1, 16 GB, 2026-12-01): 33 of 34 chunks verified, using
an external wrapper that allowed up to 3 tries per chunk (about 6 chunks failed
once, then passed). Chunk `slc-0768-0064` (blocks 768-831) failed 3 times on a
healthy boot. After an SLC read the VFL read returned EIO and the capture stayed
wedged until a cold reboot.

## Read live counters in iOS

On a paired Mac or Linux host with `ideviceinfo` installed, select the
64 GB iPad mini running build 13G36. Use its identifier from `idevice_id -l`.
The paired USB service can answer while the iPad runs iOS.

```sh
python3 tools/p105/capture_ios_counters.py --udid "$P105_UDID" --samples 4 ./p105-ios-counters
```

The collector checks the board, build and flash geometry. For each sample
it compares the two provider records against their copies in the native
statistics table. It creates a private directory for the responses and
records the time window for each query. A disconnect ends the run. Keep
the raw responses on the measurement host.

To count requests at the iOS block layer during the same experiment, install
`idevicediagnostics` alongside `ideviceinfo`. With the option below, each
flash sample has a disk counter reading on either side and a checked iOS boot
ID. Each of the two disk readings has its own time window in the sample JSON.

```sh
python3 tools/p105/capture_ios_counters.py --udid "$P105_UDID" \
    --block-stats idevicediagnostics --samples 4 ./p105-ios-block-counts
```

Bracket a controlled read with two samples. Compare the first sample's
`block_after` with the second sample's `block_before` to get the disk
request count for that interval. Compare native samples from the same boot.
The block layer reports totals for reads and writes. The paired service
closes when iOS shuts down.

To compare two controlled intervals, bracket each with a pair of saved
samples from the same iPad. Record which reads completed in each interval
and their order. Pass the four binary responses to the host comparator.

```sh
python3 tools/p105/compare_ios_intervals.py a-before.bin a-after.bin b-before.bin b-after.bin
```

The comparator checks every byte of each ending response. A match means
the same 64-bit counter increments explain both intervals, including any
wraparound. On the measured iPad two pairs of opposite read orders matched.
[64 GB P105 measurements](../../docs/bring-up/p105-sftl-device-qualification.md)

## Capture Linux flash commands from startup

Use a P105 diagnostic kernel built with the
[H2FMI launch recorder](https://github.com/shaynelegault/linux/commit/a82a79427c0de5ec4dde0a9cdf8200fbc03a97ab).
The recorder tracks the register write that starts each operation on both
flash buses and the status each poll returns. A timeout has its own event
in the exported timeline. This kernel still needs a physical P105 run.

Enable the event before the controller probes. One example Linux command
line reserves 16 MiB per CPU for the trace.

```text
trace_event=apple_h2fmi:apple_h2fmi_transaction trace_buf_size=16M
```

On a verified RAM session with Python 3 and tracefs at `/sys/kernel/tracing`,
put `check_flash_trace.py` in `/run`. On the host, set `KERNEL_DIR` to the
verified diagnostic package. With the internal volumes idle, use a fresh
private directory to save the capture. The device streams the trace over
the session's SSH connection.

```sh
umask 077
expected=$(cat "$KERNEL_DIR/kernel.notes.sha256") || exit 1
bin/orchard exec -- timeout -k 5 120 python3 /run/check_flash_trace.py capture \
    --kernel-notes "$expected" > linux.trace.partial &&
    python3 tools/p105/check_flash_trace.py verify --require-launches \
        --kernel-notes "$expected" linux.trace.partial &&
    mv linux.trace.partial linux.trace
```

The host checks the boot identity and requires every event from the first
geometry request through a point where both buses had finished their work.
A gap, a controller rebind or a partial transfer invalidates the capture.
For a timeline of requests and results in sequence order, run the following
on the host. The final JSON line holds the counts for the verified interval.

```sh
python3 tools/p105/check_flash_trace.py verify --timeline \
    --kernel-notes "$expected" linux.trace > linux-timeline.jsonl
```

A host replay of 11,193 reads from an archived P105 scan produced 134,340
events including geometry discovery. Their numeric fields alone occupied
3,761,520 bytes, exceeding the two CPUs' combined default trace capacity
of 2,883,584 bytes. One more read lacked an archived response and was
excluded. Check the sequence on each real boot even with the larger buffer.
Firmware activity before the first Linux request needs a separate witness.
