"""Exercise the hardware-check RAM project's storage scripts against fixture disks."""
from pathlib import Path
import subprocess
import tempfile
import unittest


EXAMPLE = Path(__file__).resolve().parents[1] / 'examples/hardware-check/rootfs/usr'


class HardwareCheckStorage(unittest.TestCase):
    def test_init_starts_the_persistent_storage_watcher(self):
        init = (EXAMPLE.parents[1] / 'init').read_text()
        self.assertIn('watch_internal_storage', init)
        self.assertIn('watch_sftl', init)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for directory in ('sys/class/block', 'dev', 'proc/device-tree', 'proc/self', 'run'):
            (self.root / directory).mkdir(parents=True)
        self.compatible = self.root / 'proc/device-tree/compatible'
        self.compatible.write_bytes(b'apple,p105ap\0apple,s5l8942x\0')
        self.fmi = self.root / 'proc/device-tree/arm-io/fmi@0'
        self.fmi.mkdir(parents=True)
        (self.fmi / 'compatible').write_bytes(b'apple,s5l8940x-fmi\0')
        self.mountinfo = self.root / 'proc/self/mountinfo'
        self.mountinfo.write_text('24 1 0:18 / /run rw - tmpfs tmpfs rw\n')

        # Map the absolute RAM-root paths to the fixture. Only blockdev's
        # kernel ioctls and the one-second clock tick need substitutes.
        for name in ('libexec/sftl-storage', 'libexec/module-hotplug', 'bin/hardware-check'):
            source = (EXAMPLE / name).read_text()
            for path in ('/sys/class/block', '/proc/device-tree', '/proc/self/mountinfo', '/run/', '/dev/applesftl',
                         '/dev/nvme', '/dev/ttyGS0', '/dev/$name', '/dev/${disk##*/}', '/dev/${DEVNAME##*/}'):
                source = source.replace(path, str(self.root) + path)
            source = source.replace('/usr/libexec/sftl-storage', str(self.root / 'sftl-storage'))
            (self.root / Path(name).name).write_text(source)

        self.shell = '''
blockdev() {
    case "$1" in
        --getro) cat "$2.ro" ;;
        --setro) [ -e "$2.ro" ] && { [ -e "$2.ignore" ] || echo 1 > "$2.ro"; } ;;
        *) return 1 ;;
    esac
}
sleep() { :; }
dd() { touch run/media-read; command dd "$@"; }
'''

    def disk(self, name, ro=0, data=b'', minor=None):
        block = self.root / 'sys/class/block' / name
        block.mkdir()
        if minor is None:
            minor = name.removeprefix('applesftl0').removeprefix('p') or '0'
        (block / 'dev').write_text(f'253:{minor}\n')
        node = self.root / 'dev' / name
        node.write_bytes(data)
        node.with_suffix('.ro').write_text(f'{ro}\n')
        return node

    def run_shell(self, script):
        return subprocess.run(['sh', '-c', self.shell + script], cwd=self.root,
                              capture_output=True, text=True, timeout=15)

    def report(self):
        return self.run_shell('set -- storage; . ./hardware-check')

    def test_late_disk_and_partition_are_fenced(self):
        result = self.run_shell('''
set -eu
. ./sftl-storage
coldplug() { :; }
sleep() {
    case "$i" in
        0) [ ! -e run/storage-fence ]
           mkdir sys/class/block/applesftl0; echo 0 > dev/applesftl0.ro ;;
        1) [ -e run/storage-fence ]; [ "$(cat dev/applesftl0.ro)" = 1 ]
           mkdir sys/class/block/applesftl0p3 ;;
        2) [ ! -e run/storage-fence ]; echo 0 > dev/applesftl0p3.ro ;;
        3) [ -e run/storage-fence ] && [ "$(cat dev/applesftl0p3.ro)" = 1 ]; exit $? ;;
    esac
}
watch_sftl
''')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_late_lwvm_view_disk_and_partition_are_fenced(self):
        # The writer makes applesftl0lwvm writable like the main disk.
        self.disk('applesftl0')
        result = self.run_shell('''
set -eu
. ./sftl-storage
sleep() {
    case "$i" in
        0) [ -e run/storage-fence ]
           mkdir sys/class/block/applesftl0lwvm; echo 0 > dev/applesftl0lwvm.ro ;;
        1) [ -e run/storage-fence ]; [ "$(cat dev/applesftl0lwvm.ro)" = 1 ]
           mkdir sys/class/block/applesftl0lwvm2 ;;
        2) [ ! -e run/storage-fence ]; echo 0 > dev/applesftl0lwvm2.ro ;;
        3) [ -e run/storage-fence ] && [ "$(cat dev/applesftl0lwvm2.ro)" = 1 ]; exit $? ;;
    esac
}
watch_sftl
''')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_writable_lwvm_view_partition_blocks_the_read(self):
        self.disk('applesftl0', ro=1, data=bytes(4096))
        self.disk('applesftl0lwvm', ro=1, minor=16)
        self.disk('applesftl0lwvm1', ro=0, minor=17)
        (self.root / 'dev/applesftl0lwvm1.ignore').touch()
        self.assertNotEqual(self.report().returncode, 0)
        self.assertFalse((self.root / 'run/media-read').exists())

    def test_mounted_lwvm_view_partition_blocks_the_read(self):
        self.disk('applesftl0', ro=1, data=bytes(4096))
        self.disk('applesftl0lwvm', ro=1, minor=16)
        self.disk('applesftl0lwvm1', ro=1, minor=17)
        self.mountinfo.write_text('24 1 0:18 / /run rw - tmpfs tmpfs rw\n'
                                  '25 1 253:17 / /mnt ro - ext4 /dev/root ro\n')
        self.assertNotEqual(self.report().returncode, 0)
        self.assertFalse((self.root / 'run/media-read').exists())

    def test_nvme_watcher_retries_late_devices_and_failed_ioctl(self):
        self.disk('nvme0n1')
        result = self.run_shell('''
set -eu
. ./sftl-storage
coldplug() { :; }
sleep() {
    case "$i" in
        0) [ "$(cat dev/nvme0n1.ro)" = 1 ]
           mkdir sys/class/block/nvme0n2 sys/class/block/nvme0n1p1
           echo 0 > dev/nvme0n2.ro; echo 0 > dev/nvme0n1p1.ro
           touch dev/nvme0n2.ignore ;;
        1) [ ! -e run/storage-fence ]
           [ "$(cat dev/nvme0n1p1.ro)" = 1 ]
           rm dev/nvme0n2.ignore ;;
        2) [ -e run/storage-fence ] && [ "$(cat dev/nvme0n2.ro)" = 1 ]; exit $? ;;
    esac
}
watch_internal_storage
''')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('WARNING: cannot make', result.stderr)

    def test_watcher_acknowledges_pause_and_refences(self):
        self.disk('asp0n1')
        result = self.run_shell('''
set -eu
. ./sftl-storage
coldplug() { :; }
sleep() {
    case "$i" in
        0) touch run/storage-fence-pause ;;
        1) [ -e run/storage-fence-paused ] && [ ! -e run/storage-fence ]
           echo 0 > dev/asp0n1.ro; rm run/storage-fence-pause ;;
        2) [ ! -e run/storage-fence-paused ] && [ "$(cat dev/asp0n1.ro)" = 1 ]; exit $? ;;
    esac
}
watch_internal_storage
''')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('fence suspended', result.stderr)

    def test_hotplug_helper_fences_new_internal_block_devices(self):
        self.disk('nvme0n2')
        self.disk('sda')
        result = self.run_shell('''
for dev in nvme0n2 sda; do
    ( ACTION=add SUBSYSTEM=block DEVNAME=$dev . ./module-hotplug )
done
[ "$(cat dev/nvme0n2.ro)" = 1 ] && [ "$(cat dev/sda.ro)" = 0 ]
touch run/storage-fence-pause; echo 0 > dev/nvme0n2.ro
( ACTION=add SUBSYSTEM=block DEVNAME=nvme0n2 . ./module-hotplug )
[ "$(cat dev/nvme0n2.ro)" = 0 ]
''')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_warning_is_recorded_once_per_state_change(self):
        self.disk('nvme0n1')
        (self.root / 'dev/nvme0n1.ignore').touch()
        result = self.run_shell('''
set -eu
. ./sftl-storage
coldplug() { :; }
sleep() {
    case "$i" in
        3) [ "$(grep -c nvme0n1 run/storage-fence.warn)" = 1 ]
           rm dev/nvme0n1.ignore ;;
        5) [ -e run/storage-fence ]; echo 0 > dev/nvme0n1.ro; touch dev/nvme0n1.ignore ;;
        7) [ "$(grep -c nvme0n1 run/storage-fence.warn)" = 2 ]; exit $? ;;
    esac
}
watch_internal_storage
''')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_warning_drops_the_marker_and_bounds_the_tty_write(self):
        self.disk('nvme0n1')
        script = (EXAMPLE / 'libexec/sftl-storage').read_text()
        # The tty write can block for good with no host on the ACM port.
        self.assertIn("timeout 2 sh -c 'echo \"$1\" > /dev/ttyGS0'", script)
        self.assertIn('2>/dev/null &', script)
        result = self.run_shell('''
set -eu
. ./sftl-storage
echo 1 > run/storage-fence
fence_warn "x"
[ ! -e run/storage-fence ] && grep -q x run/storage-fence.warn
''')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_sftl_watcher_warns_once_per_failure(self):
        self.disk('applesftl0')
        (self.root / 'dev/applesftl0.ignore').touch()
        result = self.run_shell('''
set -eu
. ./sftl-storage
sleep() { [ "$i" = 4 ] && { [ "$(grep -c SFTL run/storage-fence.warn)" = 1 ]; exit $?; } || true; }
watch_sftl
''')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_pause_procedure_clears_stale_acknowledgement_and_explains_abort(self):
        doc = (EXAMPLE.parents[3] / 'docs/remove-ios.md').read_text()
        self.assertLess(doc.index('rm -f /run/storage-fence-paused'),
                        doc.index('touch /run/storage-fence-pause'))
        self.assertIn('If you abort the procedure', doc)

    def test_init_orders_the_watchers_and_says_why(self):
        init = (EXAMPLE.parents[1] / 'init').read_text()
        self.assertLess(init.index('watch_sftl'), init.index('watch_internal_storage'))
        self.assertIn('never returns, on purpose', init)

    # sfdisk writes in steps; each fails if the disk has become read-only.
    SFDISK = '''
blockdev() {
    case "$1" in
        --getro) cat "$2.ro" ;;
        --setro) [ -e "$2.ro" ] && echo 1 > "$2.ro" ;;
        --setrw) echo 0 > "$2.ro" ;;
    esac
}
sfdisk() {
    [ "$1" = --delete ] || return 0
    for step in 1 2 3; do
        [ "$(cat "$2.ro")" = 0 ] || { echo "sfdisk: $2: read-only" >&2; return 1; }
        command sleep 1
    done
    echo deleted > "$2.table"
}
'''

    def remove_ios_step(self, pause=True):
        """docs/remove-ios.md's step 3 commands, pointed at the fixture."""
        doc = (EXAMPLE.parents[3] / 'docs/remove-ios.md').read_text()
        block = next(b for b in doc.split('```sh\n')[1:] if 'sfdisk --delete' in b).split('```')[0]
        if not pause:
            # The guide as it was before the watcher: lift the flag and write.
            block = '\n'.join(line for line in block.splitlines() if line.startswith(('blockdev', 'sfdisk')))
        return block.replace('/run/', f'{self.root}/run/').replace('/dev/nvme', f'{self.root}/dev/nvme')

    def run_guide_with_watcher(self, pause):
        self.disk('nvme0n1')
        script = self.SFDISK + '''
set -u
. ./sftl-storage
sleep() { command sleep "$@"; }
( watch_internal_storage ) 2>/dev/null &
watcher=$!
trap 'kill $watcher 2>/dev/null' EXIT
fenced() { [ -e run/storage-fence ] && [ "$(cat dev/nvme0n1.ro)" = 1 ]; }
# The fence is on in the hardware-check session before the guide starts.
n=0; until fenced || [ $n -ge 30 ]; do command sleep 0.1; n=$((n + 1)); done
fenced || { echo 'fence never engaged' >&2; exit 2; }
set -e
''' + self.remove_ios_step(pause) + '''
set +e
# Once the step is done, the fence comes back by itself.
n=0; until fenced || [ $n -ge 30 ]; do command sleep 0.1; n=$((n + 1)); done
fenced || { echo 'fence not restored' >&2; exit 3; }
'''
        return subprocess.run(['sh', '-c', script], cwd=self.root, capture_output=True, text=True, timeout=30)

    def test_remove_ios_guide_deletes_partitions_with_the_watcher_running(self):
        # The watcher must not break docs/remove-ios.md: its pause lets the
        # delete through, and the fence comes back afterwards.
        result = self.run_guide_with_watcher(pause=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / 'dev/nvme0n1.table').read_text(), 'deleted\n')
        self.assertFalse((self.root / 'run/storage-fence-pause').exists())

    def test_watcher_refences_a_disk_written_without_the_pause(self):
        # Outside the guide's pause the fence holds: the write is refused.
        result = self.run_guide_with_watcher(pause=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('read-only', result.stderr)
        self.assertFalse((self.root / 'dev/nvme0n1.table').exists())

    def test_remove_ios_guide_does_not_wait_forever_without_a_watcher(self):
        # No watcher acknowledges (it died, or watch_sftl never returns): the
        # bounded wait ends and the guide still deletes the partitions.
        self.disk('nvme0n1', ro=1)
        script = self.SFDISK + 'sleep() { :; }\nset -e\n' + self.remove_ios_step()
        result = subprocess.run(['sh', '-c', script], cwd=self.root, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / 'dev/nvme0n1.table').read_text(), 'deleted\n')

    def test_report_waits_for_verified_readonly_and_reads_full_block(self):
        self.disk('applesftl0', ro=1, data=bytes(4096))
        partition = self.disk('applesftl0p1')
        partition.with_suffix('.ignore').touch()  # BLKROSET succeeds without taking effect.
        self.assertNotEqual(self.run_shell('. ./sftl-storage; sftl_readonly fence').returncode, 0)
        self.assertNotEqual(self.report().returncode, 0)
        partition.with_suffix('.ro').write_text('1\n')
        result = self.report()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('[PASS] read 4096 bytes from applesftl0', result.stdout)
        (self.root / 'dev/applesftl0').write_bytes(bytes(512))
        result = self.report()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('[FAIL] short or failed read', result.stdout)

    def test_missing_disk_fails_on_every_board_with_fmi_flash(self):
        for compatible in (b'apple,s5l8940x-fmi\0', b'apple,s5l8955x-fmi\0apple,s5l8950x-fmi\0'):
            with self.subTest(fmi=compatible):
                (self.fmi / 'compatible').write_bytes(compatible)
                self.compatible.write_bytes(b'apple,p102ap\0apple,s5l8955x\0')
                result = self.report()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('[FAIL] SFTL disk', result.stdout)

    def test_disabled_or_absent_fmi_is_not_an_sftl_board(self):
        (self.fmi / 'status').write_bytes(b'disabled\0')
        result = self.report()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('[SKIP] no NVMe or ANS1 storage', result.stdout)
        (self.fmi / 'status').unlink()
        (self.fmi / 'compatible').unlink()
        self.compatible.write_bytes(b'apple,j71b\0')
        result = self.report()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('[SKIP] no NVMe or ANS1 storage', result.stdout)

    def test_mount_aliases_block_the_read_but_unrelated_mounts_do_not(self):
        self.disk('applesftl0', ro=1, data=bytes(4096))
        self.disk('applesftl0p1', ro=1)
        read = self.root / 'run/media-read'
        for number in ('253:0', '253:1'):
            with self.subTest(mounted=number):
                self.mountinfo.write_text(f'28 1 {number} / /ios ro - hfsplus /dev/disk/by-label/iOS ro\n')
                result = self.report()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('unmounted', result.stdout)
                self.assertFalse(read.exists())
        self.mountinfo.write_text('28 1 253:10 / /other ro - ext4 /dev/disk/by-label/other ro\n')
        self.assertEqual(self.report().returncode, 0)
        self.assertTrue(read.exists())

    def test_missing_or_invalid_mount_evidence_fails_before_io(self):
        self.disk('applesftl0', ro=1, data=bytes(4096))
        for contents in ('', 'bad mount data\n', None):
            with self.subTest(contents=contents):
                if contents is None:
                    self.mountinfo.unlink()
                else:
                    self.mountinfo.write_text(contents)
                self.assertNotEqual(self.report().returncode, 0)
                self.assertFalse((self.root / 'run/media-read').exists())
        self.mountinfo.write_text('24 1 0:18 / /run rw - tmpfs tmpfs rw\n')
        (self.root / 'sys/class/block/applesftl0/dev').unlink()
        self.assertNotEqual(self.report().returncode, 0)
        self.assertFalse((self.root / 'run/media-read').exists())

    def test_partition_registration_during_read_invalidates_the_probe(self):
        self.disk('applesftl0', ro=1, data=bytes(4096))
        self.shell += '''
dd() {
    mkdir sys/class/block/applesftl0p2
    echo 253:2 > sys/class/block/applesftl0p2/dev
    echo 1 > dev/applesftl0p2.ro
    command dd "$@"
}
'''
        result = self.report()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('state changed during the read', result.stdout)
